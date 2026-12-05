"""
So ban Rust (guzz_native, nap qua native.py) voi ban Python goc cua cac ham DSP tren
am thanh tong hop. Bo qua ca lop khi khong nap duoc guzz_native.
"""

import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import native  # noqa: E402
import audio_processing  # noqa: E402
import chunker  # noqa: E402

SR = 16000
SEC = 40

# Sai so (do thuc te tren tin hieu duoi day, roi dat):
# - Mang float32 [-1, 1]: lech lon nhat do duoc 1.5e-8 (bandpass_filter, ~2 ULP float32 quanh
#   0.12, do thu tu cong khac cua bo loc); suppress_transients, level_loudness,
#   boost_and_normalize trung tung bit. 1e-7 = vai ULP float32, nho hon ~300 lan buoc
#   luong tu 16-bit (3e-5) nen khong doi gi trong file ghi ra.
ATOL_F32 = 1e-7
# - reduce_noise: ban Python tra float64, ban Rust tinh float64 roi tra float32 (clean_audio ep
#   float32 ngay sau do). Truoc khi lam tron, hai ban lech lon nhat 7.8e-16 (lam tron FFT/cong
#   don); so ban Rust voi ban Python da lam tron ve float32, do duoc trung tung bit.
ATOL_F64 = 1e-12
# - Vung ghim cua suppress_transients (giay, dB): lech lon nhat do duoc 8.9e-16.
ATOL_REGIONS = 1e-9


def synthetic_audio(seed: int = 1234) -> np.ndarray:
    """40 s, 16 kHz: hai sin (220 Hz, 1.3 kHz) len xuong theo am tiet + nhieu trang, vai xung
    manh (tieng dap ban), mot doan im lang so (0 tuyet doi) va mot doan chi con nhieu rat nho."""
    rng = np.random.default_rng(seed)
    n = SEC * SR
    t = np.arange(n) / SR
    voice = 0.2 * np.sin(2 * np.pi * 220 * t) + 0.08 * np.sin(2 * np.pi * 1300 * t)
    envelope = 0.6 + 0.4 * np.sin(2 * np.pi * 2.0 * t) ** 2           # nhip am tiet
    envelope *= np.where(t < 20, 1.0, 0.35)                               # nua sau: giang vien di xa
    y = voice * envelope + 0.005 * rng.standard_normal(n)
    for at in (3.1, 9.7, 16.4, 27.2, 33.8):                               # xung manh ~30 ms
        a = int(at * SR)
        b = a + int(0.03 * SR)
        y[a:b] += 0.9 * np.exp(-np.arange(b - a) / (0.006 * SR)) * rng.choice([-1, 1], b - a)
    y[int(11 * SR):int(13.5 * SR)] = 0.0                                  # im lang so
    y[int(22 * SR):int(24 * SR)] = 0.0003 * rng.standard_normal(2 * SR)   # lang co nhieu
    return np.clip(y, -1.0, 1.0).astype(np.float32)


