import email.message
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import google_ai as ga  # noqa: E402


def make_config(**overrides):
    # Tat dieu tiet o cac test khong noi ve no, khoi phai cho that.
    cfg = config.Config(model="gemini-3.5-transcribe", token_rate_limit=0,
                        model_quotas={})
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


def headers(**kv):
    h = email.message.Message()
    for k, v in kv.items():
        h[k.replace("_", "-")] = v
    return h


class FakeResponse:
    def __init__(self, body=b"{}", status=200, hdr=None):
        self.status = status
        self.headers = hdr or headers()
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code, body, hdr=None):
    b = json.dumps(body).encode() if not isinstance(body, bytes) else body
    return urllib.error.HTTPError("https://x", code, "loi", hdr or headers(), io.BytesIO(b))


class FakeServer:
    """Gia lap Gemini API: ghi lai moi yeu cau, tra loi theo kich ban."""

    def __init__(self, interaction_result):
        self.request = []
        self.interaction_result = list(interaction_result)

    def __call__(self, req, timeout=None):
        self.request.append(req)
        url, method = req.full_url, req.get_method()
        if url.endswith("/upload/v1beta/files"):
            return FakeResponse({}, hdr=headers(X_Goog_Upload_URL="https://upload.example/abc"))
        if url == "https://upload.example/abc":
            return FakeResponse({"file": {"name": "files/f1", "uri": "https://g/files/f1",
                                          "mimeType": "audio/flac", "state": "ACTIVE"}})
        if url.endswith("/interactions"):
            result = self.interaction_result.pop(0)
            if isinstance(result, Exception):
                raise result
            return FakeResponse(result)
        if method == "DELETE":
            return FakeResponse({})
        raise AssertionError(f"Yeu cau khong mong doi: {method} {url}")

    def urls(self):
        return [(r.get_method(), r.full_url) for r in self.request]


RESULT_DONE = {"id": "int_1", "status": "completed", "steps": [
    {"type": "user_input", "content": [{"type": "text", "text": "KHONG LAY"}]},
    {"type": "model_output", "content": [{"type": "text", "text": "Xin chào "},
                                         {"type": "text", "text": "các bạn."}]},
]}


class TestRequest(unittest.TestCase):
    def test_transcribe_model_sends_transcription_config_without_prompt(self):
        cfg = make_config(model="gemini-3.5-transcribe", transcribe_mode="verbatim",
                          languages=("vi-VN",), vocabulary=("Data Mining",))
        req_body = ga.build_request(cfg, "uri://a", "audio/flac", prompt="bi bo qua")
        self.assertEqual(req_body["input"], [{"type": "audio", "uri": "uri://a", "mime_type": "audio/flac"}])
        self.assertEqual(req_body["generation_config"]["transcription_config"], {
            "mode": {"type": "verbatim"}, "language_codes": ["vi-VN"],
            "custom_vocabulary": ["Data Mining"]})
        self.assertIs(req_body["store"], False)

    def test_general_model_sends_prompt_before_audio(self):
        cfg = make_config(model="gemini-3.8-flash", store_on_server=True)
        req_body = ga.build_request(cfg, "uri://a", "audio/flac", prompt="Go chu giup.")
        self.assertEqual(req_body["input"][0], {"type": "text", "text": "Go chu giup."})
        self.assertEqual(req_body["input"][1]["type"], "audio")
        self.assertNotIn("generation_config", req_body)
        self.assertNotIn("store", req_body)

    def test_extract_text_only_takes_model_output(self):
        self.assertEqual(ga.parse_response(RESULT_DONE), "Xin chào các bạn.")

    def test_status_failed_is_other_error(self):
        with self.assertRaises(ga.GoogleAIError) as ctx:
            ga.parse_response({"status": "failed", "errors": [{"message": "hong"}]})
        self.assertEqual(ctx.exception.kind, ga.ERR_OTHER)
        self.assertIn("hong", str(ctx.exception))


