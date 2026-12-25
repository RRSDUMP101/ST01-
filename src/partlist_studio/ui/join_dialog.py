"""ใช้ข้อมูลร่วมกับเครื่องหลัก: this PC looks for the main PC, proves it with the code shown there, shows how much data both
have, and only then uses the data of the main PC. Until the last button nothing on this PC is changed."""

from __future__ import annotations

import socket
import threading
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QStackedWidget, QVBoxLayout, QWidget)

from ..core import joining, pc_client, shelf
from ..core.joining import LinkInfo
from ..core.mobile import lan_addresses
from ..core.pc_client import Found, LinkError
from ..core.shelf import NotSaved
from .pc_link import pc_name
from .state import AppState
from .widgets import button, fit_to_screen

KEPT = "ข้อมูลเดิมของเครื่องนี้เก็บไว้ครบ ไม่ถูกลบหรือนำไปรวมเอง · เลิกใช้ร่วมกันเมื่อใด ข้อมูลเดิมกลับมา"


class _Work(QObject):
    """One slow call on a thread of its own; the answer comes on the thread of the window, unless the window is gone."""

    done = Signal(object, object)  # (answer, error)

    def __init__(self, parent, fn, then):
        super().__init__(parent)
        self.done.connect(then, Qt.QueuedConnection)
        self._fn = fn
        threading.Thread(target=self._run, daemon=True, name="join").start()

    def _run(self) -> None:
        answer = error = None
        try:
            answer = self._fn()
        except Exception as e:  # noqa: BLE001 - said in the window
            error = e
        try:
            self.done.emit(answer, error)
        except RuntimeError:
            pass


