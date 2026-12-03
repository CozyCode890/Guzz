from __future__ import annotations

import dataclasses
import os
import shutil
import sys
from datetime import datetime

from PySide6 import __version__ as PYSIDE_VERSION
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout
from qfluentwidgets import (
    CaptionLabel, ColorPickerButton, FluentIcon, InfoBar, InfoBarPosition, LineEdit, MessageBox, PushButton,
    SpinBox, Theme, TitleLabel, setTheme, setThemeColor,
)

import audio_io
import config
import transcribe
import config_io as cio
from app_paths import LOCAL_FFMPEG, DIARIZATION_PYTHON, RUNTIME_DIR
from i18n import translator, set_language, tr
from paths import DEFAULT_CONFIG_TEMPLATE, CONFIG_PATH, DATA_DIR, SHARED_DIR, VERSION, ensure_data_dir
from events import events
from widgets import (
    ERROR_COLOR, SettingRow, ComboRow, PathRow, SwitchRow, GroupCard, ScrollPage, bool_txt, hint_label,
    open_with_windows,
)

PAGE_NAME = "settings"
DEFAULT_ACCENT = "#009faa"

THEME_MAP = {"auto": Theme.AUTO, "light": Theme.LIGHT, "dark": Theme.DARK}


def apply_appearance(cfg: config.Config):
    """Chu de va mau nhan theo cau hinh. main.py goi luc mo app."""
    setTheme(THEME_MAP.get(cfg.theme, Theme.AUTO), lazy=True)
    color = QColor(cfg.accent_color) if cfg.accent_color else QColor(DEFAULT_ACCENT)
    setThemeColor(color if color.isValid() else QColor(DEFAULT_ACCENT), lazy=True)