class TestErrorClassification(unittest.TestCase):
    def setUp(self):
        # Moi model mot RateLimiter dung chung ca tien trinh: moi test bat dau sach.
        ga._LIMITERS_BY_MODEL.clear()

    def test_429_is_quota_with_retry_delay(self):
        e = ga.error_from_http(429, json.dumps({"error": {
            "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota",
            "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}],
        }}).encode())
        self.assertEqual(e.kind, ga.ERR_QUOTA)
        self.assertTrue(e.is_retryable)
        self.assertEqual(e.retry_after, 37)
        self.assertIn("RESOURCE_EXHAUSTED", str(e))

    def test_429_wait_time_in_message(self):
        # Dung nguyen van loi that lay tu nhat ky ngay 2026-09-17.
        e = ga.error_from_http(429, json.dumps({"error": {
            "code": 429, "status": "RESOURCE_EXHAUSTED",
            "message": "You exceeded your current quota, please check your plan and billing details.\n"
                       "* Quota exceeded for metric: generativelanguage.googleapis.com/"
                       "generate_content_free_tier_input_token_count, limit: 10000, "
                       "model: gemini-3.5-transcribe\nPlease retry in 55.981490556s."}}).encode())
        self.assertEqual(e.kind, ga.ERR_QUOTA)
        self.assertAlmostEqual(e.retry_after, 55.981490556)
        self.assertEqual(e.violations, [ga.QuotaViolation(
            "generativelanguage.googleapis.com/generate_content_free_tier_input_token_count", 10000,
            "gemini-3.5-transcribe")])
        self.assertTrue(e.violations[0].is_token)

    def test_retry_waits_as_long_as_google_asks(self):
        audio = os.path.join(tempfile.mkdtemp(), "a.flac")
        with open(audio, "wb") as f:
            f.write(b"x")
        server = FakeServer([http_error(429, {"error": {"message": "Please retry in 55.9s."}}), RESULT_DONE])
        with mock.patch.object(ga, "sleep") as sleep:
            ga.Client("K", opener=server).transcribe(audio, make_config())
        self.assertAlmostEqual(sleep.call_args[0][0], 57.9)

    def test_429_daily_quota_not_retried_and_recorded(self):
        """Loi that 2026-09-17: limit 25 yeu cau, app gui moi phut mot doan -> han muc NGAY."""
        import quota
        audio = os.path.join(tempfile.mkdtemp(), "a.flac")
        with open(audio, "wb") as f:
            f.write(b"x")
        message = ("You exceeded your current quota, please check your plan and billing details.\n"
                   "* Quota exceeded for metric: "
                   "generativelanguage.googleapis.com/generate_content_free_tier_requests, "
                   "limit: 25, model: gemini-3.5-transcribe\nPlease retry in 27.888016836s.")
        server = FakeServer([http_error(429, {"error": {"code": 429, "message": message}})])
        tracker = quota.QuotaTracker(None)
        client = ga.Client("K", opener=server, tracker=tracker)
        with mock.patch.object(ga, "sleep") as sleep:
            with self.assertRaises(ga.GoogleAIError) as ctx:
                client.transcribe(audio, make_config(chunk_retries=4), model="gemini-3.5-transcribe")
        self.assertEqual(ctx.exception.kind, ga.ERR_QUOTA)
        self.assertTrue(ctx.exception.is_daily)
        self.assertFalse(ctx.exception.is_retryable)
        sleep.assert_not_called()
        self.assertEqual(tracker.learned_limits("gemini-3.5-transcribe"), {"rpd": 25})
        self.assertEqual(tracker.snapshot()["model"]["gemini-3.5-transcribe"]["dem_loi"], {"han_muc_ngay": 1})

    def test_fewer_attempts_when_fallback_models_remain(self):
        audio = os.path.join(tempfile.mkdtemp(), "a.flac")
        with open(audio, "wb") as f:
            f.write(b"x")
        server = FakeServer([http_error(500, {"error": {"message": "high demand"}})] * 2 + [RESULT_DONE])
        with mock.patch.object(ga, "sleep"):
            with self.assertRaises(ga.GoogleAIError) as ctx:
                ga.Client("K", opener=server).transcribe(audio, make_config(chunk_retries=4), max_attempts=2)
        self.assertEqual(ctx.exception.kind, ga.ERR_OVERLOAD)
        self.assertEqual(len(server.interaction_result), 1)

    def test_bad_key_is_config_error(self):
        e = ga.error_from_http(400, json.dumps({"error": {
            "status": "INVALID_ARGUMENT", "message": "API key not valid.",
            "details": [{"reason": "API_KEY_INVALID"}]}}).encode())
        self.assertEqual(e.kind, ga.ERR_CONFIG)
        self.assertIn("API_KEY_INVALID", str(e))

    def test_503_with_non_json_body(self):
        e = ga.error_from_http(503, b"<html>Service Unavailable</html>")
        self.assertEqual(e.kind, ga.ERR_OVERLOAD)

    def test_500_high_demand_is_overload(self):
        # Nguyen van loi that cua gemini-3.8-flash ngay 2026-09-17.
        e = ga.error_from_http(500, json.dumps({"error": {"code": 500, "message": (
            "gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. "
            "Please try again later.")}}).encode())
        self.assertEqual(e.kind, ga.ERR_OVERLOAD)
        self.assertTrue(e.is_retryable)
        self.assertIn(e.kind, ga.MODEL_FALLBACK_ERRORS)
        self.assertFalse(e.stop_queue)

    def test_input_blocked_does_not_stop_queue(self):
        # Loi that ngay 2026-09-17: truoc day bi coi la loi cau hinh va dung ca hang doi.
        e = ga.error_from_http(400, json.dumps({"error": {"code": 400, "message": (
            "Input blocked: This request was blocked by Gemini's filters. They can occasionally trigger by "
            "mistake on safe coding, security, or biology-related queries. Please try rephrasing your prompt.")}})
            .encode())
        self.assertEqual(e.kind, ga.ERR_BLOCKED)
        self.assertFalse(e.is_retryable)
        self.assertFalse(e.stop_queue)

    def test_quota_failure_in_details(self):
        violation = {
            "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
            "quotaDimensions": {"model": "gemini-3.8-flash", "location": "global"},
            "quotaValue": "20",
        }
        e = ga.error_from_http(429, json.dumps({"error": {
            "status": "RESOURCE_EXHAUSTED", "message": "quota",
            "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [violation]}],
        }}).encode())
        self.assertEqual(e.violations[0].unit, "ngay")
        self.assertEqual((e.violations[0].limit, e.violations[0].model), (20, "gemini-3.8-flash"))
        self.assertFalse(e.violations[0].is_token)

    def test_model_not_found(self):
        e = ga.error_from_http(404, json.dumps(
            {"error": {"message": "models/gemini-9 is not found for API version v1beta"}})
            .encode())
        self.assertEqual(e.kind, ga.ERR_MODEL)


