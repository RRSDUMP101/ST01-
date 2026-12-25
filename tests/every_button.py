"""Hands for test 11 of tests/test_multi_pc.py: every button, box and table of a page of a joined PC is pressed as a person
does, and after each one the main PC (another program) is compared with this one. No tests here.

A page is done only when each of its widgets was pressed by its scenario, or stands in QUIET with the reason why nothing shared
changes - and that is tried too. A new button without either fails the test."""

import contextlib
import re
import sys
from pathlib import Path

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QInputDialog, QLineEdit, QListWidget, QMessageBox, QPushButton, QRadioButton,
                               QTableView, QTableWidget, QTabBar,
                               QToolButton, QWidget)

LOOK = "shows, sorts or goes to another page"
FILE = "writes a file on this PC"
OWN = "a setting of this PC alone"
OFF = "only at the main PC: cannot be pressed here"
OUTSIDE = "opens a page of the internet, asks a service outside, or only the running program"
_NO_CHANGE = (LOOK, FILE, OWN)


def label_of(w: QWidget, names: dict) -> str:
    text = w.text() if isinstance(w, QAbstractButton) else ""
    text = re.sub(r"^\d[\d,.]*\s*|\s*\(\d+\)$", "", text.replace("\n", " ")).strip()
    return text or names.get(id(w), "") or f"{type(w).__name__} without a name"


def _in_a_dialog(w, page) -> bool:
    while w is not None and w is not page:
        if isinstance(w, QDialog):
            return True
        w = w.parent()
    return False


class MenuItem:
    """A command of a menu, looked up again each time. The object of an action must not be kept: in PySide6 6.7 (the macOS builds)
    it is dead as soon as that of the menu it was read from is gone."""

    def __init__(self, top, *path: str):
        self.top, self.path = top, path  # a button with a menu or the menu bar, and the texts on the way

    def trigger(self) -> None:
        *way, last = self.path
        menu = self.top.menu() if isinstance(self.top, QPushButton) else self.top
        held = [menu]  # everything on the way stays until it was pressed
        for text in way:
            act = next(a for a in menu.actions() if a.text() == text and a.menu() is not None)
            menu = act.menu()
            held += [act, menu]
        next(a for a in menu.actions() if a.text() == last).trigger()


def widgets_of(page: QWidget) -> dict[str, object]:
    """Everything on the page somebody can press or type in, by its text (or its name in the program)."""
    names = {}
    for part in [page, *page.findChildren(QWidget)]:
        for key, value in getattr(part, "__dict__", {}).items():
            if isinstance(value, QWidget):
                names.setdefault(id(value), key)
    out: dict[str, object] = {}

    def add(label, w):
        if _in_a_dialog(w.top if isinstance(w, MenuItem) else w, page):
            return
        n, name = 1, label
        while name in out:
            n += 1
            name = f"{label} #{n}"
        out[name] = w

    for b in page.findChildren(QAbstractButton):
        if isinstance(b, QToolButton) and isinstance(b.parent(), (QLineEdit, QTabBar)) or type(b).__name__ == "QTableCornerButton" \
                or b.metaObject().className() == "QTableCornerButton":
            continue
        if isinstance(b, QPushButton) and b.menu() is not None:
            menu = b.menu()
            for a in menu.actions():
                if a.text():
                    add(f"{label_of(b, names)} > {a.text()}", MenuItem(b, a.text()))
        else:
            add(label_of(b, names), b)
    for t in page.findChildren(QTableWidget):
        if t.editTriggers() != QAbstractItemView.NoEditTriggers:
            add(f"table {names.get(id(t), '')}", t)
    for t in page.findChildren(QTableView):
        if not isinstance(t, QTableWidget) and t.editTriggers() != QAbstractItemView.NoEditTriggers:
            add(f"table {names.get(id(t), '')}", t)
    for t in page.findChildren(QListWidget):
        add(f"list {names.get(id(t), '')}", t)
    for e in page.findChildren(QLineEdit):
        if not e.objectName().startswith("qt_") and not isinstance(e.parent(), QComboBox):
            add(names.get(id(e), "") or e.placeholderText() or "a box", e)
    for s in page.findChildren(QAbstractSpinBox):
        add(names.get(id(s), "") or "a number", s)
    for c in page.findChildren(QComboBox):
        if isinstance(c.parent().parent(), QTableWidget):  # made with the row
            continue
        add(names.get(id(c), "") or "a choice", c)
    return out


def click(w) -> None:
    w.trigger() if hasattr(w, "trigger") else w.click()


