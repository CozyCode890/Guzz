#!/usr/bin/env python3
r"""
Benchmark & profiling harness cho phan loi xu ly cuc bo cua Guzz:
  1. audio_processing.clean_audio (bandpass, suppress_transients x2, reduce_noise,
     level_loudness, boost_and_normalize, trim_silence + TimeMap)
  2. chunker.find_split_points (tim cho lang de cat doan)
  3. speaker (remap_timestamps, assign_speakers, smooth, merge_spans, format_paragraph)

Chay:
  .\runtime\python\python.exe bench_core.py --prepare   # tao du lieu gia lap 15 phut (1 lan)
  .\runtime\python\python.exe bench_core.py             # chay pipeline de scan / port / bench
  .\runtime\python\python.exe bench_core.py <file_that> # chay tren file bai giang that
Cac ham DSP dung ban Rust (module native / guzz_native) neu nap duoc; dat
GUZZ_NATIVE_DISABLE=1 de bench ban Python thuan.
"""

from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import numpy as np

import audio_io
import audio_processing
import chunker
import speaker
SAMPLE_DIR = os.path.join(ROOT, "data", "bench_sample")
SAMPLE_WAV = os.path.join(SAMPLE_DIR, "lecture_15m.wav")
SAMPLE_DIAR = os.path.join(SAMPLE_DIR, "diarization_15m.json")
SR = 16000


