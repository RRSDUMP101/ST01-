"""อัปเดตโปรแกรม: looks for a new version while the program is open (core/updater.py), makes it ready in the background and
installs it when the program is closed - or at once when the person presses อัปเดตแล้วเปิดใหม่. The bar on top of the
pages and the card in ตั้งค่า show how it stands. Nothing is ever closed by itself."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QMessageBox

from ..core import updater
from ..core.access import AccessDenied, Perm
from .widgets import Card, button

AUTO_KEY, RESUME_KEY, NOTES_KEY = "updates/auto", "updates/resume", "updates/notes"
FIRST_MS, EVERY_MS, LATER_MS, UP_MS = 20_000, 3 * 3600_000, 2 * 60_000, 3_000

SOURCE, IDLE, CHECKING, LATEST, FOUND, LOADING, TESTING, READY, ERROR = (
    "source", "idle", "checking", "latest", "found", "loading", "testing", "ready", "error")


class Updates(QObject):
    changed = Signal()
    _said = Signal(str, object)  # from the thread: what happened, with what

    def __init__(self, window):
        super().__init__(window)
        self.window, self.state = window, window.state
        self.folder: updater.Folder | None = None
        self.install: updater.Install | None = None
        self.stage = SOURCE  # until use()
        self.error = ""
        self.update: updater.Update | None = None
        self.staged: Path | None = None
        self.result: dict = {}  # what became of the last update
        self.notes: list[str] = []
        self.loaded = 0
        self.phones_were = ""  # how phones were connected when the window closed (MainWindow.closeEvent)
        self._reopen = False
        self._stopped = False
        self._leaving = ""  # going back: this version is not installed again
        self._asked = False  # a person looks for a new version: also one that did not work here is shown
        self._wanted = False  # a person pressed the button to have it: go on although automatic updates are off
        self._is_up = False
        self._said.connect(self._hear)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._tick)

    # ---- where this copy of the program is -----------------------------------------------------------
    def use(self, folder: updater.Folder, install: updater.Install | None) -> None:
        """Called by the real program (the tests do not): from here on it may look for updates."""
        self.folder, self.install = folder, install
        if install is None or os.environ.get(updater.OFF) and not updater.test_feed():
            if install is not None:
                self._came_up()
            return
        self._came_up()
        self.stage = IDLE
        self._timer.start(1000 if updater.test_feed() else FIRST_MS)
        self.changed.emit()

    def _came_up(self) -> None:
        QTimer.singleShot(UP_MS, self._up)
        self.result = updater.take_result(self.folder)
        try:
            self.notes = [str(n) for n in json.loads(self.state.settings.get(NOTES_KEY, "") or "[]")]
        except (ValueError, TypeError):
            self.notes = []
        self.state.settings.set(NOTES_KEY, "")
        if self.result:
            self.state.log("program.update" if self.result.get("ok") else "program.update_failed", "program",
                           str(self.result.get("version", "")), {"version": self.result.get("from", "")},
                           {k: v for k, v in self.result.items() if k in ("version", "why")})

    def _up(self, again: bool = True) -> None:
        """Say that the window is there: without that this version would be taken out again."""
        if self._is_up or self.folder is None:
            return
        try:
            updater.up(self.folder)
            self._is_up = True
        except OSError:
            if again:
                QTimer.singleShot(UP_MS, self._up)

    @property
    def auto(self) -> bool:
        return self.state.settings.get(AUTO_KEY, "1") != "0"

    def set_auto(self, on: bool) -> None:
        self.state.settings.set(AUTO_KEY, "1" if on else "0")
        self.state.log("program.auto_update", "option", "updates", {"on": not on}, {"on": on})
        if on and self.stage == FOUND and not self.why_not and not self.folder.is_bad(self.update.version):
            self._load()
        self.changed.emit()

    @property
    def why_not(self) -> str:
        """Why this copy cannot replace itself."""
        try:
            return updater.why_not(self.install) if self.install is not None else ""
        except OSError as e:
            return str(e)

    # ---- one step after the other, on a thread ---------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.stage in (CHECKING, LOADING, TESTING)

    def _thread(self, step: str, job) -> None:
        def work():
            try:
                self._tell(step, job())
            except updater.UpdateError as e:
                self._tell("error", str(e))
            except Exception as e:  # noqa: BLE001 - said on the page; the program goes on
                self._tell("error", f"{type(e).__name__}: {e}")

        threading.Thread(target=work, daemon=True, name=f"update-{step}").start()

    def _tell(self, what: str, value) -> None:
        try:
            self._said.emit(what, value)
        except RuntimeError:  # the program was closed meanwhile
            pass

    def _tick(self) -> None:
        if self.stage == TESTING:
            self._try_out()
        else:
            self.check()

    def check(self, asked: bool = False) -> None:
        if self.install is None or self.folder is None or self.busy or self.stage == READY:
            return
        self._asked, self._wanted = asked, False
        self.error = ""
        self.stage = CHECKING
        self.changed.emit()
        key = self.install.platform
        self._thread("checked", lambda: updater.check(key))

    def _hear(self, what: str, value) -> None:
        if self._stopped:
            return
        if what == "progress":
            self.loaded = value
        elif what == "error":
            self.stage, self.error = ERROR, value
            self.folder.log(value)
            self._timer.start(EVERY_MS)
        elif what == "checked":
            self._timer.start(EVERY_MS)
            self.update = value
            bad = value is not None and self.folder.is_bad(value.version)
            if value is None or bad and not self._asked:
                self.update = None
                self.stage = LATEST
                self.folder.tidy()
            elif bad or self.why_not or not self.auto:
                self.stage = FOUND  # to be told, not to be done
            else:
                self._load()
        elif what == "loaded":
            self.staged = value
            self.stage = TESTING
            self._try_out()
        elif what == "tested":
            self.stage = READY
            self.folder.log(f"{self.update.version} is ready")
            if os.environ.get(updater.TEST_GO) and updater.test_feed():
                QTimer.singleShot(500, self.go)
        self.changed.emit()

    def _load(self) -> None:
        self.stage, self.loaded = LOADING, 0
        update, install, folder = self.update, self.install, self.folder
        folder.tidy(keep=update.version)
        last = [0]

        def progress(done: int, _total: int) -> None:
            if done - last[0] >= 1_000_000 or done == update.size:
                last[0] = done
                self._tell("progress", done)

        self._thread("loaded", lambda: updater.stage(
            update, install, updater.download(update, folder.of(update), progress, lambda: self._stopped)))

    def _try_out(self) -> None:
        """The new program is started once to see that it runs here - not while someone is in the middle of something."""
        if self.window.busy_with():
            self._timer.start(LATER_MS)
            return
        if self.install.kind == updater.SETUP:  # an installer: it can only be tried by installing it
            self._hear("tested", None)
            return
        staged, version, folder = self.staged, self.update.version, self.folder
        self._thread("tested", lambda: updater.try_out(staged, version, folder.path))

    # ---- installing it --------------------------------------------------------------------------------
    def go(self) -> None:
        """The button: install now and open again."""
        if self.stage in (FOUND, ERROR) and self.update is not None and not self.why_not:
            self._wanted = True
            self.error = ""
            self._load()
            self.changed.emit()
            return
        if self.stage != READY:
            return
        doing = self.window.busy_with() or self.why_not
        if doing:
            self.window.actions.error("อัปเดตโปรแกรม", f"ยังอัปเดตไม่ได้ – {doing}")
            return
        self._reopen = True
        if not self.window.close():  # the person kept the program open (unsaved work)
            self._reopen = False

    def closing(self) -> None:
        """The window closes: the last thing the program does."""
        self._stopped = True
        self._timer.stop()
        if self.folder is not None and self.install is not None:
            self._up(again=False)
        if self.stage != READY or not (self.auto or self._wanted or self._reopen) or updater.session_ending():
            return
        args = [self.state.path] if self._reopen and str(self.state.path).endswith(".rrspl") else []
        try:
            if self.why_not:
                raise updater.UpdateError(self.why_not)
            self.state.settings.set(NOTES_KEY, json.dumps(self.update.notes, ensure_ascii=False))
            if self._reopen:
                self.state.settings.set(RESUME_KEY, self.phones_were)
            self.state.settings.q.sync()
            updater.backup_data(self.state.data_dir(), self.update.version)
            updater.launch(self.folder, self.install, self.staged, self.update.version, self._reopen, args,
                           self.update.sha256 if self.install.kind == updater.PORTABLE else "")
            if self._leaving:
                self.folder.mark_bad(self._leaving)
        except Exception as e:  # noqa: BLE001 - the program closes as always; the update is tried again next time
            self.folder.log(f"not handed over: {type(e).__name__} {e}")
            if self._reopen:
                self._open_again(updater._why(e), args)

    def _open_again(self, why: str, args: list[str]) -> None:
        """The person waits for the program: it comes back as it was, and says why."""
        try:
            self.folder.write(self.folder.result, {"ok": False, "version": self.update.version, "why": why,
                                                   "from": updater.current_version()})
        except OSError:
            pass
        try:
            updater.open_program(self.install.target, args)
        except OSError as e:
            self.folder.log(f"cannot be started: {type(e).__name__} {e}")

    @property
    def before(self) -> str:
        """The version this one can go back to."""
        found = self.folder.previous_program() if self.folder is not None and self.install is not None else None
        return found[1] if found and self.install.kind != updater.SETUP and found[1] != updater.current_version() else ""

    def go_back(self) -> None:
        program, version = self.folder.previous_program()
        doing = self.window.busy_with()
        if doing or self.why_not:
            self.window.actions.error("กลับไปรุ่นก่อนหน้า", f"ยังทำไม่ได้ – {doing or self.why_not}")
            return
        self._leaving = updater.current_version()
        self.staged, self.stage = program, READY
        self.update = updater.Update(version, "", 0, "")
        self._reopen = True
        if not self.window.close():
            self._reopen, self.staged, self.update, self.stage, self._leaving = False, None, None, IDLE, ""
            self.changed.emit()

    # ---- in words ----------------------------------------------------------------------------------------
    def text(self) -> str:
        new = self.update.version if self.update else ""
        if self.stage == SOURCE:
            return "ปิดการอัปเดตอัตโนมัติไว้" if self.install else "โปรแกรมนี้เปิดจากซอร์สโค้ด จึงไม่อัปเดตเอง"
        if self.stage == LOADING:
            size = self.update.size
            return f"กำลังดาวน์โหลดรุ่น {new} · {self.loaded / 1e6:,.0f} / {size / 1e6:,.0f} MB (ใช้งานต่อได้)"
        return {IDLE: "จะตรวจหารุ่นใหม่ให้เองหลังเปิดโปรแกรม", CHECKING: "กำลังตรวจหารุ่นใหม่…",
                LATEST: "✔ เป็นรุ่นล่าสุดแล้ว",
                FOUND: f"มีรุ่นใหม่ {new}" + (f" · {self.why_not}" if self.why_not else
                                          " · รุ่นนี้เคยใช้บนเครื่องนี้แล้วมีปัญหา" if new and self.folder.is_bad(new) else ""),
                TESTING: f"กำลังทดสอบรุ่น {new} บนเครื่องนี้ (ใช้งานต่อได้)",
                READY: f"รุ่นใหม่ {new} พร้อมติดตั้ง" + (" · ติดตั้งให้เองตอนปิดโปรแกรม" if self.auto or self._wanted else ""),
                ERROR: f"อัปเดตไม่สำเร็จ: {self.error}"}[self.stage]


def open_downloads() -> None:
    QDesktopServices.openUrl(QUrl(updater.PAGE))


def show_notes(parent, version: str, notes: list[str]) -> None:
    QMessageBox.information(parent, f"มีอะไรใหม่ในรุ่น {version}", "\n".join(f"• {n}" for n in notes))


class UpdateBar(QFrame):
    """The line on top of the pages: a new version is ready / was installed / could not be installed."""

    def __init__(self, updates: Updates, parent=None):
        super().__init__(parent)
        self.updates = updates
        self._away = ""  # what the person put away, until the program is opened again
        self.setObjectName("UpdateBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 6, 10, 6)
        self.label = QLabel()
        self.label.setObjectName("UpdateText")
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self.now = button("อัปเดตแล้วเปิดใหม่", "primary", "ปิดโปรแกรม ติดตั้งรุ่นใหม่ แล้วเปิดให้เอง (ถ้ามีงานยังไม่บันทึกจะถามก่อน)")
        self.now.clicked.connect(updates.go)
        self.page = button("เปิดหน้าดาวน์โหลด")
        self.page.clicked.connect(open_downloads)
        self.news = button("มีอะไรใหม่")
        self.news.clicked.connect(self._news)
        self.away = button("ซ่อน", "flat")
        self.away.clicked.connect(self._put_away)
        for b in (self.now, self.page, self.news, self.away):
            lay.addWidget(b)
        updates.changed.connect(self.refresh)
        self.hide()

    def _what(self) -> str:
        """What there is to say: "" / "ready 0.1.9" / "found …" / "done …" / "failed …"."""
        u = self.updates
        if u.update is not None and (u.stage in (READY, FOUND) or u._wanted and u.stage in (LOADING, TESTING, ERROR)):
            return f"{u.stage} {u.update.version}"
        if u.result:
            return f"{'done' if u.result.get('ok') else 'failed'} {u.result.get('version', '')}"
        return ""

    def refresh(self) -> None:
        u, what = self.updates, self._what()
        kind = what.split(" ")[0]
        if kind in (READY, FOUND, LOADING, TESTING):
            text = f"⬆  {u.text()}"
        elif kind == ERROR:
            text = f"⚠  {u.text()}"
        elif kind == "done":
            text = f"✔  อัปเดตเป็นรุ่น {u.result.get('version')} แล้ว"
        else:
            text = f"⚠  อัปเดตเป็นรุ่น {u.result.get('version', '')} ไม่สำเร็จ – {u.result.get('why', '')}"
        self.label.setText(text)
        self.now.setText({READY: "อัปเดตแล้วเปิดใหม่", ERROR: "ลองอีกครั้ง"}.get(kind, "ดาวน์โหลดรุ่นใหม่"))
        self.now.setVisible(kind in (READY, ERROR) or kind == FOUND and not u.why_not)
        self.page.setVisible(kind == ERROR or kind == "failed" and not u.result.get("back") or kind == FOUND and bool(u.why_not))
        self.news.setVisible(bool(self._notes(kind)))
        self.setVisible(bool(what) and what != self._away)

    def _notes(self, kind: str) -> list[str]:
        u = self.updates
        return u.update.notes if u.update is not None and kind in (READY, FOUND, LOADING, TESTING, ERROR) else u.notes if kind == "done" else []

    def _news(self) -> None:
        what = self._what()
        show_notes(self, what.split(" ")[-1], self._notes(what.split(" ")[0]))

    def _put_away(self) -> None:
        self._away = self._what()
        self.hide()


class UpdateCard(Card):
    """ตั้งค่า › อัปเดตโปรแกรม."""

    def __init__(self, updates: Updates, parent=None):
        super().__init__("อัปเดตโปรแกรม", parent)
        self.updates = updates
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.auto = QCheckBox("อัปเดตเองอัตโนมัติ")
        self.auto.setToolTip("ดาวน์โหลดเบื้องหลังระหว่างใช้งาน แล้วติดตั้งตอนปิดโปรแกรม")
        self.auto.setChecked(updates.auto)
        self.auto.toggled.connect(self._auto)
        self.body.addWidget(self.auto)
        row = QHBoxLayout()
        self.look = button("ตรวจหารุ่นใหม่", tooltip="ถาม GitHub ตอนนี้ว่ามีรุ่นใหม่กว่านี้หรือไม่")
        self.look.clicked.connect(lambda: updates.check(True))
        self.now = button("อัปเดตแล้วเปิดใหม่", "primary")
        self.now.clicked.connect(updates.go)
        self.page = button("เปิดหน้าดาวน์โหลด", tooltip="ไฟล์รุ่นล่าสุดทุกแบบ (Windows และ macOS) ไม่ต้องล็อกอิน")
        self.page.clicked.connect(open_downloads)
        self.back = button("กลับไปรุ่นก่อนหน้า", tooltip="ใช้เมื่อรุ่นนี้มีปัญหา โปรแกรมจะปิดแล้วเปิดเป็นรุ่นก่อนหน้า")
        self.back.clicked.connect(self._back)
        for b in (self.look, self.now, self.page, self.back):
            row.addWidget(b)
        row.addStretch(1)
        self.body.addLayout(row)
        updates.changed.connect(self.refresh)
        self.refresh()

    def _allowed(self) -> bool:
        state = self.updates.state
        if state.can(Perm.SETTINGS_ADMIN):
            return True
        self.updates.window.actions.error("ไม่มีสิทธิ์", str(AccessDenied(Perm.SETTINGS_ADMIN, state.actor)))
        return False

    def _auto(self, on: bool) -> None:
        if on == self.updates.auto:
            return
        if self._allowed():
            self.updates.set_auto(on)
        else:
            self.auto.setChecked(self.updates.auto)

    def _back(self) -> None:
        version = self.updates.before
        if version and self._allowed() and QMessageBox.question(
                self, "กลับไปรุ่นก่อนหน้า", f"ปิดโปรแกรมแล้วกลับไปใช้รุ่น {version}?\n\n"
                f"รุ่น {updater.current_version()} จะไม่ถูกติดตั้งซ้ำ แต่รุ่นที่ใหม่กว่านั้นจะอัปเดตตามปกติ"
                "\nข้อมูลที่มีเฉพาะในรุ่นนี้ รุ่นก่อนหน้าอาจไม่รู้จักและไม่เก็บไว้") == QMessageBox.Yes:
            self.updates.go_back()

    def refresh(self) -> None:
        u = self.updates
        self.status.setText(f"รุ่นที่ใช้อยู่ <b>{updater.current_version()}</b> · {u.text()}")
        self.auto.setEnabled(u.stage != SOURCE)
        self.look.setEnabled(u.stage not in (SOURCE, READY) and not u.busy)
        self.now.setText("ดาวน์โหลดรุ่นใหม่" if u.stage == FOUND else "อัปเดตแล้วเปิดใหม่")
        self.now.setVisible(u.stage == READY or u.stage == FOUND and not u.why_not)
        self.back.setVisible(bool(u.before))
