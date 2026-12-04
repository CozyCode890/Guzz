"""
audio_io.py
Doc / ghi audio bang cach goi thang ffmpeg (lay tu GoogleAITranscribe).

Khac GoogleAITranscribe: tim ffmpeg trong runtime\\ffmpeg cua app truoc, roi moi
toi duong dan tu khai bao va PATH, de ban cai dat khong phu thuoc may nguoi dung
da cai ffmpeg hay chua.

VI SAO KHONG DUNG pydub NHU LecturerCleaner:
  - pydub goi ffmpeg ma khong co co CREATE_NO_WINDOW. App GUI chay bang
    pythonw.exe (khong co console), nen moi lan goi Windows lai bat len mot cua
    so console den roi tat.
  - pydub ha tan so lay mau bang audioop, module da bi go khoi Python 3.13.
  - Doc qua pydub phai giu ca ban raw_data lan AudioSegment trong RAM.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import wave

import numpy as np

import native
from app_paths import LOCAL_FFMPEG

OUTPUT_SAMPLE_WIDTH = 2          # luon ghi PCM 16-bit
_MAX_AMPLITUDE = 32768.0        # bien do toi da cua mau 16-bit

# App GUI chay bang pythonw (khong co console); khong co co nay moi lan goi
# ffmpeg.exe se bat len mot cua so console den.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_CODECS = {
    "flac": ["-c:a", "flac", "-f", "flac"],
    "mp3": ["-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"],
}

# GUI dat gia tri nay theo [SYSTEM] ffmpeg_path ("" hoac "auto" = tu tim).
custom_ffmpeg_path = ""


def find_ffmpeg() -> str:
    override = os.path.expandvars((custom_ffmpeg_path or "").strip())
    if override and override.lower() != "auto":
        if os.path.isfile(override):
            return override
        raise RuntimeError(f"Khong thay ffmpeg tai duong dan da khai bao: {override}")
    if os.path.isfile(LOCAL_FFMPEG):
        return LOCAL_FFMPEG
    p = shutil.which("ffmpeg")
    if not p:
        raise RuntimeError(
            "Khong tim thay ffmpeg. Chay install.ps1 de chep ffmpeg vao runtime\\ffmpeg, "
            "hoac khai bao duong dan ffmpeg.exe trong trang Cai dat."
        )
    return p


def read_audio(path: str, sr: int = 16000, track: int | None = None) -> np.ndarray:
    """
    Giai ma mot file audio (hoac phan tieng cua mot file video) thanh mang float32
    mono [-1, 1] o tan so sr. rung = chi so rung tieng can lay khi file co nhieu
    rung (video nhieu thu tieng); None = de ffmpeg chon rung mac dinh.
    Thu ban Rust (guzz_native) truoc; no tra None khi khong tu giai ma duoc thi
    dung ffmpeg. GUZZ_NATIVE_DISABLE=1 bo qua ban Rust.
    """
    mod = native.load()
    if mod is not None:
        samples = mod.read_audio(path, int(sr), None if track is None else int(track))
        if samples is not None:
            return samples
    cmd = [
        find_ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", path,
    ]
    if track is not None:
        cmd += ["-map", f"0:a:{int(track)}"]
    cmd += [
        "-vn", "-ac", "1", "-ar", str(int(sr)),
        "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1",
    ]
    result = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", "replace").strip()[-600:]
        raise RuntimeError(f"ffmpeg khong doc duoc {os.path.basename(path)}: {err}")
    num_bytes = len(result.stdout) - len(result.stdout) % OUTPUT_SAMPLE_WIDTH
    if num_bytes == 0:
        raise RuntimeError(f"File {os.path.basename(path)} khong co du lieu am thanh.")
    samples = np.frombuffer(result.stdout, dtype=np.int16, count=num_bytes // OUTPUT_SAMPLE_WIDTH)
    return samples.astype(np.float32) / _MAX_AMPLITUDE


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")


def get_audio_duration(path: str) -> float | None:
    """
    Thoi luong (giay) doc tu phan dau file, khong giai ma ca file. None neu ffmpeg
    khong doc duoc. Khong can ffprobe: "ffmpeg -i" in dong "Duration:" ra stderr.
    """
    try:
        result = subprocess.run([find_ffmpeg(), "-hide_banner", "-nostdin", "-i", path],
                                capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=30)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return None
    m = _DURATION_RE.search(result.stderr.decode("utf-8", "replace"))
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def transcode(src: str, out: str, sr: int = 16000, track: int | None = None):
    """Doi thang mot file sang mono sr Hz (dinh dang theo duoi file ra), khong nap vao RAM.
    rung: chi so rung tieng can lay khi file co nhieu rung (xem read_audio)."""
    tmp_path = out + ".part"
    formatter = os.path.splitext(out)[1].lstrip(".").lower()
    cmd = [find_ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", src]
    if track is not None:
        cmd += ["-map", f"0:a:{int(track)}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(int(sr)), "-f", formatter, tmp_path]
    result = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
    if result.returncode != 0:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        error = result.stderr.decode("utf-8", "replace").strip()[-600:]
        raise RuntimeError(f"ffmpeg khong doi duoc {os.path.basename(src)}: {error}")
    os.replace(tmp_path, out)


def _to_pcm16(y: np.ndarray) -> bytes:
    y = np.clip(y, -1.0, 1.0)
    return (y * (_MAX_AMPLITUDE - 1)).astype(np.int16).tobytes()


def write_audio(y: np.ndarray, sr: int, path: str, fmt: str | None = None):
    """
    Ghi mang float32 [-1, 1] ra file mono. fmt: wav | flac | mp3
    (mac dinh lay theo duoi file). Ghi ra file .part roi moi doi ten, nen tat
    may giua chung khong de lai file hong mang ten that.
    """
    fmt = (fmt or os.path.splitext(path)[1].lstrip(".")).lower()
    tmp_path = path + ".part"

    if fmt == "wav":
        with wave.open(tmp_path, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(OUTPUT_SAMPLE_WIDTH)
            f.setframerate(int(sr))
            f.writeframes(_to_pcm16(y))
    elif fmt in _CODECS:
        cmd = [
            find_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "s16le", "-ar", str(int(sr)), "-ac", "1", "-i", "pipe:0",
            *_CODECS[fmt], tmp_path,
        ]
        result = subprocess.run(cmd, input=_to_pcm16(y), capture_output=True,
                                creationflags=CREATE_NO_WINDOW)
        if result.returncode != 0:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            err = result.stderr.decode("utf-8", "replace").strip()[-600:]
            raise RuntimeError(f"ffmpeg khong ghi duoc {os.path.basename(path)}: {err}")
    else:
        raise ValueError(f"Khong ho tro dinh dang '{fmt}'")

    os.replace(tmp_path, path)


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
CO_KHONG_CUA_SO = CREATE_NO_WINDOW
duong_dan_ffmpeg_tu_dat = custom_ffmpeg_path
tim_ffmpeg = find_ffmpeg
doc_audio = read_audio
do_thoi_luong = get_audio_duration
chuyen_ma = transcode
ghi_audio = write_audio