class Hands:
    """The person at the joined PC. `press` the widget with that label, answer what is asked, compare the PCs."""

    def __init__(self, window, main, until, monkeypatch, folder: Path):
        self.w, self.state, self.main, self.until, self.folder = window, window.state, main, until, folder
        self.pages = window.pages
        self.answers: list = []
        self.said: list[str] = []
        self.errors: list = []
        self.wrong: list[str] = []
        self.looking, self.pressed, self.key = False, set(), ""
        m = monkeypatch.setattr
        m(sys, "excepthook", lambda _k, e, _t: self.errors.append(e))
        m(QMessageBox, "question", lambda *a, **k: self._yes(a))
        for kind in ("warning", "information", "critical", "about"):
            m(QMessageBox, kind, lambda *a, _k=kind, **k: self.said.append(f"{_k}: {a[1]} {a[2]}"))
        m(QDialog, "exec", lambda dlg, *_a: self._exec(dlg))
        for kind in ("getText", "getItem", "getInt", "getDouble"):
            m(QInputDialog, kind, lambda *a, _k=kind, **k: self._typed(_k, a))
        m(QFileDialog, "getSaveFileName", lambda *a, **k: self._save(a))
        m(QFileDialog, "getOpenFileName", lambda *a, **k: self._open("getOpenFileName", ""))
        m(QFileDialog, "getOpenFileNames", lambda *a, **k: self._open("getOpenFileNames", []))
        m(QFileDialog, "getExistingDirectory", lambda *a, **k: str(self._next("folder", "")))
        m(QDesktopServices, "openUrl", lambda *_a: True)

    # ---- what is asked --------------------------------------------------------------------------------------------------
    def _next(self, what: str, cancelled):
        if self.answers:
            return self.answers.pop(0)
        assert self.looking, f"{self.key}: asked and no answer ready: {what}"
        return cancelled

    def _yes(self, a):
        return QMessageBox.Yes if self._next(f"{a[1]} {a[2]}", False) else QMessageBox.No

    def _typed(self, kind, a):
        nothing = {"getText": "", "getItem": "", "getInt": 0, "getDouble": 0.0}[kind]
        answer = self._next(f"{a[1]} {a[2]}", None)
        if callable(answer):  # chooses among what is offered
            answer = answer(a[3])
        return (nothing, False) if answer is None else (answer, True)

    def _open(self, _kind, nothing):
        path = self._next("file", nothing)
        return (path if isinstance(path, list) else str(path)), ""

    def _save(self, a):
        target = self.folder / "written"
        target.mkdir(exist_ok=True)
        return str(target / Path(a[2]).name.replace(":", "_")), ""

    def _exec(self, dlg, *_a):
        fill = self._next(dlg.windowTitle(), None)
        if fill is None:
            dlg.reject()
            return 0
        if fill is not True:
            fill(dlg)
        if dlg.result() == 0 and not getattr(dlg, "_done", False):
            box = dlg.findChild(QDialogButtonBox)
            if box is not None and box.button(QDialogButtonBox.Ok) is not None:
                box.button(QDialogButtonBox.Ok).click()
        return dlg.result()

    # ---- pressing --------------------------------------------------------------------------------------------------------
    def on(self, key: str) -> "Hands":
        """This page is in front, as the person has it."""
        self.key, self.page = key, self.pages[key] if key != "menus" else None
        self.has = self.menus() if key == "menus" else widgets_of(self.page)
        if key != "menus":
            self.w.go(key)
        self.quiet()
        return self

    def menus(self) -> dict:
        out, bar = {}, self.w.menuBar()

        def walk(menu, path):
            for a in menu.actions():
                sub = a.menu()
                if sub is not None:
                    if sub is not getattr(self.w, "recent_menu", None):
                        walk(sub, (*path, a.text()))
                elif a.text():
                    out[" > ".join((*path, a.text()))] = MenuItem(bar, *path, a.text())

        walk(bar, ())
        return out

    def quiet(self) -> None:
        """Everything that was begun is done: threads, late calls, the news of the main PC."""
        focus = QApplication.focusWidget()
        if focus is not None:  # the mouse is on its way to the next button
            focus.clearFocus()
        self._calm()
        self.rev, self.truth = self.main.run("out = [state.rev, dict(state.shelf.truth)]")
        self.until(lambda: self.state.rev == self.rev, 60)
        self._calm()

    def _calm(self) -> None:
        def busy():
            return QThreadPool.globalInstance().activeThreadCount() or self.state.refresher._due or any(
                t.isActive() and t.isSingleShot() and t.interval() < 500 for t in self.w.findChildren(QTimer))

        for _ in range(3):
            QApplication.processEvents()
            self.until(lambda: not busy(), 180)  # the pictures of the cards are drawn: long on a busy computer

    def compare(self) -> None:
        assert not self.errors, (self.key, self.errors, getattr(self.errors[0], "text", ""))
        assert self.state.shelf.truth == self.truth, self.key
        assert self.state.shelf.diff() == [], self.key

    def do(self, label: str, change, *answers) -> set:
        """`change()` is the person at the widget `label`. Answers the kinds of records that changed on the main PC."""
        self.quiet()
        assert label in self.has, (label, sorted(self.has))
        w = self.has[label]
        if isinstance(w, QWidget):
            assert w.isEnabled(), f"{self.key} {label}: cannot be pressed"
        before, self.answers = self.truth, list(answers)
        change(w)
        self.quiet()
        self.compare()
        assert not self.answers, f"{self.key} {label}: not asked: {self.answers} {self.said}"
        self.pressed.add(label)
        return {k.split("\x1f")[0] for k in before.keys() | self.truth.keys() if before.get(k) != self.truth.get(k)}

    def press(self, label: str, *answers, kinds: str = "", how=click, fine: str = "") -> None:
        """Press it; exactly these kinds of records changed on the main PC (and so on this one)."""
        self.said = []
        got = self.do(label, how, *answers)
        told = [s for s in self.said if not s.startswith(("information", "about")) and not (fine and fine in s)]
        if told or got != set(kinds.split()):  # all of them are said together at the end
            self.wrong.append(f"{label}: changed {' '.join(sorted(got))!r}, not {kinds!r} {told or ''}")

    def look(self, label: str, reason: str) -> None:
        """What changes nothing shared: pressed with "no" and "cancel" to every question."""
        w = self.has[label]
        if reason == OUTSIDE:
            return
        if reason == OFF:
            assert not w.isEnabled() or not w.isVisibleTo(self.page), f"{self.key} {label}: can be pressed"
            return
        assert reason in _NO_CHANGE, reason
        if isinstance(w, QWidget) and not w.isEnabled():
            return
        self.looking = True
        try:
            got = self.do(label, _touch)
        finally:
            self.looking = False
        for d in self.w.findChildren(QDialog):
            if d.isVisible():
                d.reject()
        assert not got, f"{self.key} {label}: changed {sorted(got)}"

    def finish(self, quiet: dict) -> None:
        """Every widget of the page was pressed, or is known to change nothing."""
        assert not self.wrong, "\n".join([self.key, *self.wrong])
        now = widgets_of(self.page) if self.page is not None else self.menus()
        with contextlib.suppress(KeyError):
            self.has = {**now, **{k: self.has[k] for k in self.pressed}}
        begins = {k[:-1]: r for k, r in quiet.items() if k.endswith("*")}  # a text with today's numbers in it
        quiet = {k: r for k, r in quiet.items() if not k.endswith("*")}
        for text, reason in begins.items():
            same = [k for k in now if k.startswith(text)]
            assert same, f"{self.key}: not there any more: {text}"
            quiet.update(dict.fromkeys(same, reason))
        missing = set(now) - self.pressed - set(quiet)
        assert not missing, f"{self.key}: neither pressed nor explained: {sorted(missing)[::-1]}"
        assert not set(quiet) - set(now), f"{self.key}: not there any more: {sorted(set(quiet) - set(now))}"
        assert not set(quiet) & self.pressed, f"{self.key}: explained and pressed: {sorted(set(quiet) & self.pressed)}"
        for label, reason in quiet.items():
            self.look(label, reason)


def _touch(w) -> None:
    if isinstance(w, (QCheckBox, QRadioButton)):
        w.click()
        if isinstance(w, QCheckBox):
            w.click()
    elif isinstance(w, QComboBox):
        was = w.currentIndex()
        for i in range(w.count()):
            w.setCurrentIndex(i)
        w.setCurrentIndex(was)
    elif isinstance(w, QLineEdit):
        was = w.text()
        for text in ("T-001", was):
            w.setText(text)
            w.editingFinished.emit()
            w.returnPressed.emit()
    elif isinstance(w, QAbstractSpinBox):
        w.stepUp()
        w.stepDown()
    elif isinstance(w, QAbstractItemView):
        w.selectAll()
    else:
        click(w)


def typed(text: str):
    """Into a box, and on to the next one."""
    def how(w):
        w.setText(text)
        w.setModified(True)
        w.editingFinished.emit()

    return how


def number(value):
    return lambda w: w.setValue(value)


def choose(index: int):
    return lambda w: w.setCurrentIndex(index)


def cell(row: int, col: int, text: str):
    return lambda t: t.item(row, col).setText(text)


# --------------------------------------------------------------------------------------------------------------------------
# The data, put in at the main PC
# --------------------------------------------------------------------------------------------------------------------------
JOB, EXPRESS = "SO-1/2", "Express: ทะเบียน"
PICTURE = [[(0.0, 0.0), (300.0, 0.0), (300.0, 200.0), (0.0, 200.0), (0.0, 0.0)]]


