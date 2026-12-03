import builtins
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import quota  # noqa: E402

UTC = timezone.utc


def epoch(*a) -> float:
    return datetime(*a, tzinfo=UTC).timestamp()


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self):
        return self.t


class TestPacificTime(unittest.TestCase):
    def test_summer(self):
        # 16:00 UTC = 09:00 PDT = 23:00 gio Viet Nam: van la ngay 17 o My.
        t = epoch(2026, 9, 17, 16, 0)
        self.assertEqual(quota.pacific_date(t), "2026-09-17")
        # Google tinh lai luc 0h PDT ngay 18 = 07:00 UTC = 14:00 gio Viet Nam.
        self.assertEqual(quota.next_daily_reset(t), epoch(2026, 9, 18, 7, 0))
        self.assertEqual(quota.pacific_date(epoch(2026, 9, 17, 6, 30)), "2026-09-16")

    def test_winter_and_both_dst_switches(self):
        self.assertEqual(quota.next_daily_reset(epoch(2026, 1, 15, 12)), epoch(2026, 1, 16, 8))
        self.assertEqual(quota.pacific_offset(datetime(2026, 3, 8, 9, 59)), timedelta(hours=-8))
        self.assertEqual(quota.pacific_offset(datetime(2026, 3, 8, 10, 0)), timedelta(hours=-7))
        self.assertEqual(quota.pacific_offset(datetime(2026, 11, 1, 8, 59)), timedelta(hours=-7))
        self.assertEqual(quota.pacific_offset(datetime(2026, 11, 1, 9, 0)), timedelta(hours=-8))
        self.assertEqual(quota.next_daily_reset(epoch(2026, 3, 7, 20)), epoch(2026, 3, 8, 8))
        self.assertEqual(quota.next_daily_reset(epoch(2026, 3, 8, 20)), epoch(2026, 3, 9, 7))

    def test_countdown(self):
        self.assertEqual(quota.format_countdown(3 * 3600 + 5 * 60 + 9.4), "3:05:09")
        self.assertEqual(quota.format_countdown(-5), "0:00:00")


class TestQuotaTracker(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(epoch(2026, 9, 17, 16, 0))
        self.tracker = quota.QuotaTracker(None, clock=self.clock)

    def test_expired_lock_unlocks_itself(self):
        self.tracker.lock("m", self.clock() + 600, quota.LOCK_OVERLOADED, "HTTP 500: high demand")
        self.assertEqual(self.tracker.lock_status("m")[:3], (True, self.clock() + 600, quota.LOCK_OVERLOADED))
        head = self.tracker.revision()
        self.clock.t += 601
        self.assertFalse(self.tracker.is_locked("m"))
        self.assertNotEqual(self.tracker.revision(), head)
        self.assertEqual([s["loai"] for s in self.tracker.snapshot()["su_kien"]],
                         [quota.EVENT_LOCK, quota.EVENT_LOCK_EXPIRED])

    def test_daily_lock_not_shortened_permanent_lock_needs_manual_unlock(self):
        reopen_at = quota.next_daily_reset(self.clock())
        self.tracker.lock("m", reopen_at, quota.LOCK_DAILY_QUOTA)
        self.tracker.lock("m", self.clock() + 600, quota.LOCK_OVERLOADED)
        self.assertEqual(self.tracker.lock_status("m")[1:3], (reopen_at, quota.LOCK_DAILY_QUOTA))
        self.tracker.lock("x", None, quota.LOCK_NOT_FOUND)
        self.clock.t += 10 ** 7
        self.assertTrue(self.tracker.is_locked("x"))
        self.tracker.unlock("x")
        self.assertFalse(self.tracker.is_locked("x"))

    def test_new_day_resets_counters_and_saves_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "su_dung.json")
            tracker = quota.QuotaTracker(p, clock=self.clock)
            tracker.record_request("m", 15000)
            tracker.record_request("m", 15000)
            tracker.learn_quota("m", "rpd", 25)
            tracker.lock("m", quota.next_daily_reset(self.clock()), quota.LOCK_DAILY_QUOTA, "429")

            reopen_at = quota.QuotaTracker(p, clock=self.clock)   # nhu mo lai app
            self.assertEqual(reopen_at.requests_today("m"), 2)
            self.assertEqual(reopen_at.learned_limits("m"), {"rpd": 25})
            self.assertTrue(reopen_at.is_locked("m"))

            self.clock.t = quota.next_daily_reset(self.clock()) + 1
            self.assertEqual(reopen_at.requests_today("m"), 0)
            self.assertFalse(reopen_at.is_locked("m"))
            self.assertEqual(reopen_at.snapshot()["model"]["m"]["token_tong"], 30000)

    def test_declared_learned_and_default_limits(self):
        cfg = config.Config(token_rate_limit=10000, model_quotas={"a": (0, 5, 0)})
        self.tracker.learn_quota("a", "rpd", 25)
        self.tracker.learn_quota("b", "tpm", 250000)
        self.assertEqual(self.tracker.limit(cfg, "a"), quota.Quota(0, 5, 25))
        self.assertEqual(self.tracker.limit(cfg, "b"), quota.Quota(250000, 0, 0))
        self.assertEqual(self.tracker.limit(cfg, "c"), quota.Quota(10000, 0, 0))

    def test_waiting(self):
        self.tracker.set_waiting("m", "tpm", self.clock() + 39, "10000")
        self.assertEqual(self.tracker.snapshot()["dang_cho"]["ly_do"], "tpm")
        self.tracker.clear_waiting()
        self.assertIsNone(self.tracker.snapshot()["dang_cho"])


