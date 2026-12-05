#!/usr/bin/env python3
"""
audio_processing.py
Lam sach audio bai giang truoc khi go chu: loc dai tan giong nguoi, ghim tieng
dong dot ngot, giam tieng on nen, can bang am luong khi giang vien di lai, tang
am luong, cat khoang lang.

Lay tu GoogleAITranscribe (ban goc: C:\\LecturerCleaner\\clean_lecture_audio.py).
Khac GoogleAITranscribe: clean_audio() tra them TimeMap ghi lai cac doan
duoc GIU LAI khi cat khoang lang. Nho do:
  - moc thoi gian trong ban go chu (tinh tren audio da cat) doi nguoc duoc ve
    moc cua file goc, mo file goc ra nghe dung cho;
  - nhan dien nguoi noi chay tren audio goc van ghep duoc voi audio da cat.

Chay tay (PowerShell):
    python audio_processing.py lop_hoc.m4a
    -> lop_hoc_processed.wav
"""

from __future__ import annotations

import argparse
import bisect
import logging
import os
import sys

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

import native
from audio_io import read_audio, write_audio

log = logging.getLogger(__name__)

_MAX_AMPLITUDE = 32768.0        # bien do toi da cua mau 16-bit
_FILTER_BLOCK = 1 << 20              # so mau moi khoi khi loc bandpass (~4MB float32)


def bandpass_filter(
    y: NDArray[np.float32], sr: int, low: int = 80, high: int = 8000, order: int = 5
) -> NDArray[np.float32]:
    """
    Giu lai dai tan giong nguoi, cat bot rumble thap va hiss cao.
    Loc theo tung khoi tren ban sao de khong sua mang dau vao tai cho.
    """
    from scipy.signal import butter, sosfilt

    nyq = 0.5 * sr
    high_f = min(float(high), nyq - 1.0)
    if low <= 0 or low >= high_f:
        return y.copy()
    out = y.copy()
    sos = butter(order, [low / nyq, high_f / nyq], btype="band", output="sos")
    zi = np.zeros((sos.shape[0], 2))
    for i in range(0, len(out), _FILTER_BLOCK):
        segments, zi = sosfilt(sos, out[i:i + _FILTER_BLOCK], zi=zi)
        out[i:i + _FILTER_BLOCK] = segments
    return out


def reduce_noise(
    y: NDArray[np.float32], sr: int, noise_sample_sec: float = 2.0, prop_decrease: float = 0.85
) -> NDArray[np.float64]:
    """
    Giam tieng on nen bang spectral gating khong dung (non-stationary): san tieng
    on duoc uoc luong lai theo tung doan, hop voi giang duong vi on doi suot buoi.
    noise_sample_sec la time_constant_s cua noisereduce.
    """
    import noisereduce as nr  # import muon: nang, va chi can khi bat khu on

    out = np.asarray(
        nr.reduce_noise(
            y=np.asarray(y, dtype=np.float64),
            sr=sr,
            stationary=False,
            time_constant_s=max(0.2, float(noise_sample_sec)),
            prop_decrease=prop_decrease,
        ),
        dtype=np.float64,
    )
    # Doan so 0 tuyet doi dai (vd. tat mic) lam noisereduce chia 0/0 -> ca chunk thanh NaN.
    if not np.isfinite(out).all():
        log.warning("Khu on ra NaN/vo cuc (thuong do doan im lang so dai), thay bang 0")
        out = np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)
    return out


def _sum_squares(y: np.ndarray) -> float:
    """
    Tong binh phuong ca mang, cong don theo khoi 8 MB bang float64 de tranh cap phat
    ban float64 ca file nhung van giu do chinh xac tuyet doi.
    """
    total = 0.0
    for i in range(0, y.size, _FILTER_BLOCK):
        block = y[i:i + _FILTER_BLOCK]
        total += float(np.sum(np.square(block, dtype=np.float64)))
    return total