def seed(state, service) -> None:
    """Runs in the main PC: something for every button."""
    from test_shelf import fill

    from partlist_studio.core.laser import FlatPattern
    from partlist_studio.core.store_map import Rack
    from partlist_studio.core.movements import ST_CANCELLED, DocLine
    from partlist_studio.core.production import Job, JobPart
    from partlist_studio.core.purchasing import RequestLine
    from partlist_studio.core.stock import StockItem, StockList

    fill(state)
    state.stock_sources[EXPRESS] = StockList(source=EXPRESS, items=[
        StockItem("RRS-T-024-L-84", "เสาหน้า T90 (ซ้าย)", on_hand=3, min_qty=1, unit="ชิ้น"),
        StockItem("E-0002", "เสา", on_hand=0, min_qty=4, unit="ชิ้น"),
        StockItem("01-B00-0030", "เหล็กแผ่นดำ 3 มม.4x8ฟุต(ฝา+พื้น)", on_hand=9, unit="แผ่น", material="SS400")])
    state.active_sources.append(EXPRESS)
    state.rebuild_stock()
    # a document cancelled before the program gave the quantity back to the job
    old = state.ledger.new_doc("PD", [DocLine("T-002", "เสา", 1)], job=JOB, remark="จ่ายชิ้นส่วนประกอบกระบะ", date="2026-01-03")
    state.post_job_doc(old)
    issued = [p.issued for p in state.jobs[0].parts]
    state.cancel_doc(old, "ทดสอบ")
    assert old.status == ST_CANCELLED
    old.marked = None
    for p, n in zip(state.jobs[0].parts, issued):
        p.issued = n
    for n in range(3):  # to key into Express; one of them is in Express, and cancelled here
        doc = state.ledger.new_doc("OU", [DocLine("T-003", "แผ่น", 1)], date="2026-01-04")
        state.post_job_doc(doc)
    state.set_express_no(doc, "OU0000009")
    state.save_library()
    state.cancel_doc(doc, "คีย์ผิด")
    flat = state.flats.flats["T001"]
    flat.material, flat.thickness, flat.outline = "SS400", 3.0, PICTURE
    state.flats.flats["T009"] = FlatPattern("T-009", "แผ่นเล็ก", "SS400", 3.0, outline=PICTURE)
    state.requests.new([RequestLine("T-001", "ฝา", 2)], "2026-01-03")
    state.catalog.set_location("T-003", "P-POST-04")
    state.save_catalog()
    state.jobs.append(Job("SO-3", "M1", parts=[JobPart("1", "T-003", "แผ่น", 1, 2, from_stock=2)]))
    state.save_jobs()
    state.save_laser()
    service.count_items()  # what to count today
    state.save_orders()
    phone = service.pair(service.new_pair_code(), "มือถือ 1", "store")[0]
    for doc_type in ("OU", "OU", "RR", "OU"):
        service.submit_doc(phone, doc_type, [{"code": "T-003", "qty": 1}])
    service.report_problem(phone, "ขาดน็อต", JOB, 0, "พับ")
    service.set_racks([Rack.from_dict({"code": "A", "name": "ชั้น A", "aisle": 1, "order": 1, "levels": 2, "slots": 3})])
    state.settings_changed.emit()


def part_list(state) -> None:
    """The Part List open on the joined PC (a file of its own, not shared)."""
    from partlist_studio.core.models import DrawingRecord, Part

    pl = state.partlist
    pl.parts = [Part(item_no="1", part_no="T-001", name="ฝา", qty=1, unit="ชิ้น", material="SS400", spec="t3 x 200 x 300",
                     thickness=3.0, outline=PICTURE),
                Part(item_no="2", part_no="T-002", name="เสา", qty=2, unit="ชิ้น"),
                Part(item_no="3", part_no="Z-900", name="ของใหม่", qty=1, unit="ชิ้น")]
    pl.info.job_type, pl.info.so_no, pl.info.build_qty = "แบบใหม่", "SO-9", 1
    pl.drawings = [DrawingRecord(drawing_no="D-1", path="none.dxf")]
    state.partlist_replaced.emit()
    state.partlist_changed.emit()


def write_book(path: Path, rows: list[list]) -> Path:
    from partlist_studio.core.tabular import write_table

    write_table(path, rows[0], rows[1:])
    return path


STOCK_HEAD = ["รหัสสินค้า", "ชื่อสินค้า", "คงเหลือ", "หน่วย"]


def rows_of(table, text: str, col: int) -> list[int]:
    return [r for r in range(table.rowCount()) if table.item(r, col) is not None and text in table.item(r, col).text()]


def choose_rows(table, *rows) -> None:
    table.clearSelection()
    mode = table.selectionMode()
    table.setSelectionMode(QAbstractItemView.MultiSelection)
    for r in rows:
        table.selectRow(r)
    table.setSelectionMode(mode)


# --------------------------------------------------------------------------------------------------------------------------
# The pages
# --------------------------------------------------------------------------------------------------------------------------
def production(h: Hands) -> None:
    from PySide6.QtCore import QDate

    from partlist_studio.ui.pages.production import STEP_COL0

    p = h.page
    p._select_job(JOB)
    h.press("customer", how=typed("ลูกค้า ก"), kinds="job")
    h.press("due", how=lambda w: w.setDate(QDate(2026, 12, 1)), kinds="job")
    h.press("status", how=choose(2), kinds="job")
    h.press("sets", how=number(2), kinds="job log part")
    p.parts.selectRow(0)
    h.press("table parts", how=cell(0, STEP_COL0, "4"), kinds="part log")
    p.parts.selectRow(0)
    h.press("ผ่านขั้นถัดไป ▶", kinds="part log")
    p.parts.selectRow(1)

    def one(dlg):
        dlg.findChild(QAbstractSpinBox).setValue(2)

    h.press("บันทึกจำนวน…", one, kinds="job log part")
    p.parts.selectRow(1)
    h.press("แก้ขั้นตอน…", "ตัด, พับ, เชื่อม", kinds="part")
    p.parts.selectRow(1)
    h.press("เสร็จทั้งหมด ✓", kinds="part log")
    h.press("สร้างใบเบิก/รับ (PD · FR)", kinds="doc job no")
    h.on("production")
    p._select_job(JOB)
    h.press("+ เปิดงานผลิต ▾ > จาก Part List ปัจจุบัน (แบบที่เพิ่งนำเข้า)…", "SO-9", True, kinds="job part")
    p._select_job("SO-9")
    h.press("ลบงาน", True, kinds="job part")


