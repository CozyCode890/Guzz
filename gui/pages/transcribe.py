from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, QStandardPaths, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QStackedWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action, BodyLabel, CaptionLabel, CardWidget, ComboBox, FluentIcon, IconWidget, InfoBar, InfoBarPosition,
    LineEdit, PlainTextEdit, PrimaryPushButton, ProgressBar, PushButton, RoundMenu, StrongBodyLabel,
    SwitchButton, TableWidget, TitleLabel, TransparentToolButton, isDarkTheme,
)

import config
import google_ai as ga
import quota
import model_ui
import diarization
import presets
from i18n import translator, tr
from log_bridge import QtLogHandler
from threads import TranscribeThread, DurationProbeThread
from paths import CONFIG_PATH
import config_io as cio
from events import read_ui_state, write_ui_state, events
from widgets import (HINT_COLOR, ERROR_COLOR, bool_txt, hint_label, translate_switch, open_with_windows,
                     open_containing_folder)

PAGE_NAME = "transcribe"

COL_FILE, COL_DURATION, COL_STATUS, COL_PROGRESS, COL_RESULT = range(5)

ST_WAITING, ST_RUNNING, ST_DONE = "waiting", "running", "done"
ST_SKIPPED, ST_FAILED, ST_CANCELLED = "skipped", "failed", "cancelled"
_RUNNABLE = (ST_WAITING, ST_FAILED, ST_CANCELLED)

_METHODS = model_ui.DIARIZATION_MODES


