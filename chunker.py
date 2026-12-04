"""
chunker.py
Cat audio da lam sach thanh cac doan ~N phut de gui len Google AI tung doan.

Khong cat dung phut thu 10: cat ngang giua mot tu thi ca hai doan deu nghe
duoc nua tu, model doan bay hoac bo di, noi lai se sai. Thay vao do, tim cho
LANG NHAT (nang luong trung binh 400ms thap nhat) trong khoang +-search_seconds quanh
moc, roi cat giua cho do.

Moc cua doan sau tinh tu diem cat THAT cua doan truoc, nen do dai cac doan
luon nam trong [N - search_seconds, N + search_seconds], khong bi troi dan.
Doan cuoi ngan hon min_last_chunk_seconds thi gop vao doan truoc.
"""

from __future__ import annotations

import os

import numpy as np
from numpy.typing import NDArray

import native
from audio_io import write_audio

_BLOCK_MS = 50            # do phan giai khi do nang luong
_SILENCE_WINDOW_MS = 400    # "cho lang" phai lang lien tuc chung nay


def _block_energy(y: np.ndarray, block: int) -> np.ndarray:
    num_blocks = len(y) // block
    energy = np.empty(num_blocks, dtype=np.float64)
    step = max(1, (1 << 20) // block)
    for k in range(0, num_blocks, step):
        m = min(num_blocks, k + step)
        block_data = y[k * block:m * block].reshape(m - k, block)
        energy[k:m] = np.mean(np.square(block_data, dtype=np.float32), axis=1)
    return energy


def _moving_average(x: np.ndarray, window: int) -> np.ndarray:
    if window <= 1 or x.size == 0:
        return x
    cumsum = np.concatenate(([0.0], np.cumsum(x, dtype=np.float64)))
    i = np.arange(x.size)
    head = np.maximum(0, i - window // 2)
    tail = np.minimum(x.size, i + window - window // 2)
    return (cumsum[tail] - cumsum[head]) / (tail - head)


def find_split_points(
    y: NDArray[np.float32],
    sr: int,
    chunk_minutes: float = 10.0,
    search_seconds: float = 20.0,
    min_last_chunk_seconds: float = 60.0,
) -> list[int]:
    """
    Tra ve danh sach chi so mau [0, c1, c2, ..., len(y)]; doan i la y[diem[i]:diem[i+1]].
    """
    n = len(y)
    length = int(round(chunk_minutes * 60 * sr))
    min_last = int(max(0.0, min_last_chunk_seconds) * sr)
    search = int(max(0.0, search_seconds) * sr)
    if length <= 0 or n <= length + min_last:
        return [0, n]

    block = max(1, sr * _BLOCK_MS // 1000)
    smoothed = _moving_average(_block_energy(y, block), max(1, _SILENCE_WINDOW_MS // _BLOCK_MS))

    points = [0]
    while n - points[-1] > length + min_last:
        prev = points[-1]
        target_pos = prev + length
        # Khong lui qua nua doan (doan qua ngan), khong tien sat cuoi file (doan
        # cuoi qua ngan). Vi n - truoc > dai + min_last nen luon co a <= dich < b.
        a = max(prev + length // 2, target_pos - search)
        b = min(target_pos + search, n - min_last)

        ka, kb = a // block, min(len(smoothed), b // block)
        if search == 0 or ka >= kb:
            cut = target_pos
        else:
            k = ka + int(np.argmin(smoothed[ka:kb]))
            cut = k * block + block // 2
        points.append(min(max(cut, prev + 1), n - 1))
    points.append(n)
    return points


def write_chunks(y: np.ndarray, sr: int, points: list[int], folder: str,
                 fmt: str = "flac", progress_callback=None) -> list[dict]:
    """
    Ghi tung doan ra thu_muc/doan_001.<fmt>... Tra ve danh sach
    {"file", "bat_dau_giay", "ket_thuc_giay"} (moc tinh tren audio DA lam sach).
    """
    os.makedirs(folder, exist_ok=True)
    total = len(points) - 1
    block_data = []
    for i in range(total):
        a, b = points[i], points[i + 1]
        name = f"doan_{i + 1:03d}.{fmt}"
        write_audio(y[a:b], sr, os.path.join(folder, name), fmt)
        block_data.append({
            "file": name,
            "bat_dau_giay": round(a / sr, 3),
            "ket_thuc_giay": round(b / sr, 3),
        })
        if progress_callback:
            progress_callback(f"Da ghi {name} ({block_data[-1]['bat_dau_giay'] / 60:.1f} - "
                              f"{block_data[-1]['ket_thuc_giay'] / 60:.1f} phut)")
    return block_data


# ---------------------------------------------------------------- ban Rust (guzz_native)
# Thay bang ban Rust cung ten, cung chu ky neu nap duoc; GUZZ_NATIVE_DISABLE=1 chay ban Python.
find_split_points = native.override("find_split_points", find_split_points)


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
tim_diem_cat = find_split_points
ghi_cac_doan = write_chunks
