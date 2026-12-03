from __future__ import annotations

import dataclasses
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout
from qfluentwidgets import (
    TitleLabel, StrongBodyLabel, CaptionLabel, CardWidget, ComboBox, EditableComboBox,
    LineEdit, PasswordLineEdit, PlainTextEdit, SpinBox, PrimaryPushButton, PushButton,
    FluentIcon, InfoBar, InfoBarPosition, IndeterminateProgressRing, HyperlinkButton,
)

import config
import google_ai as ga
import model_ui
from paths import APP_DIR, CONFIG_PATH, to_abs_path
from i18n import tr, translator
import config_io as cio
from threads import CheckConnectionThread
from events import events
from widgets import ERROR_COLOR, SettingRow, SwitchRow, GroupCard, ScrollPage, bool_txt, hint_label

PAGE_NAME = "google"
SUGGESTED_MODELS = model_ui.SUGGESTED_MODELS


def _int_spin(low, high, step=1, width=None):
    field = SpinBox()
    field.setRange(low, high)
    field.setSingleStep(step)
    if width:
        field.setMinimumWidth(width)
    return field


class GoogleAIPage(ScrollPage):
    def __init__(self, parent=None):
        super().__init__("googleInterface", parent)
        frame, root = self.frame, self.root
        self.check_thread = None
        self._cfg = config.Config()
        self._models_from_key: list[str] = []
        self._refresh_pending = False
        self._reload_pending = False

        self.title = TitleLabel(tr("google_title"), frame)
        root.addWidget(self.title)

        # ---- API key ----
        key_card = CardWidget(frame)
        key_layout = QVBoxLayout(key_card)
        self.label_key = StrongBodyLabel(tr("google_key_section"), key_card)
        key_layout.addWidget(self.label_key)
        self.hint_key = hint_label("google_key_hint", key_card, ga.api_key_file_path())
        key_layout.addWidget(self.hint_key)

        key_row = QHBoxLayout()
        self.key_edit = PasswordLineEdit(key_card)
        self.key_edit.setPlaceholderText(tr("google_key_placeholder"))
        self.btn_save_key = PrimaryPushButton(FluentIcon.SAVE, tr("google_btn_save_key"), key_card)
        self.btn_delete_key = PushButton(FluentIcon.DELETE, tr("google_btn_delete_key"), key_card)
        self.btn_check = PushButton(FluentIcon.CONNECT, tr("google_btn_check"), key_card)
        self.btn_save_key.clicked.connect(self._save_key)
        self.btn_delete_key.clicked.connect(self._delete_key)
        self.btn_check.clicked.connect(self._check)
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.btn_save_key)
        key_row.addWidget(self.btn_delete_key)
        key_row.addWidget(self.btn_check)
        key_layout.addLayout(key_row)

        status_row = QHBoxLayout()
        self.spinner = IndeterminateProgressRing(key_card)
        self.spinner.setFixedSize(16, 16)
        self.spinner.setStrokeWidth(2)
        self.spinner.setVisible(False)
        self.key_status_label = CaptionLabel("", key_card)
        self.key_status_label.setWordWrap(True)
        self.link_key = HyperlinkButton("https://aistudio.google.com/apikey", tr("google_link_get_key"), key_card)
        status_row.addWidget(self.spinner)
        status_row.addWidget(self.key_status_label, 1)
        status_row.addWidget(self.link_key)
        key_layout.addLayout(status_row)
        root.addWidget(key_card)

        # ---- Model ----
        model_card = CardWidget(frame)
        model_layout = QVBoxLayout(model_card)
        self.model_label = StrongBodyLabel(tr("google_model_section"), model_card)
        model_layout.addWidget(self.model_label)
        self.model_combo = EditableComboBox()
        self.model_combo.setMinimumWidth(320)
        self.model_combo.currentTextChanged.connect(self._on_model_text_changed)
        self.mode_combo = ComboBox()
        self.mode_combo.addItems([tr("google_mode_smart"), tr("google_mode_verbatim")])
        self.languages_edit = LineEdit()
        self.languages_edit.setPlaceholderText("vi-VN, en-US")
        self.vocabulary_edit = LineEdit()
        self.vocabulary_edit.setPlaceholderText("Data Mining, decision tree, overfitting")
        self.model_row = SettingRow("google_model", self.model_combo, model_card)
        self.mode_row = SettingRow("google_mode", self.mode_combo, model_card)
        self.languages_row = SettingRow("google_language", self.languages_edit, model_card, stretch=True)
        self.vocabulary_row = SettingRow("google_vocabulary", self.vocabulary_edit, model_card, stretch=True)
        model_layout.addWidget(self.model_row)
        self.model_lock_label = CaptionLabel("", model_card)
        self.model_lock_label.setWordWrap(True)
        self.model_lock_label.setTextColor(*ERROR_COLOR)
        model_layout.addWidget(self.model_lock_label)
        for h in (self.mode_row, self.languages_row, self.vocabulary_row):
            model_layout.addWidget(h)
        self.model_hint = hint_label("google_model_hint", model_card)
        model_layout.addWidget(self.model_hint)
        self.constraint_hint = CaptionLabel("", model_card)
        self.constraint_hint.setWordWrap(True)
        model_layout.addWidget(self.constraint_hint)
        root.addWidget(model_card)

        # ---- Tu doi model ----
        self.fallback_card = card = GroupCard("google_fallback_section", "google_fallback_hint", frame)
        root.addWidget(card)
        self.auto_switch_row = card.add(SwitchRow("google_fallback_enable", parent=card))
        self.fallback_edit = LineEdit()
        self.fallback_edit.setPlaceholderText(", ".join(config.DEFAULT_FALLBACK_MODELS))
        # Cho go xong hang moi dung lai chuoi model: moi lan dung lai la mot luot hoi
        # trang thai khoa cua tung model, go tung chu ma tinh lai thi phi.
        self._chain_timer = QTimer(self)
        self._chain_timer.setSingleShot(True)
        self._chain_timer.setInterval(300)
        self._chain_timer.timeout.connect(self._update_chain)
        self.fallback_edit.textChanged.connect(lambda _: self._chain_timer.start())
        self.fallback_row = card.add(SettingRow("google_fallback_models", self.fallback_edit, card, stretch=True))
        self.chain_label = hint_label("", card)
        card.box.addWidget(self.chain_label)
        self.retries_spin = _int_spin(1, 10)
        self.overload_lock_spin = _int_spin(0, 1440, 5)
        self.switch_wait_spin = _int_spin(0, 3600, 10)
        self.max_wait_spin = _int_spin(0, 1440, 5)
        self.retries_row = card.add(SettingRow("google_fallback_retries", self.retries_spin, card))
        self.overload_lock_row = card.add(SettingRow("google_fallback_overload_lock", self.overload_lock_spin, card))
        self.return_row = card.add(SwitchRow("google_fallback_return", "google_fallback_return_hint", card))
        self.switch_wait_row = card.add(SettingRow("google_fallback_wait_switch", self.switch_wait_spin, card))
        self.max_wait_row = card.add(SettingRow("google_fallback_max_wait", self.max_wait_spin, card))
        self.proactive_row = card.add(SwitchRow("google_fallback_proactive", parent=card))
        self.auto_switch_row.switch.checkedChanged.connect(self._toggle_auto_switch)

        # ---- Prompt ----
        self.prompt_card = CardWidget(frame)
        prompt_layout = QVBoxLayout(self.prompt_card)
        prompt_row = QHBoxLayout()
        self.prompt_label = StrongBodyLabel(tr("google_prompt_section"), self.prompt_card)
        self.btn_reload_prompt = PushButton(FluentIcon.RETURN, tr("common_restore_default"), self.prompt_card)
        self.btn_reload_prompt.clicked.connect(self._reload_prompt)
        prompt_row.addWidget(self.prompt_label, 1)
        prompt_row.addWidget(self.btn_reload_prompt)
        prompt_layout.addLayout(prompt_row)
        self.prompt_edit = PlainTextEdit(self.prompt_card)
        self.prompt_edit.setMinimumHeight(170)
        prompt_layout.addWidget(self.prompt_edit)
        root.addWidget(self.prompt_card)

        # ---- Gui yeu cau ----
        request_card = CardWidget(frame)
        request_layout = QVBoxLayout(request_card)
        self.request_label = StrongBodyLabel(tr("google_request_section"), request_card)
        request_layout.addWidget(self.request_label)
        self.store_row = SwitchRow("google_store", parent=request_card)
        self.delete_remote_row = SwitchRow("google_delete_remote", parent=request_card)
        self.timeout_spin = _int_spin(60, 3600, 60)
        self.attempts_spin = _int_spin(1, 10)
        self.token_limit_spin = _int_spin(0, 100_000_000, 1000, 160)
        self.number_rows = [
            SettingRow("google_timeout", self.timeout_spin, request_card),
            SettingRow("google_retries", self.attempts_spin, request_card),
            SettingRow("google_token_limit", self.token_limit_spin, request_card),
        ]
        for h in (self.store_row, self.delete_remote_row, *self.number_rows):
            request_layout.addWidget(h)
        self.token_hint = hint_label("google_token_limit_hint", request_card)
        request_layout.addWidget(self.token_hint)
        root.addWidget(request_card)

        root.addStretch(1)
        self.btn_save = PrimaryPushButton(FluentIcon.SAVE, tr("common_save"), frame)
        self.btn_save.clicked.connect(self._save)
        root.addWidget(self.btn_save)

        translator.retranslate.connect(self._retranslate)
        events.config_changed.connect(self._on_config_changed)
        events.quota_changed.connect(self._on_quota_changed)
        self._load_data()

    def _on_config_changed(self, source: str):
        if source == PAGE_NAME:
            return
        if self.isVisible():
            self._load_data()
        else:
            self._reload_pending = True

    def _on_quota_changed(self):
        """Doi trang thai khoa model: dang an thi de danh, mo trang ra moi lam moi."""
        if self.isVisible():
            self._refresh_locks()
        else:
            self._refresh_pending = True

    def showEvent(self, e):
        super().showEvent(e)
        # Nap lai ca trang thi da gom ca viec lam moi trang thai khoa.
        if self._reload_pending:
            self._reload_pending = self._refresh_pending = False
            self._load_data()
        elif self._refresh_pending:
            self._refresh_pending = False
            self._refresh_locks()

    # ------------------------------------------------------------ du lieu

    def _load_data(self):
        self._update_key_status()
        try:
            cfg = config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("google_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self._cfg = cfg
        self._fill_models(cfg.model)
        self.mode_combo.setCurrentIndex(config.TRANSCRIBE_MODES.index(cfg.transcribe_mode))
        self.languages_edit.setText(", ".join(cfg.languages))
        self.vocabulary_edit.setText(", ".join(cfg.vocabulary))
        try:
            self.prompt_edit.setPlainText(cfg.read_prompt())
        except OSError:
            self.prompt_edit.setPlainText("")
        self.store_row.switch.setChecked(cfg.store_on_server)
        self.delete_remote_row.switch.setChecked(cfg.delete_remote_file)
        self.timeout_spin.setValue(cfg.timeout_seconds)
        self.attempts_spin.setValue(cfg.chunk_retries)
        self.token_limit_spin.setValue(cfg.token_rate_limit)
        self.auto_switch_row.switch.setChecked(cfg.auto_switch_model)
        self.fallback_edit.setText(", ".join(cfg.fallback_models))
        self.retries_spin.setValue(cfg.retries_before_switch)
        self.overload_lock_spin.setValue(int(round(cfg.overload_lock_minutes)))
        self.return_row.switch.setChecked(cfg.return_to_main_model)
        self.switch_wait_spin.setValue(cfg.switch_wait_threshold_sec)
        self.max_wait_spin.setValue(int(round(cfg.max_all_locked_wait_min)))
        self.proactive_row.switch.setChecked(cfg.proactive_daily_lock)
        self._toggle_auto_switch(cfg.auto_switch_model)
        self._on_model_text_changed(cfg.model)

    def _fill_models(self, selected: str):
        model_ui.fill_model_combo(self.model_combo, model_ui.known_models(self._cfg, self._models_from_key), selected,
                                  editable=True)

    def _config_on_screen(self) -> config.Config:
        return dataclasses.replace(
            self._cfg,
            model=self.model_combo.currentText().strip() or self._cfg.model,
            auto_switch_model=self.auto_switch_row.switch.isChecked(),
            fallback_models=config._split_list(self.fallback_edit.text()),
        )

    def _refresh_locks(self):
        # Dang go ten model thi khong dien lai combo (con tro se nhay), chi cap nhat dong ghi chu.
        if not self.model_combo.hasFocus():
            self._fill_models(self.model_combo.currentText().strip())
        self._on_model_text_changed(self.model_combo.currentText())

    def _on_model_text_changed(self, model: str):
        model = (model or "").strip()
        self.mode_row.setEnabled(config.is_transcribe_model(model))
        locked = model_ui.describe_lock(model) if model else None
        self.model_lock_label.setText(tr("google_model_locked_note", locked) if locked else "")
        self.model_lock_label.setVisible(bool(locked))
        self.constraint_hint.setText(model_ui.constraint_hint(model))
        self._update_chain()

    def _update_chain(self):
        cfg = self._config_on_screen()
        chain = cfg.model_chain()
        parts = []
        for m in chain:
            locked = model_ui.describe_lock(m)
            parts.append(f"{m} ({locked})" if locked else m)
        text = tr("google_fallback_chain", "  →  ".join(parts))
        skip = [m for m in cfg.fallback_models if m not in chain and m != cfg.model]
        if cfg.auto_switch_model and skip:
            text += "\n" + tr("google_fallback_skipped", ", ".join(skip))
        self.chain_label.setText(text)

    def _toggle_auto_switch(self, enabled: bool):
        for h in (self.fallback_row, self.retries_row, self.overload_lock_row, self.return_row,
                  self.switch_wait_row):
            h.setEnabled(enabled)
        self._update_chain()

    def _update_key_status(self):
        key, source = ga.api_key_source()
        if not key:
            self.key_status_label.setText(tr("google_key_status_none"))
        elif source == ga.api_key_file_path():
            self.key_status_label.setText(tr("google_key_status_file", ga.mask_api_key(key)))
        elif source == ga.google_ai_transcribe_key_path():
            self.key_status_label.setText(tr("google_key_status_gait", ga.mask_api_key(key)))
        else:
            self.key_status_label.setText(tr("google_key_status_env", ga.mask_api_key(key), source))
        self.btn_delete_key.setEnabled(source == ga.api_key_file_path())

    def _save_key(self):
        key = self.key_edit.text().strip()
        if not key:
            return
        try:
            ga.save_api_key(key)
        except OSError as e:
            InfoBar.error(tr("google_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self.key_edit.clear()
        self._update_key_status()
        InfoBar.success(tr("google_title"), tr("google_key_saved"), parent=self,
                        position=InfoBarPosition.TOP)

    def _delete_key(self):
        ga.save_api_key("")
        self._update_key_status()
        InfoBar.success(tr("google_title"), tr("google_key_deleted"), parent=self,
                        position=InfoBarPosition.TOP)

    def _check(self):
        if self.check_thread and self.check_thread.isRunning():
            return
        # Uu tien key dang go tren man hinh, chua can bam Luu.
        key = self.key_edit.text().strip() or ga.get_api_key()
        if not key:
            self.key_status_label.setText(tr("google_key_status_none"))
            return
        self.btn_check.setEnabled(False)
        self.spinner.setVisible(True)
        self.key_status_label.setText(tr("google_checking"))
        self.check_thread = CheckConnectionThread(key, self)
        self.check_thread.done.connect(self._on_check_done)
        self.check_thread.start()

    def _on_check_done(self, ok: bool, err: str, model: list):
        self.btn_check.setEnabled(True)
        self.spinner.setVisible(False)
        if not ok:
            self.key_status_label.setText(f"{tr('google_check_fail')}: {err}")
            InfoBar.error(tr("google_check_fail"), err, parent=self,
                          position=InfoBarPosition.TOP, duration=8000)
            return

        current_text = self.model_combo.currentText().strip()
        self._models_from_key = sorted(m for m in model if m.startswith("gemini"))
        self._fill_models(current_text)

        if current_text and current_text not in model:
            message = tr("google_check_model_missing", current_text)
            InfoBar.warning(tr("google_title"), message, parent=self,
                            position=InfoBarPosition.TOP, duration=8000)
        else:
            message = tr("google_check_ok", len(model))
            InfoBar.success(tr("google_title"), message, parent=self, position=InfoBarPosition.TOP)
        self.key_status_label.setText(message)

    def _reload_prompt(self):
        try:
            with open(os.path.join(APP_DIR, "prompt.txt"), "r", encoding="utf-8") as f:
                self.prompt_edit.setPlainText(f.read().strip())
        except OSError as e:
            InfoBar.error(tr("google_title"), str(e), parent=self, position=InfoBarPosition.TOP)

    def _save(self):
        model = self.model_combo.currentText().strip()
        if not model:
            return
        locked = model_ui.describe_lock(model)
        if locked and model != self._cfg.model:
            InfoBar.error(tr("google_title"), tr("google_model_locked", model, locked), parent=self,
                          position=InfoBarPosition.TOP, duration=8000)
            return
        value = {
            ("GOOGLE_AI", "model"): model,
            ("GOOGLE_AI", "transcribe_mode"): config.TRANSCRIBE_MODES[self.mode_combo.currentIndex()],
            ("GOOGLE_AI", "languages"): self.languages_edit.text().strip(),
            ("GOOGLE_AI", "vocabulary"): self.vocabulary_edit.text().strip(),
            ("GOOGLE_AI", "store_on_server"): bool_txt(self.store_row.switch.isChecked()),
            ("GOOGLE_AI", "delete_remote_file"): bool_txt(self.delete_remote_row.switch.isChecked()),
            ("GOOGLE_AI", "timeout_seconds"): self.timeout_spin.value(),
            ("GOOGLE_AI", "chunk_retries"): self.attempts_spin.value(),
            ("GOOGLE_AI", "token_rate_limit"): self.token_limit_spin.value(),
            ("FALLBACK", "enabled"): bool_txt(self.auto_switch_row.switch.isChecked()),
            ("FALLBACK", "models"): ", ".join(config._split_list(self.fallback_edit.text())),
            ("FALLBACK", "retries_before_switch"): self.retries_spin.value(),
            ("FALLBACK", "overload_lock_minutes"): self.overload_lock_spin.value(),
            ("FALLBACK", "return_to_main_model"): bool_txt(self.return_row.switch.isChecked()),
            ("FALLBACK", "switch_wait_threshold_sec"): self.switch_wait_spin.value(),
            ("FALLBACK", "max_all_locked_wait_min"): self.max_wait_spin.value(),
            ("FALLBACK", "proactive_daily_lock"): bool_txt(self.proactive_row.switch.isChecked()),
        }
        # Model khong di duoc voi cach nhan dien dang bat thi doi cach, khong de config o trang thai hong.
        old_method = self._cfg.diarization_method
        new_method = config.closest_alternative_method(model, old_method)
        if new_method != old_method:
            value[("SPEAKERS", "method")] = new_method
        try:
            cio.set_values(value, CONFIG_PATH)
            cfg = config.load_config(CONFIG_PATH)
            p = to_abs_path(cfg.prompt_file)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.prompt_edit.toPlainText().strip() + "\n")
        except Exception as e:
            InfoBar.error(tr("google_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self._cfg = cfg
        events.config_changed.emit(PAGE_NAME)
        self._on_model_text_changed(model)
        if new_method != old_method and cfg.diarization_enabled:
            InfoBar.warning(tr("google_title"), tr("rb_auto_switched", model, model_ui.mode_name(old_method),
                                                   model_ui.mode_name(new_method)),
                            parent=self, position=InfoBarPosition.TOP, duration=10000)
        else:
            InfoBar.success(tr("google_title"), tr("common_saved"), parent=self, position=InfoBarPosition.TOP)

    def _retranslate(self, _lang):
        self.title.setText(tr("google_title"))
        self.label_key.setText(tr("google_key_section"))
        self.hint_key.setText(tr("google_key_hint", ga.api_key_file_path()))
        self.key_edit.setPlaceholderText(tr("google_key_placeholder"))
        self.btn_save_key.setText(tr("google_btn_save_key"))
        self.btn_delete_key.setText(tr("google_btn_delete_key"))
        self.btn_check.setText(tr("google_btn_check"))
        self.link_key.setText(tr("google_link_get_key"))
        self._update_key_status()
        self.model_label.setText(tr("google_model_section"))
        index = self.mode_combo.currentIndex()
        self.mode_combo.clear()
        self.mode_combo.addItems([tr("google_mode_smart"), tr("google_mode_verbatim")])
        self.mode_combo.setCurrentIndex(max(0, index))
        self.model_hint.setText(tr("google_model_hint"))
        self.fallback_card.retranslate()
        self.prompt_label.setText(tr("google_prompt_section"))
        self.btn_reload_prompt.setText(tr("common_restore_default"))
        self.request_label.setText(tr("google_request_section"))
        self.token_hint.setText(tr("google_token_limit_hint"))
        self.btn_save.setText(tr("common_save"))
        self._refresh_locks()
        for h in (self.model_row, self.mode_row, self.languages_row, self.vocabulary_row,
                  self.store_row, self.delete_remote_row, *self.number_rows):
            h.retranslate()