def _hms(sec) -> str:
    if sec is None:
        return "—"
    sec = int(round(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


class TranscribePage(QWidget):
    queue_finished = Signal(int, int, bool)
    open_page_requested = Signal(str)          # ten trang can mo (vd khi chua co API key)

    def __init__(self, log_handler: QtLogHandler, parent=None):
        super().__init__(parent)
        self.setObjectName("conversionInterface")
        self.setAcceptDrops(True)
        self.worker: TranscribeThread | None = None
        self.probe_threads: list[DurationProbeThread] = []
        self._rows: dict[int, dict] = {}
        self._next_id = 1
        self._run_queue: list[int] = []
        self._loading = False
        self._quick_reload_pending = False

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 20)
        root.setSpacing(12)

        title_row = QHBoxLayout()
        column = QVBoxLayout()
        self.title = TitleLabel(tr("conv_title"), self)
        self.subtitle = hint_label("conv_subtitle", self)
        column.addWidget(self.title)
        column.addWidget(self.subtitle)
        title_row.addLayout(column, 1)
        root.addLayout(title_row)

        root.addWidget(self._create_files_card(), 3)
        root.addWidget(self._create_quick_card())
        root.addWidget(self._create_run_bar())

        self.activity_label = StrongBodyLabel(tr("conv_activity"), self)
        root.addWidget(self.activity_label)
        self.activity_view = PlainTextEdit(self)
        self.activity_view.setReadOnly(True)
        self.activity_view.setMaximumBlockCount(500)
        self.activity_view.setMinimumHeight(90)
        root.addWidget(self.activity_view, 2)

        log_handler.new_line.connect(lambda line, _lv: self.activity_view.appendPlainText(line))
        translator.retranslate.connect(self._retranslate)
        events.config_changed.connect(lambda source: source != PAGE_NAME and self._request_quick_reload())
        events.log_font_size_changed.connect(self._set_font_size)
        events.quota_changed.connect(self._request_quick_reload)
        self._load_quick()
        self._update_run_state()

    def _request_quick_reload(self):
        """Config hoac trang thai khoa model doi: dang an thi de danh, mo trang ra moi nap."""
        if self.isVisible():
            self._load_quick()
        else:
            self._quick_reload_pending = True

    def showEvent(self, e):
        super().showEvent(e)
        if self._quick_reload_pending:
            self._quick_reload_pending = False
            self._load_quick()

    # ------------------------------------------------------------ the tep

    def _create_files_card(self) -> CardWidget:
        card = CardWidget(self)
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 12, 16, 12)

        row = QHBoxLayout()
        self.files_label = StrongBodyLabel(tr("conv_files"), card)
        self.total_label = CaptionLabel("", card)
        row.addWidget(self.files_label)
        row.addSpacing(8)
        row.addWidget(self.total_label)
        row.addStretch(1)
        self.btn_add = PrimaryPushButton(FluentIcon.ADD, tr("conv_btn_add_files"), card)
        self.btn_add_folder = PushButton(FluentIcon.FOLDER_ADD, tr("conv_btn_add_folder"), card)
        self.btn_remove = PushButton(FluentIcon.REMOVE_FROM, tr("conv_btn_remove"), card)
        self.btn_clear_done = PushButton(FluentIcon.BROOM, tr("conv_btn_clear_done"), card)
        self.btn_clear_all = TransparentToolButton(FluentIcon.DELETE, card)
        self.btn_clear_all.setToolTip(tr("conv_btn_clear_all"))
        self.btn_add.clicked.connect(self._browse_files)
        self.btn_add_folder.clicked.connect(self._browse_folder)
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_clear_done.clicked.connect(self._clear_finished)
        self.btn_clear_all.clicked.connect(self._clear_all)
        for n in (self.btn_add, self.btn_add_folder, self.btn_remove, self.btn_clear_done, self.btn_clear_all):
            row.addWidget(n)
        box.addLayout(row)

        self.stack = QStackedWidget(card)
        # Trang 0: chua co file
        empty = QWidget(self.stack)
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch(1)
        icon = IconWidget(FluentIcon.MUSIC_FOLDER, empty)
        icon.setFixedSize(48, 48)
        empty_layout.addWidget(icon, 0, Qt.AlignHCenter)
        self.empty_label = BodyLabel(tr("conv_drop_hint"), empty)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        empty_layout.addWidget(self.empty_label)
        self.empty_hint = hint_label("conv_drop_formats", empty, "")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self.empty_hint)
        empty_layout.addStretch(1)
        self.stack.addWidget(empty)

        # Trang 1: bang
        self.table = TableWidget(self.stack)
        self.table.setColumnCount(5)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(6)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_FILE, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_DURATION, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_PROGRESS, QHeaderView.Fixed)
        header.setSectionResizeMode(COL_RESULT, QHeaderView.Stretch)
        self.table.setColumnWidth(COL_STATUS, 230)
        self.table.setColumnWidth(COL_PROGRESS, 130)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._row_menu)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self._set_column_titles()
        self.stack.addWidget(self.table)
        box.addWidget(self.stack, 1)
        return card

    def _set_column_titles(self):
        self.table.setHorizontalHeaderLabels([tr("conv_col_file"), tr("conv_col_duration"), tr("conv_col_status"),
                                             tr("conv_col_progress"), tr("conv_col_result")])

    # ------------------------------------------------------------ thiet lap nhanh

    def _create_quick_card(self) -> CardWidget:
        card = CardWidget(self)
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(8)

        out_row = QHBoxLayout()
        self.save_to_label = CaptionLabel(tr("conv_save_to"), card)
        self.out_folder_edit = LineEdit(card)
        self.out_folder_edit.setClearButtonEnabled(True)
        self.out_folder_edit.setPlaceholderText(tr("conv_save_to_placeholder"))
        self.out_folder_edit.editingFinished.connect(self._save_output_dir)
        self.btn_browse_out = PushButton(FluentIcon.FOLDER, tr("common_browse"), card)
        self.btn_browse_out.clicked.connect(self._browse_output_dir)
        out_row.addWidget(self.save_to_label)
        out_row.addWidget(self.out_folder_edit, 1)
        out_row.addWidget(self.btn_browse_out)
        out_row.addSpacing(18)
        # Preset am thanh: chon la ghi ngay bo tham so vao [AUDIO]. "Cau hinh thu cong"
        # chi de hien khi tham so khong khop preset nao, khong chon duoc.
        self.preset_label = CaptionLabel(tr("conv_quick_preset"), card)
        self.preset_combo = ComboBox(card)
        self._fill_preset_combo()
        self.preset_combo.setMinimumWidth(200)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        out_row.addWidget(self.preset_label)
        out_row.addWidget(self.preset_combo)
        out_row.addSpacing(18)
        # Model chinh: model dang khoa (het han muc...) bi mo, khong chon duoc.
        self.model_label = CaptionLabel(tr("conv_model"), card)
        self.combo_model = ComboBox(card)
        self.combo_model.setMinimumWidth(250)
        self.combo_model.currentIndexChanged.connect(self._on_model_changed)
        out_row.addWidget(self.model_label)
        out_row.addWidget(self.combo_model)
        box.addLayout(out_row)

        switch_row = QHBoxLayout()
        switch_row.setSpacing(6)

        def add_switch(key):
            label = CaptionLabel(tr(key), card)
            sw = SwitchButton(card)
            translate_switch(sw)
            switch_row.addWidget(label)
            switch_row.addWidget(sw)
            switch_row.addSpacing(18)
            return label, sw

        self.denoise_label, self.denoise_switch = add_switch("conv_quick_denoise")
        self.trim_label, self.trim_switch = add_switch("conv_quick_trim")
        self.speakers_label, self.speakers_switch = add_switch("conv_quick_speakers")
        self.method_combo = ComboBox(card)
        self.method_combo.addItems([tr(k) for _, k in _METHODS])
        self.method_combo.setMinimumWidth(220)
        switch_row.addWidget(self.method_combo)
        switch_row.addStretch(1)
        box.addLayout(switch_row)

        self.summary_label = hint_label("", card)
        box.addWidget(self.summary_label)

        self.denoise_switch.checkedChanged.connect(lambda v: self._set_quick("AUDIO", "denoise", bool_txt(v)))
        self.trim_switch.checkedChanged.connect(
            lambda v: self._set_quick("AUDIO", "trim_silence", bool_txt(v)))
        self.speakers_switch.checkedChanged.connect(self._toggle_speakers)
        self.method_combo.currentIndexChanged.connect(
            lambda i: self._set_quick("SPEAKERS", "method", _METHODS[i][0]))
        return card

    def _load_quick(self):
        try:
            cfg = config.load_config(CONFIG_PATH)
            folder = cio.get_value("OUTPUT", "output_dir", CONFIG_PATH) or ""
        except Exception as e:
            self.summary_label.setText(f"config.txt: {e}")
            return
        self._loading = True
        self.out_folder_edit.setText(folder)
        self.denoise_switch.setChecked(cfg.denoise)
        self.trim_switch.setChecked(cfg.silence_trimming)
        self.speakers_switch.setChecked(cfg.diarization_enabled)
        model_ui.fill_model_combo(self.combo_model, model_ui.known_models(cfg), cfg.model)
        # Model khong phai *-transcribe thi khoa tach giong tren Google (gemini, ket_hop), va nguoc lai.
        for i, (method, key) in enumerate(_METHODS):
            valid = config.model_matches_method(cfg.model, method)
            self.method_combo.setItemEnabled(i, valid)
            self.method_combo.setItemText(i, tr(key) + ("" if valid else "  🔒"))
        self.method_combo.setCurrentIndex([c for c, _ in _METHODS].index(cfg.diarization_method))
        self.method_combo.setEnabled(cfg.diarization_enabled and not self.is_running())
        self.combo_model.setEnabled(not self.is_running())
        preset_name = presets.detect_preset(presets.values_from_config(cfg))
        self.preset_combo.setCurrentIndex(list(presets.PRESET_LABELS).index(preset_name))
        self._loading = False
        self._set_font_size(cfg.log_font_size)
        self.empty_hint.setText(tr("conv_drop_formats", " ".join(cfg.all_accepted_extensions())))

        preset = tr(presets.PRESET_LABELS[preset_name])
        chain = cfg.model_chain()
        model_name = cfg.model + (f" ({tr('conv_summary_fallback', ', '.join(chain[1:]))})" if len(chain) > 1 else "")
        summary = tr("conv_summary", model_name, preset, f"{cfg.chunk_minutes:g}")
        if cfg.diarization_enabled and cfg.requires_pyannote() and diarization.missing_python_error(cfg):
            summary += "  ·  " + tr("conv_summary_no_runtime")
        err = config.constraint_error(cfg)
        if err:
            summary += "\n" + tr("rb_transcribe" if cfg.is_transcribe_model() else "rb_general")
        self.summary_label.setText(summary)
        self.summary_label.setTextColor(*(ERROR_COLOR if err else (HINT_COLOR, HINT_COLOR)))

    def _set_quick(self, section: str, key: str, value: str):
        if self._loading:
            return
        try:
            cio.set_value(section, key, value, CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("conv_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._load_quick()

    def _toggle_speakers(self, enabled: bool):
        if self._loading:
            return
        try:
            cfg = config.load_config(CONFIG_PATH)
        except Exception:
            self._set_quick("SPEAKERS", "enabled", bool_txt(enabled))
            return
        # Cach da luu khong hop model (vd config cu) thi bat len la chuyen luon sang cach hop le.
        new_method = config.closest_alternative_method(cfg.model, cfg.diarization_method)
        if not enabled or new_method == cfg.diarization_method:
            self._set_quick("SPEAKERS", "enabled", bool_txt(enabled))
            return
        try:
            cio.set_values({("SPEAKERS", "enabled"): "true", ("SPEAKERS", "method"): new_method}, CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("conv_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._load_quick()
        InfoBar.warning(tr("conv_title"), tr("rb_auto_switched", cfg.model, model_ui.mode_name(cfg.diarization_method),
                                             model_ui.mode_name(new_method)),
                        parent=self, position=InfoBarPosition.TOP, duration=10000)

    def _on_model_changed(self, i: int):
        if self._loading or i < 0:
            return
        model = self.combo_model.itemData(i)
        try:
            cfg = config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("conv_title"), f"config.txt: {e}", parent=self, position=InfoBarPosition.TOP)
            return
        if not model or model == cfg.model:
            return
        value = {("GOOGLE_AI", "model"): model}
        new_method = config.closest_alternative_method(model, cfg.diarization_method)
        if new_method != cfg.diarization_method:
            value[("SPEAKERS", "method")] = new_method
        try:
            cio.set_values(value, CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("conv_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._load_quick()
        if new_method != cfg.diarization_method and cfg.diarization_enabled:
            InfoBar.warning(tr("conv_title"), tr("rb_auto_switched", model, model_ui.mode_name(cfg.diarization_method),
                                                 model_ui.mode_name(new_method)),
                            parent=self, position=InfoBarPosition.TOP, duration=10000)

    def _fill_preset_combo(self):
        self.preset_combo.clear()
        self.preset_combo.addItems([tr(k) for k in presets.PRESET_LABELS.values()])
        self.preset_combo.setItemEnabled(list(presets.PRESET_LABELS).index("custom"), False)

    def _on_preset_changed(self, i: int):
        if self._loading or i < 0:
            return
        name = list(presets.PRESET_LABELS)[i]
        if name not in presets.PRESETS:
            return
        try:
            cio.set_values({("AUDIO", k): v for k, v in presets.PRESETS[name].items()}, CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("conv_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._load_quick()

    def _save_output_dir(self):
        self._set_quick("OUTPUT", "output_dir", self.out_folder_edit.text().strip())

    def _browse_output_dir(self):
        selected = QFileDialog.getExistingDirectory(self, tr("conv_save_to"), self.out_folder_edit.text().strip())
        if selected:
            self.out_folder_edit.setText(os.path.normpath(selected))
            self._save_output_dir()

    def _set_font_size(self, size: int):
        f = self.activity_view.font()
        f.setFamilies(["Cascadia Mono", "Consolas"])
        f.setPixelSize(size)
        self.activity_view.setFont(f)

    # ------------------------------------------------------------ thanh chay

    def _create_run_bar(self) -> QWidget:
        frame = QWidget(self)
        box = QHBoxLayout(frame)
        box.setContentsMargins(0, 0, 0, 0)
        self.btn_start = PrimaryPushButton(FluentIcon.PLAY, tr("conv_btn_start"), frame)
        self.btn_stop = PushButton(FluentIcon.PAUSE, tr("conv_btn_stop"), frame)
        self.btn_start.setMinimumWidth(130)
        self.btn_start.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop_requested)
        column = QVBoxLayout()
        column.setSpacing(4)
        self.progress_label = CaptionLabel("", frame)
        self.total_bar = ProgressBar(frame)
        self.total_bar.setRange(0, 1000)
        column.addWidget(self.progress_label)
        column.addWidget(self.total_bar)
        box.addWidget(self.btn_start)
        box.addWidget(self.btn_stop)
        box.addSpacing(12)
        box.addLayout(column, 1)
        return frame

    def is_running(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    def _update_run_state(self):
        running = self.is_running()
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running and not self.worker.is_stopping())
        for w in (self.denoise_switch, self.trim_switch, self.speakers_switch, self.method_combo, self.out_folder_edit,
                  self.btn_browse_out, self.combo_model, self.preset_combo):
            w.setEnabled(not running)
        if not running:
            self.method_combo.setEnabled(self.speakers_switch.isChecked())
        self._update_buttons()

    def _update_buttons(self):
        chosen = self._selected_ids()
        self.btn_remove.setEnabled(any(self._rows[m]["status"] != ST_RUNNING for m in chosen))
        self.btn_clear_done.setEnabled(any(d["status"] in (ST_DONE, ST_SKIPPED) for d in self._rows.values()))
        self.btn_clear_all.setEnabled(bool(self._rows) and not self.is_running())
        self.stack.setCurrentIndex(1 if self._rows else 0)
        total = sum(d["duration"] or 0 for d in self._rows.values())
        self.total_label.setText(tr("conv_total", len(self._rows), _hms(total)) if self._rows else "")

    # ------------------------------------------------------------ them / bo file

    def _config(self) -> config.Config:
        try:
            return config.load_config(CONFIG_PATH)
        except Exception:
            return config.Config()

    def _initial_browse_folder(self) -> str:
        cfg = self._config()
        if cfg.remember_browse_folder:
            last = read_ui_state().get("last_browse_folder", "")
            if last and os.path.isdir(last):
                return last
        if cfg.browse_folder and os.path.isdir(os.path.expandvars(cfg.browse_folder)):
            return os.path.expandvars(cfg.browse_folder)
        downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        return downloads if downloads and os.path.isdir(downloads) else ""

    def _browse_files(self):
        cfg = self._config()

        def file_filter(key_name, ext):
            return f"{tr(key_name)} (*" + " *".join(ext) + ")"

        groups = [file_filter("conv_filter_media", cfg.all_accepted_extensions()),
                  file_filter("conv_filter_audio", cfg.accepted_extensions)]
        if cfg.accept_video:
            groups.append(file_filter("conv_filter_video", cfg.video_extensions))
        else:
            groups.pop(0)          # khong nhan video thi "Am thanh & video" thua
        filter_str = ";;".join(groups + [f"{tr('conv_filter_all')} (*)"])
        items, _ = QFileDialog.getOpenFileNames(self, tr("conv_btn_add_files"), self._initial_browse_folder(),
                                                filter_str)
        if items:
            write_ui_state(last_browse_folder=os.path.dirname(items[0]))
            self.add_files(items)

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, tr("conv_btn_add_folder"), self._initial_browse_folder())
        if folder:
            write_ui_state(last_browse_folder=folder)
            self.add_files([folder])

    def _expand_paths(self, items: list[str]) -> list[str]:
        """Thu muc -> cac file audio / video ben trong (co the ca thu muc con, theo cai dat)."""
        cfg = self._config()
        result = []
        for p in items:
            if os.path.isdir(p):
                if cfg.include_subfolders:
                    for base, _, names in os.walk(p):
                        result += [os.path.join(base, t) for t in sorted(names)]
                else:
                    result += [os.path.join(p, t) for t in sorted(os.listdir(p))]
            else:
                result.append(p)
        accepted = cfg.all_accepted_extensions()
        return [p for p in result if os.path.isfile(p) and os.path.splitext(p)[1].lower() in accepted]

    def add_files(self, items: list[str]):
        existing = {os.path.normcase(os.path.abspath(d["path"])) for d in self._rows.values()}
        new = []
        for p in self._expand_paths(items):
            key = os.path.normcase(os.path.abspath(p))
            if key in existing:
                continue
            existing.add(key)
            new.append((self._add_row(os.path.abspath(p)), p))
        if items and not new:
            InfoBar.warning(tr("conv_title"), tr("conv_no_new_files"), parent=self, position=InfoBarPosition.TOP)
            return
        if self.is_running():
            for row_id, p in new:
                self.worker.enqueue(row_id, p)
                self._run_queue.append(row_id)
        if new:
            probe = DurationProbeThread(new, self._config().ffmpeg_path, self)
            probe.result_ready.connect(self._on_duration)
            probe.finished.connect(lambda l=probe: self.probe_threads.remove(l) if l in self.probe_threads else None)
            self.probe_threads.append(probe)
            probe.start()
        self._update_buttons()

    def _add_row(self, path: str) -> int:
        row_id = self._next_id
        self._next_id += 1
        self._rows[row_id] = {"id": row_id, "path": path, "status": ST_WAITING, "detail": "",
                              "fraction": 0.0, "out_file": None, "duration": None}
        row = self.table.rowCount()
        self.table.insertRow(row)
        name_item = QTableWidgetItem(os.path.basename(path))
        name_item.setData(Qt.UserRole, row_id)
        name_item.setToolTip(path)
        self.table.setItem(row, COL_FILE, name_item)
        self._rows[row_id]["name_item"] = name_item     # de _row_of() khoi quet ca bang
        self.table.setItem(row, COL_DURATION, QTableWidgetItem("…"))
        self.table.setItem(row, COL_STATUS, QTableWidgetItem(""))
        bar = ProgressBar()
        bar.setRange(0, 1000)
        frame = QWidget()
        box = QHBoxLayout(frame)
        box.setContentsMargins(8, 0, 8, 0)
        box.addWidget(bar)
        self.table.setCellWidget(row, COL_PROGRESS, frame)
        self._rows[row_id]["bar"] = bar
        self.table.setItem(row, COL_RESULT, QTableWidgetItem(""))
        self._paint_row(row_id)
        return row_id

    def _row_of(self, row_id: int) -> int | None:
        """
        Hang cua mot ma. QTableWidget.row() nho san chi so trong tung o nen tra cuu
        gan nhu tuc thi; quet ca bang thi them 300 file la O(n^2) (do duoc ~0,6 giay
        dung hinh, 1000 file thi vai giay).
        """
        item = (self._rows.get(row_id) or {}).get("name_item")
        if item is None:
            return None
        row = self.table.row(item)
        return row if row >= 0 else None

    def _selected_ids(self) -> list[int]:
        row = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.table.item(h, COL_FILE).data(Qt.UserRole) for h in row if self.table.item(h, COL_FILE)]

    def _remove_id(self, row_id: int):
        if self._rows.get(row_id, {}).get("status") == ST_RUNNING:
            return
        if self.is_running():
            self.worker.dequeue(row_id)
        h = self._row_of(row_id)
        # Bo khoi _dong TRUOC khi xoa hang: removeRow xoa luon cac QTableWidgetItem ben
        # duoi, giu lai name_item da chet trong _dong la co luc cham vao se do C++.
        self._rows.pop(row_id, None)
        if h is not None:
            self.table.removeRow(h)
        if row_id in self._run_queue:
            self._run_queue.remove(row_id)

    def _remove_selected(self):
        for row_id in self._selected_ids():
            self._remove_id(row_id)
        self._update_buttons()

    def _clear_finished(self):
        for row_id in [m for m, d in self._rows.items() if d["status"] in (ST_DONE, ST_SKIPPED)]:
            self._remove_id(row_id)
        self._update_buttons()

    def _clear_all(self):
        if self.is_running():
            return
        self.table.setRowCount(0)
        self._rows.clear()
        self._update_buttons()

    def _on_duration(self, row_id: int, sec: float):
        if row_id in self._rows:
            self._rows[row_id]["duration"] = sec
            self._paint_row(row_id)
            self._update_buttons()

    # ------------------------------------------------------------ ve mot dong

    def _status_text(self, d: dict) -> str:
        saved = d["status"]
        if saved == ST_RUNNING:
            return d["detail"] or tr("conv_status_running")
        if saved == ST_FAILED:
            return tr("conv_status_error") + (f": {d['detail']}" if d["detail"] else "")
        if saved == ST_SKIPPED:
            # Bo qua vi da co ban go chu cung ten (co out_file), hay vi video khong co tieng.
            return tr("conv_status_skipped" if d["out_file"] else "conv_status_skipped_no_audio")
        return tr({ST_WAITING: "conv_status_waiting", ST_DONE: "conv_status_done",
                   ST_CANCELLED: "conv_status_stopped"}[saved])

    def _paint_row(self, row_id: int):
        d = self._rows.get(row_id)
        h = self._row_of(row_id)
        if d is None or h is None:
            return
        self.table.item(h, COL_DURATION).setText(_hms(d["duration"]) if d["duration"] else "…")
        status_item = self.table.item(h, COL_STATUS)
        status_item.setText(self._status_text(d))
        status_item.setToolTip(status_item.text())
        dark = isDarkTheme()
        template = {ST_DONE: "#6ccb5f" if dark else "#0f7b0f", ST_FAILED: "#ff99a4" if dark else "#c42b1c",
                    ST_SKIPPED: "#8a8a8a", ST_CANCELLED: "#8a8a8a"}.get(d["status"])
        status_item.setForeground(QColor(template) if template else QColor("#ffffff" if dark else "#000000"))
        d["bar"].setValue(int(d["fraction"] * 1000))
        d["bar"].setError(d["status"] == ST_FAILED)
        result_item = self.table.item(h, COL_RESULT)
        result_item.setText(os.path.basename(d["out_file"]) if d["out_file"] else "")
        result_item.setToolTip(d["out_file"] or "")

    # ------------------------------------------------------------ menu dong

    def _row_menu(self, positions):
        h = self.table.rowAt(positions.y())
        if h < 0:
            return
        row_id = self.table.item(h, COL_FILE).data(Qt.UserRole)
        d = self._rows[row_id]
        menu = RoundMenu(parent=self)
        act_open_result = Action(FluentIcon.DOCUMENT, tr("conv_menu_open_result"))
        act_open_result.setEnabled(bool(d["out_file"] and os.path.exists(d["out_file"])))
        act_open_result.triggered.connect(lambda: open_with_windows(d["out_file"]))
        act_open_folder = Action(FluentIcon.FOLDER, tr("conv_menu_open_folder"))
        act_open_folder.triggered.connect(lambda: open_containing_folder(d["out_file"] or d["path"]))
        act_play = Action(FluentIcon.PLAY, tr("conv_menu_play"))
        act_play.triggered.connect(lambda: open_with_windows(d["path"]))
        redo = Action(FluentIcon.SYNC, tr("conv_menu_redo"))
        redo.setEnabled(d["status"] in (ST_DONE, ST_SKIPPED, ST_FAILED, ST_CANCELLED))
        redo.triggered.connect(lambda: self._reset_row(row_id))
        remove_action = Action(FluentIcon.REMOVE_FROM, tr("conv_menu_remove"))
        remove_action.setEnabled(d["status"] != ST_RUNNING)
        remove_action.triggered.connect(lambda: (self._remove_id(row_id), self._update_buttons()))
        for a in (act_open_result, act_open_folder, act_play):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(redo)
        menu.addAction(remove_action)
        menu.exec(self.table.viewport().mapToGlobal(positions))

    def _reset_row(self, row_id: int):
        d = self._rows[row_id]
        d.update(status=ST_WAITING, detail="", fraction=0.0, out_file=None)
        self._paint_row(row_id)
        if self.is_running():
            self.worker.enqueue(row_id, d["path"])
            self._run_queue.append(row_id)

    def _on_double_click(self, h: int, _col: int):
        row_id = self.table.item(h, COL_FILE).data(Qt.UserRole)
        d = self._rows[row_id]
        open_with_windows(d["out_file"] if d["out_file"] and os.path.exists(d["out_file"]) else d["path"])

    # ------------------------------------------------------------ chay

    def _start(self):
        if self.is_running():
            return
        wait = [m for m in self._row_order() if self._rows[m]["status"] in _RUNNABLE]
        if not wait:
            InfoBar.warning(tr("conv_title"), tr("conv_nothing_to_do"), parent=self, position=InfoBarPosition.TOP)
            return
        try:
            cfg = config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("conv_title"), f"config.txt: {e}", parent=self, position=InfoBarPosition.TOP)
            return
        if not ga.get_api_key():
            bar = InfoBar.error(tr("conv_title"), tr("conv_no_key"), parent=self,
                                position=InfoBarPosition.TOP, duration=8000)
            button = PushButton(tr("conv_go_google"))
            button.clicked.connect(lambda: self.open_page_requested.emit("google"))
            bar.addWidget(button)
            return
        err = config.constraint_error(cfg)
        if err:
            bar = InfoBar.error(tr("conv_title"), tr("conv_constraint", err), parent=self,
                                position=InfoBarPosition.TOP, duration=10000)
            button = PushButton(tr("conv_go_speakers"))
            button.clicked.connect(lambda: self.open_page_requested.emit("speakers"))
            bar.addWidget(button)
            return
        if not self._has_usable_model(cfg):
            return
        if cfg.requires_pyannote():
            err = diarization.missing_python_error(cfg)
            if err:
                bar = InfoBar.error(tr("conv_title"), tr("conv_no_runtime"), parent=self,
                                    position=InfoBarPosition.TOP, duration=8000)
                button = PushButton(tr("conv_go_speakers"))
                button.clicked.connect(lambda: self.open_page_requested.emit("speakers"))
                bar.addWidget(button)
                return

        self.worker = TranscribeThread(self)
        self._run_queue = list(wait)
        for row_id in wait:
            d = self._rows[row_id]
            d.update(status=ST_WAITING, detail="", fraction=0.0)
            self._paint_row(row_id)
            self.worker.enqueue(row_id, d["path"])
        self.worker.file_started.connect(self._on_file_started)
        self.worker.progress.connect(self._on_progress)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.file_failed.connect(self._on_file_failed)
        self.worker.file_cancelled.connect(self._on_file_cancelled)
        self.worker.all_done.connect(self._on_all_done)
        self.worker.finished.connect(self._update_run_state)
        self.worker.start()
        self._update_run_state()
        self._update_totals()

    def _has_usable_model(self, cfg: config.Config) -> bool:
        """Moi model trong chuoi deu khoa lau hon muc cho phep thi bao ngay, khong bat dau."""
        state = quota.tracker()
        unlock_times = []
        for m in cfg.model_chain():
            lock, until, _, _ = state.lock_status(m)
            if not lock:
                return True
            unlock_times.append(until)
        earliest_unlock = min((d for d in unlock_times if d is not None), default=None)
        if earliest_unlock is not None and earliest_unlock - time.time() <= cfg.max_all_locked_wait_min * 60:
            return True
        describe = "; ".join(f"{m} {model_ui.describe_lock(m)}" for m in cfg.model_chain())
        bar = InfoBar.error(tr("conv_title"), tr("conv_all_locked", describe), parent=self,
                            position=InfoBarPosition.TOP, duration=12000)
        button = PushButton(tr("conv_go_usage"))
        button.clicked.connect(lambda: self.open_page_requested.emit("quota"))
        bar.addWidget(button)
        return False

    def _row_order(self) -> list[int]:
        return [self.table.item(h, COL_FILE).data(Qt.UserRole) for h in range(self.table.rowCount())]

    def _stop_requested(self):
        if self.is_running():
            self.worker.request_stop()
            self.progress_label.setText(tr("conv_stopping"))
            self._update_run_state()

    def request_stop_and_wait(self, ms: int = 15000):
        """
        Goi luc thoat app. Dang tai mot doan len Google thi khong cat ngang duoc;
        qua thoi gian cho thi terminate(), vi de QThread con song luc Python don doi
        tuong la app do ngay khi thoat. Cat ngang khong hong gi: cac doan da xong
        van nam trong thu muc tam, lan sau lam tiep.
        """
        for probe in self.probe_threads:
            probe.wait(3000)
        if not self.is_running():
            return
        self.worker.request_stop()
        if not self.worker.wait(ms):
            self.worker.terminate()
            self.worker.wait(3000)

    def _on_file_started(self, row_id: int):
        if row_id in self._rows:
            self._rows[row_id].update(status=ST_RUNNING, detail=tr("conv_stage_prepare"), fraction=0.0)
            self._paint_row(row_id)
            h = self._row_of(row_id)
            if h is not None:
                self.table.scrollToItem(self.table.item(h, COL_FILE))
        self._update_totals()

    def _on_progress(self, row_id: int, stage: str, fraction: float, params: dict):
        d = self._rows.get(row_id)
        if d is None:
            return
        if stage == "lam_sach":
            details = tr("conv_stage_clean", params["step"]) if "step" in params else tr("conv_stage_clean_short")
        elif stage == "nguoi_noi":
            step = params.get("step")
            details = tr("conv_stage_diarize") + (f" · {tr('diar_step_' + step)}" if step else "")
        elif stage == "go_chu":
            if params.get("model"):
                details = tr("conv_stage_transcribe_model", params.get("chunk", "?"), params.get("total", "?"),
                             params["model"])
            else:
                details = tr("conv_stage_transcribe", params.get("chunk", "?"), params.get("total", "?"))
        else:
            details = tr("conv_stage_merge")
        d.update(status=ST_RUNNING, detail=details, fraction=fraction)
        self._paint_row(row_id)
        self._update_totals()

    def _on_file_done(self, row_id: int, result):
        d = self._rows.get(row_id)
        if d is None:
            return
        d.update(status=ST_SKIPPED if result.skipped else ST_DONE, detail="", fraction=1.0, out_file=result.out_file)
        self._paint_row(row_id)
        self._update_totals()
        self._update_buttons()
        if result.skipped or not result.out_file:
            return
        try:
            action = config.load_config(CONFIG_PATH).open_when_done
        except Exception:
            action = config.OPEN_NONE
        if action == config.OPEN_FILE:
            open_with_windows(result.out_file)
        elif action == config.OPEN_FOLDER:
            open_containing_folder(result.out_file)

    def _on_file_failed(self, row_id: int, err: str):
        d = self._rows.get(row_id)
        if d is None:
            return
        d.update(status=ST_FAILED, detail=err if len(err) <= 160 else err[:157] + "...")
        self._paint_row(row_id)
        self._update_totals()

    def _on_file_cancelled(self, row_id: int):
        d = self._rows.get(row_id)
        if d is None:
            return
        d.update(status=ST_CANCELLED if d["status"] == ST_RUNNING else ST_WAITING, detail="")
        self._paint_row(row_id)

    def _on_all_done(self, done_count: int, error_count: int, stopped: bool):
        if stopped:
            self.progress_label.setText(tr("conv_stopped_summary", done_count, error_count))
        else:
            self.progress_label.setText(tr("conv_done_summary", done_count, error_count))
            if error_count == 0:
                self.total_bar.setValue(1000)
        fn = InfoBar.warning if error_count else InfoBar.success
        fn(tr("conv_title"), self.progress_label.text(), parent=self, position=InfoBarPosition.TOP, duration=6000)
        self.queue_finished.emit(done_count, error_count, stopped)
        self._update_buttons()

    def _update_totals(self):
        items = [self._rows[m] for m in self._run_queue if m in self._rows]
        if not items:
            return
        total = sum(1.0 if d["status"] in (ST_DONE, ST_SKIPPED, ST_FAILED) else d["fraction"] for d in items)
        self.total_bar.setValue(int(1000 * total / len(items)))
        running_row = next((d for d in items if d["status"] == ST_RUNNING), None)
        done_count = sum(1 for d in items if d["status"] in (ST_DONE, ST_SKIPPED, ST_FAILED))
        if running_row and not (self.worker and self.worker.is_stopping()):
            self.progress_label.setText(tr("conv_progress", min(len(items), done_count + 1), len(items),
                                           os.path.basename(running_row["path"]), running_row["detail"],
                                           int(100 * total / len(items))))

    # ------------------------------------------------------------ keo tha

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        items = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if items:
            e.acceptProposedAction()
            self.add_files(items)

    # ------------------------------------------------------------ ngon ngu

    def _retranslate(self, _lang):
        self.title.setText(tr("conv_title"))
        self.subtitle.setText(tr("conv_subtitle"))
        self.files_label.setText(tr("conv_files"))
        self.btn_add.setText(tr("conv_btn_add_files"))
        self.btn_add_folder.setText(tr("conv_btn_add_folder"))
        self.btn_remove.setText(tr("conv_btn_remove"))
        self.btn_clear_done.setText(tr("conv_btn_clear_done"))
        self.btn_clear_all.setToolTip(tr("conv_btn_clear_all"))
        self.empty_label.setText(tr("conv_drop_hint"))
        self._set_column_titles()
        self.save_to_label.setText(tr("conv_save_to"))
        self.out_folder_edit.setPlaceholderText(tr("conv_save_to_placeholder"))
        self.btn_browse_out.setText(tr("common_browse"))
        self.model_label.setText(tr("conv_model"))
        self.preset_label.setText(tr("conv_quick_preset"))
        self.preset_combo.blockSignals(True)
        self._fill_preset_combo()
        self.preset_combo.blockSignals(False)
        self.denoise_label.setText(tr("conv_quick_denoise"))
        self.trim_label.setText(tr("conv_quick_trim"))
        self.speakers_label.setText(tr("conv_quick_speakers"))
        for sw in (self.denoise_switch, self.trim_switch, self.speakers_switch):
            translate_switch(sw)
        i = self.method_combo.currentIndex()
        self.method_combo.blockSignals(True)
        self.method_combo.clear()
        self.method_combo.addItems([tr(k) for _, k in _METHODS])
        self.method_combo.setCurrentIndex(i)
        self.method_combo.blockSignals(False)
        self.btn_start.setText(tr("conv_btn_start"))
        self.btn_stop.setText(tr("conv_btn_stop"))
        self.activity_label.setText(tr("conv_activity"))
        self._load_quick()
        for row_id in self._rows:
            self._paint_row(row_id)
        self._update_buttons()
