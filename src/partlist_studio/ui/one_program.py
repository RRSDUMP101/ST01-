"""One program for one set of data. Two programs that write the same files would each undo what the other saved.

    <data>/program.lock     held while the program is open; a lock of a program that ended or crashed on this computer
                            is found out and taken away (Qt remembers the computer and the process in it)
    a local socket          the second start asks the first program to come to the front (and to open the file that was
                            double-clicked), and ends

The data may lie in a folder that another computer opens too. That one cannot be asked to come to the front: the person
is told which computer it is."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Qt, QSysInfo, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import APP_NAME

LOCK = "program.lock"
SUFFIX = ".rrspl"
OK = b"ok\n"
MAX_ASK = 16_384  # bytes of a question


# --------------------------------------------------------------------------
# The lock
# --------------------------------------------------------------------------
@dataclass
class Holder:
    """Who has the data open."""

    pid: int = 0
    host: str = ""
    here: bool = True  # on this computer


def claim(data_dir: str | Path, wait_s: float = 20) -> QLockFile | None:
    """The lock of this data, kept as long as the program is open. None: another program has it (after wait_s seconds).
    Where no lock can be made (a folder without the right to write) the program opens as it always did."""
    path = Path(data_dir) / LOCK
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)  # a lock is never too old: the program may be open for weeks
    if lock.tryLock(int(max(0.0, wait_s) * 1000)) or lock.error() != QLockFile.LockError.LockFailedError:
        return lock
    if _says_nothing(path) and drop(data_dir) and lock.tryLock(0):
        return lock
    return None


def holder(data_dir: str | Path) -> Holder | None:
    """Who holds the lock; None: nobody, or the file does not say."""
    lines = _lines(Path(data_dir) / LOCK)
    if len(lines) < 3 or not lines[0].isdigit():
        return None
    machine, mine = lines[3] if len(lines) > 3 else "", bytes(QSysInfo.machineUniqueId()).decode("utf-8", "replace")
    here = machine == mine if machine and mine else lines[2] == QSysInfo.machineHostName()
    return Holder(int(lines[0]), lines[2], here)


def _lines(path: Path) -> list[str]:
    try:
        return path.read_bytes()[:4096].decode("utf-8", "replace").split("\n")
    except OSError:
        return []


def _says_nothing(path: Path) -> bool:
    """The computer lost its power while the lock was written: a file without a name in it. (One that is only a moment
    old is being written now.)"""
    try:
        old = time.time() - path.stat().st_mtime > 5
    except OSError:
        return False
    lines = _lines(path)
    return old and not (len(lines) >= 3 and lines[0].isdigit())


def drop(data_dir: str | Path) -> bool:
    """Take away a lock whose program is gone. False: a program really holds it (as far as the system can tell)."""
    path = Path(data_dir) / LOCK
    try:
        if sys.platform != "win32":  # on Windows a file that is held cannot be deleted
            import fcntl

            with open(path, "r+b") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                except OSError:  # a shared folder that knows no such locks: the caller asked the person
                    pass
        os.remove(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


# --------------------------------------------------------------------------
# The second start asks the first program
# --------------------------------------------------------------------------
def server_name(data_dir: str | Path) -> str:
    folder = os.path.normcase(os.path.realpath(data_dir))
    return "rrs-" + hashlib.sha1(folder.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def file_of(args: list[str]) -> str:
    """The Part List to open, with its whole path (the first program was started in another folder)."""
    return next((os.path.abspath(a) for a in args if a.endswith(SUFFIX)), "")


def show_first(data_dir: str | Path, args: list[str], wait_s: float = 3.0) -> bool:
    """Ask the program that has this data to come to the front and to open the file of `args`. True only when it
    answered: one that is just closing, or not up yet, does not."""
    sock = QLocalSocket()
    sock.connectToServer(server_name(data_dir))
    try:
        if not sock.waitForConnected(500):
            return False
        _let_it_come_up()
        sock.write(json.dumps({"open": file_of(args)}).encode("utf-8") + b"\n")
        sock.flush()
        end, answer = time.monotonic() + wait_s, b""
        while len(answer) < len(OK) and time.monotonic() < end:
            if sock.bytesAvailable() or sock.waitForReadyRead(50):
                answer += bytes(sock.readAll())
            elif sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
                break
        return answer == OK
    finally:
        sock.abort()


def _let_it_come_up() -> None:
    """Windows lets only the program the person just started put a window in front: pass that right on."""
    if sys.platform == "win32":
        import ctypes

        with contextlib.suppress(OSError, AttributeError):
            ctypes.windll.user32.AllowSetForegroundWindow(-1)


class FirstProgram(QObject):
    """The first program listens for the second starts."""

    def __init__(self, data_dir: str | Path, parent=None):
        super().__init__(parent)
        self.window = None
        self._asked: list[QLocalSocket] = []  # before the window was there
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._come)
        name = server_name(data_dir)
        QLocalServer.removeServer(name)  # what a crashed program left (this one holds the lock)
        self._server.listen(name)

    def use(self, window) -> None:
        """The window is there: who asked meanwhile gets the answer."""
        self.window = window
        asked, self._asked = self._asked, []
        for sock in asked:
            self._read(sock)

    def close(self) -> None:
        self.window = None
        self._server.close()

    def _come(self) -> None:
        while (sock := self._server.nextPendingConnection()) is not None:
            sock.disconnected.connect(lambda s=sock: self._gone(s))
            sock.readyRead.connect(lambda s=sock: self._read(s))
            self._read(sock)

    def _gone(self, sock: QLocalSocket) -> None:
        if sock in self._asked:
            self._asked.remove(sock)
        sock.deleteLater()

    def _read(self, sock: QLocalSocket) -> None:
        if sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            return  # it did not wait: it asks again
        if self.window is None:
            if sock not in self._asked:
                self._asked.append(sock)
            return
        if not self.window.isVisible():  # closing: the second start waits for the lock and opens itself
            sock.abort()
            return
        if not sock.canReadLine():
            if sock.bytesAvailable() > MAX_ASK:
                sock.abort()
            return
        try:
            path = str(json.loads(bytes(sock.readLine(MAX_ASK)).decode("utf-8")).get("open") or "")
        except (ValueError, AttributeError):
            sock.abort()
            return
        sock.write(OK)
        sock.flush()
        sock.disconnectFromServer()
        QTimer.singleShot(0, lambda: self._show(path))

    def _show(self, path: str) -> None:
        window = self.window
        if window is None:
            return
        busy = window.busy_with()
        if window.keying:  # another window in front would get what is being typed into Express
            QApplication.alert(window)
        else:
            come_to_front(window)
        if not path.endswith(SUFFIX):
            window.state.notify("โปรแกรมเปิดอยู่แล้ว – กำลังสลับไปหน้าต่างเดิม")
        elif busy:
            window.state.notify(f"ยังไม่ได้เปิด {Path(path).name} – {busy}")
        else:
            window.actions.open(path)


def come_to_front(window) -> None:
    window.setWindowState((window.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
    for w in (window, QApplication.activeModalWidget()):  # a question that is open stays on top
        if w is not None:
            w.show()
            w.raise_()
            w.activateWindow()


# --------------------------------------------------------------------------
# At the start of the program
# --------------------------------------------------------------------------
def begin(data_dir: str | Path, args: list[str], wait_s: float = 20, ask=None) -> QLockFile | None:
    """The lock, or None: this start ends (the first program came to the front, or the person chose to close).
    ask(holder, data_dir) -> try again? - the message when the data stays held."""
    ask = ask or ask_person
    while True:
        lock = claim(data_dir, 0)
        if lock is not None:
            return lock
        who = holder(data_dir)
        end = time.monotonic() + (wait_s if who is None or who.here else min(wait_s, 2))
        while True:  # it may be starting, or closing for an update
            if (who is None or who.here) and show_first(data_dir, args):
                return None
            left = end - time.monotonic()
            lock = claim(data_dir, max(0.0, min(1.0, left)))
            if lock is not None:
                return lock
            if left <= 0:
                break
        if not ask(holder(data_dir) or Holder(), data_dir):
            return None


def message(who: Holder, data_dir: str | Path) -> tuple[str, str]:
    """Title and text for the person."""
    if who.here:
        return ("โปรแกรมเปิดอยู่แล้ว",
                "โปรแกรมเปิดอยู่แล้วบนเครื่องนี้ แต่ยังไม่ตอบ – อาจกำลังทำงานที่สั่งไว้ กำลังปิด หรือเปิดไว้โดยผู้ใช้อื่นของเครื่องนี้\n\n"
                "รอสักครู่แล้วกด ลองอีกครั้ง")
    return (f"ข้อมูลเปิดอยู่ที่เครื่อง {who.host}",
            f"เครื่อง {who.host} กำลังเปิดโปรแกรมกับข้อมูลชุดเดียวกันนี้อยู่ จึงยังเปิดที่เครื่องนี้ไม่ได้ "
            "(ถ้าเปิดพร้อมกัน ข้อมูลที่บันทึกจะทับกัน)\n\n"
            f"ปิดโปรแกรมที่เครื่อง {who.host} ก่อน แล้วกด ลองอีกครั้ง\n"
            "ถ้าต้องการใช้หลายเครื่องพร้อมกัน ให้แต่ละเครื่องเก็บข้อมูลไว้ในเครื่องตัวเอง แล้วตั้งที่ "
            "ตั้งค่า › คอมหลายเครื่อง – ใช้ข้อมูลชุดเดียวกัน\n\n"
            f"โฟลเดอร์ข้อมูล: {data_dir}")


def ask_person(who: Holder, data_dir: str | Path) -> bool:
    app = QApplication.instance()
    was = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)  # the program may go on after this window
    try:
        title, text = message(who, data_dir)
        box = QMessageBox(QMessageBox.Icon.Warning, title, text)
        again = box.addButton("ลองอีกครั้ง", QMessageBox.ButtonRole.AcceptRole)
        leave = box.addButton("ปิด", QMessageBox.ButtonRole.RejectRole)
        gone = None if who.here else box.addButton("เครื่องนั้นปิดไปแล้ว…", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(again)
        box.setEscapeButton(leave)
        box.exec()
        if gone is not None and box.clickedButton() is gone:
            sure = QMessageBox.question(None, APP_NAME, f"แน่ใจหรือไม่ว่าโปรแกรมที่เครื่อง {who.host} ไม่ได้เปิดอยู่?\n\n"
                                        "ใช้เมื่อเครื่องนั้นไฟดับหรือค้างจนปิดไปเองเท่านั้น – ถ้ายังเปิดอยู่ ข้อมูลที่บันทึกจะทับกัน",
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No)
            if sure == QMessageBox.StandardButton.Yes and not drop(data_dir):
                QMessageBox.information(None, APP_NAME, f"โปรแกรมที่เครื่อง {who.host} ยังเปิดอยู่จริง – ปิดที่เครื่องนั้นก่อน")
            return True
        return box.clickedButton() is again
    finally:
        app.processEvents()
        app.setQuitOnLastWindowClosed(was)
