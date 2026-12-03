"""
main.py
App GUI cua Guzz (giao dien Fluent giong GoogleAITranscribe, PySide6-Fluent-Widgets).

    runtime\\python\\pythonw.exe gui\\main.py                 # mo cua so
    runtime\\python\\pythonw.exe gui\\main.py "a.m4a" "b.mp4" # mo va them san file vao danh sach

Chi mot ban chay cung luc: ban thu hai ket noi toi QLocalServer cua ban dang
chay, gui danh sach file (neu co) roi tu thoat. Nho vay "Open with Guzz" hay keo
file tha len shortcut deu vao chung mot danh sach.
"""

from __future__ import annotations

import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import paths  # noqa: E402,F401  (dua APP_DIR va gui\ vao sys.path)

from PySide6.QtCore import QEvent, QProcess, QRect, QTimer  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402
from qfluentwidgets import (  # noqa: E402
    FluentIcon, FluentWindow, InfoBar, InfoBarPosition, MessageBox, NavigationItemPosition, PushButton,
)

import config  # noqa: E402
import transcribe  # noqa: E402
import google_ai as ga  # noqa: E402
import quota  # noqa: E402
import win_taskbar  # noqa: E402
from i18n import translator, set_language, tr  # noqa: E402
from log_bridge import QtLogHandler  # noqa: E402
from paths import APP_DIR, CONFIG_PATH, DATA_DIR, ICON_PATH, VERSION, ensure_data_dir  # noqa: E402
from events import read_ui_state, write_ui_state, events  # noqa: E402

from pages.audio import AudioPage  # noqa: E402
from pages.transcribe import TranscribePage  # noqa: E402
from pages.google_ai import GoogleAIPage  # noqa: E402
from pages.quota import QuotaPage  # noqa: E402
from pages.logs import LogsPage  # noqa: E402
from pages.speaker import SpeakerPage  # noqa: E402
from pages.settings import SettingsPage, apply_appearance  # noqa: E402

SINGLE_INSTANCE_KEY = "Guzz_SingleInstance_v1"

# Nhip hoi so theo doi han muc. Dang chuyen doi thi hoi tung giay (khoa model / doi
# model phai hien gan nhu tuc thi); luc ranh thi khong co gi doi ngoai khoa tu het han,
# cham vai giay khong ai thay. Thu nho cua so thi thoi han khong hoi nua.
QUOTA_POLL_MS_BUSY = 1000
QUOTA_POLL_MS_IDLE = 5000


def _load_config_safe() -> config.Config:
    try:
        return config.load_config(CONFIG_PATH)
    except Exception:
        return config.Config()


def _send_to_running_instance(files: list[str]) -> bool:
    """Tra ve True neu da co mot ban dang chay (va da gui danh sach file cho no)."""
    socket = QLocalSocket()
    socket.connectToServer(SINGLE_INSTANCE_KEY)
    if not socket.waitForConnected(300):
        return False
    socket.write(("\n".join(files) or "\n").encode("utf-8"))
    socket.flush()
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