class TestTranscribe(unittest.TestCase):
    def setUp(self):
        ga._LIMITERS_BY_MODEL.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.audio = os.path.join(self.tmp.name, "doan_001.flac")
        with open(self.audio, "wb") as f:
            f.write(b"fLaC" + b"\0" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def test_uploads_transcribes_then_deletes(self):
        server = FakeServer([RESULT_DONE])
        client = ga.Client("KEY123", opener=server)
        text = client.transcribe(self.audio, make_config())
        self.assertEqual(text, "Xin chào các bạn.")
        self.assertEqual([m for m, _ in server.urls()], ["POST", "POST", "POST", "DELETE"])
        start = server.request[0]
        self.assertEqual(start.get_header("X-goog-upload-command"), "start")
        self.assertEqual(start.get_header("X-goog-upload-header-content-length"), "104")
        self.assertEqual(start.get_header("X-goog-api-key"), "KEY123")
        upload_req = server.request[1]
        self.assertEqual(upload_req.get_header("X-goog-upload-command"), "upload, finalize")
        self.assertEqual(len(upload_req.data), 104)
        body = json.loads(server.request[2].data)
        self.assertEqual(body["input"][0]["uri"], "https://g/files/f1")
        self.assertTrue(server.urls()[3][1].endswith("/v1beta/files/f1"))

    def test_temporary_error_retried_then_succeeds(self):
        server = FakeServer([http_error(503, {"error": {"message": "overloaded"}}), RESULT_DONE])
        client = ga.Client("K", opener=server)
        with mock.patch.object(ga, "sleep") as sleep:
            text = client.transcribe(self.audio, make_config(chunk_retries=3))
        self.assertEqual(text, "Xin chào các bạn.")
        sleep.assert_called_once()
        # Moi lan thu deu xoa file da tai len.
        self.assertEqual(sum(1 for m, _ in server.urls() if m == "DELETE"), 2)

    def test_out_of_attempts_raises_quota_error(self):
        server = FakeServer([http_error(429, {"error": {"message": "q"}})] * 2)
        client = ga.Client("K", opener=server)
        with mock.patch.object(ga, "sleep"):
            with self.assertRaises(ga.GoogleAIError) as ctx:
                client.transcribe(self.audio, make_config(chunk_retries=2))
        self.assertEqual(ctx.exception.kind, ga.ERR_QUOTA)
        self.assertFalse(ctx.exception.is_daily)

    def test_model_not_found_is_not_retried(self):
        server = FakeServer([http_error(404, {"error": {"message": "model not found"}})])
        client = ga.Client("K", opener=server)
        with mock.patch.object(ga, "sleep") as sleep:
            with self.assertRaises(ga.GoogleAIError) as ctx:
                client.transcribe(self.audio, make_config(chunk_retries=4))
        self.assertEqual(ctx.exception.kind, ga.ERR_MODEL)
        sleep.assert_not_called()

    def test_bad_key_stops_queue(self):
        e = ga.error_from_http(403, json.dumps({"error": {"message": "Permission denied"}}).encode())
        self.assertEqual(e.kind, ga.ERR_CONFIG)
        self.assertTrue(e.stop_queue)

    def test_network_down_is_temporary(self):
        def network_down(req, timeout=None):
            raise urllib.error.URLError("getaddrinfo failed")
        with self.assertRaises(ga.GoogleAIError) as ctx:
            ga.Client("K", opener=network_down).list_models()
        self.assertEqual(ctx.exception.kind, ga.ERR_TEMPORARY)

    def test_stop_button_interrupts_wait(self):
        with self.assertRaises(ga.Stopped):
            ga.sleep(30, should_stop=lambda: True)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def result_with_tokens(tracker):
    return dict(RESULT_DONE, usage={"total_input_tokens": tracker, "total_tokens": tracker + 900})


class TestRateLimiter(unittest.TestCase):
    def test_estimates_from_previous_chunk_and_waits_for_quota(self):
        clock = FakeClock()
        limiter = ga.RateLimiter(clock=clock)
        self.assertEqual(limiter.wait_time(10000, limiter.estimate(600, 10000)), 0)
        limiter.record(clock(), 4000, audio_seconds=600)
        clock.now += 20
        expected = limiter.estimate(600, 10000)
        self.assertEqual(expected, 4400)
        self.assertEqual(limiter.wait_time(10000, expected), 0)  # 4000 + 4400 <= 10000
        limiter.record(clock(), 4000, audio_seconds=600)
        clock.now += 20
        # 8000 + 4400 > 10000: cho lan gui dau tien ra khoi cua so 60 giay.
        self.assertAlmostEqual(limiter.wait_time(10000, 4400), 21.0)
        clock.now += 21
        self.assertEqual(limiter.wait_time(10000, 4400), 0)

    def test_unknown_token_count_spaces_requests_one_minute(self):
        clock = FakeClock()
        limiter = ga.RateLimiter(clock=clock)
        limiter.record(clock(), 10000, actual=False)
        self.assertIsNone(limiter.tokens_per_audio_sec)
        clock.now += 15
        self.assertAlmostEqual(limiter.wait_time(10000, limiter.estimate(600, 10000)), 46.0)

    def test_chunk_larger_than_limit_only_needs_empty_window(self):
        clock = FakeClock()
        limiter = ga.RateLimiter(clock=clock)
        self.assertEqual(limiter.wait_time(10000, 25000), 0)
        limiter.record(clock(), 2000, audio_seconds=60)
        clock.now += 30
        self.assertAlmostEqual(limiter.wait_time(10000, 25000), 31.0)

    def test_zero_limit_means_no_wait(self):
        limiter = ga.RateLimiter(clock=FakeClock())
        limiter.record(0, 10 ** 9)
        self.assertEqual(limiter.wait_time(0, 10 ** 9), 0)

    def test_three_consecutive_chunks_avoid_429(self):
        """Tai hien lan chay that 2026-09-17: doan 3 phai tu cho, khong duoc gui ngay."""
        clock = FakeClock()
        limiter = ga.RateLimiter(clock=clock)
        audio = os.path.join(tempfile.mkdtemp(), "a.flac")
        with open(audio, "wb") as f:
            f.write(b"x")
        server = FakeServer([result_with_tokens(4000), result_with_tokens(4000), result_with_tokens(4000)])
        client = ga.Client("K", opener=server, limiter=limiter)
        cfg = make_config(token_rate_limit=10000)
        waits = []

        def fake_sleep(sec, should_stop=None):
            waits.append(round(sec))
            clock.now += sec

        with mock.patch.object(ga, "sleep", side_effect=fake_sleep):
            for _ in range(3):
                client.transcribe(audio, cfg, audio_seconds=600)
                self.assertEqual(client.last_token_count, 4000)
                clock.now += 15  # moi doan Google xu ly mat ~15 giay
        # Doan 1, 2 gui ngay (tong 8000); doan 3 (uoc 4400) cho doan 1 ra khoi cua so.
        self.assertEqual(waits, [31])

    def test_requests_per_minute_limit(self):
        clock = FakeClock()
        limiter = ga.RateLimiter(clock=clock)
        self.assertEqual(limiter.request_wait_time(2), 0)
        limiter.record(clock(), 0)
        clock.now += 10
        limiter.record(clock(), 0)
        clock.now += 10
        self.assertAlmostEqual(limiter.request_wait_time(2), 41.0)   # lan dau (t=0) ra khoi cua so luc 61
        self.assertEqual(limiter.request_wait_time(3), 0)
        self.assertEqual(limiter.request_count(), 2)

    def test_429_marks_whole_minute_as_full(self):
        clock = FakeClock()
        limiter = ga.RateLimiter(clock=clock)
        audio = os.path.join(tempfile.mkdtemp(), "a.flac")
        with open(audio, "wb") as f:
            f.write(b"x")
        server = FakeServer([http_error(429, {"error": {"message": "quota"}})])
        client = ga.Client("K", opener=server, limiter=limiter)
        with self.assertRaises(ga.GoogleAIError):
            client.transcribe(audio, make_config(token_rate_limit=10000, chunk_retries=1))
        self.assertEqual(limiter.tokens_used(), 10000)


RESULT_WITH_WORDS = {"id": "int_2", "status": "completed", "steps": [
    {"type": "model_output", "content": [{
        "type": "text", "text": "Hello world",
        "annotations": [
            {"type": "word_info", "text": "Hello", "speaker": "spk_1",
             "start_offset": "0.100s", "end_offset": "0.450s"},
            {"type": "word_info", "text": "world", "speaker": "spk_2",
             "start_offset": "0.500s", "end_offset": "0.850s"},
            {"type": "other", "text": "bo qua"},
        ]}]},
]}


class TestSpeakersAndAttachments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audio = os.path.join(self.tmp.name, "doan_001.flac")
        self.time_map = os.path.join(self.tmp.name, "doan_001.nguoi_noi.txt")
        with open(self.audio, "wb") as f:
            f.write(b"fLaC" + b"\0" * 10)
        with open(self.time_map, "w", encoding="utf-8") as f:
            f.write("00:00.0 - 00:05.0  Giảng viên\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_transcribe_diarize_forces_verbatim_and_drops_vocabulary(self):
        cfg = make_config(transcribe_mode="smart", languages=("vi-VN",), vocabulary=("SVM",))
        req_body = ga.build_request(cfg, "uri://a", "audio/flac", model="gemini-3.5-transcribe",
                                    diarize=True, word_timestamps=True)
        self.assertEqual(req_body["generation_config"]["transcription_config"], {
            "mode": {"type": "verbatim", "diarization_mode": "speaker",
                     "timestamp_granularities": ["word"]},
            "language_codes": ["vi-VN"]})

    def test_transcribe_word_timestamps_only(self):
        cfg = make_config(transcribe_mode="verbatim")
        req_body = ga.build_request(cfg, "uri://a", "audio/flac", model="gemini-3.5-transcribe", word_timestamps=True)
        self.assertEqual(req_body["generation_config"]["transcription_config"]["mode"],
                         {"type": "verbatim", "timestamp_granularities": ["word"]})

    def test_general_model_sends_prompt_audio_then_document(self):
        cfg = make_config(model="gemini-3.5-transcribe")
        req_body = ga.build_request(cfg, "uri://a", "audio/flac", "P", model="gemini-3.8-flash",
                                    document=("uri://b", "text/plain"))
        self.assertEqual(req_body["model"], "gemini-3.8-flash")
        self.assertEqual([p["type"] for p in req_body["input"]], ["text", "audio", "document"])
        self.assertEqual(req_body["input"][2], {"type": "document", "uri": "uri://b", "mime_type": "text/plain"})

    def test_speaker_map_inlined_into_prompt(self):
        req_body = ga.build_request(make_config(), "uri://a", "audio/flac", "P", model="gemini-3.8-flash",
                                    attached_text="00:00.0 - 00:05.0  A")
        self.assertTrue(req_body["input"][0]["text"].endswith("SPEAKER MAP:\n00:00.0 - 00:05.0  A"))
        self.assertEqual(len(req_body["input"]), 2)

    def test_extract_words(self):
        self.assertEqual(ga.extract_words(RESULT_WITH_WORDS), [
            {"tu": "Hello", "nguoi_noi": "spk_1", "bat_dau": 0.1, "ket_thuc": 0.45},
            {"tu": "world", "nguoi_noi": "spk_2", "bat_dau": 0.5, "ket_thuc": 0.85},
        ])
        self.assertEqual(ga._to_seconds({"seconds": "2", "nanos": 500000000}), 2.5)

    def test_uploads_both_files_then_deletes_both(self):
        name = iter(["files/au", "files/bd"])
        request = []

        def server(req, timeout=None):
            request.append(req)
            url = req.full_url
            if url.endswith("/upload/v1beta/files"):
                return FakeResponse({}, hdr=headers(X_Goog_Upload_URL="https://upload.example/x"))
            if url == "https://upload.example/x":
                n = next(name)
                return FakeResponse({"file": {"name": n, "uri": "https://g/" + n, "state": "ACTIVE",
                                              "mimeType": "text/plain" if n.endswith("bd") else "audio/flac"}})
            if url.endswith("/interactions"):
                return FakeResponse(RESULT_DONE)
            return FakeResponse({})

        client = ga.Client("K", opener=server)
        text = client.transcribe(self.audio, make_config(), "P", model="gemini-3.8-flash", attachment=self.time_map)
        self.assertEqual(text, "Xin chào các bạn.")
        map_upload = request[2]
        self.assertEqual(map_upload.get_header("X-goog-upload-header-content-type"), "text/plain")
        body = json.loads(next(r for r in request if r.full_url.endswith("/interactions")).data)
        self.assertEqual(body["input"][2]["uri"], "https://g/files/bd")
        self.assertEqual(sorted(r.full_url.rsplit("/", 1)[1] for r in request if r.get_method() == "DELETE"),
                         ["au", "bd"])


class TestApiKey(unittest.TestCase):
    def test_file_takes_priority_over_env_var(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": d, "GEMINI_API_KEY": "tu_env"}):
                self.assertEqual(ga.api_key_source(), ("tu_env", "GEMINI_API_KEY"))
                ga.save_api_key("  tu_file  ")
                self.assertEqual(ga.get_api_key(), "tu_file")
                ga.save_api_key("")
                self.assertEqual(ga.get_api_key(), "tu_env")

    def test_reuses_google_ai_transcribe_key(self):
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if k not in ga.ENV_API_KEYS}
            env["LOCALAPPDATA"] = d
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(ga.api_key_source(), (None, None))
                os.makedirs(os.path.join(d, "GoogleAITranscribe"))
                with open(ga.google_ai_transcribe_key_path(), "w", encoding="utf-8") as f:
                    f.write("key_gait\n")
                self.assertEqual(ga.api_key_source(), ("key_gait", ga.google_ai_transcribe_key_path()))
                ga.save_api_key("key_guzz")
                self.assertEqual(ga.get_api_key(), "key_guzz")


if __name__ == "__main__":
    unittest.main()
