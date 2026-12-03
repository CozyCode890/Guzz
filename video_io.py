"""
video_io.py
Doc thong tin rung (stream) am thanh trong file video va rut mot rung ra file
audio rieng, van bang cach goi thang ffmpeg nhu audio_io.

VI SAO TACH RA MOT FILE:
  - Video bai giang thuong nang hang GB. Doc thang tu video thi ffmpeg phai giai
    ma lai ca luong hinh moi lan (lam sach mot lan, pyannote tren audio goc mot
    lan nua). Rut audio ra file tam roi dung lai file do nhanh hon han.
  - Video quay bang may anh / phan mem hop thoai hay co nhieu rung tieng (mic
    cai ao, mic phong, tieng may quay). Rut dung rung can dung thi ban go chu
    khong dinh tieng on cua rung kia.

Khong dung ffprobe: ban cai dat chi chep ffmpeg.exe vao runtime\\ffmpeg, va
"ffmpeg -i" da in danh sach stream ra stderr.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from audio_io import CREATE_NO_WINDOW, find_ffmpeg

# Duoi file video duoc nhan mac dinh (xem [VIDEO] extensions).
DEFAULT_VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".avi", ".wmv", ".webm", ".m4v",
                            ".mpg", ".mpeg", ".ts", ".flv", ".3gp")

# "  Stream #0:1[0x2](vie): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s"
# Phan [0x2] chi co o ffmpeg moi, phan (vie) chi co khi file khai bao ngon ngu.
_RE_STREAM = re.compile(
    r"^\s*Stream #\d+:(\d+)(?:\[[^\]]*\])?(?:\(([^)]*)\))?:\s*(\w+):\s*(.*)$", re.MULTILINE)


@dataclass
class AudioTrack:
    """Mot rung tieng trong file video. index la thu tu TRONG CAC RUNG TIENG (0, 1, 2...),
    dung cho "-map 0:a:<index>"; stream_index la so thu tu that trong file (#0:1)."""
    index: int
    stream_index: int
    codec: str = ""
    languages: str = ""
    details: str = ""

    def describe(self) -> str:
        parts = [f"#{self.index}"]
        if self.languages:
            parts.append(self.languages)
        if self.codec:
            parts.append(self.codec)
        if self.details:
            parts.append(self.details)
        return " · ".join(parts)


def is_video_file(path: str, video_exts) -> bool:
    return os.path.splitext(path)[1].lower() in tuple(video_exts)


def list_audio_tracks(path: str) -> list[AudioTrack]:
    """
    Danh sach rung tieng trong file, theo thu tu ffmpeg liet ke. Danh sach rong =
    file doc duoc nhung khong co rung tieng nao (video cam).

    Nem RuntimeError neu khong chay duoc ffmpeg, hoac ffmpeg khong mo noi file:
    file hong phai bao loi chu khong duoc lan thanh "video khong co tieng" roi bi
    bo qua am tham.
    """
    cmd = [find_ffmpeg(), "-hide_banner", "-nostdin", "-i", path]
    try:
        result = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"Khong doc duoc {os.path.basename(path)}: {e}") from None

    err = result.stderr.decode("utf-8", "replace")
    streams = _RE_STREAM.findall(err)
    # "ffmpeg -i" khong co tham so dau ra nen luon tra ve khac 0; file mo duoc thi
    # van liet ke duoc stream. Khong stream nao = khong mo noi file.
    if not streams:
        raise RuntimeError(f"ffmpeg khong mo duoc {os.path.basename(path)}: {err.strip()[-600:]}")

    track = []
    for stream_index, languages, kind, rest in streams:
        if kind.lower() != "audio":
            continue
        # "aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s"
        parts = [p.strip() for p in rest.split(",")]
        codec = parts[0].split(" ")[0] if parts else ""
        # Bo cac phan ky thuat (fltp, 128 kb/s), giu tan so va so kenh cho de doc.
        details = ", ".join(p for p in parts[1:3] if p)
        track.append(AudioTrack(len(track), int(stream_index), codec,
                                (languages or "").strip(), details))
    return track


def select_audio_track(tracks: list[AudioTrack], request: str | int | None) -> int | None:
    """
    Chi so rung se dung. request: "auto" / None = rung dau tien; so = rung thu do
    (khong co thi lui ve rung dau tien). Tra ve None neu file khong co rung tieng nao.
    """
    if not tracks:
        return None
    if request is None or str(request).strip().lower() in ("", "auto"):
        return tracks[0].index
    try:
        num = int(str(request).strip())
    except ValueError:
        return tracks[0].index
    return num if 0 <= num < len(tracks) else tracks[0].index


def extract_audio(src: str, dst: str, track: int | None = None, sr: int | None = None):
    """
    Rut mot rung tieng cua file video ra file audio (dinh dang theo duoi file ra),
    bo luong hinh. sr = None thi giu nguyen tan so goc.

    Ghi ra file .part roi moi doi ten: tat may giua chung khong de lai file hong
    mang ten that, va lan chay lai se rut lai tu dau.
    """
    tmp_path = dst + ".part"
    fmt = os.path.splitext(dst)[1].lstrip(".").lower()
    cmd = [find_ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", src]
    if track is not None:
        cmd += ["-map", f"0:a:{int(track)}"]
    cmd += ["-vn", "-ac", "1"]
    if sr:
        cmd += ["-ar", str(int(sr))]
    cmd += ["-f", fmt, tmp_path]

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    result = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
    if result.returncode != 0:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        err = result.stderr.decode("utf-8", "replace").strip()[-600:]
        raise RuntimeError(f"ffmpeg khong tach duoc tieng tu {os.path.basename(src)}: {err}")
    os.replace(tmp_path, dst)


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
DUOI_VIDEO_MAC_DINH = DEFAULT_VIDEO_EXTENSIONS
RungAmThanh = AudioTrack
la_file_video = is_video_file
cac_rung_am_thanh = list_audio_tracks
chon_rung = select_audio_track
tach_am_thanh = extract_audio
