"""
Chay ca luong chuyen doi tren audio tong hop (can ffmpeg), Google AI va pyannote gia lap.
"""

import json
import os
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import audio_io  # noqa: E402
import config  # noqa: E402
import transcribe  # noqa: E402
import google_ai as ga  # noqa: E402
import quota  # noqa: E402

SR = 16000
VOICED = [(2, 20), (25, 40), (45, 58)]   # giay co "tieng noi" trong file 60 giay


def make_audio(path):
    rng = np.random.default_rng(1)
    y = rng.normal(0, 0.0005, 60 * SR).astype(np.float32)
    for a, b in VOICED:
        t = np.arange((b - a) * SR) / SR
        y[a * SR:b * SR] += (0.3 * np.sin(2 * np.pi * 220 * t) * (1 + np.sin(2 * np.pi * 3 * t))).astype(np.float32)
    audio_io.write_audio(y, SR, path, "wav")


def words(items):
    """[(chu, spk, bat_dau, ket_thuc)] -> Interaction co word_info."""
    return {"status": "completed", "steps": [{"type": "model_output", "content": [{
        "type": "text", "text": " ".join(w for w, *_ in items),
        "annotations": [{"type": "word_info", "text": w, "speaker": s,
                         "start_offset": f"{a}s", "end_offset": f"{b}s"} for w, s, a, b in items]}]}]}


def text(s):
    return {"status": "completed", "steps": [{"type": "model_output", "content": [{"type": "text", "text": s}]}]}


class FakeClient:
    def __init__(self, reply):
        self.reply = reply     # ham (so_thu_tu_doan, kwargs) -> Interaction hoac Exception
        self.calls = []
        self.last_token_count = 0

    def transcribe_raw(self, path, cfg, prompt=None, should_stop=None, audio_seconds=None, **kw):
        time_map = None
        if kw.get("attachment"):
            with open(kw["attachment"], encoding="utf-8") as f:
                time_map = f.read()
        self.calls.append({"file": os.path.basename(path), "prompt": prompt, **kw, "ban_do": time_map})
        result = self.reply(len(self.calls), kw)
        if isinstance(result, Exception):
            raise result
        return result


