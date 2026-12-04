from __future__ import annotations

import dataclasses
import os
import subprocess

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, CardWidget, DoubleSpinBox, EditableComboBox, FluentIcon, HyperlinkButton,
    IndeterminateProgressRing, InfoBar, InfoBarPosition, LineEdit, MessageBox, PasswordLineEdit,
    PlainTextEdit, PrimaryPushButton, PushButton, SegmentedWidget, SpinBox, StrongBodyLabel, TitleLabel,
)

import config
import config_io as cio
import model_ui
import speaker
import diarization
from i18n import translator, tr
from threads import CheckDiarizationThread
from paths import APP_DIR, CONFIG_PATH, INSTALL_SCRIPT, to_abs_path
from events import events
from widgets import (
    ERROR_COLOR, SUCCESS_COLOR, SettingRow, ComboRow, PathRow, SwitchRow, GroupCard, ScrollPage, bool_txt, hint_label,
    open_with_windows,
)

PAGE_NAME = "speakers"
_MODES = model_ui.DIARIZATION_MODES
_MODE_DESCRIPTIONS = {config.METHOD_PYANNOTE: "nn_mode_pyannote_desc", config.METHOD_GEMINI: "nn_mode_gemini_desc",
                      config.METHOD_HYBRID: "nn_mode_hybrid_desc"}
_MODEL_PYANNOTE = ["pyannote/speaker-diarization-community-1", "pyannote/speaker-diarization-3.1"]
# Ten thanh phan trong diarization.native_status -> khoa dich.
_NATIVE_PART_KEYS = {"module": "nn_env_native_module", "onnxruntime": "nn_env_native_ort",
                     "segmentation": "nn_env_native_seg", "embedding": "nn_env_native_emb"}


def _float_spin(low, high, step, decimals=1):
    field = DoubleSpinBox()
    field.setRange(low, high)
    field.setSingleStep(step)
    field.setDecimals(decimals)
    return field


def _int_spin(low, high, step=1):
    field = SpinBox()
    field.setRange(low, high)
    field.setSingleStep(step)
    return field


