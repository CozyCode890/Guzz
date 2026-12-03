from __future__ import annotations

from PySide6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout
from qfluentwidgets import (
    TitleLabel, StrongBodyLabel, CardWidget, SegmentedWidget, SwitchButton,
    SpinBox, DoubleSpinBox, ComboBox, PrimaryPushButton, FluentIcon,
    InfoBar, InfoBarPosition,
)

import config
from paths import CONFIG_PATH
from events import events
from i18n import tr, translator
import config_io as cio
import presets
from widgets import SettingRow, SwitchRow, ScrollPage, bool_txt, hint_label, translate_switch

PAGE_NAME = "audio"

# So rung tieng cho chon trong o "Rung tieng se dung". Video nhieu hon the nay
# thi sua thang audio_track trong config.txt.
TRACK_CHOICES = 8


class AudioPage(ScrollPage):
    def __init__(self, parent=None):
        super().__init__("audioInterface", parent)
        frame, root = self.frame, self.root
        self._loading = False
        self._reload_pending = False

        self.title = TitleLabel(tr("audio_title"), frame)
        root.addWidget(self.title)

        # ---- Lam sach ----
        clean_card = CardWidget(frame)
        clean_layout = QVBoxLayout(clean_card)
        self.clean_label = StrongBodyLabel(tr("audio_clean_section"), clean_card)
        clean_layout.addWidget(self.clean_label)
        self.denoise_row = SwitchRow("audio_denoise", parent=clean_card)
        self.trim_row = SwitchRow("audio_trim", "audio_trim_hint", clean_card)
        clean_layout.addWidget(self.denoise_row)
        clean_layout.addWidget(self.trim_row)

        self.pivot = SegmentedWidget(clean_card)
        for name, key in presets.PRESET_LABELS.items():
            # itemClicked(bool) phat kem True: tham so dau tien phai nuot no, khong thi de len t.
            self.pivot.addItem(name, tr(key), lambda _=None, t=name: self._select_preset(t))
        clean_layout.addWidget(self.pivot)
        self.preset_hint = hint_label("audio_preset_hint", clean_card)
        clean_layout.addWidget(self.preset_hint)
        root.addWidget(clean_card)

        advanced_row = QHBoxLayout()
        self.advanced_label = StrongBodyLabel(tr("audio_advanced"), frame)
        self.advanced_switch = SwitchButton(frame)
        translate_switch(self.advanced_switch)
        self.advanced_switch.checkedChanged.connect(lambda shown: self.advanced_frame.setVisible(shown))
        advanced_row.addWidget(self.advanced_label)
        advanced_row.addWidget(self.advanced_switch)
        advanced_row.addStretch(1)
        root.addLayout(advanced_row)

        self.advanced_frame = QFrame(frame)
        advanced_layout = QVBoxLayout(self.advanced_frame)
        advanced_layout.setContentsMargins(0, 0, 0, 0)

        def float_spin(low, high, step):
            field = DoubleSpinBox()
            field.setRange(low, high)
            field.setSingleStep(step)
            return field

        def int_spin(low, high, step=1):
            field = SpinBox()
            field.setRange(low, high)
            field.setSingleStep(step)
            return field

        # key trong config.txt -> (nhan, o nhap)
        self.field = {
            "target_dbfs": ("audio_target_dbfs", float_spin(-40, 0, 0.5)),
            "silence_thresh_offset": ("audio_silence_offset", int_spin(1, 60)),
            "min_silence_len": ("audio_min_silence", int_spin(100, 5000, 50)),
            "keep_silence": ("audio_keep_silence", int_spin(0, 2000, 50)),
            "noise_sample_sec": ("audio_noise_sample", float_spin(0.2, 10.0, 0.1)),
            "bandpass_low": ("audio_bandpass_low", int_spin(20, 2000)),
            "bandpass_high": ("audio_bandpass_high", int_spin(2000, 16000)),
            "prop_decrease": ("audio_prop_decrease", float_spin(0.0, 1.0, 0.01)),
            "level_window_sec": ("audio_level_window", float_spin(0.0, 30.0, 0.5)),
            "transient_clamp_db": ("audio_transient", float_spin(0.0, 40.0, 1.0)),
            "sample_rate": ("audio_resample", int_spin(8000, 48000, 1000)),
        }
        self.rows = []
        for key, (label, input_widget) in self.field.items():
            h = SettingRow(label, input_widget, self.advanced_frame)
            advanced_layout.addWidget(h)
            self.rows.append(h)
            if key in presets.PRESET_FIELDS:
                input_widget.valueChanged.connect(self._mark_custom)
        self.advanced_frame.setVisible(False)
        root.addWidget(self.advanced_frame)

        # ---- Cat doan ----
        chunk_card = CardWidget(frame)
        chunk_layout = QVBoxLayout(chunk_card)
        self.chunk_label = StrongBodyLabel(tr("audio_chunk_section"), chunk_card)
        chunk_layout.addWidget(self.chunk_label)
        self.minutes_spin = int_spin(1, 60)
        self.search_edit = int_spin(0, 120)
        self.last_spin = int_spin(0, 600, 10)
        self.format_combo = ComboBox()
        self.format_combo.addItems(list(config.CHUNK_FORMATS))
        self.chunk_rows = [
            SettingRow("audio_chunk_minutes", self.minutes_spin, chunk_card),
            SettingRow("audio_chunk_search", self.search_edit, chunk_card),
            SettingRow("audio_chunk_last_min", self.last_spin, chunk_card),
            SettingRow("audio_chunk_format", self.format_combo, chunk_card),
        ]
        for h in self.chunk_rows:
            chunk_layout.addWidget(h)
        self.chunk_hint = hint_label("audio_chunk_hint", chunk_card)
        chunk_layout.addWidget(self.chunk_hint)
        root.addWidget(chunk_card)

        # ---- Video ----
        video_card = CardWidget(frame)
        video_layout = QVBoxLayout(video_card)
        self.video_label = StrongBodyLabel(tr("video_section"), video_card)
        video_layout.addWidget(self.video_label)
        self.video_hint = hint_label("video_section_hint", video_card)
        video_layout.addWidget(self.video_hint)

        self.accept_video_row = SwitchRow("video_accept", "video_accept_hint", video_card)
        self.track_combo = ComboBox()
        self.track_combo.setMinimumWidth(240)
        self.extract_format_combo = ComboBox()
        self.extract_format_combo.addItems(list(config.CHUNK_FORMATS))
        self.track_row = SettingRow("video_track", self.track_combo, video_card)
        self.track_hint = hint_label("video_track_hint", video_card)
        self.extract_first_row = SwitchRow("video_extract_first", "video_extract_first_hint", video_card)
        self.extract_format_row = SettingRow("video_extract_format", self.extract_format_combo, video_card)
        self.save_extracted_row = SwitchRow("video_save_extracted", "video_save_extracted_hint", video_card)
        self.skip_silent_row = SwitchRow("video_skip_silent", "video_skip_silent_hint", video_card)
        self.video_rows = [self.accept_video_row, self.track_row, self.extract_first_row,
                           self.extract_format_row, self.save_extracted_row, self.skip_silent_row]
        video_layout.addWidget(self.accept_video_row)
        video_layout.addWidget(self.track_row)
        video_layout.addWidget(self.track_hint)
        for h in (self.extract_first_row, self.extract_format_row, self.save_extracted_row, self.skip_silent_row):
            video_layout.addWidget(h)
        # Tat nhan file video thi cac o con lai khong con y nghia.
        self.accept_video_row.switch.checkedChanged.connect(self._toggle_video)
        root.addWidget(video_card)

        root.addStretch(1)
        self.btn_save = PrimaryPushButton(FluentIcon.SAVE, tr("common_save"), frame)
        self.btn_save.clicked.connect(self._save)
        root.addWidget(self.btn_save)

        translator.retranslate.connect(self._retranslate)
        events.config_changed.connect(self._on_config_changed)
        self._fill_track_combo()
        self._load_data()

    def _on_config_changed(self, source: str):
        """Trang dang an thi de danh, mo ra moi nap lai (xem showEvent)."""
        if source == PAGE_NAME:
            return
        if self.isVisible():
            self._load_data()
        else:
            self._reload_pending = True

    def showEvent(self, e):
        super().showEvent(e)
        if self._reload_pending:
            self._reload_pending = False
            self._load_data()

    # ------------------------------------------------------------ video

    def _fill_track_combo(self):
        """Tu dong + rang tieng thu 1..TRACK_CHOICES. Rang duoc danh so tu 0 trong config,
        nhung hien ra tu 1 cho de hieu."""
        value = self._track_value()
        self.track_combo.blockSignals(True)
        self.track_combo.clear()
        self.track_combo.addItem(tr("video_track_auto"), userData=config.AUTO_TRACK)
        for i in range(TRACK_CHOICES):
            self.track_combo.addItem(tr("video_track_n", i + 1), userData=str(i))
        self._set_track(value)
        self.track_combo.blockSignals(False)

    def _track_value(self) -> str:
        return self.track_combo.currentData() or config.AUTO_TRACK

    def _set_track(self, value: str):
        for i in range(self.track_combo.count()):
            if self.track_combo.itemData(i) == value:
                self.track_combo.setCurrentIndex(i)
                return
        self.track_combo.setCurrentIndex(0)

    def _toggle_video(self, enabled: bool):
        for h in self.video_rows[1:]:
            h.setEnabled(enabled)
        self.track_hint.setEnabled(enabled)

    def _current_preset_values(self) -> dict:
        return {k: self.field[k][1].value() for k in presets.PRESET_FIELDS}

    def _mark_custom(self, *_):
        if not self._loading:
            self.pivot.setCurrentItem(presets.detect_preset(self._current_preset_values()))

    def _select_preset(self, name: str):
        self.pivot.setCurrentItem(name)
        if name == "custom":
            return
        self._loading = True
        for k, v in presets.PRESETS[name].items():
            self.field[k][1].setValue(v)
        self._loading = False

    def _load_data(self):
        try:
            cfg = config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("audio_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return

        self._loading = True
        self.denoise_row.switch.setChecked(cfg.denoise)
        self.trim_row.switch.setChecked(cfg.silence_trimming)
        value = dict(presets.values_from_config(cfg), sample_rate=cfg.sample_rate)
        for k, v in value.items():
            self.field[k][1].setValue(v)
        self.minutes_spin.setValue(max(1, round(cfg.chunk_minutes)))
        self.search_edit.setValue(int(cfg.chunk_search_seconds))
        self.last_spin.setValue(int(cfg.min_last_chunk_seconds))
        self.format_combo.setCurrentText(cfg.chunk_format)

        self.accept_video_row.switch.setChecked(cfg.accept_video)
        self._set_track(cfg.video_audio_track)
        self.extract_first_row.switch.setChecked(cfg.video_extract_first)
        self.extract_format_combo.setCurrentText(cfg.video_extract_format)
        self.save_extracted_row.switch.setChecked(cfg.video_save_extracted)
        self.skip_silent_row.switch.setChecked(cfg.video_skip_silent)
        self._toggle_video(cfg.accept_video)
        self._loading = False

        self.pivot.setCurrentItem(presets.detect_preset(self._current_preset_values()))

    def _save(self):
        changes = {
            ("AUDIO", "denoise"): bool_txt(self.denoise_row.switch.isChecked()),
            ("AUDIO", "trim_silence"): bool_txt(self.trim_row.switch.isChecked()),
            ("CHUNKING", "chunk_minutes"): self.minutes_spin.value(),
            ("CHUNKING", "search_seconds"): self.search_edit.value(),
            ("CHUNKING", "min_last_chunk_seconds"): self.last_spin.value(),
            ("CHUNKING", "format"): self.format_combo.currentText(),
            ("VIDEO", "accept_video"): bool_txt(self.accept_video_row.switch.isChecked()),
            ("VIDEO", "audio_track"): self._track_value(),
            ("VIDEO", "extract_first"): bool_txt(self.extract_first_row.switch.isChecked()),
            ("VIDEO", "extract_format"): self.extract_format_combo.currentText(),
            ("VIDEO", "save_extracted"): bool_txt(self.save_extracted_row.switch.isChecked()),
            ("VIDEO", "skip_silent"): bool_txt(self.skip_silent_row.switch.isChecked()),
        }
        for k, (_, input_widget) in self.field.items():
            v = input_widget.value()
            changes[("AUDIO", k)] = round(v, 3) if isinstance(v, float) else v
        try:
            cio.set_values(changes, CONFIG_PATH)
            config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("audio_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        InfoBar.success(tr("audio_title"), tr("common_saved"), parent=self,
                        position=InfoBarPosition.TOP)

    def _retranslate(self, _lang):
        self.title.setText(tr("audio_title"))
        self.clean_label.setText(tr("audio_clean_section"))
        for name, key in presets.PRESET_LABELS.items():
            self.pivot.setItemText(name, tr(key))
        self.preset_hint.setText(tr("audio_preset_hint"))
        self.advanced_label.setText(tr("audio_advanced"))
        translate_switch(self.advanced_switch)
        self.chunk_label.setText(tr("audio_chunk_section"))
        self.chunk_hint.setText(tr("audio_chunk_hint"))
        self.video_label.setText(tr("video_section"))
        self.video_hint.setText(tr("video_section_hint"))
        self.track_hint.setText(tr("video_track_hint"))
        self._fill_track_combo()
        self.btn_save.setText(tr("common_save"))
        for h in (self.denoise_row, self.trim_row, *self.rows, *self.chunk_rows,
                  *self.video_rows):
            h.retranslate()