class TestSharedWithOtherApp(unittest.TestCase):
    """
    su_dung.json dung chung cho Guzz va GoogleAITranscribe: hai tien trinh cung ghi
    mot file, moi lan sua deu gianh khoa file va doc lai truoc, nen khong ben nao
    de len so dem cua ben kia.
    """

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.p = os.path.join(self.folder, "su_dung.json")
        self.clock = Clock(epoch(2026, 9, 18, 20, 0))

    def test_interleaved_writes_keep_counts(self):
        a = quota.QuotaTracker(self.p, clock=self.clock)       # app nay
        b = quota.QuotaTracker(self.p, clock=self.clock)       # app kia, dang mo cung luc
        a.record_request("m", 100)
        b.record_request("m", 50)
        a.record_request("m", 100)
        on_disk = quota.read_usage_file(self.p, "2026-09-18")["model"]["m"]
        self.assertEqual(on_disk["yeu_cau_hom_nay"], 3)
        self.assertEqual(on_disk["token_hom_nay"], 250)
        self.assertEqual(b.requests_today("m"), 3)     # b doc lai, thay ca phan cua a

    def test_lock_here_is_seen_there_immediately(self):
        a = quota.QuotaTracker(self.p, clock=self.clock)
        b = quota.QuotaTracker(self.p, clock=self.clock)
        a.lock("m", self.clock() + 600, quota.LOCK_OVERLOADED, "503")
        self.assertTrue(b.is_locked("m"))
        self.assertEqual(len(b.snapshot()["su_kien"]), 1)
        b.unlock("m")
        self.assertFalse(a.is_locked("m"))

    def test_file_lock_prevents_concurrent_writes(self):
        with quota.file_lock(self.p) as acquired:
            self.assertTrue(acquired)
            with quota.file_lock(self.p, wait_seconds=0.05) as acquired_again:
                self.assertFalse(acquired_again)  # ben thu hai cho het gio roi ghi luon
        with quota.file_lock(self.p, wait_seconds=0.05) as after_release:
            self.assertTrue(after_release)

    def test_fingerprint_must_not_hide_other_app_changes(self):
        """
        Ham doc bo qua file neu van tay (mtime + co) khong doi, de khoi mo file moi giay.
        Nhung hai lan ghi lien tiep co the trung ca mtime lan co file: co file thi hay
        giu nguyen, con mtime thi tuy do phan giai dong ho cua may (do thu: ghi lien tay
        300 lan -> 15% lan trung mtime). Vi vay _reload con phai doc that khi file vua
        duoc ghi, va day la cho test: ep van tay dung yen han (nhu may co dong ho tho),
        so dem cua app kia van phai hien sang ben nay.
        """
        a = quota.QuotaTracker(self.p, clock=self.clock)
        b = quota.QuotaTracker(self.p, clock=self.clock)
        stuck = (time.time_ns(), 500)     # mtime "vua ghi" nhung khong bao gio nhuc nhich
        with mock.patch.object(quota.QuotaTracker, "_file_fingerprint", lambda _self: stuck):
            for i in range(20):         # nhanh hon FINGERPRINT_GRACE_SEC nhieu
                a.record_request("m", 1)
                self.assertEqual(b.requests_today("m"), i + 1,
                                 f"b khong thay lan ghi thu {i + 1} cua a")

    def test_idle_does_not_reopen_file(self):
        """Khong ai ghi thi ham doc chi stat, khong mo file: giao dien hoi moi giay."""
        tracker = quota.QuotaTracker(self.p, clock=self.clock)
        tracker.record_request("m", 1)
        time.sleep(quota.FINGERPRINT_GRACE_SEC + 0.2)     # qua luc mtime con dang "moi"
        actual = builtins.open
        counts = [0]

        def count_open(f, *a, **k):
            if str(f).endswith(quota.FILENAME):
                counts[0] += 1
            return actual(f, *a, **k)

        with mock.patch.object(builtins, "open", count_open):
            for _ in range(50):
                tracker.revision()
                tracker.lock_status("m")
        self.assertEqual(counts[0], 0)

    def test_waiting_for_file_lock_does_not_block_readers(self):
        """
        App kia giu khoa file lau thi luong chuyen doi phai cho, nhung luong giao dien
        van doc duoc: luc cho khoa file khong duoc giu self._khoa (khong thi cua so
        dung hinh dung bang thoi gian cho, toi LOCK_TIMEOUT_SEC giay).
        """
        tracker = quota.QuotaTracker(self.p, clock=self.clock)
        tracker.record_request("m", 1)
        holding = threading.Event()
        release = threading.Event()

        def other_app():
            with quota.file_lock(self.p, wait_seconds=1):
                holding.set()
                release.wait(5)

        other_side = threading.Thread(target=other_app, daemon=True)
        other_side.start()
        self.assertTrue(holding.wait(5))

        longest = [0.0]
        stop = threading.Event()

        def ui_thread():
            while not stop.is_set():
                when = time.perf_counter()
                tracker.revision()
                longest[0] = max(longest[0], time.perf_counter() - when)
                time.sleep(0.01)

        gui_thread = threading.Thread(target=ui_thread, daemon=True)
        gui_thread.start()
        try:
            waiter = threading.Thread(target=lambda: tracker.record_request("m", 1), daemon=True)
            waiter.start()
            time.sleep(0.8)         # luong ghi dang ket o khoa file suot quang nay
        finally:
            stop.set()
            release.set()
            gui_thread.join(timeout=2)
            waiter.join(timeout=5)
            other_side.join(timeout=5)
        self.assertLess(longest[0], 0.3, "luong giao dien bi chan trong luc cho khoa file")


