"""
luong.py
Cac QThread cua app. Viec nang (xu ly am thanh, goi Google, pyannote) chay o day
de cua so khong bi dung hinh; logic that nam trong transcribe.py / diarization.py.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading

from PySide6.QtCore import QThread, Signal

import audio_io
import config
import transcribe
import google_ai as ga
import quota
import diarization
from paths import CONFIG_PATH

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _keep_awake(on: bool):
    """Giu may thuc trong luc chuyen (chi luong goi ham nay). Man hinh van tat theo cai dat Windows."""
    if sys.platform != "win32":
        return
    try:
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


class TranscribeThread(QThread):
    """
    Chuyen lan luot cac file trong hang doi. Hang doi la danh sach (row_id, duong_dan)
    dung chung voi giao dien (co khoa): trong luc dang chay van them / bo file duoc.
    """

    file_started = Signal(int)                  # ma dong
    progress = Signal(int, str, float, dict)     # ma dong, giai doan, ty le ca file, tham so
    file_done = Signal(int, object)             # ma dong, FileResult
    file_failed = Signal(int, str)                 # ma dong, thong bao
    file_cancelled = Signal(int)
    all_done = Signal(int, int, bool)                # so file xong, so file loi, bi dung giua chung

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._queue: list[tuple[int, str]] = []
        self._stop_requested = False

    def enqueue(self, row_id: int, path: str):
        with self._lock:
            self._queue.append((row_id, path))

    def dequeue(self, row_id: int):
        with self._lock:
            self._queue = [(m, p) for m, p in self._queue if m != row_id]

    def _take_next(self):
        with self._lock:
            return self._queue.pop(0) if self._queue else None

    def request_stop(self):
        self._stop_requested = True

    def is_stopping(self) -> bool:
        return self._stop_requested

    def run(self):
        done_count = error_count = 0
        cfg = None
        client = None
        kept_awake = False
        try:
            while not self._stop_requested:
                item = self._take_next()
                if item is None:
                    break
                row_id, path = item
                try:
                    cfg = config.load_config(CONFIG_PATH)
                except Exception as e:
                    if cfg is None:
                        self.file_failed.emit(row_id, f"config.txt: {e}")
                        error_count += 1
                        break
                    transcribe.log.error("Khong doc duoc config.txt (%s), dung cai dat cu.", e)
                if cfg.keep_awake and not kept_awake:
                    _keep_awake(True)
                    kept_awake = True
                audio_io.custom_ffmpeg_path = cfg.ffmpeg_path
                key = ga.get_api_key()
                if client is None or client.api_key != key:
                    client = ga.Client(key, timeout=cfg.timeout_seconds,
                                       tracker=quota.tracker()) if key else None

                self.file_started.emit(row_id)
                try:
                    result = transcribe.transcribe_single_file(
                        cfg, path, client, should_stop=self.is_stopping,
                        report=lambda stage, fraction, params, row_id=row_id:
                        self.progress.emit(row_id, stage, fraction, params))
                except ga.Stopped:
                    transcribe.log.info("Da dung giua chung %s. Bam Bat dau de lam tiep tu doan dang do.",
                                        os.path.basename(path))
                    self.file_cancelled.emit(row_id)
                    break
                except ga.GoogleAIError as e:
                    error_count += 1
                    transcribe.log.error("Google AI bao loi khi chuyen %s: %s", os.path.basename(path), e)
                    self.file_failed.emit(row_id, str(e))
                    if e.stop_queue:
                        transcribe.log.error("Loi nay se lap lai o moi file: dung hang doi.")
                        break
                    if cfg.queue_on_error == config.ON_ERROR_STOP:
                        break
                except config.ConstraintError as e:
                    error_count += 1
                    transcribe.log.error("%s", e)
                    self.file_failed.emit(row_id, str(e))
                    break
                except diarization.DiarizationError as e:
                    error_count += 1
                    transcribe.log.error("%s", e)
                    self.file_failed.emit(row_id, str(e))
                    if e.env_error or cfg.queue_on_error == config.ON_ERROR_STOP:
                        break
                except Exception as e:
                    error_count += 1
                    transcribe.log.exception("Loi khi chuyen %s: %s", os.path.basename(path), e)
                    self.file_failed.emit(row_id, f"{type(e).__name__}: {e}")
                    if cfg.queue_on_error == config.ON_ERROR_STOP:
                        break
                else:
                    done_count += 1
                    self.file_done.emit(row_id, result)
        finally:
            if kept_awake:
                _keep_awake(False)
            # File con lai trong hang doi (bi dung, hoac dung vi loi) tro ve trang thai cho.
            with self._lock:
                remaining, self._queue = self._queue, []
            for row_id, _ in remaining:
                self.file_cancelled.emit(row_id)
            self.all_done.emit(done_count, error_count, self._stop_requested)


class DurationProbeThread(QThread):
    """Doc thoi luong cac file vua them (ffmpeg -i), khong chan giao dien."""

    result_ready = Signal(int, float)

    def __init__(self, files: list[tuple[int, str]], ffmpeg: str, parent=None):
        super().__init__(parent)
        self.files = files
        self.ffmpeg = ffmpeg

    def run(self):
        audio_io.custom_ffmpeg_path = self.ffmpeg
        for row_id, p in self.files:
            sec = audio_io.get_audio_duration(p)
            if sec is not None:
                self.result_ready.emit(row_id, sec)


class CheckConnectionThread(QThread):
    """Liet ke model bang key dang nhap tren man hinh (chua can bam Luu)."""
    done = Signal(bool, str, list)

    def __init__(self, api_key: str, parent=None):
        super().__init__(parent)
        self.api_key = api_key

    def run(self):
        try:
            model = ga.Client(self.api_key, timeout=30).list_models()
        except ga.GoogleAIError as e:
            self.done.emit(False, str(e), [])
            return
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}", [])
            return
        self.done.emit(True, "", model)


class CheckDiarizationThread(QThread):
    """Nap thu model pyannote bang cai dat dang hien tren man hinh. Lan dau co the phai tai model."""
    line = Signal(str)
    done = Signal(bool, dict, list)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg

    def run(self):
        try:
            ok, info, message = diarization.check_environment(self.cfg, on_line=self.line.emit)
        except Exception as e:
            ok, info, message = False, {}, [f"{type(e).__name__}: {e}"]
        self.done.emit(ok, info, message)