def models(h: Hands) -> None:
    from openpyxl import Workbook

    p = h.page
    p.list.setCurrentRow(0)

    def job(dlg):
        dlg.job_no.setText("SO-10")
        dlg.customer.setText("ลูกค้า ข")

    h.press("สร้างงานผลิต (SO) จากแบบนี้…", job, kinds="job part")
    h.on("models")
    h.press("บันทึก Part List ปัจจุบันเป็นแบบ", "แบบใหม่", kinds="model")
    book = Workbook()
    sheet = book.active
    sheet.title = "กระบะ A"
    for row in (["รายการชิ้นส่วน กระบะ A"], ["ลำดับ", "รหัส", "รายการ", "ขนาด", "จำนวนที่ใช้"], [1, "T-001", "ฝา", "300", 2],
                [2, "T-002", "เสา", "200", 1]):
        sheet.append(row)
    book.save(h.folder / "models.xlsx")
    h.press("นำเข้าไฟล์ Parts List All Model", h.folder / "models.xlsx", kinds="model")
    p.list.setCurrentRow(0)
    h.press("ลบแบบ", True, kinds="model")


def nesting(h: Hands) -> None:
    from partlist_studio.ui.pages import nesting as mod

    p = h.page

    def add(dlg):
        if hasattr(dlg, "qty"):  # else the sheet is laid out by hand
            dlg.qty.setValue(1)

    h.press("ค่าเครื่องตัด…", lambda dlg: dlg.speeds.item(0, 1).setText("7777"), kinds="set")
    h.press("ขนาดแผ่นเพิ่มเอง…", lambda dlg: dlg._add(1000, 2000, 3, "ทดลอง"), kinds="set")
    h.press("บันทึกรูปคลี่จาก Part List ปัจจุบัน", kinds="flat")
    p.source.setCurrentIndex(p.source.findData(mod.SRC_JOBS))
    for n, (label, value) in enumerate((("gap", number(p.gap.value() + 1)), ("margin", number(p.margin.value() + 1)),
                                        ("หมุน 90° ได้", click))):
        value(h.has[label])  # a trial until the plan is made
        h.press(label, how=lambda _w: p.run(), kinds="set")
    assert p.groups
    h.press("+ เพิ่มแผ่น…", True)
    h.press("เพิ่มชิ้นลงที่ว่าง… #2", add)
    h.press("สร้างโปรแกรมตัด → คิวเลเซอร์", kinds="cut cutno")
    p.programs.selectRow(1)
    h.press("เพิ่มชิ้นลงที่ว่าง…", add, kinds="cut")
    p.programs.selectRow(1)
    h.press("เริ่มตัด ▶", kinds="cut")
    p.programs.selectRow(1)
    h.press("บันทึกตัดแล้ว ✓…", lambda dlg: dlg.operator.setText("ช่างตัด"), kinds="cut part log doc no")
    p.programs.selectRow(0)
    h.press("ส่งออกแพ็กเลเซอร์…", h.folder, False, kinds="cut")
    p.programs.selectRow(0)
    h.press("ยกเลิกโปรแกรม", True, kinds="cut")
    p.show_done.setChecked(True)
    p.programs.selectRow(0)
    h.press("ลบ", True, kinds="cut")
    p.show_done.setChecked(False)
    p.flats.selectRow(0)
    h.press("ลบที่เลือก", True, kinds="flat")


def stock(h: Hands) -> None:
    from PySide6.QtCore import Qt

    p, s = h.page, h.state
    p.tabs.setCurrentIndex(0)
    p.show_as("cards")

    def move(qty, post=True):
        def how(w):
            w.click()
            dlg = next(d for d in p.findChildren(QDialog) if d.isVisible())
            dlg.qty.setValue(qty)
            (dlg.ok if post else dlg.draft_btn).click()

        return how

    def count(qty):
        def how(w):
            w.click()
            dlg = next(d for d in p.findChildren(QDialog) if d.isVisible())
            dlg.qty.setValue(qty)
            dlg.ok.click()

        return how

    for label, how, kinds in (("เบิก…", move(1), "item doc no move part job"), ("รับ…", move(2), "item doc no move"),
                              ("นับ…", count(20), "item doc no move count")):
        p.show_item("T-001")
        h.press(label, how=how, kinds=kinds)
    p.show_item("T-001")
    h.press("ขอซื้อ…", lambda dlg: dlg.save(), kinds="req reqno")
    p.tabs.setCurrentIndex(0)
    p.show_item("T-002")
    h.press("ตั้งช่องเก็บ…", "B-02", kinds="slot")
    p.show_as("table")
    model = p.stock_model

    def on_hand(_view):
        row = next(r for r, i in enumerate(model.stock.items) if i.code == "T-003")
        col = next(c for c in range(model.columnCount()) if model.headerData(c, Qt.Horizontal) == "Min")
        assert model.setData(model.index(row, col), "7")

    h.press("table stock_view", how=on_hand, kinds="item")
    h.press("+ เพิ่มรายการ", kinds="item source stock")
    p.stock_search.clear()
    p.stock_view.selectRow(next(r for r in range(p.stock_proxy.rowCount())
                                if not p.stock_model.stock.items[p.stock_proxy.mapToSource(p.stock_proxy.index(r, 0)).row()].code))
    h.press("ลบที่เลือก", kinds="item")
    book = write_book(h.folder / "count.xlsx", [STOCK_HEAD, ["N-001", "ของใหม่", 5, "ชิ้น"]])
    h.press("นำเข้าไฟล์สต็อก", book, kinds="item source stock")
    row = next(r for r in range(p.sources.count()) if p.sources.item(r).data(Qt.UserRole) == "count.xlsx")
    h.press("list sources", how=lambda w: w.item(row).setCheckState(Qt.Unchecked), kinds="stock")
    p.sources.setCurrentRow(row)
    h.press("ลบแหล่งที่เลือก", kinds="item source")  # it was switched off before
    # the check of the material is in this Part List; the boxes of it are settings of all
    h.press("ไม่พบรหัสในสต็อก → ใช้ผลใกล้เคียงจากตารางเทียบรหัส / รายการใกล้เคียงที่สุด", kinds="set")
    # Min / Max
    for label, how in (("lead", number(21)), ("review", number(9)), ("history", number(60)), ("beds", number(3)), ("batch", number(4)),
                       ("service", choose(2))):
        how(h.has[label])  # tried out; counts for all when it is worked out with
        h.press(label, how=lambda _w: p.replenish.run(), kinds="set")
    h.press("ใช้ Min / Max ที่แนะนำ", kinds="item")
    h.press("ทำใบขอซื้อ…", lambda dlg: dlg.save(), kinds="req reqno")
    # orders
    o = p.orders
    p.tabs.setCurrentWidget(o)
    h.press("ใบขอซื้อใหม่…", lambda dlg: (dlg.add(_line("T-003", 5)), dlg.save()), kinds="req reqno")
    no = s.requests.requests[-1].no
    o.show_order(no)
    h.press("ใส่เลขที่ PO…", "PO9000001", kinds="req")
    o.show_order("PO9000001")
    h.press("ทำใบรับของ (RR)", kinds="doc no")
    h.on("stock")
    p.tabs.setCurrentWidget(o)
    o.show_order("PO9000001")
    h.press("ปิด / ยกเลิกใบขอซื้อ…", "ไม่ซื้อแล้ว", kinds="req")
    # steel
    steel = p.steel
    p.tabs.setCurrentWidget(steel)
    book = write_book(h.folder / "steel.xlsx", [STOCK_HEAD, ["01-B00-0044", "เหล็กแผ่นดำ 6 มม.4x8ฟุต", 4, "แผ่น"]])
    h.press("นำเข้าไฟล์สต็อกเหล็ก…", book, kinds="item source stock")
    steel.table.selectRow(0)
    h.press("ตรวจนับ → ใบปรับยอด (AJ)…", lambda dlg: dlg.spins[0].setValue(50), kinds="doc no")
    h.on("stock")
    p.tabs.setCurrentWidget(steel)
    steel.table.selectRow(0)
    h.press("รับเหล็กเข้า → ใบรับ (RR)…", lambda dlg: dlg.spins[0].setValue(5), kinds="doc no")
    h.on("stock")
    ready = p.ready
    p.tabs.setCurrentWidget(ready)
    ready.table.selectRow(0)
    h.press("ตั้งกลุ่มประกอบ…", lambda labels: labels[-1], kinds="group")
    ready.table.selectRow(0)
    h.press("ตั้งตำแหน่งเก็บ…", "C-03", kinds="slot")
    from partlist_studio.ui.pages.parts_ready import COL_LOCATION

    h.press("table table", how=cell(0, COL_LOCATION, "C-04"), kinds="slot")


