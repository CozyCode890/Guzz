"""
diarization.py
Goi diarization_worker.py trong runtime rieng (runtime\\nguoi_noi, co torch +
pyannote) va quan ly token Hugging Face. Chi dung thu vien chuan.

Khac LecturerCleaner (subprocess.run, doc stderr sau khi xong):
  - Popen + luong doc stderr: tien do tung buoc cua pyannote hien len app ngay;
  - nut Dung terminate() duoc worker dang chay;
  - token Hugging Face nhap trong app (file rieng trong ho so nguoi dung) va
    truyen qua bien moi truong HF_TOKEN, khong can chay "hf auth login";
  - model tai ve HF_HOME cua app (runtime\\hf hoac <du lieu>\\hf), khong nam lan
    trong ~\\.cache cua may, de sau nay dong goi kem ban cai dat.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import subprocess
import threading
import time

from app_paths import DIARIZATION_WORKER
from google_ai import Stopped

log = logging.getLogger("Guzz")

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PREFIX = "GUZZ|"
ENV_ERROR_CODE = 2

# Trong so thoi gian cua tung buoc pyannote, de ve mot thanh tien do lien mach.
_STEP_BOUNDS = {
    "segmentation": (0.0, 0.30),
    "speaker_counting": (0.30, 0.32),
    "embeddings": (0.32, 0.95),
    "discrete_diarization": (0.95, 1.0),
}


class DiarizationError(Exception):
    def __init__(self, message: str, env_error: bool = False):
        super().__init__(message)
        self.env_error = env_error


# --------------------------------------------------------------------------
#  TOKEN HUGGING FACE
# --------------------------------------------------------------------------

def token_file_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Guzz", "hf_token.txt")


def system_token_path() -> str:
    """Noi "hf auth login" ghi token (LecturerCleaner dung cach nay)."""
    return os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "token")


def token_source() -> tuple[str | None, str | None]:
    """(token, noi tim thay) hoac (None, None)."""
    for p in (token_file_path(),):
        try:
            with open(p, "r", encoding="utf-8") as f:
                token = f.read().strip()
            if token:
                return token, p
        except OSError:
            pass
    token = (os.environ.get("HF_TOKEN") or "").strip()
    if token:
        return token, "HF_TOKEN"
    p = system_token_path()
    try:
        with open(p, "r", encoding="utf-8") as f:
            token = f.read().strip()
        if token:
            return token, p
    except OSError:
        pass
    return None, None


def save_token(token: str):
    p = token_file_path()
    token = (token or "").strip()
    if not token:
        try:
            os.remove(p)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(token)
    os.replace(tmp, p)


# --------------------------------------------------------------------------
#  MOI TRUONG
# --------------------------------------------------------------------------

def worker_env(cfg) -> dict:
    env = dict(os.environ)
    # Python embeddable bo qua PYTHONPATH, nhung Python thuong (tu chon trong app) thi khong.
    for var in ("PYTHONHOME", "PYTHONPATH"):
        env.pop(var, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["HF_HOME"] = cfg.hf_model_dir()
    env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    token, _ = token_source()
    if token:
        env["HF_TOKEN"] = token
    if cfg.diarization_offline:
        env["HF_HUB_OFFLINE"] = "1"
    else:
        env.pop("HF_HUB_OFFLINE", None)
    return env


def worker_command(cfg, wav: str | None, json_out: str | None, check_only: bool = False) -> list[str]:
    cmd = [cfg.diarization_python_path(), DIARIZATION_WORKER, "--model", cfg.diarization_model,
           "--device", cfg.diarization_device]
    if check_only:
        return cmd + ["--check"]
    cmd += [wav, "--out", json_out]
    if cfg.diarization_num_speakers > 0:
        cmd += ["--num-speakers", str(cfg.diarization_num_speakers)]
    else:
        if cfg.diarization_min_speakers > 0:
            cmd += ["--min", str(cfg.diarization_min_speakers)]
        if cfg.diarization_max_speakers > 0:
            cmd += ["--max", str(cfg.diarization_max_speakers)]
    return cmd


def missing_python_error(cfg) -> str | None:
    python = cfg.diarization_python_path()
    if os.path.isfile(python):
        return None
    return (f"Khong thay Python cua runtime nhan dien nguoi noi: {python}. "
            "Bam \"Cai dat runtime\" o trang Nhan dien nguoi noi (hoac chay install.ps1 -Diarization), "
            "hoac chon duong dan python.exe khac.")


def is_model_downloaded(cfg) -> bool:
    """Model pyannote da nam trong HF_HOME chua (khong chac day du, chi de hien trang thai)."""
    name = "models--" + cfg.diarization_model.replace("/", "--")
    return os.path.isdir(os.path.join(cfg.hf_model_dir(), "hub", name, "snapshots"))


# --------------------------------------------------------------------------
#  CHAY WORKER
# --------------------------------------------------------------------------

def _run(cmd: list[str], env: dict, timeout: float, should_stop=None, on_line=None,
         on_progress=None) -> tuple[int, str, list[str]]:
    """
    Chay worker, doc stderr tung dong. Tra ve (ma thoat, stdout, cac dong thong bao).
    on_line(str): dong thong bao GUZZ|...; on_progress(fraction 0..1, buoc).
    """
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", env=env, creationflags=CREATE_NO_WINDOW,
    )
    message: list[str] = []
    stderr_tail = collections.deque(maxlen=40)
    stdout_lines = []

    def read_stderr():
        for line in proc.stderr:
            line = line.rstrip("\r\n")
            if not line.startswith(PREFIX):
                if line.strip():
                    stderr_tail.append(line)
                continue
            content = line[len(PREFIX):]
            if content.startswith("TIEN_DO|"):
                try:
                    _, step, done, total = content.split("|")
                    head, tail = _STEP_BOUNDS.get(step, (0.0, 1.0))
                    fraction = head + (tail - head) * (int(done) / max(1, int(total)))
                except ValueError:
                    continue
                if on_progress:
                    on_progress(fraction, step)
                continue
            message.append(content)
            if on_line:
                on_line(content)

    def read_stdout():
        stdout_lines.append(proc.stdout.read())

    readers = [threading.Thread(target=read_stderr, daemon=True),
               threading.Thread(target=read_stdout, daemon=True)]
    for t in readers:
        t.start()

    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if should_stop is not None and should_stop():
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise Stopped()
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait(10)
                raise DiarizationError(f"Nhan dien nguoi noi chay qua {timeout / 60:.0f} phut ma chua xong.")
            time.sleep(0.3)
    finally:
        for t in readers:
            t.join(5)

    if proc.returncode != 0 and not message:
        message = list(stderr_tail)
    return proc.returncode, "".join(stdout_lines), message


def run_diarization(cfg, wav: str, json_out: str, should_stop=None, on_progress=None) -> None:
    """Chay pyannote tren wav, ghi json_out. Nem DiarizationError / Stopped."""
    err = missing_python_error(cfg)
    if err:
        raise DiarizationError(err, env_error=True)
    if not cfg.diarization_offline and not token_source()[0] and not is_model_downloaded(cfg):
        raise DiarizationError("Chua co token Hugging Face de tai model pyannote. Nhap token o trang "
                               "Nguoi noi.", env_error=True)

    cmd = worker_command(cfg, wav, json_out)
    log.debug("Chay worker: %s", " ".join(f'"{x}"' if " " in x else x for x in cmd))
    started_at = time.monotonic()
    code, _, message = _run(cmd, worker_env(cfg), cfg.diarization_timeout_sec, should_stop,
                            on_line=lambda d: log.info("   %s", d), on_progress=on_progress)
    if code != 0:
        details = " | ".join(message[-4:]) or f"ma thoat {code}"
        raise DiarizationError(f"Nhan dien nguoi noi that bai: {details}", env_error=(code == ENV_ERROR_CODE))
    if not os.path.isfile(json_out):
        raise DiarizationError("Worker bao xong nhung khong ghi ra file ket qua.")
    log.info("Nhan dien nguoi noi xong sau %.0f giay.", time.monotonic() - started_at)


def check_environment(cfg, timeout: float = 900, on_line=None) -> tuple[bool, dict, list[str]]:
    """Nap thu model (lan dau co the phai tai ve). Tra ve (san sang, thong tin, cac dong thong bao)."""
    err = missing_python_error(cfg)
    if err:
        return False, {}, [err]
    try:
        code, stdout, message = _run(worker_command(cfg, None, None, check_only=True),
                                     worker_env(cfg), timeout, on_line=on_line)
    except (OSError, DiarizationError) as e:
        return False, {}, [str(e)]
    info = {}
    for line in stdout.splitlines():
        try:
            info = json.loads(line)
        except ValueError:
            continue
    return code == 0 and bool(info.get("ok")), info, message


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
CO_KHONG_CUA_SO = CREATE_NO_WINDOW
TIEN_TO = PREFIX
MA_LOI_MOI_TRUONG = ENV_ERROR_CODE
LoiNhanDien = DiarizationError
duong_dan_file_token = token_file_path
duong_dan_token_he_thong = system_token_path
nguon_token = token_source
luu_token = save_token
moi_truong_worker = worker_env
lenh_worker = worker_command
loi_thieu_python = missing_python_error
model_da_tai = is_model_downloaded
chay_nhan_dien = run_diarization
kiem_tra_moi_truong = check_environment
