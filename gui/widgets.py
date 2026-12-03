"""
widgets.py
Cac khoi giao dien dung chung (lay tu GoogleAITranscribe, them the nhom, hang
combo co dich, hang chon thu muc / file).
"""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, CardWidget, ComboBox, FluentIcon, LineEdit, PushButton, SingleDirectionScrollArea,
    StrongBodyLabel, SwitchButton,
)

from i18n import tr

HINT_COLOR = "#8a8a8a"
ERROR_COLOR = ("#c42b1c", "#ff99a4")
SUCCESS_COLOR = ("#0f7b0f", "#6ccb5f")


def translate_switch(switch: SwitchButton):
    """SwitchButton mac dinh ghi "On/Off" bang tieng Anh."""
    switch.setOnText(tr("common_on"))
    switch.setOffText(tr("common_off"))


def hint_label(key: str, parent=None, *params) -> CaptionLabel:
    label = CaptionLabel(tr(key, *params) if key else "", parent)
    label.setWordWrap(True)
    label.setTextColor(HINT_COLOR, HINT_COLOR)
    return label


def bool_txt(value: bool) -> str:
    return "true" if value else "false"


def open_with_windows(path: str):
    if path and os.path.exists(path):
        os.startfile(path)


def open_containing_folder(path: str):
    """Mo Explorer va chon san file (neu con)."""
    import subprocess
    if path and os.path.isfile(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif path:
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        if os.path.isdir(folder):
            os.startfile(folder)


class SettingRow(QFrame):
    """Nhan co do rong co dinh ben trai, o nhap ben phai."""

    def __init__(self, label_key: str, input_widget: QWidget, parent=None, stretch=False, label_width=300):
        super().__init__(parent)
        self.label_key = label_key
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 4, 0, 4)
        self.label = CaptionLabel(tr(label_key), self)
        self.label.setFixedWidth(label_width)
        self.label.setWordWrap(True)
        self.input_widget = input_widget
        input_widget.setParent(self)
        box.addWidget(self.label)
        box.addWidget(input_widget, 1 if stretch else 0)
        if not stretch:
            box.addStretch(1)

    def retranslate(self):
        self.label.setText(tr(self.label_key))


class SwitchRow(QFrame):
    """Cong tac o ben phai, goi y (tuy chon) mau xam ben duoi."""

    def __init__(self, label_key: str, hint_key: str | None = None, parent=None):
        super().__init__(parent)
        self.label_key = label_key
        self.hint_key = hint_key
        self._hint_args = ()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 6)
        row = QHBoxLayout()
        self.label = CaptionLabel(tr(label_key), self)
        self.label.setWordWrap(True)
        self.switch = SwitchButton(self)
        translate_switch(self.switch)
        row.addWidget(self.label, 1)
        row.addWidget(self.switch)
        root.addLayout(row)
        self.hint = hint_label(hint_key, self) if hint_key else None
        if self.hint:
            root.addWidget(self.hint)

    def retranslate(self):
        self.label.setText(tr(self.label_key))
        translate_switch(self.switch)
        if self.hint:
            self.hint.setText(tr(self.hint_key, *self._hint_args))


class ComboRow(SettingRow):
    """
    ComboBox co danh sach (value trong config, key dich). value() tra ve gia
    tri config; doi ngon ngu thi dich lai chu ma khong mat lua chon.
    """

    changed = Signal(str)

    def __init__(self, label_key: str, dir_entries: list[tuple[str, str]], parent=None, width=240):
        combo = ComboBox()
        combo.setMinimumWidth(width)
        super().__init__(label_key, combo, parent)
        self.combo = combo
        self.dir_entries = list(dir_entries)
        self._translate_items()
        self.combo.currentIndexChanged.connect(lambda i: self.changed.emit(self.value()))

    def _translate_items(self):
        index = self.combo.currentIndex()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems([tr(k) if k else v for v, k in self.dir_entries])
        self.combo.setCurrentIndex(max(0, index))
        self.combo.blockSignals(False)

    def value(self) -> str:
        i = self.combo.currentIndex()
        return self.dir_entries[i][0] if 0 <= i < len(self.dir_entries) else ""

    def select(self, value: str):
        for i, (v, _) in enumerate(self.dir_entries):
            if v == value:
                self.combo.setCurrentIndex(i)
                return
        self.combo.setCurrentIndex(0)

    def retranslate(self):
        super().retranslate()
        self._translate_items()


