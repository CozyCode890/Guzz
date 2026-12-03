"""
Buoc ghim tieng dong dot ngot (audio_processing.suppress_transients) tren tin hieu tong hop.
"""

import os
import sys
import tempfile
import unittest

import numpy as np
from scipy.signal import butter, sosfiltfilt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import audio_io  # noqa: E402
import audio_processing  # noqa: E402

SR = 16000


def fake_voice(sec: float, level: float = 0.01, seed: int = 0) -> np.ndarray:
    """Giong noi gia: hai hoa cua F0 ~120 Hz toi ~4 kHz qua ba formant, len xuong theo am
    tiet 250 ms (moi am tiet to nho +-3 dB, 15% am tiet la khoang nghi), them san on -40 dB.
    muc = RMS luc dang noi."""
    rng = np.random.default_rng(seed)
    n = int(sec * SR)
    t = np.arange(n) / SR
    phase = 2 * np.pi * np.cumsum(120 + 10 * np.sin(2 * np.pi * 0.3 * t)) / SR
    x = np.zeros(n)
    for k in range(1, 33):
        f = 120 * k
        w = (np.exp(-((f - 500) / 300) ** 2) + 0.6 * np.exp(-((f - 1500) / 400) ** 2)
             + 0.4 * np.exp(-((f - 2500) / 500) ** 2) + 0.05)
        x += w * np.sin(k * phase)
    envelope = np.zeros(n)
    for i in range(int(sec * 4)):
        a, b = int(i * 0.25 * SR), min(n, int((i * 0.25 + 0.22) * SR))
        if b > a and rng.random() >= 0.15:
            envelope[a:b] = 10 ** (rng.uniform(-3, 3) / 20) * np.hanning(b - a)
    y = x * envelope
    y *= level / np.sqrt(np.mean(y[envelope > 0.3] ** 2))
    y += rng.normal(0, level * 0.01, n)
    return y.astype(np.float32)


def desk_knock(level_30ms: float, seed: int = 1) -> np.ndarray:
    """Tieng go ban: on tat dan (15 ms) qua cong huong 180 Hz; level_30ms = RMS 30 ms dau."""
    rng = np.random.default_rng(seed)
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    x = rng.normal(size=n) * np.exp(-t / 0.015)
    x = sosfiltfilt(butter(2, [80 / (SR / 2), 400 / (SR / 2)], btype="band", output="sos"), x)
    return (x * level_30ms / np.sqrt(np.mean(x[:int(0.03 * SR)] ** 2))).astype(np.float32)


def power(x) -> float:
    return float(np.mean(np.square(x, dtype=np.float64)))


def db(ratio: float) -> float:
    return 10 * np.log10(ratio)