class MainWindow(FluentWindow):
    def __init__(self, cfg: config.Config):
        super().__init__()
        self.setWindowIcon(QIcon(ICON_PATH))
        self.resize(1120, 800)
        self.setMinimumSize(900, 620)
        self.tray: QSystemTrayIcon | None = None

        self.log_handler = QtLogHandler()
        self._setup_logging(cfg)

        self.transcribe_page = TranscribePage(self.log_handler, self)
        self.audio_page = AudioPage(self)
        self.google_page = GoogleAIPage(self)
        self.speaker_page = SpeakerPage(self)
        self.quota_page = QuotaPage(self)
        self.logs_page = LogsPage(self.log_handler, self)
        self.settings_page = SettingsPage(self)

        self._pages = [
            (self.transcribe_page, FluentIcon.MICROPHONE, "nav_convert", NavigationItemPosition.TOP),
            (self.audio_page, FluentIcon.MUSIC, "nav_audio", NavigationItemPosition.TOP),
            (self.google_page, FluentIcon.ROBOT, "nav_google", NavigationItemPosition.TOP),
            (self.speaker_page, FluentIcon.PEOPLE, "nav_speakers", NavigationItemPosition.TOP),
            (self.quota_page, FluentIcon.SPEED_MEDIUM, "nav_usage", NavigationItemPosition.TOP),
            (self.logs_page, FluentIcon.HISTORY, "nav_logs", NavigationItemPosition.TOP),
            (self.settings_page, FluentIcon.SETTING, "nav_settings", NavigationItemPosition.BOTTOM),
        ]
        for page, icon, key, pos in self._pages:
            self.addSubInterface(page, icon, tr(key), pos)
        self._pages_by_name = {"google": self.google_page, "speakers": self.speaker_page,
                               "audio": self.audio_page, "settings": self.settings_page,
                               "quota": self.quota_page, "logs": self.logs_page}

        self.setWindowTitle(tr("app_title"))
        self.setMicaEffectEnabled(cfg.mica)
        # Phai dat truoc show() thi nut taskbar moi lay dung icon. Xem win_taskbar.
        win_taskbar.set_window_app_id(int(self.winId()))
        if cfg.remember_window_size:
            self._restore_geometry()

        self.transcribe_page.queue_finished.connect(self._notify_done)
        for page in (self.transcribe_page, self.speaker_page, self.quota_page):
            page.open_page_requested.connect(lambda name: self.switchTo(self._pages_by_name[name]))
        self.settings_page.restart_requested.connect(self._restart)
        self.settings_page.mica_toggled.connect(self.setMicaEffectEnabled)
        translator.retranslate.connect(self._retranslate)
        self._create_local_server()
        QTimer.singleShot(800, self._remind_api_key)

        # Luong chuyen doi khoa / mo khoa model, hoac khoa tu het han: bao cac trang ve lai o chon model.
        self._quota_revision = quota.tracker().revision()
        self.quota_timer = QTimer(self)
        self.quota_timer.setInterval(QUOTA_POLL_MS_IDLE)
        self.quota_timer.timeout.connect(self._check_quota)
        self.quota_timer.start()

    def _check_quota(self):
        interval = QUOTA_POLL_MS_BUSY if self.transcribe_page.is_running() else QUOTA_POLL_MS_IDLE
        if self.quota_timer.interval() != interval:
            self.quota_timer.setInterval(interval)
        revision = quota.tracker().revision()
        if revision != self._quota_revision:
            self._quota_revision = revision
            events.quota_changed.emit()

    def _setup_logging(self, cfg: config.Config):
        try:
            transcribe.setup_logging(cfg)
        except Exception as e:
            print(f"Khong cai duoc nhat ky: {e}", file=sys.stderr)
        transcribe.log.addHandler(self.log_handler)
        if not transcribe.log.level:
            transcribe.log.setLevel(logging.INFO)
        transcribe.log.info("=" * 70)
        transcribe.log.info("Guzz %s khoi dong. Du lieu: %s", VERSION, DATA_DIR)

    # ------------------------------------------------------------ cua so

    def _restore_geometry(self):
        saved = read_ui_state().get("window")
        if not isinstance(saved, dict):
            return
        screen = QApplication.primaryScreen().availableVirtualGeometry()
        x, y, w, h = (int(saved.get(k, 0)) for k in ("x", "y", "w", "h"))
        # Man hinh phu da rut ra thi khong dat cua so ra ngoai vung nhin thay.
        if w >= 900 and h >= 620 and screen.intersects(QRect(x, y, w, h).adjusted(40, 40, -40, -40)):
            self.setGeometry(x, y, w, h)
        if saved.get("maximized"):
            self.showMaximized()

    def _save_geometry(self):
        g = self.normalGeometry() if self.isMaximized() else self.geometry()
        write_ui_state(window={"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height(),
                               "maximized": self.isMaximized()})

    def add_files(self, files: list[str]):
        if files:
            self.switchTo(self.transcribe_page)
            self.transcribe_page.add_files(files)

    def _remind_api_key(self):
        if ga.get_api_key():
            return
        bar = InfoBar.warning(tr("app_title"), tr("conv_no_key"), parent=self.transcribe_page,
                              position=InfoBarPosition.TOP, duration=10000)
        button = PushButton(tr("conv_go_google"))
        button.clicked.connect(lambda: self.switchTo(self.google_page))
        bar.addWidget(button)

    # ------------------------------------------------------------ mot ban duy nhat

    def _create_local_server(self):
        QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
        self.local_server = QLocalServer(self)
        self.local_server.listen(SINGLE_INSTANCE_KEY)
        self.local_server.newConnection.connect(self._on_new_connection)

    def _on_new_connection(self):
        socket = self.local_server.nextPendingConnection()
        if not socket:
            return
        data = b""
        if socket.bytesAvailable() > 0 or socket.waitForReadyRead(500):
            data = bytes(socket.readAll().data())
            while socket.waitForReadyRead(100):
                data += bytes(socket.readAll().data())
        socket.disconnectFromServer()
        self.showNormal()
        self.activateWindow()
        self.raise_()
        self.add_files([p for p in data.decode("utf-8", "replace").splitlines() if p.strip()])

    # ------------------------------------------------------------ thong bao

    def _notify_done(self, done_count: int, error_count: int, stopped: bool):
        if stopped:
            return
        cfg = _load_config_safe()
        if cfg.sound_when_done:
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION if error_count else winsound.MB_ICONASTERISK)
            except Exception:
                QApplication.beep()
        if not cfg.notify_when_done:
            return
        QApplication.alert(self, 0)
        if self.isActiveWindow():
            return
        # Windows chi hien thong bao cua mot icon dang nam o khay; icon tu an khi mo lai cua so.
        if self.tray is None:
            self.tray = QSystemTrayIcon(QIcon(ICON_PATH), self)
            self.tray.setToolTip(tr("app_title"))
            self.tray.activated.connect(lambda _: (self.showNormal(), self.activateWindow()))
            self.tray.messageClicked.connect(lambda: (self.showNormal(), self.activateWindow()))
        self.tray.show()
        self.tray.showMessage(tr("app_title"), tr("notify_done", done_count, error_count),
                              QSystemTrayIcon.MessageIcon.Warning if error_count
                              else QSystemTrayIcon.MessageIcon.Information,
                              8000)

    def changeEvent(self, e):
        super().changeEvent(e)
        # FluentWindow goi changeEvent ngay trong __init__ cua lop cha, truoc khi co self.tray.
        if getattr(self, "tray", None) is not None and self.isActiveWindow():
            QTimer.singleShot(3000, lambda: self.tray.hide() if self.isActiveWindow() else None)
        # Thu nho xuong thanh tac vu: khong ai nhin thi khoi hoi han muc.
        timer = getattr(self, "quota_timer", None)
        if timer is not None and e.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                timer.stop()
            elif not timer.isActive():
                timer.start()
                self._check_quota()    # bat kip nhung gi da doi luc thu nho

    # ------------------------------------------------------------ thoat

    def closeEvent(self, event):
        if self.transcribe_page.is_running():
            valid = MessageBox(tr("close_title"), tr("close_body"), self)
            valid.yesButton.setText(tr("close_yes"))
            valid.cancelButton.setText(tr("common_cancel"))
            if not valid.exec():
                event.ignore()
                return
            self.transcribe_page.request_stop_and_wait(20000)
        if _load_config_safe().remember_window_size:
            self._save_geometry()
        self._cleanup()
        event.accept()
        super().closeEvent(event)

    def _cleanup(self):
        try:
            self.local_server.close()
            QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
        except Exception:
            pass
        if self.tray is not None:
            self.tray.hide()

    def _restart(self):
        if self.transcribe_page.is_running():
            InfoBar.warning(tr("app_title"), tr("restart_busy"), parent=self.stackedWidget.currentWidget(),
                            position=InfoBarPosition.TOP)
            return
        if _load_config_safe().remember_window_size:
            self._save_geometry()
        self._cleanup()
        QProcess.startDetached(sys.executable, [os.path.abspath(__file__)], APP_DIR)
        QApplication.instance().quit()

    def _retranslate(self, _lang):
        self.setWindowTitle(tr("app_title"))
        for page, _, key, _ in self._pages:
            item = self.navigationInterface.widget(page.objectName())
            if item:
                item.setText(tr(key))