def _sum_squares_between(y: np.ndarray, timestamp: np.ndarray) -> np.ndarray:
    """
    Tong binh phuong cua tung khoang [moc[i], moc[i+1]).

    Ket qua giong het np.add.reduceat(np.square(y, dtype=np.float64), moc[:-1])
    nhung lam theo khoi, nen chi ton ~8 MB moi luot thay vi mot ban float64 ca file.
    """
    num_cells = len(timestamp) - 1
    total = np.empty(num_cells, dtype=np.float64)
    step = max(1, _FILTER_BLOCK * num_cells // max(1, len(y)))    # so o ung voi mot khoi mau
    for a in range(0, num_cells, step):
        b = min(num_cells, a + step)
        slice_ = y[timestamp[a]:timestamp[b]]
        total[a:b] = np.add.reduceat(np.square(slice_, dtype=np.float64), timestamp[a:b] - timestamp[a])
    return total


def measure_dbfs(y: NDArray[np.float32]) -> float:
    """dBFS trung binh cua ca doan, cung cach tinh nhu pydub."""
    if y.size == 0:
        return float("-inf")
    rms = (_sum_squares(y) / y.size) ** 0.5
    return 20.0 * float(np.log10(rms)) if rms > 0 else float("-inf")


_LEVEL_BLOCK_MS = 50           # do phan giai cua duong bao am luong
_MAX_BOOST_DB = 12.0           # khong keo doan xa len qua 12 dB (tranh day on len)
_MAX_CUT_DB = 6.0            # doan sat mic duoc ha toi da 6 dB
_GAIN_SMOOTH_SEC = 0.5         # lam muot duong gain cho khoi nghe "bom bup"
_SILENCE_BELOW_PEAK_DB = 25.0 # thap hon doan to nhat qua muc nay = coi la lang


def _moving_average(x: np.ndarray, window: int) -> np.ndarray:
    """Trung binh truot co can giua, cung do dai voi x (bien thi rut ngan cua so)."""
    if window <= 1 or x.size == 0:
        return x
    cumsum = np.concatenate(([0.0], np.cumsum(x, dtype=np.float64)))
    i = np.arange(x.size)
    head = np.maximum(0, i - window // 2)
    tail = np.minimum(x.size, i + window - window // 2)
    return (cumsum[tail] - cumsum[head]) / (tail - head)


def level_loudness(
    y: NDArray[np.float32], sr: int, window_sec: float = 3.0
) -> NDArray[np.float32]:
    """
    Can bang am luong theo thoi gian khi giang vien di lai: do duong bao nang
    luong theo khoi 50ms, lam muot bang cua so window_sec giay, roi dua moi vung
    co tieng noi ve muc chung (toi da +12 / -6 dB). Khoi im lang giu gain cua
    doan noi ben canh de on giua hai cau khong bi day len rieng.
    """
    if window_sec is None or window_sec <= 0:
        return y
    block = max(1, int(sr * _LEVEL_BLOCK_MS / 1000))
    num_blocks = len(y) // block
    if num_blocks < 4:
        return y

    energy = np.empty(num_blocks, dtype=np.float64)
    step = max(1, _FILTER_BLOCK // block)
    for k in range(0, num_blocks, step):
        m = min(num_blocks, k + step)
        segments = y[k * block:m * block].reshape(m - k, block)
        energy[k:m] = np.mean(np.square(segments, dtype=np.float32), axis=1)

    envelope = _moving_average(energy, max(1, int(window_sec * 1000 / _LEVEL_BLOCK_MS)))
    envelope_db = 10.0 * np.log10(np.maximum(envelope, 1e-12))

    voiced = envelope_db > np.percentile(envelope_db, 95) - _SILENCE_BELOW_PEAK_DB
    if not np.any(voiced):
        return y
    common_level = np.percentile(envelope_db[voiced], 75)

    gain_db = np.clip(common_level - envelope_db, -_MAX_CUT_DB, _MAX_BOOST_DB)
    indices = np.arange(num_blocks)
    gain_db = np.interp(indices, indices[voiced], gain_db[voiced])
    gain_db = _moving_average(gain_db, max(1, int(_GAIN_SMOOTH_SEC * 1000 / _LEVEL_BLOCK_MS)))
    gain = (10.0 ** (gain_db / 20.0)).astype(np.float32)

    out = y.copy()
    block_centers = (indices * block + block / 2.0).astype(np.float64)
    for i in range(0, len(out), _FILTER_BLOCK):
        positions = np.arange(i, min(len(out), i + _FILTER_BLOCK), dtype=np.float64)
        out[i:i + _FILTER_BLOCK] *= np.interp(positions, block_centers, gain).astype(np.float32)
    return out


_TRANSIENT_BLOCK_MS = 10           # do phan giai cua duong bao
_TRANSIENT_CELL = 10                 # muc thuong tinh tren o 100 ms = 10 khoi
_TRANSIENT_SPLIT_HZ = 1000.0       # duoi: tieng ngay, dap ban, rot do; tren: phu am cua giong noi
_TRANSIENT_WINDOW_SEC = 10.0      # muc thuong lay tren +-10 s xung quanh
_TRANSIENT_PERCENTILE = 75           # ... la phan vi 75 cua cac o co tieng trong cua so do
_TRANSIENT_DIGITAL_SILENCE_DB = -100.0 # thiet bi thu am cat khoang nghi ve 0: khong tinh vao muc thuong
_TRANSIENT_BELOW_PEAK_DB = 50.0    # thap hon muc to cua ca file qua muc nay cung coi la im lang
_TRANSIENT_MAX_CUT_DB = 30.0  # lo muc thuong tinh sai cung khong xoa mat mot doan
_TRANSIENT_HOLD_BLOCKS = 9           # giu muc ghim +-40 ms quanh dinh: bat kip tieng dap tu mau dau
_TRANSIENT_SMOOTH_BLOCKS = 5          # vuot muot 50 ms cho khoi nghe lach cach
_TRANSIENT_REPORT_DB = 1.0       # ghim nhe hon muc nay thi khong ke la mot tieng dong
_TRANSIENT_PAD = 1024             # mau dem hai ben moi lat khi loc pha 0 (dap ung xung tat sau ~5 ms)


def _low_band(y: np.ndarray, i: int, j: int, sos: np.ndarray) -> np.ndarray:
    """
    Dai duoi cua y[i:j], loc pha 0 (sosfiltfilt) tren lat co dem hai ben. Pha 0 moi tach
    sach duoc: loc mot chieu thi dai duoi lech pha, y - dai_duoi con ro ~40% tieng 150 Hz
    sang dai tren, va tru di cung chi bot duoc ~8 dB.
    """
    from scipy.signal import sosfiltfilt

    a, b = max(0, i - _TRANSIENT_PAD), min(len(y), j + _TRANSIENT_PAD)
    return sosfiltfilt(sos, y[a:b])[i - a:j - a]


def _rolling_percentile(
    x: NDArray[np.float64], half_window: int, percentile: float
) -> NDArray[np.float64]:
    """
    Phan vi truot co can giua cua x, bo qua NaN (cua so toan NaN -> NaN), noi suy tuyen
    tinh nhu np.percentile. Sap tung lo cua so (NaN tu xuong cuoi) thay vi goi
    np.nanpercentile theo truc: ham do chay vong lap Python tren tung hang, cham gap boi.
    """
    window = sliding_window_view(np.pad(x, half_window, constant_values=np.nan), 2 * half_window + 1)
    result = np.empty(len(x))
    for a in range(0, len(x), 4096):
        s = np.sort(window[a:a + 4096], axis=1)
        n = np.count_nonzero(~np.isnan(s), axis=1)
        positions = np.maximum(n - 1, 0) * (percentile / 100.0)
        lower = np.floor(positions).astype(np.int64)
        upper = np.minimum(lower + 1, np.maximum(n - 1, 0))
        row = np.arange(len(s))
        lo = s[row, lower] + (positions - lower) * (s[row, upper] - s[row, lower])
        lo[n == 0] = np.nan
        result[a:a + 4096] = lo
    return result


def _clamp_levels(
    power: NDArray[np.float64], num_cells: int, threshold_db: float
) -> NDArray[np.float64]:
    """
    So dB can ghim cho tung khoi 10 ms (nang = nang luong tung khoi) de khong khoi nao to
    hon muc thuong + threshold_db; da giu dinh va vuot muot. Khoi im lang so va khoi thap hon
    muc to cua ca file qua _TRANSIENT_BELOW_PEAK_DB khong tinh vao muc thuong.
    """
    from scipy.ndimage import maximum_filter1d, uniform_filter1d

    cut = np.zeros(len(power))
    level = 10.0 * np.log10(_moving_average(power, 3) + 1e-12)            # muc 30 ms
    alive = level > _TRANSIENT_DIGITAL_SILENCE_DB
    if not np.any(alive):
        return cut
    voiced = alive & (level > np.percentile(level[alive], 99) - _TRANSIENT_BELOW_PEAK_DB)
    n = num_cells * _TRANSIENT_CELL
    cell_level = 10.0 * np.log10(power[:n].reshape(num_cells, -1).mean(axis=1) + 1e-12)
    cell_level[voiced[:n].reshape(num_cells, -1).mean(axis=1) < 0.5] = np.nan
    half_window = int(round(_TRANSIENT_WINDOW_SEC * 1000 / (_TRANSIENT_CELL * _TRANSIENT_BLOCK_MS)))
    usual = _rolling_percentile(cell_level, half_window, _TRANSIENT_PERCENTILE)
    if np.all(np.isnan(usual)):
        return cut
    # Khoang lang dai hon ca cua so thi khong co muc thuong; o do cung khong co gi de ghim.
    usual = np.where(np.isnan(usual), np.nanmedian(usual), usual)
    cell_centers = np.arange(num_cells) * _TRANSIENT_CELL + (_TRANSIENT_CELL - 1) / 2.0
    ceiling = np.interp(np.arange(len(power)), cell_centers, usual) + threshold_db
    g = np.clip(level - ceiling, 0.0, _TRANSIENT_MAX_CUT_DB)
    g[~voiced] = 0.0
    if np.any(g > 0):
        cut = uniform_filter1d(maximum_filter1d(g, _TRANSIENT_HOLD_BLOCKS), _TRANSIENT_SMOOTH_BLOCKS)
    return cut


def _format_timestamp(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def _merge_regions(*passes) -> list[tuple[float, float, float, float]]:
    """
    Gop cac vung ghim cua nhieu luot suppress_transients tren cung mot audio (chi de bao
    cao). Vung chong nhau thi gop lai; muc ghim sau nhat = tong muc sau nhat cua tung luot.
    """
    merged = []
    for a, b, g, strength, pass_idx in sorted((*v, k) for k, regions in enumerate(passes) for v in regions):
        if merged and a <= merged[-1]["b"]:
            m = merged[-1]
            m["b"] = max(m["b"], b)
            m["sau"][pass_idx] = max(m["sau"].get(pass_idx, 0.0), g)
            if g > m["g"]:
                m["g"], m["luc"] = g, strength
        else:
            merged.append({"a": a, "b": b, "sau": {pass_idx: g}, "g": g, "luc": strength})
    return [(m["a"], m["b"], sum(m["sau"].values()), m["luc"]) for m in merged]


def suppress_transients(
    y: NDArray[np.float32], sr: int, threshold_db: float | None = 15.0
) -> tuple[NDArray[np.float32], list[tuple[float, float, float, float]]]:
    """
    Ghim tieng dong dot ngot -- tieng ngay, dap ban, rot do, keo ghe, ai do noi sat mic --
    xuong "muc thuong + threshold_db". Muc thuong la phan vi 75 cua cac o 100 ms co tieng
    trong +-10 s xung quanh, nen giong giang vien to len nho xuong van nam duoi tran;
    khoang ma thiet bi thu am da cat ve 0 thi khong tinh.

    Hai buoc, chia o 1 kHz: ghim dai duoi truoc (tieng dap tram, tieng ngay), roi moi
    xet ca dai tren tin hieu da ghim dai duoi (tieng rot do, ho, la). Tieng dap tram vi
    the chi keo dai duoi xuong, phu am cua giang vien o dai tren (phan de nghe ra chu
    nhat) giu nguyen. Dai duoi loc pha 0, dai tren la phan con lai (y - dai duoi), nen
    cho nao khong ghim thi audio giu nguyen tung mau.

    clean_audio chay ham nay hai luot: truoc buoc giam on (san tieng on cua buoc do la trung
    binh truot vai giay, mot tieng dap to se keo san len va xoa luon loi giang vien xung
    quanh) va sau buoc do (lam ram da duoc don, phan tieng dong con lai noi ro hon).

    Tra ve (mang da ghim tren ban sao moi neu co ghim; cac vung da ghim
    [(bat_dau_s, ket_thuc_s, ghim_sau_nhat_db, luc_ghim_sau_nhat_s)]).
    """
    from scipy.signal import butter

    if threshold_db is None or threshold_db <= 0:
        return y, []
    block = max(1, int(sr * _TRANSIENT_BLOCK_MS / 1000))
    num_blocks = len(y) // block
    num_cells = num_blocks // _TRANSIENT_CELL
    if num_cells < 3:
        return y, []

    sos = butter(4, min(_TRANSIENT_SPLIT_HZ, 0.4 * sr) / (0.5 * sr), btype="low", output="sos")
    step = max(1, _FILTER_BLOCK // block) * block

    # Luot 1: nang luong tung khoi 10 ms cua dai duoi va dai tren.
    power_low, power_high = np.zeros(num_blocks), np.zeros(num_blocks)
    for i in range(0, num_blocks * block, step):
        j = min(num_blocks * block, i + step)
        low_part = _low_band(y, i, j, sos).reshape(-1, block)
        high_part = y[i:j].reshape(-1, block) - low_part
        power_low[i // block:j // block] = np.einsum("ij,ij->i", low_part, low_part) / block
        power_high[i // block:j // block] = np.einsum("ij,ij->i", high_part, high_part) / block

    # Ghim dai duoi truoc, roi ghim ca dai tren tin hieu da ghim dai duoi. Dai tren KHONG
    # ghim rieng: tach ra thi no nhon o tung phu am (s, x, ch, t), muc thuong nao cung ghim nham.
    cut_low = _clamp_levels(power_low, num_cells, threshold_db)
    cut_all = _clamp_levels(power_low * 10.0 ** (-cut_low / 10.0) + power_high, num_cells, threshold_db)
    cut = np.stack((cut_all + cut_low, cut_all))       # dB: dai duoi, dai tren

    total = cut[0]
    flagged = total > _TRANSIENT_REPORT_DB
    if not np.any(flagged):
        return y, []
    edges = np.flatnonzero(np.diff(np.concatenate(([0], flagged.astype(np.int8), [0]))))
    regions = []
    for a, b in zip(edges[::2], edges[1::2]):
        # Giu dinh +-40 ms tao mot doan phang quanh dinh that: lay giua doan phang, khong lay dau.
        plateau = np.flatnonzero(total[a:b] >= total[a:b].max() - 1e-9)
        peak = a + int(plateau[len(plateau) // 2])
        regions.append((a * block / sr, b * block / sr, float(total[peak]), (peak + 0.5) * block / sr))

    # Luot 2: out = g_high * y + (g_low - g_high) * dai_duoi, chi o nhung lat co ghim.
    out = y.copy()
    factors = 10.0 ** (-cut / 20.0)
    block_centers = (np.arange(num_blocks) + 0.5) * block
    for i in range(0, len(y), step):
        j = min(len(y), i + step)
        if total[max(0, i // block - 1):j // block + 2].max(initial=0.0) > 0:
            low_part = _low_band(y, i, j, sos)
            positions = np.arange(i, j, dtype=np.float64)
            g_low = np.interp(positions, block_centers, factors[0])
            g_high = np.interp(positions, block_centers, factors[1])
            out[i:j] = g_high * y[i:j] + (g_low - g_high) * low_part
    return out, regions


def boost_and_normalize(y: NDArray[np.float32], target_dBFS: float = -16.0) -> NDArray[np.float32]:
    """Dua am luong tong the ve muc muc tieu, cat nguong ngay de khau do im lang nhin dung tin hieu se ghi ra."""
    current = measure_dbfs(y)
    if current == float("-inf"):
        return y
    out = y * np.float32(10.0 ** ((target_dBFS - current) / 20.0))
    return np.clip(out, -1.0, 1.0, out=out)


def find_speech_segments(
    y: NDArray[np.float32], sr: int, min_silence_len: int = 700, silence_thresh_db: float = -32.0
) -> list[list[int]]:
    """
    Tra ve danh sach [start_ms, end_ms] cua cac doan CO tieng noi.
    Ket qua giong pydub.detect_nonsilent nhung tinh bang mang cong don, O(n).
    """
    duration_ms = round(len(y) / sr * 1000)
    W = int(min_silence_len)
    if W <= 0 or duration_ms < W:
        return [[0, duration_ms]]

    num_ms = int(len(y) / sr * 1000)
    timestamp = (np.arange(num_ms + 1, dtype=np.int64) * sr) // 1000
    timestamp[-1] = min(timestamp[-1], len(y))

    sum_ms = _sum_squares_between(y, timestamp)
    cumsum_total = np.concatenate(([0.0], np.cumsum(sum_ms)))
    del sum_ms

    n = min(duration_ms - W, num_ms - W)
    if n < 0:
        return [[0, duration_ms]]

    # Cat lat chu khong np.arange roi lay theo chi so: cung ket qua nhung bot bon mang
    # tam dai bang so mili giay cua ca file. Cong don so mau chinh la moc (cumsum cua
    # np.diff(moc) voi moc[0] = 0), khoi dung them hai mang nua.
    window_sum = cumsum_total[W:W + n + 1] - cumsum_total[:n + 1]
    window_count = timestamp[W:W + n + 1] - timestamp[:n + 1]
    del cumsum_total
    # Tinh tai cho: day la day dai nhat trong ham, moi ban sao la ~29 MB voi bai giang 1 gio.
    np.maximum(window_count, 1, out=window_count)
    window_sum /= window_count
    np.sqrt(window_sum, out=window_sum)
    window_sum *= _MAX_AMPLITUDE
    rms = np.floor(window_sum, out=window_sum)
    threshold = 10.0 ** (silence_thresh_db / 20.0) * _MAX_AMPLITUDE

    silent = np.flatnonzero(rms <= threshold)
    if silent.size == 0:
        return [[0, duration_ms]]

    cut = np.flatnonzero(np.diff(silent) > W)
    range_starts = np.concatenate(([silent[0]], silent[cut + 1]))
    range_ends = np.concatenate((silent[cut], [silent[-1]])) + W

    if range_starts[0] == 0 and range_ends[0] >= duration_ms:
        return []

    voiced = []
    prev = 0
    for a, b in zip(range_starts.tolist(), range_ends.tolist()):
        if a > prev:
            voiced.append([prev, a])
        prev = b
    if prev < duration_ms:
        voiced.append([prev, duration_ms])
    return voiced


class TimeMap:
    """
    Cac doan [bat_dau, ket_thuc] (giay, tren audio GOC) duoc giu lai sau khi cat
    khoang lang, theo thu tu. Audio da cat la cac doan nay noi lien nhau.
    Khong cat gi thi chi co mot doan [0, duration].
    """

    def __init__(self, segments: list[tuple[float, float]], orig_duration: float | None = None):
        self.segments = [(float(a), float(b)) for a, b in segments if b > a]
        self.orig_duration = orig_duration if orig_duration is not None else (
            self.segments[-1][1] if self.segments else 0.0)
        self._clean_starts = []       # moc bat dau cua tung doan tren audio da cat
        total = 0.0
        for a, b in self.segments:
            self._clean_starts.append(total)
            total += b - a
        self.clean_duration = total
        self._orig_starts = [a for a, _ in self.segments]

    @classmethod
    def untrimmed(cls, duration: float) -> "TimeMap":
        return cls([(0.0, duration)])

    def to_original(self, t: float) -> float:
        """Moc tren audio da cat -> moc tren file goc."""
        if not self.segments:
            return t
        k = max(0, bisect.bisect_right(self._clean_starts, t) - 1)
        a, b = self.segments[k]
        return min(b, a + max(0.0, t - self._clean_starts[k]))

    def to_clean(self, t: float) -> float:
        """Moc tren file goc -> moc tren audio da cat. Roi vao khoang da cat thi lay dau doan ke tiep."""
        if not self.segments:
            return t
        k = bisect.bisect_right(self._orig_starts, t) - 1
        if k < 0:
            return 0.0
        a, b = self.segments[k]
        if t <= b:
            return self._clean_starts[k] + (t - a)
        return self._clean_starts[k + 1] if k + 1 < len(self.segments) else self.clean_duration

    def to_json(self) -> list[list[float]]:
        return [[round(a, 3), round(b, 3)] for a, b in self.segments]


def trim_silence(
    y: NDArray[np.float32],
    sr: int,
    silence_thresh_offset: float = 16.0,
    min_silence_len: int = 700,
    keep_silence: int = 300,
) -> tuple[NDArray[np.float32], list[list[int]]]:
    """
    Cat cac doan im lang dai, giu keep_silence ms dem hai dau, gop cac doan de len nhau.
    Tra ve (audio da cat, cac doan [a, b] (chi so mau tren y) duoc giu lai).
    """
    whole_file = [[0, len(y)]]
    threshold = measure_dbfs(y) - silence_thresh_offset
    ranges = find_speech_segments(y, sr, min_silence_len, threshold)
    if not ranges:
        return y, whole_file

    samples_per_ms = sr / 1000.0
    merged = []
    for start_ms, end_ms in ranges:
        a = max(0, int((start_ms - keep_silence) * samples_per_ms))
        b = min(len(y), int((end_ms + keep_silence) * samples_per_ms))
        if b <= a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    if not merged or merged == whole_file:
        return y, whole_file
    return np.concatenate([y[a:b] for a, b in merged]), merged


def clean_audio(
    input_path: str,
    denoise: bool = True,
    target_dbfs: float = -16.0,
    silence_trimming: bool = True,
    min_silence_len: int = 700,
    silence_thresh_offset: int = 16,
    keep_silence: int = 300,
    noise_sample_sec: float = 2.0,
    resample_hz: int = 16000,
    bandpass_low: int = 80,
    bandpass_high: int = 8000,
    prop_decrease: float = 0.85,
    level_window_sec: float = 0.0,
    transient_clamp_db: float = 0.0,
    audio_track: int | None = None,
    progress_callback=None,
) -> tuple[np.ndarray, int, TimeMap]:
    """
    Doc va lam sach mot file (audio, hoac video co tieng). Tra ve (mang float32
    mono [-1, 1], tan so lay mau, ban do thoi gian audio da cat -> file goc).
    transient_clamp_db: tieng dong to hon muc thuong qua so dB nay thi bi ghim lai, 0 = tat.
    audio_track: chi so rung tieng can lay khi file co nhieu rung (xem audio_io).
    progress_callback (tuy chon): ham nhan 1 chuoi de bao tien do.
    """
    def report(msg):
        if progress_callback:
            progress_callback(msg)

    sr = int(resample_hz) if resample_hz and resample_hz > 0 else 16000
    report(f"[1/6] Dang doc file: {os.path.basename(input_path)} ({sr}Hz mono)")
    y = read_audio(input_path, sr, track=audio_track)
    orig_duration = len(y) / sr

    if denoise:
        report(f"[2/6] Dang loc dai tan giong noi (bandpass {bandpass_low}-{bandpass_high}Hz)...")
        y = bandpass_filter(y, sr, low=bandpass_low, high=bandpass_high)
    else:
        report("[2/6] Loc dai tan: tat, bo qua.")

    # Ghim hai luot quanh buoc giam on. Truoc: tieng dap to khong keo san on len roi xoa luon
    # loi giang xung quanh. Sau: lam ram da duoc don, phan tieng dong con noi ro hon so voi
    # giong nen bi ghim tiep -- tren thu nghiem, tieng go ban bot 16 dB thay vi 9 dB khi chi
    # ghim truoc.
    clamp = bool(transient_clamp_db) and transient_clamp_db > 0
    regions_before = []
    if clamp:
        report(f"   Dang ghim tieng dong dot ngot (to hon muc thuong {transient_clamp_db:g} dB)...")
        if denoise:
            y, regions_before = suppress_transients(y, sr, threshold_db=transient_clamp_db)

    if denoise:
        report("[3/6] Dang giam tieng on nen...")
        y = reduce_noise(y, sr, noise_sample_sec=noise_sample_sec, prop_decrease=prop_decrease)
        y = np.ascontiguousarray(y, dtype=np.float32)
    else:
        report("[3/6] Giam tieng on nen: tat, bo qua.")

    if clamp:
        y, regions_after = suppress_transients(y, sr, threshold_db=transient_clamp_db)
        regions = _merge_regions(regions_before, regions_after)
        if regions:
            loudest = sorted(regions, key=lambda v: -v[2])[:5]
            report(f"   Da ghim {len(regions)} tieng dong, tong {sum(v[1] - v[0] for v in regions):.1f}s, "
                   f"sau nhat {loudest[0][2]:.0f} dB "
                   f"(to nhat luc {', '.join(_format_timestamp(v[3]) for v in loudest)}).")
        else:
            report("   Khong co tieng dong nao vuot muc do.")

    if level_window_sec and level_window_sec > 0:
        report(f"[4/6] Dang can bang am luong luc giang vien di xa/gan (cua so {level_window_sec:g}s)...")
        y = level_loudness(y, sr, window_sec=level_window_sec)
    else:
        report("[4/6] Can bang am luong theo thoi gian: tat, bo qua.")

    report("[5/6] Dang tang am luong giong noi...")
    y = boost_and_normalize(y, target_dBFS=target_dbfs)

    time_map = TimeMap.untrimmed(orig_duration)
    if silence_trimming:
        report("[6/6] Dang cat cac doan im lang...")
        y, kept = trim_silence(
            y, sr,
            silence_thresh_offset=silence_thresh_offset,
            min_silence_len=min_silence_len,
            keep_silence=keep_silence,
        )
        time_map = TimeMap([(a / sr, b / sr) for a, b in kept], orig_duration)
    else:
        report("[6/6] Cat khoang lang: tat, bo qua.")

    report(f"   Thoi luong: {orig_duration:.1f}s (goc) -> {len(y) / sr:.1f}s (sau xu ly)")
    return y, sr, time_map


def clean_audio_from_config(cfg, input_path: str, audio_track: int | None = None,
                            progress_callback=None) -> tuple[np.ndarray, int, TimeMap]:
    """Goi clean_audio() voi cac tham so trong Config (config.py)."""
    return clean_audio(
        input_path,
        denoise=cfg.denoise,
        target_dbfs=cfg.target_dbfs,
        silence_trimming=cfg.silence_trimming,
        min_silence_len=cfg.min_silence_len,
        silence_thresh_offset=cfg.silence_thresh_offset,
        keep_silence=cfg.keep_silence,
        noise_sample_sec=cfg.noise_sample_sec,
        resample_hz=cfg.sample_rate,
        bandpass_low=cfg.bandpass_low,
        bandpass_high=cfg.bandpass_high,
        prop_decrease=cfg.prop_decrease,
        level_window_sec=cfg.level_window_sec,
        transient_clamp_db=cfg.transient_clamp_db,
        audio_track=audio_track,
        progress_callback=progress_callback,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Lam sach audio bai giang theo config.txt, ghi ra mot file WAV de nghe thu."
    )
    parser.add_argument("input", help="File audio hoac video dau vao (m4a, mp3, wav, mp4, mkv, ...)")
    parser.add_argument("--track", "--rung", dest="track", type=int, default=None,
                        help="Chi so luong am thanh can lay khi file co nhieu luong (0, 1, ...)")
    parser.add_argument("-o", "--output", default=None,
                        help="File WAV dau ra (mac dinh: <ten_goc>_processed.wav)")
    parser.add_argument("--config", default=None, help="Duong dan config.txt")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if not os.path.exists(args.input):
        print(f"Khong tim thay file: {args.input}", file=sys.stderr)
        sys.exit(1)

    from config import load_config
    from app_paths import CONFIG_PATH

    try:
        cfg = load_config(args.config or CONFIG_PATH)
        y, sr, _ = clean_audio_from_config(cfg, args.input, audio_track=args.track,
                                           progress_callback=print)
        dst = args.output or os.path.splitext(args.input)[0] + "_processed.wav"
        write_audio(y, sr, dst, "wav")
        print(f"Xong! File da luu tai: {dst}")
    except Exception as e:
        print(f"Loi: {e}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------- ban Rust (guzz_native)
# Thay bang ban Rust cung ten, cung chu ky neu nap duoc; GUZZ_NATIVE_DISABLE=1 chay ban Python
# o tren. Dat truoc alias ten cu va truoc main() de ca hai deu dung ban da thay.
bandpass_filter = native.override("bandpass_filter", bandpass_filter)
reduce_noise = native.override("reduce_noise", reduce_noise)
suppress_transients = native.override("suppress_transients", suppress_transients)
level_loudness = native.override("level_loudness", level_loudness)
boost_and_normalize = native.override("boost_and_normalize", boost_and_normalize)
trim_silence = native.override("trim_silence", trim_silence)


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
do_dbfs = measure_dbfs
chan_tieng_dot_ngot = suppress_transients
tim_doan_co_tieng = find_speech_segments
BanDoThoiGian = TimeMap
lam_sach = clean_audio
lam_sach_theo_cau_hinh = clean_audio_from_config

if __name__ == "__main__":
    main()
