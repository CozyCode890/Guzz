"""
Trang Nhan dien nguoi noi: chon bo may (native / pyannote) thi chi hien nhung gi bo may do can.
Dung SpeakerPage that tren nen Qt offscreen; config doc tu Config gia, khong dung config.txt that.
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (APP_DIR, os.path.join(APP_DIR, "gui")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication  # noqa: E402
    import qfluentwidgets  # noqa: E402,F401
except ImportError as e:   # pragma: no cover - moi truong khong co GUI
    QApplication = None
    _IMPORT_ERROR = str(e)


@unittest.skipIf(QApplication is None, "PySide6/qfluentwidgets chua cai")
class TestSpeakerEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from pages import speaker as page_module
        cls.page_module = page_module

    def make_page(self, **overrides):
        cfg = config.Config(diarization_method=config.METHOD_PYANNOTE, **overrides)
        with mock.patch.object(self.page_module.config, "load_config", return_value=cfg), \
                mock.patch.object(self.page_module.cio, "get_value", return_value=""):
            page = self.page_module.SpeakerPage()
        self.addCleanup(page.deleteLater)
        return page

    @staticmethod
    def choose_engine(page, engine):
        """Nhu nguoi dung bam chon trong combo (khong bam Luu)."""
        page.engine_row.select(engine)
        page.engine_row.combo.currentIndexChanged.emit(page.engine_row.combo.currentIndex())

    def shown(self, page, widget) -> bool:
        return widget.isVisibleTo(page)

    def assert_native_layout(self, page):
        self.assertTrue(self.shown(page, page.env_card))
        self.assertTrue(self.shown(page, page.threshold_row))
        self.assertTrue(self.shown(page, page.device_row))
        for w in (page.token_edit, page.token_label, page.btn_save_token, page.btn_delete_token,
                  page.token_status_label, page.link_token, page.python_row, page.model_dir_row,
                  page.offline_row, page.pyannote_model_combo):
            self.assertFalse(self.shown(page, w), w)

    def assert_pyannote_layout(self, page):
        self.assertTrue(self.shown(page, page.env_card))
        self.assertFalse(self.shown(page, page.threshold_row))
        self.assertTrue(self.shown(page, page.device_row))
        for w in (page.token_edit, page.token_label, page.btn_save_token, page.btn_delete_token,
                  page.token_status_label, page.link_token, page.python_row, page.model_dir_row,
                  page.offline_row, page.pyannote_model_combo):
            self.assertTrue(self.shown(page, w), w)

    def test_native_is_loaded_by_default(self):
        page = self.make_page()
        self.assertEqual(page.engine_row.value(), config.ENGINE_NATIVE)
        self.assertAlmostEqual(page.threshold_spin.value(), config.DEFAULT_CLUSTER_THRESHOLD)
        self.assert_native_layout(page)

    def test_values_from_config_are_loaded(self):
        page = self.make_page(diarization_engine=config.ENGINE_PYANNOTE, diarization_cluster_threshold=0.9)
        self.assertEqual(page.engine_row.value(), config.ENGINE_PYANNOTE)
        self.assertAlmostEqual(page.threshold_spin.value(), 0.9)
        self.assert_pyannote_layout(page)

    def test_switching_engine_updates_the_screen_without_saving(self):
        page = self.make_page()
        self.choose_engine(page, config.ENGINE_PYANNOTE)
        self.assert_pyannote_layout(page)
        self.assertEqual(page._config_on_screen().diarization_engine, config.ENGINE_PYANNOTE)
        self.choose_engine(page, config.ENGINE_NATIVE)
        self.assert_native_layout(page)
        self.assertEqual(page._config_on_screen().diarization_engine, config.ENGINE_NATIVE)

    def test_config_on_screen_returns_engine_and_threshold(self):
        page = self.make_page()
        page.threshold_spin.setValue(0.65)
        cfg = page._config_on_screen()
        self.assertEqual(cfg.diarization_engine, config.ENGINE_NATIVE)
        self.assertAlmostEqual(cfg.diarization_cluster_threshold, 0.65)

    def test_threshold_spin_range(self):
        page = self.make_page()
        spin = page.threshold_spin
        self.assertAlmostEqual(spin.minimum(), 0.30)
        self.assertAlmostEqual(spin.maximum(), 1.50)
        self.assertAlmostEqual(spin.singleStep(), 0.01)
        self.assertEqual(spin.decimals(), 2)

    def test_engine_texts_exist_in_both_languages(self):
        import i18n
        for key in ("nn_engine", "nn_engine_native", "nn_engine_pyannote", "nn_engine_hint", "nn_cluster_threshold",
                    "nn_cluster_threshold_hint", "nn_check_ok_native", "nn_install_native_body"):
            pair = i18n._TABLE.get(key)
            self.assertIsNotNone(pair, key)
            self.assertEqual(len(pair), 2, key)
            self.assertTrue(all(pair), key)


if __name__ == "__main__":
    unittest.main()