class TestMergeLegacyFiles(unittest.TestCase):
    """Chuyen su_dung.json cu cua tung app vao file dung chung."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.t = epoch(2026, 9, 18, 20, 0)
        self.clock = Clock(self.t)

    def _tracker(self, name: str) -> "quota.QuotaTracker":
        return quota.QuotaTracker(os.path.join(self.folder, name), clock=self.clock)

    def test_merge_adds_counts_keeps_locks_and_mixes_history(self):
        a, b = self._tracker("a.json"), self._tracker("b.json")
        a.record_request("m", 100)
        a.lock("m", self.t + 600, quota.LOCK_OVERLOADED, "503")
        b.record_request("m", 40)
        b.record_request("x", 10)
        b.learn_quota("x", "rpd", 25)

        result = quota.merge_usage(a.snapshot(), b.snapshot())
        self.assertEqual(sorted(result["model"]), ["m", "x"])
        self.assertEqual(result["model"]["m"]["yeu_cau_hom_nay"], 2)
        self.assertEqual(result["model"]["m"]["token_hom_nay"], 140)
        self.assertEqual(result["model"]["m"]["ly_do_khoa"], quota.LOCK_OVERLOADED)   # ben nao khoa thi giu
        self.assertEqual(result["model"]["x"]["hoc_duoc"], {"rpd": 25})
        self.assertEqual([event["loai"] for event in result["su_kien"]], [quota.EVENT_LOCK, quota.EVENT_LEARN_LIMIT])

    def test_merge_drops_counts_of_side_on_older_day(self):
        a, b = self._tracker("a.json"), self._tracker("b.json")
        a.record_request("m", 100)
        self.clock.t = quota.next_daily_reset(self.t) + 60     # b lam viec o ngay hom sau
        b.record_request("m", 40)

        result = quota.merge_usage(a.snapshot(), b.snapshot())
        self.assertEqual(result["ngay"], quota.pacific_date(self.clock()))
        self.assertEqual(result["model"]["m"]["yeu_cau_hom_nay"], 1)    # chi con phan cua b
        self.assertEqual(result["model"]["m"]["token_hom_nay"], 40)
        self.assertEqual(result["model"]["m"]["yeu_cau_tong"], 2)       # tong thi van cong het
        self.assertEqual(result["model"]["m"]["token_tong"], 140)

    def test_merges_legacy_file_then_renames_it(self):
        old = os.path.join(self.folder, "cu", "su_dung.json")
        shared = os.path.join(self.folder, "chung", "su_dung.json")
        self._tracker(os.path.join("cu", "su_dung.json")).record_request("m", 100)
        with mock.patch("common_paths.legacy_usage_files", side_effect=lambda: [old]
                        if os.path.isfile(old) else []):
            # Phai truyen dong ho gia: gop() chi cong so trong ngay cua ben con dung ngay
            # hom nay, ma file cu o tren duoc ghi bang self.dh chu khong phai gio that.
            self.assertEqual(quota.merge_legacy_usage_files(shared, clock=self.clock), [old])
            self.assertFalse(os.path.exists(old))
            self.assertTrue(os.path.exists(old + quota.MERGED_SUFFIX))
            self.assertEqual(quota.QuotaTracker(shared, clock=self.clock).requests_today("m"), 1)
            self.assertEqual(quota.merge_legacy_usage_files(shared, clock=self.clock), [])    # khong con gi de gop


if __name__ == "__main__":
    unittest.main()
