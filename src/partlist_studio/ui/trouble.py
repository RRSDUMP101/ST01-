"""เมื่อโปรแกรมเจอข้อผิดพลาดที่ไม่คาดคิด: it is written down, the user is told in plain words, and the program goes on.

PySide prints an exception of a button on a console nobody sees and goes on as if nothing had happened: the user presses the
button again and again. Here every such error goes to a file in the data folder, and one window says that it happened, that
the work is still there, and how to send the file.
"""

from __future__ import annotations

import faulthandler
import platform
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import APP_NAME, __version__
from .widgets import ERROR_LOGS

LARGEST = 1_000_000  # bytes of the log; then the old one is put aside
AGAIN = 30.0  # s: the same error does not open a second window within that time


class Trouble(QObject):
    """Catches what nobody caught. One for the program; `install` puts it in place."""

    happened = Signal(str, str)  # what, the whole text – from any thread

    def __init__(self, folder: str | Path, parent=None):
        super().__init__(parent)
        self.folder = Path(folder)
        self.file = self.folder / "errors.log"
        self.count = 0
        self._told: dict[str, float] = {}
        self._crash = None
        self.window: QMessageBox | None = None
        self.happened.connect(self._tell, Qt.QueuedConnection)

    def install(self) -> Trouble:
        self._before = sys.excepthook, threading.excepthook
        sys.excepthook = self.caught
        threading.excepthook = lambda a: self.caught(a.exc_type, a.exc_value, a.exc_traceback)
        ERROR_LOGS.append(self.write)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._crash = open(self.folder / "crash.log", "a", encoding="utf-8")  # noqa: SIM115 - open as long as the program runs
            faulthandler.enable(self._crash)  # a crash inside a library: where it was
        except (OSError, RuntimeError):
            self._crash = None
        return self

    def remove(self) -> None:
        sys.excepthook, threading.excepthook = self._before
        if self.write in ERROR_LOGS:
            ERROR_LOGS.remove(self.write)
        if self._crash is not None:
            faulthandler.disable()
            self._crash.close()
            self._crash = None

    def caught(self, kind, value, trace) -> None:
        if issubclass(kind, (KeyboardInterrupt, SystemExit)):
            sys.__excepthook__(kind, value, trace)
            return
        text = "".join(traceback.format_exception(kind, value, trace))
        self.count += 1
        self.write(text)
        if sys.stderr is not None:
            sys.stderr.write(text)
        self.happened.emit(f"{kind.__name__}: {value}"[:300], text)

    def write(self, text: str) -> None:
        """Never the cause of another error."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if self.file.is_file() and self.file.stat().st_size > LARGEST:
                self.file.replace(self.folder / "errors.old.log")
            with open(self.file, "a", encoding="utf-8") as f:
                f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} · {APP_NAME} {__version__} · {platform.platform()}\n{text}")
        except OSError:
            pass

    def _tell(self, what: str, text: str) -> None:
        now = time.monotonic()
        if self.window is not None or now - self._told.get(what, -AGAIN) < AGAIN:
            return
        self._told[what] = now
        while QApplication.overrideCursor() is not None:  # the busy pointer of what broke off
            QApplication.restoreOverrideCursor()
        box = QMessageBox(QMessageBox.Warning, "พบข้อผิดพลาด", "คำสั่งล่าสุดทำไม่สำเร็จ เพราะโปรแกรมเจอข้อผิดพลาดที่ไม่คาดคิด\n\n"
                          "งานที่เปิดอยู่ยังอยู่ครบ – บันทึกงานไว้ก่อน แล้วใช้งานต่อได้ ถ้าเกิดซ้ำให้ส่งไฟล์บันทึกข้อผิดพลาดให้ผู้ดูแลโปรแกรม",
                          QMessageBox.NoButton, QApplication.activeWindow())
        box.setInformativeText(f"{what}\n\nบันทึกไว้ที่ {self.file}")
        box.setDetailedText(text)
        folder = box.addButton("เปิดโฟลเดอร์บันทึก", QMessageBox.ActionRole)
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        go_on = box.addButton("ใช้งานต่อ", QMessageBox.AcceptRole)
        box.setDefaultButton(go_on)
        box.setEscapeButton(go_on)
        box.setAttribute(Qt.WA_DeleteOnClose, True)
        box.setModal(False)
        self.window = box
        box.finished.connect(self._closed)
        box.show()

    def _closed(self, _result: int = 0) -> None:
        self.window = None