def _line(code, qty):
    from partlist_studio.core.purchasing import RequestLine

    return RequestLine(code, code, qty)


def movements(h: Hands) -> None:
    from PySide6.QtCore import QDate

    p = h.page
    seen = {}

    def undo(w):
        w.click()
        dlg = next(d for d in p.findChildren(QDialog) if d.isVisible())
        seen["rows"] = len(dlg.rows)
        dlg._tick_all(True)
        dlg.ok.click()
        dlg.close()

    h.press("found_btn", True, how=undo, kinds="doc part")
    assert seen["rows"] == 1
    for name in ("PD – จ่ายวัตถุดิบเพื่อผลิต", "OU – จ่ายสินค้าใช้ภายใน", "FR – รับสินค้าสำเร็จรูปจากการผลิต", "RR – รับสินค้า (ซื้อ)",
                 "AJ – ปรับปรุงยอด (ตรวจนับ)"):
        h.press(f"ใบใหม่ ▾ > {name}", kinds="doc no")
    h.press("ลบร่าง", True, kinds="doc")
    draft = "ร่างจาก Part List (ยังไม่เปิดงาน) ▾ > "
    h.press(draft + "PD เบิกวัตถุดิบ (ตามผลตรวจวัตถุดิบ)", kinds="doc no")
    h.press(draft + "PD จ่ายชิ้นส่วนเพื่อประกอบ", kinds="doc no")
    h.press(draft + "FR รับชิ้นงานผลิตเสร็จเข้าสต็อก", kinds="doc no")
    h.press(draft + "OU จ่ายใช้ภายใน", kinds="doc no")
    for box, text in (("job", "SO-77"), ("department", "D1"), ("remark", "ทดลอง"), ("vendor", "V-01"), ("ref", "PO-7")):
        h.press(box, how=typed(text), kinds="doc")
    h.press("date", how=lambda w: (w.setDate(QDate(2026, 1, 9)), w.editingFinished.emit()), kinds="doc")
    h.press("+ บรรทัด", kinds="doc")
    p.lines.selectRow(p.lines.rowCount() - 1)
    h.press("ลบบรรทัด", kinds="doc")
    for r in reversed(range(1, p.lines.rowCount())):
        p.lines.selectRow(r)
        h.press("ลบบรรทัด", kinds="doc")
    h.press("table lines", how=cell(0, 3, "2"), kinds="doc")
    h.press("บันทึก (ตัด/รับสต็อก)", True, kinds="doc item move", fine="ไม่")
    h.press("express_no", how=typed("OU0000077"), kinds="doc move")
    h.press("ยกเลิกเอกสาร", "ทดสอบ", kinds="doc item move")
    p.tabs.setCurrentIndex(2)
    h.press("แนะนำจากชื่อแผ่นใน Express", kinds="raw")
    h.press("+ เพิ่ม", kinds="raw")
    last = p.raw.rowCount() - 1
    h.press("table raw", how=cell(last, 0, "T-002"), kinds="raw")
    p.raw.selectRow(last)
    h.press("ลบ", kinds="raw")


def express(h: Hands) -> None:
    from PySide6.QtCore import Qt

    from partlist_studio.core.movements import ST_POSTED

    p, s = h.page, h.state
    for box, text in (("warehouse", "02"), ("department", "D2")):
        h.press(box, how=typed(text), kinds="set")
    h.press("รวมจุดสั่งซื้อ Min/Max", kinds="set")
    t, last = p.outbox_table, len(p.OUTBOX_COLS) - 1
    waiting = [d for d in s.ledger.docs if d.status == ST_POSTED and not d.express_no]

    def row(no):
        return next(r for r in range(t.rowCount()) if t.item(r, 0).data(Qt.UserRole) == no)

    ou = [d for d in waiting if d.doc_type == "OU"]
    h.press("table outbox_table", how=lambda w: w.item(row(ou[0].doc_no), last).setText("OU0000011"), kinds="doc move")
    void = next(d for d in s.ledger.docs if d.void_in_express)
    t.selectRow(row(void.doc_no))
    h.press("ยกเลิกใน Express แล้ว", kinds="doc")
    book = write_book(h.folder / "numbers.xlsx", [["เลขที่ในโปรแกรม", "เลขที่ Express"], [ou[1].doc_no, "OU0000012"]])
    h.press("นำเข้าเลขที่ Express…", book, True, kinds="doc move")
    h.press("ใช้รหัส Express กับแบบกระบะ", True, kinds="model")
    book = write_book(h.folder / "stmas.xlsx", [STOCK_HEAD, ["X-0001", "ฝา", 1, "ชิ้น"], ["X-0002", "ถังน้ำ", 1, "ใบ"]])
    h.press("นำเข้าไฟล์จาก Express", book, kinds="item source stock xref")
    h.main.run("state.stock_sources['ไฟล์นับ'] = StockList(source='ไฟล์นับ', items=[StockItem('C-77', 'ถังน้ำ')]); state.rebuild_stock()")
    h.quiet()
    h.press("สร้างจากชื่อสินค้า", kinds="xref")
    h.press("+ เพิ่ม", kinds="xref")
    x = p.xref_table
    h.press("table xref_table", how=cell(x.rowCount() - 1, 0, "T-003"), kinds="xref")
    x.selectRow(x.rowCount() - 1)
    h.press("ลบ", kinds="xref")
    from partlist_studio.core.xref import XREF_HEADERS

    book = write_book(h.folder / "xref.xlsx", [XREF_HEADERS, ["T-003", "01-0033", "แผ่น", "", ""]])
    h.press("นำเข้า…", book, kinds="xref")