def _hint(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    return label


class JoinDialog(QDialog):
    """accepted: the files of this PC say that it is joined (AppState.role) - the window has to be made again."""

    def __init__(self, state: AppState, parent=None, address: str = ""):
        super().__init__(parent)
        self.state = state
        self.info: LinkInfo | None = None
        self.records: dict[str, str] = {}
        self.rev = ""
        self.old: dict = {}
        self.kept = None  # where the copy of the old data is
        self._busy = False
        self._closed = False
        self._lock = threading.Lock()
        self._paired: LinkInfo | None = None  # on the list of the main PC already, and this window does not know it yet
        self.setWindowTitle("ใช้ข้อมูลร่วมกับเครื่องหลัก")
        fit_to_screen(self, 640, 560)
        lay = QVBoxLayout(self)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages, 1)
        self.pages.addWidget(self._first(address))
        self.pages.addWidget(self._second())
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.PlainText)
        lay.addWidget(self.message)
        row = QHBoxLayout()
        self.list_btn = button("บันทึกรายการเดิมเป็น Excel…", tooltip="เอกสาร งาน และยอดสต็อกที่มีในเครื่องนี้ ไว้ดูว่าต้องทำอะไรที่เครื่องหลักบ้าง")
        self.list_btn.clicked.connect(self.save_list)
        row.addWidget(self.list_btn)
        row.addStretch(1)
        self.cancel = button("ยกเลิก")
        self.cancel.clicked.connect(self.reject)
        row.addWidget(self.cancel)
        self.ok = button("เชื่อมต่อ", "primary")
        self.ok.clicked.connect(self._go)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self._show(0)

    # ---- the two pages ----
    def _first(self, address: str) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_hint("ที่เครื่องหลัก: เปิดหน้า <b>ตั้งค่า › คอมหลายเครื่อง</b> แล้วกด <b>+ เพิ่มคอม</b> จะเห็นรหัสเชื่อม 8 ตัว"))
        row = QHBoxLayout()
        self.search = button("ค้นหาเครื่องหลัก", tooltip="หาโปรแกรมนี้บนคอมเครื่องอื่นในเครือข่ายเดียวกัน")
        self.search.clicked.connect(self.look)
        row.addWidget(self.search)
        self.searched = _hint("หรือพิมพ์ที่อยู่ที่เห็นบนเครื่องหลักด้านล่าง")
        row.addWidget(self.searched, 1)
        lay.addLayout(row)
        self.found = QListWidget()
        self.found.setMinimumHeight(90)
        self.found.currentItemChanged.connect(self._picked)
        lay.addWidget(self.found, 1)
        form = QFormLayout()
        self.address = QLineEdit(address)
        self.address.setPlaceholderText("เช่น 192.168.1.10")
        form.addRow("ที่อยู่เครื่องหลัก", self.address)
        self.code = QLineEdit()
        self.code.setPlaceholderText("ABCD EFGH")
        self.code.setMaxLength(12)
        self.code.returnPressed.connect(self._go)
        form.addRow("ใส่รหัสที่เห็นบนเครื่องหลัก", self.code)
        self.name = QLineEdit(pc_name(socket.gethostname().split(".")[0]))
        self.name.setMaxLength(40)
        self.name.setToolTip("ชื่อนี้อยู่ในบันทึกของเครื่องหลัก ว่าใครแก้อะไรจากเครื่องไหน")
        form.addRow("ชื่อของเครื่องนี้", self.name)
        lay.addLayout(form)
        lay.addWidget(_hint(KEPT))
        return page

    def _second(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(24)
        lay.addLayout(self.grid)
        self.more_here = QLabel()
        self.more_here.setWordWrap(True)
        self.more_here.setStyleSheet("color:#B42318; font-weight:600;")
        lay.addWidget(self.more_here)
        self.bring_title = QLabel("<b>นำไปไว้ที่เครื่องหลักด้วย</b> (เฉพาะที่เครื่องหลักยังไม่มี)")
        lay.addWidget(self.bring_title)
        self.boxes: dict[str, QCheckBox] = {}
        for key in joining.BRING:
            self.boxes[key] = QCheckBox()
            lay.addWidget(self.boxes[key])
        self.bring_hint = _hint("เริ่มเมื่อผู้ที่มีสิทธิ์วางแผนใช้งานที่เครื่องนี้")
        lay.addWidget(self.bring_hint)
        lay.addWidget(_hint("เอกสาร ยอดสต็อก และงานผลิตของสองเครื่องจะไม่ถูกนำมารวมกัน · " + KEPT))
        lay.addStretch(1)
        return page

    def _show(self, page: int) -> None:
        self.pages.setCurrentIndex(page)
        self.ok.setText("เชื่อมต่อ" if page == 0 else "ใช้ข้อมูลของเครื่องหลัก")
        self.list_btn.setVisible(page == 1 and bool(self.old))

    def _say(self, text: str, bad: bool = False) -> None:
        self.message.setStyleSheet("color:#B42318;" if bad else "")
        self.message.setText(text)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for w in (self.ok, self.search, self.pages, self.list_btn):
            w.setEnabled(not busy)
        if text or not busy:
            self._say(text)

    # ---- looking for the main PC ----
    def look(self) -> None:
        self.search.setEnabled(False)
        self.searched.setText("กำลังค้นหาในเครือข่าย…")
        self.found.clear()
        _Work(self, lambda: pc_client.look_around(lan_addresses(), stop=lambda: self._closed, more=pc_client.MORE_PORTS), self._looked)

    def _looked(self, found: list[Found] | None, error) -> None:
        self.search.setEnabled(not self._busy)
        mains = [f for f in found or () if f.main]
        for f in found or ():
            it = QListWidgetItem(f"{f.host or f.address}   ·   {f.address}" + ("" if f.main else "   ·   ยังไม่ได้ตั้งเป็นเครื่องหลัก"))
            it.setData(Qt.UserRole, f.address if f.port == 8443 else f"{f.address}:{f.port}")
            if not f.main:
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            self.found.addItem(it)
        if mains:
            self.found.setCurrentRow(0)
            self.searched.setText(f"พบ {len(mains)} เครื่อง" + ("" if len(mains) == 1 else " – เลือกเครื่องที่ถูกต้อง"))
        else:
            self.searched.setText("ไม่พบเครื่องหลัก – ตรวจว่าเครื่องหลักเปิดโปรแกรมอยู่และอยู่ใน Wi-Fi / สาย LAN เดียวกัน หรือพิมพ์ที่อยู่เอง "
                                  "ตามที่เห็นบนเครื่องหลัก รวม :พอร์ต ถ้ามี (เช่น 192.168.1.10:8444)")

    def _picked(self, item, _before=None) -> None:
        if item is not None:
            self.address.setText(str(item.data(Qt.UserRole)))
            self.code.setFocus()

    # ---- connect ----
    def _go(self) -> None:
        if self._busy:
            return
        if self.pages.currentIndex() == 0:
            self.connect_to()
        else:
            self.finish()

    def connect_to(self) -> None:
        try:
            address, port = pc_client.split_address(self.address.text())
        except LinkError as e:
            self._say(e.text, True)
            return
        code, name = self.code.text(), pc_name(self.name.text())
        self._set_busy(True, "กำลังตรวจรหัสกับเครื่องหลัก…")

        def work():
            info, hello = pc_client.pair(address, port, code, name, shelf.schema_id())
            client = pc_client.PcClient(info)
            client.schema = shelf.schema_id()
            try:
                if self._closed:
                    raise LinkError("ยกเลิกแล้ว")
                if hello.get("schema") != shelf.schema_id():
                    raise LinkError(pc_client.OTHER_VERSION)
                snapshot = client.get("pc/snapshot")
                with self._lock:
                    if self._closed:
                        raise LinkError("ยกเลิกแล้ว")
                    self._paired = info
                return info, hello, snapshot
            except BaseException:
                _take_back(info)  # no name stays on the list of the main PC of a PC that never worked with it
                raise
            finally:
                client.drop()

        _Work(self, work, self._connected)

    def _connected(self, answer, error) -> None:
        if self._closed:
            return
        self._set_busy(False)
        if error is not None:
            self._say(getattr(error, "text", "") or f"เชื่อมต่อไม่ได้ ({type(error).__name__})", True)
            return
        self.info, hello, snapshot = answer
        self.rev, self.records = snapshot["rev"], snapshot["records"]
        again = self.state.role == "joined"  # joined before: its own old data is what it had before that
        try:
            if not again:
                self.state.save_library()  # what is in memory only: it belongs to the old data
        except (NotSaved, OSError):
            pass
        self.old = joining.old_library(self.state.base_dir())
        here, there = joining.counts_in(self.old) if again else joining.counts_of(self.state), hello.get("counts") or {}
        self.title.setText(f"<b>เชื่อมกับ {self.info.host or self.info.addresses[0]} ได้แล้ว</b> – ตรวจจำนวนข้อมูลก่อนเริ่มใช้ร่วมกัน")
        for r, cells in enumerate([("", "เครื่องนี้", f"เครื่องหลัก ({self.info.host or self.info.addresses[0]})"),
                                   *((name, f"{here[k]:,}", f"{int(there.get(k) or 0):,}") for k, name in
                                     (("docs", "เอกสารเบิก / รับ"), ("jobs", "งานผลิต"), ("items", "รายการสต็อก")))]):
            for c, text in enumerate(cells):
                label = QLabel(f"<b>{text}</b>" if r == 0 else text)
                self.grid.addWidget(label, r, c, Qt.AlignRight if c else Qt.AlignLeft)
        self.grid.setColumnStretch(3, 1)
        more = here["docs"] > int(there.get("docs") or 0)
        self.more_here.setVisible(more)
        self.more_here.setText(f"เครื่องนี้มีเอกสารมากกว่าเครื่องหลัก ({here['docs']} / {int(there.get('docs') or 0)}) – "
                               "ควรให้เครื่องนี้เป็นเครื่องหลัก")
        found = joining.missing(self.old, joining.holdings(self.records))
        for key, box in self.boxes.items():
            n = len(found[key])
            box.setVisible(bool(n))
            box.setChecked(False)
            box.setText(f"{joining.BRING[key]} {n:,} รายการ")
        some = any(found.values())
        self.bring_title.setVisible(some)
        self.bring_hint.setVisible(some)
        self._show(1)
        self.cancel.setDefault(more)
        self.ok.setDefault(not more)
        (self.cancel if more else self.ok).setFocus()

    def save_list(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "บันทึกรายการเดิมของเครื่องนี้", f"ข้อมูลเดิม {datetime.now():%Y-%m-%d}.xlsx", "Excel (*.xlsx)")
        if path:
            save_old_list(self, self.old, path)

    # ---- use the data of the main PC ----
    def finish(self) -> None:
        self._set_busy(True, "กำลังเก็บสำเนาข้อมูลเดิมของเครื่องนี้…")
        base = self.state.base_dir()
        again = self.state.role == "joined"
        _Work(self, lambda: None if again else joining.keep_old(base), self._kept)

    def _kept(self, folder, error) -> None:
        if error is not None:
            self._set_busy(False)
            self._say(f"เก็บสำเนาข้อมูลเดิมไม่ได้ – ยังไม่ได้เปลี่ยนอะไร\n{error}", True)
            return
        self.kept = folder
        try:
            self.info.bring = [k for k, box in self.boxes.items() if box.isChecked()]
            join_now(self.state, self.info, self.rev, self.records)
        except (NotSaved, OSError, ValueError) as e:
            self._set_busy(False)
            self._say(f"เริ่มใช้ข้อมูลร่วมกันไม่ได้ – ข้อมูลเดิมของเครื่องนี้ยังอยู่ครบ\n{e}", True)
            return
        self.accept()

    def reject(self) -> None:
        if self._busy and self.pages.currentIndex() == 1:
            return  # the copy is being made: a moment
        with self._lock:
            already, self._closed = self._closed, True
            info = self.info or self._paired
        if info is not None and not already and not _take_back(info):
            QMessageBox.information(self, self.windowTitle(), "ยังไม่ได้เปลี่ยนอะไรในเครื่องนี้\n\n"
                                    f"ที่เครื่องหลักมีชื่อ “{info.name}” ในรายการคอมแล้ว – ลบได้ที่หน้า ตั้งค่า ของเครื่องหลัก")
        super().reject()


def _take_back(info: LinkInfo) -> bool:
    """The code was used, but this PC does not join after all: the main PC forgets it. False: it could not be told."""
    client = pc_client.PcClient(info)
    try:
        client.post("pc/leave", {}, timeout=5)
    except LinkError:
        return False
    finally:
        client.drop()
    return True


def save_old_list(parent, old: dict, path: str) -> bool:
    try:
        joining.old_list(old, path)
    except OSError as e:
        QMessageBox.warning(parent, "บันทึกรายการเดิม", f"บันทึกไฟล์ไม่ได้: {e.strerror or e}")
        return False
    return True


def join_now(state: AppState, info: LinkInfo, rev: str, records: dict[str, str]) -> None:
    """The files of this PC say that it is joined, and the copy of the data is there. When something goes wrong this PC is
    what it was. No signals: every page still shows the old data, the window is made again after this."""
    base = state.base_dir()
    was_main, before = state.role == "main", LinkInfo.load(base) if state.role == "joined" else None
    quiet = state.blockSignals(True)
    if state.link is not None:
        state.link.close()
    try:
        info.save(base)
        try:
            state.join(info.lib_id)
            state.take_snapshot(rev, records)
            state.copy_job()()
        except BaseException:
            state.leave()
            LinkInfo.forget(base)
            if before is not None:
                before.save(base)
                state.join(before.lib_id)
            if was_main:
                state.start_sharing()
            raise
        if before is not None:  # as it was joined before: not twice on the list of the main PC
            if before.lib_id == info.lib_id:  # the same one, maybe at another address or with a new certificate
                before = replace(before, ca=info.ca, addresses=info.addresses, port=info.port)
            elif state.link is not None:
                state.open_request = state.link.set_aside()  # nobody can ask that main PC any more
            _take_back(before)
    finally:
        state.blockSignals(quiet)


def leave_now(state: AppState) -> None:
    """The old data of this PC is back; the copy of the main PC's data stays in shared/ (nobody looks at it)."""
    quiet = state.blockSignals(True)
    try:
        if state.link is not None:
            state.link.say_goodbye()
            state.link.close()
            state.open_request = state.link.set_aside()
        state.leave()
        LinkInfo.forget(state.base_dir())
    finally:
        state.blockSignals(quiet)


def take_over_now(state: AppState) -> None:
    """The main PC is broken: the copy here becomes the data of all (NotSaved when there is none)."""
    quiet = state.blockSignals(True)
    link = state.link
    try:
        if link is not None:
            link.close()
        text = link.open_request() if link is not None else ""
        state.take_over()
        state.open_request = text
        if link is not None:
            link.set_aside()
        LinkInfo.forget(state.base_dir())
    finally:
        state.blockSignals(quiet)


class AddressDialog(QDialog):
    """The main PC is at another address or port now. This PC knows its certificate: no new code, and nobody else can take
    its place. accepted: .address and .port answered as the main PC."""

    def __init__(self, info: LinkInfo, parent=None):
        super().__init__(parent)
        self.info, self.address, self.port = info, "", 0
        self._closed = False
        self.setWindowTitle("เปลี่ยนที่อยู่ของเครื่องหลัก")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.addWidget(_hint("ใส่ที่อยู่ที่เห็นบนเครื่องหลัก หน้า <b>ตั้งค่า › คอมหลายเครื่อง</b> รวม :พอร์ต ถ้ามี · ไม่ต้องใช้รหัสใหม่ "
                            "โปรแกรมตรวจให้ว่าเป็นเครื่องหลักเดิมจริง"))
        row = QHBoxLayout()
        at = info.addresses[0]
        self.box = QLineEdit(at if info.port == 8443 else f"{at}:{info.port}")
        self.box.setPlaceholderText("เช่น 192.168.1.10:8444")
        self.box.returnPressed.connect(self.check)
        row.addWidget(self.box, 1)
        self.search = button("ค้นหา", tooltip="หาเครื่องหลักในเครือข่ายเดียวกัน")
        self.search.clicked.connect(self.look)
        row.addWidget(self.search)
        lay.addLayout(row)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.PlainText)
        lay.addWidget(self.message)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = button("ยกเลิก")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.ok = button("ใช้ที่อยู่นี้", "primary")
        self.ok.clicked.connect(self.check)
        row.addWidget(self.ok)
        lay.addLayout(row)

    def _busy(self, busy: bool, text: str) -> None:
        for w in (self.box, self.search, self.ok):
            w.setEnabled(not busy)
        self.message.setText(text)

    def look(self) -> None:
        self._busy(True, "กำลังค้นหาในเครือข่าย…")
        info, stop = self.info, lambda: self._closed

        def work():
            for f in pc_client.look_around(lan_addresses(), info.port, stop=stop,
                                           more=[p for p in (8443, *pc_client.MORE_PORTS) if p != info.port]):
                try:
                    pc_client.ask_there(info, f.address, f.port)
                    return f
                except LinkError:
                    continue
            return None

        _Work(self, work, self._looked)

    def _looked(self, found, _error) -> None:
        if found is not None:
            self.box.setText(found.address if found.port == 8443 else f"{found.address}:{found.port}")
        self._busy(False, "พบเครื่องหลักแล้ว – กด ใช้ที่อยู่นี้" if found is not None else
                   "ไม่พบเครื่องหลัก – ตรวจว่าเครื่องหลักเปิดโปรแกรมอยู่ หรือพิมพ์ที่อยู่เอง")

    def check(self) -> None:
        try:
            address, port = pc_client.split_address(self.box.text())
        except LinkError as e:
            self.message.setText(e.text)
            return
        self._busy(True, "กำลังตรวจกับเครื่องหลัก…")

        def work():
            pc_client.ask_there(self.info, address, port)
            return address, port

        _Work(self, work, self._checked)

    def _checked(self, answer, error) -> None:
        if self._closed:
            return
        self._busy(False, "")
        if error is not None:
            self.message.setText(getattr(error, "text", "") or f"ตรวจไม่ได้ ({type(error).__name__})")
            return
        self.address, self.port = answer
        self.accept()

    def reject(self) -> None:
        self._closed = True
        super().reject()
