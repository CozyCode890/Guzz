#!/usr/bin/env python3
"""
config.py
Doc config.txt (trong DATA_DIR, xem app_paths.py) thanh mot doi tuong Config.

config.txt dung section / key tieng Anh ([OUTPUT] output_dir, [AUDIO] denoise...).
File cu (truoc ban 1.2) dung section / key tieng Viet ([KET_QUA] thu_muc_ra...): van
doc duoc qua bang LEGACY_* ben duoi, va upgrade_legacy_config() doi han sang dang moi
(giu ban cu thanh config.txt.<ngay gio>.bak) luc app mo.

Chay truc tiep file nay de xem cau hinh doc duoc:
    python config.py
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import sys
from dataclasses import dataclass, field, fields
from datetime import datetime

from app_paths import APP_DIR, CONFIG_PATH, DATA_DIR, DEFAULT_CONFIG_TEMPLATE, DIARIZATION_PYTHON, \
    default_hf_dir, to_abs_path
from video_io import DEFAULT_VIDEO_EXTENSIONS

CHUNK_FORMATS = ("flac", "wav", "mp3")
# Luong am thanh se lay trong file video: "auto" = luong dau tien, hoac so thu tu (0, 1, ...).
AUTO_TRACK = "auto"
TRANSCRIBE_MODES = ("smart", "verbatim")

# Cach nhan dien nguoi noi, xem giai thich trong config.default.txt muc [SPEAKERS].
METHOD_PYANNOTE = "pyannote"     # pyannote tren may -> gui audio + ban do nguoi noi cho model da nang
METHOD_GEMINI = "gemini"         # model *-transcribe tu tach nguoi noi
METHOD_HYBRID = "hybrid"         # model *-transcribe cho moc tung tu, pyannote cho luot noi, ghep tren may
DIARIZATION_METHODS = (METHOD_PYANNOTE, METHOD_GEMINI, METHOD_HYBRID)
# Bo may tach nguoi noi tren may (cho cach pyannote va hybrid).
ENGINE_NATIVE = "native"         # module Rust guzz_native, ONNX chay ngay trong app (runtime\diarization)
ENGINE_PYANNOTE = "pyannote"     # diarization_worker.py trong runtime\nguoi_noi (torch + pyannote.audio)
DIARIZATION_ENGINES = (ENGINE_NATIVE, ENGINE_PYANNOTE)
DEFAULT_CLUSTER_THRESHOLD = 0.72
DELIVERY_FILE = "file"           # ban do nguoi noi tai len thanh file .txt kem audio
DELIVERY_TEXT = "text"           # ... hay chen thang vao cuoi prompt
MAP_DELIVERY_METHODS = (DELIVERY_FILE, DELIVERY_TEXT)
DEVICES = ("auto", "cuda", "cpu")
SOURCE_CLEAN = "clean"           # pyannote chay tren audio da lam sach
SOURCE_ORIGINAL = "original"     # ... hay tren file goc
DIARIZATION_SOURCES = (SOURCE_CLEAN, SOURCE_ORIGINAL)

CONFLICT_NUMBER, CONFLICT_OVERWRITE, CONFLICT_SKIP = "number", "overwrite", "skip"
CONFLICT_ACTIONS = (CONFLICT_NUMBER, CONFLICT_OVERWRITE, CONFLICT_SKIP)
ENCODINGS = ("utf-8", "utf-8-sig")
NEWLINES = ("crlf", "lf")
OPEN_NONE, OPEN_FILE, OPEN_FOLDER = "none", "file", "folder"
OPEN_WHEN_DONE_ACTIONS = (OPEN_NONE, OPEN_FILE, OPEN_FOLDER)
ON_ERROR_CONTINUE, ON_ERROR_STOP = "continue", "stop"
ON_FILE_ERROR_ACTIONS = (ON_ERROR_CONTINUE, ON_ERROR_STOP)
THEMES = ("auto", "light", "dark")
SCALES = ("auto", "1.0", "1.25", "1.5", "1.75", "2.0")
LOG_LEVELS = ("INFO", "DEBUG")

# Model *-transcribe gioi han 30 phut audio moi yeu cau khi bat tach nguoi noi / moc tung tu.
MAX_MINUTES_PER_TIMED_CHUNK = 30

# Thu tu du phong uu tien model con nhieu han muc NGAY nhat: flash-lite 500 yeu cau/ngay,
# hai model flash chi 20/ngay (3.8-flash hay bao 5xx "high demand" nen de sau 3.5-flash).
DEFAULT_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-transcribe")
# Han muc goi mien phi doc tu https://ai.dev/rate-limit ngay 2026-09-18: token/phut, yeu cau/phut, yeu cau/ngay.
DEFAULT_QUOTAS = {
    "gemini-3.5-transcribe":  (10000, 3, 25),
    "gemini-3.5-flash":      (250000, 5, 20),
    "gemini-3.8-flash":      (250000, 5, 20),
    "gemini-3.5-flash-lite": (250000, 15, 500),
}

DEFAULT_DIARIZATION_PROMPT = "prompt_diarization.txt"

# --------------------------------------------------------------------------
#  CONFIG.TXT CU (section / key tieng Viet)
# --------------------------------------------------------------------------

LEGACY_SECTIONS = {
    "OUTPUT": "KET_QUA", "AUDIO": "XU_LY_AM_THANH", "VIDEO": "XU_LY_VIDEO", "CHUNKING": "CAT_DOAN",
    "GOOGLE_AI": "GOOGLE_AI", "FALLBACK": "DOI_MODEL", "QUOTAS": "HAN_MUC", "SPEAKERS": "NGUOI_NOI",
    "QUEUE": "HANG_DOI", "GUI": "GIAO_DIEN", "SYSTEM": "HE_THONG",
}
# (section moi, key moi) -> key cu (trong section cu tuong ung)
LEGACY_KEYS = {
    ("OUTPUT", "output_dir"): "thu_muc_ra",
    ("OUTPUT", "filename_template"): "mau_ten_file",
    ("OUTPUT", "extension"): "duoi_file_ra",
    ("OUTPUT", "on_conflict"): "khi_trung_ten",
    ("OUTPUT", "encoding"): "ma_hoa",
    ("OUTPUT", "newline"): "xuong_dong",
    ("OUTPUT", "add_header"): "them_phan_dau",
    ("OUTPUT", "mark_chunks"): "danh_dau_doan",
    ("OUTPUT", "save_speaker_map"): "luu_ban_do_nguoi_noi",
    ("OUTPUT", "save_clean_audio"): "luu_audio_da_lam_sach",
    ("OUTPUT", "open_when_done"): "mo_khi_xong",

    ("AUDIO", "extensions"): "duoi_file_nhan",
    ("AUDIO", "denoise"): "khu_on",
    ("AUDIO", "sample_rate"): "tan_so_lay_mau",
    ("AUDIO", "target_dbfs"): "target_dbfs",
    ("AUDIO", "trim_silence"): "cat_khoang_lang",
    ("AUDIO", "min_silence_len"): "min_silence_len",
    ("AUDIO", "silence_thresh_offset"): "silence_thresh_offset",
    ("AUDIO", "keep_silence"): "keep_silence",
    ("AUDIO", "noise_sample_sec"): "noise_sample_sec",
    ("AUDIO", "bandpass_low"): "bandpass_thap",
    ("AUDIO", "bandpass_high"): "bandpass_cao",
    ("AUDIO", "prop_decrease"): "ty_le_giam_on",
    ("AUDIO", "level_window_sec"): "can_bang_am_luong_giay",
    ("AUDIO", "transient_clamp_db"): "chan_tieng_dot_ngot_db",

    ("VIDEO", "accept_video"): "nhan_file_video",
    ("VIDEO", "extensions"): "duoi_file_video",
    ("VIDEO", "audio_track"): "rung_am_thanh",
    ("VIDEO", "extract_first"): "tach_am_thanh_truoc",
    ("VIDEO", "extract_format"): "dinh_dang_tach",
    ("VIDEO", "save_extracted"): "luu_am_thanh_tach",
    ("VIDEO", "skip_silent"): "bo_qua_video_khong_tieng",

    ("CHUNKING", "chunk_minutes"): "phut_moi_doan",
    ("CHUNKING", "search_seconds"): "giay_tim_cho_cat",
    ("CHUNKING", "min_last_chunk_seconds"): "giay_doan_cuoi_toi_thieu",
    ("CHUNKING", "format"): "dinh_dang_doan",

    ("GOOGLE_AI", "model"): "model",
    ("GOOGLE_AI", "transcribe_mode"): "che_do_go_chu",
    ("GOOGLE_AI", "languages"): "ngon_ngu",
    ("GOOGLE_AI", "vocabulary"): "tu_vung",
    ("GOOGLE_AI", "prompt_file"): "file_prompt",
    ("GOOGLE_AI", "store_on_server"): "luu_tren_server",
    ("GOOGLE_AI", "token_rate_limit"): "gioi_han_token_moi_phut",
    ("GOOGLE_AI", "timeout_seconds"): "timeout_giay",
    ("GOOGLE_AI", "chunk_retries"): "so_lan_thu_moi_doan",
    ("GOOGLE_AI", "delete_remote_file"): "xoa_file_tren_server",

    ("FALLBACK", "enabled"): "bat",
    ("FALLBACK", "models"): "model_du_phong",
    ("FALLBACK", "retries_before_switch"): "so_lan_thu_truoc_khi_doi",
    ("FALLBACK", "overload_lock_minutes"): "phut_khoa_khi_qua_tai",
    ("FALLBACK", "return_to_main_model"): "quay_lai_model_chinh",
    ("FALLBACK", "switch_wait_threshold_sec"): "doi_khi_cho_qua_giay",
    ("FALLBACK", "max_all_locked_wait_min"): "cho_toi_da_khi_het_model_phut",
    ("FALLBACK", "proactive_daily_lock"): "khoa_truoc_khi_cham_han_muc",

    ("SPEAKERS", "enabled"): "bat",
    ("SPEAKERS", "method"): "cach_nhan_dien",
    ("SPEAKERS", "python_path"): "duong_dan_python",
    ("SPEAKERS", "pyannote_model"): "model_pyannote",
    ("SPEAKERS", "model_dir"): "thu_muc_model",
    ("SPEAKERS", "offline"): "chi_dung_model_da_tai",
    ("SPEAKERS", "device"): "thiet_bi",
    ("SPEAKERS", "num_speakers"): "so_nguoi",
    ("SPEAKERS", "min_speakers"): "so_nguoi_it_nhat",
    ("SPEAKERS", "max_speakers"): "so_nguoi_nhieu_nhat",
    ("SPEAKERS", "run_on"): "chay_tren",
    ("SPEAKERS", "timeout_minutes"): "timeout_phut",
    ("SPEAKERS", "smooth"): "lam_muot",
    ("SPEAKERS", "sandwich_max_sec"): "kep_toi_da_giay",
    ("SPEAKERS", "sandwich_gap_sec"): "kep_nghi_giay",
    ("SPEAKERS", "density_window_sec"): "mat_do_cua_so_giay",
    ("SPEAKERS", "density_min_sec"): "mat_do_toi_thieu_giay",
    ("SPEAKERS", "merge_gap_sec"): "gop_luot_cach_nhau_giay",
    ("SPEAKERS", "label_main_speaker"): "dat_ten_nguoi_chinh",
    ("SPEAKERS", "main_label"): "ten_nguoi_chinh",
    ("SPEAKERS", "other_label"): "ten_nguoi_khac",
    ("SPEAKERS", "generic_label"): "ten_chung",
    ("SPEAKERS", "map_delivery"): "cach_gui_ban_do",
    ("SPEAKERS", "prompt_file"): "file_prompt",
    ("SPEAKERS", "timestamps"): "moc_thoi_gian",
    ("SPEAKERS", "paragraph_template"): "mau_doan",
    ("SPEAKERS", "max_paragraph_sec"): "gop_doan_toi_da_giay",
    ("SPEAKERS", "paragraph_gap_sec"): "gop_khoang_lang_giay",
    ("SPEAKERS", "mark_review"): "danh_dau_xem_lai",

    ("QUEUE", "on_file_error"): "khi_file_loi",
    ("QUEUE", "notify_when_done"): "thong_bao_khi_xong",
    ("QUEUE", "sound_when_done"): "am_bao_khi_xong",
    ("QUEUE", "keep_awake"): "chong_ngu",
    ("QUEUE", "remember_browse_folder"): "nho_thu_muc_chon_file",
    ("QUEUE", "browse_folder"): "thu_muc_chon_file",
    ("QUEUE", "include_subfolders"): "them_thu_muc_con",

    ("GUI", "language"): "ngon_ngu",
    ("GUI", "theme"): "chu_de",
    ("GUI", "accent_color"): "mau_nhan",
    ("GUI", "mica"): "hieu_ung_mica",
    ("GUI", "scale"): "ty_le_hien_thi",
    ("GUI", "log_font_size"): "co_chu_nhat_ky",
    ("GUI", "remember_window"): "nho_kich_thuoc_cua_so",

    ("SYSTEM", "temp_folder"): "thu_muc_tam",
    ("SYSTEM", "delete_temp_when_done"): "xoa_thu_muc_tam_khi_xong",
    ("SYSTEM", "ffmpeg_path"): "duong_dan_ffmpeg",
    ("SYSTEM", "log_file"): "file_log",
    ("SYSTEM", "log_level"): "muc_nhat_ky",
    ("SYSTEM", "log_size_mb"): "dung_luong_log_mb",
    ("SYSTEM", "old_log_count"): "so_file_log_cu",
}
# Gia tri cu -> moi cua cac lua chon
LEGACY_VALUES = {
    ("OUTPUT", "on_conflict"): {"danh_so": CONFLICT_NUMBER, "ghi_de": CONFLICT_OVERWRITE, "bo_qua": CONFLICT_SKIP},
    ("OUTPUT", "open_when_done"): {"khong": OPEN_NONE, "thu_muc": OPEN_FOLDER},
    ("SPEAKERS", "method"): {"ket_hop": METHOD_HYBRID},
    ("SPEAKERS", "map_delivery"): {"van_ban": DELIVERY_TEXT},
    ("SPEAKERS", "run_on"): {"da_lam_sach": SOURCE_CLEAN, "goc": SOURCE_ORIGINAL},
    ("QUEUE", "on_file_error"): {"tiep_tuc": ON_ERROR_CONTINUE, "dung": ON_ERROR_STOP},
}
# Ma bam cache trong thu muc tam tinh tu gia tri CU: doi ten gia tri khong lam app gui lai
# cac doan da chep loi xong, hay chay lai pyannote.
_HASH_VALUES = {METHOD_HYBRID: "ket_hop", DELIVERY_TEXT: "van_ban", SOURCE_CLEAN: "da_lam_sach",
                SOURCE_ORIGINAL: "goc"}

# Bien trong mau ten file va mau doan van: ten moi -> ten cu (ten cu van dung duoc).
FILENAME_FIELDS = {"name": "ten", "recorded": "ngay_ghi", "date": "ngay", "time": "gio", "model": "model"}
PARAGRAPH_FIELDS = {"time": "moc", "speaker": "nguoi", "text": "noi_dung"}
LEGACY_PROMPT_FILES = {"prompt_nguoi_noi.txt": DEFAULT_DIARIZATION_PROMPT}


def hash_value(value):
    """Gia tri dua vao ma bam cache: gia tri cu neu co (xem _HASH_VALUES)."""
    return _HASH_VALUES.get(value, value)


def is_transcribe_model(model: str) -> bool:
    """Model chuyen chep loi (gemini-3.5-transcribe...) chi nhan audio, khong nhan prompt hay file kem."""
    return "transcribe" in (model or "").lower()


def valid_diarization_methods(model: str) -> tuple:
    """
    Cach nhan dien nguoi noi dung duoc voi model:
      *-transcribe : gemini (Google tu tach giong) va hybrid (can moc tung tu cua Google).
                     pyannote + prompt bi khoa vi model nay khong nhan prompt / file kem.
      model da nang: chi pyannote + prompt. Tach giong tren Google (gemini, hybrid) bi khoa.
    """
    return (METHOD_GEMINI, METHOD_HYBRID) if is_transcribe_model(model) else (METHOD_PYANNOTE,)


def model_matches_method(model: str, method: str | None) -> bool:
    """method None = tat nhan dien nguoi noi: model nao cung duoc."""
    return method is None or method in valid_diarization_methods(model)


def closest_alternative_method(model: str, method: str) -> str:
    """Cach gan nhat hop voi model: pyannote <-> hybrid (deu dung pyannote tren may), gemini -> pyannote."""
    valid = valid_diarization_methods(model)
    if method in valid:
        return method
    if method == METHOD_PYANNOTE and METHOD_HYBRID in valid:
        return METHOD_HYBRID
    if method == METHOD_HYBRID and METHOD_PYANNOTE in valid:
        return METHOD_PYANNOTE
    return valid[0]


class ConstraintError(ValueError):
    """Model va cach nhan dien khong di cung nhau: file nao cung se loi, nen dung ca hang doi."""
    stop_queue = True


def _template_values(fields_map: dict, values: dict) -> dict:
    """Gia tri cho str.format(): ca ten moi lan ten cu cua moi bien."""
    out = dict(values)
    out.update({old: values[new] for new, old in fields_map.items() if new in values})
    return out


@dataclass
class Config:
    # ---- [OUTPUT] ----
    output_dir: str = ""                 # rong = cung thu muc voi file audio
    filename_template: str = "{name}"
    output_ext: str = ".txt"
    on_conflict: str = CONFLICT_NUMBER
    encoding: str = "utf-8"
    newline: str = "crlf"
    add_header: bool = False
    mark_chunks: bool = False
    save_speaker_map: bool = False
    save_clean_audio: bool = False
    open_when_done: str = OPEN_NONE

    # ---- [AUDIO] ----
    accepted_extensions: tuple = (".m4a", ".flac", ".mp3", ".wav", ".wma", ".aac", ".ogg", ".opus")
    denoise: bool = True
    sample_rate: int = 16000
    target_dbfs: float = -16.0
    silence_trimming: bool = True
    min_silence_len: int = 700
    silence_thresh_offset: int = 16
    keep_silence: int = 300
    noise_sample_sec: float = 2.0
    bandpass_low: int = 80
    bandpass_high: int = 8000
    prop_decrease: float = 0.85
    level_window_sec: float = 0.0
    transient_clamp_db: float = 0.0        # 0 = tat

    # ---- [VIDEO] ----
    accept_video: bool = True
    video_extensions: tuple = DEFAULT_VIDEO_EXTENSIONS
    video_audio_track: str = AUTO_TRACK
    video_extract_first: bool = True
    video_extract_format: str = "flac"
    video_save_extracted: bool = False
    video_skip_silent: bool = True

    # ---- [CHUNKING] ----
    chunk_minutes: float = 10.0
    chunk_search_seconds: float = 20.0
    min_last_chunk_seconds: float = 60.0
    chunk_format: str = "flac"

    # ---- [GOOGLE_AI] ----
    model: str = "gemini-3.5-flash"
    transcribe_mode: str = "smart"
    languages: tuple = ()
    vocabulary: tuple = ()
    prompt_file: str = "prompt.txt"
    store_on_server: bool = False
    timeout_seconds: int = 600
    chunk_retries: int = 4
    delete_remote_file: bool = True
    token_rate_limit: int = 10000

    # ---- [FALLBACK] ----
    auto_switch_model: bool = True
    fallback_models: tuple = DEFAULT_FALLBACK_MODELS
    retries_before_switch: int = 2
    overload_lock_minutes: float = 10.0
    return_to_main_model: bool = True
    switch_wait_threshold_sec: int = 0
    max_all_locked_wait_min: float = 20.0
    proactive_daily_lock: bool = True

    # ---- [QUOTAS] ---- ten model -> (token/phut, yeu cau/phut, yeu cau/ngay)
    model_quotas: dict = field(default_factory=lambda: dict(DEFAULT_QUOTAS))

    # ---- [SPEAKERS] ----
    diarization_enabled: bool = False
    diarization_method: str = METHOD_PYANNOTE
    diarization_engine: str = ENGINE_NATIVE
    diarization_cluster_threshold: float = DEFAULT_CLUSTER_THRESHOLD
    diarization_python: str = "auto"
    diarization_model: str = "pyannote/speaker-diarization-community-1"
    diarization_model_dir: str = "auto"
    diarization_offline: bool = False
    diarization_device: str = "auto"
    diarization_num_speakers: int = 0
    diarization_min_speakers: int = 1
    diarization_max_speakers: int = 6
    diarization_source: str = SOURCE_CLEAN
    diarization_timeout_sec: int = 3600
    diarization_smooth: bool = True
    diarization_sandwich_max_sec: float = 3.0
    diarization_sandwich_gap_sec: float = 1.0
    diarization_density_window_sec: float = 60.0
    diarization_density_min_sec: float = 15.0
    diarization_merge_gap_sec: float = 1.0
    diarization_label_main: bool = True
    diarization_main_label: str = "Giảng viên"
    diarization_other_label: str = "Người hỏi"
    diarization_generic_label: str = "Người nói"
    diarization_map_delivery: str = DELIVERY_FILE
    diarization_prompt_file: str = DEFAULT_DIARIZATION_PROMPT
    diarization_timestamps: bool = True
    diarization_paragraph_template: str = "[{time}] {speaker}: {text}"
    diarization_max_paragraph_sec: float = 60.0
    diarization_paragraph_gap_sec: float = 3.0
    diarization_mark_review: bool = True

    # ---- [QUEUE] ----
    queue_on_error: str = ON_ERROR_CONTINUE
    notify_when_done: bool = True
    sound_when_done: bool = True
    keep_awake: bool = True
    remember_browse_folder: bool = True
    browse_folder: str = ""
    include_subfolders: bool = False

    # ---- [GUI] ----
    ui_language: str = "vi"
    theme: str = "auto"
    accent_color: str = ""
    mica: bool = True
    scale: str = "auto"
    log_font_size: int = 12
    remember_window_size: bool = True

    # ---- [SYSTEM] ----
    temp_folder: str = "tmp"
    delete_temp_when_done: bool = True
    ffmpeg_path: str = "auto"
    log_file: str = r"logs\guzz.log"
    log_level: str = "INFO"
    log_size_mb: int = 2
    old_log_count: int = 5

    # ---------- Google AI ----------

    def is_transcribe_model(self, model: str | None = None) -> bool:
        return is_transcribe_model(model if model is not None else self.model)

    def current_diarization_method(self) -> str | None:
        """Cach nhan dien nguoi noi dang dung, None neu tat."""
        return self.diarization_method if self.diarization_enabled else None

    def model_chain(self) -> list[str]:
        """
        Thu tu model se thu: model chinh roi cac model du phong (neu bat tu doi model) hop voi
        cach nhan dien dang chon, bo trung. Moi model trong chuoi deu nhan cung mot kieu yeu cau.
        """
        method = self.current_diarization_method()
        chain = [self.model]
        if self.auto_switch_model:
            for m in self.fallback_models:
                if m and m not in chain and model_matches_method(m, method):
                    chain.append(m)
        return chain

    def quota_for(self, model: str) -> tuple[int, int, int]:
        """Han muc khai bao trong [QUOTAS]; chua khai bao thi (token_rate_limit, 0, 0)."""
        return tuple(self.model_quotas.get(model) or (self.token_rate_limit, 0, 0))

    def requires_pyannote(self) -> bool:
        return self.diarization_enabled and self.diarization_method in (METHOD_PYANNOTE, METHOD_HYBRID)

    def read_prompt(self) -> str:
        return _read_prompt_file(self.prompt_file)

    def read_diarization_prompt(self) -> str:
        return _read_prompt_file(self.diarization_prompt_file)

    # ---------- video ----------

    def is_video_file(self, path: str) -> bool:
        return os.path.splitext(path)[1].lower() in self.video_extensions

    def all_accepted_extensions(self) -> tuple:
        """Moi duoi file duoc nhan khi chon / keo tha: audio, va video neu dang bat."""
        if not self.accept_video:
            return tuple(self.accepted_extensions)
        return tuple(self.accepted_extensions) + tuple(
            d for d in self.video_extensions if d not in self.accepted_extensions)

    def requires_video_audio_extraction(self) -> bool:
        """Luu am thanh trich xuat thi phai trich xuat, du tat extract_first."""
        return self.video_extract_first or self.video_save_extracted

    # ---------- nguoi noi ----------

    def diarization_python_path(self) -> str:
        if not self.diarization_python or self.diarization_python.lower() == "auto":
            return DIARIZATION_PYTHON
        return to_abs_path(self.diarization_python)

    def hf_model_dir(self) -> str:
        if not self.diarization_model_dir or self.diarization_model_dir.lower() == "auto":
            return default_hf_dir()
        return to_abs_path(self.diarization_model_dir)

    # ---------- ket qua ----------

    def output_filename(self, audio_path: str, recorded_at: datetime | None = None,
                        now: datetime | None = None) -> str:
        """Ten ban chep loi (khong kem thu muc) theo filename_template."""
        now = now or datetime.now()
        if recorded_at is None:
            try:
                recorded_at = datetime.fromtimestamp(os.path.getctime(audio_path))
            except OSError:
                recorded_at = now
        name = self.filename_template.format(**_template_values(FILENAME_FIELDS, {
            "name": os.path.splitext(os.path.basename(audio_path))[0],
            "recorded": recorded_at.strftime("%Y-%m-%d_%H%M"),
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H%M"),
            "model": self.model,
        }))
        return sanitize_filename(name) + self.output_ext

    def output_folder(self, audio_path: str) -> str:
        if self.output_dir.strip():
            return to_abs_path(self.output_dir, base=os.path.dirname(os.path.abspath(audio_path)))
        return os.path.dirname(os.path.abspath(audio_path))


def prompt_path(name: str) -> str:
    """File prompt trong thu muc du lieu; chua co (xoa nham, chua chay app lan nao) thi dung ban mau."""
    p = to_abs_path(name)
    if not os.path.exists(p) and not os.path.isabs(os.path.expandvars(name)):
        for candidate in (name, LEGACY_PROMPT_FILES.get(name)):
            if candidate and os.path.exists(to_abs_path(candidate)):
                return to_abs_path(candidate)
            if candidate and os.path.exists(os.path.join(APP_DIR, candidate)):
                return os.path.join(APP_DIR, candidate)
    return p


def _read_prompt_file(name: str) -> str:
    with open(prompt_path(name), "r", encoding="utf-8-sig") as f:
        return f.read().strip()


_FORBIDDEN_CHARS = r'<>:"/\|?*'


def sanitize_filename(name: str) -> str:
    """Bo cac ky tu Windows khong cho dat ten file."""
    for c in _FORBIDDEN_CHARS:
        name = name.replace(c, "-")
    return name.strip().strip(".") or "transcript"


def _bool(s: str, default=False) -> bool:
    if s is None:
        return default
    return s.strip().lower() in ("true", "1", "yes", "co", "y", "on")


def _split_list(s: str) -> tuple:
    return tuple(x.strip() for x in (s or "").split(",") if x.strip())


def read_quota_spec(name: str, s: str) -> tuple[int, int, int]:
    """'10000, 0, 25' -> (10000, 0, 25). Thieu so thi coi la 0."""
    parts = [x.strip() for x in (s or "").split(",")]
    try:
        nums = [max(0, int(float(x))) if x else 0 for x in parts[:3]]
    except ValueError:
        raise ValueError(f"[QUOTAS] {name} = '{s}' khong hop le. Ghi <token/phut>, <yeu cau/phut>, "
                         "<yeu cau/ngay>, vi du 10000, 0, 25.") from None
    return tuple(nums + [0] * (3 - len(nums)))


def _choice(section: str, key: str, value: str, choices: tuple, strict: bool = True) -> str:
    """Gia tri phai nam trong choices (gia tri cu duoc doi sang moi). strict = False (tuy chon
    giao dien): sai thi lay gia tri dau."""
    value = LEGACY_VALUES.get((section, key), {}).get(value, value)
    if value in choices:
        return value
    if not strict:
        return choices[0]
    raise ValueError(f"[{section}] {key} = '{value}' khong hop le. "
                     f"Dung mot trong: {', '.join(choices)}.")


class _Section:
    """Mot section cua config.txt, doc duoc ca key moi lan key cu (section cu) cua no."""

    def __init__(self, cp: configparser.ConfigParser, name: str):
        self.name = name
        self._new = cp[name] if cp.has_section(name) else None
        legacy = LEGACY_SECTIONS.get(name)
        self._old = cp[legacy] if legacy and cp.has_section(legacy) else None

    def get(self, key: str, default=None):
        if self._new is not None and key in self._new:
            return self._new.get(key)
        old_key = LEGACY_KEYS.get((self.name, key))
        if self._old is not None and old_key and old_key in self._old:
            return self._old.get(old_key)
        return default

    def _num(self, key: str, default, conv):
        raw = self.get(key)
        if raw is None or not raw.strip():
            return default
        try:
            return conv(raw.strip())
        except ValueError:
            raise ValueError(f"[{self.name}] {key} = '{raw}' khong phai so.") from None

    def getint(self, key: str, default: int) -> int:
        return self._num(key, default, lambda s: int(float(s)))

    def getfloat(self, key: str, default: float) -> float:
        return self._num(key, default, float)

    def choice(self, key: str, default: str, choices: tuple, strict: bool = True, upper: bool = False) -> str:
        raw = (self.get(key, default) or "").strip()
        return _choice(self.name, key, raw.upper() if upper else raw.lower(), choices, strict)


def _extensions(s: str) -> tuple:
    return tuple(e.lower() if e.startswith(".") else "." + e.lower() for e in _split_list(s))


def _read_parser(path: str) -> configparser.ConfigParser:
    # interpolation=None: neu khong configparser se coi dau % trong duong dan
    # kieu %LOCALAPPDATA% la cu phap noi suy va nem loi.
    # delimiters chi co "=": paragraph_template co dau ":" ("{speaker}: {text}").
    cp = configparser.ConfigParser(
        inline_comment_prefixes=("#", ";"), interpolation=None, delimiters=("=",)
    )
    with open(path, "r", encoding="utf-8-sig") as f:
        cp.read_file(f)
    return cp


def load_config(path: str = CONFIG_PATH) -> Config:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Khong tim thay file cau hinh: {path}")
    cp = _read_parser(path)

    out = _Section(cp, "OUTPUT")
    audio = _Section(cp, "AUDIO")
    video = _Section(cp, "VIDEO")
    chunk = _Section(cp, "CHUNKING")
    google = _Section(cp, "GOOGLE_AI")
    fallback = _Section(cp, "FALLBACK")
    spk = _Section(cp, "SPEAKERS")
    queue = _Section(cp, "QUEUE")
    gui = _Section(cp, "GUI")
    system = _Section(cp, "SYSTEM")
    d = Config()

    ext = (out.get("extension", ".txt") or "").strip().lower() or ".txt"
    quota_sec = "QUOTAS" if cp.has_section("QUOTAS") else LEGACY_SECTIONS["QUOTAS"]

    cfg = Config(
        output_dir=(out.get("output_dir", "") or "").strip(),
        filename_template=(out.get("filename_template", "") or "").strip() or d.filename_template,
        output_ext=ext if ext.startswith(".") else "." + ext,
        on_conflict=out.choice("on_conflict", CONFLICT_NUMBER, CONFLICT_ACTIONS),
        encoding=out.choice("encoding", "utf-8", ENCODINGS),
        newline=out.choice("newline", "crlf", NEWLINES),
        add_header=_bool(out.get("add_header"), False),
        mark_chunks=_bool(out.get("mark_chunks"), False),
        save_speaker_map=_bool(out.get("save_speaker_map"), False),
        save_clean_audio=_bool(out.get("save_clean_audio"), False),
        open_when_done=out.choice("open_when_done", OPEN_NONE, OPEN_WHEN_DONE_ACTIONS),

        accepted_extensions=_extensions(audio.get("extensions", ",".join(d.accepted_extensions))),
        denoise=_bool(audio.get("denoise"), True),
        sample_rate=audio.getint("sample_rate", 16000) or 16000,
        target_dbfs=audio.getfloat("target_dbfs", -16.0),
        silence_trimming=_bool(audio.get("trim_silence"), True),
        min_silence_len=audio.getint("min_silence_len", 700),
        silence_thresh_offset=audio.getint("silence_thresh_offset", 16),
        keep_silence=audio.getint("keep_silence", 300),
        noise_sample_sec=audio.getfloat("noise_sample_sec", 2.0),
        bandpass_low=audio.getint("bandpass_low", 80),
        bandpass_high=audio.getint("bandpass_high", 8000),
        prop_decrease=audio.getfloat("prop_decrease", 0.85),
        level_window_sec=audio.getfloat("level_window_sec", 0.0),
        transient_clamp_db=max(0.0, audio.getfloat("transient_clamp_db", 0.0)),

        accept_video=_bool(video.get("accept_video"), True),
        video_extensions=_extensions(video.get("extensions", ",".join(d.video_extensions))),
        video_audio_track=(video.get("audio_track", AUTO_TRACK) or "").strip().lower() or AUTO_TRACK,
        video_extract_first=_bool(video.get("extract_first"), True),
        video_extract_format=(video.get("extract_format", "flac") or "").strip().lower().lstrip("."),
        video_save_extracted=_bool(video.get("save_extracted"), False),
        video_skip_silent=_bool(video.get("skip_silent"), True),

        chunk_minutes=chunk.getfloat("chunk_minutes", 10.0),
        chunk_search_seconds=chunk.getfloat("search_seconds", 20.0),
        min_last_chunk_seconds=chunk.getfloat("min_last_chunk_seconds", 60.0),
        chunk_format=(chunk.get("format", "flac") or "").strip().lower().lstrip("."),

        model=(google.get("model", d.model) or "").strip(),
        transcribe_mode=google.choice("transcribe_mode", "smart", TRANSCRIBE_MODES),
        languages=_split_list(google.get("languages", "")),
        vocabulary=_split_list(google.get("vocabulary", "")),
        prompt_file=(google.get("prompt_file", "") or "").strip() or d.prompt_file,
        store_on_server=_bool(google.get("store_on_server"), False),
        timeout_seconds=google.getint("timeout_seconds", 600),
        chunk_retries=google.getint("chunk_retries", 4),
        delete_remote_file=_bool(google.get("delete_remote_file"), True),
        token_rate_limit=max(0, google.getint("token_rate_limit", 10000)),

        auto_switch_model=_bool(fallback.get("enabled"), True),
        fallback_models=_split_list(fallback.get("models", ",".join(d.fallback_models))),
        retries_before_switch=max(1, fallback.getint("retries_before_switch", 2)),
        overload_lock_minutes=max(0.0, fallback.getfloat("overload_lock_minutes", 10.0)),
        return_to_main_model=_bool(fallback.get("return_to_main_model"), True),
        switch_wait_threshold_sec=max(0, fallback.getint("switch_wait_threshold_sec", 0)),
        max_all_locked_wait_min=max(0.0, fallback.getfloat("max_all_locked_wait_min", 20.0)),
        proactive_daily_lock=_bool(fallback.get("proactive_daily_lock"), True),
        # Co section han muc thi no THAY bang mac dinh (khong tron vao).
        model_quotas=({name: read_quota_spec(name, value) for name, value in cp.items(quota_sec)
                       if value is not None} if cp.has_section(quota_sec) else dict(DEFAULT_QUOTAS)),

        diarization_enabled=_bool(spk.get("enabled"), False),
        diarization_method=spk.choice("method", METHOD_PYANNOTE, DIARIZATION_METHODS),
        diarization_engine=spk.choice("engine", ENGINE_NATIVE, DIARIZATION_ENGINES),
        diarization_cluster_threshold=spk.getfloat("cluster_threshold", DEFAULT_CLUSTER_THRESHOLD),
        diarization_python=(spk.get("python_path", "") or "").strip() or "auto",
        diarization_model=(spk.get("pyannote_model", "") or "").strip() or d.diarization_model,
        diarization_model_dir=(spk.get("model_dir", "") or "").strip() or "auto",
        diarization_offline=_bool(spk.get("offline"), False),
        diarization_device=spk.choice("device", "auto", DEVICES),
        diarization_num_speakers=max(0, spk.getint("num_speakers", 0)),
        diarization_min_speakers=max(0, spk.getint("min_speakers", 1)),
        diarization_max_speakers=max(0, spk.getint("max_speakers", 6)),
        diarization_source=spk.choice("run_on", SOURCE_CLEAN, DIARIZATION_SOURCES),
        diarization_timeout_sec=int(spk.getfloat("timeout_minutes", 60) * 60),
        diarization_smooth=_bool(spk.get("smooth"), True),
        diarization_sandwich_max_sec=spk.getfloat("sandwich_max_sec", 3.0),
        diarization_sandwich_gap_sec=spk.getfloat("sandwich_gap_sec", 1.0),
        diarization_density_window_sec=spk.getfloat("density_window_sec", 60.0),
        diarization_density_min_sec=spk.getfloat("density_min_sec", 15.0),
        diarization_merge_gap_sec=max(0.0, spk.getfloat("merge_gap_sec", 1.0)),
        diarization_label_main=_bool(spk.get("label_main_speaker"), True),
        diarization_main_label=(spk.get("main_label", "") or "").strip() or d.diarization_main_label,
        diarization_other_label=(spk.get("other_label", "") or "").strip() or d.diarization_other_label,
        diarization_generic_label=(spk.get("generic_label", "") or "").strip() or d.diarization_generic_label,
        diarization_map_delivery=spk.choice("map_delivery", DELIVERY_FILE, MAP_DELIVERY_METHODS),
        diarization_prompt_file=(spk.get("prompt_file", "") or "").strip() or d.diarization_prompt_file,
        diarization_timestamps=_bool(spk.get("timestamps"), True),
        diarization_paragraph_template=((spk.get("paragraph_template", "") or "").strip()
                                        or d.diarization_paragraph_template),
        diarization_max_paragraph_sec=max(0.0, spk.getfloat("max_paragraph_sec", 60.0)),
        diarization_paragraph_gap_sec=max(0.0, spk.getfloat("paragraph_gap_sec", 3.0)),
        diarization_mark_review=_bool(spk.get("mark_review"), True),

        queue_on_error=queue.choice("on_file_error", ON_ERROR_CONTINUE, ON_FILE_ERROR_ACTIONS),
        notify_when_done=_bool(queue.get("notify_when_done"), True),
        sound_when_done=_bool(queue.get("sound_when_done"), True),
        keep_awake=_bool(queue.get("keep_awake"), True),
        remember_browse_folder=_bool(queue.get("remember_browse_folder"), True),
        browse_folder=(queue.get("browse_folder", "") or "").strip(),
        include_subfolders=_bool(queue.get("include_subfolders"), False),

        # Tuy chon giao dien viet sai thi lay mac dinh, khong lam hong ca viec chuyen doi.
        ui_language=gui.choice("language", "vi", ("vi", "en"), strict=False),
        theme=gui.choice("theme", "auto", THEMES, strict=False),
        accent_color=(gui.get("accent_color", "") or "").strip(),
        mica=_bool(gui.get("mica"), True),
        scale=gui.choice("scale", "auto", SCALES, strict=False),
        log_font_size=min(32, max(8, gui.getint("log_font_size", 12))),
        remember_window_size=_bool(gui.get("remember_window"), True),

        temp_folder=(system.get("temp_folder", "") or "").strip() or "tmp",
        delete_temp_when_done=_bool(system.get("delete_temp_when_done"), True),
        ffmpeg_path=(system.get("ffmpeg_path", "") or "").strip() or "auto",
        log_file=(system.get("log_file", "") or "").strip() or d.log_file,
        log_level=system.choice("log_level", "INFO", LOG_LEVELS, strict=False, upper=True),
        log_size_mb=max(1, system.getint("log_size_mb", 2)),
        old_log_count=max(0, system.getint("old_log_count", 5)),
    )
    validate_config(cfg)
    return cfg


def validate_config(cfg: Config):
    """Bao loi som nhung gia tri lam hong viec chuyen doi. GUI goi truoc khi luu."""
    if not cfg.model:
        raise ValueError("[GOOGLE_AI] model dang de trong.")
    # GUI dung lai Config tu cac o tren man hinh: chan gia tri la truoc khi ghi xuong config.txt.
    for section, key, value, choices in (
        ("SPEAKERS", "method", cfg.diarization_method, DIARIZATION_METHODS),
        ("SPEAKERS", "engine", cfg.diarization_engine, DIARIZATION_ENGINES),
        ("SPEAKERS", "map_delivery", cfg.diarization_map_delivery, MAP_DELIVERY_METHODS),
        ("SPEAKERS", "device", cfg.diarization_device, DEVICES),
        ("SPEAKERS", "run_on", cfg.diarization_source, DIARIZATION_SOURCES),
        ("OUTPUT", "on_conflict", cfg.on_conflict, CONFLICT_ACTIONS),
        ("OUTPUT", "encoding", cfg.encoding, ENCODINGS),
        ("OUTPUT", "newline", cfg.newline, NEWLINES),
        ("OUTPUT", "open_when_done", cfg.open_when_done, OPEN_WHEN_DONE_ACTIONS),
        ("QUEUE", "on_file_error", cfg.queue_on_error, ON_FILE_ERROR_ACTIONS),
    ):
        if not isinstance(value, str):
            value = repr(value)
        if value not in choices:
            raise ValueError(f"[{section}] {key} = '{value}' khong hop le. Dung mot trong: {', '.join(choices)}.")
    if cfg.chunk_minutes <= 0:
        raise ValueError("[CHUNKING] chunk_minutes phai lon hon 0.")
    if cfg.chunk_format not in CHUNK_FORMATS:
        raise ValueError(f"[CHUNKING] format = '{cfg.chunk_format}' khong hop le. "
                         f"Dung mot trong: {', '.join(CHUNK_FORMATS)}.")
    if cfg.video_extract_format not in CHUNK_FORMATS:
        raise ValueError(f"[VIDEO] extract_format = '{cfg.video_extract_format}' khong hop le. "
                         f"Dung mot trong: {', '.join(CHUNK_FORMATS)}.")
    track = (cfg.video_audio_track or "").strip().lower()
    if track != AUTO_TRACK and not track.isdigit():
        raise ValueError(f"[VIDEO] audio_track = '{cfg.video_audio_track}' khong hop le. "
                         f"Dung '{AUTO_TRACK}' hoac so thu tu luong am thanh (0, 1, 2...).")
    if cfg.diarization_enabled and cfg.diarization_method != METHOD_PYANNOTE \
            and cfg.chunk_minutes > MAX_MINUTES_PER_TIMED_CHUNK:
        raise ValueError(f"[CHUNKING] chunk_minutes toi da {MAX_MINUTES_PER_TIMED_CHUNK} khi nhan dien "
                         "nguoi noi bang model *-transcribe (Google gioi han 30 phut moi yeu cau).")
    if cfg.diarization_min_speakers and cfg.diarization_max_speakers \
            and cfg.diarization_min_speakers > cfg.diarization_max_speakers:
        raise ValueError("[SPEAKERS] min_speakers lon hon max_speakers.")
    if cfg.diarization_cluster_threshold <= 0:
        raise ValueError("[SPEAKERS] cluster_threshold phai lon hon 0.")
    try:
        cfg.filename_template.format(**_template_values(FILENAME_FIELDS, dict.fromkeys(FILENAME_FIELDS, "x")))
    except (KeyError, IndexError, ValueError) as e:
        raise ValueError(f"[OUTPUT] filename_template = '{cfg.filename_template}' khong hop le ({e}). "
                         "Dung cac bien {name} {recorded} {date} {time} {model}.") from None
    try:
        cfg.diarization_paragraph_template.format(**_template_values(PARAGRAPH_FIELDS,
                                                                     dict.fromkeys(PARAGRAPH_FIELDS, "x")))
    except (KeyError, IndexError, ValueError) as e:
        raise ValueError(f"[SPEAKERS] paragraph_template = '{cfg.diarization_paragraph_template}' khong hop le "
                         f"({e}). Dung cac bien {{time}} {{speaker}} {{text}}.") from None


def constraint_error(cfg: Config) -> str | None:
    """Thong bao neu model chinh khong di duoc voi cach nhan dien nguoi noi dang bat."""
    method = cfg.current_diarization_method()
    if model_matches_method(cfg.model, method):
        return None
    if method == METHOD_PYANNOTE:
        return (f"Cach nhan dien 'tren may + prompt' (method = pyannote) can model da nang (nhan duoc prompt), "
                f"nhung model dang chon '{cfg.model}' la *-transcribe. Doi model (vd gemini-3.5-flash) hoac chon cach Ket hop / "
                "Gemini tu tach.")
    return (f"Cach nhan dien '{method}' tach giong tren Google nen can model *-transcribe, nhung model dang chon "
            f"'{cfg.model}' khong phai. Doi model sang gemini-3.5-transcribe hoac chon cach nhan dien tren may "
            "+ prompt (method = pyannote).")


def temp_root(cfg: Config) -> str:
    return to_abs_path(cfg.temp_folder)


# --------------------------------------------------------------------------
#  DOI CONFIG.TXT CU SANG DANG MOI
# --------------------------------------------------------------------------

_SECTION_LINE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_KEY_LINE = re.compile(r"^(\s*)([^#;=\s][^=]*?)(\s*=\s*)(.*?)\s*$")
_INLINE_COMMENT = re.compile(r"\s[#;]")


def is_legacy_config(path: str) -> bool:
    """config.txt con section tieng Viet (truoc ban 1.2)."""
    try:
        cp = _read_parser(path)
    except (OSError, configparser.Error):
        return False
    return any(cp.has_section(old) and old != new for new, old in LEGACY_SECTIONS.items())


def _upgrade_value(section: str, key: str, value: str) -> str:
    value = LEGACY_VALUES.get((section, key), {}).get(value.strip().lower(), value)
    if (section, key) == ("OUTPUT", "filename_template"):
        for new, old in FILENAME_FIELDS.items():
            value = value.replace("{" + old + "}", "{" + new + "}")
    elif (section, key) == ("SPEAKERS", "paragraph_template"):
        for new, old in PARAGRAPH_FIELDS.items():
            value = value.replace("{" + old + "}", "{" + new + "}")
    # prompt_file giu nguyen ten file: prompt_nguoi_noi.txt cua nguoi dung co the da sua tay.
    return value


def upgrade_legacy_config(path: str = CONFIG_PATH, template: str = DEFAULT_CONFIG_TEMPLATE) -> str | None:
    """
    Doi config.txt cu (key tieng Viet) sang dang moi: lay ban mau config.default.txt (ghi chu
    moi), dien lai moi gia tri nguoi dung da dat. Key ban cu khong co thi lay dung gia tri app
    da dung khi doc ban cu (mac dinh trong code), nen doi xong app chay y het truoc.
    Ban cu giu lai thanh <path>.<ngay gio>.bak. Tra ve duong dan ban cu, None neu khong can doi.
    """
    if not os.path.exists(path) or not os.path.exists(template) or not is_legacy_config(path):
        return None
    cp = _read_parser(path)
    effective = load_config(path)     # gia tri app dang dung (bao loi som neu ban cu hong)
    by_key = {(sec, key): _format_setting(effective, sec, key) for sec, key in LEGACY_KEYS}
    for (sec, key), old_key in LEGACY_KEYS.items():
        if cp.has_section(sec) and key in cp[sec]:
            continue                   # file lai: key moi de len key cu, y het _Section.get
        old_sec = LEGACY_SECTIONS[sec]
        if cp.has_section(old_sec) and old_key in cp[old_sec]:
            by_key[(sec, key)] = _upgrade_value(sec, key, _split_comment(cp[old_sec][old_key] or "")[0])
    # Cung vay cho han muc: co [QUOTAS] thi load_config doc [QUOTAS], khong doc [HAN_MUC] nua.
    quotas_sec = "QUOTAS" if cp.has_section("QUOTAS") else LEGACY_SECTIONS["QUOTAS"]
    quotas = ([(k, v) for k, v in cp.items(quotas_sec) if v is not None] if cp.has_section(quotas_sec)
              else [(m, ", ".join(str(x) for x in q)) for m, q in DEFAULT_QUOTAS.items()])

    with open(template, "r", encoding="utf-8-sig") as f:
        lines = f.readlines()
    out, section = [], None
    for line in lines:
        m = _SECTION_LINE.match(line)
        if m:
            if section == "QUOTAS":
                _flush_quotas(out, quotas)
            section = m.group(1).strip()
            out.append(line)
            continue
        m = _KEY_LINE.match(line.rstrip("\r\n"))
        if m and section == "QUOTAS":
            continue                       # thay bang han muc cua nguoi dung o cuoi section
        if m and (section, m.group(2).strip()) in by_key:
            comment = _split_comment(m.group(4))[1]
            new = f"{m.group(1)}{m.group(2)}{m.group(3).rstrip()} {by_key[(section, m.group(2).strip())]}".rstrip()
            out.append(new + (f"  {comment}" if comment else "") + "\n")
            continue
        out.append(line)
    if section == "QUOTAS":
        _flush_quotas(out, quotas)

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(out)
    try:
        load_config(tmp)               # ban moi phai doc duoc, khong thi de nguyen file cu
    except Exception:
        os.remove(tmp)
        raise
    backup = path + datetime.now().strftime(".%Y%m%d_%H%M%S.bak")
    shutil.copyfile(path, backup)
    os.replace(tmp, path)
    return backup


def _split_comment(value: str) -> tuple[str, str]:
    m = _INLINE_COMMENT.search(value)
    if not m:
        return value, ""
    return value[:m.start()].rstrip(), value[m.start() + 1:]


def _flush_quotas(out: list[str], quotas: list[tuple[str, str]]):
    """Chen han muc tung model truoc cac dong trong o cuoi section [QUOTAS]."""
    tail = []
    while out and not out[-1].strip():
        tail.append(out.pop())
    width = max((len(k) for k, _ in quotas), default=0)
    out.extend(f"{k.ljust(width)} = {v}\n" for k, v in quotas)
    out.extend(reversed(tail or ["\n"]))


_SETTING_ATTRS = {
    ("OUTPUT", "output_dir"): "output_dir", ("OUTPUT", "filename_template"): "filename_template",
    ("OUTPUT", "extension"): "output_ext", ("OUTPUT", "on_conflict"): "on_conflict",
    ("OUTPUT", "encoding"): "encoding", ("OUTPUT", "newline"): "newline", ("OUTPUT", "add_header"): "add_header",
    ("OUTPUT", "mark_chunks"): "mark_chunks", ("OUTPUT", "save_speaker_map"): "save_speaker_map",
    ("OUTPUT", "save_clean_audio"): "save_clean_audio", ("OUTPUT", "open_when_done"): "open_when_done",
    ("AUDIO", "extensions"): "accepted_extensions", ("AUDIO", "denoise"): "denoise",
    ("AUDIO", "sample_rate"): "sample_rate", ("AUDIO", "target_dbfs"): "target_dbfs",
    ("AUDIO", "trim_silence"): "silence_trimming", ("AUDIO", "min_silence_len"): "min_silence_len",
    ("AUDIO", "silence_thresh_offset"): "silence_thresh_offset", ("AUDIO", "keep_silence"): "keep_silence",
    ("AUDIO", "noise_sample_sec"): "noise_sample_sec", ("AUDIO", "bandpass_low"): "bandpass_low",
    ("AUDIO", "bandpass_high"): "bandpass_high", ("AUDIO", "prop_decrease"): "prop_decrease",
    ("AUDIO", "level_window_sec"): "level_window_sec", ("AUDIO", "transient_clamp_db"): "transient_clamp_db",
    ("VIDEO", "accept_video"): "accept_video", ("VIDEO", "extensions"): "video_extensions",
    ("VIDEO", "audio_track"): "video_audio_track", ("VIDEO", "extract_first"): "video_extract_first",
    ("VIDEO", "extract_format"): "video_extract_format", ("VIDEO", "save_extracted"): "video_save_extracted",
    ("VIDEO", "skip_silent"): "video_skip_silent",
    ("CHUNKING", "chunk_minutes"): "chunk_minutes", ("CHUNKING", "search_seconds"): "chunk_search_seconds",
    ("CHUNKING", "min_last_chunk_seconds"): "min_last_chunk_seconds", ("CHUNKING", "format"): "chunk_format",
    ("GOOGLE_AI", "model"): "model", ("GOOGLE_AI", "transcribe_mode"): "transcribe_mode",
    ("GOOGLE_AI", "languages"): "languages", ("GOOGLE_AI", "vocabulary"): "vocabulary",
    ("GOOGLE_AI", "prompt_file"): "prompt_file", ("GOOGLE_AI", "store_on_server"): "store_on_server",
    ("GOOGLE_AI", "token_rate_limit"): "token_rate_limit", ("GOOGLE_AI", "timeout_seconds"): "timeout_seconds",
    ("GOOGLE_AI", "chunk_retries"): "chunk_retries", ("GOOGLE_AI", "delete_remote_file"): "delete_remote_file",
    ("FALLBACK", "enabled"): "auto_switch_model", ("FALLBACK", "models"): "fallback_models",
    ("FALLBACK", "retries_before_switch"): "retries_before_switch",
    ("FALLBACK", "overload_lock_minutes"): "overload_lock_minutes",
    ("FALLBACK", "return_to_main_model"): "return_to_main_model",
    ("FALLBACK", "switch_wait_threshold_sec"): "switch_wait_threshold_sec",
    ("FALLBACK", "max_all_locked_wait_min"): "max_all_locked_wait_min",
    ("FALLBACK", "proactive_daily_lock"): "proactive_daily_lock",
    ("SPEAKERS", "enabled"): "diarization_enabled", ("SPEAKERS", "method"): "diarization_method",
    ("SPEAKERS", "engine"): "diarization_engine", ("SPEAKERS", "cluster_threshold"): "diarization_cluster_threshold",
    ("SPEAKERS", "python_path"): "diarization_python", ("SPEAKERS", "pyannote_model"): "diarization_model",
    ("SPEAKERS", "model_dir"): "diarization_model_dir", ("SPEAKERS", "offline"): "diarization_offline",
    ("SPEAKERS", "device"): "diarization_device", ("SPEAKERS", "num_speakers"): "diarization_num_speakers",
    ("SPEAKERS", "min_speakers"): "diarization_min_speakers", ("SPEAKERS", "max_speakers"): "diarization_max_speakers",
    ("SPEAKERS", "run_on"): "diarization_source", ("SPEAKERS", "timeout_minutes"): "diarization_timeout_sec",
    ("SPEAKERS", "smooth"): "diarization_smooth", ("SPEAKERS", "sandwich_max_sec"): "diarization_sandwich_max_sec",
    ("SPEAKERS", "sandwich_gap_sec"): "diarization_sandwich_gap_sec",
    ("SPEAKERS", "density_window_sec"): "diarization_density_window_sec",
    ("SPEAKERS", "density_min_sec"): "diarization_density_min_sec",
    ("SPEAKERS", "merge_gap_sec"): "diarization_merge_gap_sec",
    ("SPEAKERS", "label_main_speaker"): "diarization_label_main",
    ("SPEAKERS", "main_label"): "diarization_main_label", ("SPEAKERS", "other_label"): "diarization_other_label",
    ("SPEAKERS", "generic_label"): "diarization_generic_label",
    ("SPEAKERS", "map_delivery"): "diarization_map_delivery", ("SPEAKERS", "prompt_file"): "diarization_prompt_file",
    ("SPEAKERS", "timestamps"): "diarization_timestamps",
    ("SPEAKERS", "paragraph_template"): "diarization_paragraph_template",
    ("SPEAKERS", "max_paragraph_sec"): "diarization_max_paragraph_sec",
    ("SPEAKERS", "paragraph_gap_sec"): "diarization_paragraph_gap_sec",
    ("SPEAKERS", "mark_review"): "diarization_mark_review",
    ("QUEUE", "on_file_error"): "queue_on_error", ("QUEUE", "notify_when_done"): "notify_when_done",
    ("QUEUE", "sound_when_done"): "sound_when_done", ("QUEUE", "keep_awake"): "keep_awake",
    ("QUEUE", "remember_browse_folder"): "remember_browse_folder", ("QUEUE", "browse_folder"): "browse_folder",
    ("QUEUE", "include_subfolders"): "include_subfolders",
    ("GUI", "language"): "ui_language", ("GUI", "theme"): "theme", ("GUI", "accent_color"): "accent_color",
    ("GUI", "mica"): "mica", ("GUI", "scale"): "scale", ("GUI", "log_font_size"): "log_font_size",
    ("GUI", "remember_window"): "remember_window_size",
    ("SYSTEM", "temp_folder"): "temp_folder", ("SYSTEM", "delete_temp_when_done"): "delete_temp_when_done",
    ("SYSTEM", "ffmpeg_path"): "ffmpeg_path", ("SYSTEM", "log_file"): "log_file",
    ("SYSTEM", "log_level"): "log_level", ("SYSTEM", "log_size_mb"): "log_size_mb",
    ("SYSTEM", "old_log_count"): "old_log_count",
}


def setting_attr(section: str, key: str) -> str:
    """Thuoc tinh cua Config ung voi mot key trong config.txt."""
    return _SETTING_ATTRS[(section, key)]


def _format_setting(cfg: Config, section: str, key: str) -> str:
    """Gia tri mot thuoc tinh cua Config, viet lai theo cu phap config.txt."""
    value = getattr(cfg, _SETTING_ATTRS[(section, key)])
    if (section, key) == ("SPEAKERS", "timeout_minutes"):
        return f"{value / 60:g}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, tuple):
        return ", ".join(value)
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
CAC_DINH_DANG_DOAN = CHUNK_FORMATS
RUNG_TU_DONG = AUTO_TRACK
CAC_CHE_DO_GO_CHU = TRANSCRIBE_MODES
NN_PYANNOTE, NN_GEMINI, NN_KET_HOP = METHOD_PYANNOTE, METHOD_GEMINI, METHOD_HYBRID
CAC_CACH_NHAN_DIEN = DIARIZATION_METHODS
CAC_CACH_GUI_BAN_DO = MAP_DELIVERY_METHODS
CAC_THIET_BI = DEVICES
CAC_NGUON_NHAN_DIEN = DIARIZATION_SOURCES
CAC_KHI_TRUNG_TEN = CONFLICT_ACTIONS
CAC_MA_HOA = ENCODINGS
CAC_XUONG_DONG = NEWLINES
CAC_MO_KHI_XONG = OPEN_WHEN_DONE_ACTIONS
CAC_KHI_FILE_LOI = ON_FILE_ERROR_ACTIONS
CAC_CHU_DE = THEMES
CAC_TY_LE = SCALES
CAC_MUC_NHAT_KY = LOG_LEVELS
PHUT_TOI_DA_KHI_CO_MOC_TU = MAX_MINUTES_PER_TIMED_CHUNK
MODEL_DU_PHONG_MAC_DINH = DEFAULT_FALLBACK_MODELS
HAN_MUC_MAC_DINH = DEFAULT_QUOTAS
CauHinh = Config
LoiRangBuoc = ConstraintError
la_model_go_chu = is_transcribe_model
cac_cach_hop_le = valid_diarization_methods
model_hop_voi_cach = model_matches_method
cach_thay_the = closest_alternative_method
duong_dan_prompt = prompt_path
lam_sach_ten_file = sanitize_filename
doc_han_muc = read_quota_spec
doc_cau_hinh = load_config
kiem_tra = validate_config
loi_rang_buoc = constraint_error
thu_muc_tam_goc = temp_root

# Thuoc tinh cu cua Config -> thuoc tinh moi cua Config (doc va ghi deu duoc).
_LEGACY_ATTRS = {
    "thu_muc_ra": "output_dir", "mau_ten_file": "filename_template", "duoi_file_ra": "output_ext",
    "khi_trung_ten": "on_conflict", "ma_hoa": "encoding", "xuong_dong": "newline",
    "them_phan_dau": "add_header", "danh_dau_doan": "mark_chunks",
    "luu_ban_do_nguoi_noi": "save_speaker_map", "luu_audio_da_lam_sach": "save_clean_audio",
    "mo_khi_xong": "open_when_done", "duoi_file_nhan": "accepted_extensions", "khu_on": "denoise",
    "tan_so_lay_mau": "sample_rate", "cat_khoang_lang": "silence_trimming",
    "chan_dot_ngot_db": "transient_clamp_db", "nhan_file_video": "accept_video",
    "duoi_file_video": "video_extensions", "video_rung_am_thanh": "video_audio_track",
    "video_tach_truoc": "video_extract_first", "video_dinh_dang_tach": "video_extract_format",
    "video_luu_am_thanh_tach": "video_save_extracted", "video_bo_qua_khong_tieng": "video_skip_silent",
    "phut_moi_doan": "chunk_minutes", "giay_tim_cho_cat": "chunk_search_seconds",
    "giay_doan_cuoi_toi_thieu": "min_last_chunk_seconds", "dinh_dang_doan": "chunk_format",
    "che_do_go_chu": "transcribe_mode", "ngon_ngu": "languages", "tu_vung": "vocabulary",
    "file_prompt": "prompt_file", "luu_tren_server": "store_on_server", "timeout_giay": "timeout_seconds",
    "so_lan_thu_moi_doan": "chunk_retries", "xoa_file_tren_server": "delete_remote_file",
    "gioi_han_token_moi_phut": "token_rate_limit", "tu_doi_model": "auto_switch_model",
    "model_du_phong": "fallback_models", "so_lan_thu_truoc_khi_doi": "retries_before_switch",
    "phut_khoa_khi_qua_tai": "overload_lock_minutes", "quay_lai_model_chinh": "return_to_main_model",
    "doi_khi_cho_qua_giay": "switch_wait_threshold_sec", "cho_toi_da_khi_het_model_phut": "max_all_locked_wait_min",
    "khoa_truoc_khi_cham_han_muc": "proactive_daily_lock", "han_muc_model": "model_quotas",
    "nn_bat": "diarization_enabled", "nn_cach": "diarization_method", "nn_python": "diarization_python",
    "nn_model": "diarization_model", "nn_thu_muc_model": "diarization_model_dir",
    "nn_ngoai_tuyen": "diarization_offline", "nn_thiet_bi": "diarization_device",
    "nn_so_nguoi": "diarization_num_speakers", "nn_it_nhat": "diarization_min_speakers",
    "nn_nhieu_nhat": "diarization_max_speakers", "nn_chay_tren": "diarization_source",
    "nn_timeout_giay": "diarization_timeout_sec", "nn_lam_muot": "diarization_smooth",
    "nn_kep_toi_da_giay": "diarization_sandwich_max_sec", "nn_kep_nghi_giay": "diarization_sandwich_gap_sec",
    "nn_mat_do_cua_so_giay": "diarization_density_window_sec",
    "nn_mat_do_toi_thieu_giay": "diarization_density_min_sec", "nn_gop_luot_giay": "diarization_merge_gap_sec",
    "nn_dat_ten_nguoi_chinh": "diarization_label_main", "nn_ten_nguoi_chinh": "diarization_main_label",
    "nn_ten_nguoi_khac": "diarization_other_label", "nn_ten_chung": "diarization_generic_label",
    "nn_cach_gui": "diarization_map_delivery", "nn_file_prompt": "diarization_prompt_file",
    "nn_moc_thoi_gian": "diarization_timestamps", "nn_mau_doan": "diarization_paragraph_template",
    "nn_gop_doan_toi_da_giay": "diarization_max_paragraph_sec",
    "nn_gop_khoang_lang_giay": "diarization_paragraph_gap_sec", "nn_danh_dau_xem_lai": "diarization_mark_review",
    "khi_file_loi": "queue_on_error", "thong_bao_khi_xong": "notify_when_done",
    "am_bao_khi_xong": "sound_when_done", "chong_ngu": "keep_awake",
    "nho_thu_muc_chon_file": "remember_browse_folder", "thu_muc_chon_file": "browse_folder",
    "them_thu_muc_con": "include_subfolders", "ngon_ngu_giao_dien": "ui_language", "chu_de": "theme",
    "mau_nhan": "accent_color", "ty_le": "scale", "co_chu_nhat_ky": "log_font_size",
    "nho_cua_so": "remember_window_size", "thu_muc_tam": "temp_folder",
    "xoa_thu_muc_tam_khi_xong": "delete_temp_when_done", "duong_dan_ffmpeg": "ffmpeg_path",
    "file_log": "log_file", "muc_nhat_ky": "log_level", "dung_luong_log_mb": "log_size_mb",
    "so_file_log_cu": "old_log_count",
}
assert set(_LEGACY_ATTRS.values()) <= {f.name for f in fields(Config)}


def _legacy_property(new_name: str) -> property:
    return property(lambda self: getattr(self, new_name), lambda self, v: setattr(self, new_name, v))


for _old, _new in _LEGACY_ATTRS.items():
    setattr(Config, _old, _legacy_property(_new))
for _old, _new in (("la_model_go_chu", "is_transcribe_model"), ("cach_nhan_dien", "current_diarization_method"),
                   ("chuoi_model", "model_chain"), ("han_muc_cua", "quota_for"), ("can_pyannote", "requires_pyannote"),
                   ("doc_prompt", "read_prompt"), ("doc_prompt_nguoi_noi", "read_diarization_prompt"),
                   ("la_file_video", "is_video_file"), ("cac_duoi_nhan", "all_accepted_extensions"),
                   ("can_tach_am_thanh_video", "requires_video_audio_extraction"),
                   ("duong_dan_python_nguoi_noi", "diarization_python_path"), ("thu_muc_model_hf", "hf_model_dir"),
                   ("ten_file_ra", "output_filename"), ("thu_muc_ket_qua", "output_folder")):
    setattr(Config, _old, getattr(Config, _new))
del _old, _new


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    cfg = load_config()
    print(f"Du lieu        : {DATA_DIR}")
    print(f"Thu muc ra     : {cfg.output_dir or '(cung thu muc voi file audio)'}")
    print(f"Mau ten file   : {cfg.filename_template}{cfg.output_ext}")
    print(f"Khu on         : {cfg.denoise}   Cat khoang lang: {cfg.silence_trimming}")
    print(f"Cat doan       : {cfg.chunk_minutes:g} phut/doan, dinh dang {cfg.chunk_format}")
    print(f"Video          : {'nhan' if cfg.accept_video else 'khong nhan'}, luong am thanh "
          f"{cfg.video_audio_track}, trich xuat truoc: {cfg.video_extract_first}")
    print(f"Model          : {' -> '.join(cfg.model_chain())}")
    print(f"Nguoi noi      : {cfg.diarization_method if cfg.diarization_enabled else 'tat'}")
    if constraint_error(cfg):
        print(f"CANH BAO       : {constraint_error(cfg)}")
    if cfg.requires_pyannote() and cfg.diarization_engine == ENGINE_NATIVE:
        print(f"Bo may         : native (nguong gom cum {cfg.diarization_cluster_threshold:g})")
    elif cfg.requires_pyannote():
        print(f"Python pyannote: {cfg.diarization_python_path()}")
        print(f"Model HF       : {cfg.diarization_model} ({cfg.hf_model_dir()})")
