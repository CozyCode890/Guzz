"""
Xu ly file video: doc rung tieng, tach tieng ra file, va chay ca luong chuyen doi
tren mot file video that (can ffmpeg; Google AI duoc gia lap).
"""

import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audio_io  # noqa: E402
import config  # noqa: E402
import transcribe  # noqa: E402
import video_io  # noqa: E402
from test_transcribe import SR, FakeClient, make_audio, text  # noqa: E402

SECONDS = 6


def make_tone(path, sample_rate, sec=SECONDS):
    """File wav mot tan so duy nhat, de nhan ra dang nghe rung nao."""
    t = np.arange(sec * SR) / SR
    audio_io.write_audio((0.3 * np.sin(2 * np.pi * sample_rate * t)).astype(np.float32), SR, path, "wav")


def make_video(path, *wavs):
    """Video hinh den + mot rung tieng cho moi file wav truyen vao (khong wav nao = video cam)."""
    cmd = [audio_io.find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-f", "lavfi", "-i", "color=c=black:s=64x64:r=5"]
    for w in wavs:
        cmd += ["-i", w]
    cmd += ["-map", "0:v"] + [x for i in range(len(wavs)) for x in ("-map", f"{i + 1}:a")]
    cmd += ["-c:v", "mpeg4", "-c:a", "aac", "-shortest" if wavs else "-t", "" if wavs else str(SECONDS)]
    cmd = [x for x in cmd if x] + [path]
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-800:])


def dominant_freq(path, track=None) -> float:
    """Tan so manh nhat trong file, de biet da lay dung rung tieng nao chua."""
    y = audio_io.read_audio(path, SR, track=track)
    spectrum = np.abs(np.fft.rfft(y[SR:SR * 3]))
    return float(np.fft.rfftfreq(len(y[SR:SR * 3]), 1 / SR)[int(np.argmax(spectrum))])


class TestSelectTrack(unittest.TestCase):
    """select_audio_track() khong goi ffmpeg: chi la phep chon tren danh sach rung."""

    def setUp(self):
        self.track = [video_io.AudioTrack(i, i + 1) for i in range(3)]

    def test_auto_and_empty_pick_first_track(self):
        for request in (None, "", "  ", "auto", "AUTO"):
            self.assertEqual(video_io.select_audio_track(self.track, request), 0, request)

    def test_valid_number_picks_that_track(self):
        self.assertEqual(video_io.select_audio_track(self.track, "2"), 2)
        self.assertEqual(video_io.select_audio_track(self.track, 1), 1)

    def test_out_of_range_or_garbage_falls_back_to_first(self):
        for request in ("9", "-1", "hai"):
            self.assertEqual(video_io.select_audio_track(self.track, request), 0, request)

    def test_no_tracks_returns_none(self):
        self.assertIsNone(video_io.select_audio_track([], "auto"))
        self.assertIsNone(video_io.select_audio_track([], "0"))