@unittest.skipUnless(native.load() is not None, "khong nap duoc guzz_native")
class NativeParity(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.y = synthetic_audio()

    def py(self, name):
        fn = native.python_versions[name]
        self.assertIsNot(fn, getattr(native.load(), name), f"{name}: khong lay duoc ban Python goc")
        return fn

    def rs(self, module, name):
        fn = getattr(module, name)
        self.assertIs(fn, getattr(native.load(), name), f"{module.__name__}.{name} chua dung ban Rust")
        return fn

    def run_both(self, module, name, *args, **kwargs):
        """Chay ca hai ban tren ban sao rieng, kiem tra khong ban nao sua mang dau vao."""
        y_py, y_rs = self.y.copy(), self.y.copy()
        out_py = self.py(name)(y_py, *args, **kwargs)
        out_rs = self.rs(module, name)(y_rs, *args, **kwargs)
        np.testing.assert_array_equal(y_py, self.y)
        np.testing.assert_array_equal(y_rs, self.y)
        return out_py, out_rs

    def test_bandpass_filter(self):
        a, b = self.run_both(audio_processing, "bandpass_filter", SR, low=80, high=8000)
        self.assertEqual(b.dtype, a.dtype)
        np.testing.assert_allclose(b, a, rtol=0, atol=ATOL_F32)

    def test_suppress_transients(self):
        (a, regions_a), (b, regions_b) = self.run_both(audio_processing, "suppress_transients", SR,
                                                       threshold_db=10.0)
        self.assertTrue(regions_a, "tin hieu tong hop phai co tieng dong bi ghim")
        np.testing.assert_allclose(b, a, rtol=0, atol=ATOL_F32)
        self.assertEqual(len(regions_b), len(regions_a))
        np.testing.assert_allclose(np.array(regions_b), np.array(regions_a), rtol=0, atol=ATOL_REGIONS)

    def test_reduce_noise(self):
        a, b = self.run_both(audio_processing, "reduce_noise", SR, noise_sample_sec=2.0,
                             prop_decrease=0.85)
        self.assertEqual(b.dtype, np.float32)
        np.testing.assert_allclose(b, a.astype(np.float32), rtol=0, atol=ATOL_F64)

    def test_reduce_noise_long(self):
        """2.5 trieu mau (5 chunk 600k): duong nhieu chunk cua ban Rust (khu on tai cho theo dot, moi chunk mot luong,
        ban it dem). Chay them ban Rust trong process con voi RAYON_NUM_THREADS=2 de co 3 dot, phu phan giu mau goc
        cuoi dot cho dot sau. Ban Python goc mat ~5 s."""
        y = np.tile(self.y, 4)[:2_500_000].copy()
        a = self.py("reduce_noise")(y.copy(), SR, noise_sample_sec=2.0, prop_decrease=0.85)
        expect = a.astype(np.float32)
        b = self.rs(audio_processing, "reduce_noise")(y.copy(), SR, noise_sample_sec=2.0, prop_decrease=0.85)
        np.testing.assert_allclose(b, expect, rtol=0, atol=ATOL_F64)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = ("import sys, numpy as np; sys.path.insert(0, sys.argv[3]); import native; "
                "np.save(sys.argv[2], native.load().reduce_noise(np.load(sys.argv[1]), 16000, 2.0, 0.85))")
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = os.path.join(tmp, "y.npy"), os.path.join(tmp, "out.npy")
            np.save(src, y)
            env = dict(os.environ, RAYON_NUM_THREADS="2")
            subprocess.run([sys.executable, "-c", code, src, dst, root], env=env, check=True, timeout=120)
            # So so dot khac nhau: ban Rust phai trung tung bit.
            np.testing.assert_array_equal(np.load(dst), b)

    def test_reduce_noise_long_digital_silence(self):
        """~90 s so 0 tuyet doi (tat mic) kep giua hai doan nhieu trang: truoc day 0/0 trong mat na lam ca chunk
        600k mau thanh NaN."""
        rng = np.random.default_rng(7)
        y = (0.05 * rng.standard_normal(110 * SR)).astype(np.float32)
        y[10 * SR:100 * SR] = 0.0
        out = self.rs(audio_processing, "reduce_noise")(y, SR, noise_sample_sec=2.0, prop_decrease=0.85)
        self.assertEqual(out.shape, y.shape)
        self.assertTrue(np.isfinite(out).all(), "khu on ra NaN/vo cuc")
        self.assertTrue((out[40 * SR:70 * SR] == 0.0).all(), "doan so 0 phai giu 0")

    def test_rejects_multichannel(self):
        """Mang nhieu chieu khong duoc lam phang am tham (tron kenh): moi ham DSP nem ValueError."""
        mod = native.load()
        y2 = np.zeros((SR, 2), dtype=np.float32)
        calls = {
            "bandpass_filter": lambda f: f(y2, SR),
            # boost_and_normalize, reduce_noise: ban Python nhan mang nhieu chieu, ban Rust cung vay.
            "level_loudness": lambda f: f(y2, SR),
            "suppress_transients": lambda f: f(y2, SR),
            "trim_silence": lambda f: f(y2, SR),
            "find_split_points": lambda f: f(y2, SR),
            "diarize_samples": lambda f: f(y2, "khong_co_runtime", "seg.onnx", "emb.onnx"),
        }
        for name, call in calls.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as ctx:
                    call(getattr(mod, name))
                self.assertIn("2 chiều", str(ctx.exception), "thong diep phai ghi so chieu nhan duoc")
        # Mang 1 chieu khong lien tuc (stride) van nhan, ket qua nhu ban lien tuc.
        y1 = self.y[:4 * SR]
        strided = np.repeat(y1, 2)[::2]
        self.assertFalse(strided.flags.c_contiguous)
        np.testing.assert_array_equal(mod.bandpass_filter(strided, SR), mod.bandpass_filter(y1.copy(), SR))

    def test_level_loudness(self):
        a, b = self.run_both(audio_processing, "level_loudness", SR, window_sec=3.0)
        np.testing.assert_allclose(b, a, rtol=0, atol=ATOL_F32)

    def test_boost_and_normalize(self):
        a, b = self.run_both(audio_processing, "boost_and_normalize", target_dBFS=-16.0)
        np.testing.assert_allclose(b, a, rtol=0, atol=ATOL_F32)

    def test_trim_silence(self):
        (a, kept_a), (b, kept_b) = self.run_both(audio_processing, "trim_silence", SR,
                                                 silence_thresh_offset=16.0, min_silence_len=700,
                                                 keep_silence=300)
        self.assertLess(len(a), len(self.y), "tin hieu tong hop phai co doan lang bi cat")
        np.testing.assert_array_equal(b, a)
        self.assertEqual([list(map(int, k)) for k in kept_b], [list(map(int, k)) for k in kept_a])
        orig = len(self.y) / SR
        map_a = audio_processing.TimeMap([(s / SR, e / SR) for s, e in kept_a], orig)
        map_b = audio_processing.TimeMap([(s / SR, e / SR) for s, e in kept_b], orig)
        self.assertEqual(map_b.segments, map_a.segments)
        self.assertEqual(map_b.clean_duration, map_a.clean_duration)

    def test_find_split_points(self):
        args = dict(chunk_minutes=0.2, search_seconds=3.0, min_last_chunk_seconds=2.0)
        a, b = self.run_both(chunker, "find_split_points", SR, **args)
        self.assertGreater(len(a), 3, "phai cat ra nhieu doan")
        self.assertEqual(list(map(int, b)), list(map(int, a)))
        self.assertIs(chunker.tim_diem_cat, chunker.find_split_points)


if __name__ == "__main__":
    unittest.main()
