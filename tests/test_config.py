import dataclasses
import os
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from app_paths import DEFAULT_CONFIG_TEMPLATE  # noqa: E402

# config.txt cua ban truoc 1.2: section / key / gia tri deu tieng Viet.
LEGACY_CONFIG = """[KET_QUA]
thu_muc_ra = D:\\Ra
mau_ten_file = {ngay_ghi}_{ten}
khi_trung_ten = bo_qua
mo_khi_xong = thu_muc
danh_dau_doan = true

[XU_LY_AM_THANH]
khu_on = false
bandpass_thap = 120
ty_le_giam_on = 0.9
can_bang_am_luong_giay = 2.5
chan_tieng_dot_ngot_db = 15

[XU_LY_VIDEO]
rung_am_thanh = 1
tach_am_thanh_truoc = false

[CAT_DOAN]
phut_moi_doan = 7
giay_tim_cho_cat = 15

[GOOGLE_AI]
model = gemini-3.8-flash
che_do_go_chu = verbatim
tu_vung = HMM, CRF

[DOI_MODEL]
bat = false
model_du_phong = a, b

[HAN_MUC]
gemini-x = 1000, 2, 3

[NGUOI_NOI]
bat = true
cach_nhan_dien = ket_hop
chay_tren = goc
cach_gui_ban_do = van_ban
mau_doan = [{moc}] {nguoi}: {noi_dung}
timeout_phut = 30
ten_nguoi_chinh = Thay

[HANG_DOI]
khi_file_loi = dung

[GIAO_DIEN]
ngon_ngu = en
co_chu_nhat_ky = 14

[HE_THONG]
thu_muc_tam = tam
muc_nhat_ky = DEBUG
"""