class TestSuppressTransients(unittest.TestCase):
    def test_off_returns_array_unchanged(self):
        y = fake_voice(12)
        for threshold in (0, 0.0, None, -5):
            z, regions = audio_processing.suppress_transients(y, SR, threshold)
            self.assertIs(z, y)
            self.assertEqual(regions, [])

    def test_normal_voice_is_untouched(self):
        y = fake_voice(40)
        original = y.copy()
        z, regions = audio_processing.suppress_transients(y, SR, 15.0)
        self.assertEqual(regions, [])
        np.testing.assert_array_equal(z, original)

    def test_clamps_desk_knock_and_keeps_the_rest(self):
        y = fake_voice(30)
        voice_level = np.sqrt(power(y[np.abs(y) > 0.002]))
        knock = desk_knock(voice_level * 10 ** (28 / 20))            # to hon giong 28 dB
        a = 12 * SR
        y[a:a + len(knock)] += knock
        original = y.copy()

        z, regions = audio_processing.suppress_transients(y, SR, 15.0)

        self.assertEqual(len(regions), 1)
        start, end, deepest, strength = regions[0]
        self.assertTrue(11.9 <= start <= 12.02 and 12.02 <= end <= 12.3, regions)
        self.assertGreater(deepest, 6.0)
        self.assertAlmostEqual(strength, 12.0, delta=0.05)
        # Nang luong tieng go (30 ms dau) giam it nhat 8 dB.
        b = a + int(0.03 * SR)
        self.assertLess(db(power(z[a:b]) / power(original[a:b])), -8.0)
        # Ngoai vung ghim (+- 150 ms de vuot muot va loc) audio giu nguyen tung mau.
        outside = np.ones(len(z), bool)
        outside[int((start - 0.15) * SR):int((end + 0.15) * SR)] = False
        np.testing.assert_array_equal(z[outside], original[outside])

    def test_digital_silence_does_not_lower_usual_level(self):
        """May thu am tu cat khoang nghi ve 0 tuyet doi. Neu tinh ca cac khoang do thi muc
        thuong tut ve -120 dB va cau dau tien sau moi khoang nghi deu bi coi la tieng dong."""
        y = fake_voice(40)
        for a, b in ((5, 12), (18, 19), (25, 33)):
            y[a * SR:b * SR] = 0.0
        original = y.copy()
        z, regions = audio_processing.suppress_transients(y, SR, 15.0)
        self.assertEqual(regions, [])
        np.testing.assert_array_equal(z, original)

    def test_low_thump_only_cuts_low_band(self):
        """Tieng dap 150 Hz: dai duoi bi ghim sau, dai tren (phu am cua giong) giu gan nguyen."""
        y = fake_voice(30)
        voice_level = np.sqrt(power(y[np.abs(y) > 0.002]))
        t = np.arange(int(0.4 * SR)) / SR
        thump = (np.sin(2 * np.pi * 150 * t) * np.hanning(len(t)) * voice_level * 10 ** (30 / 20)).astype(np.float32)
        a = 15 * SR
        y[a:a + len(thump)] += thump
        original = y.copy()

        z, regions = audio_processing.suppress_transients(y, SR, 15.0)

        self.assertEqual(len(regions), 1)
        upper = butter(6, 1500 / (SR / 2), btype="high", output="sos")
        lower = butter(6, 400 / (SR / 2), btype="low", output="sos")
        middle = slice(a + int(0.1 * SR), a + int(0.3 * SR))
        self.assertLess(db(power(sosfiltfilt(lower, z)[middle]) / power(sosfiltfilt(lower, original)[middle])), -10.0)
        self.assertGreater(db(power(sosfiltfilt(upper, z)[middle]) / power(sosfiltfilt(upper, original)[middle])), -1.0)

    def test_many_slices_match_single_slice(self):
        """File dai duoc loc theo lat (co dem hai ben); ranh gioi lat khong duoc de lai vet."""
        y = fake_voice(20)
        voice_level = np.sqrt(power(y[np.abs(y) > 0.002]))
        knock = desk_knock(voice_level * 10 ** (28 / 20))
        for sec in (4.3, 9.0, 15.7):
            a = int(sec * SR)
            y[a:a + len(knock)] += knock
        one_slice, _ = audio_processing.suppress_transients(y.copy(), SR, 15.0)
        old = audio_processing._FILTER_BLOCK
        try:
            audio_processing._FILTER_BLOCK = 1 << 15          # ~2 giay moi lat, ranh gioi roi ngay canh tieng go
            many_slices, regions = audio_processing.suppress_transients(y.copy(), SR, 15.0)
        finally:
            audio_processing._FILTER_BLOCK = old
        self.assertEqual(len(regions), 3)
        np.testing.assert_allclose(many_slices, one_slice, atol=1e-6)

    def test_merges_regions_of_two_passes(self):
        prev = [(1.0, 1.2, 9.0, 1.1), (5.0, 5.1, 2.0, 5.05)]
        after = [(1.1, 1.4, 7.0, 1.15), (8.0, 8.2, 3.0, 8.1)]
        self.assertEqual(audio_processing._merge_regions(prev, after), [
            (1.0, 1.4, 16.0, 1.1),          # chong nhau: cong muc ghim cua hai luot, luc = cho sau nhat
            (5.0, 5.1, 2.0, 5.05),
            (8.0, 8.2, 3.0, 8.1),
        ])
        self.assertEqual(audio_processing._merge_regions([], []), [])

    def test_rolling_percentile_matches_nanpercentile(self):
        rng = np.random.default_rng(3)
        x = rng.normal(size=600)
        x[rng.random(600) < 0.3] = np.nan
        x[200:260] = np.nan
        for half in (0, 2, 40):
            padded = np.pad(x, half, constant_values=np.nan)
            for pv in (50, 75):
                expected_vals = []
                for i in range(len(x)):
                    w = padded[i:i + 2 * half + 1]
                    expected_vals.append(np.percentile(w[~np.isnan(w)], pv) if np.any(~np.isnan(w)) else np.nan)
                np.testing.assert_allclose(audio_processing._rolling_percentile(x, half, pv), expected_vals,
                                           equal_nan=True)


