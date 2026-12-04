"""
app_paths.py
Moi duong dan cua Guzz tinh tu day, de ban chay tu thu muc code va ban cai dat
(installer) dung chung mot bo code.

    APP_DIR    : noi chua code va runtime (Program Files khi da cai dat)
    DATA_DIR   : noi ghi config.txt, prompt, thu muc tam, model Hugging Face
    SHARED_DIR : thu muc dung chung voi GoogleAITranscribe va Header (nhat ky +
                 su_dung.json), xem common_paths.py -- Header dung key rieng nhung
                 cung tai khoan Google, ma Google dem han muc theo tai khoan.

Ban cai dat nam trong Program Files thi khong ghi duoc vao APP_DIR, nen du lieu
mac dinh nam trong %LOCALAPPDATA%\\Guzz. Co file "portable" nam canh code (thu
muc dang phat trien, hoac ban giai nen chay khong can cai) thi du lieu nam ngay
trong APP_DIR\\data. Bien moi truong GUZZ_DATA_DIR ghi de ca hai (de chay thu).

Runtime cuc bo (install.ps1 tao ra), khong dung Python / ffmpeg cua he thong:
    runtime\\python\\      Python standalone (uv) + thu vien cua app (uv.lock)
    runtime\\nguoi_noi\\   Python standalone (uv) + torch + pyannote.audio (giu ten thu muc cu:
                          GoogleAITranscribe tim runtime nay cua Guzz de dung chung)
    runtime\\diarization\\ onnxruntime.dll + models\\*.onnx cho engine tach nguoi noi native
    runtime\\ffmpeg\\      ffmpeg.exe
    runtime\\hf\\          (tuy chon) model Hugging Face dong goi san
"""

from __future__ import annotations

import os
import shutil

from common_paths import (  # noqa: F401  (xuat lai cho gui/paths.py)
    DIR_LOG, SHARED_DIR, USAGE_FILE, log_path, migrate_legacy_logs,
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "Guzz"


def _data_dir() -> str:
    override = (os.environ.get("GUZZ_DATA_DIR") or "").strip()
    if override:
        return os.path.abspath(os.path.expandvars(override))
    if os.path.exists(os.path.join(APP_DIR, "portable")):
        return os.path.join(APP_DIR, "data")
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_NAME)


DATA_DIR = _data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "config.txt")

# Ban mau di kem code; lan dau chay (hoac bam "Khoi phuc mac dinh") thi chep sang DATA_DIR.
DEFAULT_CONFIG_TEMPLATE = os.path.join(APP_DIR, "config.default.txt")
TEMPLATE_FILES = ("prompt.txt", "prompt_diarization.txt")

RUNTIME_DIR = os.path.join(APP_DIR, "runtime")
DIARIZATION_PYTHON = os.path.join(RUNTIME_DIR, "nguoi_noi", "python.exe")
# Engine tach nguoi noi native (guzz_native): onnxruntime.dll + model ONNX.
NATIVE_DIARIZATION_DIR = os.path.join(RUNTIME_DIR, "diarization")
NATIVE_SEG_MODEL = os.path.join(NATIVE_DIARIZATION_DIR, "models", "segmentation-3.0.onnx")
NATIVE_EMB_MODEL = os.path.join(NATIVE_DIARIZATION_DIR, "models", "campplus_zh_en_advanced.onnx")
LOCAL_FFMPEG = os.path.join(RUNTIME_DIR, "ffmpeg", "ffmpeg.exe")
BUNDLED_HF_DIR = os.path.join(RUNTIME_DIR, "hf")
DIARIZATION_WORKER = os.path.join(APP_DIR, "diarization_worker.py")
INSTALL_SCRIPT = os.path.join(APP_DIR, "install.ps1")
ICON_PATH = os.path.join(APP_DIR, "gui", "assets", "icon.ico")


def to_abs_path(path: str, base: str = DATA_DIR) -> str:
    """Duong dan tuong doi (vd "tmp") tinh tu DATA_DIR; bien moi truong duoc mo rong.
    Rieng log_file tinh tu thu muc dung chung, xem log_path()."""
    path = os.path.expandvars(os.path.expanduser((path or "").strip()))
    if os.path.isabs(path):
        return path
    return os.path.join(base, path)


def default_hf_dir() -> str:
    """Model dong goi san trong runtime\\hf (ban cai dat) thi dung luon, khong thi tai ve DATA_DIR\\hf."""
    if os.path.isdir(os.path.join(BUNDLED_HF_DIR, "hub")):
        return BUNDLED_HF_DIR
    return os.path.join(DATA_DIR, "hf")


def ensure_data_dir() -> list[str]:
    """
    Tao DATA_DIR va chep cac file mau con thieu (khong ghi de file da co).
    Tra ve danh sach file vua tao, de GUI bao cho nguoi dung.
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    created = []
    for source, target in [(DEFAULT_CONFIG_TEMPLATE, CONFIG_PATH)] + [
        (os.path.join(APP_DIR, name), os.path.join(DATA_DIR, name)) for name in TEMPLATE_FILES
    ]:
        if not os.path.exists(target) and os.path.exists(source):
            shutil.copyfile(source, target)
            created.append(target)
    return created


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
TEN_APP = APP_NAME
CONFIG_MAU = DEFAULT_CONFIG_TEMPLATE
CAC_FILE_MAU = TEMPLATE_FILES
PYTHON_NGUOI_NOI = DIARIZATION_PYTHON
FFMPEG_CUC_BO = LOCAL_FFMPEG
HF_DONG_GOI = BUNDLED_HF_DIR
WORKER_NGUOI_NOI = DIARIZATION_WORKER
SCRIPT_CAI_DAT = INSTALL_SCRIPT
_thu_muc_du_lieu = _data_dir
tuyet_doi = to_abs_path
thu_muc_hf_mac_dinh = default_hf_dir
dam_bao_du_lieu = ensure_data_dir