class TestReadAndExtractTrack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.tmp.name
        cls.wav_low, cls.wav_high = os.path.join(d, "thap.wav"), os.path.join(d, "cao.wav")
        make_tone(cls.wav_low, 300)
        make_tone(cls.wav_high, 1500)
        cls.two_tracks = os.path.join(d, "hai rung.mp4")
        cls.silent_video = os.path.join(d, "khong tieng.mp4")
        make_video(cls.two_tracks, cls.wav_low, cls.wav_high)
        make_video(cls.silent_video)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_lists_both_tracks(self):
        track = video_io.list_audio_tracks(self.two_tracks)
        self.assertEqual([r.index for r in track], [0, 1])
        self.assertEqual([r.codec for r in track], ["aac", "aac"])
        # Rung tieng dung sau rung hinh trong file, nen chi so stream bat dau tu 1.
        self.assertEqual([r.stream_index for r in track], [1, 2])
        self.assertIn("#0", track[0].describe())

    def test_silent_video_returns_empty_list(self):
        self.assertEqual(video_io.list_audio_tracks(self.silent_video), [])

    def test_plain_audio_file_still_counts_tracks(self):
        self.assertEqual(len(video_io.list_audio_tracks(self.wav_low)), 1)

    def test_broken_file_raises_instead_of_silent(self):
        """Bo qua am tham mot file hong thi nguoi dung khong biet vi sao thieu ban go chu."""
        broken = os.path.join(self.tmp.name, "hong.mp4")
        with open(broken, "wb") as f:
            f.write(b"khong phai video" * 50)
        with self.assertRaises(RuntimeError):
            video_io.list_audio_tracks(broken)

    def test_read_audio_by_track_gets_right_sound(self):
        self.assertAlmostEqual(dominant_freq(self.two_tracks, track=0), 300, delta=15)
        self.assertAlmostEqual(dominant_freq(self.two_tracks, track=1), 1500, delta=15)
        # Khong chi dinh rung: ffmpeg lay rung mac dinh (rung dau).
        self.assertAlmostEqual(dominant_freq(self.two_tracks), 300, delta=15)

    def test_extract_audio_writes_right_track_and_no_part_file(self):
        dst = os.path.join(self.tmp.name, "tach.flac")
        video_io.extract_audio(self.two_tracks, dst, track=1)
        self.assertTrue(os.path.getsize(dst) > 0)
        self.assertFalse(os.path.exists(dst + ".part"))
        self.assertAlmostEqual(dominant_freq(dst), 1500, delta=15)
        self.assertEqual(video_io.list_audio_tracks(dst)[0].codec, "flac")

    def test_extracting_missing_track_raises_and_cleans_part_file(self):
        dst = os.path.join(self.tmp.name, "hong.flac")
        with self.assertRaises(RuntimeError):
            video_io.extract_audio(self.two_tracks, dst, track=7)
        self.assertFalse(os.path.exists(dst))
        self.assertFalse(os.path.exists(dst + ".part"))


class TestVideoConfig(unittest.TestCase):
    def test_accepted_extensions_merge_audio_and_video_without_duplicates(self):
        cfg = config.Config(accepted_extensions=(".mp3", ".mp4"), video_extensions=(".mp4", ".mkv"))
        self.assertEqual(cfg.all_accepted_extensions(), (".mp3", ".mp4", ".mkv"))

    def test_video_off_leaves_only_audio_extensions(self):
        cfg = config.Config(accepted_extensions=(".mp3",), accept_video=False)
        self.assertEqual(cfg.all_accepted_extensions(), (".mp3",))
        # video_extensions van giu nguyen: is_video_file() chi noi ve dinh dang.
        self.assertTrue(cfg.is_video_file("a.mp4"))

    def test_is_video_file_case_insensitive(self):
        cfg = config.Config()
        self.assertTrue(cfg.is_video_file(r"C:\a\B.MP4"))
        self.assertFalse(cfg.is_video_file(r"C:\a\B.m4a"))

    def test_save_extracted_still_extracts_when_extract_first_off(self):
        cfg = config.Config(video_extract_first=False, video_save_extracted=True)
        self.assertTrue(cfg.requires_video_audio_extraction())
        self.assertFalse(config.Config(video_extract_first=False).requires_video_audio_extraction())

    def test_bad_audio_track_fails_validation(self):
        for value in ("rung 1", "-1", "auto2"):
            with self.assertRaises(ValueError, msg=value):
                config.validate_config(config.Config(video_audio_track=value))
        config.validate_config(config.Config(video_audio_track="3"))

    def test_bad_extract_format_fails_validation(self):
        with self.assertRaises(ValueError):
            config.validate_config(config.Config(video_extract_format="m4a"))


class TestTranscribeVideoFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        wav_main, wav_extra = os.path.join(d, "chinh.wav"), os.path.join(d, "phu.wav")
        make_audio(wav_main)                 # tin hieu "co tieng noi" 60 giay
        make_tone(wav_extra, 1500, sec=60)     # cung do dai: "-shortest" cat theo rung ngan nhat
        self.video = os.path.join(d, "bai giang.mp4")
        make_video(self.video, wav_main, wav_extra)
        self.cfg = config.Config(
            model="gemini-3.5-transcribe", auto_switch_model=False,
            temp_folder=os.path.join(d, "tmp"), denoise=False, level_window_sec=0,
            min_silence_len=1000, silence_thresh_offset=20, keep_silence=400,
            chunk_minutes=0.4, chunk_search_seconds=3, min_last_chunk_seconds=5, chunk_format="wav",
            token_rate_limit=0, newline="lf", delete_temp_when_done=False)

    def tearDown(self):
        self.tmp.cleanup()

    def run_file(self, **on_change):
        for k, v in on_change.items():
            setattr(self.cfg, k, v)
        client = FakeClient(lambda i, kw: text(f"Đoạn {i}."))
        return transcribe.transcribe_single_file(self.cfg, self.video, client), client

    def test_video_gives_transcript_and_extracts_to_temp(self):
        result, client = self.run_file()
        self.assertEqual(result.out_file, os.path.join(self.tmp.name, "bai giang.txt"))
        self.assertGreaterEqual(result.chunk_count, 2)
        self.assertEqual(len(client.calls), result.chunk_count)
        diarize = os.path.join(transcribe.temp_dir_for(self.cfg, self.video), "am_thanh_video.flac")
        self.assertTrue(os.path.getsize(diarize) > 0)
        self.assertAlmostEqual(dominant_freq(diarize), 220, delta=25)   # rung 0, khong phai rung 1500 Hz

    def test_other_track_extracts_that_track(self):
        self.run_file(video_audio_track="1")
        diarize = os.path.join(transcribe.temp_dir_for(self.cfg, self.video), "am_thanh_video.flac")
        self.assertAlmostEqual(dominant_freq(diarize), 1500, delta=15)

    def test_changing_track_does_not_reuse_chunks_of_old_track(self):
        result, _ = self.run_file()
        self.cfg.on_conflict = "ghi_de"
        result2, client2 = self.run_file(video_audio_track="1")
        # Ma bam doi theo rung -> phai cat doan va goi Google lai tu dau.
        self.assertEqual(len(client2.calls), result2.chunk_count)
        self.assertNotEqual(transcribe.audio_hash(self.cfg, self.video, (0, True, "flac")),
                            transcribe.audio_hash(self.cfg, self.video, (1, True, "flac")))
        self.assertGreater(result.chunk_count, 0)

    def test_no_pre_extract_still_reads_video_directly(self):
        result, client = self.run_file(video_extract_first=False)
        self.assertGreaterEqual(result.chunk_count, 2)
        self.assertEqual(len(client.calls), result.chunk_count)
        self.assertFalse(os.path.exists(
            os.path.join(transcribe.temp_dir_for(self.cfg, self.video), "am_thanh_video.flac")))

    def test_save_extracted_copies_next_to_transcript(self):
        result, _ = self.run_file(video_save_extracted=True, video_extract_first=False)
        out = os.path.splitext(result.out_file)[0] + ".am_thanh.flac"
        self.assertTrue(os.path.getsize(out) > 0)

    def test_audio_file_hash_unchanged_by_video_support(self):
        """File audio cu da co doan trong tmp thi doi app moi van dung lai duoc."""
        wav = os.path.join(self.tmp.name, "chinh.wav")
        self.assertEqual(transcribe.audio_hash(self.cfg, wav), transcribe.audio_hash(self.cfg, wav, None))


class TestSilentVideo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.video = os.path.join(self.tmp.name, "hinh khong tieng.mp4")
        make_video(self.video)
        self.cfg = config.Config(model="gemini-3.5-transcribe",
                                 temp_folder=os.path.join(self.tmp.name, "tmp"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_skips_without_calling_google(self):
        client = FakeClient(lambda i, kw: text("x"))
        result = transcribe.transcribe_single_file(self.cfg, self.video, client)
        self.assertTrue(result.skipped)
        self.assertIsNone(result.out_file)
        self.assertEqual(client.calls, [])

    def test_broken_file_still_errors_with_skip_on(self):
        broken = os.path.join(self.tmp.name, "hong.mp4")
        with open(broken, "wb") as f:
            f.write(b"khong phai video" * 50)
        with self.assertRaises(RuntimeError) as e:
            transcribe.transcribe_single_file(self.cfg, broken, FakeClient(lambda i, kw: text("x")))
        self.assertNotIsInstance(e.exception, transcribe.NoAudioError)

    def test_skip_off_raises(self):
        self.cfg.video_skip_silent = False
        with self.assertRaises(transcribe.NoAudioError):
            transcribe.transcribe_single_file(self.cfg, self.video, FakeClient(lambda i, kw: text("x")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