def sheets(h: Hands) -> None:
    from partlist_studio.core.xref import XREF_HEADERS

    p = h.page
    ask = {p.ws_parts.text(): [["รหัส", "รายการ", "จำนวน"], ["T-001", "ฝา", 1]],
           p.ws_stock.text(): [STOCK_HEAD, ["G-001", "จากชีต", 4, "ชิ้น"]],
           p.ws_xref.text(): [XREF_HEADERS, ["T-003", "01-0044", "แผ่น", "", ""]],
           p.ws_models.text(): [["แบบ", "ลำดับ", "รหัส", "รายการ", "ขนาด", "จำนวนที่ใช้"], ["M9", 1, "T-001", "ฝา", "", 1]]}

    class Sheet:
        def read_rows(self, _url, name):
            return ask[name]

        def write_rows(self, *_a):
            return "https://example.com"

        def worksheet_titles(self, *_a):
            return list(ask)

    p.client = Sheet
    h.press("⬇ ดึงจาก Google Sheet #2", kinds="item source stock")
    h.press("⬇ ดึงจาก Google Sheet #3", kinds="xref")
    h.press("⬇ ดึงจาก Google Sheet #4", kinds="model")


def mobile(h: Hands) -> None:
    p = h.page
    p.tabs.setCurrentIndex(3)
    h.press("หาชั้นวางจากตำแหน่งเก็บ", kinds="rack")
    h.press("เพิ่มชั้นวาง", "B-ROW", kinds="rack")
    h.press("table racks", how=cell(0, 1, "ชั้นหน้า"), kinds="rack")
    p.racks.selectRow(p.racks.rowCount() - 1)
    h.press("ลบชั้นวางที่เลือก", kinds="rack")
    p.tabs.setCurrentIndex(2)

    def pick(kind):
        p.inbox.selectRow(next(r for r, x in enumerate(p._subs()) if x.is_open and x.kind == kind))

    pick("doc")
    h.press("ยืนยัน → บันทึกเอกสาร", kinds="inbox doc no item move")
    pick("doc")
    h.press("ยืนยันเป็นร่าง", kinds="inbox doc no")
    pick("doc")
    h.press("ไม่ใช้", kinds="inbox")
    pick("problem")
    h.press("แก้แล้ว", kinds="inbox")


def today(h: Hands) -> None:
    p = h.page
    run, more = "ทำใบขอซื้อ…", "ดู Min / Max"  # their text is that of the section

    def section(key, label, *answers, how=click, kinds=""):
        h.on("today")
        h.has[run], h.has[more] = p.main, p.more
        p.show_section(key)
        if p.table.rowCount():
            p.table.selectRow(0)
        assert h.has[label].isEnabled(), (key, p.table.rowCount())
        h.press(label, *answers, how=how, kinds=kinds)

    def count(w):
        w.click()
        dlg = next(d for d in p.findChildren(QDialog) if d.isVisible())
        dlg.per_day.setValue(dlg.per_day.value() + 1)
        dlg.per_day.editingFinished.emit()
        dlg.table.item(0, 4).setText("3")
        dlg.save()
        dlg.close()

    for key in ("confirm", "pick", "draft", "po"):
        section(key, run)  # goes to the page where it is done
    section("express", run)
    h.main.run(f"""
job = next(j for j in state.jobs if j.job_no == {JOB!r})
state.record_parts(job, [(p, "เสร็จ", 0) for p in job.parts]) if hasattr(state, "record_parts") else None
""")
    section("receive", run, kinds="doc job no")
    section("count", run, how=count, kinds="count doc item move no plan")
    section("low", run, lambda dlg: dlg.save(), kinds="req reqno")
    section("place", run, "D-01", kinds="slot")
    h.on("today")
    p.show_section("low")


def settings(h: Hands) -> None:
    p = h.page
    h.press("+ เพิ่มวัสดุ", kinds="set")
    h.press("table table", how=cell(0, 1, "7.9"), kinds="set")
    p.table.selectRow(p.table.rowCount() - 1)
    h.press("ลบที่เลือก", kinds="set")
    h.press("คืนค่าเริ่มต้น", kinds="set")
    h.press("thk_default", how=number(4.5), kinds="set")


def parts(h: Hands) -> None:
    p = h.page
    p.view.selectRow(0)

    def stainless(dlg):
        dlg.set_rb.setChecked(True)
        dlg.value.setCurrentText("SS304")

    h.press("เปลี่ยนวัสดุ…", stainless, kinds="flat")  # the outline of the code, that all PCs lay out for the laser


def menus(h: Hands) -> None:
    from partlist_studio.core.movements import DOC_TYPES

    for code, (name, _sign) in DOC_TYPES.items():
        h.press(f"ขั้นตอนงาน > ⑥ ใบเบิก / รับใหม่ > {code} – {name}", kinds="doc no")


def nothing(_h: Hands) -> None:
    """Only what stands in QUIET."""