class SpeakerPage(ScrollPage):
    open_page_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("speakersInterface", parent)
        frame, root = self.frame, self.root
        self.check_thread: CheckDiarizationThread | None = None
        self._cfg = config.Config()
        self._method = config.METHOD_PYANNOTE
        self._cards: list[GroupCard] = []
        self._model_update_pending = False
        self._reload_pending = False
        self._checking_native = False     # bo may cua lan Kiem tra dang chay (doi combo giua chung khong anh huong)

        self.title = TitleLabel(tr("nn_title"), frame)
        root.addWidget(self.title)

        # ---- A. Bat + cach nhan dien ----
        card = self._card("nn_section_mode")
        self.enable_row = card.add(SwitchRow("nn_enable", "nn_enable_hint", card))
        self.method_selector = SegmentedWidget(card)
        for name, key in _MODES:
            # itemClicked(bool) phat kem True: tham so dau tien phai nuot no, khong thi de len t.
            self.method_selector.addItem(name, tr(key), lambda _=None, t=name: self._select_method(t))
        card.box.addWidget(self.method_selector)
        self.method_description = hint_label("", card)
        card.box.addWidget(self.method_description)
        # Model chon o trang Google AI Studio quyet dinh cach nao dung duoc; cach khong hop thi khoa.
        model_row = QHBoxLayout()
        self.model_label = CaptionLabel("", card)
        self.model_label.setWordWrap(True)
        self.btn_change_model = PushButton(FluentIcon.ROBOT, tr("nn_btn_change_model"), card)
        self.btn_change_model.clicked.connect(lambda: self.open_page_requested.emit("google"))
        model_row.addWidget(self.model_label, 1)
        model_row.addWidget(self.btn_change_model)
        card.box.addLayout(model_row)
        self.method_lock_label = CaptionLabel("", card)
        self.method_lock_label.setWordWrap(True)
        self.method_lock_label.setTextColor("#8a8a8a", "#8a8a8a")
        card.box.addWidget(self.method_lock_label)
        self.requirement_label = CaptionLabel("", card)
        self.requirement_label.setWordWrap(True)
        card.box.addWidget(self.requirement_label)

        # ---- B. Bo may nhan dien: native (guzz_native + ONNX) hoac pyannote (runtime torch) ----
        self.env_card = card = self._card("nn_section_env")
        self.engine_row = card.add(ComboRow("nn_engine", [(config.ENGINE_NATIVE, "nn_engine_native"),
                                                          (config.ENGINE_PYANNOTE, "nn_engine_pyannote")],
                                            card, width=380))
        self.engine_row.changed.connect(self._on_engine_changed)
        self.engine_hint = hint_label("nn_engine_hint", card)
        card.box.addWidget(self.engine_hint)
        # Huong dan lan dau, doi theo bo may dang chon (xem _apply_engine).
        self.setup_hint = hint_label("", card)
        card.box.addWidget(self.setup_hint)
        card.box.addSpacing(4)
        self.env_label = CaptionLabel("", card)
        self.env_label.setWordWrap(True)
        card.box.addWidget(self.env_label)
        buttons_row = QHBoxLayout()
        self.btn_check = PushButton(FluentIcon.SEARCH, tr("nn_btn_check"), card)
        self.btn_install = PushButton(FluentIcon.DOWNLOAD, tr("nn_btn_install"), card)
        self.btn_open_models = PushButton(FluentIcon.FOLDER, tr("nn_btn_open_models"), card)
        self.spinner = IndeterminateProgressRing(card)
        self.spinner.setFixedSize(18, 18)
        self.spinner.setStrokeWidth(2)
        self.spinner.hide()
        self.btn_check.clicked.connect(self._check)
        self.btn_install.clicked.connect(self._install_runtime)
        self.btn_open_models.clicked.connect(self._open_model_folder)
        for w in (self.btn_check, self.btn_install, self.btn_open_models, self.spinner):
            buttons_row.addWidget(w)
        buttons_row.addStretch(1)
        card.box.addLayout(buttons_row)
        self.check_label = CaptionLabel("", card)
        self.check_label.setWordWrap(True)
        card.box.addWidget(self.check_label)

        # Token Hugging Face: chi engine pyannote can, gom vao mot khung de an/hien mot lan.
        self.token_box = token_box = QWidget(card)
        token_layout = QVBoxLayout(token_box)
        token_layout.setContentsMargins(0, 8, 0, 0)
        token_layout.setSpacing(4)
        self.token_label = StrongBodyLabel(tr("nn_token_section"), token_box)
        token_layout.addWidget(self.token_label)
        self.token_hint = hint_label("nn_token_hint", token_box, diarization.token_file_path())
        token_layout.addWidget(self.token_hint)
        token_row = QHBoxLayout()
        self.token_edit = PasswordLineEdit(token_box)
        self.token_edit.setPlaceholderText(tr("nn_token_placeholder"))
        self.btn_save_token = PrimaryPushButton(FluentIcon.SAVE, tr("nn_btn_save_token"), token_box)
        self.btn_delete_token = PushButton(FluentIcon.DELETE, tr("nn_btn_delete_token"), token_box)
        self.btn_save_token.clicked.connect(self._save_token)
        self.btn_delete_token.clicked.connect(self._delete_token)
        token_row.addWidget(self.token_edit, 1)
        token_row.addWidget(self.btn_save_token)
        token_row.addWidget(self.btn_delete_token)
        token_layout.addLayout(token_row)
        link_row = QHBoxLayout()
        self.token_status_label = CaptionLabel("", token_box)
        self.terms_link = HyperlinkButton("https://huggingface.co/" + _MODEL_PYANNOTE[0],
                                          tr("nn_link_accept_terms"), token_box)
        self.link_token = HyperlinkButton("https://huggingface.co/settings/tokens", tr("nn_link_create_token"),
                                          token_box)
        link_row.addWidget(self.token_status_label, 1)
        link_row.addWidget(self.terms_link)
        link_row.addWidget(self.link_token)
        token_layout.addLayout(link_row)
        card.box.addWidget(token_box)

        card.box.addSpacing(8)
        self.pyannote_model_combo = EditableComboBox()
        self.pyannote_model_combo.addItems(_MODEL_PYANNOTE)
        self.pyannote_model_combo.setMinimumWidth(360)
        self.pyannote_model_combo.currentTextChanged.connect(self._on_pyannote_model_changed)
        self.num_speakers_spin = _int_spin(0, 20)
        self.min_speakers_spin = _int_spin(0, 20)
        self.max_speakers_spin = _int_spin(0, 20)
        self.timeout_spin = _int_spin(1, 600, 5)
        self.python_row = PathRow("nn_python", card, "python.exe (python.exe)", "nn_auto")
        self.model_dir_row = PathRow("nn_model_dir", card, "thu_muc", "nn_auto")
        self.pyannote_model_row = SettingRow("nn_pyannote_model", self.pyannote_model_combo, card)
        card.add(self.python_row, self.pyannote_model_row, self.model_dir_row)
        self.offline_row = card.add(SwitchRow("nn_offline", "nn_offline_hint", card))
        # Nguong gop giong: chi engine native dung.
        self.threshold_spin = _float_spin(0.30, 1.50, 0.01, 2)
        self.threshold_spin.setValue(config.DEFAULT_CLUSTER_THRESHOLD)
        self.threshold_row = card.add(SettingRow("nn_cluster_threshold", self.threshold_spin, card))
        self.threshold_hint = hint_label("nn_cluster_threshold_hint", card, f"{config.DEFAULT_CLUSTER_THRESHOLD:g}")
        card.box.addWidget(self.threshold_hint)
        self._pyannote_only = (self.token_box, self.python_row, self.pyannote_model_row, self.model_dir_row,
                               self.offline_row)
        self._native_only = (self.threshold_row, self.threshold_hint)
        self.device_row = card.add(ComboRow("nn_device", [("auto", "nn_device_auto"), ("cuda", "nn_device_cuda"),
                                                          ("cpu", "nn_device_cpu")], card))
        self.num_speakers_row = card.add(SettingRow("nn_num_speakers", self.num_speakers_spin, card))
        self.min_speakers_row = card.add(SettingRow("nn_min_speakers", self.min_speakers_spin, card))
        self.max_speakers_row = card.add(SettingRow("nn_max_speakers", self.max_speakers_spin, card))
        self.source_row = card.add(ComboRow("nn_run_on", [(config.SOURCE_CLEAN, "nn_run_on_clean"),
                                                          (config.SOURCE_ORIGINAL, "nn_run_on_original")], card))
        card.add(SettingRow("nn_timeout", self.timeout_spin, card))
        self.num_speakers_spin.valueChanged.connect(self._update_num_speakers)
        self.python_row.edited.connect(lambda _: self._update_status())
        self.model_dir_row.edited.connect(lambda _: self._update_status())

        # ---- C. Lam muot ----
        self.smooth_card = card = self._card("nn_section_smooth")
        self.smooth_row = card.add(SwitchRow("nn_smooth", "nn_smooth_hint", card))
        self.sandwich_max_spin = _float_spin(0, 30, 0.5)
        self.sandwich_gap_spin = _float_spin(0, 10, 0.1)
        self.density_window_spin = _int_spin(0, 600, 5)
        self.density_min_spin = _int_spin(0, 300)
        self.merge_gap_spin = _float_spin(0, 30, 0.5)
        self.smooth_rows = [
            SettingRow("nn_sandwich_max", self.sandwich_max_spin, card),
            SettingRow("nn_sandwich_gap", self.sandwich_gap_spin, card),
            SettingRow("nn_density_window", self.density_window_spin, card),
            SettingRow("nn_density_min", self.density_min_spin, card),
        ]
        card.add(*self.smooth_rows)
        self.merge_gap_row = card.add(SettingRow("nn_merge_turns", self.merge_gap_spin, card))
        self.smooth_row.switch.checkedChanged.connect(
            lambda v: [h.setEnabled(v) for h in self.smooth_rows])

        # ---- D. Ten nguoi noi ----
        self.names_card = card = self._card("nn_section_names")
        self.name_main_row = card.add(SwitchRow("nn_name_main", "nn_name_main_hint", card))
        self.main_label_edit = LineEdit()
        self.other_label_edit = LineEdit()
        self.generic_label_edit = LineEdit()
        self.main_label_row = card.add(SettingRow("nn_main_label", self.main_label_edit, card))
        self.other_label_row = card.add(SettingRow("nn_other_label", self.other_label_edit, card))
        self.generic_label_row = card.add(SettingRow("nn_generic_label", self.generic_label_edit, card))
        self.names_preview = hint_label("", card)
        card.box.addWidget(self.names_preview)
        for field in (self.main_label_edit, self.other_label_edit, self.generic_label_edit):
            field.setMinimumWidth(260)
            field.textChanged.connect(self._update_preview)
        self.name_main_row.switch.checkedChanged.connect(self._update_preview)

        # ---- E. Gui cho Google + dinh dang ----
        self.request_card = card = self._card("nn_section_output")
        self.map_delivery_row = card.add(ComboRow("nn_send_map", [(config.DELIVERY_FILE, "nn_send_map_file"),
                                                                  (config.DELIVERY_TEXT, "nn_send_map_inline")],
                                                  card, width=300))
        self.timestamps_row = card.add(SwitchRow("nn_timestamps", "nn_timestamps_hint", card))
        self.template_edit = LineEdit()
        self.template_edit.setMinimumWidth(320)
        self.template_edit.textChanged.connect(self._update_preview)
        self.timestamps_row.switch.checkedChanged.connect(self._update_preview)
        self.template_row = card.add(SettingRow("nn_paragraph_template", self.template_edit, card))
        self.template_preview = hint_label("", card)
        card.box.addWidget(self.template_preview)
        self.para_max_spin = _int_spin(0, 600, 10)
        self.para_gap_spin = _float_spin(0, 60, 0.5)
        self.para_max_row = card.add(SettingRow("nn_para_max", self.para_max_spin, card))
        self.para_gap_row = card.add(SettingRow("nn_para_gap", self.para_gap_spin, card))
        self.review_row = card.add(SwitchRow("nn_review_marks", "nn_review_marks_hint", card))
        self.constraint_hint = hint_label("nn_transcribe_limits", card)
        card.box.addWidget(self.constraint_hint)

        # ---- F. Prompt ----
        self.prompt_card = card = CardWidget(frame)
        box = QVBoxLayout(card)
        row = QHBoxLayout()
        self.prompt_label = StrongBodyLabel(tr("nn_prompt_section"), card)
        self.btn_reload_prompt = PushButton(FluentIcon.RETURN, tr("common_restore_default"), card)
        self.btn_reload_prompt.clicked.connect(self._reload_prompt)
        row.addWidget(self.prompt_label, 1)
        row.addWidget(self.btn_reload_prompt)
        box.addLayout(row)
        self.prompt_hint = hint_label("nn_prompt_hint", card)
        box.addWidget(self.prompt_hint)
        self.prompt_edit = PlainTextEdit(card)
        self.prompt_edit.setMinimumHeight(220)
        box.addWidget(self.prompt_edit)
        root.addWidget(card)

        root.addStretch(1)
        self.btn_save = PrimaryPushButton(FluentIcon.SAVE, tr("common_save"), frame)
        self.btn_save.clicked.connect(self._save)
        root.addWidget(self.btn_save)

        translator.retranslate.connect(self._retranslate)
        events.config_changed.connect(self._on_config_changed)
        events.quota_changed.connect(self._on_quota_changed)
        self._apply_engine()
        self._load_data()

    def _card(self, title_key, hint_key=None) -> GroupCard:
        card = GroupCard(title_key, hint_key, self.frame)
        self.root.addWidget(card)
        self._cards.append(card)
        return card

    def _on_config_changed(self, source: str):
        if source == PAGE_NAME:
            return
        if self.isVisible():
            self._load_data()
        else:
            self._reload_pending = True

    def _on_quota_changed(self):
        """Doi trang thai khoa model: dang an thi de danh, mo trang ra moi cap nhat."""
        if self.isVisible():
            self._update_model()
        else:
            self._model_update_pending = True

    def showEvent(self, e):
        super().showEvent(e)
        # _load_data goi ca _update_model lan _update_status.
        if self._reload_pending:
            self._reload_pending = self._model_update_pending = False
            self._load_data()
            return
        if self._model_update_pending:
            self._model_update_pending = False
            self._update_model()
        self._update_status()

    # ------------------------------------------------------------ nap / luu

    def _load_data(self):
        try:
            cfg = config.load_config(CONFIG_PATH)
            raw_python = cio.get_value("SPEAKERS", "python_path", CONFIG_PATH) or ""
            raw_model_dir = cio.get_value("SPEAKERS", "model_dir", CONFIG_PATH) or ""
        except Exception as e:
            InfoBar.error(tr("nn_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self._cfg = cfg
        self.engine_row.select(cfg.diarization_engine)
        self.threshold_spin.setValue(cfg.diarization_cluster_threshold)
        self._apply_engine()
        self.enable_row.switch.setChecked(cfg.diarization_enabled)
        self._update_model()
        method = config.closest_alternative_method(cfg.model, cfg.diarization_method)
        self._select_method(method)
        self._method_warning = (tr("nn_mode_forced", model_ui.mode_name(cfg.diarization_method), cfg.model,
                                   model_ui.mode_name(method))
                                if method != cfg.diarization_method else "")
        self._update_status()
        self.python_row.setText("" if raw_python.lower() == "auto" else raw_python)
        self.model_dir_row.setText("" if raw_model_dir.lower() == "auto" else raw_model_dir)
        self.pyannote_model_combo.setCurrentText(cfg.diarization_model)
        self.offline_row.switch.setChecked(cfg.diarization_offline)
        self.device_row.select(cfg.diarization_device)
        self.num_speakers_spin.setValue(cfg.diarization_num_speakers)
        self.min_speakers_spin.setValue(cfg.diarization_min_speakers)
        self.max_speakers_spin.setValue(cfg.diarization_max_speakers)
        self.source_row.select(cfg.diarization_source)
        self.timeout_spin.setValue(max(1, cfg.diarization_timeout_sec // 60))
        self.smooth_row.switch.setChecked(cfg.diarization_smooth)
        for h in self.smooth_rows:
            h.setEnabled(cfg.diarization_smooth)
        self.sandwich_max_spin.setValue(cfg.diarization_sandwich_max_sec)
        self.sandwich_gap_spin.setValue(cfg.diarization_sandwich_gap_sec)
        self.density_window_spin.setValue(int(cfg.diarization_density_window_sec))
        self.density_min_spin.setValue(int(cfg.diarization_density_min_sec))
        self.merge_gap_spin.setValue(cfg.diarization_merge_gap_sec)
        self.name_main_row.switch.setChecked(cfg.diarization_label_main)
        self.main_label_edit.setText(cfg.diarization_main_label)
        self.other_label_edit.setText(cfg.diarization_other_label)
        self.generic_label_edit.setText(cfg.diarization_generic_label)
        self.map_delivery_row.select(cfg.diarization_map_delivery)
        self.timestamps_row.switch.setChecked(cfg.diarization_timestamps)
        self.template_edit.setText(cfg.diarization_paragraph_template)
        self.para_max_spin.setValue(int(cfg.diarization_max_paragraph_sec))
        self.para_gap_spin.setValue(cfg.diarization_paragraph_gap_sec)
        self.review_row.switch.setChecked(cfg.diarization_mark_review)
        try:
            self.prompt_edit.setPlainText(cfg.read_diarization_prompt())
        except OSError:
            self.prompt_edit.setPlainText("")
        self._update_num_speakers()
        self._update_preview()
        self._update_status()

    def _config_on_screen(self) -> config.Config:
        return dataclasses.replace(
            self._cfg,
            diarization_enabled=self.enable_row.switch.isChecked(),
            diarization_method=self._method,
            diarization_engine=self._engine(),
            diarization_cluster_threshold=round(self.threshold_spin.value(), 2),
            diarization_python=self.python_row.text() or "auto",
            diarization_model=self.pyannote_model_combo.currentText().strip() or config.Config.diarization_model,
            diarization_model_dir=self.model_dir_row.text() or "auto",
            diarization_offline=self.offline_row.switch.isChecked(),
            diarization_device=self.device_row.value(),
            diarization_num_speakers=self.num_speakers_spin.value(),
            diarization_min_speakers=self.min_speakers_spin.value(),
            diarization_max_speakers=self.max_speakers_spin.value(),
            diarization_source=self.source_row.value(),
            diarization_timeout_sec=self.timeout_spin.value() * 60,
            diarization_smooth=self.smooth_row.switch.isChecked(),
            diarization_sandwich_max_sec=round(self.sandwich_max_spin.value(), 2),
            diarization_sandwich_gap_sec=round(self.sandwich_gap_spin.value(), 2),
            diarization_density_window_sec=float(self.density_window_spin.value()),
            diarization_density_min_sec=float(self.density_min_spin.value()),
            diarization_merge_gap_sec=round(self.merge_gap_spin.value(), 2),
            diarization_label_main=self.name_main_row.switch.isChecked(),
            diarization_main_label=self.main_label_edit.text().strip() or config.Config.diarization_main_label,
            diarization_other_label=self.other_label_edit.text().strip() or config.Config.diarization_other_label,
            diarization_generic_label=self.generic_label_edit.text().strip() or config.Config.diarization_generic_label,
            diarization_map_delivery=self.map_delivery_row.value(),
            diarization_timestamps=self.timestamps_row.switch.isChecked(),
            diarization_paragraph_template=(self.template_edit.text().strip()
                                            or config.Config.diarization_paragraph_template),
            diarization_max_paragraph_sec=float(self.para_max_spin.value()),
            diarization_paragraph_gap_sec=round(self.para_gap_spin.value(), 2),
            diarization_mark_review=self.review_row.switch.isChecked(),
        )

    def _save(self):
        cfg = self._config_on_screen()
        try:
            config.validate_config(cfg)
        except ValueError as e:
            InfoBar.error(tr("nn_title"), str(e), parent=self, position=InfoBarPosition.TOP, duration=8000)
            return
        err = config.constraint_error(dataclasses.replace(cfg, diarization_enabled=True))
        if err:
            InfoBar.error(tr("nn_title"), err, parent=self, position=InfoBarPosition.TOP, duration=10000)
            return

        def fmt(x):
            return f"{x:g}"

        try:
            cio.set_values({
                ("SPEAKERS", "enabled"): bool_txt(cfg.diarization_enabled),
                ("SPEAKERS", "method"): cfg.diarization_method,
                ("SPEAKERS", "engine"): cfg.diarization_engine,
                ("SPEAKERS", "cluster_threshold"): fmt(cfg.diarization_cluster_threshold),
                ("SPEAKERS", "python_path"): cfg.diarization_python,
                ("SPEAKERS", "pyannote_model"): cfg.diarization_model,
                ("SPEAKERS", "model_dir"): cfg.diarization_model_dir,
                ("SPEAKERS", "offline"): bool_txt(cfg.diarization_offline),
                ("SPEAKERS", "device"): cfg.diarization_device,
                ("SPEAKERS", "num_speakers"): cfg.diarization_num_speakers,
                ("SPEAKERS", "min_speakers"): cfg.diarization_min_speakers,
                ("SPEAKERS", "max_speakers"): cfg.diarization_max_speakers,
                ("SPEAKERS", "run_on"): cfg.diarization_source,
                ("SPEAKERS", "timeout_minutes"): cfg.diarization_timeout_sec // 60,
                ("SPEAKERS", "smooth"): bool_txt(cfg.diarization_smooth),
                ("SPEAKERS", "sandwich_max_sec"): fmt(cfg.diarization_sandwich_max_sec),
                ("SPEAKERS", "sandwich_gap_sec"): fmt(cfg.diarization_sandwich_gap_sec),
                ("SPEAKERS", "density_window_sec"): fmt(cfg.diarization_density_window_sec),
                ("SPEAKERS", "density_min_sec"): fmt(cfg.diarization_density_min_sec),
                ("SPEAKERS", "merge_gap_sec"): fmt(cfg.diarization_merge_gap_sec),
                ("SPEAKERS", "label_main_speaker"): bool_txt(cfg.diarization_label_main),
                ("SPEAKERS", "main_label"): cfg.diarization_main_label,
                ("SPEAKERS", "other_label"): cfg.diarization_other_label,
                ("SPEAKERS", "generic_label"): cfg.diarization_generic_label,
                ("SPEAKERS", "map_delivery"): cfg.diarization_map_delivery,
                ("SPEAKERS", "timestamps"): bool_txt(cfg.diarization_timestamps),
                ("SPEAKERS", "paragraph_template"): cfg.diarization_paragraph_template,
                ("SPEAKERS", "max_paragraph_sec"): fmt(cfg.diarization_max_paragraph_sec),
                ("SPEAKERS", "paragraph_gap_sec"): fmt(cfg.diarization_paragraph_gap_sec),
                ("SPEAKERS", "mark_review"): bool_txt(cfg.diarization_mark_review),
            }, CONFIG_PATH)
            p = to_abs_path(cfg.diarization_prompt_file)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.prompt_edit.toPlainText().strip() + "\n")
            self._cfg = config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("nn_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._method_warning = ""
        self._update_status()
        InfoBar.success(tr("nn_title"), tr("common_saved"), parent=self, position=InfoBarPosition.TOP)

    # ------------------------------------------------------------ hien thi theo cach

    def _update_model(self):
        """Model dang chon (trang Google AI Studio) va khoa cac cach nhan dien khong hop voi no."""
        cfg = self._cfg
        chain = dataclasses.replace(
            cfg, diarization_enabled=True,
            diarization_method=config.closest_alternative_method(cfg.model, cfg.diarization_method)).model_chain()
        locked = model_ui.describe_lock(cfg.model)
        model_name = f"{cfg.model} — {locked}" if locked else cfg.model
        self.model_label.setText(tr("nn_current_model", model_name, model_ui.model_kind(cfg.model),
                                    ", ".join(chain[1:]) or tr("nn_no_fallback")))
        valid_methods = config.valid_diarization_methods(cfg.model)
        for name, key in _MODES:
            item = self.method_selector.widget(name)
            if item is not None:
                item.setEnabled(name in valid_methods)
                self.method_selector.setItemText(name, tr(key) + ("" if name in valid_methods else "  🔒"))
        locked_modes = [model_ui.mode_name(name) for name, _ in _MODES if name not in valid_methods]
        self.method_lock_label.setText(tr("nn_modes_locked", ", ".join(locked_modes),
                                          model_ui.constraint_hint(cfg.model)))

    def _select_method(self, method: str):
        if method not in _MODE_DESCRIPTIONS or not config.model_matches_method(self._cfg.model, method):
            # Muc bi khoa: tra lai lua chon cu tren thanh chon.
            self.method_selector.setCurrentItem(self._method)
            return
        self._method = method
        self._method_warning = ""
        self.method_selector.setCurrentItem(method)
        self.method_description.setText(tr(_MODE_DESCRIPTIONS[method]))
        requires_pyannote = method in (config.METHOD_PYANNOTE, config.METHOD_HYBRID)
        is_pyannote = method == config.METHOD_PYANNOTE
        self.env_card.setVisible(requires_pyannote)
        self.smooth_card.setVisible(requires_pyannote)
        self.merge_gap_row.setVisible(is_pyannote)
        self.map_delivery_row.setVisible(is_pyannote)
        self.prompt_card.setVisible(is_pyannote)
        self.para_max_row.setVisible(not is_pyannote)
        self.para_gap_row.setVisible(not is_pyannote)
        self.review_row.setVisible(method == config.METHOD_HYBRID)
        self.constraint_hint.setVisible(not is_pyannote)
        self._update_status()

    def _engine(self) -> str:
        return self.engine_row.value() or config.ENGINE_NATIVE

    def _is_native(self) -> bool:
        return self._engine() == config.ENGINE_NATIVE

    def _apply_engine(self):
        """Chi hien nhung gi bo may dang chon can (chua can bam Luu)."""
        native = self._is_native()
        for w in self._pyannote_only:
            w.setVisible(not native)
        for w in self._native_only:
            w.setVisible(native)
        self.setup_hint.setText(tr("nn_env_native_hint" if native else "nn_env_hint"))

    def _on_engine_changed(self, *_):
        self._apply_engine()
        # Ket qua kiem tra cu thuoc engine kia: xoa di cho khoi nham.
        if not (self.check_thread and self.check_thread.isRunning()):
            self.check_label.setText("")
        self._update_status()

    def _update_num_speakers(self, *_):
        exact = self.num_speakers_spin.value() > 0
        self.min_speakers_row.setEnabled(not exact)
        self.max_speakers_row.setEnabled(not exact)

    def _update_preview(self, *_):
        cfg = self._config_on_screen()
        turns = [speaker.SpeakerTurn(0, 50, "A"), speaker.SpeakerTurn(50, 55, "B"), speaker.SpeakerTurn(55, 60, "C")]
        name_map = speaker.build_name_map(turns, cfg, primary="A")
        self.names_preview.setText(tr("nn_names_preview", ", ".join(name_map.values())))
        try:
            example = speaker.format_paragraph(speaker.Paragraph(tr("nn_template_sample"), name_map["A"], 754.0),
                                               cfg.diarization_paragraph_template, cfg.diarization_timestamps, False)
            self.template_preview.setText(tr("nn_template_preview", example))
            self.template_preview.setTextColor("#8a8a8a", "#8a8a8a")
        except (KeyError, IndexError, ValueError):
            self.template_preview.setText(tr("nn_template_invalid"))
            self.template_preview.setTextColor(*ERROR_COLOR)

    def _on_pyannote_model_changed(self, model: str):
        self.terms_link.setUrl("https://huggingface.co/" + (model.strip() or _MODEL_PYANNOTE[0]))
        self._update_status()

    def _update_status(self):
        # Hien model se dung khi BAT nhan dien, ke ca luc cong tac dang tat.
        cfg = dataclasses.replace(self._config_on_screen(), diarization_enabled=True)
        token, source = diarization.token_source()
        if not token:
            self.token_status_label.setText(tr("nn_token_status_none"))
        elif source == diarization.token_file_path():
            self.token_status_label.setText(tr("nn_token_status_file"))
        else:
            self.token_status_label.setText(tr("nn_token_status_other", source))
        self.btn_delete_token.setEnabled(source == diarization.token_file_path())

        if diarization.is_native(cfg):
            lines = [("✔ " if ok else "✘ ") + tr(_NATIVE_PART_KEYS.get(name, name), path)
                     for name, ok, path in diarization.native_status(cfg)]
            ready = diarization.missing_python_error(cfg) is None
        else:
            python = cfg.diarization_python_path()
            has_python = os.path.isfile(python)
            has_model = diarization.is_model_downloaded(cfg)
            lines = [
                ("✔ " if has_python else "✘ ") + tr("nn_env_python", python),
                ("✔ " if token else "✘ ") + tr("nn_env_token"),
                ("✔ " if has_model else "• ") + tr("nn_env_model", cfg.hf_model_dir()),
            ]
            ready = bool(has_python and (token or has_model))
        self.env_label.setText("\n".join(lines))
        self.python_row.field.setPlaceholderText(tr("nn_auto_path", cfg.diarization_python_path()
                                                    if not self.python_row.text() else ""))
        self.model_dir_row.field.setPlaceholderText(tr("nn_auto_path", cfg.hf_model_dir()
                                                       if not self.model_dir_row.text() else ""))

        if getattr(self, "_method_warning", ""):
            self.requirement_label.setText(self._method_warning)
            self.requirement_label.setTextColor(*ERROR_COLOR)
        elif self._method == config.METHOD_GEMINI:
            self.requirement_label.setText(tr("nn_req_gemini", cfg.model))
            self.requirement_label.setTextColor(*SUCCESS_COLOR)
        else:
            self.requirement_label.setText(tr("nn_req_ready" if ready else "nn_req_missing", cfg.model))
            self.requirement_label.setTextColor(*(SUCCESS_COLOR if ready else ERROR_COLOR))

    # ------------------------------------------------------------ token, moi truong

    def _save_token(self):
        token = self.token_edit.text().strip()
        if not token:
            return
        try:
            diarization.save_token(token)
        except OSError as e:
            InfoBar.error(tr("nn_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self.token_edit.clear()
        self._update_status()
        InfoBar.success(tr("nn_title"), tr("nn_token_saved"), parent=self, position=InfoBarPosition.TOP)

    def _delete_token(self):
        diarization.save_token("")
        self._update_status()

    def _check(self):
        if self.check_thread and self.check_thread.isRunning():
            return
        cfg = self._config_on_screen()
        self._checking_native = diarization.is_native(cfg)
        # Token dang go tren man hinh (chua Luu) van dung de kiem tra (chi engine pyannote can token).
        new_token = self.token_edit.text().strip()
        if new_token and not self._checking_native:
            diarization.save_token(new_token)
            self.token_edit.clear()
        self.btn_check.setEnabled(False)
        self.spinner.show()
        self.check_label.setText(tr("nn_checking"))
        self.check_label.setTextColor("#8a8a8a", "#8a8a8a")
        self.check_thread = CheckDiarizationThread(cfg, self)
        self.check_thread.line.connect(lambda d: self.check_label.setText(d))
        self.check_thread.done.connect(self._on_check_done)
        self.check_thread.start()

    def _on_check_done(self, ok: bool, info: dict, message: list):
        self.btn_check.setEnabled(True)
        self.spinner.hide()
        self._update_status()
        if ok:
            if getattr(self, "_checking_native", False):
                details = tr("nn_check_ok_native", info.get("thiet_bi", "?"), info.get("gpu") or "CPU",
                             info.get("ort_version", "?"))
            else:
                details = tr("nn_check_ok", info.get("thiet_bi", "?"), info.get("gpu") or "CPU",
                             info.get("torch", "?"), info.get("pyannote", "?"))
            self.check_label.setText(details)
            self.check_label.setTextColor(*SUCCESS_COLOR)
            InfoBar.success(tr("nn_title"), tr("nn_check_ok_short"), parent=self, position=InfoBarPosition.TOP)
        else:
            details = "\n".join(message[-6:]) or tr("nn_check_fail")
            self.check_label.setText(details)
            self.check_label.setTextColor(*ERROR_COLOR)
            InfoBar.error(tr("nn_check_fail"), message[-1] if message else "", parent=self,
                          position=InfoBarPosition.TOP, duration=10000)

    def _install_runtime(self):
        native = self._is_native()
        if native:
            box = MessageBox(tr("nn_install_native_title"), tr("nn_install_native_body"), self.window())
        else:
            box = MessageBox(tr("nn_install_title"), tr("nn_install_body"), self.window())
        box.yesButton.setText(tr("nn_install_yes"))
        box.cancelButton.setText(tr("common_cancel"))
        if not box.exec():
            return
        if not os.path.isfile(INSTALL_SCRIPT):
            InfoBar.error(tr("nn_title"), INSTALL_SCRIPT, parent=self, position=InfoBarPosition.TOP)
            return
        # Cua so PowerShell rieng de nguoi dung thay tien do cai; app van dung duoc trong luc do.
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", INSTALL_SCRIPT,
             "-NativeOnly" if native else "-DiarizationOnly"],
            cwd=APP_DIR, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        InfoBar.info(tr("nn_title"), tr("nn_install_started"), parent=self, position=InfoBarPosition.TOP,
                     duration=10000)

    def _open_model_folder(self):
        if self._is_native():
            p = os.path.dirname(diarization.NATIVE_SEG_MODEL)
        else:
            p = self._config_on_screen().hf_model_dir()
        os.makedirs(p, exist_ok=True)
        open_with_windows(p)

    def _reload_prompt(self):
        try:
            with open(os.path.join(APP_DIR, config.DEFAULT_DIARIZATION_PROMPT), "r", encoding="utf-8") as f:
                self.prompt_edit.setPlainText(f.read().strip())
        except OSError as e:
            InfoBar.error(tr("nn_title"), str(e), parent=self, position=InfoBarPosition.TOP)

    # ------------------------------------------------------------ ngon ngu

    def _retranslate(self, _lang):
        self.title.setText(tr("nn_title"))
        for name, key in _MODES:
            self.method_selector.setItemText(name, tr(key))
        for card in self._cards:
            card.retranslate()
        self.btn_check.setText(tr("nn_btn_check"))
        self.btn_install.setText(tr("nn_btn_install"))
        self.btn_open_models.setText(tr("nn_btn_open_models"))
        self.btn_change_model.setText(tr("nn_btn_change_model"))
        self._update_model()
        self.engine_hint.setText(tr("nn_engine_hint"))
        self.threshold_hint.setText(tr("nn_cluster_threshold_hint", f"{config.DEFAULT_CLUSTER_THRESHOLD:g}"))
        self._apply_engine()
        self.token_label.setText(tr("nn_token_section"))
        self.token_hint.setText(tr("nn_token_hint", diarization.token_file_path()))
        self.token_edit.setPlaceholderText(tr("nn_token_placeholder"))
        self.btn_save_token.setText(tr("nn_btn_save_token"))
        self.btn_delete_token.setText(tr("nn_btn_delete_token"))
        self.terms_link.setText(tr("nn_link_accept_terms"))
        self.link_token.setText(tr("nn_link_create_token"))
        self.constraint_hint.setText(tr("nn_transcribe_limits"))
        self.prompt_label.setText(tr("nn_prompt_section"))
        self.prompt_hint.setText(tr("nn_prompt_hint"))
        self.btn_reload_prompt.setText(tr("common_restore_default"))
        self.btn_save.setText(tr("common_save"))
        self._select_method(self._method)
        self._update_preview()