class PathRow(QFrame):
    """Nhan + o duong dan + nut Chon. kieu: 'thu_muc' hoac bo loc file ('python.exe (python.exe)')."""

    edited = Signal(str)

    def __init__(self, label_key: str, parent=None, kind: str = "thu_muc", placeholder_key: str | None = None,
                 label_width=300):
        super().__init__(parent)
        self.label_key = label_key
        self.kind = kind
        self.placeholder_key = placeholder_key
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 4, 0, 4)
        self.label = CaptionLabel(tr(label_key), self)
        self.label.setFixedWidth(label_width)
        self.label.setWordWrap(True)
        self.field = LineEdit(self)
        self.field.setClearButtonEnabled(True)
        if placeholder_key:
            self.field.setPlaceholderText(tr(placeholder_key))
        self.field.editingFinished.connect(lambda: self.edited.emit(self.field.text().strip()))
        self.button = PushButton(FluentIcon.FOLDER, tr("common_browse"), self)
        self.button.clicked.connect(self._choice)
        box.addWidget(self.label)
        box.addWidget(self.field, 1)
        box.addWidget(self.button)

    def _choice(self):
        current = os.path.expandvars(self.field.text().strip())
        if self.kind == "thu_muc":
            selected = QFileDialog.getExistingDirectory(self, tr(self.label_key), current)
        else:
            selected, _ = QFileDialog.getOpenFileName(self, tr(self.label_key), current, self.kind)
        if selected:
            self.field.setText(os.path.normpath(selected))
            self.edited.emit(self.field.text())

    def text(self) -> str:
        return self.field.text().strip()

    def setText(self, s: str):
        self.field.setText(s)

    def retranslate(self):
        self.label.setText(tr(self.label_key))
        self.button.setText(tr("common_browse"))
        if self.placeholder_key:
            self.field.setPlaceholderText(tr(self.placeholder_key))


class GroupCard(CardWidget):
    """The co tieu de dam va (tuy chon) goi y; them hang vao self.box."""

    def __init__(self, title_key: str, hint_key: str | None = None, parent=None):
        super().__init__(parent)
        self.title_key = title_key
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(20, 16, 20, 16)
        self.box.setSpacing(4)
        self.label = StrongBodyLabel(tr(title_key), self)
        self.box.addWidget(self.label)
        self.hint = hint_label(hint_key, self) if hint_key else None
        self.hint_key = hint_key
        if self.hint:
            self.box.addWidget(self.hint)
        self._children: list = []

    def add(self, *widget):
        for w in widget:
            self.box.addWidget(w)
            if hasattr(w, "retranslate"):
                self._children.append(w)
        return widget[0] if len(widget) == 1 else widget

    def retranslate(self):
        self.label.setText(tr(self.title_key))
        if self.hint:
            self.hint.setText(tr(self.hint_key))
        for w in self._children:
            w.retranslate()


class ScrollPage(QWidget):
    """Trang co thanh cuon doc; them noi dung vao self.root."""

    def __init__(self, object_name: str, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = SingleDirectionScrollArea(self, orient=Qt.Vertical)
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea{background: transparent; border: none}")
        self.frame = QWidget(scroll)
        self.frame.setObjectName(object_name + "ScrollView")
        self.frame.setStyleSheet(f"#{object_name}ScrollView{{background: transparent}}")
        scroll.setWidget(self.frame)
        outer.addWidget(scroll)

        self.root = QVBoxLayout(self.frame)
        self.root.setContentsMargins(28, 24, 28, 24)
        self.root.setSpacing(12)
