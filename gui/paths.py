"""
paths.py
Dua thu muc code (APP_DIR) va gui/ vao sys.path roi xuat lai cac duong dan cua
app_paths.py. Python embeddable (runtime\\python cua ban cai cu) doc file ._pth nen KHONG
tu them thu muc cua script vao sys.path, vi vay main.py import file nay dau tien.
"""

import os
import sys

GUI_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.dirname(GUI_DIR), GUI_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app_paths import (  # noqa: E402,F401
    APP_DIR, DEFAULT_CONFIG_TEMPLATE, CONFIG_PATH, DATA_DIR, SHARED_DIR, ICON_PATH, INSTALL_SCRIPT, APP_NAME,
    ensure_data_dir, log_path, to_abs_path,
)

VERSION = "1.2.0"
UI_STATE_FILE = os.path.join(DATA_DIR, "ui_state.json")
# Ban truoc 1.2 ghi trang thai giao dien vao day (khoa tieng Viet), xem events.py.
LEGACY_UI_STATE_FILE = os.path.join(DATA_DIR, "giao_dien.json")
