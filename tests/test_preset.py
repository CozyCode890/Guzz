"""
Preset am thanh: GUI nhan ra dung preset tu config, config cu (chua co khoa moi) van
nhan ra preset cu, va ma bam cache cua file dang lam do voi preset cu khong doi.
"""

import os
import sys
import tempfile
import unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "gui"))

import config  # noqa: E402
import transcribe  # noqa: E402
import presets  # noqa: E402
from app_paths import DEFAULT_CONFIG_TEMPLATE  # noqa: E402


def write_config(folder: str, audio_values: dict) -> str:
    path = os.path.join(folder, "config.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("[AUDIO]\n" + "".join(f"{k} = {v}\n" for k, v in audio_values.items()))
    return path


class TestPreset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_preset_has_all_fields_and_a_label(self):
        for name, preset in presets.PRESETS.items():
            self.assertEqual(set(preset), set(presets.PRESET_FIELDS), name)
            self.assertIn(name, presets.PRESET_LABELS)
        self.assertEqual(list(presets.PRESET_LABELS)[-1], "custom")
        # Khong hai preset nao trung nhau, khong thi GUI chi nhan ra preset dau.
        value = [tuple(p[k] for k in presets.PRESET_FIELDS) for p in presets.PRESETS.values()]
        self.assertEqual(len(set(value)), len(value))

    def test_config_saved_from_preset_reads_back_as_that_preset(self):
        for name, preset in presets.PRESETS.items():
            cfg = config.load_config(write_config(self.tmp.name, preset))
            self.assertEqual(presets.detect_preset(presets.values_from_config(cfg)), name)
        cfg = config.load_config(write_config(self.tmp.name, presets.SPEAKERS_AROUND))
        self.assertEqual(cfg.transient_clamp_db, 15.0)
        self.assertEqual(cfg.bandpass_low, 120)

    def test_legacy_config_still_matches_the_same_preset(self):
        """Config cua ban cu (section / key tieng Viet) van nhan ra dung preset."""
        legacy = {"target_dbfs": -18.0, "silence_thresh_offset": 14, "min_silence_len": 700,
                  "keep_silence": 250, "noise_sample_sec": 3.0, "bandpass_thap": 80, "bandpass_cao": 6000,
                  "ty_le_giam_on": 0.92, "can_bang_am_luong_giay": 0.0, "chan_tieng_dot_ngot_db": 0.0}
        path = os.path.join(self.tmp.name, "config.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[XU_LY_AM_THANH]\n" + "".join(f"{k} = {v}\n" for k, v in legacy.items()))
        cfg = config.load_config(path)
        self.assertEqual(presets.detect_preset(presets.values_from_config(cfg)), "near_speaker")

    def test_old_config_without_clamp_key_is_still_old_preset(self):
        old = {k: v for k, v in presets.NEAR_LECTURER.items() if k != "transient_clamp_db"}
        cfg = config.load_config(write_config(self.tmp.name, old))
        self.assertEqual(cfg.transient_clamp_db, 0.0)
        self.assertEqual(presets.detect_preset(presets.values_from_config(cfg)), "near_lecturer")

    def test_default_config_has_clamp_off_and_audio_values_at_zero(self):
        self.assertEqual(config.load_config(DEFAULT_CONFIG_TEMPLATE).transient_clamp_db, 0.0)
        cfg = config.load_config(write_config(self.tmp.name, {"transient_clamp_db": -4}))
        self.assertEqual(cfg.transient_clamp_db, 0.0)


class TestAudioHash(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = os.path.join(self.tmp.name, "bai giang.wav")
        with open(self.wav, "wb") as f:
            f.write(b"RIFF")

    def tearDown(self):
        self.tmp.cleanup()

    def test_clamp_off_keeps_previous_hash(self):
        """File dang lam do voi preset cu: doi ban app khong duoc bat xu ly va go chu lai."""
        cfg = config.Config()
        old = transcribe._hash(transcribe.fingerprint(self.wav), cfg.denoise, cfg.sample_rate, cfg.target_dbfs,
                               cfg.silence_trimming, cfg.min_silence_len, cfg.silence_thresh_offset,
                               cfg.keep_silence, cfg.noise_sample_sec, cfg.bandpass_low, cfg.bandpass_high,
                               cfg.prop_decrease, cfg.level_window_sec, cfg.chunk_minutes,
                               cfg.chunk_search_seconds, cfg.min_last_chunk_seconds, cfg.chunk_format)
        self.assertEqual(transcribe.audio_hash(cfg, self.wav), old)

    def test_renamed_values_keep_the_same_hash(self):
        """Doi ten gia tri (ket_hop -> hybrid, da_lam_sach -> clean...) khong duoc lam mat cache:
        file dang lam do cua ban cu phai chay tiep, khong gui lai cac doan da chep loi."""
        cfg = config.Config(diarization_source=config.SOURCE_CLEAN, diarization_engine=config.ENGINE_PYANNOTE)
        audio_key = transcribe.audio_hash(cfg, self.wav)
        self.assertEqual(transcribe.speaker_hash(cfg, audio_key),
                         transcribe._hash(audio_key, "da_lam_sach", cfg.diarization_model,
                                          cfg.diarization_num_speakers, cfg.diarization_min_speakers,
                                          cfg.diarization_max_speakers))
        self.assertEqual(config.hash_value(config.METHOD_HYBRID), "ket_hop")
        self.assertEqual(config.hash_value(config.DELIVERY_TEXT), "van_ban")
        self.assertEqual(config.hash_value(config.SOURCE_ORIGINAL), "goc")
        self.assertEqual(config.hash_value(config.METHOD_PYANNOTE), "pyannote")

    def test_native_engine_has_its_own_speaker_hash(self):
        """Ban do nguoi noi cua engine native khong dung lai cache cua pyannote, va doi theo nguong."""
        pyannote = config.Config(diarization_engine=config.ENGINE_PYANNOTE)
        native = config.Config(diarization_engine=config.ENGINE_NATIVE)
        other = config.Config(diarization_engine=config.ENGINE_NATIVE,
                              diarization_cluster_threshold=native.diarization_cluster_threshold + 0.1)
        key = transcribe.audio_hash(native, self.wav)
        hashes = {transcribe.speaker_hash(c, key) for c in (pyannote, native, other)}
        self.assertEqual(len(hashes), 3)

    def test_clamp_on_changes_hash_with_threshold(self):
        cfg = config.Config()
        off = transcribe.audio_hash(cfg, self.wav)
        cfg.transient_clamp_db = 15.0
        fifteen = transcribe.audio_hash(cfg, self.wav)
        cfg.transient_clamp_db = 12.0
        self.assertEqual(len({off, fifteen, transcribe.audio_hash(cfg, self.wav)}), 3)


if __name__ == "__main__":
    unittest.main()