_UP, _DOWN = "⬆ ส่งไป Google Sheet", "⬇ ดึงจาก Google Sheet"
QUIET: dict[str, dict[str, str]] = {
    "production": {
        "+ เปิดงานผลิต ▾ > จากแบบกระบะมาตรฐาน (เลือกรุ่นย่อย)…": LOOK, "list list": LOOK, "scan": LOOK, "แสดงงานที่ปิดแล้ว": LOOK,
        "ticket_layout": OWN, "พิมพ์ใบงาน (QR)…": FILE, "ใบจัดชุด (Excel)…": FILE, "ส่งออก ▾ > สถานะงานที่เลือก (Excel)…": FILE,
        "ส่งออก ▾ > สถานะทุกงานที่ยังไม่ปิด (Excel)…": FILE},
    "models": {
        "list list": LOOK, "รูปคมชัดจากไฟล์ต้นฉบับ…": LOOK, "สร้าง Part List จากแบบนี้…": LOOK,
        "ส่งออก ▾ > แบบที่เลือก (รูปแบบเดียวกับไฟล์บริษัท พร้อมรูป)…": FILE,
        "ส่งออก ▾ > ทุกแบบ (รูปแบบเดียวกับไฟล์บริษัท พร้อมรูป)…": FILE},
    "nesting": {
        "คำนวณแผนตัด": LOOK, "source": LOOK, "list jobs": LOOK, "flat_search": LOOK, "แสดงที่ตัดแล้ว / ยกเลิก": LOOK,
        "แก้ ›": LOOK, "default_thk": OWN, "ใบสั่งตัด (Excel)…": FILE, "ส่งออก ▾ > แผนตัดเพื่อดูจำนวนแผ่น/ต้นทุนเหล็ก (Excel)…": FILE,
        "ส่งออก ▾ > แผนวางชิ้นงานเปิดดูใน ZWCAD (DXF)…": FILE, "ส่งออก ▾ > ไฟล์ทดสอบเลเยอร์สำหรับเครื่องเลเซอร์ (DXF)…": FILE,
        "ส่งออก ▾ > ไฟล์ให้เครื่องเลเซอร์: โปรแกรมที่ยังไม่ตัด (DXF + ใบสั่งตัด)…": FILE},
    "movements": {
        "filter": LOOK, "search": LOOK, "type_filter": LOOK, "ดูรายการ": LOOK, "ไว้ทีหลัง": OWN, "⚠ ใบที่ยกเลิกแต่ใบงานยังนับ": LOOK,
        "ส่งออก ▾ > ประวัติการเคลื่อนไหว (บัตรสินค้า)…": FILE, "ส่งออก ▾ > เอกสารที่เลือก (ร่างสำหรับคีย์ Express)…": FILE},
    "express": {
        "category": OWN, "account_group": OWN, "table result": LOOK, "ตรวจรหัส Part List ↔ Express": LOOK, "ตรวจรูปแบบรหัส Express": LOOK,
        "ตั้งรหัสใหม่…": LOOK, "ฝึกคีย์ (ตัวอย่าง)…": LOOK, "คีย์เข้า Express อัตโนมัติ…": LOOK, "PD จ่ายวัตถุดิบเพื่อผลิต": FILE,
        "ใบขอซื้อ (1.ซื้อ)": FILE, "สินค้าใหม่ (4.สินค้า)": FILE, "ไฟล์ตัวอย่าง…": FILE, "ส่งออกไฟล์ส่ง Express…": FILE,
        "Parts List All Model (รหัส Express)": FILE, "ฟอร์มทะเบียนสินค้า": FILE, "ส่งออกรายงานรหัส…": FILE, "ส่งออก…": FILE,
        "เทียบสต็อก Express ↔ Google Sheet": OUTSIDE, "ส่งสต็อก Express ขึ้น Google Sheet": OUTSIDE},
    "sheets": {
        **{f"{_UP}{n}": LOOK for n in ("", " #2", " #3", " #4", " #5", " #6", " #7")}, _DOWN: LOOK, "ทดสอบการเชื่อมต่อ": LOOK,
        "คัดลอกอีเมล": LOOK, "เลือกไฟล์…": OWN,
        **dict.fromkeys(("cred", "url", "ws_parts", "ws_stock", "ws_check", "ws_xref", "ws_models", "ws_production", "ws_movements"), OWN)},
    "mobile": {
        **dict.fromkeys(("เปลี่ยนบทบาท…", "ตั้งสถานี…", "ให้ / ถอนสิทธิ์ยืนยัน", "ยกเลิกสิทธิ์ / คืนสิทธิ์", "ลบเครื่อง", "สร้างรหัสจับคู่ใหม่",
                        "คัดลอกลิงก์", "ให้รหัสจับคู่บนจอใช้จากนอกโรงงานได้ด้วย", "ย่อลิงก์ชั่วคราวให้สั้น (is.gd) ไว้ส่งทาง LINE",
                        "เปิดออนไลน์ทุกครั้งที่เปิดโปรแกรม", "เปิดออนไลน์", "เชิญเครื่องใหม่ (นอกโรงงาน)…", "คัดลอกลิงก์ออนไลน์",
                        "เลือกไฟล์ cloudflared…", "เปิดใช้งานมือถือทุกครั้งที่เปิดโปรแกรม", "ใช้พอร์ตใหม่", "สร้างใบรับรองใหม่…",
                        "ให้มือถือบันทึกยอดนับได้เลย เมื่อกดยืนยันบนมือถือ", "online_token", "online_url", "port", "http_port", "address",
                        "online_mode", "เปิดใช้งานมือถือ"), OFF),
        "พิมพ์ป้ายตำแหน่ง (QR ใหญ่)…": FILE, "per_page": LOOK, "inbox_filter": LOOK},
    "settings": {
        "conv_path": OWN, "cut_layer": OWN, "gap_tol": OWN, "thk_mode": OWN, "แก้เส้นตัดอัตโนมัติตอนนำเข้า": OWN, "เลือก…": OWN,
        "ค้นหาอัตโนมัติ": OWN, "อัปเดตเองอัตโนมัติ": OWN, "ดาวน์โหลด ODA File Converter": OUTSIDE, "ตรวจหารุ่นใหม่": OUTSIDE,
        "อัปเดตแล้วเปิดใหม่": OUTSIDE, "เปิดหน้าดาวน์โหลด": OUTSIDE, "กลับไปรุ่นก่อนหน้า": OUTSIDE,
        **dict.fromkeys(("+ เพิ่มคอม", "ให้สิทธิ์ตามที่เลือกด้านบน", "หยุดใช้", "ลบ…", "role"), OFF),
        "ใช้เครื่องเดียว": LOOK, "เครื่องนี้เป็นเครื่องหลัก": LOOK, "ใช้ข้อมูลร่วมกับเครื่องหลัก": LOOK, "ลองเชื่อมตอนนี้": LOOK,
        "เชื่อมใหม่…": LOOK, "เปลี่ยนที่อยู่…": LOOK, "นำข้อมูลเดิมไปไว้ที่เครื่องหลัก…": LOOK, "รายการเดิมเป็น Excel…": FILE,
        "เครื่องหลักเสีย – ใช้เครื่องนี้แทน…": LOOK, "เลิกใช้ร่วมกัน…": LOOK},
    "today": {
        **dict.fromkeys(("ของขาด / ต้องสั่งซื้อ", "นับสต็อกวันนี้", "ผลิตเสร็จ รอรับเข้า", "ยังไม่มีตำแหน่งเก็บ", "รอคีย์เข้า Express", "รอยืนยันจากมือถือ",
                        "รอหยิบให้งาน", "สั่งไว้ ยังไม่มา", "เอกสารร่างรอบันทึก", "ดู Min / Max"), LOOK)},
}
QUIET["stock"] = {
    **dict.fromkeys(("brand", "family", "find", "kind", "list groups", "search", "search #2", "show_what", "show_what #2", "stock_search",
                     "คำนวณ Min / Max", "ตรวจวัตถุดิบเทียบสต็อก", "เฉพาะที่งานเปิดต้องใช้", "แก้ที่หน้าภาพรวม ›", "▦  การ์ด", "☰  ตาราง",
                     "อ่านใหม่", "ตั้งโฟลเดอร์ข้อมูล Express…"), LOOK),
    **dict.fromkeys(("table req_view", "ยืนยันรหัสที่เลือก → รหัสสโตร์ใน Part List", "ล้างรหัสสโตร์ที่เลือก", "อัปเดตสถานะใน Part List"), OWN),
    **dict.fromkeys(("พิมพ์ป้ายชั้นวาง (QR)…", "พิมพ์ใบขอซื้อ (Excel)…", "ส่งออก Excel", "ส่งออก Excel…", "ส่งออก Min/Max (Excel)",
                     "ส่งออก ▾ > สต็อก (Excel/CSV หัวตารางเดียวกับ Express)…",
                     "ส่งออก ▾ > สต็อกรูปแบบไฟล์นับสต๊อค (STBALLL + Format Stock R1)…", "ส่งออกผลตรวจ (Excel)", "ส่งออกรายการค้างรับ (Excel)…",
                     "ส่งออกรายการต้องสั่ง (Excel)", "ส่งออกใบขอซื้อ (ร่าง)", "ใบจ่ายเหล็ก (ลงแท็บสต๊อกเหล็ก)"), FILE)}
