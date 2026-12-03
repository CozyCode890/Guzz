#!/usr/bin/env python3
"""
diarization_worker.py
Tach nguoi noi (speaker diarization) cho mot file wav bang pyannote.audio.
Lay tu C:\\LecturerCleaner\\diarization_worker.py, them bao tien do tung buoc.

File nay chay bang Python cua runtime RIENG (runtime\\nguoi_noi, co torch +
pyannote), KHONG chay bang Python cua app. App goi no qua subprocess.

Ket qua la file json:
    {
      "model": "...", "device": "cuda", "thoi_luong_giay": 7412.3,
      "num_speakers": 3,
      "doan": [{"bat_dau": 0.52, "ket_thuc": 14.1, "nguoi_noi": "SPEAKER_00"}, ...]
    }
"doan" khong chong lan nhau (moi thoi diem chi mot nguoi).

Token Hugging Face lay tu bien moi truong HF_TOKEN (app doc tu file rieng va dat
vao), noi luu model tu HF_HOME, che do khong mang tu HF_HUB_OFFLINE. Khong nhan
token qua tham so dong lenh de tranh lo trong nhat ky.

Stderr: moi dong thong bao cho nguoi doc bat dau bang "GUZZ|", dong tien do co
dang "GUZZ|TIEN_DO|<buoc>|<xong>|<tong>". Phan con lai la canh bao cua torch.

Cach dung:
    python diarization_worker.py --kiem-tra
    python diarization_worker.py bai_giang.wav --ra bai_giang.speakers.json --max 6

Ma thoat:
    0 = xong
    1 = loi khi xu ly file
    2 = moi truong chua san sang (thieu thu vien, chua co token / chua dong y
        dieu khoan model, khong co CUDA khi ep --thiet-bi cuda)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

# Windows thuong khong cho tao symlink, cache van chay duoc; bo canh bao cho gon log.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

DEFAULT_MODEL = "pyannote/speaker-diarization-community-1"

PROCESS_ERROR_CODE = 1
ENV_ERROR_CODE = 2

PREFIX = "GUZZ|"


def report(msg: str):
    print(PREFIX + msg, file=sys.stderr, flush=True)


class ProgressHook:
    """Hook cua pyannote: goi hook(buoc, artifact, file=..., total=..., completed=...)."""

    def __init__(self):
        self._last = 0.0

    def __call__(self, step, _artifact=None, file=None, total=None, completed=None):
        if total is None or completed is None:
            print(f"{PREFIX}TIEN_DO|{step}|1|1", file=sys.stderr, flush=True)
            return
        now = time.monotonic()
        if completed < total and now - self._last < 0.5:
            return
        self._last = now
        print(f"{PREFIX}TIEN_DO|{step}|{completed}|{total}", file=sys.stderr, flush=True)


def load_pipeline(model: str, device: str):
    try:
        import torch
        from pyannote.audio import Pipeline
    except Exception as e:  # ImportError, loi DLL cua torchcodec...
        report(f"Khong nap duoc torch/pyannote.audio: {e}")
        report("Chay lai install.ps1 -Diarization.")
        sys.exit(ENV_ERROR_CODE)

    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    elif device == "cuda" and not torch.cuda.is_available():
        report("Da chon thiet bi cuda nhung torch khong thay GPU CUDA.")
        sys.exit(ENV_ERROR_CODE)

    try:
        pipeline = Pipeline.from_pretrained(model, token=os.environ.get("HF_TOKEN") or None)
    except Exception as e:
        report(f"Khong tai duoc model {model}: {e}")
        report("Kiem tra: da nhap token Hugging Face chua, va da bam dong y dieu khoan tai "
               f"https://huggingface.co/{model} chua.")
        sys.exit(ENV_ERROR_CODE)
    if pipeline is None:
        report(f"Khong tai duoc model {model} (thuong do chua co token Hugging Face "
               "hoac chua dong y dieu khoan model).")
        sys.exit(ENV_ERROR_CODE)

    pipeline.to(torch.device(device))
    return pipeline, device


def read_audio(path: str):
    """
    Doc wav vao bo nho roi dua waveform cho pyannote, de khong phu thuoc
    torchcodec/FFmpeg khi giai ma file tren Windows.
    """
    import soundfile as sf
    import torch

    data, sample_rate = sf.read(path, dtype="float32", always_2d=True)  # (total_time, kenh)
    if data.shape[1] > 1:
        data = data.mean(axis=1, keepdims=True)
    waveform = torch.from_numpy(data.T.copy())  # (kenh, total_time)
    return {"waveform": waveform, "sample_rate": sample_rate}, data.shape[0] / sample_rate


def diarize(pipeline, audio: dict, num_speakers: int, min_speakers: int, max_speakers: int):
    params = {}
    if num_speakers > 0:
        params["num_speakers"] = num_speakers
    else:
        if min_speakers > 0:
            params["min_speakers"] = min_speakers
        if max_speakers > 0:
            params["max_speakers"] = max_speakers

    result = pipeline(audio, hook=ProgressHook(), **params)

    # pyannote 4: DiarizeOutput co ban "exclusive" (khong chong lan).
    # Ban cu tra thang Annotation.
    ann = getattr(result, "exclusive_speaker_diarization", None)
    if ann is None:
        ann = getattr(result, "speaker_diarization", result)

    segments = [
        {"bat_dau": round(turn.start, 3), "ket_thuc": round(turn.end, 3), "nguoi_noi": str(label)}
        for turn, _, label in ann.itertracks(yield_label=True)
    ]
    segments.sort(key=lambda d: d["bat_dau"])
    return segments


def peak_vram_mb(device: str):
    if device != "cuda":
        return None
    import torch
    return round(torch.cuda.max_memory_allocated() / 2**20)


def write_json(path: str, data: dict):
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp_path, path)


def env_info(device: str) -> dict:
    import torch
    info = {
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "cuda": torch.cuda.is_available(),
        "thiet_bi": device,
    }
    if torch.cuda.is_available():
        info["gpu"] = torch.cuda.get_device_name(0)
    try:
        import pyannote.audio
        info["pyannote"] = pyannote.audio.__version__
    except Exception:
        pass
    return info


def main():
    parser = argparse.ArgumentParser(description="Tach nguoi noi cho file wav bang pyannote.audio")
    parser.add_argument("wav", nargs="?", help="File wav can tach")
    parser.add_argument("--out", help="File json ket qua (mac dinh: <wav>.speakers.json)")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    parser.add_argument("--num-speakers", type=int, default=0, help="Biet chinh xac so nguoi (0 = tu doan)")
    parser.add_argument("--min", dest="min_speakers", type=int, default=0)
    parser.add_argument("--max", dest="max_speakers", type=int, default=0)
    parser.add_argument("--check", action="store_true",
                        help="Chi nap model de kiem tra moi truong roi thoat")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if not args.check and not args.wav:
        parser.error("can duong dan wav (hoac dung --check)")

    started_at = time.monotonic()
    report("Dang nap model...")
    pipeline, device = load_pipeline(args.model, args.device)
    report(f"Da nap model {args.model} tren {device} ({time.monotonic() - started_at:.0f}s)")

    if args.check:
        print(json.dumps({"ok": True, **env_info(device)}, ensure_ascii=False))
        return

    if not os.path.isfile(args.wav):
        report(f"Khong thay file: {args.wav}")
        sys.exit(PROCESS_ERROR_CODE)

    out_path = args.out or os.path.splitext(args.wav)[0] + ".speakers.json"

    try:
        audio, duration = read_audio(args.wav)
        report(f"Dang tach nguoi noi: {os.path.basename(args.wav)} ({duration / 60:.1f} phut)")
        diarize_started = time.monotonic()
        segments = diarize(pipeline, audio, args.num_speakers, args.min_speakers, args.max_speakers)
    except Exception as e:
        report(f"Loi khi tach nguoi noi: {type(e).__name__}: {e}")
        sys.exit(PROCESS_ERROR_CODE)

    num_speakers = len({d["nguoi_noi"] for d in segments})
    write_json(out_path, {
        "model": args.model,
        "thiet_bi": device,
        "file_wav": os.path.abspath(args.wav),
        "thoi_luong_giay": round(duration, 2),
        "giay_xu_ly": round(time.monotonic() - diarize_started, 1),
        "so_nguoi": num_speakers,
        "vram_dinh_mb": peak_vram_mb(device),
        "doan": segments,
    })
    report(f"Xong trong {time.monotonic() - diarize_started:.0f}s: {len(segments)} luot noi, {num_speakers} nguoi noi")
    print(out_path)


if __name__ == "__main__":
    main()