def main():
    data_error = config_backup = None
    try:
        ensure_data_dir()
    except OSError as e:
        data_error = e
    try:
        # config.txt cua ban cu (section / key tieng Viet) -> dang moi, giu lai ban cu.
        config_backup = config.upgrade_legacy_config(CONFIG_PATH)
    except Exception as e:
        config_backup = None
        print(f"Khong doi duoc config.txt cu sang dang moi: {e}", file=sys.stderr)
    cfg = _load_config_safe()
    if cfg.scale != "auto":
        os.environ["QT_SCALE_FACTOR"] = cfg.scale
    win_taskbar.set_process_app_id()

    app = QApplication(sys.argv)
    app.setApplicationName("Guzz")
    app.setWindowIcon(QIcon(ICON_PATH))

    files = [os.path.abspath(a) for a in sys.argv[1:] if os.path.exists(a)]
    if _send_to_running_instance(files):
        sys.exit(0)

    set_language(cfg.ui_language)
    apply_appearance(cfg)

    window = MainWindow(cfg)
    window.show()
    if data_error:
        transcribe.log.error("Khong tao duoc thu muc du lieu %s: %s", DATA_DIR, data_error)
    if config_backup:
        transcribe.log.info("Da doi config.txt sang dang moi (section / key tieng Anh). Ban cu: %s", config_backup)
    if files:
        window.add_files(files)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