class SettingsPage(ScrollPage):
    restart_requested = Signal()
    mica_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__("settingsInterface", parent)
        frame, root = self.frame, self.root
        self._loading = True
        self._reload_pending = False
        self._cards: list[GroupCard] = []

        self.title = TitleLabel(tr("set_title"), frame)
        root.addWidget(self.title)

        # ---- Giao dien ----
        card = self._card("set_section_appearance")
        self.languages_row = card.add(ComboRow("set_language", [("vi", "lang_vi"), ("en", "lang_en")], card))
        self.theme_row = card.add(ComboRow("set_theme", [("auto", "set_theme_auto"), ("light", "set_theme_light"),
                                                         ("dark", "set_theme_dark")], card))
        accent_row = QHBoxLayout()
        self.accent_picker = ColorPickerButton(QColor(DEFAULT_ACCENT), tr("set_accent"), card)
        self.btn_default_accent = PushButton(FluentIcon.RETURN, tr("common_restore_default"), card)
        accent_row.addWidget(self.accent_picker)
        accent_row.addWidget(self.btn_default_accent)
        accent_row.addStretch(1)
        accent_frame = self._row_from_layout("set_accent", accent_row, card)
        card.add(accent_frame)
        self.mica_row = card.add(SwitchRow("set_mica", "set_mica_hint", card))
        self.scale_row = card.add(ComboRow("set_scale", [(v, "set_scale_auto" if v == "auto" else None)
                                                         for v in config.SCALES], card))
        for i, (v, _) in enumerate(self.scale_row.dir_entries):
            if v != "auto":
                self.scale_row.combo.setItemText(i, f"{float(v) * 100:.0f}%")
        self.font_size_spin = SpinBox()
        self.font_size_spin.setRange(8, 32)
        self.font_size_row = card.add(SettingRow("set_log_font", self.font_size_spin, card))
        self.remember_window_row = card.add(SwitchRow("set_remember_window", parent=card))

        # ---- Ban go chu ----
        card = self._card("set_section_output")
        self.results_folder_row = card.add(PathRow("set_output_folder", card, "thu_muc", "conv_save_to_placeholder"))
        self.template_edit = LineEdit()
        self.template_edit.setMinimumWidth(300)
        self.template_row = card.add(SettingRow("set_name_template", self.template_edit, card))
        self.filename_preview = hint_label("", card)
        card.box.addWidget(self.filename_preview)
        self.extension_row = card.add(ComboRow("set_extension", [(".txt", None), (".md", None)], card))
        self.conflict_row = card.add(ComboRow("set_on_conflict", [
            (config.CONFLICT_NUMBER, "set_conflict_number"), (config.CONFLICT_OVERWRITE, "set_conflict_overwrite"),
            (config.CONFLICT_SKIP, "set_conflict_skip")], card, width=300))
        self.encoding_row = card.add(ComboRow("set_encoding", [("utf-8", "set_encoding_utf8"),
                                                               ("utf-8-sig", "set_encoding_bom")], card, width=300))
        self.newline_row = card.add(ComboRow("set_newline", [("crlf", "set_newline_crlf"),
                                                             ("lf", "set_newline_lf")], card))
        self.open_when_done_row = card.add(ComboRow("set_open_when_done", [
            (config.OPEN_NONE, "set_open_nothing"), (config.OPEN_FILE, "set_open_file"),
            (config.OPEN_FOLDER, "set_open_folder")], card))
        self.header_row = card.add(SwitchRow("set_header", "set_header_hint", card))
        self.chunk_markers_row = card.add(SwitchRow("set_chunk_markers", "set_chunk_markers_hint", card))
        self.save_map_row = card.add(SwitchRow("set_save_map", "set_save_map_hint", card))
        self.save_clean_row = card.add(SwitchRow("set_save_clean", "set_save_clean_hint", card))

        # ---- Hang doi ----
        card = self._card("set_section_queue")
        self.on_error_row = card.add(ComboRow("set_on_error", [(config.ON_ERROR_CONTINUE, "set_on_error_continue"),
                                                               (config.ON_ERROR_STOP, "set_on_error_stop")],
                                              card, width=300))
        self.notify_row = card.add(SwitchRow("set_notify", "set_notify_hint", card))
        self.sound_row = card.add(SwitchRow("set_sound", parent=card))
        self.keep_awake_row = card.add(SwitchRow("set_keep_awake", "set_keep_awake_hint", card))
        self.remember_folder_row = card.add(SwitchRow("set_remember_folder", parent=card))
        self.browse_folder_row = card.add(PathRow("set_open_dialog_folder", card, "thu_muc",
                                                  "set_open_dialog_folder_placeholder"))
        self.subfolders_row = card.add(SwitchRow("set_subfolders", parent=card))
        self.audio_ext_edit = LineEdit()
        self.audio_ext_edit.setMinimumWidth(360)
        self.audio_ext_row = card.add(SettingRow("set_accepted_ext", self.audio_ext_edit, card))
        self.video_ext_edit = LineEdit()
        self.video_ext_edit.setMinimumWidth(360)
        self.video_ext_row = card.add(SettingRow("video_ext", self.video_ext_edit, card))

        # ---- He thong ----
        card = self._card("set_section_system")
        self.temp_folder_row = card.add(PathRow("set_temp_folder", card, "thu_muc", "set_temp_placeholder"))
        clean_row = QHBoxLayout()
        self.btn_clean_temp = PushButton(FluentIcon.BROOM, tr("set_btn_clean_temp"), card)
        self.btn_open_temp = PushButton(FluentIcon.FOLDER, tr("set_btn_open_temp"), card)
        self.btn_clean_temp.clicked.connect(self._clean_temp)
        self.btn_open_temp.clicked.connect(self._open_temp)
        self.temp_label = CaptionLabel("", card)
        clean_row.addWidget(self.btn_clean_temp)
        clean_row.addWidget(self.btn_open_temp)
        clean_row.addWidget(self.temp_label, 1)
        card.box.addLayout(clean_row)
        self.delete_temp_row = card.add(SwitchRow("set_delete_temp", "set_delete_temp_hint", card))
        self.ffmpeg_row = card.add(PathRow("set_ffmpeg", card, "ffmpeg.exe (ffmpeg.exe)", "nn_auto"))
        self.ffmpeg_label = hint_label("", card)
        card.box.addWidget(self.ffmpeg_label)
        self.log_level_row = card.add(ComboRow("set_log_level", [("INFO", "set_log_info"),
                                                                 ("DEBUG", "set_log_debug")], card))
        self.log_size_spin = SpinBox()
        self.log_size_spin.setRange(1, 100)
        self.log_count_spin = SpinBox()
        self.log_count_spin.setRange(0, 50)
        self.log_size_row = card.add(SettingRow("set_log_size", self.log_size_spin, card))
        self.log_count_row = card.add(SettingRow("set_log_count", self.log_count_spin, card))

        # ---- Thong tin ----
        card = self._card("set_section_about")
        self.version_label = CaptionLabel("", card)
        self.version_label.setWordWrap(True)
        self.version_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.box.addWidget(self.version_label)
        buttons_row = QHBoxLayout()
        self.btn_open_data = PushButton(FluentIcon.FOLDER, tr("set_btn_open_data"), card)
        self.btn_open_config = PushButton(FluentIcon.EDIT, tr("set_btn_open_config"), card)
        self.btn_restart = PushButton(FluentIcon.UPDATE, tr("set_btn_restart"), card)
        self.btn_reset = PushButton(FluentIcon.CANCEL, tr("set_btn_reset"), card)
        self.btn_open_data.clicked.connect(lambda: open_with_windows(DATA_DIR))
        self.btn_open_config.clicked.connect(lambda: open_with_windows(CONFIG_PATH))
        self.btn_restart.clicked.connect(self.restart_requested.emit)
        self.btn_reset.clicked.connect(self._restore_defaults)
        for n in (self.btn_open_data, self.btn_open_config, self.btn_restart, self.btn_reset):
            buttons_row.addWidget(n)
        buttons_row.addStretch(1)
        card.box.addLayout(buttons_row)
        root.addStretch(1)

        translator.retranslate.connect(self._retranslate)
        events.config_changed.connect(self._on_config_changed)
        self._connect_signals()
        self._load_data()

    def _on_config_changed(self, source: str):
        """Trang dang an thi de danh: _load_data con do ca thu muc tam."""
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

    def _card(self, key, hint=None) -> GroupCard:
        card = GroupCard(key, hint, self.frame)
        self.root.addWidget(card)
        self._cards.append(card)
        return card

    @staticmethod
    def _row_from_layout(label_key, layout, parent):
        from PySide6.QtWidgets import QWidget
        field = QWidget()
        field.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        return SettingRow(label_key, field, parent, stretch=True)

    # ------------------------------------------------------------ tin hieu

    def _connect_signals(self):
        def sw(row, section, key):
            row.switch.checkedChanged.connect(lambda v: self._write(section, key, bool_txt(v)))

        def combo(row, section, key, after=None):
            def changed(v):
                if self._write(section, key, v) and after:
                    after(v)
            row.changed.connect(changed)

        combo(self.languages_row, "GUI", "language", set_language)
        combo(self.theme_row, "GUI", "theme", lambda v: setTheme(THEME_MAP[v], lazy=True))
        self.accent_picker.colorChanged.connect(self._on_accent_changed)
        self.btn_default_accent.clicked.connect(lambda: self._on_accent_changed(QColor(DEFAULT_ACCENT), default=True))
        self.mica_row.switch.checkedChanged.connect(
            lambda v: self._write("GUI", "mica", bool_txt(v)) and self.mica_toggled.emit(v))
        combo(self.scale_row, "GUI", "scale", lambda _: self._notify_restart())
        self.font_size_spin.valueChanged.connect(
            lambda v: self._write("GUI", "log_font_size", v) and events.log_font_size_changed.emit(v))
        sw(self.remember_window_row, "GUI", "remember_window")

        self.results_folder_row.edited.connect(lambda v: self._write("OUTPUT", "output_dir", v))
        self.template_edit.textChanged.connect(self._update_filename_preview)
        self.template_edit.editingFinished.connect(self._save_filename_template)
        combo(self.extension_row, "OUTPUT", "extension", lambda _: self._update_filename_preview())
        combo(self.conflict_row, "OUTPUT", "on_conflict")
        combo(self.encoding_row, "OUTPUT", "encoding")
        combo(self.newline_row, "OUTPUT", "newline")
        combo(self.open_when_done_row, "OUTPUT", "open_when_done")
        sw(self.header_row, "OUTPUT", "add_header")
        sw(self.chunk_markers_row, "OUTPUT", "mark_chunks")
        sw(self.save_map_row, "OUTPUT", "save_speaker_map")
        sw(self.save_clean_row, "OUTPUT", "save_clean_audio")

        combo(self.on_error_row, "QUEUE", "on_file_error")
        sw(self.notify_row, "QUEUE", "notify_when_done")
        sw(self.sound_row, "QUEUE", "sound_when_done")
        sw(self.keep_awake_row, "QUEUE", "keep_awake")
        sw(self.remember_folder_row, "QUEUE", "remember_browse_folder")
        self.browse_folder_row.edited.connect(lambda v: self._write("QUEUE", "browse_folder", v))
        sw(self.subfolders_row, "QUEUE", "include_subfolders")
        self.audio_ext_edit.editingFinished.connect(
            lambda: self._save_extensions(self.audio_ext_edit, "AUDIO", "extensions"))
        self.video_ext_edit.editingFinished.connect(
            lambda: self._save_extensions(self.video_ext_edit, "VIDEO", "extensions"))

        self.temp_folder_row.edited.connect(lambda v: self._write("SYSTEM", "temp_folder", v or "tmp")
                                            and self._update_temp())
        sw(self.delete_temp_row, "SYSTEM", "delete_temp_when_done")
        self.ffmpeg_row.edited.connect(lambda v: self._write("SYSTEM", "ffmpeg_path", v or "auto")
                                       and self._update_ffmpeg())
        combo(self.log_level_row, "SYSTEM", "log_level", lambda _: self._apply_logging())
        self.log_size_spin.valueChanged.connect(lambda v: self._write("SYSTEM", "log_size_mb", v)
                                                and self._apply_logging())
        self.log_count_spin.valueChanged.connect(lambda v: self._write("SYSTEM", "old_log_count", v)
                                                 and self._apply_logging())

    # ------------------------------------------------------------ nap / ghi

    def _load_data(self):
        self._loading = True
        try:
            cfg = config.load_config(CONFIG_PATH)
            raw = {k: cio.get_value(m, k, CONFIG_PATH) or "" for m, k in (
                ("OUTPUT", "output_dir"), ("QUEUE", "browse_folder"), ("SYSTEM", "temp_folder"),
                ("SYSTEM", "ffmpeg_path"))}
        except Exception as e:
            InfoBar.error(tr("set_title"), f"config.txt: {e}", parent=self, position=InfoBarPosition.TOP)
            self._loading = False
            return
        self._cfg = cfg
        self.languages_row.select(cfg.ui_language)
        self.theme_row.select(cfg.theme)
        color = QColor(cfg.accent_color) if cfg.accent_color else QColor(DEFAULT_ACCENT)
        self.accent_picker.setColor(color if color.isValid() else QColor(DEFAULT_ACCENT))
        self.mica_row.switch.setChecked(cfg.mica)
        self.scale_row.select(cfg.scale)
        self.font_size_spin.setValue(cfg.log_font_size)
        self.remember_window_row.switch.setChecked(cfg.remember_window_size)

        self.results_folder_row.setText(raw["output_dir"])
        self.template_edit.setText(cfg.filename_template)
        self.extension_row.select(cfg.output_ext)
        self.conflict_row.select(cfg.on_conflict)
        self.encoding_row.select(cfg.encoding)
        self.newline_row.select(cfg.newline)
        self.open_when_done_row.select(cfg.open_when_done)
        self.header_row.switch.setChecked(cfg.add_header)
        self.chunk_markers_row.switch.setChecked(cfg.mark_chunks)
        self.save_map_row.switch.setChecked(cfg.save_speaker_map)
        self.save_clean_row.switch.setChecked(cfg.save_clean_audio)

        self.on_error_row.select(cfg.queue_on_error)
        self.notify_row.switch.setChecked(cfg.notify_when_done)
        self.sound_row.switch.setChecked(cfg.sound_when_done)
        self.keep_awake_row.switch.setChecked(cfg.keep_awake)
        self.remember_folder_row.switch.setChecked(cfg.remember_browse_folder)
        self.browse_folder_row.setText(raw["browse_folder"])
        self.subfolders_row.switch.setChecked(cfg.include_subfolders)
        self.audio_ext_edit.setText(", ".join(cfg.accepted_extensions))
        self.video_ext_edit.setText(", ".join(cfg.video_extensions))

        self.temp_folder_row.setText("" if raw["temp_folder"] == "tmp" else raw["temp_folder"])
        self.delete_temp_row.switch.setChecked(cfg.delete_temp_when_done)
        self.ffmpeg_row.setText("" if raw["ffmpeg_path"].lower() == "auto" else raw["ffmpeg_path"])
        self.log_level_row.select(cfg.log_level)
        self.log_size_spin.setValue(cfg.log_size_mb)
        self.log_count_spin.setValue(cfg.old_log_count)
        self._loading = False

        self._update_filename_preview()
        self._update_temp()
        self._update_ffmpeg()
        self._update_info()

    def _write(self, section: str, key: str, value) -> bool:
        """Ghi mot gia tri. Tra ve True neu da ghi (de noi tiep hanh dong ap dung)."""
        if self._loading:
            return False
        try:
            cio.set_value(section, key, value, CONFIG_PATH)
            self._cfg = config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("set_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return False
        events.config_changed.emit(PAGE_NAME)
        return True

    def _on_accent_changed(self, color: QColor, default=False):
        if default:
            self._loading = True
            self.accent_picker.setColor(color)
            self._loading = False
        if self._write("GUI", "accent_color", "" if default else color.name()):
            setThemeColor(color, lazy=True)

    def _notify_restart(self):
        bar = InfoBar.info(tr("set_title"), tr("set_restart_needed"), parent=self,
                           position=InfoBarPosition.TOP, duration=10000)
        button = PushButton(tr("set_btn_restart"))
        button.clicked.connect(self.restart_requested.emit)
        bar.addWidget(button)

    def _update_filename_preview(self, *_):
        cfg = dataclasses.replace(getattr(self, "_cfg", config.Config()),
                                  filename_template=self.template_edit.text().strip()
                                  or config.Config.filename_template,
                                  output_ext=self.extension_row.value() or ".txt")
        try:
            config.validate_config(dataclasses.replace(cfg, diarization_enabled=False))
            example = cfg.output_filename(r"C:\Recording (3).m4a", recorded_at=datetime(2026, 9, 10, 8, 11))
            self.filename_preview.setText(tr("set_name_preview", example))
            self.filename_preview.setTextColor("#8a8a8a", "#8a8a8a")
        except ValueError:
            self.filename_preview.setText(tr("set_name_invalid"))
            self.filename_preview.setTextColor(*ERROR_COLOR)

    def _save_filename_template(self):
        template = self.template_edit.text().strip() or config.Config.filename_template
        try:
            config.validate_config(dataclasses.replace(config.Config(), filename_template=template))
        except ValueError as e:
            InfoBar.error(tr("set_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self._write("OUTPUT", "filename_template", template)

    def _save_extensions(self, item: LineEdit, section: str, key: str):
        """Danh sach duoi file: bo trong, chen dau cham con thieu. Xoa trang het thi lay lai gia tri cu."""
        ext = [d.strip().lower() for d in item.text().replace(";", ",").split(",") if d.strip()]
        ext = [d if d.startswith(".") else "." + d for d in ext]
        if ext:
            self._write(section, key, ",".join(ext))
        item.setText(", ".join(ext or getattr(self._cfg, config.setting_attr(section, key))))

    def _apply_logging(self):
        try:
            transcribe.setup_logging(config.load_config(CONFIG_PATH))
        except Exception as e:
            InfoBar.error(tr("set_title"), str(e), parent=self, position=InfoBarPosition.TOP)

    # ------------------------------------------------------------ thu muc tam, ffmpeg, thong tin

    @staticmethod
    def _total_bytes(base: str) -> int:
        """Tong dung luong mot thu muc. scandir tra san kich thuoc, khoi stat lai tung file."""
        total = 0
        try:
            with os.scandir(base) as entries:
                for section in entries:
                    try:
                        total += (SettingsPage._total_bytes(section.path) if section.is_dir(follow_symlinks=False)
                                  else section.stat(follow_symlinks=False).st_size)
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def _update_temp(self):
        base = config.temp_root(self._cfg)
        total = nums = 0
        if os.path.isdir(base):
            total = self._total_bytes(base)
            try:
                with os.scandir(base) as entries:
                    nums = sum(1 for m in entries if m.is_dir(follow_symlinks=False))
            except OSError:
                pass
        self.temp_label.setText(tr("set_temp_usage", base, nums, total / 2**20))

    def _clean_temp(self):
        nums = transcribe.clean_old_temp_dirs(self._cfg)
        self._update_temp()
        InfoBar.success(tr("set_title"), tr("set_temp_cleaned", nums), parent=self, position=InfoBarPosition.TOP)

    def _open_temp(self):
        base = config.temp_root(self._cfg)
        os.makedirs(base, exist_ok=True)
        open_with_windows(base)

    def _update_ffmpeg(self):
        audio_io.custom_ffmpeg_path = self._cfg.ffmpeg_path
        try:
            p = audio_io.find_ffmpeg()
            self.ffmpeg_label.setText(tr("set_ffmpeg_using", p))
            self.ffmpeg_label.setTextColor("#8a8a8a", "#8a8a8a")
        except RuntimeError as e:
            self.ffmpeg_label.setText(str(e))
            self.ffmpeg_label.setTextColor(*ERROR_COLOR)

    def _update_info(self):
        def size(p):
            return "✔" if os.path.exists(p) else "✘"

        self.version_label.setText("\n".join([
            f"Guzz {VERSION} · Python {sys.version.split()[0]} · PySide6 {PYSIDE_VERSION}",
            tr("set_about_data", DATA_DIR),
            tr("set_about_chung", SHARED_DIR),
            tr("set_about_runtime", RUNTIME_DIR, size(os.path.join(RUNTIME_DIR, "python", "python.exe")),
               size(DIARIZATION_PYTHON), size(LOCAL_FFMPEG)),
        ]))

    def _restore_defaults(self):
        valid = MessageBox(tr("set_reset_title"), tr("set_reset_body"), self.window())
        valid.yesButton.setText(tr("set_btn_reset"))
        valid.cancelButton.setText(tr("common_cancel"))
        if not valid.exec():
            return
        try:
            backup = CONFIG_PATH + datetime.now().strftime(".%Y%m%d_%H%M%S.bak")
            if os.path.exists(CONFIG_PATH):
                shutil.copyfile(CONFIG_PATH, backup)
            shutil.copyfile(DEFAULT_CONFIG_TEMPLATE, CONFIG_PATH)
            ensure_data_dir()
        except OSError as e:
            InfoBar.error(tr("set_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        self.restart_requested.emit()

    # ------------------------------------------------------------ ngon ngu

    def _retranslate(self, _lang):
        self.title.setText(tr("set_title"))
        for card in self._cards:
            card.retranslate()
        for i, (v, _) in enumerate(self.scale_row.dir_entries):
            if v != "auto":
                self.scale_row.combo.setItemText(i, f"{float(v) * 100:.0f}%")
        self.btn_default_accent.setText(tr("common_restore_default"))
        self.btn_clean_temp.setText(tr("set_btn_clean_temp"))
        self.btn_open_temp.setText(tr("set_btn_open_temp"))
        self.btn_open_data.setText(tr("set_btn_open_data"))
        self.btn_open_config.setText(tr("set_btn_open_config"))
        self.btn_restart.setText(tr("set_btn_restart"))
        self.btn_reset.setText(tr("set_btn_reset"))
        self._update_filename_preview()
        self._update_temp()
        self._update_ffmpeg()
        self._update_info()
