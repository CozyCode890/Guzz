"""
common_paths.py
Thu muc dung chung cua Guzz, GoogleAITranscribe va Header.

Ba app dung API KEY KHAC NHAU nhung chung MOT TAI KHOAN Google. Google tinh han
muc theo tai khoan (du an), KHONG theo tung key: RPM / TPM / RPD tren trang usage
la so cong lai cua ca ba app. Vi vay so theo doi han muc phai la MOT:

  - model bi 429 o app nay thi app kia cung phai tranh;
  - moi yeu cau app nay gui deu tru vao han muc app kia con lai.

(Truoc day Header giu so rieng, vi tuong key rieng thi han muc rieng. Sai: hai key
cung mot tai khoan an chung bo dem cua Google, nen ca hai app deu tuong minh con
han muc, cung gui tiep va cung an 429.)

    %LOCALAPPDATA%\\GoogleAI\\
        su_dung.json        luot dung + khoa han muc, CA BA app doc/ghi (co khoa file)
        su_dung.json.khoa   file khoa lien tien trinh, khong co noi dung
        logs\\guzz.log       nhat ky Guzz
        logs\\google_ai_transcribe.log
        logs\\header.log

Bien moi truong GOOGLEAI_DIR_CHUNG ghi de thu muc tren (de chay thu, hay ban
portable muon giu moi thu canh app).

CHU Y: file "portable" va bien GUZZ_DATA_DIR / HEADER_DATA_DIR chi doi cho RIENG cua
tung app (config.txt, prompt, viec\\, ui_state.json), KHONG doi thu muc nay -- ban
portable hay ban da cai thi ba app van phai gap nhau o cung mot so han muc.

Nhung thu rieng cua tung app (config.txt, prompt, tmp, state.json, ui_state.json, va
API KEY -- Header mot key rieng, Guzz / GoogleAITranscribe dung chung key) van o cho cu.

File nay giong het o ca ba app: sua ben nay thi chep sang ben kia.
"""

from __future__ import annotations

import os
import shutil

SHARED_NAME = "GoogleAI"
USAGE_FILENAME = "su_dung.json"

APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _shared_root() -> str:
    override = (os.environ.get("GOOGLEAI_DIR_CHUNG") or "").strip()
    if override:
        return os.path.abspath(os.path.expandvars(os.path.expanduser(override)))
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, SHARED_NAME)


SHARED_DIR = _shared_root()
DIR_LOG = os.path.join(SHARED_DIR, "logs")
USAGE_FILE = os.path.join(SHARED_DIR, USAGE_FILENAME)


def shared_abs_path(path: str) -> str:
    """Duong dan tuong doi (vd "logs\\header.log") tinh tu SHARED_DIR; bien moi truong duoc mo rong."""
    path = os.path.expandvars(os.path.expanduser((path or "").strip()))
    if os.path.isabs(path):
        return path
    return os.path.join(SHARED_DIR, path)


def log_path(log_file: str) -> str:
    """Noi ghi nhat ky theo [HE_THONG] file_log: duong dan tuong doi tinh tu thu muc dung chung."""
    return shared_abs_path(log_file or os.path.join("logs", "app.log"))


# --------------------------------------------------------------------------
#  CHUYEN DU LIEU CU (mot lan, khong bat nguoi dung lam gi)
# --------------------------------------------------------------------------

def legacy_dirs() -> list[str]:
    """Nhung noi ba app tung ghi su_dung.json va logs\\ truoc khi gop."""
    profile = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    result: list[str] = []
    for d in (APP_DIR,                                    # GoogleAITranscribe: canh ma nguon
              os.path.join(APP_DIR, "data"),              # Guzz / Header ban portable
              os.path.join(profile, "Guzz"),              # Guzz ban da cai
              os.path.join(profile, "Header"),            # Header ban da cai (con api_key.txt rieng)
              os.path.join(profile, "GoogleAITranscribe")):
        d = os.path.abspath(d)
        if os.path.isdir(d) and os.path.normcase(d) != os.path.normcase(SHARED_DIR) and d not in result:
            result.append(d)
    return result


def legacy_usage_files() -> list[str]:
    """su_dung.json con sot lai o cho cu, cho quota.merge_legacy_usage_files() gop vao file chung."""
    return [p for p in (os.path.join(d, USAGE_FILENAME) for d in legacy_dirs()) if os.path.isfile(p)]


def migrate_legacy_logs() -> list[str]:
    """
    Chuyen file nhat ky cu (<noi cu>\\logs\\*.log*) sang <chung>\\logs, mot lan.
    File dang bi mo (app kia dang chay) hay trung ten thi bo qua, khong lam hong gi.
    """
    moved = []
    for folder in legacy_dirs():
        old = os.path.join(folder, "logs")
        if not os.path.isdir(old):
            continue
        for name in sorted(os.listdir(old)):
            source = os.path.join(old, name)
            target = os.path.join(DIR_LOG, name)
            if ".log" not in name or not os.path.isfile(source) or os.path.exists(target):
                continue
            try:
                os.makedirs(DIR_LOG, exist_ok=True)
                shutil.move(source, target)
                moved.append(target)
            except OSError:
                pass         # file dang mo, hay khong co quyen: cu de nguyen cho cu
        try:
            os.rmdir(old)    # don thu muc rong
        except OSError:
            pass
    return moved
