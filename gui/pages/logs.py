from __future__ import annotations

import logging
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, FluentIcon, PlainTextEdit, PushButton, SearchLineEdit, TitleLabel

import config
from i18n import translator, tr
from log_bridge import QtLogHandler
from paths import CONFIG_PATH, log_path
from events import events
from widgets import open_with_windows, open_containing_folder

MAX_LINES = 3000       # so dong nhat ky giu lai trong bo nho (va tren man hinh)
LINES_AFTER_TRIM = 2000   # cat bot thi con lai bay nhieu

_LEVELS = [(0, "logs_level_all"), (logging.WARNING, "logs_level_warning"), (logging.ERROR, "logs_level_error")]
_LEVEL_NAMES = {"WARNING": logging.WARNING, "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL}


def _line_level(line: str) -> int:
    parts = line.split("|")
    return _LEVEL_NAMES.get(parts[1].strip(), logging.INFO) if len(parts) > 2 else logging.INFO


class LogsPage(QWidget):
    def __init__(self, log_handler: QtLogHandler, parent=None):
        super().__init__(parent)
        self.setObjectName("logsInterface")
        self._log_path = None

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(10)

        self.title = TitleLabel(tr("logs_title"), self)
        root.addWidget(self.title)

        search_row = QHBoxLayout()
        self.search_edit = SearchLineEdit(self)
        self.search_edit.setPlaceholderText(tr("logs_search_placeholder"))
        # Cho go xong hang moi loc lai: moi lan loc la dung lai ca khung vai nghin dong.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(250)
        self._filter_timer.timeout.connect(self._repaint)
        self.search_edit.textChanged.connect(lambda _: self._filter_timer.start())
        self.level_combo = ComboBox(self)
        self.level_combo.addItems([tr(k) for _, k in _LEVELS])
        self.level_combo.currentIndexChanged.connect(self._repaint)
        self.btn_open_file = PushButton(FluentIcon.DOCUMENT, tr("logs_btn_open_file"), self)
        self.btn_open_file.clicked.connect(lambda: open_with_windows(self._log_path))
        self.btn_open_folder = PushButton(FluentIcon.FOLDER, tr("logs_btn_open_folder"), self)
        self.btn_open_folder.clicked.connect(lambda: open_containing_folder(self._log_path))
        self.btn_clear_view = PushButton(FluentIcon.BROOM, tr("logs_btn_clear_view"), self)
        self.btn_clear_view.clicked.connect(self._clear_view)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.level_combo)
        search_row.addWidget(self.btn_open_file)
        search_row.addWidget(self.btn_open_folder)
        search_row.addWidget(self.btn_clear_view)
        root.addLayout(search_row)

        self.frame = PlainTextEdit(self)
        self.frame.setReadOnly(True)
        self.frame.setLineWrapMode(PlainTextEdit.LineWrapMode.NoWrap)
        # Chan so dong: _add_row cu noi them mai, chay DEBUG vai tieng la khung nay
        # om hang tram nghin dong roi cham dan, trong khi _all_lines chi giu 3000.
        self.frame.setMaximumBlockCount(MAX_LINES + 100)
        root.addWidget(self.frame, 1)

        self._all_lines: list[tuple[str, int]] = []
        log_handler.new_line.connect(self._add_row)
        translator.retranslate.connect(self._retranslate)
        events.log_font_size_changed.connect(self._set_font_size)
        self._load_log_file()

    def _load_log_file(self):
        try:
            cfg = config.load_config(CONFIG_PATH)
        except Exception:
            cfg = config.Config()
        self._log_path = log_path(cfg.log_file)
        self._set_font_size(cfg.log_font_size)
        if os.path.exists(self._log_path):
            try:
                with open(self._log_path, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[-1000:]
                self._all_lines = [(d.rstrip("\n"), _line_level(d)) for d in lines]
            except OSError:
                self._all_lines = []
        self._repaint()

    def _set_font_size(self, size: int):
        f = self.frame.font()
        f.setFamilies(["Cascadia Mono", "Consolas"])
        f.setPixelSize(size)
        self.frame.setFont(f)

    def _is_shown(self, lines: str, section: int) -> bool:
        query = self.search_edit.text().strip().lower()
        return section >= _LEVELS[max(0, self.level_combo.currentIndex())][0] and (not query or query in lines.lower())

    def _add_row(self, lines: str, section: int):
        self._all_lines.append((lines, section))
        if len(self._all_lines) > MAX_LINES:
            self._all_lines = self._all_lines[-LINES_AFTER_TRIM:]
        if self._is_shown(lines, section):
            self.frame.appendPlainText(lines)

    def _repaint(self, *_):
        self.frame.setPlainText("\n".join(d for d, m in self._all_lines if self._is_shown(d, m)))
        self.frame.verticalScrollBar().setValue(self.frame.verticalScrollBar().maximum())

    def _clear_view(self):
        self._all_lines = []
        self.frame.clear()

    def _retranslate(self, _lang):
        self.title.setText(tr("logs_title"))
        self.search_edit.setPlaceholderText(tr("logs_search_placeholder"))
        i = self.level_combo.currentIndex()
        self.level_combo.blockSignals(True)
        self.level_combo.clear()
        self.level_combo.addItems([tr(k) for _, k in _LEVELS])
        self.level_combo.setCurrentIndex(max(0, i))
        self.level_combo.blockSignals(False)
        self.btn_open_file.setText(tr("logs_btn_open_file"))
        self.btn_open_folder.setText(tr("logs_btn_open_folder"))
        self.btn_clear_view.setText(tr("logs_btn_clear_view"))
