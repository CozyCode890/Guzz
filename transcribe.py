#!/usr/bin/env python3
"""
transcribe.py
Chuyen MOT file audio (hoac video co tieng) thanh ban chep loi. Luong xu ly lay tu
GoogleAITranscribe (bo phan theo doi thu muc, thoi khoa bieu va state.json: app
nay chi chuyen nhung file nguoi dung tu chon), them lop nhan dien nguoi noi.

    bai giang.m4a  (hoac bai giang.mp4)
        |-- (0) neu la video        : tmp\\bai giang_1a2b3c4d\\am_thanh_video.flac
        |-- (1) lam sach + cat doan : tmp\\bai giang_1a2b3c4d\\doan_001.flac ... (+ sach.flac)
        |-- (2) (neu can) pyannote  : nguoi_noi.<ma>.json   (luot noi ca buoi)
        |-- (3) chep loi tung doan  : doan_001.<ma>.json    (chu + tu co moc)
        |-- (4) ghep, dat ten, noi  : <thu muc ra>\\bai giang.txt
        v
    xoa thu muc tam (neu bat)

Ten file / khoa JSON trong thu muc tam giu nguyen nhu ban cu (va nhu GoogleAITranscribe),
nen file dang lam do tu ban cu van chay tiep duoc.

Lam lai mot file vua loi giua chung: doan nao da co ket qua trong tmp thi khong
gui lai; tham so am thanh khong doi thi khong xu ly am thanh lai; ket qua
pyannote con thi khong chay lai. Ma bam trong ten file cache doi theo tham so,
nen doi cai dat roi chay lai khong bi dung nham ket qua cu.

Chay tay (PowerShell, bang Python cua runtime):
    .\\runtime\\python\\python.exe transcribe.py "bai 1.m4a" "bai 2.mp4"
    .\\runtime\\python\\python.exe transcribe.py bai.m4a --out D:\\Transcripts
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import logging
import os
import shutil
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audio_io  # noqa: E402
import config  # noqa: E402
import google_ai  # noqa: E402
import quota  # noqa: E402
import speaker  # noqa: E402
import diarization  # noqa: E402
import video_io  # noqa: E402
from app_paths import CONFIG_PATH, ensure_data_dir, log_path, migrate_legacy_logs  # noqa: E402
from config import (  # noqa: E402
    CONFLICT_NUMBER, CONFLICT_SKIP, DELIVERY_FILE, ENGINE_NATIVE, METHOD_GEMINI, METHOD_HYBRID, METHOD_PYANNOTE, SOURCE_CLEAN,
    SOURCE_ORIGINAL, Config, hash_value, is_transcribe_model, load_config, temp_root, upgrade_legacy_config,
)
from google_ai import GoogleAIError, Stopped  # noqa: E402
from audio_processing import TimeMap  # noqa: E402

log = logging.getLogger("Guzz")

STAGE_CLEAN = "lam_sach"
STAGE_DIARIZE = "nguoi_noi"
STAGE_TRANSCRIBE = "go_chu"
STAGE_MERGE = "noi_lai"

CHUNK_LIST_FILE = "danh_sach_doan.json"
CLEAN_AUDIO_FILE = "sach.flac"
ORIGINAL_AUDIO_FILE = "goc.flac"
VIDEO_AUDIO_PREFIX = "am_thanh_video"   # + duoi theo [VIDEO] extract_format

TIMESTAMP_INSTRUCTIONS = ("- Begin every paragraph with its start time in square brackets, formatted mm:ss and "
                          "measured from the start of this audio clip (use the times in the speaker map), "
                          "for example \"[03:15] {name}: ...\".")
# Bien trong prompt_diarization.txt: ten nguoi noi trong doan ({danh_sach_nguoi_noi} la ten cu).
SPEAKERS_PLACEHOLDERS = ("{speakers}", "{danh_sach_nguoi_noi}")


@dataclass
class FileResult:
    out_file: str | None = None
    skipped: bool = False
    chunk_count: int = 0
    char_count: int = 0
    orig_duration: float = 0.0
    minutes_per_speaker: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    models: dict = field(default_factory=dict)     # model -> so doan da chep loi bang model do


# --------------------------------------------------------------------------
#  NHAT KY
# --------------------------------------------------------------------------

def setup_logging(cfg: Config):
    """
    Gan (hoac thay) handler ghi file theo [SYSTEM]. Chi go handler do chinh ham
    nay gan, nen handler cua GUI (QtLogHandler) van con sau khi doi cai dat.
    """
    migrate_legacy_logs()     # lan dau chay ban moi: don nhat ky cu vao thu muc chung
    log_file_path = log_path(cfg.log_file)
    os.makedirs(os.path.dirname(log_file_path), exist_ok=True)
    log.setLevel(getattr(logging, cfg.log_level, logging.INFO))
    for h in [h for h in log.handlers if getattr(h, "_guzz_handler", False)]:
        log.removeHandler(h)
        h.close()

    formatter = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(log_file_path, maxBytes=cfg.log_size_mb * 1024 * 1024,
                             backupCount=cfg.old_log_count, encoding="utf-8")
    fh.setFormatter(formatter)
    fh._guzz_handler = True
    log.addHandler(fh)

    # Chay bang pythonw.exe (app GUI) thi sys.stdout la None, StreamHandler vo ich.
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(formatter)
        sh._guzz_handler = True
        log.addHandler(sh)


# --------------------------------------------------------------------------
#  TIEN ICH
# --------------------------------------------------------------------------

def fingerprint(path: str) -> str:
    st = os.stat(path)
    return f"{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{int(st.st_mtime)}"


def _hash(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
                        .encode("utf-8")).hexdigest()[:10]


def temp_dir_for(cfg: Config, path: str) -> str:
    """Moi file mot thu muc tam rieng; ma bam van tay de hai file trung ten khong dung nhau."""
    base = os.path.splitext(os.path.basename(path))[0]
    return os.path.join(temp_root(cfg), f"{base}_{_hash(fingerprint(path))[:8]}")


def audio_hash(cfg: Config, path: str, video_signature=None) -> str:
    """video_signature: cach lay tieng ra tu file video (None neu la file audio, de ma bam
    cua cac file audio cu khong doi). Ghim tieng dong dot ngot cung vay: tat thi khong
    dua vao ma, de cac file dang lam do voi preset cu van dung lai duoc."""
    parts = [fingerprint(path), cfg.denoise, cfg.sample_rate, cfg.target_dbfs, cfg.silence_trimming,
             cfg.min_silence_len, cfg.silence_thresh_offset, cfg.keep_silence, cfg.noise_sample_sec,
             cfg.bandpass_low, cfg.bandpass_high, cfg.prop_decrease, cfg.level_window_sec,
             cfg.chunk_minutes, cfg.chunk_search_seconds, cfg.min_last_chunk_seconds, cfg.chunk_format]
    if cfg.transient_clamp_db > 0:
        parts.append(("chan_dot_ngot_db", cfg.transient_clamp_db))
    digest = _hash(*parts)
    return digest if video_signature is None else _hash(digest, video_signature)


def speaker_hash(cfg: Config, audio_key: str) -> str:
    parts = [audio_key, hash_value(cfg.diarization_source), cfg.diarization_model, cfg.diarization_num_speakers,
             cfg.diarization_min_speakers, cfg.diarization_max_speakers]
    # Engine native ra ban do nguoi noi khac pyannote (va doi theo nguong): khong dung chung cache.
    # Engine pyannote giu ma cu, de file dang lam do cua ban truoc chay tiep.
    if cfg.diarization_engine == ENGINE_NATIVE:
        parts.append(("native", cfg.diarization_cluster_threshold))
    return _hash(*parts)


def file_exists(path: str) -> bool:
    return os.path.exists(path) and os.path.getsize(path) > 0


def write_text(path: str, content: str, encoding: str = "utf-8", newline: str = "lf"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if newline == "crlf":
        content = content.replace("\r\n", "\n").replace("\n", "\r\n")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding=encoding, newline="") as f:
        f.write(content)
    os.replace(tmp, path)


def unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{base} ({i}){ext}"):
        i += 1
    return f"{base} ({i}){ext}"


def hms(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


class ProgressTracker:
    """Doi tien do trong tung buoc (0..1) thanh tien do ca file, roi goi report(stage, fraction, params)."""

    def __init__(self, report, has_pyannote: bool):
        self.report = report
        if has_pyannote:
            self.bounds = {STAGE_CLEAN: (0.0, 0.15), STAGE_DIARIZE: (0.15, 0.35),
                           STAGE_TRANSCRIBE: (0.35, 0.98), STAGE_MERGE: (0.98, 1.0)}
        else:
            self.bounds = {STAGE_CLEAN: (0.0, 0.15), STAGE_TRANSCRIBE: (0.15, 0.98), STAGE_MERGE: (0.98, 1.0)}

    def __call__(self, stage: str, fraction: float = 0.0, **params):
        if self.report is None:
            return
        a, b = self.bounds.get(stage, (0.0, 1.0))
        self.report(stage, a + (b - a) * min(1.0, max(0.0, fraction)), params)


# --------------------------------------------------------------------------
#  (0) NGUON AM THANH (file audio, hoac tieng lay ra tu file video)
# --------------------------------------------------------------------------

class NoAudioError(RuntimeError):
    """File video khong co rung tieng nao de go chu."""


class AudioSource:
    """
    Cho biet doc tieng cua mot file dau vao o dau.

      - file audio            : chinh no, khong can map rung nao.
      - video, tach truoc     : rut rung tieng da chon ra mot file trong thu muc
                                tam (chi rut mot lan; chay lai dung lai file cu).
      - video, khong tach     : doc thang tu video, ffmpeg map dung rung da chon.

    Rut tieng ra file tam la mac dinh: video bai giang thuong nang hang GB, doc
    thang thi moi buoc (lam sach, roi pyannote tren audio goc) lai giai ma lai ca
    luong hinh. Nhuoc diem la ton them cho trong thu muc tam.
    """

    def __init__(self, cfg: Config, path: str, temp_folder: str):
        self.cfg = cfg
        self.path = path
        self.temp_folder = temp_folder
        self.is_video = cfg.is_video_file(path)
        self.track: int | None = None
        self._extracted_file: str | None = None

        if not self.is_video:
            return
        tracks = video_io.list_audio_tracks(path)
        if not tracks:
            raise NoAudioError(f"Video {os.path.basename(path)} khong co rung tieng nao.")
        self.track = video_io.select_audio_track(tracks, cfg.video_audio_track)
        log.info("Video co %d rung tieng (%s), dung rung #%d.", len(tracks),
                 " | ".join(r.describe() for r in tracks), self.track)
        if cfg.requires_video_audio_extraction():
            self._extracted_file = os.path.join(
                temp_folder, f"{VIDEO_AUDIO_PREFIX}.{cfg.video_extract_format}")

    def signature(self):
        """Phan anh huong toi noi dung audio doc ra, de dua vao ma bam cache."""
        if not self.is_video:
            return None
        return (self.track, self._extracted_file is not None, self.cfg.video_extract_format)

    def get(self) -> str:
        """Duong dan de doc tieng. Rut tieng khoi video o lan goi dau tien neu can."""
        if self._extracted_file is None:
            return self.path
        if not file_exists(self._extracted_file):
            os.makedirs(self.temp_folder, exist_ok=True)
            log.info("Dang tach rung tieng #%d khoi video ra %s...", self.track,
                     self.cfg.video_extract_format)
            started_at = time.monotonic()
            video_io.extract_audio(self.path, self._extracted_file, self.track)
            log.info("Tach tieng xong sau %.0f giay (%.1f MB).", time.monotonic() - started_at,
                     os.path.getsize(self._extracted_file) / 2**20)
        # File tach ra chi con mot rung: khong map nua.
        return self._extracted_file

    def track_to_map(self) -> int | None:
        """Chi so rung phai truyen cho ffmpeg khi doc get(); None neu file chi co mot rung."""
        return None if self._extracted_file is not None else self.track


# --------------------------------------------------------------------------
#  (1) LAM SACH + CAT DOAN
# --------------------------------------------------------------------------

def read_chunk_list(temp_folder: str, digest: str) -> dict | None:
    """Danh sach doan da cat voi dung tham so, hoac None neu chua co / thieu file doan nao do."""
    try:
        with open(os.path.join(temp_folder, CHUNK_LIST_FILE), "r", encoding="utf-8") as f:
            data = json.load(f)
        chunks = data["doan"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if data.get("ma") != digest or not chunks:
        return None
    if any(not file_exists(os.path.join(temp_folder, d["file"])) for d in chunks):
        return None
    return data


def prepare_chunks(cfg: Config, source: AudioSource, temp_folder: str, digest: str, need_clean: bool,
                   progress) -> tuple[list[dict], TimeMap]:
    existing = read_chunk_list(temp_folder, digest)
    if existing and (not need_clean or file_exists(os.path.join(temp_folder, CLEAN_AUDIO_FILE))):
        log.info("Cac doan audio da co san (%d doan), bo qua buoc xu ly am thanh.", len(existing["doan"]))
        return existing["doan"], TimeMap(existing["ban_do_thoi_gian"], existing.get("thoi_luong_goc"))

    import chunker  # import muon cho khoi cham luc khoi dong
    import audio_processing

    os.makedirs(temp_folder, exist_ok=True)
    try:
        os.remove(os.path.join(temp_folder, CHUNK_LIST_FILE))
    except OSError:
        pass

    def report(m: str):
        log.info("   %s", m)
        if m.startswith("[") and "/6]" in m[:6]:
            progress(STAGE_CLEAN, (int(m[1]) - 1) / 6, step=int(m[1]))

    started_at = time.monotonic()
    y, sr, time_map = audio_processing.clean_audio_from_config(
        cfg, source.get(), audio_track=source.track_to_map(), progress_callback=report)
    if len(y) == 0:
        raise RuntimeError("Sau khi lam sach khong con doan nao co tieng.")
    if need_clean:
        audio_io.write_audio(y, sr, os.path.join(temp_folder, CLEAN_AUDIO_FILE), "flac")

    points = chunker.find_split_points(y, sr, cfg.chunk_minutes, cfg.chunk_search_seconds, cfg.min_last_chunk_seconds)
    chunks = chunker.write_chunks(y, sr, points, temp_folder, cfg.chunk_format, lambda m: log.info("   %s", m))
    del y

    # Ghi danh sach SAU CUNG: co file nay nghia la moi doan da ghi xong.
    write_text(os.path.join(temp_folder, CHUNK_LIST_FILE), json.dumps({
        "ma": digest,
        "nguon": source.path,
        "tan_so_lay_mau": sr,
        "thoi_luong_goc": round(time_map.orig_duration, 3),
        "ban_do_thoi_gian": time_map.to_json(),
        "doan": chunks,
    }, ensure_ascii=False, indent=1))
    progress(STAGE_CLEAN, 1.0)
    log.info("Xu ly am thanh va cat doan xong sau %.0f giay: %d doan.", time.monotonic() - started_at, len(chunks))
    return chunks, time_map


# --------------------------------------------------------------------------
#  (2) NHAN DIEN NGUOI NOI (pyannote)
# --------------------------------------------------------------------------

def diarize_speakers(cfg: Config, source: AudioSource, temp_folder: str, json_out: str,
                     time_map: TimeMap, progress, should_stop) -> list[speaker.SpeakerTurn]:
    """Luot noi ca buoi, moc tren audio DA LAM SACH."""
    if file_exists(json_out):
        log.info("Dung lai ket qua nhan dien nguoi noi da co.")
    else:
        if cfg.diarization_source == SOURCE_ORIGINAL:
            audio = os.path.join(temp_folder, ORIGINAL_AUDIO_FILE)
            if not file_exists(audio):
                log.info("Doi file goc sang 16 kHz mono cho pyannote...")
                audio_io.transcode(source.get(), audio, 16000, track=source.track_to_map())
        else:
            audio = os.path.join(temp_folder, CLEAN_AUDIO_FILE)
        log.info("Nhan dien nguoi noi bang %s (thiet bi %s, audio %s)...", cfg.diarization_model,
                 cfg.diarization_device, "goc" if cfg.diarization_source == SOURCE_ORIGINAL else "da lam sach")
        progress(STAGE_DIARIZE, 0.0)
        diarization.run_diarization(cfg, audio, json_out, should_stop,
                                    on_progress=lambda fraction, step: progress(STAGE_DIARIZE, fraction, step=step))
    progress(STAGE_DIARIZE, 1.0)
    turns = speaker.load_speaker_turns(json_out)
    if cfg.diarization_source == SOURCE_ORIGINAL:
        turns = speaker.remap_timestamps(turns, time_map.to_clean)
    return turns


# --------------------------------------------------------------------------
#  (3) CHEP LOI TUNG DOAN
# --------------------------------------------------------------------------

def tracker_for(client) -> quota.QuotaTracker:
    """So theo doi cua may khach; khong co (chay tay, test) thi dung mot so tam trong bo nho."""
    tracker = getattr(client, "tracker", None)
    if tracker is None:
        tracker = quota.QuotaTracker(None)
        try:
            client.tracker = tracker
        except AttributeError:
            pass
    return tracker


class ChunkDispatcher:
    """
    Gui tung doan cho model dau tien con dung duoc trong cfg.model_chain() (model chinh roi
    model du phong hop voi cach nhan dien):
      - het han muc (429): theo ngay thi khoa model toi luc Google tinh lai, theo phut thi
        khoa vai phut; roi doi model;
      - qua tai (5xx) sau cfg.retries_before_switch lan: khoa cfg.overload_lock_minutes phut, doi model;
      - bi bo loc cua Google chan (400 Input blocked): thu rieng doan do voi model khac, khong khoa;
      - model khong ton tai (404): khoa den khi mo tay, doi model.
    Moi model trong chuoi deu khoa thi cho model mo som nhat neu khong lau hon
    cfg.max_all_locked_wait_min, khong thi bao loi dung hang doi.
    """

    def __init__(self, cfg: Config, client, should_stop=None):
        self.cfg = cfg
        self.client = client
        self.tracker = tracker_for(client)
        self.should_stop = should_stop
        self.chain = cfg.model_chain()
        self.current_model = self.chain[0]

    # ---------------------------------------------------------------- chon model

    def _order(self) -> list[str]:
        if self.cfg.return_to_main_model or self.current_model not in self.chain:
            return list(self.chain)
        i = self.chain.index(self.current_model)
        return self.chain[i:] + self.chain[:i]

    def _lock_if_daily_quota_reached(self, model: str):
        if not self.cfg.proactive_daily_lock or self.tracker.is_locked(model):
            return
        rpd = self.tracker.limit(self.cfg, model).rpd
        sent_today = self.tracker.requests_today(model)
        if rpd and sent_today >= rpd:
            self.tracker.lock(model, quota.next_daily_reset(self.tracker.clock()), quota.LOCK_REACHED_DAILY,
                              f"Da gui {sent_today}/{rpd} yeu cau trong ngay.")

    def available_models(self, skip=()) -> list[str]:
        result = []
        for m in self._order():
            if m in skip:
                continue
            self._lock_if_daily_quota_reached(m)
            if not self.tracker.is_locked(m):
                result.append(m)
        return result

    def _pick_by_wait_time(self, candidates: list[str], seconds: float) -> tuple[str, bool]:
        """
        Bat switch_wait_threshold_sec: model dau phai cho han muc phut qua lau ma model khac khong phai cho
        thi dung model khac. Tra ve (model, co phai vi cho han muc).
        """
        model = candidates[0]
        threshold = self.cfg.switch_wait_threshold_sec
        fn = getattr(self.client, "quota_wait_time", None)
        if not self.cfg.auto_switch_model or threshold <= 0 or len(candidates) < 2 or fn is None:
            return model, False
        wait = fn(self.cfg, model, seconds)
        if wait <= threshold:
            return model, False
        for m in candidates[1:]:
            if fn(self.cfg, m, seconds) <= 0:
                log.info("   %s phai cho %.0f giay han muc theo phut, gui doan nay cho %s.", model, wait, m)
                return m, True
        return model, False

    # ---------------------------------------------------------------- loi

    def _lock_for_error(self, model: str, e: GoogleAIError):
        now = self.tracker.clock()
        if e.kind == google_ai.ERR_QUOTA:
            if e.is_daily:
                self.tracker.lock(model, quota.next_daily_reset(now), quota.LOCK_DAILY_QUOTA, str(e))
            elif self.cfg.auto_switch_model:
                if self.tracker.recent_minute_locks(model) >= 2:
                    log.warning("   %s bi 429 lap lai sau moi lan khoa, coi nhu da het han muc trong ngay.", model)
                    self.tracker.lock(model, quota.next_daily_reset(now), quota.LOCK_DAILY_QUOTA, str(e))
                else:
                    self.tracker.lock(model, now + max(60.0, e.retry_after + 2), quota.LOCK_MINUTE_QUOTA, str(e))
        elif e.kind == google_ai.ERR_OVERLOAD and self.cfg.auto_switch_model and self.cfg.overload_lock_minutes > 0:
            self.tracker.lock(model, now + self.cfg.overload_lock_minutes * 60, quota.LOCK_OVERLOADED, str(e))
        elif e.kind == google_ai.ERR_MODEL:
            self.tracker.lock(model, None, quota.LOCK_NOT_FOUND, str(e))

    def _describe_locks(self, models) -> str:
        parts = []
        for m in models:
            locked, until, reason, _ = self.tracker.lock_status(m)
            if locked:
                parts.append(f"{m} khoa {'toi ' + quota.format_local_time(until) if until else 'den khi mo tay'} "
                             f"({reason})")
        return "; ".join(parts)

    def _wait_for_unlock(self, skip: dict, last_error: GoogleAIError | None):
        remaining_models = [m for m in self.chain if m not in skip]
        if not remaining_models:
            if all(e.kind == google_ai.ERR_BLOCKED for e in skip.values()):
                raise GoogleAIError(f"Doan nay bi bo loc cua Google chan o moi model da thu ({', '.join(skip)}): "
                                    f"{last_error}", google_ai.ERR_BLOCKED)
            raise GoogleAIError(f"Doan nay loi o moi model da thu "
                                f"({', '.join(f'{m}: {e.kind}' for m, e in skip.items())}): {last_error}",
                                last_error.kind if last_error else google_ai.ERR_OTHER)
        locks = self._describe_locks(remaining_models)
        unlock_times = [until for until in (self.tracker.lock_status(m)[1] for m in remaining_models)
                        if until is not None]
        if not unlock_times:
            raise GoogleAIError(f"Khong con model nao dung duoc: {locks}. Mo khoa o trang Han muc hoac them model "
                                "du phong.", last_error.kind if last_error else google_ai.ERR_MODEL, stop_queue=True)
        until = min(unlock_times)
        wait = until - self.tracker.clock()
        max_wait = self.cfg.max_all_locked_wait_min * 60
        if wait > max_wait:
            raise GoogleAIError(
                f"Moi model dung duoc deu dang khoa: {locks}. Phai cho {quota.format_countdown(wait)}, lau hon "
                f"{self.cfg.max_all_locked_wait_min:g} phut cho phep nen dung hang doi. Them model du phong, "
                "doi cach nhan dien nguoi noi, hoac mo khoa o trang Han muc.",
                google_ai.ERR_QUOTA, stop_queue=True)
        log.warning("Moi model dung duoc deu dang khoa (%s). Cho %s roi thu lai.", locks, quota.format_countdown(wait))
        self.tracker.set_waiting(None, "het_model", until, locks)
        try:
            google_ai.sleep(max(1.0, wait + 1), self.should_stop)
        finally:
            self.tracker.clear_waiting()

    # ---------------------------------------------------------------- gui

    def send(self, path: str, seconds: float, options_for, on_model=None,
             initial_skip: dict | None = None) -> tuple[dict, str]:
        """
        options_for(model) -> (prompt, tham so them cho transcribe_raw). on_model(model) goi moi lan
        chon xong model. Tra ve (Interaction, model da chep loi doan nay).
        initial_skip: model khong duoc dung cho doan nay (vd vua tra ve ban chep loi rong).
        """
        # Model bo qua RIENG doan nay (bi bo loc chan, hoac loi ma khong khoa model): {model: loi}.
        skip: dict[str, GoogleAIError] = dict(initial_skip or {})
        last_error = None
        while True:
            if self.should_stop is not None and self.should_stop():
                raise Stopped()
            candidates = self.available_models(skip)
            if not candidates:
                self._wait_for_unlock(skip, last_error)
                continue
            model, due_to_wait = self._pick_by_wait_time(candidates, seconds)
            if model != self.current_model:
                # Ma ly do (trang Han muc dich ra chu): ly do khoa, bi_chan, qua_tai, cho_han_muc, uu_tien.
                # Day la gia tri ghi vao su_dung.json: giu nguyen tieng Viet, dung doi.
                if due_to_wait:
                    reason = "cho_han_muc"
                elif self.current_model in skip:
                    reason = {google_ai.ERR_BLOCKED: "bi_chan", google_ai.ERR_QUOTA: quota.LOCK_MINUTE_QUOTA,
                              google_ai.ERR_MODEL: quota.LOCK_NOT_FOUND}.get(
                        skip[self.current_model].kind, quota.LOCK_OVERLOADED)
                else:
                    reason = self.tracker.lock_status(self.current_model)[2] or "uu_tien"
                log.warning("Doi model: %s -> %s (%s).", self.current_model, model, reason)
                self.tracker.record_model_switch(self.current_model, model, reason)
                self.current_model = model
            if on_model is not None:
                on_model(model)
            prompt, options = options_for(model)
            if self.cfg.auto_switch_model and len(candidates) > 1:
                options = dict(options, max_attempts=self.cfg.retries_before_switch)
            try:
                response = self.client.transcribe_raw(path, self.cfg, prompt, should_stop=self.should_stop,
                                                      audio_seconds=seconds, model=model, **options)
            except GoogleAIError as e:
                self._lock_for_error(model, e)
                last_error = e
                if e.kind not in google_ai.MODEL_FALLBACK_ERRORS:
                    raise
                if self.tracker.is_locked(model):
                    continue  # da khoa: doi model, hoac cho / bao loi ro rang o vong sau
                if not self.cfg.auto_switch_model:
                    raise
                # Khong khoa (bo loc chan, hoac tat khoa khi qua tai): chi bo model nay cho doan dang gui.
                skip[model] = e
                if e.kind == google_ai.ERR_BLOCKED:
                    log.warning("   Bo loc cua Google chan doan nay o %s, thu model khac.", model)
                continue
            self._lock_if_daily_quota_reached(model)
            return response, model


def transcribe_chunks(cfg: Config, temp_folder: str, chunks: list[dict], client, audio_key: str,
                      turns: list[speaker.SpeakerTurn], name_map: dict, progress, should_stop) -> list[dict]:
    method = cfg.current_diarization_method()
    err = config.constraint_error(cfg)
    if err:
        raise config.ConstraintError(err)
    dispatcher = ChunkDispatcher(cfg, client, should_stop)

    speaker_prompt = cfg.read_diarization_prompt() if method == METHOD_PYANNOTE else None
    plain_prompt = []

    def prompt_for(model: str) -> str | None:
        """Tat nhan dien nguoi noi: model da nang (ke ca model du phong) doc prompt.txt."""
        if is_transcribe_model(model):
            return None
        if not plain_prompt:
            plain_prompt.append(cfg.read_prompt())
        return plain_prompt[0]

    if method in (METHOD_GEMINI, METHOD_HYBRID):
        if cfg.vocabulary:
            log.warning("Tu vung chuyen nganh bi bo qua: Google khong cho dung cung tach nguoi noi / "
                        "moc tung tu.")
        if cfg.transcribe_mode == "smart":
            log.info("Che do smart khong di cung tach nguoi noi / moc tung tu, dung verbatim.")

    # Khong co ten model: doan da xong bang model du phong van dung lai duoc khi chay tiep.
    # Gia tri cu (hash_value): doan da chep loi tu ban cu khong phai gui lai.
    shared_key = _hash(audio_key, hash_value(method),
                       speaker_prompt if method == METHOD_PYANNOTE else prompt_for(cfg.model) if method is None
                       else None, cfg.languages, cfg.vocabulary, cfg.transcribe_mode,
                       hash_value(cfg.diarization_map_delivery) if method == METHOD_PYANNOTE else None,
                       cfg.diarization_timestamps if method == METHOD_PYANNOTE else None)
    results = []
    total = len(chunks)
    for i, d in enumerate(chunks, 1):
        base = os.path.splitext(d["file"])[0]
        seconds = d["ket_thuc_giay"] - d["bat_dau_giay"]
        chunk_speaker_prompt = None
        attached = {}
        map_text = None
        if method == METHOD_PYANNOTE:
            chunk_turns = speaker.split_turns_by_chunk(turns, d["bat_dau_giay"], d["ket_thuc_giay"])
            map_text = speaker.speaker_map_text(chunk_turns, name_map)
            names = (speaker.speakers_in_chunk(chunk_turns, name_map) or list(dict.fromkeys(name_map.values()))
                     or ["Speaker 1"])
            chunk_speaker_prompt = speaker_prompt
            for placeholder in SPEAKERS_PLACEHOLDERS:
                chunk_speaker_prompt = chunk_speaker_prompt.replace(placeholder, ", ".join(names))
            if cfg.diarization_timestamps:
                chunk_speaker_prompt += "\n" + TIMESTAMP_INSTRUCTIONS.replace("{name}", names[0])
            if cfg.diarization_map_delivery == DELIVERY_FILE:
                map_file = os.path.join(temp_folder, f"{base}.nguoi_noi.txt")
                write_text(map_file, map_text)
                attached["attachment"] = map_file
            else:
                attached["attached_text"] = map_text

        result_file = os.path.join(temp_folder, f"{base}.{_hash(shared_key, map_text)}.json")
        if file_exists(result_file):
            with open(result_file, "r", encoding="utf-8") as f:
                results.append(json.load(f))
            progress(STAGE_TRANSCRIBE, i / total, chunk=i, total=total)
            continue
        if should_stop is not None and should_stop():
            raise Stopped()

        def options_for(model: str, chunk_speaker_prompt=chunk_speaker_prompt, attached=attached):
            if method == METHOD_PYANNOTE:
                return chunk_speaker_prompt, dict(attached)
            if method == METHOD_GEMINI:
                return None, {"diarize": True, "word_timestamps": True}
            if method == METHOD_HYBRID:
                return None, {"word_timestamps": True}
            return prompt_for(model), {}

        reported = []

        def on_model(model: str, i=i, d=d, reported=reported):
            if not reported:
                log.info("Doan %d/%d (%s - %s): gui len %s...", i, total,
                         hms(d["bat_dau_giay"]), hms(d["ket_thuc_giay"]), model)
                reported.append(model)
            progress(STAGE_TRANSCRIBE, (i - 1) / total, chunk=i, total=total, model=model)

        started_at = time.monotonic()
        chunk_file = os.path.join(temp_folder, d["file"])
        response, model = dispatcher.send(chunk_file, seconds, options_for, on_model)
        text = google_ai.extract_text(response).strip()
        # Doan im lang da bi cat tu truoc, nen ban chep loi rong gan nhu chac chan la model tra ve hong
        # (Google van tinh token). Bo qua am tham = mat han may phut bai giang, nen thu lai model khac.
        if not text and has_speech(map_text):
            # Con model khac thi bo qua model vua hong; chi con mot model thi thu lai chinh no
            # (bo qua het se thanh "moi model deu hong" va lam hong ca file).
            others = [m for m in dispatcher.available_models() if m != model]
            log.warning("Doan %d/%d: %s tra ve ban chep loi RONG trong khi doan nay co tieng noi. "
                        "Thu lai bang %s.", i, total, model, others[0] if others else "chinh model do")
            reported.clear()
            try:
                response_2, model_2 = dispatcher.send(
                    chunk_file, seconds, options_for, on_model,
                    initial_skip=({model: GoogleAIError("Tra ve ban chep loi rong", google_ai.ERR_BLOCKED)}
                                  if others else None))
            except GoogleAIError as e:
                # Thu lai that bai: giu ket qua rong va di tiep, dung lam hong ca file.
                log.warning("Doan %d/%d: thu lai cung khong duoc (%s). Doan nay se trong.", i, total, e)
            else:
                text_2 = google_ai.extract_text(response_2).strip()
                if text_2:
                    response, model, text = response_2, model_2, text_2
                else:
                    log.warning("Doan %d/%d: %s cung tra ve rong. Doan nay se trong.", i, total, model_2)
        words = google_ai.extract_words(response) if method in (METHOD_GEMINI, METHOD_HYBRID) else []
        result = {"van_ban": text, "tu": words, "model": model}
        # Khong nho ket qua rong cua doan co tieng noi: nho thi chay lai cung bo qua doan do vinh vien.
        if text or not has_speech(map_text):
            write_text(result_file, json.dumps(result, ensure_ascii=False))
        results.append(result)

        token_count = getattr(client, "last_token_count", 0)
        if text:
            log.info("Doan %d/%d xong sau %.0f giay bang %s, %d ky tu%s%s.", i, total, time.monotonic() - started_at,
                     model, len(text), f", {len(words)} tu co moc" if words else "",
                     f", {token_count} token dau vao" if token_count else "")
            if method in (METHOD_GEMINI, METHOD_HYBRID) and not words:
                log.warning("Doan %d/%d khong co moc thoi gian tung tu: doan nay se khong co ten "
                            "nguoi noi.", i, total)
        else:
            log.warning("Doan %d/%d khong co chu nao (doan khong ai noi, hoac model khong nghe ra).", i, total)
        progress(STAGE_TRANSCRIBE, i / total, chunk=i, total=total, model=model)
    return results


def has_speech(map_text: str | None) -> bool:
    """
    Doan nay co ai noi khong? Cach pyannote: ban do co it nhat mot luot noi. Cach khac khong co ban do,
    nhung doan im lang da bi cat o buoc xu ly am thanh nen coi nhu co tieng noi.
    """
    if map_text is None:
        return True
    return any(" - " in line for line in map_text.splitlines())


def count_models(cfg: Config, results: list[dict]) -> dict:
    """{model: so doan}. Ket qua cu (truoc khi co tu doi model) tinh cho model chinh."""
    counts = defaultdict(int)
    for result in results:
        counts[result.get("model") or cfg.model] += 1
    return dict(counts)


# --------------------------------------------------------------------------
#  (4) GHEP
# --------------------------------------------------------------------------

def _unnamed_paragraphs(text: str) -> list[speaker.Paragraph]:
    return [speaker.Paragraph(p.strip()) for p in text.split("\n\n") if p.strip()]


def assemble_transcript(cfg: Config, chunks: list[dict], results: list[dict], turns: list[speaker.SpeakerTurn],
                        name_map: dict, time_map: TimeMap) -> tuple[str, dict]:
    """Tra ve (than ban chep loi, so phut noi theo ten)."""
    method = cfg.current_diarization_method()
    total = len(chunks)
    parts: list[list] = [[] for _ in chunks]
    minutes = {}

    if method is None:
        for i, result in enumerate(results):
            if result["van_ban"]:
                parts[i] = [result["van_ban"]]

    elif method == METHOD_PYANNOTE:
        names = list(dict.fromkeys(name_map.values()))
        for i, (d, result) in enumerate(zip(chunks, results)):
            parts[i] = (speaker.parse_prompt_paragraphs(result["van_ban"], names, d["bat_dau_giay"],
                                                        time_map.to_original)
                        or _unnamed_paragraphs(result["van_ban"]))
        minutes = speaker.minutes_per_speaker(turns, name_map)

    elif method == METHOD_GEMINI:
        # Nhan spk_1, spk_2... chi dung trong tung doan: dat ten rieng tung doan.
        total_time = defaultdict(float)
        for i, (d, result) in enumerate(zip(chunks, results)):
            spans = speaker.words_to_spans(result["tu"], d["bat_dau_giay"])
            if not spans:
                parts[i] = _unnamed_paragraphs(result["van_ban"])
                continue
            if any(c.speaker for c in spans):
                speaker.rename_speakers(spans, speaker.build_name_map(spans, cfg))
            for c in spans:
                total_time[c.speaker] += c.end - c.start
            merged = speaker.merge_spans(spans, cfg.diarization_max_paragraph_sec, cfg.diarization_paragraph_gap_sec)
            parts[i] = speaker.spans_to_paragraphs(merged, time_map.to_original)
        minutes = {k: round(v / 60, 1) for k, v in sorted(total_time.items(), key=lambda kv: kv[1], reverse=True)
                   if k}

    else:  # METHOD_HYBRID
        spans = []
        for i, (d, result) in enumerate(zip(chunks, results)):
            chunk_spans = speaker.words_to_spans([{**t, "nguoi_noi": None} for t in result["tu"]], d["bat_dau_giay"])
            if not chunk_spans:
                parts[i] = _unnamed_paragraphs(result["van_ban"])
            spans += chunk_spans
        if spans:
            speaker.assign_speakers(spans, turns)
            if cfg.diarization_smooth:
                num_changed = speaker.smooth(spans, turns, cfg.diarization_sandwich_max_sec,
                                             cfg.diarization_sandwich_gap_sec, cfg.diarization_density_window_sec,
                                             cfg.diarization_density_min_sec, prefer_primary=cfg.diarization_label_main)
                log.info("Lam muot: doi nhan %d tu.", num_changed)
            name_map = speaker.build_name_map(spans, cfg, primary=speaker.find_main_speaker(turns))
            minutes = speaker.minutes_per_speaker(turns, name_map)
            speaker.rename_speakers(spans, name_map)
            starts = [d["bat_dau_giay"] for d in chunks]
            for c in speaker.merge_spans(spans, cfg.diarization_max_paragraph_sec, cfg.diarization_paragraph_gap_sec):
                i = max(0, bisect.bisect_right(starts, c.start) - 1)
                parts[i].extend(speaker.spans_to_paragraphs([c], time_map.to_original))

    blocks = []
    for i, items in enumerate(parts, 1):
        if cfg.mark_chunks:
            blocks.append(f"----- Đoạn {i}/{total} -----")
        for x in items:
            line = x if isinstance(x, str) else speaker.format_paragraph(
                x, cfg.diarization_paragraph_template, cfg.diarization_timestamps, cfg.diarization_mark_review)
            if line:
                blocks.append(line)
    return "\n\n".join(blocks), minutes


def format_header(cfg: Config, path: str, orig_duration: float, minutes: dict,
                  models: dict | None = None) -> str:
    if models and len(models) > 1:
        model_name = ", ".join(f"{m} ({count} đoạn)" for m, count in models.items())
    else:
        model_name = next(iter(models)) if models else cfg.model
    lines = [f"Tệp {'video' if cfg.is_video_file(path) else 'âm thanh'}: "
             f"{os.path.basename(path)}",
             f"Chuyển lúc: {datetime.now():%Y-%m-%d %H:%M} · Model: {model_name} · "
             f"Thời lượng: {hms(orig_duration)}"]
    if minutes:
        lines.append("Người nói: " + ", ".join(f"{name} ({p:g} phút)" for name, p in minutes.items()))
    lines.append("-" * 60)
    return "\n".join(lines)


def full_speaker_map(turns: list[speaker.SpeakerTurn], name_map: dict, time_map: TimeMap) -> str:
    lines = [f"[{speaker.hh_mm_ss(time_map.to_original(t.start))} - {speaker.hh_mm_ss(time_map.to_original(t.end))}] "
             f"{name_map.get(t.speaker, t.speaker)}" for t in turns]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
#  MOT FILE
# --------------------------------------------------------------------------

def create_client(cfg: Config):
    key = google_ai.get_api_key()
    return google_ai.Client(key, timeout=cfg.timeout_seconds, tracker=quota.tracker()) if key else None


def transcribe_single_file(cfg: Config, path: str, client, should_stop=None, report=None) -> FileResult:
    """
    Chuyen mot file. report(stage, fraction 0..1 ca file, params dict) de GUI ve tien do.
    Nem GoogleAIError, diarization.DiarizationError, Stopped, hoac loi khac.
    """
    audio_io.custom_ffmpeg_path = cfg.ffmpeg_path
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Khong thay file: {path}")

    progress = ProgressTracker(report, cfg.requires_pyannote())
    output_dir = cfg.output_folder(path)
    out_file = os.path.join(output_dir, cfg.output_filename(path))
    method = cfg.current_diarization_method()

    log.info("-" * 70)
    log.info("File   : %s", path)
    log.info("Ket qua: %s", out_file)
    chain = cfg.model_chain()
    log.info("Model  : %s%s%s", cfg.model, f" (du phong: {', '.join(chain[1:])})" if len(chain) > 1 else "",
             f" | nguoi noi: {method}" if method else "")

    if os.path.exists(out_file) and cfg.on_conflict == CONFLICT_SKIP:
        log.info("Da co ban chep loi cung ten, bo qua file nay.")
        return FileResult(out_file, skipped=True)
    if client is None:
        raise GoogleAIError("Chua co API key cua Google AI Studio. Nhap key o trang Google AI Studio.",
                            google_ai.ERR_CONFIG)
    # Bao som, truoc khi mat vai phut xu ly am thanh va chay pyannote.
    err = config.constraint_error(cfg)
    if err:
        raise config.ConstraintError(err)

    temp_folder = temp_dir_for(cfg, path)
    try:
        source = AudioSource(cfg, path, temp_folder)
    except NoAudioError as e:
        if not cfg.video_skip_silent:
            raise
        log.warning("%s Bo qua file nay.", e)
        return FileResult(skipped=True)

    audio_key = audio_hash(cfg, path, source.signature())
    speakers_json = os.path.join(temp_folder, f"nguoi_noi.{speaker_hash(cfg, audio_key)}.json")
    need_clean = cfg.save_clean_audio or (
        cfg.requires_pyannote() and cfg.diarization_source == SOURCE_CLEAN and not file_exists(speakers_json))

    # ---- (1) lam sach + cat doan ----
    progress(STAGE_CLEAN, 0.0)
    chunks, time_map = prepare_chunks(cfg, source, temp_folder, audio_key, need_clean, progress)
    if should_stop is not None and should_stop():
        raise Stopped()

    # ---- (2) pyannote ----
    turns, name_map = [], {}
    if cfg.requires_pyannote():
        turns = diarize_speakers(cfg, source, temp_folder, speakers_json, time_map, progress, should_stop)
        if not turns:
            log.warning("pyannote khong nghe thay ai noi trong file nay.")
        if method == METHOD_PYANNOTE:
            turns, num_changed = speaker.process_turns(turns, cfg)
            name_map = speaker.build_name_map(turns, cfg, primary=speaker.find_main_speaker(turns))
            log.info("Ban do nguoi noi: %d luot%s. %s", len(turns),
                     f" (lam muot doi nhan {num_changed} luot)" if num_changed else "",
                     ", ".join(f"{t} {p:g} phut" for t, p in speaker.minutes_per_speaker(turns, name_map).items()))

    # ---- (3) chep loi ----
    results = transcribe_chunks(cfg, temp_folder, chunks, client, audio_key, turns, name_map, progress, should_stop)
    models = count_models(cfg, results)
    if len(models) > 1:
        log.info("Cac model da chep loi file nay: %s", ", ".join(f"{m} {count} doan" for m, count in models.items()))

    # ---- (4) ghep ----
    progress(STAGE_MERGE, 0.0)
    body, minutes = assemble_transcript(cfg, chunks, results, turns, name_map, time_map)
    content = body
    if cfg.add_header:
        content = format_header(cfg, path, time_map.orig_duration, minutes, models) + ("\n\n" + body if body else "")
    if not body:
        log.warning("Ban chep loi khong co chu nao.")

    if cfg.on_conflict == CONFLICT_NUMBER:
        out_file = unique_path(out_file)
    write_text(out_file, content + ("\n" if content else ""), cfg.encoding, cfg.newline)

    out_base = os.path.splitext(out_file)[0]
    if cfg.save_speaker_map and turns:
        names = name_map or speaker.build_name_map(turns, cfg, primary=speaker.find_main_speaker(turns))
        write_text(out_base + ".nguoi_noi.txt", full_speaker_map(turns, names, time_map), cfg.encoding, cfg.newline)
    if cfg.save_clean_audio and file_exists(os.path.join(temp_folder, CLEAN_AUDIO_FILE)):
        shutil.copyfile(os.path.join(temp_folder, CLEAN_AUDIO_FILE), out_base + ".sach.flac")
    # source.get() trich xuat am thanh ngay tai day neu cac doan deu lay tu cache nen chua trich lan nao.
    if cfg.video_save_extracted and source.is_video:
        shutil.copyfile(source.get(), f"{out_base}.am_thanh.{cfg.video_extract_format}")

    if minutes:
        log.info("Thoi gian noi: %s", ", ".join(f"{t} {p:g} phut" for t, p in minutes.items()))
    log.info("HOAN THANH: %s", out_file)
    if cfg.delete_temp_when_done:
        shutil.rmtree(temp_folder, ignore_errors=True)
    progress(STAGE_MERGE, 1.0)
    return FileResult(out_file, chunk_count=len(chunks), char_count=len(body),
                      orig_duration=time_map.orig_duration, minutes_per_speaker=minutes, models=models)


def clean_old_temp_dirs(cfg: Config) -> int:
    """Chi xoa thu muc con do chinh app tao (co danh_sach_doan.json, doan_* hoac am thanh
    tach tu video). Tra ve so thu muc da xoa."""
    base = temp_root(cfg)
    if not os.path.isdir(base):
        return 0
    removed = 0
    for name in os.listdir(base):
        p = os.path.join(base, name)
        if os.path.isdir(p) and any(t == CHUNK_LIST_FILE or t.startswith("doan_")
                                    or t.startswith(VIDEO_AUDIO_PREFIX) for t in os.listdir(p)):
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
    return removed


# --------------------------------------------------------------------------
#  MAIN
# --------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Chuyen tep am thanh hoac video thanh ban chep loi bang Google AI Studio.")
    parser.add_argument("file", nargs="+", help="Cac tep am thanh hoac video")
    parser.add_argument("--out", "--ra", dest="out", default=None,
                        help="Thu muc luu ban chep loi (mac dinh: cung thu muc voi tep goc)")
    parser.add_argument("--config", default=None, help="Duong dan config.txt")
    args = parser.parse_args()

    ensure_data_dir()
    if not args.config:
        try:
            backup = upgrade_legacy_config(CONFIG_PATH)
        except Exception as e:   # config cu hong: de nguyen, load_config ben duoi se bao loi ro rang
            backup = None
            print(f"Khong doi duoc config.txt cu sang dang moi: {e}", file=sys.stderr)
        if backup:
            print(f"Da doi config.txt sang dang moi, ban cu: {backup}", file=sys.stderr)
    cfg = load_config(args.config or CONFIG_PATH)
    if args.out is not None:
        cfg.output_dir = args.out
    setup_logging(cfg)
    client = create_client(cfg)
    if client is None:
        log.error("Chua co API key. Nhap key trong app hoac dat bien moi truong GEMINI_API_KEY.")
        sys.exit(2)

    errors = 0
    for f in args.file:
        try:
            transcribe_single_file(cfg, os.path.abspath(f), client)
        except KeyboardInterrupt:
            log.info("Da dung theo yeu cau.")
            sys.exit(130)
        except GoogleAIError as e:
            log.error("Google AI bao loi voi %s: %s", f, e)
            errors += 1
            if e.stop_queue:
                break
        except config.ConstraintError as e:
            log.error("%s", e)
            errors += 1
            break
        except Exception as e:
            log.exception("Loi khi chuyen %s: %s", f, e)
            errors += 1
    sys.exit(1 if errors else 0)



# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
GD_LAM_SACH = STAGE_CLEAN
GD_NGUOI_NOI = STAGE_DIARIZE
GD_GO_CHU = STAGE_TRANSCRIBE
GD_NOI_LAI = STAGE_MERGE
FILE_DANH_SACH_DOAN = CHUNK_LIST_FILE
FILE_SACH = CLEAN_AUDIO_FILE
FILE_GOC = ORIGINAL_AUDIO_FILE
FILE_AM_THANH_VIDEO = VIDEO_AUDIO_PREFIX
HUONG_DAN_MOC = TIMESTAMP_INSTRUCTIONS
KetQuaFile = FileResult
cai_dat_log = setup_logging
van_tay = fingerprint
thu_muc_tam_cho = temp_dir_for
ma_am_thanh = audio_hash
ma_nguoi_noi = speaker_hash
co_file_that = file_exists
ghi_van_ban = write_text
ten_khong_trung = unique_path
TienDo = ProgressTracker
KhongCoTieng = NoAudioError
NguonAudio = AudioSource
doc_danh_sach_doan = read_chunk_list
chuan_bi_doan = prepare_chunks
nhan_dien_nguoi_noi = diarize_speakers
so_theo_doi_cua = tracker_for
BoGuiDoan = ChunkDispatcher
go_chu_cac_doan = transcribe_chunks
co_tieng_noi = has_speech
dem_model = count_models
ghep_ban_go_chu = assemble_transcript
phan_dau = format_header
ban_do_day_du = full_speaker_map
tao_may_khach = create_client
chuyen_mot_file = transcribe_single_file
xoa_thu_muc_tam_cu = clean_old_temp_dirs

if __name__ == "__main__":
    main()