class TestCleanAudio(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = os.path.join(self.tmp.name, "lop.wav")
        y = fake_voice(30, level=0.05)
        knock = desk_knock(0.05 * 10 ** (22 / 20))
        y[10 * SR:10 * SR + len(knock)] += knock
        audio_io.write_audio(np.clip(y, -1, 1), SR, self.wav, "wav")

    def tearDown(self):
        self.tmp.cleanup()

    def run_clean(self, **kw):
        messages = []
        kw.setdefault("denoise", False)
        y, _, _ = audio_processing.clean_audio(self.wav, silence_trimming=False,
                                               progress_callback=messages.append, **kw)
        return y, messages

    def test_reports_clamped_count_and_all_six_steps(self):
        _, messages = self.run_clean(transient_clamp_db=15.0)
        step = [m[:5] for m in messages if m.startswith("[")]
        self.assertEqual(step, ["[1/6]", "[2/6]", "[3/6]", "[4/6]", "[5/6]", "[6/6]"])
        clamp = [m for m in messages if "Da ghim" in m]
        self.assertEqual(len(clamp), 1, messages)
        self.assertIn("Da ghim 1 tieng dong", clamp[0])
        self.assertIn("0:10", clamp[0])            # moc tieng go, tinh theo file goc

    def test_off_has_no_clamp_step(self):
        y_off, messages = self.run_clean()
        self.assertFalse(any("ghim" in m for m in messages), messages)
        y_on, _ = self.run_clean(transient_clamp_db=15.0)
        a, b = 10 * SR, 10 * SR + int(0.03 * SR)
        self.assertLess(power(y_on[a:b]), power(y_off[a:b]))

    def test_with_denoise_clamps_before_and_after(self):
        """Ghim hai luot quanh buoc giam on: tieng go con lai nho hon han khi chi ghim truoc."""
        y_off, _ = self.run_clean(denoise=True)
        y_on, messages = self.run_clean(denoise=True, transient_clamp_db=15.0)
        before_clamp = audio_processing.bandpass_filter(audio_io.read_audio(self.wav, SR), SR, 80, 8000)
        only_before, _ = audio_processing.suppress_transients(before_clamp, SR, 15.0)
        y_only_before = audio_processing.boost_and_normalize(np.ascontiguousarray(
            audio_processing.reduce_noise(only_before, SR, 2.0, 0.85), dtype=np.float32), -16.0)

        a, b = 10 * SR, 10 * SR + int(0.05 * SR)
        quiet = slice(2 * SR, 8 * SR)                     # doan chi co giong: so sanh o cung muc
        def knock_level(z):
            return db(power(z[a:b]) / power(z[quiet]))
        self.assertLess(knock_level(y_on), knock_level(y_off) - 6.0)
        self.assertLess(knock_level(y_on), knock_level(y_only_before) - 2.0)
        clamp = [m for m in messages if "Da ghim" in m]
        self.assertEqual(len(clamp), 1, messages)
        self.assertIn("0:10", clamp[0])
        # Thong bao ghim nam giua buoc 2 va buoc 4.
        positions = {m[:5]: i for i, m in enumerate(messages) if m.startswith("[")}
        i_clamp = messages.index(clamp[0])
        self.assertTrue(positions["[3/6]"] < i_clamp < positions["[4/6]"], messages)


if __name__ == "__main__":
    unittest.main()