def _generate_fixture(duration_sec: int = 900) -> None:
    """Tao file WAV bai giang gia lap 15 phut + du lieu pyannote/words tuong ung."""
    from scipy.signal import butter, sosfiltfilt

    os.makedirs(SAMPLE_DIR, exist_ok=True)
    rng = np.random.default_rng(42)
    n = duration_sec * SR

    # San on phong + hum 100 Hz nhe
    t_block = np.arange(SR * 30, dtype=np.float32) / SR
    hum_tile = (0.0015 * np.sin(2 * np.pi * 100.0 * t_block)).astype(np.float32)
    y = np.tile(hum_tile, duration_sec // 30 + 1)[:n].copy()
    y += rng.normal(0.0, 0.002, size=n).astype(np.float32)

    # Tao mau giong 30s roi ghep bien thien am luong (giang vien di xa/gan) + khoang lang
    seg_sec = 30
    seg_n = seg_sec * SR
    t = np.arange(seg_n, dtype=np.float64) / SR
    phase = 2 * np.pi * np.cumsum(125.0 + 12.0 * np.sin(2 * np.pi * 0.35 * t)) / SR
    voice_base = np.zeros(seg_n, dtype=np.float64)
    for k in range(1, 28):
        f = 125.0 * k
        w = (
            np.exp(-((f - 520.0) / 300.0) ** 2)
            + 0.6 * np.exp(-((f - 1480.0) / 400.0) ** 2)
            + 0.4 * np.exp(-((f - 2550.0) / 500.0) ** 2)
            + 0.04
        )
        voice_base += w * np.sin(k * phase)
    voice_base /= np.sqrt(np.mean(voice_base ** 2))

    turns = []
    words = []
    pos_sec = 1.0
    idx = 0
    while pos_sec < duration_sec - 4.0:
        # 12% la khoang nghi dai 2-5s (de trim_silence va chunker hoat dong that)
        if rng.random() < 0.12:
            if rng.random() < 0.3:
                # Khoang im lang so (thiet bi cat ve 0)
                a0 = int(pos_sec * SR)
                b0 = min(n, int((pos_sec + 2.5) * SR))
                y[a0:b0] = 0.0
            pos_sec += float(rng.uniform(2.0, 5.0))
            continue

        utter_sec = float(rng.uniform(3.0, 11.0))
        end_sec = min(duration_sec - 1.0, pos_sec + utter_sec)
        utter_n = int((end_sec - pos_sec) * SR)
        if utter_n <= 400:
            break

        spk = "SPEAKER_00" if rng.random() < 0.82 else ("SPEAKER_01" if rng.random() < 0.7 else "SPEAKER_02")
        # Giang vien di xa/gan mic: bien do thay doi tu 0.015 toi 0.09
        gain = float(rng.uniform(0.018, 0.085)) if spk == "SPEAKER_00" else float(rng.uniform(0.012, 0.04))

        offset = int(rng.integers(0, max(1, seg_n - (utter_n % seg_n) - 1)))
        carrier = np.resize(np.roll(voice_base, -offset), utter_n)
        # Dieu bien theo am tiet ~220ms
        env = np.ones(utter_n, dtype=np.float64)
        syll = int(0.22 * SR)
        for s0 in range(0, utter_n, syll):
            s1 = min(utter_n, s0 + int(0.19 * SR))
            env[s0:s1] = (10.0 ** (rng.uniform(-3.0, 3.0) / 20.0)) * np.hanning(s1 - s0)
            env[s1:min(utter_n, s0 + syll)] = 0.05

        a = int(pos_sec * SR)
        b = a + utter_n
        y[a:b] += (carrier * env * gain).astype(np.float32)

        turns.append({"bat_dau": round(pos_sec, 3), "ket_thuc": round(end_sec, 3), "nguoi_noi": spk})
        # Sinh cac tu 0.28s trong luot noi
        w_t = pos_sec
        while w_t + 0.25 < end_sec:
            w_end = min(end_sec, w_t + float(rng.uniform(0.18, 0.38)))
            words.append({
                "bat_dau": round(w_t, 3),
                "ket_thuc": round(w_end, 3),
                "tu": f"tu_{idx % 200}",
            })
            idx += 1
            w_t = w_end + float(rng.uniform(0.02, 0.08))

        pos_sec = end_sec + float(rng.uniform(0.15, 0.9))

    # Chen ~25 tieng dap ban / ho dot ngot doc bai giang
    sos_knock = butter(2, [80.0 / (SR / 2), 450.0 / (SR / 2)], btype="band", output="sos")
    knock_n = int(0.25 * SR)
    kt = np.arange(knock_n) / SR
    for k_idx in range(25):
        at = int(rng.uniform(8.0, duration_sec - 8.0) * SR)
        raw_k = rng.normal(size=knock_n) * np.exp(-kt / 0.016)
        flt_k = sosfiltfilt(sos_knock, raw_k)
        flt_k = flt_k * (0.45 / max(1e-6, np.sqrt(np.mean(flt_k[:int(0.03 * SR)] ** 2))))
        y[at:at + knock_n] += flt_k.astype(np.float32)

    np.clip(y, -0.99, 0.99, out=y)
    audio_io.write_audio(y, SR, SAMPLE_WAV, "wav")
    with open(SAMPLE_DIAR, "w", encoding="utf-8") as f:
        json.dump({"doan": turns, "words": words}, f, ensure_ascii=False)
    print(f"Prepared {SAMPLE_WAV} ({duration_sec}s, {len(turns)} turns, {len(words)} words)")


def run_pipeline(
    input_path: str,
    diar_path: str | None = None,
    chunk_minutes: float = 4.0,
    search_seconds: float = 20.0,
    min_last_chunk_seconds: float = 45.0,
) -> dict:
    t0 = time.perf_counter()
    y, sr, time_map = audio_processing.clean_audio(
        input_path,
        denoise=True,
        target_dbfs=-16.0,
        silence_trimming=True,
        min_silence_len=700,
        silence_thresh_offset=16,
        keep_silence=300,
        noise_sample_sec=3.0,
        resample_hz=16000,
        bandpass_low=120,
        bandpass_high=8000,
        prop_decrease=0.85,
        level_window_sec=3.0,
        transient_clamp_db=15.0,
    )
    t_clean = time.perf_counter()

    splits = chunker.find_split_points(
        y,
        sr,
        chunk_minutes=chunk_minutes,
        search_seconds=search_seconds,
        min_last_chunk_seconds=min_last_chunk_seconds,
    )
    t_chunk = time.perf_counter()

    para_count = 0
    if diar_path and os.path.exists(diar_path):
        with open(diar_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        raw_turns = [
            speaker.SpeakerTurn(float(d["bat_dau"]), float(d["ket_thuc"]), str(d["nguoi_noi"]))
            for d in payload["doan"]
        ]
        clean_turns = speaker.remap_timestamps(raw_turns, time_map.to_clean)
        raw_words = [
            {
                "bat_dau": time_map.to_clean(w["bat_dau"]),
                "ket_thuc": time_map.to_clean(w["ket_thuc"]),
                "tu": w["tu"],
            }
            for w in payload["words"]
        ]
        spans = speaker.words_to_spans(raw_words)
        speaker.assign_speakers(spans, clean_turns)
        speaker.smooth(spans, clean_turns)
        merged = speaker.merge_spans(spans)
        primary = speaker.find_main_speaker(clean_turns)
        name_map = {primary: "Giảng viên"} if primary else {}
        for idx, t in enumerate(clean_turns, 1):
            name_map.setdefault(t.speaker, f"Người hỏi {idx}")
        speaker.rename_speakers(merged, name_map)
        paras = speaker.spans_to_paragraphs(merged, time_map.to_original)
        rendered = [
            speaker.format_paragraph(p, "[{time}] {speaker}: {text}", True, True)
            for p in paras
        ]
        para_count = len(rendered)
    t_end = time.perf_counter()

    return {
        "clean_sec": round(t_clean - t0, 3),
        "chunk_sec": round(t_chunk - t_clean, 4),
        "speaker_sec": round(t_end - t_chunk, 4),
        "total_sec": round(t_end - t0, 3),
        "out_samples": int(len(y)),
        "clean_duration": round(time_map.clean_duration, 3),
        "splits": splits,
        "chunks": len(splits) - 1,
        "paragraphs": para_count,
    }


def _deterministic_view(summary: dict) -> dict:
    return {
        "out_samples": summary["out_samples"],
        "clean_duration": summary["clean_duration"],
        "splits": summary["splits"],
        "chunks": summary["chunks"],
        "paragraphs": summary["paragraphs"],
    }


def _ensure_mini_clips() -> list[str]:
    """Cat 6 doan ngan 7 giay (< 1 MiB moi mang) tu file 15 phut de so ban Rust (native /
    guzz_native) voi ban Python (GUZZ_NATIVE_DISABLE=1) tren cac cuoc goi that (co tieng
    noi, tieng dap ban, im lang so, xa/gan)."""
    clips_dir = os.path.join(SAMPLE_DIR, "clips")
    os.makedirs(clips_dir, exist_ok=True)
    paths = [os.path.join(clips_dir, f"clip_{i}.wav") for i in range(6)]
    if all(os.path.exists(p) for p in paths):
        return paths
    y = audio_io.read_audio(SAMPLE_WAV, SR)
    offsets_sec = [5, 110, 260, 430, 610, 780]
    win = 7 * SR
    for p, sec in zip(paths, offsets_sec):
        a = min(max(0, sec * SR), max(0, len(y) - win))
        audio_io.write_audio(y[a:a + win], SR, p, "wav")
    return paths


def main() -> None:
    if "--prepare" in sys.argv:
        _generate_fixture(900)
        _ensure_mini_clips()
        return

    show_timing = "--timing" in sys.argv
    positional = [a for a in sys.argv[1:] if not a.startswith("-")]
    if positional:
        target = positional[0]
        diar = positional[1] if len(positional) > 1 else None
        summary = run_pipeline(target, diar)
        out = summary if show_timing else _deterministic_view(summary)
        print(json.dumps(out, ensure_ascii=False))
        return

    if not os.path.exists(SAMPLE_WAV):
        _generate_fixture(900)
    clips = _ensure_mini_clips()
    for clip in clips:
        run_pipeline(
            clip,
            None,
            chunk_minutes=0.04,
            search_seconds=0.5,
            min_last_chunk_seconds=1.0,
        )
    summary = run_pipeline(SAMPLE_WAV, SAMPLE_DIAR)
    out = summary if show_timing else _deterministic_view(summary)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
