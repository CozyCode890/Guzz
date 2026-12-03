from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QGridLayout, QHBoxLayout, QHeaderView, QTableWidgetItem, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon, InfoBar, InfoBarPosition, LineEdit, PrimaryPushButton, PushButton,
    SpinBox, StrongBodyLabel, TableWidget, TitleLabel, TransparentToolButton, isDarkTheme,
)

import config
import config_io as cio
import google_ai as ga
import quota
import model_ui
from i18n import translator, tr
from paths import CONFIG_PATH
from events import events
from widgets import ERROR_COLOR, SUCCESS_COLOR, GroupCard, ScrollPage, hint_label

PAGE_NAME = "quota"

(COL_MODEL, COL_STATUS, COL_TODAY, COL_TOKENS_TODAY, COL_TOKENS_MINUTE, COL_ERRORS,
 COL_LAST_ERROR) = range(7)
_COLUMN_TITLES = ["use_col_model", "use_col_status", "use_col_today", "use_col_tokens_today", "use_col_minute",
                  "use_col_errors", "use_col_last_error"]
# Ma loai loi nam trong su_dung.json (dung chung voi GoogleAITranscribe): khoa DU LIEU, khong
# phai ten bien, nen van la tieng Viet. Lay tu hang so de khong bao gio lech nhau nua.
_ERROR_KINDS = [ga.ERR_OVERLOAD, ga.ERR_QUOTA, quota.LOCK_DAILY_QUOTA, ga.ERR_BLOCKED,
                ga.ERR_MODEL, ga.ERR_CONFIG, ga.ERR_TEMPORARY, ga.ERR_OTHER]


def _fmt_num(n) -> str:
    return f"{int(n or 0):,}".replace(",", ".")


def _make_table(parent, num_cols: int) -> TableWidget:
    b = TableWidget(parent)
    b.setColumnCount(num_cols)
    b.setBorderVisible(True)
    b.setBorderRadius(6)
    b.setWordWrap(False)
    b.verticalHeader().hide()
    b.setEditTriggers(QAbstractItemView.NoEditTriggers)
    b.setSelectionBehavior(QAbstractItemView.SelectRows)
    b.setSelectionMode(QAbstractItemView.SingleSelection)
    return b


def _set_cell(table: TableWidget, row: int, col: int, text: str, color: str | None = None, hint: str | None = None):
    field = table.item(row, col)
    if field is None:
        field = QTableWidgetItem()
        table.setItem(row, col, field)
    if field.text() != text:
        field.setText(text)
    field.setToolTip(hint if hint is not None else text)
    field.setForeground(QColor(color) if color else QColor("#ffffff" if isDarkTheme() else "#000000"))


