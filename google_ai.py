"""
google_ai.py
Goi Google AI Studio (Gemini API) bang REST, chi dung thu vien chuan (urllib).
Lay tu GoogleAITranscribe, them:
  - gui kem mot file van ban (ban do nguoi noi) canh file audio;
  - model *-transcribe: che do tu tach nguoi noi (diarization_mode) va moc thoi
    gian tung tu (timestamp_granularities), doc ket qua tu cac annotation word_info.

Moi doan audio di qua 3 buoc:
    (1) Files API        : POST /upload/v1beta/files (resumable: start roi upload, finalize)
    (2) Interactions API : POST /v1beta/interactions voi audio (+ file kem) vua tai len
    (3) Files API        : DELETE /v1beta/files/... (neu bat delete_remote_file)

Hai kieu model:
    *-transcribe (vd gemini-3.5-transcribe): chi nhan audio + transcription_config
        (che do smart/verbatim, ma ngon ngu, tu vung, tach nguoi noi, moc tung tu).
        Khong nhan prompt, khong nhan file kem. Tach nguoi noi / moc tung tu bat
        buoc verbatim va khong dung duoc tu vung (Google tra 400).
    model da nang (vd gemini-3.8-flash): gui prompt + audio (+ file van ban).

Phan loai loi (GoogleAIError.loai):
    ERR_TEMPORARY : mang, 408                   -> thu lai, het so lan thi bao file loi
    ERR_OVERLOAD  : 5xx (high demand...)        -> thu lai, roi doi model du phong (transcribe.py)
    ERR_QUOTA  : 429 RESOURCE_EXHAUSTED      -> han muc phut: cho roi thu lai; han muc ngay: khong
                                                  thu lai, khoa model toi luc Google tinh lai, doi model
    ERR_BLOCKED  : 400 "Input blocked" (bo loc) -> doi model du phong cho rieng doan do
    ERR_MODEL    : 404 model khong ton tai      -> khoa model, doi model du phong
    ERR_CONFIG : 400/401/403 khac            -> API key hay tham so sai; dung ca hang doi
    ERR_OTHER     : model bao that bai...       -> file loi

API key KHONG nam trong config.txt. Thu tu tim:
    1. %LOCALAPPDATA%\\Guzz\\api_key.txt (trang Google AI cua app ghi vao day)
    2. bien moi truong GEMINI_API_KEY, roi GOOGLE_API_KEY
    3. key da luu boi GoogleAITranscribe (%LOCALAPPDATA%\\GoogleAITranscribe\\api_key.txt)
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("Guzz")

API_ROOT = "https://generativelanguage.googleapis.com"
VERSION = "v1beta"

ERR_TEMPORARY = "tam_thoi"
ERR_OVERLOAD = "qua_tai"
ERR_QUOTA = "han_muc"
ERR_BLOCKED = "bi_chan"
ERR_MODEL = "model"
ERR_CONFIG = "cau_hinh"
ERR_OTHER = "khac"

# Loi rieng cua mot model: con model du phong thi doi sang model khac thay vi bao file loi.
MODEL_FALLBACK_ERRORS = (ERR_OVERLOAD, ERR_QUOTA, ERR_BLOCKED, ERR_MODEL)

ENV_API_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")

_MIME = {
    ".flac": "audio/flac",
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".ogg": "audio/ogg",
    ".m4a": "audio/m4a",
    ".aac": "audio/aac",
    ".txt": "text/plain",
    ".json": "application/json",
}

_MAX_RETRY_WAIT_SEC = 300


@dataclass
class QuotaViolation:
    """Mot dong "Quota exceeded for metric: ..., limit: 25, model: ..." trong loi 429."""
    metric: str = ""
    limit: int = 0
    model: str = ""
    quota_id: str = ""

    @property
    def is_token(self) -> bool:
        return "token" in (self.metric + " " + self.quota_id).lower()

    @property
    def unit(self) -> str:
        """'ngay' / 'phut' neu Google noi ro (quotaId ...PerDay... / ...PerMinute...), khong thi ''."""
        s = (self.quota_id + " " + self.metric).lower()
        if "perday" in s or "per_day" in s:
            return "ngay"
        if "perminute" in s or "per_minute" in s:
            return "phut"
        return ""


class GoogleAIError(Exception):
    def __init__(self, message: str, kind: str = ERR_OTHER, http_status: int | None = None,
                 retry_after: float = 0.0, violations: list[QuotaViolation] | None = None,
                 stop_queue: bool | None = None):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status
        self.retry_after = retry_after
        self.violations = list(violations or [])
        # Loi 429 het han muc trong ngay (Client doan ra): thu lai vo ich.
        self.is_daily = False
        # True = loi se lap lai o moi file (key sai, moi model deu khoa lau): dung ca hang doi.
        self.stop_queue = kind == ERR_CONFIG if stop_queue is None else stop_queue

    @property
    def is_retryable(self) -> bool:
        return self.kind in (ERR_TEMPORARY, ERR_OVERLOAD) or (self.kind == ERR_QUOTA and not self.is_daily)


class Stopped(Exception):
    """Nguoi dung bam Dung giua chung. Khong phai loi."""


# --------------------------------------------------------------------------
#  API KEY
# --------------------------------------------------------------------------

def _profile_dir(app_name: str) -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, app_name)


def api_key_file_path() -> str:
    return os.path.join(_profile_dir("Guzz"), "api_key.txt")


def google_ai_transcribe_key_path() -> str:
    return os.path.join(_profile_dir("GoogleAITranscribe"), "api_key.txt")


def _read_key_file(p: str) -> str | None:
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def api_key_source() -> tuple[str | None, str | None]:
    """Tra ve (api_key, noi tim thay) hoac (None, None)."""
    p = api_key_file_path()
    key = _read_key_file(p)
    if key:
        return key, p
    for var in ENV_API_KEYS:
        key = (os.environ.get(var) or "").strip()
        if key:
            return key, var
    p = google_ai_transcribe_key_path()
    key = _read_key_file(p)
    if key:
        return key, p
    return None, None


def get_api_key() -> str | None:
    return api_key_source()[0]


def save_api_key(key: str):
    """Ghi key vao file rieng trong ho so nguoi dung. Key rong = xoa file."""
    p = api_key_file_path()
    key = (key or "").strip()
    if not key:
        try:
            os.remove(p)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(key)
    os.replace(tmp, p)


def mask_api_key(key: str | None) -> str:
    if not key:
        return ""
    return key[:4] + "…" + key[-4:] if len(key) > 10 else "…"


# --------------------------------------------------------------------------
#  TIEN ICH
# --------------------------------------------------------------------------

def guess_mime(path: str) -> str:
    return _MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def is_transcribe_model(model: str) -> bool:
    return "transcribe" in (model or "").lower()


def sleep(seconds: float, should_stop=None):
    """Ngu tung giay mot de nut Dung co tac dung ngay ca khi dang cho thu lai."""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if should_stop is not None and should_stop():
            raise Stopped()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(1.0, remaining))


def _to_seconds(raw) -> float:
    """'30s', '1.5s', 30, {"seconds": 1, "nanos": 5e8} -> so giay."""
    if isinstance(raw, dict):
        try:
            return float(raw.get("seconds") or 0) + float(raw.get("nanos") or 0) / 1e9
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(re.sub(r"[^0-9.]", "", str(raw)) or 0)
    except ValueError:
        return 0.0


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        raise GoogleAIError("Google AI tra ve du lieu khong phai JSON: "
                            + body[:200].decode("utf-8", "replace"), ERR_TEMPORARY) from None
    return data if isinstance(data, dict) else {}


_VIOLATION_IN_MESSAGE = re.compile(
    r"Quota exceeded for metric:\s*([^\s,]+)\s*,\s*limit:\s*(\d+)(?:\s*,\s*model:\s*([^\s,]+))?", re.IGNORECASE)
_BLOCKED_WORDS = ("blocked", "prohibited_content", "blocklist")


def parse_violations(message: str, detail_items: list) -> list[QuotaViolation]:
    """Cac han muc bi vuot: tu QuotaFailure trong details, khong co thi doc trong message."""
    result = []
    for details in detail_items or []:
        if not isinstance(details, dict):
            continue
        for v in details.get("violations") or []:
            if not isinstance(v, dict) or not (v.get("quotaMetric") or v.get("quotaId")):
                continue
            dims = v.get("quotaDimensions") if isinstance(v.get("quotaDimensions"), dict) else {}
            try:
                limit = int(float(v.get("quotaValue") or 0))
            except (TypeError, ValueError):
                limit = 0
            result.append(QuotaViolation(str(v.get("quotaMetric") or ""), limit, str(dims.get("model") or ""),
                                         str(v.get("quotaId") or "")))
    if not result:
        for m in _VIOLATION_IN_MESSAGE.finditer(message or ""):
            result.append(QuotaViolation(m.group(1), int(m.group(2)), (m.group(3) or "").rstrip(".")))
    return result


def error_from_http(code: int, body: bytes, headers=None) -> GoogleAIError:
    """Dich mot phan hoi HTTP loi thanh GoogleAIError, kem thoi gian nen cho (neu Google bao)."""
    message, status, wait, detail_items = "", "", 0.0, []
    try:
        data = json.loads((body or b"").decode("utf-8", "replace") or "{}")
        err = data.get("error", data) if isinstance(data, dict) else {}
        if not isinstance(err, dict):
            err = {"message": str(err)}
        message = str(err.get("message") or "")
        status = str(err.get("status") or "")
        detail_items = err.get("details") if isinstance(err.get("details"), list) else []
        for details in detail_items:
            if not isinstance(details, dict):
                continue
            if details.get("retryDelay"):
                wait = max(wait, _to_seconds(details["retryDelay"]))
            if details.get("reason"):
                status = f"{status} {details['reason']}".strip()
    except ValueError:
        message = (body or b"")[:300].decode("utf-8", "replace")
    if headers is not None and headers.get("Retry-After"):
        wait = max(wait, _to_seconds(headers.get("Retry-After")))
    # Loi 429 cua Interactions API khong co RetryInfo trong details, chi ghi
    # "Please retry in 17.099322891s." trong message.
    m = re.search(r"retry in\s+([\d.]+)\s*s", message, re.IGNORECASE)
    if m:
        wait = max(wait, _to_seconds(m.group(1)))

    describe = f"HTTP {code}" + (f" {status}" if status else "") + (f": {message}" if message else "")
    violations = []
    text = f"{status} {message}".lower()
    if code == 429:
        kind = ERR_QUOTA
        violations = parse_violations(message, detail_items)
    elif code >= 500:
        kind = ERR_OVERLOAD
    elif code == 408:
        kind = ERR_TEMPORARY
    elif code == 400 and any(t in text for t in _BLOCKED_WORDS):
        # Loi that 2026-09-17 voi gemini-3.8-flash: "Input blocked: This request was blocked by
        # Gemini's filters..." Chi rieng yeu cau do bi chan, model van dung duoc.
        kind = ERR_BLOCKED
    elif code == 404 and "model" in text:
        kind = ERR_MODEL
    elif code in (400, 401, 403, 404):
        kind = ERR_CONFIG
    else:
        kind = ERR_OTHER
    return GoogleAIError(describe, kind, code, wait, violations)


def _model_outputs(response: dict):
    for step in response.get("steps") or []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for content in step.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "text":
                yield content


def extract_text(response: dict) -> str:
    """Lay chu tu mot Interaction: cac noi dung text trong buoc model_output."""
    if isinstance(response.get("output_text"), str):
        return response["output_text"]
    return "".join(nd["text"] for nd in _model_outputs(response) if nd.get("text"))


def extract_words(response: dict) -> list[dict]:
    """
    Cac tu co moc thoi gian (annotation type word_info) cua model *-transcribe:
        [{"tu", "nguoi_noi" (hoac None), "bat_dau", "ket_thuc"}, ...] theo thu tu noi.
    Moc tinh bang giay tu dau doan audio gui len.
    """
    words = []
    for nd in _model_outputs(response):
        for annotation in nd.get("annotations") or []:
            if not isinstance(annotation, dict) or annotation.get("type") != "word_info":
                continue
            text = str(annotation.get("text") or "").strip()
            if not text:
                continue
            start = _to_seconds(annotation.get("start_offset"))
            end = max(start, _to_seconds(annotation.get("end_offset")))
            words.append({"tu": text, "nguoi_noi": annotation.get("speaker") or None,
                          "bat_dau": round(start, 3), "ket_thuc": round(end, 3)})
    return words


def check_status(response: dict) -> dict:
    """Nem GoogleAIError neu Interaction khong xong. 'incomplete' ma co chu thi van nhan."""
    status = str(response.get("status") or "completed").lower()
    if status == "completed":
        return response

    details = "; ".join(
        str(e.get("message") or e.get("code") or e) if isinstance(e, dict) else str(e)
        for e in response.get("errors") or []
    )
    if status == "incomplete" and extract_text(response).strip():
        log.warning("   Google AI tra ve ket qua chua tron ven (status incomplete%s). "
                    "Van giu phan da co.", f": {details}" if details else "")
        return response
    if status in ("in_progress", "queued"):
        kind = ERR_TEMPORARY
    elif any(t in f"{status} {details}".lower() for t in _BLOCKED_WORDS):
        kind = ERR_BLOCKED
    else:
        kind = ERR_OTHER
    raise GoogleAIError(f"Google AI bao viec go chu '{status}'"
                        + (f": {details}" if details else ""), kind)


def parse_response(response: dict) -> str:
    return extract_text(check_status(response))


def build_request(cfg, file_uri: str, mime: str, prompt: str | None = None, *,
                  model: str | None = None, diarize: bool = False, word_timestamps: bool = False,
                  document: tuple[str, str] | None = None, attached_text: str | None = None) -> dict:
    """
    ch: Config (config.py), chi doc cac truong cua muc [GOOGLE_AI].
    model: mac dinh cfg.model. document: (uri, mime) cua file van ban tai len kem.
    attached_text: chen vao cuoi prompt (thay cho document).
    diarize / word_timestamps: chi co nghia voi model *-transcribe.
    """
    model = model or cfg.model
    audio_part = {"type": "audio", "uri": file_uri, "mime_type": mime}
    request = {"model": model}
    if is_transcribe_model(model):
        mode = {"type": cfg.transcribe_mode or "smart"}
        timestamps = diarize or word_timestamps
        if timestamps:
            # Google: smart khong di cung diarization / timestamps.
            mode["type"] = "verbatim"
            if diarize:
                mode["diarization_mode"] = "speaker"
            mode["timestamp_granularities"] = ["word"]
        transcription_config = {"mode": mode}
        if cfg.languages:
            transcription_config["language_codes"] = list(cfg.languages)
        # Google: custom_vocabulary khong di cung diarization / timestamps.
        if cfg.vocabulary and not timestamps:
            transcription_config["custom_vocabulary"] = list(cfg.vocabulary)
        request["input"] = [audio_part]
        request["generation_config"] = {"transcription_config": transcription_config}
    else:
        content = (prompt or "Transcribe this audio.").strip()
        if cfg.languages:
            content += f"\nSpoken language(s): {', '.join(cfg.languages)}."
        if cfg.vocabulary:
            content += f"\nTerms that may appear: {', '.join(cfg.vocabulary)}."
        if attached_text:
            content += "\n\nSPEAKER MAP:\n" + attached_text.strip()
        request["input"] = [{"type": "text", "text": content}, audio_part]
        if document:
            request["input"].append({"type": "document", "uri": document[0], "mime_type": document[1]})
    if not cfg.store_on_server:
        request["store"] = False
    return request


def parse_input_tokens(response: dict) -> int:
    """So token dau vao Google tinh cho mot Interaction, 0 neu phan hoi khong co."""
    usage = response.get("usage") or response.get("usageMetadata") or {}
    for field_name in ("total_input_tokens", "input_tokens", "promptTokenCount"):
        try:
            num = int(usage.get(field_name) or 0)
        except (TypeError, ValueError):
            num = 0
        if num > 0:
            return num
    return 0


# --------------------------------------------------------------------------
#  DIEU TIET (han muc token / yeu cau moi phut, rieng tung model)
# --------------------------------------------------------------------------

class RateLimiter:
    """
    Giu nhip gui de khong vuot han muc token dau vao va so yeu cau MOI PHUT cua mot model
    (goi mien phi cua gemini-3.5-transcribe: 10000 token/phut).

    Cach lam: nho (luc gui, so token) cua cac lan gui trong 60 giay qua. So token
    lay tu "usage" trong phan hoi, va suy ra so token moi giay audio de uoc luong
    doan sau. Chua biet (doan dau, hoac phan hoi khong co usage) thi coi nhu lan
    gui do da dung het han muc ca phut, tuc la hai lan gui cach nhau >= 60 giay:
    cham hon mot chut nhung khong bao gio dinh 429.

    Moi model mot RateLimiter (model_rate_limiter), dung chung cho ca tien trinh: Google
    tinh han muc theo API key va theo model, nen doi sang model du phong thi khong phai
    cho han muc cua model cu.
    """

    WINDOW_SEC = 60.0
    MARGIN_SEC = 1.0

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._history: list[tuple[float, int]] = []
        self.tokens_per_audio_sec: float | None = None

    def _in_window(self, now: float) -> list[tuple[float, int]]:
        self._history = [(t, n) for t, n in self._history if now - t < self.WINDOW_SEC]
        return self._history

    def tokens_used(self) -> int:
        with self._lock:
            return sum(n for _, n in self._in_window(self.clock()))

    def request_count(self) -> int:
        """So yeu cau da gui trong 60 giay qua (ke ca yeu cau bi loi)."""
        with self._lock:
            return len(self._in_window(self.clock()))

    def estimate(self, audio_seconds: float | None, limit: int) -> int:
        if self.tokens_per_audio_sec and audio_seconds:
            # Them 10% phong khi doan nay nhieu tieng noi hon doan truoc.
            return int(self.tokens_per_audio_sec * audio_seconds * 1.1)
        return limit

    def wait_time(self, limit: int, expected: int) -> float:
        if limit <= 0:
            return 0.0
        with self._lock:
            now = self.clock()
            history = self._in_window(now)
            # Mot doan to hon ca han muc thi chi can cua so trong la gui (Google van nhan).
            excess = sum(n for _, n in history) + min(expected, limit) - limit
            if not history or excess <= 0:
                return 0.0
            freed = 0
            for t, n in history:
                freed += n
                if freed >= excess:
                    return max(0.0, t + self.WINDOW_SEC + self.MARGIN_SEC - now)
            return 0.0

    def request_wait_time(self, limit: int) -> float:
        """Cho bao lau de gui them mot yeu cau ma khong vuot limit yeu cau/phut."""
        if limit <= 0:
            return 0.0
        with self._lock:
            now = self.clock()
            history = self._in_window(now)
            surplus = len(history) - limit + 1
            if surplus <= 0:
                return 0.0
            return max(0.0, history[surplus - 1][0] + self.WINDOW_SEC + self.MARGIN_SEC - now)

    def record(self, sent_at: float, token_count: int, audio_seconds: float | None = None,
               actual: bool = True):
        with self._lock:
            self._history.append((sent_at, int(token_count)))
            self._history.sort()
            if actual and token_count > 0 and audio_seconds:
                self.tokens_per_audio_sec = token_count / audio_seconds


_LIMITERS_BY_MODEL: dict[str, RateLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def model_rate_limiter(model: str) -> RateLimiter:
    with _LIMITERS_LOCK:
        if model not in _LIMITERS_BY_MODEL:
            _LIMITERS_BY_MODEL[model] = RateLimiter()
        return _LIMITERS_BY_MODEL[model]


# --------------------------------------------------------------------------
#  MAY KHACH
# --------------------------------------------------------------------------

class Client:
    def __init__(self, api_key: str, timeout: float = 600, opener=None, limiter=None, tracker=None):
        self.api_key = api_key
        self.timeout = timeout
        # Cho phep test thay urlopen bang ham gia.
        self._opener = opener or urllib.request.urlopen
        # Test truyen mot RateLimiter (dong ho gia) dung cho moi model; binh thuong moi model mot cai.
        self._limiter = limiter
        # quota.QuotaTracker: ghi luot dung, loi, han muc Google bao. None = khong ghi.
        self.tracker = tracker
        self.last_token_count = 0

    def limiter_for(self, model: str) -> RateLimiter:
        return self._limiter or model_rate_limiter(model)

    def limit(self, cfg, model: str) -> tuple[int, int, int]:
        """(token/phut, yeu cau/phut, yeu cau/ngay) dang ap dung cho model."""
        if self.tracker is not None:
            h = self.tracker.limit(cfg, model)
            return h.tpm, h.rpm, h.rpd
        return cfg.quota_for(model)

    def _call(self, method: str, url: str, data: bytes | None = None, headers=None,
              json_body=None, timeout: float | None = None):
        h = {"x-goog-api-key": self.api_key}
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        request = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with self._opener(request, timeout=timeout or self.timeout) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            except Exception:
                body = b""
            raise error_from_http(e.code, body, e.headers) from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError,
                http.client.HTTPException) as e:
            reason = getattr(e, "reason", None) or e
            raise GoogleAIError(f"Khong ket noi duoc toi Google AI: {reason}", ERR_TEMPORARY) from None

    # ---------- Files API ----------

    def upload(self, path: str, mime: str | None = None) -> dict:
        mime = mime or guess_mime(path)
        with open(path, "rb") as f:
            data = f.read()

        _, headers, _ = self._call(
            "POST", f"{API_ROOT}/upload/{VERSION}/files",
            json_body={"file": {"display_name": os.path.basename(path)}},
            headers={
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(len(data)),
                "X-Goog-Upload-Header-Content-Type": mime,
            },
            timeout=60,
        )
        upload_url = headers.get("X-Goog-Upload-URL") if headers is not None else None
        if not upload_url:
            raise GoogleAIError("Google AI khong tra ve dia chi tai len (X-Goog-Upload-URL).",
                                ERR_TEMPORARY)

        _, _, body = self._call(
            "POST", upload_url, data=data,
            headers={
                "Content-Length": str(len(data)),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
        )
        file = _json(body).get("file") or {}
        if not file.get("name") or not file.get("uri"):
            raise GoogleAIError("Tai len xong nhung Google AI khong tra ve ten/uri cua file.",
                                ERR_TEMPORARY)
        return file

    def wait_file_ready(self, file: dict, max_seconds: float = 300, should_stop=None) -> dict:
        deadline = time.monotonic() + max_seconds
        while str(file.get("state") or "ACTIVE").upper() == "PROCESSING":
            if time.monotonic() > deadline:
                raise GoogleAIError(f"File {file.get('name')} van dang xu ly sau "
                                    f"{max_seconds:.0f} giay.", ERR_TEMPORARY)
            sleep(2, should_stop)
            _, _, body = self._call("GET", f"{API_ROOT}/{VERSION}/{file['name']}", timeout=60)
            file = _json(body) or file
        if str(file.get("state") or "").upper() == "FAILED":
            raise GoogleAIError(f"Google AI khong xu ly duoc file {file.get('name')}.", ERR_OTHER)
        return file

    def delete_file(self, name: str):
        try:
            self._call("DELETE", f"{API_ROOT}/{VERSION}/{name}", timeout=60)
        except GoogleAIError as e:
            # Khong xoa duoc thi Google cung tu xoa sau 48 gio, khong dang de dung viec.
            log.warning("   Khong xoa duoc %s tren Google AI (%s).", name, e)

    # ---------- Models ----------

    def list_models(self) -> list[str]:
        names, token = [], ""
        while True:
            url = f"{API_ROOT}/{VERSION}/models?pageSize=1000"
            if token:
                url += "&pageToken=" + urllib.parse.quote(token)
            data = _json(self._call("GET", url, timeout=30)[2])
            for m in data.get("models") or []:
                n = str(m.get("name") or "")
                names.append(n[len("models/"):] if n.startswith("models/") else n)
            token = data.get("nextPageToken")
            if not token:
                return [t for t in names if t]

    # ---------- Han muc ----------

    def quota_wait_time(self, cfg, model: str, audio_seconds: float | None) -> float:
        """Phai cho bao lau truoc khi gui mot doan cho model (han muc token/phut va yeu cau/phut)."""
        tpm, rpm, _ = self.limit(cfg, model)
        limiter = self.limiter_for(model)
        return max(limiter.wait_time(tpm, limiter.estimate(audio_seconds, tpm)), limiter.request_wait_time(rpm))

    def _wait(self, model: str, reason: str, sec: float, should_stop, details: str = ""):
        """Ngu, dong thoi bao cho trang Han muc biet dang cho gi, toi luc nao."""
        if self.tracker is not None:
            self.tracker.set_waiting(model, reason, self.tracker.clock() + sec, details)
        try:
            sleep(sec, should_stop)
        finally:
            if self.tracker is not None:
                self.tracker.clear_waiting()

    def _wait_for_quota(self, cfg, model: str, audio_seconds: float | None, should_stop):
        tpm, rpm, _ = self.limit(cfg, model)
        limiter = self.limiter_for(model)
        expected = limiter.estimate(audio_seconds, tpm)
        token_wait = limiter.wait_time(tpm, expected)
        request_wait = limiter.request_wait_time(rpm)
        if token_wait <= 0 and request_wait <= 0:
            return
        if token_wait >= request_wait:
            log.info("   Cho %.0f giay cho khoi vuot han muc %d token/phut cua %s (60 giay qua da dung "
                     "%d token, doan nay uoc %s token).", token_wait, tpm, model, limiter.tokens_used(),
                     expected if limiter.tokens_per_audio_sec else "chua ro")
            self._wait(model, "tpm", token_wait, should_stop, f"{tpm}")
        else:
            log.info("   Cho %.0f giay cho khoi vuot han muc %d yeu cau/phut cua %s.", request_wait, rpm, model)
            self._wait(model, "rpm", request_wait, should_stop, f"{rpm}")

    def _handle_429(self, e: GoogleAIError, model: str):
        """Doan loi 429 la het han muc theo ngay hay theo phut; ghi nho han muc Google bao."""
        requests_60s = self.limiter_for(model).request_count()
        for v in e.violations:
            unit = v.unit
            if not unit:
                # "generate_content_free_tier_requests, limit: 25" khong noi phut hay ngay. Trong 60 giay
                # qua gui chua toi 25 yeu cau thi khong the la han muc phut: la han muc ngay (loi that
                # 2026-09-17, app gui moi phut mot doan). Token thi Google gioi han theo phut.
                unit = "phut" if v.is_token or not v.limit or requests_60s >= v.limit else "ngay"
            if unit == "ngay":
                e.is_daily = True
            if self.tracker is not None and v.limit > 0:
                field_name = ("tpm" if unit == "phut" else "") if v.is_token else ("rpm" if unit == "phut" else "rpd")
                if field_name:
                    self.tracker.learn_quota(v.model or model, field_name, v.limit)

    def _record_error(self, model: str, e: GoogleAIError):
        if self.tracker is not None:
            self.tracker.record_error(model, "han_muc_ngay" if e.is_daily else e.kind, str(e))

    # ---------- Go chu ----------

    def _transcribe_once(self, audio_path: str, cfg, prompt, should_stop, audio_seconds,
                         options: dict, attachment: str | None) -> dict:
        model = options.get("model") or cfg.model
        tpm = self.limit(cfg, model)[0]
        limiter = self.limiter_for(model)
        # Cho TRUOC khi tai len, de file khong nam khong tren Google trong luc cho.
        self._wait_for_quota(cfg, model, audio_seconds, should_stop)
        uploaded = []
        try:
            file = self.upload(audio_path)
            uploaded.append(file["name"])
            document = None
            if attachment:
                attached = self.upload(attachment, guess_mime(attachment))
                uploaded.append(attached["name"])
                attached = self.wait_file_ready(attached, should_stop=should_stop)
                document = (attached["uri"],
                            attached.get("mimeType") or attached.get("mime_type") or guess_mime(attachment))
            file = self.wait_file_ready(file, should_stop=should_stop)
            if should_stop is not None and should_stop():
                raise Stopped()
            mime = file.get("mimeType") or file.get("mime_type") or guess_mime(audio_path)
            request = build_request(cfg, file["uri"], mime, prompt, document=document, **options)
            log.debug("   Yeu cau: %s", json.dumps(request, ensure_ascii=False)[:2000])
            sent_at = limiter.clock()
            try:
                _, _, body = self._call("POST", f"{API_ROOT}/{VERSION}/interactions",
                                        json_body=request, timeout=cfg.timeout_seconds or self.timeout)
            except GoogleAIError as e:
                # Yeu cau loi van tinh vao so yeu cau/phut. Bi 429 thi coi ca phut nay la da dung het token.
                limiter.record(sent_at, tpm if e.http_status == 429 else 0, actual=False)
                if e.http_status == 429:
                    self._handle_429(e, model)
                self._record_error(model, e)
                raise
            response = _json(body)
            self.last_token_count = parse_input_tokens(response)
            limiter.record(sent_at, self.last_token_count or tpm, audio_seconds, actual=self.last_token_count > 0)
            try:
                response = check_status(response)
            except GoogleAIError as e:
                self._record_error(model, e)
                raise
            if self.tracker is not None:
                self.tracker.record_request(model, self.last_token_count)
            return response
        finally:
            if cfg.delete_remote_file:
                for name in uploaded:
                    self.delete_file(name)

    def transcribe_raw(self, audio_path: str, cfg, prompt: str | None = None, should_stop=None,
                       audio_seconds: float | None = None, *, model: str | None = None,
                       diarize: bool = False, word_timestamps: bool = False,
                       attachment: str | None = None, attached_text: str | None = None, max_attempts: int = 0) -> dict:
        """
        Gui mot doan audio, tra ve nguyen Interaction (dict) da kiem tra trang thai.
        Truoc khi gui thi cho du han muc token/phut va yeu cau/phut. Loi tam thoi thi thu lai
        toi da cfg.chunk_retries lan, cho dung thoi gian Google yeu cau (hoac lau dan).
        Het han muc trong ngay thi khong thu lai (nem GoogleAIError co is_daily = True).
        max_attempts > 0: loi qua tai / het han muc chi thu chung do lan, vi con model du phong
        de doi (loi mang van thu du so lan).
        attachment: file van ban tai len canh audio (chi model da nang).
        """
        model = model or cfg.model
        options = {"model": model, "diarize": diarize,
                   "word_timestamps": word_timestamps, "attached_text": attached_text}
        attempts = max(1, cfg.chunk_retries)
        model_attempts = min(attempts, max_attempts) if max_attempts > 0 else attempts
        self.last_token_count = 0
        attempt = 0
        while True:
            attempt += 1
            try:
                return self._transcribe_once(audio_path, cfg, prompt, should_stop, audio_seconds,
                                             options, attachment)
            except GoogleAIError as e:
                max_tries = model_attempts if e.kind in (ERR_OVERLOAD, ERR_QUOTA) else attempts
                if not e.is_retryable or attempt >= max_tries:
                    raise
                # Google noi ro phai cho bao lau thi cho dung chung do (them 2 giay
                # du phong); khong noi thi cho lau dan 15, 30, 60... giay.
                if e.retry_after > 0:
                    wait = min(_MAX_RETRY_WAIT_SEC, e.retry_after + 2)
                else:
                    wait = min(_MAX_RETRY_WAIT_SEC, 15 * 2 ** (attempt - 1))
                log.warning("   Loi tam thoi voi %s (%s). Thu lai lan %d/%d sau %.0f giay.",
                            model, e, attempt + 1, max_tries, wait)
                self._wait(model, "thu_lai", wait, should_stop, e.kind)

    def transcribe(self, audio_path: str, cfg, prompt: str | None = None, should_stop=None,
                   audio_seconds: float | None = None, **options) -> str:
        """Nhu transcribe_raw nhung chi tra ve chu."""
        return extract_text(self.transcribe_raw(audio_path, cfg, prompt, should_stop,
                                                audio_seconds, **options))


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
API_GOC = API_ROOT
PHIEN_BAN = VERSION
LOI_TAM_THOI = ERR_TEMPORARY
LOI_QUA_TAI = ERR_OVERLOAD
LOI_HAN_MUC = ERR_QUOTA
LOI_BI_CHAN = ERR_BLOCKED
LOI_MODEL = ERR_MODEL
LOI_CAU_HINH = ERR_CONFIG
LOI_KHAC = ERR_OTHER
CAC_LOI_DOI_MODEL = MODEL_FALLBACK_ERRORS
BIEN_MOI_TRUONG = ENV_API_KEYS
ViPhamHanMuc = QuotaViolation
LoiGoogleAI = GoogleAIError
DaDung = Stopped
duong_dan_file_api_key = api_key_file_path
duong_dan_key_google_ai_transcribe = google_ai_transcribe_key_path
nguon_api_key = api_key_source
lay_api_key = get_api_key
luu_api_key = save_api_key
che_api_key = mask_api_key
doan_mime = guess_mime
la_model_go_chu = is_transcribe_model
ngu = sleep
doc_vi_pham = parse_violations
loi_tu_http = error_from_http
trich_van_ban = extract_text
trich_tu = extract_words
kiem_tra_trang_thai = check_status
doc_ket_qua = parse_response
tao_yeu_cau = build_request
doc_so_token_dau_vao = parse_input_tokens
DieuTiet = RateLimiter
dieu_tiet_cua_model = model_rate_limiter
MayKhach = Client