QUIET["dashboard"] = {
    **dict.fromkeys(("นำเข้าแบบ DWG/DXF", "ขั้นต่อไป: *", "ไป ›", "ไป › #2", "ไป › #3", "ไป › #4", "ไป › #5", "ไป › #6"), LOOK),
    **dict.fromkeys(("−", "+", "เลขที่ SO", "ลูกค้า", "รุ่นรถ", "แบบงาน", "เลขที่แบบหลัก", "Rev.", "ผู้จัดทำ", "วันที่", "edit", "brand"), OWN)}
QUIET["drawings"] = {
    "นำเข้าแบบ DWG/DXF": LOOK, "เทียบ Rev.": LOOK, "ส่งออกทะเบียนแบบ": FILE,
    **dict.fromkeys(("อ่านแบบนี้อีกครั้ง", "เพิ่มรายการจากแบบนี้…", "ลบออกจากทะเบียน"), OWN)}
QUIET["parts"] = {
    "ตรวจวัตถุดิบเทียบสต็อก": LOOK, "search": LOOK, "status_filter": LOOK,
    **dict.fromkeys(("เพิ่มรายการ ▾ > ตาราง BOM จาก ZWCAD / Excel / CSV…", "เพิ่มรายการ ▾ > จากแบบกระบะมาตรฐาน (หน้า แบบกระบะ)…", "ปรับความหนา…",
                     "+ เพิ่มแถว", "ลบแถวที่เลือก", "เรียงลำดับใหม่", "table view"), OWN),
    **dict.fromkeys(("ส่งออก ▾ > ตาราง Part List สำหรับ ZWCAD (DXF)…", "ส่งออก ▾ > ตาราง Part List สำหรับ ZWCAD (DWG)…",
                     "ส่งออก ▾ > BOM สำหรับ ZWCAD Data Link (CSV/Excel)…", "ส่งออก ▾ > Part List ภาษาไทย สำหรับสโตร์/ฝ่ายผลิต (Excel)…",
                     "ส่งออก ▾ > Part List รูปแบบบริษัท (Parts List All Model พร้อมรูป)…"), FILE)}
QUIET["board"] = {
    **dict.fromkeys(("▦  ดูสต็อกเป็นการ์ด ›", "อ่านใหม่", "ตั้งโฟลเดอร์ข้อมูล Express…", "ดูในสต็อก ›",
                     "% นับสต็อกแล้ว*", "ขาด / ต่ำกว่า Min*", "มีของในสต็อก*", "ยอดติดลบ*", "สั่งไว้ ยังไม่มา*", "ไม่เคลื่อนไหวเกิน*",
                     "find", "kind", "which"), LOOK),
    "ส่งออกรายการ (Excel)…": FILE}
QUIET["menus"] = {
    **dict.fromkeys(("Express > ตรวจรหัส Part List ↔ Express", "Express > ตรวจรูปแบบรหัส Express", "Express > ตั้งรหัสใหม่ตามกฎรหัส…",
                     "Express > ตารางเทียบรหัส", "Express > นำเข้าทะเบียนสินค้า / สินค้าคงเหลือ…", "Express > ใช้รหัส Express กับแบบกระบะ…",
                     "ขั้นตอนงาน > ทำขั้นต่อไป ›", "ขั้นตอนงาน > เทียบ Rev. แบบ / Part List…", "ขั้นตอนงาน > ① นำเข้าแบบ DWG/DXF…",
                     "ขั้นตอนงาน > ② Part List", "ขั้นตอนงาน > ③ เปิดงานผลิตจาก Part List…",
                     "ขั้นตอนงาน > ③ เปิดงานผลิตจากแบบกระบะ (เลือกรุ่นย่อย)…", "ขั้นตอนงาน > ④ คิวเลเซอร์ / บันทึกตัดเสร็จ",
                     "ขั้นตอนงาน > ④ วางแผนตัดเลเซอร์", "ขั้นตอนงาน > ⑤ Min / Max & เตือนสั่งซื้อ",
                     "ขั้นตอนงาน > ⑤ ชิ้นส่วนพร้อมประกอบ (แยกกลุ่ม)", "ขั้นตอนงาน > ⑤ นับสต็อกวันนี้…", "ขั้นตอนงาน > ⑤ ใบขอซื้อใหม่…",
                     "ขั้นตอนงาน > ⑤ ใบสั่งซื้อ (PO) ค้างรับ", "ขั้นตอนงาน > ⑥ ประวัติการเคลื่อนไหวสินค้า", "ช่วยเหลือ > ค้นหาคำสั่ง…",
                     "ช่วยเหลือ > ผู้ช่วย · สอนใช้งานทีละขั้น", "ช่วยเหลือ > วิธีใช้ย่อ และปุ่มลัด", "ช่วยเหลือ > เกี่ยวกับโปรแกรม",
                     "ผู้ใช้ > ผู้ใช้และสิทธิ์…"), LOOK),
    **dict.fromkeys(("Express > Parts List All Model (รหัส Express)…", "Express > ฟอร์มทะเบียนสินค้า…",
                     "Express > ร่าง PD จ่ายวัตถุดิบเพื่อผลิต…", "Express > ร่างใบขอซื้อ…", "Express > สินค้าใหม่สำหรับเปิดรหัส…"), FILE),
    **dict.fromkeys((f"ไฟล์ > ส่งออก > {t}…" for t in ("ทะเบียนแบบ (Excel)", "ตาราง Part List สำหรับ ZWCAD (DXF)",
                                                     "ตาราง Part List สำหรับ ZWCAD (DWG)", "Part List ภาษาไทย (Excel)",
                                                     "Part List รูปแบบบริษัท (Parts List All Model พร้อมรูป)",
                                                     "BOM สำหรับ ZWCAD (CSV/Excel)")), FILE),
    "ไฟล์ > บันทึก": FILE, "ไฟล์ > บันทึกเป็น…": FILE,
    **dict.fromkeys((f"ไฟล์ > นำเข้า > {t}…" for t in ("ไฟล์จาก Express (ทะเบียนสินค้า / รายงาน)", "ไฟล์ Parts List All Model (แบบกระบะ + รูป)",
                                                     "แบบ 2D ZWCAD (DWG/DXF)", "ตาราง BOM ZWCAD / Excel / CSV",
                                                     "สต็อก: ไฟล์นับสต๊อค / สต๊อกเหล็ก / อะไหล่กระบะ")), LOOK),
    "ไฟล์ > เปิด…": LOOK, "ไฟล์ > งานใหม่": OWN,
    "ช่วยเหลือ > อัปเดตโปรแกรม…": OUTSIDE, "ผู้ใช้ > สลับผู้ใช้ / ล็อกหน้าจอ": OUTSIDE, "ไฟล์ > ออก": OUTSIDE,
}
PAGES = {"production": production, "models": models, "nesting": nesting, "stock": stock, "movements": movements, "express": express,
         "sheets": sheets, "mobile": mobile, "today": today, "settings": settings, "dashboard": nothing, "drawings": nothing,
         "parts": parts, "board": nothing, "menus": menus}
