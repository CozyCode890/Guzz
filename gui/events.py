"""
events.py
Tin hieu dung chung giua cac trang. Trang nao ghi config.txt thi phat
config_changed(ten trang); cac trang khac nap lai phan hien thi cua minh.

Kem theo la ui_state.json: nhung thu nho cua giao dien (kich thuoc cua so, thu muc
chon file lan cuoi). Ban cu ghi vao giao_dien.json voi khoa tieng Viet, lan dau mo
ban nay thi tu chuyen sang (xem _migrate_legacy_state).
"""

from __future__ import annotations

import json
import os

from PySide6.QtCore import QObject, Signal

from paths import LEGACY_UI_STATE_FILE, UI_STATE_FILE


class _Events(QObject):
    config_changed = Signal(str)      # ten trang vua ghi (de chinh no bo qua)
    log_font_size_changed = Signal(int)    # co chu moi cua khung nhat ky
    quota_changed = Signal()          # model bi khoa / mo khoa, so lieu su dung doi (xem quota.py)


events = _Events()

# khoa cu trong giao_dien.json -> khoa moi trong ui_state.json
_LEGACY_KEYS = {"cua_so": "window", "thu_muc_chon_file_cuoi": "last_browse_folder"}
_LEGACY_WINDOW_KEYS = {"phong_to": "maximized"}


def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _migrate_legacy_state() -> dict:
    """giao_dien.json (ban truoc 1.2) -> ui_state.json, doi ten khoa. Chi lam mot lan."""
    data = _read_json(LEGACY_UI_STATE_FILE)
    if not data:
        return {}
    new = {}
    for key, value in data.items():
        key = _LEGACY_KEYS.get(key, key)
        if key == "window" and isinstance(value, dict):
            value = {_LEGACY_WINDOW_KEYS.get(k, k): v for k, v in value.items()}
        new[key] = value
    _write_json(new)
    return new


def read_ui_state() -> dict:
    """Nhung thu nho cua giao dien (kich thuoc cua so, thu muc chon file lan cuoi), khong nam trong config.txt."""
    if not os.path.exists(UI_STATE_FILE) and os.path.exists(LEGACY_UI_STATE_FILE):
        return _migrate_legacy_state()
    return _read_json(UI_STATE_FILE)


def _write_json(data: dict):
    try:
        os.makedirs(os.path.dirname(UI_STATE_FILE), exist_ok=True)
        tmp = UI_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, UI_STATE_FILE)
    except OSError:
        pass


def write_ui_state(**fields):
    data = read_ui_state()
    data.update(fields)
    _write_json(data)


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
su_kien = events
doc_trang_thai = read_ui_state
ghi_trang_thai = write_ui_state