class QuotaPage(ScrollPage):
    open_page_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("usageInterface", parent)
        frame, root = self.frame, self.root
        self._cfg = config.Config()
        self._cards: list[GroupCard] = []
        self._painted_events_signature = None
        self._quota_rows: dict[str, dict] = {}
        self._reload_pending = False

        self.title = TitleLabel(tr("use_title"), frame)
        root.addWidget(self.title)
        self.subtitle = hint_label("use_subtitle", frame)
        root.addWidget(self.subtitle)

        # ---- A. Bay gio ----
        card = self._card("use_section_now")
        self.waiting_label = StrongBodyLabel("", card)
        self.waiting_label.setWordWrap(True)
        card.box.addWidget(self.waiting_label)
        self.chain_label = BodyLabel("", card)
        self.chain_label.setWordWrap(True)
        card.box.addWidget(self.chain_label)
        self.reset_label = CaptionLabel("", card)
        self.reset_label.setWordWrap(True)
        card.box.addWidget(self.reset_label)

        # ---- B. Cac model ----
        card = self._card("use_section_models")
        self.models_table = _make_table(card, len(_COLUMN_TITLES))
        header = self.models_table.horizontalHeader()
        header.setMinimumSectionSize(110)
        for col in range(len(_COLUMN_TITLES)):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        # Trang thai dai (gio mo khoa + ly do) thi cat bot, di chuot vao de xem du.
        for col, width in ((COL_MODEL, 190), (COL_STATUS, 330), (COL_TODAY, 120), (COL_TOKENS_TODAY, 120),
                           (COL_TOKENS_MINUTE, 130), (COL_ERRORS, 170)):
            self.models_table.setColumnWidth(col, width)
        header.setSectionResizeMode(COL_LAST_ERROR, QHeaderView.Stretch)
        self.models_table.setTextElideMode(Qt.ElideRight)
        self.models_table.setMinimumHeight(190)
        self.models_table.itemSelectionChanged.connect(self._update_buttons)
        card.box.addWidget(self.models_table)
        row = QHBoxLayout()
        self.btn_unlock = PrimaryPushButton(FluentIcon.ACCEPT, tr("use_btn_unlock"), card)
        self.btn_forget = PushButton(FluentIcon.BROOM, tr("use_btn_forget"), card)
        self.btn_reset = PushButton(FluentIcon.SYNC, tr("use_btn_reset_counts"), card)
        self.btn_open_log = PushButton(FluentIcon.HISTORY, tr("use_btn_open_log"), card)
        self.btn_unlock.clicked.connect(self._unlock)
        self.btn_forget.clicked.connect(self._forget_quota)
        self.btn_reset.clicked.connect(self._reset_counters)
        self.btn_open_log.clicked.connect(lambda: self.open_page_requested.emit("logs"))
        for n in (self.btn_unlock, self.btn_forget, self.btn_reset):
            row.addWidget(n)
        row.addStretch(1)
        row.addWidget(self.btn_open_log)
        card.box.addLayout(row)

        # ---- C. Han muc tung model ----
        self.limits_card = card = self._card("use_section_limits", "use_limits_hint")
        self.grid_frame = QWidget(card)
        self.grid = QGridLayout(self.grid_frame)
        self.grid.setContentsMargins(0, 8, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(6)
        card.box.addWidget(self.grid_frame)
        row = QHBoxLayout()
        self.new_model_edit = LineEdit(card)
        self.new_model_edit.setPlaceholderText(tr("use_add_model_placeholder"))
        self.new_model_edit.setMinimumWidth(260)
        self.new_model_edit.returnPressed.connect(self._add_quota_row)
        self.btn_add = PushButton(FluentIcon.ADD, tr("use_btn_add"), card)
        self.btn_add.clicked.connect(self._add_quota_row)
        self.btn_save_limits = PrimaryPushButton(FluentIcon.SAVE, tr("common_save"), card)
        self.btn_save_limits.clicked.connect(self._save_limits)
        row.addWidget(self.new_model_edit)
        row.addWidget(self.btn_add)
        row.addStretch(1)
        row.addWidget(self.btn_save_limits)
        card.box.addLayout(row)

        # ---- D. Lich su ----
        card = self._card("use_section_events")
        self.events_table = _make_table(card, 4)
        header = self.events_table.horizontalHeader()
        for col in range(3):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.events_table.setMinimumHeight(260)
        card.box.addWidget(self.events_table)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_clear_events = PushButton(FluentIcon.DELETE, tr("use_btn_clear_events"), card)
        self.btn_clear_events.clicked.connect(self._clear_events)
        row.addWidget(self.btn_clear_events)
        card.box.addLayout(row)
        root.addStretch(1)

        self._set_column_titles()
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self._paint)
        translator.retranslate.connect(self._retranslate)
        # Trang dang an thi khong ve gi: showEvent dung lai luoi va ve lai tu dau khi mo ra.
        # Ve lai trang nay kha dat (dung lai ca luoi SpinBox + bang 200 dong su kien).
        events.config_changed.connect(self._on_config_changed)
        events.quota_changed.connect(lambda: self.isVisible() and self._paint())
        self._load_data()

    def _on_config_changed(self, source: str):
        if source == PAGE_NAME:
            return
        if self.isVisible():
            self._load_data()
        else:
            self._reload_pending = True

    def _card(self, title_key, hint_key=None) -> GroupCard:
        card = GroupCard(title_key, hint_key, self.frame)
        self.root.addWidget(card)
        self._cards.append(card)
        return card

    def showEvent(self, e):
        super().showEvent(e)
        if self._reload_pending:
            self._reload_pending = False
            self._load_data()
        else:
            self._paint(repaint_events=True)
        self.clock.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.clock.stop()

    # ------------------------------------------------------------ nap

    def _load_data(self):
        try:
            self._cfg = config.load_config(CONFIG_PATH)
        except Exception:
            self._cfg = config.Config()
        self._build_quota_grid()
        self._paint(repaint_events=True)

    def _models(self) -> list[str]:
        return model_ui.known_models(self._cfg)

    # ------------------------------------------------------------ ve

    def _paint(self, repaint_events: bool = False):
        tracker = quota.tracker()
        snap = tracker.snapshot()
        now = time.time()
        self._paint_now(snap, now)
        self._paint_models_table(tracker, snap, now)
        if repaint_events or self._events_signature(snap["su_kien"]) != self._painted_events_signature:
            self._paint_events(snap["su_kien"])

    @staticmethod
    def _events_signature(event_list: list[dict]):
        """
        Dau hieu "lich su da doi". KHONG dung len(): danh sach bi cat cung o
        MAX_EVENTS = 300, day du roi thi them su kien moi do dai van la 300 nen
        bang lich su dung im khong ve lai nua.
        """
        last = event_list[-1] if event_list else None
        return len(event_list), (last or {}).get("luc"), (last or {}).get("loai")

    def _paint_now(self, snap: dict, now: float):
        waiting = snap.get("dang_cho")
        if waiting:
            remaining = quota.format_countdown(waiting["den"] - now)
            reason = waiting["ly_do"]
            if reason == "tpm":
                text = tr("use_wait_tpm", remaining, waiting["chi_tiet"], waiting["model"])
            elif reason == "rpm":
                text = tr("use_wait_rpm", remaining, waiting["chi_tiet"], waiting["model"])
            elif reason == "thu_lai":
                text = tr("use_wait_retry", remaining, waiting["model"], tr("use_err_" + waiting["chi_tiet"]))
            else:
                text = tr("use_wait_all_locked", remaining, quota.format_local_time(waiting["den"], now),
                          waiting["chi_tiet"])
            self.waiting_label.setText(text)
            if reason == "het_model":
                self.waiting_label.setTextColor(*ERROR_COLOR)
            else:
                self.waiting_label.setTextColor(QColor(0, 0, 0), QColor(255, 255, 255))
        else:
            self.waiting_label.setText(tr("use_wait_none"))
            self.waiting_label.setTextColor(*SUCCESS_COLOR)
        parts = []
        for m in self._cfg.model_chain():
            describe = model_ui.describe_lock(m)
            parts.append(f"{m} ({describe})" if describe else m)
        self.chain_label.setText(tr("use_chain", "  →  ".join(parts)))
        reset_at = quota.next_daily_reset(now)
        self.reset_label.setText(tr("use_reset", quota.format_local_time(reset_at, now),
                                    quota.format_countdown(reset_at - now)))

    def _paint_models_table(self, tracker: quota.QuotaTracker, snap: dict, now: float):
        models = self._models()
        if [self.models_table.item(h, COL_MODEL).text() for h in range(self.models_table.rowCount())
                if self.models_table.item(h, COL_MODEL)] != models:
            selected = self._selected_model()
            self.models_table.setRowCount(len(models))
            for h, m in enumerate(models):
                _set_cell(self.models_table, h, COL_MODEL, m)
                if m == selected:
                    self.models_table.selectRow(h)
        error_color, ok_color = ERROR_COLOR[1 if isDarkTheme() else 0], SUCCESS_COLOR[1 if isDarkTheme() else 0]
        for h, m in enumerate(models):
            data = snap["model"].get(m, {})
            locked, until, reason, details = tracker.lock_status(m)
            if locked and until is None:
                _set_cell(self.models_table, h, COL_STATUS,
                          tr("use_status_locked_manual", model_ui.lock_reason_text(reason)),
                          error_color, details)
            elif locked:
                _set_cell(self.models_table, h, COL_STATUS,
                          tr("use_status_locked", quota.format_local_time(until, now),
                             quota.format_countdown(until - now), model_ui.lock_reason_text(reason)),
                          error_color, details)
            else:
                _set_cell(self.models_table, h, COL_STATUS, tr("use_status_ok"), ok_color)
            gh = tracker.limit(self._cfg, m)
            today = int(data.get("yeu_cau_hom_nay") or 0)
            _set_cell(self.models_table, h, COL_TODAY, f"{today} / {gh.rpd}" if gh.rpd else str(today),
                      error_color if gh.rpd and today >= gh.rpd else None)
            _set_cell(self.models_table, h, COL_TOKENS_TODAY, _fmt_num(data.get("token_hom_nay")))
            tokens_used = ga.model_rate_limiter(m).tokens_used()
            _set_cell(self.models_table, h, COL_TOKENS_MINUTE,
                      f"{_fmt_num(tokens_used)} / {_fmt_num(gh.tpm)}" if gh.tpm else _fmt_num(tokens_used))
            counts = data.get("dem_loi") or {}
            _set_cell(self.models_table, h, COL_ERRORS,
                      " · ".join(f"{tr('use_err_' + k)} {counts[k]}" for k in _ERROR_KINDS if counts.get(k)) or "0")
            last_error = data.get("loi_cuoi") or ""
            when = data.get("luc_loi_cuoi")
            _set_cell(self.models_table, h, COL_LAST_ERROR,
                      f"{datetime.fromtimestamp(when):%H:%M} {last_error}".replace("\n", " ")
                      if when and last_error else "", hint=last_error)
        self._update_buttons()

    def _paint_events(self, event_list: list[dict]):
        self._painted_events_signature = self._events_signature(event_list)
        items = list(reversed(event_list))[:200]
        self.events_table.setRowCount(len(items))
        error_color = ERROR_COLOR[1 if isDarkTheme() else 0]
        for h, event in enumerate(items):
            kind = event.get("loai", "")
            if kind == quota.EVENT_LOCK:
                name = tr("use_ev_khoa", model_ui.lock_reason_text(event.get("ly_do", "")))
            elif kind == quota.EVENT_SWITCH_MODEL:
                name = tr("use_ev_doi_model", event.get("tu_model", "?"), event.get("model", "?"))
                event = dict(event, noi_dung=model_ui.lock_reason_text(event.get("noi_dung", "")))
            elif kind == quota.EVENT_ERROR:
                name = tr("use_ev_loi", tr("use_err_" + event.get("loai_loi", "khac")))
            else:
                name = tr("use_ev_" + kind)
            color = error_color if kind in (quota.EVENT_LOCK, quota.EVENT_ERROR) else None
            when = datetime.fromtimestamp(event.get("luc") or 0)
            _set_cell(self.events_table, h, 0, when.strftime("%d/%m %H:%M:%S"))
            _set_cell(self.events_table, h, 1, event.get("model", ""))
            _set_cell(self.events_table, h, 2, name, color)
            _set_cell(self.events_table, h, 3, str(event.get("noi_dung", "")).replace("\n", " "),
                      hint=event.get("noi_dung", ""))

    # ------------------------------------------------------------ nut

    def _selected_model(self) -> str | None:
        row = self.models_table.currentRow()
        field = self.models_table.item(row, COL_MODEL) if row >= 0 else None
        return field.text() if field and self.models_table.selectedItems() else None

    def _update_buttons(self):
        m = self._selected_model()
        self.btn_unlock.setEnabled(bool(m) and quota.tracker().is_locked(m))

    def _unlock(self):
        m = self._selected_model()
        if not m:
            InfoBar.warning(tr("use_title"), tr("use_select_model"), parent=self, position=InfoBarPosition.TOP)
            return
        quota.tracker().unlock(m)
        events.quota_changed.emit()
        InfoBar.success(tr("use_title"), tr("use_unlocked", m), parent=self, position=InfoBarPosition.TOP)

    def _forget_quota(self):
        quota.tracker().forget_quota(self._selected_model())
        self._build_quota_grid()
        events.quota_changed.emit()

    def _reset_counters(self):
        quota.tracker().reset_counters(self._selected_model())
        events.quota_changed.emit()

    def _clear_events(self):
        quota.tracker().clear_history()
        self._paint(repaint_events=True)

    # ------------------------------------------------------------ luoi han muc

    def _build_quota_grid(self, add_model: str | None = None):
        # Giu so dang sua tren man hinh khi chi them mot dong.
        old = {m: ((d["tpm"].value(), d["rpm"].value(), d["rpd"].value()), d["khai_bao"])
               for m, d in self._quota_rows.items()} if add_model else {}
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                # An ngay: deleteLater chi xoa khi ve toi vong su kien, trong luc do dong cu van hien de len.
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._quota_rows = {}
        for col, key in enumerate(("use_col_model", "use_col_tpm", "use_col_rpm", "use_col_rpd", "use_col_learned")):
            self.grid.addWidget(StrongBodyLabel(tr(key), self.grid_frame), 0, col)
        models = list(dict.fromkeys([*self._cfg.model_quotas, *self._cfg.model_chain(), *model_ui.SUGGESTED_MODELS,
                                     *old, *([add_model] if add_model else [])]))
        tracker = quota.tracker()
        for h, m in enumerate(models, 1):
            declared = self._cfg.model_quotas.get(m)
            value, declared_flag = old.get(m) or (declared or (0, 0, 0), bool(declared) or m == add_model)
            label = BodyLabel(m if declared_flag else f"{m}  {tr('use_not_declared')}", self.grid_frame)
            self.grid.addWidget(label, h, 0)
            field = {}
            for col, (field_name, max_tries, step) in enumerate((("tpm", 100_000_000, 1000), ("rpm", 100_000, 1),
                                                                 ("rpd", 10_000_000, 1)), 1):
                spin = SpinBox(self.grid_frame)
                spin.setRange(0, max_tries)
                spin.setSingleStep(step)
                spin.setMinimumWidth(150)
                spin.setValue(int(value[col - 1]))
                self.grid.addWidget(spin, h, col)
                field[field_name] = spin
            learned = tracker.learned_limits(m)
            self.grid.addWidget(CaptionLabel(", ".join(f"{k} {v}" for k, v in learned.items()) or "—", self.grid_frame),
                                h, 4)
            btn_remove = TransparentToolButton(FluentIcon.DELETE, self.grid_frame)
            btn_remove.setToolTip(tr("use_btn_remove_row"))
            btn_remove.setEnabled(declared_flag)
            btn_remove.clicked.connect(lambda _=False, m=m: self._remove_quota_row(m))
            self.grid.addWidget(btn_remove, h, 5)
            field["khai_bao"] = declared_flag
            self._quota_rows[m] = field
        self.grid.setColumnStretch(4, 1)

    def _add_quota_row(self):
        m = self.new_model_edit.text().strip()
        if not m:
            return
        self.new_model_edit.clear()
        self._build_quota_grid(add_model=m)

    def _remove_quota_row(self, model: str):
        try:
            cio.delete_keys("QUOTAS", [model], CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("use_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._load_data()

    def _save_limits(self):
        to_write = {}
        for m, field in self._quota_rows.items():
            tracker = (field["tpm"].value(), field["rpm"].value(), field["rpd"].value())
            # Model chua khai bao ma de ca ba so 0 thi khong ghi (van dung han muc mac dinh / Google bao).
            if field["khai_bao"] or any(tracker):
                to_write[("QUOTAS", m)] = ", ".join(str(x) for x in tracker)
        try:
            cio.set_values(to_write, CONFIG_PATH)
            config.load_config(CONFIG_PATH)
        except Exception as e:
            InfoBar.error(tr("use_title"), str(e), parent=self, position=InfoBarPosition.TOP)
            return
        events.config_changed.emit(PAGE_NAME)
        self._load_data()
        InfoBar.success(tr("use_title"), tr("common_saved"), parent=self, position=InfoBarPosition.TOP)

    # ------------------------------------------------------------ ngon ngu

    def _set_column_titles(self):
        self.models_table.setHorizontalHeaderLabels([tr(k) for k in _COLUMN_TITLES])
        self.events_table.setHorizontalHeaderLabels([tr("use_col_time"), tr("use_col_model"), tr("use_col_event"),
                                                     tr("use_col_detail")])

    def _retranslate(self, _lang):
        self.title.setText(tr("use_title"))
        self.subtitle.setText(tr("use_subtitle"))
        for card in self._cards:
            card.retranslate()
        self.btn_unlock.setText(tr("use_btn_unlock"))
        self.btn_forget.setText(tr("use_btn_forget"))
        self.btn_reset.setText(tr("use_btn_reset_counts"))
        self.btn_open_log.setText(tr("use_btn_open_log"))
        self.new_model_edit.setPlaceholderText(tr("use_add_model_placeholder"))
        self.btn_add.setText(tr("use_btn_add"))
        self.btn_save_limits.setText(tr("common_save"))
        self.btn_clear_events.setText(tr("use_btn_clear_events"))
        self._set_column_titles()
        self._build_quota_grid()
        self._paint(repaint_events=True)