class TestTranscribe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            audio_io.find_ffmpeg()
        except RuntimeError:
            raise unittest.SkipTest("khong co ffmpeg")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audio = os.path.join(self.tmp.name, "bai giang.wav")
        make_audio(self.audio)
        self.cfg = config.Config(
            # Ghim model va thu tu du phong: cac test nay kiem tra hanh vi doi model,
            # khong phai gia tri mac dinh (mac dinh doi 2026-09-18 sang flash + flash-lite dau chuoi).
            model="gemini-3.5-transcribe",
            fallback_models=("gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash",
                             "gemini-3.5-transcribe"),
            temp_folder=os.path.join(self.tmp.name, "tmp"), denoise=False, level_window_sec=0,
            min_silence_len=1000, silence_thresh_offset=20, keep_silence=400,
            chunk_minutes=0.4, chunk_search_seconds=3, min_last_chunk_seconds=5, chunk_format="wav",
            token_rate_limit=0, newline="lf")

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read()

    def test_no_speakers_writes_next_to_source_crlf_bom(self):
        self.cfg.newline, self.cfg.encoding, self.cfg.mark_chunks = "crlf", "utf-8-sig", True
        client = FakeClient(lambda i, kw: text(f"Đoạn {i}."))
        result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual(result.out_file, os.path.join(self.tmp.name, "bai giang.txt"))
        self.assertGreaterEqual(result.chunk_count, 2)
        with open(result.out_file, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n\r\n", raw)
        self.assertIn("----- Đoạn 2/", raw.decode("utf-8-sig"))
        self.assertTrue(all(l["model"] == "gemini-3.5-transcribe" and l["prompt"] is None for l in client.calls))
        self.assertFalse(os.path.exists(transcribe.temp_dir_for(self.cfg, self.audio)))

        # Lan hai: danh so; skipped thi khong goi Google.
        result2 = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertTrue(result2.out_file.endswith("bai giang (2).txt"))
        self.cfg.on_conflict = config.CONFLICT_SKIP
        attempts = len(client.calls)
        self.assertTrue(transcribe.transcribe_single_file(self.cfg, self.audio, client).skipped)
        self.assertEqual(len(client.calls), attempts)

    def test_output_dir_and_template(self):
        self.cfg.output_dir, self.cfg.filename_template, self.cfg.output_ext = "Transcripts", "{name}_{model}", ".md"
        result = transcribe.transcribe_single_file(self.cfg, self.audio, FakeClient(lambda i, kw: text("x")))
        self.assertEqual(result.out_file, os.path.join(self.tmp.name, "Transcripts",
                                                       "bai giang_gemini-3.5-transcribe.md"))

    def test_resume_after_error_does_not_resend_done_chunks(self):
        error = ga.GoogleAIError("qua tai", ga.ERR_TEMPORARY)
        client = FakeClient(lambda i, kw: error if i == 2 else text(f"lan {i}"))
        with self.assertRaises(ga.GoogleAIError):
            transcribe.transcribe_single_file(self.cfg, self.audio, client)
        client2 = FakeClient(lambda i, kw: text(f"lan sau {i}"))
        result = transcribe.transcribe_single_file(self.cfg, self.audio, client2)
        self.assertEqual(len(client2.calls), result.chunk_count - 1)
        self.assertTrue(self.read(result.out_file).startswith("lan 1\n\nlan sau 1"))

    def _fake_pyannote(self, turns):
        def fake_run(cfg, wav, json_out, should_stop=None, on_progress=None):
            self.assertTrue(os.path.getsize(wav) > 0)
            if on_progress:
                on_progress(0.5, "embeddings")
            with open(json_out, "w", encoding="utf-8") as f:
                json.dump({"doan": [{"bat_dau": a, "ket_thuc": b, "nguoi_noi": s} for a, b, s in turns]}, f)
        return mock.patch.object(transcribe.diarization, "run_diarization", side_effect=fake_run)

    def test_pyannote_sends_map_and_maps_times_to_original(self):
        self.cfg.diarization_enabled = True
        self.cfg.diarization_method, self.cfg.delete_temp_when_done = "pyannote", False
        self.cfg.model = "gemini-3.8-flash"
        # Mac dinh lam muot gop moi nguoi hoi noi < 15 giay vao giang vien; ha nguong de giu cau hoi 10 giay.
        self.cfg.add_header, self.cfg.diarization_density_min_sec = True, 5
        # Luot noi tren audio DA LAM SACH: giang vien ca buoi, nguoi hoi o giay 20-30.
        turns = [(0, 20, "SPEAKER_01"), (20, 30, "SPEAKER_00"), (30, 48, "SPEAKER_01")]
        client = FakeClient(lambda i, kw: text("[00:01] Giảng viên: Mở đầu.\n\n[00:03] Người hỏi 1: Câu hỏi?"))
        progress = []
        with self._fake_pyannote(turns):
            result = transcribe.transcribe_single_file(self.cfg, self.audio, client,
                                                       report=lambda g, r, params: progress.append((g, r)))

        first_call = client.calls[0]
        self.assertEqual(first_call["model"], "gemini-3.8-flash")
        self.assertIn("Speakers in this clip: Giảng viên", first_call["prompt"])
        self.assertIn('"[03:15] Giảng viên: ..."', first_call["prompt"])
        self.assertIn("00:00.0 - ", first_call["ban_do"])
        self.assertTrue(any("Người hỏi 1" in l["ban_do"] for l in client.calls))

        tmp_dir = transcribe.temp_dir_for(self.cfg, self.audio)
        with open(os.path.join(tmp_dir, transcribe.CHUNK_LIST_FILE), encoding="utf-8") as f:
            items = json.load(f)
        tmap = transcribe.TimeMap(items["ban_do_thoi_gian"])
        content = self.read(result.out_file)
        self.assertIn("Người nói: Giảng viên", content.splitlines()[2])
        first_ts = transcribe.speaker.hh_mm_ss(tmap.to_original(items["doan"][0]["bat_dau_giay"] + 1))
        self.assertIn(f"[{first_ts}] Giảng viên: Mở đầu.", content)
        self.assertEqual(first_ts, "00:00:02")  # khoang lang dau file bi cat, moc van theo file goc
        self.assertEqual([g for g, _ in progress][0], "lam_sach")
        self.assertIn("nguoi_noi", {g for g, _ in progress})
        self.assertEqual(progress[-1][1], 1.0)
        self.assertEqual(sorted(r for _, r in progress), [r for _, r in progress])

    def test_pyannote_inlines_map_when_text_delivery(self):
        self.cfg.diarization_enabled, self.cfg.diarization_method = True, "pyannote"
        self.cfg.diarization_map_delivery, self.cfg.diarization_timestamps = config.DELIVERY_TEXT, False
        self.cfg.model = "gemini-3.8-flash"
        client = FakeClient(lambda i, kw: text("Giảng viên: A"))
        with self._fake_pyannote([(0, 48, "S0")]):
            result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertIn("00:00.0", client.calls[0]["attached_text"])
        self.assertNotIn("square brackets", client.calls[0]["prompt"])
        self.assertTrue(self.read(result.out_file).startswith("Giảng viên: A\n\nGiảng viên: A"))

    def test_gemini_names_speakers_per_chunk(self):
        self.cfg.diarization_enabled, self.cfg.diarization_method = True, "gemini"

        def reply(i, kw):
            self.assertEqual(kw, {"model": "gemini-3.5-transcribe", "diarize": True, "word_timestamps": True})
            # Doan nao cung: spk_2 noi lau (giang vien), spk_1 hoi mot cau ngan truoc.
            return words([("Hỏi", "spk_1", 0.0, 0.5), ("gì?", "spk_1", 0.5, 1.0),
                          ("Trả", "spk_2", 1.5, 2.0), ("lời", "spk_2", 2.0, 6.0)])

        result = transcribe.transcribe_single_file(self.cfg, self.audio, FakeClient(reply))
        blocks = self.read(result.out_file).split("\n\n")
        self.assertRegex(blocks[0], r"^\[00:00:0\d\] Người hỏi 1: Hỏi gì\?$")
        self.assertRegex(blocks[1], r"^\[00:00:0\d\] Giảng viên: Trả lời$")
        self.assertEqual(list(result.minutes_per_speaker), ["Giảng viên", "Người hỏi 1"])

    def test_hybrid_assigns_names_from_pyannote(self):
        self.cfg.diarization_enabled, self.cfg.diarization_method = True, config.METHOD_HYBRID
        self.cfg.diarization_smooth = False
        self.cfg.diarization_paragraph_template = "{speaker} ({time}): {text}"
        client = FakeClient(lambda i, kw: words([("một", None, 0.0, 1.0), ("hai", None, 5.0, 6.0)]))
        with self._fake_pyannote([(0, 4, "A"), (4, 100, "B")]):
            result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual(client.calls[0]["word_timestamps"], True)
        content = self.read(result.out_file)
        # Doan 1: "một" (0-1) thuoc A, "hai" (5-6) thuoc B nguoi noi lau nhat -> Giang vien.
        self.assertRegex(content, r"^Người hỏi 1 \(00:00:0\d\): một\n\nGiảng viên \(00:00:\d\d\): hai")
        self.assertEqual(len(re.findall("Người hỏi 1", content)), 1)


class TestAutoSwitchModel(TestTranscribe):
    """Loi that ngay 2026-09-17: het han muc ngay, high demand, Input blocked."""

    # Khong chay lai cac test cua lop cha.
    test_no_speakers_writes_next_to_source_crlf_bom = test_output_dir_and_template = None
    test_resume_after_error_does_not_resend_done_chunks = None
    test_pyannote_sends_map_and_maps_times_to_original = test_pyannote_inlines_map_when_text_delivery = None
    test_gemini_names_speakers_per_chunk = test_hybrid_assigns_names_from_pyannote = None

    def test_daily_quota_locks_model_and_switches_to_fallback(self):
        error = ga.GoogleAIError("HTTP 429: Quota exceeded ... limit: 25", ga.ERR_QUOTA, 429)
        error.is_daily = True
        client = FakeClient(lambda i, kw: error if kw["model"] == "gemini-3.5-transcribe" and i >= 2
                            else text(f"{kw['model']} {i}"))
        result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        models = [l["model"] for l in client.calls]
        self.assertEqual(models[:3], ["gemini-3.5-transcribe", "gemini-3.5-transcribe", "gemini-3.5-flash"])
        self.assertTrue(all(m == "gemini-3.5-flash" for m in models[3:]))   # da khoa: khong thu lai
        key, high, reason, _ = client.tracker.lock_status("gemini-3.5-transcribe")
        self.assertEqual((key, reason), (True, quota.LOCK_DAILY_QUOTA))
        self.assertEqual(high, quota.next_daily_reset(time.time()))
        self.assertEqual(result.models["gemini-3.5-transcribe"], 1)
        # Model du phong da nang nhan prompt.txt, model *-transcribe thi khong.
        self.assertIsNone(client.calls[0]["prompt"])
        self.assertTrue(client.calls[2]["prompt"])
        self.assertEqual(client.calls[2]["max_attempts"], self.cfg.retries_before_switch)

    def test_empty_transcript_retries_with_another_model(self):
        """
        Loi that 2026-09-18: gemini-3.5-flash nhan 16k token audio roi tra ve ban go chu RONG.
        Truoc day app chi ghi WARNING va bo qua -> mat han 10 phut bai giang, lai con nho ket qua
        rong nen chay lai cung khong cuu duoc. Nay phai thu lai bang model khac.
        """
        client = FakeClient(lambda i, kw: text("") if kw["model"] == "gemini-3.5-transcribe"
                            else text(f"Co chu {i}."))
        result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        models = [l["model"] for l in client.calls]
        # Moi doan: goi model chinh (rong) roi goi lai model du phong.
        self.assertEqual(models[0], "gemini-3.5-transcribe")
        self.assertEqual(models[1], "gemini-3.5-flash")
        self.assertEqual(len(client.calls), 2 * result.chunk_count)
        # Ban go chu khong duoc mat doan nao.
        content = self.read(result.out_file)
        self.assertIn("Co chu", content)
        self.assertEqual(result.models.get("gemini-3.5-transcribe"), None)

    def test_empty_result_is_not_cached(self):
        """Nho ket qua rong = chay lai van bo qua doan do vinh vien."""
        client = FakeClient(lambda i, kw: text(""))
        self.cfg.auto_switch_model = False
        transcribe.transcribe_single_file(self.cfg, self.audio, client)
        first_calls = len(client.calls)
        self.assertGreater(first_calls, 0)
        folder = transcribe.temp_dir_for(self.cfg, self.audio)
        if os.path.isdir(folder):
            self.assertEqual([t for t in os.listdir(folder) if t.endswith(".json")], [])
        # Chay lai: phai goi Google lai chu khong doc cache rong.
        self.cfg.on_conflict = "ghi_de"
        transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual(len(client.calls), 2 * first_calls)

    def test_filter_blocking_one_chunk_switches_model_for_that_chunk_only(self):
        self.cfg.model = "gemini-3.8-flash"
        blocked = ga.GoogleAIError("HTTP 400: Input blocked: This request was blocked by Gemini's filters.",
                                   ga.ERR_BLOCKED, 400)
        client = FakeClient(
            lambda i, kw: blocked if kw["model"] == "gemini-3.8-flash" and i == 1 else text(kw["model"]))
        result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual([l["model"] for l in client.calls][:3],
                         ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.8-flash"])
        self.assertFalse(client.tracker.is_locked("gemini-3.8-flash"))
        self.assertTrue(self.read(result.out_file).startswith("gemini-3.5-flash\n\ngemini-3.8-flash"))

    def test_overload_locks_briefly_and_keeps_fallback(self):
        self.cfg.model, self.cfg.return_to_main_model = "gemini-3.8-flash", False
        overloaded = ga.GoogleAIError("HTTP 500: gemini-3.8-flash is currently experiencing high demand",
                                      ga.ERR_OVERLOAD, 500)
        client = FakeClient(lambda i, kw: overloaded if kw["model"] == "gemini-3.8-flash" else text("ok"))
        transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual([l["model"] for l in client.calls][:2], ["gemini-3.8-flash", "gemini-3.5-flash"])
        self.assertTrue(all(l["model"] == "gemini-3.5-flash" for l in client.calls[1:]))
        self.assertEqual(client.tracker.lock_status("gemini-3.8-flash")[2], quota.LOCK_OVERLOADED)

    def test_overload_lock_off_still_switches_for_current_chunk(self):
        self.cfg.model, self.cfg.overload_lock_minutes = "gemini-3.8-flash", 0
        overloaded = ga.GoogleAIError("HTTP 500: high demand", ga.ERR_OVERLOAD, 500)
        client = FakeClient(lambda i, kw: overloaded if kw["model"] == "gemini-3.8-flash" and i == 1 else text("ok"))
        transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual([l["model"] for l in client.calls][:3], ["gemini-3.8-flash", "gemini-3.5-flash",
                                                                  "gemini-3.8-flash"])
        self.assertFalse(client.tracker.is_locked("gemini-3.8-flash"))

    def test_filter_blocks_every_model_fails_file_but_not_queue(self):
        self.cfg.model, self.cfg.fallback_models = "gemini-3.8-flash", ("gemini-3.5-flash",)
        blocked = ga.GoogleAIError("HTTP 400: Input blocked", ga.ERR_BLOCKED, 400)
        client = FakeClient(lambda i, kw: blocked)
        with self.assertRaises(ga.GoogleAIError) as ctx:
            transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertEqual(ctx.exception.kind, ga.ERR_BLOCKED)
        self.assertFalse(ctx.exception.stop_queue)
        self.assertEqual(len(client.calls), 2)

    def test_all_models_locked_long_stops_queue(self):
        self.cfg.diarization_enabled, self.cfg.diarization_method = True, "gemini"     # chi co mot model *-transcribe
        client = FakeClient(lambda i, kw: text("x"))
        client.tracker = quota.QuotaTracker(None)
        client.tracker.lock("gemini-3.5-transcribe", time.time() + 5 * 3600, quota.LOCK_DAILY_QUOTA, "429")
        with self.assertRaises(ga.GoogleAIError) as ctx:
            transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertTrue(ctx.exception.stop_queue)
        self.assertIn("gemini-3.5-transcribe", str(ctx.exception))
        self.assertEqual(client.calls, [])

    def test_short_lock_waits_then_continues(self):
        self.cfg.diarization_enabled, self.cfg.diarization_method = True, "gemini"
        client = FakeClient(lambda i, kw: text("x"))
        client.tracker = quota.QuotaTracker(None)
        client.tracker.lock("gemini-3.5-transcribe", time.time() + 90, quota.LOCK_OVERLOADED, "500")
        with mock.patch.object(ga, "sleep", side_effect=lambda sec, should_stop=None:
                               client.tracker.unlock("gemini-3.5-transcribe")) as sleep:
            transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertGreaterEqual(sleep.call_args[0][0], 90)
        self.assertTrue(client.calls)

    def test_reaching_daily_quota_locks_before_sending(self):
        self.cfg.model_quotas = {"gemini-3.5-transcribe": (0, 0, 1)}
        client = FakeClient(lambda i, kw: text(kw["model"]))
        client.tracker = quota.QuotaTracker(None)
        client.tracker.record_request("gemini-3.5-transcribe")   # Client that tu ghi; may gia thi ghi tay
        transcribe.transcribe_single_file(self.cfg, self.audio, client)
        self.assertTrue(all(l["model"] == "gemini-3.5-flash" for l in client.calls))
        self.assertEqual(client.tracker.lock_status("gemini-3.5-transcribe")[2], quota.LOCK_REACHED_DAILY)

    def test_model_method_mismatch_fails_immediately(self):
        self.cfg.diarization_enabled, self.cfg.diarization_method = True, "pyannote"    # model mac dinh la *-transcribe
        with mock.patch.object(transcribe, "prepare_chunks") as prepare:
            with self.assertRaises(config.ConstraintError):
                transcribe.transcribe_single_file(self.cfg, self.audio, FakeClient(lambda i, kw: text("x")))
        prepare.assert_not_called()


class ServerByModel:
    """Gia lap Gemini API cho Client THAT: moi model tra loi theo kich ban rieng (danh sach, lay lan luot)."""

    def __init__(self, script: dict):
        self.script = {m: list(items) for m, items in script.items()}
        self.models = []

    def __call__(self, req, timeout=None):
        import io
        import urllib.error
        from test_google_ai import FakeResponse, headers
        url = req.full_url
        if url.endswith("/upload/v1beta/files"):
            return FakeResponse({}, hdr=headers(X_Goog_Upload_URL="https://upload.example/abc"))
        if url == "https://upload.example/abc":
            return FakeResponse({"file": {"name": "files/f1", "uri": "https://g/files/f1", "mimeType": "audio/flac",
                                          "state": "ACTIVE"}})
        if url.endswith("/interactions"):
            model = json.loads(req.data)["model"]
            self.models.append(model)
            items = self.script[model]
            result = items.pop(0) if len(items) > 1 else items[0]
            if isinstance(result, tuple):
                code, message = result
                raise urllib.error.HTTPError(url, code, "loi", headers(), io.BytesIO(json.dumps(
                    {"error": {"code": code, "message": message}}).encode()))
            return FakeResponse(text(f"{model}: {result}"))
        return FakeResponse({})


class TestReplayRealLog(TestTranscribe):
    """Chuoi loi that trong data\\logs\\guzz.log ngay 2026-09-17, chay qua Client that (chi gia HTTP)."""

    test_no_speakers_writes_next_to_source_crlf_bom = test_output_dir_and_template = None
    test_resume_after_error_does_not_resend_done_chunks = None
    test_pyannote_sends_map_and_maps_times_to_original = test_pyannote_inlines_map_when_text_delivery = None
    test_gemini_names_speakers_per_chunk = test_hybrid_assigns_names_from_pyannote = None

    OUT_OF_25_REQUESTS = (429, "You exceeded your current quota, please check your plan and billing details.\n"
                          "* Quota exceeded for metric: generativelanguage.googleapis.com/"
                          "generate_content_free_tier_requests, limit: 25, model: gemini-3.5-transcribe\n"
                          "Please retry in 27.888016836s.")
    HIGH_DEMAND = (500, "gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually "
                        "temporary. Please try again later.")
    INPUT_BLOCKED = (400, "Input blocked: This request was blocked by Gemini's filters. They can occasionally "
                          "trigger by mistake on safe coding, security, or biology-related queries.")

    def setUp(self):
        super().setUp()
        ga._LIMITERS_BY_MODEL.clear()
        self.cfg.chunk_minutes = 0.25          # du doan de thay ca luc doi model lan luc giu model
        self.tracker = quota.QuotaTracker(None)

    def run_pipeline(self, script):
        server = ServerByModel(script)
        client = ga.Client("K", opener=server, tracker=self.tracker)
        with mock.patch.object(ga, "sleep"):
            result = transcribe.transcribe_single_file(self.cfg, self.audio, client)
        return result, server.models

    def test_daily_quota_then_high_demand_moves_to_flash_lite(self):
        self.cfg.fallback_models = ("gemini-3.8-flash", "gemini-3.5-flash-lite")
        result, models = self.run_pipeline({
            "gemini-3.5-transcribe": ["ok", self.OUT_OF_25_REQUESTS],
            "gemini-3.8-flash": [self.HIGH_DEMAND],
            "gemini-3.5-flash-lite": ["ok"],
        })
        self.assertGreaterEqual(result.chunk_count, 3)
        # Doan 1 transcribe; doan 2: 429 han muc NGAY -> khong thu lai; 3.8-flash qua tai thu 2 lan -> flash-lite.
        self.assertEqual(models[:5], ["gemini-3.5-transcribe", "gemini-3.5-transcribe", "gemini-3.8-flash",
                                      "gemini-3.8-flash", "gemini-3.5-flash-lite"])
        # Cac doan sau khong goi lai model da khoa.
        self.assertEqual(set(models[5:]), {"gemini-3.5-flash-lite"})
        self.assertEqual(self.tracker.lock_status("gemini-3.5-transcribe")[2], quota.LOCK_DAILY_QUOTA)
        self.assertEqual(self.tracker.lock_status("gemini-3.8-flash")[2], quota.LOCK_OVERLOADED)
        self.assertEqual(self.tracker.learned_limits("gemini-3.5-transcribe"), {"rpd": 25})
        self.assertEqual(result.models, {"gemini-3.5-transcribe": 1, "gemini-3.5-flash-lite": result.chunk_count - 1})
        event_kinds = [s["loai"] for s in self.tracker.snapshot()["su_kien"]]
        self.assertIn(quota.EVENT_SWITCH_MODEL, event_kinds)

    def test_input_blocked_does_not_stop_file(self):
        self.cfg.model, self.cfg.fallback_models = "gemini-3.8-flash", ("gemini-3.5-flash-lite",)
        self.cfg.diarization_enabled, self.cfg.diarization_method = False, "pyannote"
        result, models = self.run_pipeline({
            "gemini-3.8-flash": ["ok", self.INPUT_BLOCKED, "ok"],
            "gemini-3.5-flash-lite": ["ok"],
        })
        self.assertEqual(models[:4], ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite",
                                      "gemini-3.8-flash"])
        self.assertFalse(self.tracker.is_locked("gemini-3.8-flash"))
        self.assertIn("gemini-3.5-flash-lite: ok", self.read(result.out_file))
        self.assertEqual(self.tracker.snapshot()["model"]["gemini-3.8-flash"]["dem_loi"], {"bi_chan": 1})


if __name__ == "__main__":
    unittest.main()