class TestConfig(unittest.TestCase):
    def test_reads_default_config(self):
        cfg = config.load_config(DEFAULT_CONFIG_TEMPLATE)
        self.assertEqual(cfg.output_dir, "")
        self.assertEqual(cfg.diarization_main_label, "Giảng viên")
        self.assertEqual(cfg.diarization_paragraph_template, "[{time}] {speaker}: {text}")
        self.assertEqual(cfg.diarization_prompt_file, "prompt_diarization.txt")
        self.assertEqual(cfg.level_window_sec, 3.0)
        self.assertEqual(cfg.diarization_timeout_sec, 3600)
        self.assertTrue(cfg.auto_switch_model)
        self.assertEqual(cfg.model, "gemini-3.5-flash-lite")
        self.assertEqual(cfg.fallback_models[0], "gemini-3.5-flash-lite")
        # Han muc that doc tu https://ai.dev/rate-limit ngay 2026-09-18.
        self.assertEqual(cfg.model_quotas, {
            "gemini-3.5-transcribe": (10000, 3, 25),
            "gemini-3.5-flash": (250000, 5, 20),
            "gemini-3.8-flash": (250000, 5, 20),
            "gemini-3.5-flash-lite": (250000, 15, 500),
        })
        self.assertIsNone(config.constraint_error(cfg))

    def test_model_and_method_constraint(self):
        self.assertEqual(config.valid_diarization_methods("gemini-3.5-transcribe"), ("gemini", "hybrid"))
        self.assertEqual(config.valid_diarization_methods("gemini-3.8-flash"), ("pyannote",))
        cfg = config.Config(model="gemini-3.5-transcribe")
        self.assertIsNone(config.constraint_error(cfg))   # tat nhan dien: model nao cung duoc
        cfg.diarization_enabled = True                    # cach mac dinh: pyannote + prompt
        self.assertIn("pyannote", config.constraint_error(cfg))
        cfg.diarization_method = config.METHOD_HYBRID
        self.assertIsNone(config.constraint_error(cfg))
        self.assertTrue(cfg.requires_pyannote())
        # Model khong phai *-transcribe thi khoa tach giong tren Google.
        cfg.model = "gemini-3.8-flash"
        self.assertIn("*-transcribe", config.constraint_error(cfg))
        self.assertEqual(config.closest_alternative_method("gemini-3.8-flash", "hybrid"), "pyannote")
        self.assertEqual(config.closest_alternative_method("gemini-3.8-flash", "gemini"), "pyannote")
        self.assertEqual(config.closest_alternative_method("gemini-3.5-transcribe", "pyannote"), "hybrid")
        self.assertEqual(config.closest_alternative_method("gemini-3.5-transcribe", "gemini"), "gemini")
        cfg.diarization_method = "gemini"
        self.assertFalse(cfg.requires_pyannote())

    def test_model_chain_only_keeps_matching_models(self):
        cfg = config.Config(model="gemini-3.8-flash",
                            fallback_models=("gemini-3.5-transcribe", "gemini-3.8-flash", "gemini-3.5-flash"))
        self.assertEqual(cfg.model_chain(), ["gemini-3.8-flash", "gemini-3.5-transcribe", "gemini-3.5-flash"])
        cfg.diarization_enabled = True
        self.assertEqual(cfg.model_chain(), ["gemini-3.8-flash", "gemini-3.5-flash"])
        cfg.auto_switch_model = False
        self.assertEqual(cfg.model_chain(), ["gemini-3.8-flash"])

    def test_reads_fallback_and_quotas(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write("[FALLBACK]\nenabled = false\nmodels = a, b\nretries_before_switch = 0\n"
                        "[QUOTAS]\ngemini-3.8-flash = 250000, 10\ngemini-x = 0, 0, 20\n")
            cfg = config.load_config(p)
            self.assertFalse(cfg.auto_switch_model)
            self.assertEqual(cfg.fallback_models, ("a", "b"))
            self.assertEqual(cfg.retries_before_switch, 1)
            self.assertEqual(cfg.model_quotas, {"gemini-3.8-flash": (250000, 10, 0), "gemini-x": (0, 0, 20)})
            self.assertEqual(cfg.quota_for("khac"), (10000, 0, 0))
            with open(p, "w", encoding="utf-8") as f:
                f.write("[QUOTAS]\ngemini-x = nhieu\n")
            with self.assertRaises(ValueError):
                config.load_config(p)

    def test_filename_and_folder(self):
        cfg = config.Config(filename_template="{recorded}_{name}")
        name = cfg.output_filename(r"C:\a\Recording (3).m4a", recorded_at=datetime(2026, 9, 10, 8, 11))
        self.assertEqual(name, "2026-09-10_0811_Recording (3).txt")
        self.assertEqual(cfg.output_folder(r"C:\a\b.m4a"), r"C:\a")
        cfg.output_dir = "Out"
        self.assertEqual(cfg.output_folder(r"C:\a\b.m4a"), r"C:\a\Out")
        cfg.output_dir = r"D:\T"
        self.assertEqual(cfg.output_folder(r"C:\a\b.m4a"), r"D:\T")
        cfg.filename_template = "{name}: {time}?"
        self.assertTrue(cfg.output_filename(r"C:\a\b.m4a").startswith("b- "))

    def test_old_template_variables_still_work(self):
        """Mau ten file / mau doan van cua ban cu ({ten}, {moc}...) van dung duoc."""
        cfg = config.Config(filename_template="{ngay_ghi}_{ten}")
        config.validate_config(cfg)
        self.assertEqual(cfg.output_filename(r"C:\a\b.m4a", recorded_at=datetime(2026, 9, 10, 8, 11)),
                         "2026-09-10_0811_b.txt")

    def test_reports_errors_early(self):
        for add, text in ((dict(filename_template="{sai}"), "filename_template"),
                          (dict(diarization_paragraph_template="{x}"), "paragraph_template"),
                          (dict(diarization_enabled=True, diarization_method="gemini", chunk_minutes=45), "30"),
                          (dict(diarization_min_speakers=5, diarization_max_speakers=2), "min_speakers"),
                          # Loi that 2026-09-17: nut SegmentedWidget phat True, GUI ghi "True" vao config.
                          (dict(diarization_method=True), "method")):
            with self.assertRaises(ValueError) as ctx:
                config.validate_config(config.Config(**add))
            self.assertIn(text, str(ctx.exception))

    def test_bad_gui_options_do_not_break(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write("[GUI]\ntheme = tim\nlog_font_size = 99\n"
                        "[SPEAKERS]\nparagraph_template = {speaker}: {text}\n")
            cfg = config.load_config(p)
            self.assertEqual((cfg.theme, cfg.log_font_size), ("auto", 32))
            self.assertEqual(cfg.diarization_paragraph_template, "{speaker}: {text}")
            with open(p, "w", encoding="utf-8") as f:
                f.write("[OUTPUT]\non_conflict = xoa\n")
            with self.assertRaises(ValueError):
                config.load_config(p)


    def test_diarization_engine(self):
        cfg = config.load_config(DEFAULT_CONFIG_TEMPLATE)
        self.assertEqual(cfg.diarization_engine, config.ENGINE_NATIVE)
        self.assertEqual(cfg.diarization_cluster_threshold, 0.72)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.txt")
            # Config cu chua co key engine: dung native.
            with open(p, "w", encoding="utf-8") as f:
                f.write("[SPEAKERS]\nenabled = true\nmethod = pyannote\n")
            cfg = config.load_config(p)
            self.assertEqual((cfg.diarization_engine, cfg.diarization_cluster_threshold),
                             (config.ENGINE_NATIVE, 0.72))
            with open(p, "w", encoding="utf-8") as f:
                f.write("[SPEAKERS]\nengine = Pyannote\ncluster_threshold = 0.6\n")
            cfg = config.load_config(p)
            self.assertEqual((cfg.diarization_engine, cfg.diarization_cluster_threshold),
                             (config.ENGINE_PYANNOTE, 0.6))
            for bad, text in (("engine = torch\n", "engine"), ("cluster_threshold = cao\n", "cluster_threshold"),
                              ("cluster_threshold = 0\n", "cluster_threshold")):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("[SPEAKERS]\n" + bad)
                with self.assertRaises(ValueError) as ctx:
                    config.load_config(p)
                self.assertIn(text, str(ctx.exception))
        with self.assertRaises(ValueError):
            config.validate_config(config.Config(diarization_engine="torch"))
        self.assertEqual(config.setting_attr("SPEAKERS", "engine"), "diarization_engine")
        self.assertEqual(config.setting_attr("SPEAKERS", "cluster_threshold"), "diarization_cluster_threshold")


class TestLegacyConfig(unittest.TestCase):
    """config.txt cua ban cu (section / key tieng Viet) van doc duoc va doi duoc sang dang moi."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = os.path.join(self.tmp.name, "config.txt")
        with open(self.p, "w", encoding="utf-8") as f:
            f.write(LEGACY_CONFIG)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_legacy_keys_and_values(self):
        cfg = config.load_config(self.p)
        self.assertEqual(cfg.output_dir, "D:\\Ra")
        self.assertEqual(cfg.on_conflict, config.CONFLICT_SKIP)
        self.assertEqual(cfg.open_when_done, config.OPEN_FOLDER)
        self.assertTrue(cfg.mark_chunks)
        self.assertFalse(cfg.denoise)
        self.assertEqual((cfg.bandpass_low, cfg.prop_decrease, cfg.level_window_sec, cfg.transient_clamp_db),
                         (120, 0.9, 2.5, 15))
        self.assertEqual(cfg.video_audio_track, "1")
        self.assertFalse(cfg.video_extract_first)
        self.assertEqual((cfg.chunk_minutes, cfg.chunk_search_seconds), (7, 15))
        self.assertEqual((cfg.model, cfg.transcribe_mode, cfg.vocabulary),
                         ("gemini-3.8-flash", "verbatim", ("HMM", "CRF")))
        self.assertFalse(cfg.auto_switch_model)
        self.assertEqual(cfg.fallback_models, ("a", "b"))
        self.assertEqual(cfg.model_quotas, {"gemini-x": (1000, 2, 3)})
        self.assertTrue(cfg.diarization_enabled)
        self.assertEqual(cfg.diarization_method, config.METHOD_HYBRID)
        self.assertEqual(cfg.diarization_source, config.SOURCE_ORIGINAL)
        self.assertEqual(cfg.diarization_map_delivery, config.DELIVERY_TEXT)
        self.assertEqual(cfg.diarization_timeout_sec, 1800)
        self.assertEqual(cfg.diarization_main_label, "Thay")
        self.assertEqual(cfg.queue_on_error, config.ON_ERROR_STOP)
        self.assertEqual((cfg.ui_language, cfg.log_font_size), ("en", 14))
        self.assertEqual((cfg.temp_folder, cfg.log_level), ("tam", "DEBUG"))

    def test_upgrade_writes_new_format_and_keeps_values(self):
        before = config.load_config(self.p)
        self.assertTrue(config.is_legacy_config(self.p))
        backup = config.upgrade_legacy_config(self.p, DEFAULT_CONFIG_TEMPLATE)

        self.assertTrue(os.path.isfile(backup))
        with open(backup, encoding="utf-8") as f:
            self.assertIn("[KET_QUA]", f.read())
        with open(self.p, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("[OUTPUT]", text)
        self.assertNotIn("\n[KET_QUA]\n", text)
        self.assertIn("output_dir = D:\\Ra", text)
        self.assertIn("on_conflict = skip", text)
        self.assertIn("method = hybrid", text)
        self.assertIn("filename_template = {recorded}_{name}", text)     # bien trong mau doi theo
        self.assertIn("gemini-x = 1000, 2, 3", text)                     # han muc rieng duoc giu

        after = config.load_config(self.p)
        # Doi xong app chay y het: chi mau ten tep / mau doan van doi bien sang ten moi.
        self.assertEqual(after.filename_template, "{recorded}_{name}")
        self.assertEqual(after.diarization_paragraph_template, "[{time}] {speaker}: {text}")
        self.assertEqual(dataclasses.replace(after, filename_template=before.filename_template,
                                             diarization_paragraph_template=before.diarization_paragraph_template),
                         before)
        self.assertEqual(after.output_filename(r"C:\a\b.m4a", recorded_at=datetime(2026, 9, 10, 8, 11)),
                         before.output_filename(r"C:\a\b.m4a", recorded_at=datetime(2026, 9, 10, 8, 11)))
        self.assertFalse(config.is_legacy_config(self.p))
        self.assertIsNone(config.upgrade_legacy_config(self.p, DEFAULT_CONFIG_TEMPLATE))   # chi doi mot lan

    def test_upgrade_keeps_defaults_of_keys_the_old_file_lacked(self):
        """Ban cu thieu key nao thi lay dung gia tri app van dung (mac dinh trong code), khong lay ban mau."""
        with open(self.p, "w", encoding="utf-8") as f:
            f.write("[KET_QUA]\nthu_muc_ra = D:\\Ra\n")
        config.upgrade_legacy_config(self.p, DEFAULT_CONFIG_TEMPLATE)
        cfg = config.load_config(self.p)
        self.assertEqual((cfg.min_silence_len, cfg.keep_silence, cfg.level_window_sec),
                         (700, 300, 0.0))     # ban mau de 1000 / 400 / 3.0
        self.assertEqual(cfg.output_dir, "D:\\Ra")

    def test_new_keys_win_over_legacy_keys(self):
        with open(self.p, "a", encoding="utf-8") as f:
            f.write("\n[OUTPUT]\noutput_dir = D:\\Moi\n")
        self.assertEqual(config.load_config(self.p).output_dir, "D:\\Moi")

    def test_upgrade_keeps_the_new_key_when_the_file_has_ca_hai(self):
        """File lai: GUI ban 1.2 da ghi key moi vao file con section cu. Nang cap phai giu gia tri MOI."""
        with open(self.p, "a", encoding="utf-8") as f:
            f.write("\n[OUTPUT]\noutput_dir = D:\\Moi\non_conflict = overwrite\n"
                    "\n[QUOTAS]\ngemini-x = 999, 9, 9\n")
        before = config.load_config(self.p)
        self.assertEqual((before.output_dir, before.model_quotas), ("D:\\Moi", {"gemini-x": (999, 9, 9)}))

        config.upgrade_legacy_config(self.p, DEFAULT_CONFIG_TEMPLATE)
        after = config.load_config(self.p)
        self.assertEqual(after.output_dir, "D:\\Moi")            # khong lui ve D:\Ra cua section cu
        self.assertEqual(after.on_conflict, config.CONFLICT_OVERWRITE)
        self.assertEqual(after.model_quotas, {"gemini-x": (999, 9, 9)})   # [QUOTAS] thang [HAN_MUC]
        # Cac key con lai cung y nguyen (tru bien trong mau, doi sang ten moi nhu moi lan nang cap).
        self.assertEqual(dataclasses.replace(after, filename_template=before.filename_template,
                                             diarization_paragraph_template=before.diarization_paragraph_template),
                         before)

    def test_upgrade_leaves_the_old_file_alone_if_the_result_would_not_load(self):
        """Ghi ra ban moi ma doc lai khong duoc thi bo, de nguyen ban cu - lan sau con nang cap lai duoc."""
        with open(self.p, encoding="utf-8") as f:
            original = f.read()
        real = config._upgrade_value
        config._upgrade_value = lambda sec, key, value: ("?!" if (sec, key) == ("OUTPUT", "on_conflict")
                                                         else real(sec, key, value))
        try:
            with self.assertRaises(ValueError):
                config.upgrade_legacy_config(self.p, DEFAULT_CONFIG_TEMPLATE)
        finally:
            config._upgrade_value = real
        with open(self.p, encoding="utf-8") as f:
            self.assertEqual(f.read(), original)
        self.assertTrue(config.is_legacy_config(self.p))
        self.assertEqual([f for f in os.listdir(self.tmp.name) if f != "config.txt"], [])

        self.assertTrue(config.upgrade_legacy_config(self.p, DEFAULT_CONFIG_TEMPLATE))    # lan sau van doi duoc
        self.assertEqual(config.load_config(self.p).on_conflict, config.CONFLICT_SKIP)


if __name__ == "__main__":
    unittest.main()
