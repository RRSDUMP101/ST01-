"""The pages with one set of data on several PCs: every button that changes something is pressed on a joined PC and what the
main PC has afterwards is compared; two people in the same place; no connection; and a PC alone. Two programs in one process
(tests/test_shelf.py). All rows are made up."""

import os
from datetime import date, datetime
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QWidget  # noqa: E402
from test_shelf import SRC, Link, app, equal, item, joined as join_pc, main, phones  # noqa: E402, F401
from test_shelf import _own_settings  # noqa: E402, F401

from partlist_studio.core import access, pc_api  # noqa: E402
from partlist_studio.core.express_moves import ItemMoves, MoveData  # noqa: E402
from partlist_studio.core.express_po import Bought, ExpressLine, ExpressPO, PoData, Usual  # noqa: E402
from partlist_studio.core.models import Part  # noqa: E402
from partlist_studio.core.movements import ST_CANCELLED, ST_DRAFT, ST_POSTED, DocLine  # noqa: E402
from partlist_studio.core.production import DONE, JOB_STATUSES  # noqa: E402
from partlist_studio.core.purchasing import RequestLine  # noqa: E402
from partlist_studio.core.shelf import NotSaved  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402
from partlist_studio.ui import state as state_mod  # noqa: E402
from partlist_studio.ui.count_dialog import save_counts  # noqa: E402
from partlist_studio.ui.express_bot_dialog import ExpressBotDialog  # noqa: E402
from partlist_studio.ui.item_dialogs import OUT, CountOne, MoveDialog  # noqa: E402
from partlist_studio.ui.keying import Keying  # noqa: E402
from partlist_studio.ui.orders_feed import OrdersFeed  # noqa: E402
from partlist_studio.ui.pages.express import ExpressPage  # noqa: E402
from partlist_studio.ui.pages.models import ModelsPage  # noqa: E402
from partlist_studio.ui.pages.movements import MovementsPage  # noqa: E402
from partlist_studio.ui.pages.nesting import NestingPage  # noqa: E402
from partlist_studio.ui.pages.partlist import PartListPage  # noqa: E402
from partlist_studio.ui.pages.production import STEP_COL0, ProductionPage  # noqa: E402
from partlist_studio.ui.pages.replenish import ReplenishTab  # noqa: E402
from partlist_studio.ui.pages.stock import StockPage  # noqa: E402
from partlist_studio.ui.request_dialog import RequestDialog  # noqa: E402
from partlist_studio.ui.saving import SharedBoxes, beside, without  # noqa: E402

JOB = "SO-1/2"


class Full(Link):
    """Also the commands of core/pc_api.COMMANDS, for a device of its own."""

    def do(self, name, op="", **args):
        if name not in pc_api.COMMANDS:
            return super().do(name, op, **args)
        work, saved = pc_api.COMMANDS[name]
        device = SimpleNamespace(id=self.host, name=self.host)

        def run(x):
            def fn():
                try:
                    return work(self.main.mobile, args, self.actor, device)
                except pc_api.LeaseTaken as e:
                    raise NotSaved(str(e)) from e
                except ValueError as e:
                    raise NotSaved(str(e)) from e

            answer = self.main.run_remote(x, self.actor, fn, self.host) if saved else fn()
            return {**self.main.changes_since(self.state.rev), "answer": answer}

        return self._send(run, op)


class Actions:
    def __init__(self):
        self.errors, self.went = [], []

    def __getattr__(self, name):  # any other thing of the menus
        return lambda *a, **k: None

    def error(self, title, text):
        self.errors.append((title, text))

    def go(self, page):
        self.went.append(page)


@pytest.fixture()
def pc(tmp_path, main):  # noqa: F811
    s = join_pc(tmp_path, main)
    Full(s, main, access.OPEN, "PC-2")
    return s


@pytest.fixture()
def yes(monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)


@pytest.fixture()
def pages(app):  # noqa: F811
    made = []

    def make(cls, *args):
        page = cls(*args)
        made.append(page)
        return page

    yield make
    app.processEvents()
    for p in made:
        p.close()
        p.deleteLater()


def quiet(app, fn, *args):  # noqa: F811
    """The NotSaved that the program shows in a box."""
    with pytest.raises(NotSaved) as e:
        fn(*args)
    app.processEvents()
    return e.value


def offline(s):
    s.link.online, s.link.why_not = False, "ติดต่อเครื่องหลักไม่ได้"


# ---- เบิก / รับ ------------------------------------------------------------------------------------------------------------
def test_a_document_from_draft_to_cancel_on_a_joined_pc(app, main, pc, pages, yes, monkeypatch):  # noqa: F811
    page = pages(MovementsPage, pc, Actions(), None)
    part = main.jobs[0].parts[0]
    doc = page.new_doc("PD", [DocLine("T-001", "ฝา", 2)], job=JOB, remark="จ่ายชิ้นส่วน")
    equal(main, pc)
    page.remark.setText("จ่ายชิ้นส่วน เพิ่ม")
    page.remark.editingFinished.emit()
    assert main.ledger.find(doc.doc_no).remark == "จ่ายชิ้นส่วน เพิ่ม"
    page.lines.item(0, 3).setText("3")
    assert main.ledger.find(doc.doc_no).lines[0].qty == 3
    page.new_doc("PD", [DocLine("T-001", "ฝา", 1), DocLine("T-001", "ฝา", 1)], job=JOB)
    page.lines.selectRow(1)
    kept = page.doc.lines[0]
    page.remove_lines()  # two rows that look the same: the chosen one goes
    assert len(page.doc.lines) == 1 and page.doc.lines[0] is kept
    page.delete_draft()
    equal(main, pc)
    page.open_doc(doc.doc_no)
    page.post_doc()
    assert main.ledger.find(doc.doc_no).status == ST_POSTED and part.issued == 3 and item(main, "T-001").on_hand == 7
    page.express_no.setText("PD0000001")
    page.express_no.setModified(True)
    page._save_header()
    assert main.ledger.find(doc.doc_no).express_no == "PD0000001"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("ทดสอบ", True))
    page.cancel_doc()
    assert main.ledger.find(doc.doc_no).status == ST_CANCELLED and part.issued == 0 and item(main, "T-001").on_hand == 10
    page.add_raw()
    n = len(pc.raw_uses)
    page.raw.item(n - 1, 0).setText("T-002")
    page.raw.item(n - 1, 4).setText("1.5")
    assert (main.raw_uses[-1].part_code, main.raw_uses[-1].qty) == ("T-002", 1.5)
    page.raw.selectRow(0)
    page.remove_raw()
    assert [u.part_code for u in main.raw_uses] == ["T-002"]
    equal(main, pc)


def test_two_people_in_the_header_of_one_draft(app, main, pc, pages):  # noqa: F811
    a, b = pages(MovementsPage, main, Actions(), None), pages(MovementsPage, pc, Actions(), None)
    doc = a.new_doc("OU", [DocLine("T-001", "ฝา", 2)], remark="ก")
    pc.link.feed()
    app.processEvents()
    b.open_doc(doc.doc_no)
    b.vendor.setText("กำลังพิมพ์")  # typed and not left yet
    a.remark.setText("ข")
    a.remark.editingFinished.emit()
    pc.link.feed()
    app.processEvents()
    assert b.remark.text() == "ข" and b.vendor.text() == "กำลังพิมพ์"  # the news came, what is typed stays
    b.vendor.editingFinished.emit()
    assert (doc.remark, doc.vendor) == ("ข", "กำลังพิมพ์")  # the old remark of the box is not written back
    app.processEvents()
    # both the same box
    b.ref.setText("PO-B")
    a.ref.setText("PO-A")
    a.ref.editingFinished.emit()
    pc.link.feed()
    app.processEvents()
    e = quiet(app, b._save_header)
    assert "PO-A" in str(e.clashes[0].now) and doc.ref == "PO-A" == b.ref.text()
    equal(main, pc)


def test_a_line_that_went_while_its_cell_was_open(app, main, pc, pages):  # noqa: F811
    page = pages(MovementsPage, pc, Actions(), None)
    doc = page.new_doc("OU", [DocLine("T-001", "ฝา", 2), DocLine("T-002", "เสา", 1)])
    there = main.ledger.find(doc.doc_no)
    there.lines = [there.lines[1]]
    main.save_library()
    pc.link.feed()  # the table is not drawn again yet
    e = []
    page.lines.blockSignals(True)
    page.lines.item(0, 3).setText("9")
    page.lines.blockSignals(False)
    try:
        page._line_edited(page.lines.item(0, 3))
    except NotSaved as x:
        e.append(x)
    app.processEvents()
    assert e and [(ln.code, ln.qty) for ln in there.lines] == [("T-002", 1)]
    assert page.lines.rowCount() == 1 and page.lines.item(0, 0).text() == "T-002"
    main.post_doc(there)
    pc.link.feed()
    app.processEvents()
    page.refresh()
    assert not page.lines.item(0, 3).flags() & Qt.ItemIsEditable  # saved over there: closed here
    assert there.status == ST_POSTED
    equal(main, pc)


def test_nothing_changes_without_the_main_pc(app, main, pc, pages, yes):  # noqa: F811
    page = pages(MovementsPage, pc, Actions(), None)
    work = pages(ProductionPage, pc, Actions())
    doc = page.new_doc("OU", [DocLine("T-001", "ฝา", 2)], remark="ก")
    before = main.rev
    offline(pc)
    page.remark.setText("ข")
    quiet(app, page._save_header)
    assert page.remark.text() == "ก" == pc.ledger.find(doc.doc_no).remark
    quiet(app, page.post_doc)
    assert pc.ledger.find(doc.doc_no).status == ST_DRAFT
    page.delete_draft()
    assert "เครื่องหลัก" in page.actions.errors[-1][1] and "ไม่มีสิทธิ์" not in page.actions.errors[-1][1]
    assert pc.ledger.find(doc.doc_no) is not None and any(d.doc_no == doc.doc_no for d in pc.ledger.docs)
    quiet(app, page.new_doc, "OU", [])
    work.parts.selectRow(0)
    quiet(app, work.finish)
    quiet(app, work.make_documents)
    assert main.rev == before and not pc.shelf.diff()


# ---- งานผลิต ---------------------------------------------------------------------------------------------------------------
def test_work_on_a_job(app, main, pc, pages, yes, monkeypatch):  # noqa: F811
    page = pages(ProductionPage, pc, Actions())
    job, part = main.jobs[0], main.jobs[0].parts[0]
    page.parts.selectRow(0)
    page.advance()  # ตัด had 3 of 8: the rest passes
    assert part.done["ตัด"] > 3 and job.log[-1].by == main.who()
    page.customer.setText("ลูกค้าสมมติ")
    page.customer.editingFinished.emit() if page.customer.receivers("2editingFinished()") else page._info_edited()
    assert job.customer == "ลูกค้าสมมติ"
    page.parts.selectRow(0)
    page.finish()
    assert part.status == DONE
    col = STEP_COL0 + 0
    now = part.done["ตัด"]
    row = page._rows.index(pc.jobs[0].parts[0])
    page.parts.item(row, col).setText(str(now - 2))  # a correction downwards
    assert part.done["ตัด"] == now - 2 and job.log[-1].note == "แก้ไขจำนวน"
    equal(main, pc)
    docs = len(main.ledger.docs)
    page.make_documents()
    assert len(main.ledger.docs) > docs and set(job.docs) == set(pc.jobs[0].docs)
    pc.partlist.parts = [Part(part_no="T-002", name="เสา", qty=1)]
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (k.get("text", ""), True))
    page.new_from_partlist()
    assert [j.job_no for j in main.jobs] == [JOB, "JOB-002"]
    page._select_job("JOB-002")
    page.remove_job()
    assert [j.job_no for j in main.jobs] == [JOB]
    equal(main, pc)


def test_a_piece_count_somebody_else_changed(app, main, pc, pages):  # noqa: F811
    page = pages(ProductionPage, pc, Actions())
    main.record_parts(main.jobs[0], [(main.jobs[0].parts[0], "ตัด", 1)])
    pc.busy_editing = lambda: True  # a cell is open: nothing is drawn again
    pc.link.feed()
    cell = page.parts.item(0, STEP_COL0)
    page.parts.blockSignals(True)
    cell.setText("3.5")
    page.parts.blockSignals(False)
    e = quiet(app, page._cell_edited, cell)
    assert e.clashes and main.jobs[0].parts[0].done["ตัด"] == 4
    assert page.parts.item(0, STEP_COL0).text() == "4"


# ---- แบบกระบะ, Express, สต็อก ----------------------------------------------------------------------------------------------
def test_the_chosen_model_stays_the_chosen_one(app, main, pc, pages, yes):  # noqa: F811
    from partlist_studio.core.company_files import ModelBOM

    pc.set_models([ModelBOM("M2", "แบบ 2", [], "f"), ModelBOM("M2b", "แบบ 2b", [], "f")])
    page = pages(ModelsPage, pc, Actions())
    page.list.setCurrentRow(1)
    assert page._model().name == "M2"
    main.models = main.models[1:]  # the one above goes on the main PC
    main.save_library()
    pc.link.feed()
    app.processEvents()
    assert page._model().name == "M2"
    page._remove()
    assert [m.name for m in main.models] == ["M2b"]
    equal(main, pc)


def test_the_code_table_is_edited_by_its_rows(app, main, pc, pages):  # noqa: F811
    from partlist_studio.core.xref import XrefEntry

    page = pages(ExpressPage, pc, Actions(), None, None)
    page.add_xref()
    page.xref_table.item(1, 0).setText("T-002")
    page.xref_table.item(1, 1).setText("01-0002")
    assert [(e.code_a, e.code_b) for e in main.xref.entries] == [("T-001", "01-0001"), ("T-002", "01-0002")]
    main.xref.entries.insert(0, XrefEntry("T-003", "01-0003"))  # another row in front, on the main PC
    main.save_library()
    pc.busy_editing = lambda: True
    pc.link.feed()  # this table still shows two rows
    page.xref_table.item(1, 2).setText("เสา")
    assert [(e.code_a, e.name) for e in main.xref.entries] == [("T-003", ""), ("T-001", "ฝา"), ("T-002", "เสา")]
    pc.busy_editing = lambda: False
    app.processEvents()
    page._show_xref()
    row = [e.code_a for e in pc.xref.entries].index("T-001")
    page.xref_table.selectRow(row)
    page.remove_xref()
    assert sorted(e.code_a for e in main.xref.entries) == ["T-002", "T-003"]
    assert all("uid" not in e for e in main.xref.to_dict()["entries"])
    offline(pc)
    cell = page.xref_table.item(0, 2)
    page.xref_table.blockSignals(True)
    cell.setText("ไม่ได้บันทึก")
    page.xref_table.blockSignals(False)
    quiet(app, page._xref_edited, cell)
    assert "ไม่ได้บันทึก" not in [page.xref_table.item(r, 2).text() for r in range(page.xref_table.rowCount())]


def test_the_outbox_and_the_settings_all_share(app, main, pc, pages, yes, monkeypatch, tmp_path):  # noqa: F811
    from partlist_studio.core import express_out

    page, other = pages(ExpressPage, pc, Actions(), None, None), pages(ExpressPage, main, Actions(), None, None)
    page.warehouse.setText("W9")
    page.warehouse.editingFinished.emit()
    page.outbox_minmax.setChecked(False)
    app.processEvents()
    assert main.settings.get("express/warehouse") == "W9" == other.warehouse.text() and not other.outbox_minmax.isChecked()
    docs = []
    for _ in range(2):
        d = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
        main.post_doc(d)
        docs.append(d)
    pc.link.feed()
    app.processEvents()
    last = len(page.OUTBOX_COLS) - 1
    row = next(r for r in range(page.outbox_table.rowCount()) if page.outbox_table.item(r, 0).data(Qt.UserRole) == docs[0].doc_no)
    page.outbox_table.item(row, last).setText("OU0000001")
    assert docs[0].express_no == "OU0000001"
    monkeypatch.setattr("partlist_studio.ui.pages.express.QFileDialog.getOpenFileName", lambda *a, **k: (str(tmp_path / "x.xlsx"), ""))
    monkeypatch.setattr(express_out, "read_express_numbers", lambda _p: {docs[1].doc_no: "OU0000002"})
    page.import_express_numbers()
    assert docs[1].express_no == "OU0000002" and docs[1].express_no_by == main.who()
    pc.cancel_doc(pc.ledger.find(docs[0].doc_no), "ทดสอบ")
    app.processEvents()
    page.refresh_outbox()
    assert docs[0].void_in_express
    row = next(r for r in range(page.outbox_table.rowCount()) if page.outbox_table.item(r, 0).data(Qt.UserRole) == docs[0].doc_no)
    page.outbox_table.selectRow(row)
    page.void_done()
    assert not docs[0].void_in_express and main.audit.records()[-1]["action"] == "doc.void_in_express_done"
    equal(main, pc)


def test_the_stock_table_keeps_its_place(app, main, pc, pages):  # noqa: F811
    from partlist_studio.core.stock import STOCK_KEYS

    page = pages(StockPage, pc, Actions())
    heard, resets = [], []
    pc.stock_changed.connect(lambda: heard.append(1))
    page.stock_model.modelReset.connect(lambda: resets.append(1))
    at = [i.code for i in pc.stock.items].index("T-002")
    col = STOCK_KEYS.index("min_qty")
    page.stock_model.setData(page.stock_model.index(at, col), 7)
    app.processEvents()
    assert item(main, "T-002").min_qty == 7 and heard and not resets
    # the source is read again on the main PC while a cell is open here
    main.add_stock_source(SRC, StockList(items=[StockItem(code="T-002", name="เสา", on_hand=50)]))
    pc.busy_editing = lambda: True
    old = page.stock_model.stock.items[at]
    pc.link.feed()
    if not any(i is old for i in pc.stock.items):
        old.min_qty = 9  # what the cell does with the item it shows
        quiet(app, page._stock_edited, page.stock_model.index(at, col), page.stock_model.index(at, col))
    app.processEvents()
    assert item(main, "T-002").on_hand == 50 and item(main, "T-002").min_qty != 9
    pc.busy_editing = lambda: False
    pc.drop_held()  # the cell is closed: what the main PC took out leaves the list here
    app.processEvents()
    page._add_item()
    page._stock_replaced()
    rows = page.stock_model.rowCount()
    assert rows == len(main.stock.items)
    page.nearest.setChecked(not page.nearest.isChecked())
    assert main.settings.get("match/nearest") == ("1" if page.nearest.isChecked() else "0")
    equal(main, pc)


def test_counting_and_the_windows_of_one_item(app, main, pc):  # noqa: F811
    service = pc.mobile
    dlg = MoveDialog(pc, service, next(i for i in pc.stock.items if i.code == "T-001"), OUT)
    dlg.qty.setValue(4)
    main.post_doc(main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 8)]))  # somebody took 8 of the 10 a moment ago
    n = len(main.ledger.docs)
    dlg.save(True)
    assert dlg.result() != QDialog.Accepted and dlg.problem.text() and len(main.ledger.docs) == n == len(pc.ledger.docs)
    assert item(main, "T-001").on_hand == 2
    dlg.deleteLater()
    one = CountOne(pc, service, next(i for i in pc.stock.items if i.code == "T-001"))
    one.qty.setValue(5)
    main.post_doc(main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)]))
    one.save()
    assert one.result() != QDialog.Accepted and one.problem.text() and item(main, "T-001").on_hand == 1
    one.save()  # looked again: now it counts
    assert one.result() == QDialog.Accepted and item(main, "T-001").on_hand == 5
    one.deleteLater()
    text = save_counts(pc, service, [(next(i for i in pc.stock.items if i.code == "T-002"), 9, item(pc, "T-002").on_hand)])
    assert "1" in text and item(main, "T-002").on_hand == 9
    pc.link.feed()
    equal(main, pc)


def test_requests_and_min_max(app, main, pc, pages):  # noqa: F811
    dlg = RequestDialog(pc, [RequestLine("T-001", "ฝา", 3)], {})
    offline(pc)
    quiet(app, dlg.save)
    assert not dlg.made and dlg.lines()
    pc.link.online = True
    dlg.save()
    assert [r.no for r in main.requests.requests][-1] == dlg.made[0].no and len(main.requests.requests) == 2
    dlg.deleteLater()
    tab = pages(ReplenishTab, pc, Actions())
    main_tab = pages(ReplenishTab, main, Actions())
    before = main.settings.get("stock/replenish")
    tab.run()
    assert main.settings.get("stock/replenish") == before, "looking changes no setting of the others"
    tab.lead.setValue(tab.lead.value() + 5)
    tab.run()
    app.processEvents()
    assert main.settings.replenish.lead_days == tab.lead.value() == main_tab.lead.value()
    tab.lines[0].item.min_qty += 1  # not what was worked out with
    quiet(app, tab.apply)
    tab.apply()
    equal(main, pc)
    offline(pc)
    tab.lead.setValue(tab.lead.value() + 1)
    tab.run()  # tried with another value: only told
    assert tab.lines and main.settings.replenish.lead_days == tab.lead.value() - 1


# ---- ตัดเลเซอร์, Part List ----------------------------------------------------------------------------------------------------
def test_the_laser_page(app, main, pc, pages, yes, monkeypatch):  # noqa: F811
    from partlist_studio.core import laser
    from partlist_studio.ui.pages import nesting as mod

    for s in (main,):
        f = s.flats.flats["T001"]
        f.material, f.thickness = "SS400", 3.0
        f.outline = [[(0.0, 0.0), (300.0, 0.0), (300.0, 200.0), (0.0, 200.0), (0.0, 0.0)]]
        s.cut_queue.programs = []
        s.save_laser()
    pc.link.feed()
    page = pages(NestingPage, pc, Actions())
    page.source.setCurrentIndex(page.source.findData(mod.SRC_JOBS))
    page.run()
    assert page.groups, page.actions.errors
    other = pages(NestingPage, main, Actions())
    other.source.setCurrentIndex(other.source.findData(mod.SRC_JOBS))
    other.run()
    other.make_programs()  # the main PC was faster
    pc.link.feed()
    e = quiet(app, page.make_programs)
    assert "คำนวณแผนตัด" in e.text and len(main.cut_queue.programs) == len(pc.cut_queue.programs)
    main.cut_queue.programs = []
    main.save_laser()
    pc.link.feed()
    app.processEvents()
    page.run()
    page.make_programs()
    (prog, *_more) = main.cut_queue.programs
    assert prog.no.startswith("LC") and not page.groups
    page.programs.selectRow(0)
    page.start_cut()
    assert prog.status == laser.ST_CUTTING

    class Cut:
        def __init__(self, *_a):
            self.sheets = SimpleNamespace(value=lambda: 1)
            self.operator = SimpleNamespace(text=lambda: "ช่าง")
            self.remnant = SimpleNamespace(text=lambda: "")

        def exec(self):
            return True

        def deleteLater(self):  # noqa: N802
            pass

    monkeypatch.setattr(mod, "CutDialog", Cut)
    done, docs = main.jobs[0].parts[0].done_at("ตัด"), len(main.ledger.docs)
    page.programs.selectRow(0)
    page.record_cut()
    assert prog.cut_sheets == 1 and main.jobs[0].parts[0].done_at("ตัด") > done and len(main.ledger.docs) == docs + 1
    equal(main, pc)
    offline(pc)
    page.gap.setValue(page.gap.value() + 1)
    page.source.setCurrentIndex(page.source.findData(mod.SRC_PARTLIST))
    pc.partlist.parts = [Part(part_no="X", name="ทดลอง", qty=1, material="SS400", spec="t3", thickness=3)]
    page.run()  # a trial: works, only told that the setting is not saved
    assert not pc.shelf.diff()


def test_a_part_list_goes_on_without_the_main_pc(app, main, pc, pages):  # noqa: F811
    part = Part(part_no="T-001", name="ฝา", qty=1, material="SUS304")
    pc.partlist.parts = [part]
    page = pages(PartListPage, pc, Actions())
    said = []
    pc.message.connect(said.append)
    offline(pc)
    page.materials_changed([part])
    assert pc.dirty and "⚠" in said[-1] and main.flats.get("T-001").material != "SUS304"
    page._sync_flat_material(0)
    pc.link.online = True
    page.materials_changed([part])
    assert main.flats.get("T-001").material == "SUS304"


# ---- Express of the main PC ----------------------------------------------------------------------------------------------
def test_what_express_said_goes_to_another_pc_and_back():
    import json

    po = PoData("D:/x", "บริษัทสมมติ", datetime(2026, 1, 2, 3, 4, 5), (("POPR.DBF", 5, 6), ("POPRIT.DBF", 7, 8)),
                [ExpressPO("PO1", date(2026, 1, 1), "V1", "ร้าน", "PR1", None, date(2026, 1, 2), "N", [ExpressLine("T-001", "ฝา", "ชิ้น", 5, 2, 1.5)])],
                {"V1": Usual(3, 9, 6)}, Usual(4, 8, 20), {"T001": Bought(date(2026, 1, 1), "V1", "ร้าน", 1.5)}, {"T001": {"2026-01-01": 3.0}})
    back = PoData.from_dict(json.loads(json.dumps(po.to_dict())))
    assert back.folder == "" and "D:/x" not in json.dumps(po.to_dict())
    back.folder = po.folder
    assert back == po and back.usual_of("V1").most == 9
    moves = MoveData("D:/x", datetime(2026, 1, 2, 3, 4, 5), (("STLOC.DBF", 1, 2),), 24312,
                     {"T001": ItemMoves("T-001", "ฝา", "ชิ้น", date(2026, 1, 1), 5, True, {"01": 5})})
    back = MoveData.from_dict(json.loads(json.dumps(moves.to_dict())))
    back.folder = moves.folder
    assert back == moves
    assert PoData.from_dict(json.loads(json.dumps(PoData().to_dict()))).orders == []


def test_the_orders_of_a_joined_pc_come_from_the_main_one(app, main, pc, monkeypatch):  # noqa: F811
    from partlist_studio.ui import orders_feed

    read = []
    monkeypatch.setattr(orders_feed, "run_quiet", lambda *a: read.append(a))
    feed = OrdersFeed(pc)
    pc.settings.set("express/data_folder", "/nowhere")
    pc.po_data = PoData("", "บริษัทสมมติ")
    feed.refresh(True)
    assert not read and pc.po_data is not None and feed.ready and not feed.can_read and "เครื่องหลัก" in feed.status()
    pc.po_data = None
    assert "เครื่องหลัก" in feed.status()
    own = OrdersFeed(main)
    own.refresh(True)
    assert len(read) == 1  # the main one reads
    feed.deleteLater()
    own.deleteLater()


# ---- the keying bot ------------------------------------------------------------------------------------------------------
def test_one_pc_types_into_express_and_no_document_twice(app, main, pc):  # noqa: F811
    docs = []
    for _ in range(2):
        d = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
        main.post_doc(d)
        docs.append(d)
    pc.link.feed()
    here, there = [pc.ledger.find(d.doc_no) for d in docs], Keying(main)
    k = Keying(pc)
    k.claim(here)
    assert "PC-2" in quiet(app, there.claim, docs).text
    assert k.renew() == ""
    k.mark(here[0], "keyed")
    assert docs[0].keyed_at and here[0].keyed_at == docs[0].keyed_at
    k.number(here[0], "OU1")
    assert docs[0].express_no == "OU1"
    # the connection goes: noted here, and sent when it is back
    offline(pc)
    quiet(app, k.mark, here[1], "keyed")
    quiet(app, k.number, here[1], "OU2")
    assert k.renew() and [x[1] for x in k.unsent] == ["keyed", "number"] and "OU2" in k.left_text() and not docs[1].keyed_at
    pc.link.online = True
    assert k.send_again() and docs[1].keyed_at and docs[1].express_no == "OU2"
    k.release()
    e = quiet(app, there.claim, docs)
    assert "คีย์เข้า Express แล้ว" in e.text
    there.claim(docs, again=True)
    e = quiet(app, k.claim, here, True)
    assert "เครื่องหลัก" in e.text
    there.release()
    # cancelled on another PC while it was typed: it must go in Express too
    d = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    main.post_doc(d)
    there.claim([d])
    main.cancel_doc(d, "ทดสอบ")
    there.mark(d, "keyed")
    assert d.void_in_express
    there.release()
    pc.link.feed()
    equal(main, pc)


def test_the_bot_window_says_no_and_stops_before_the_next(app, main, pc, monkeypatch):  # noqa: F811
    d = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    main.post_doc(d)
    pc.link.feed()
    here = pc.ledger.find(d.doc_no)
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[3 if len(a) > 3 else -1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
    dlg = ExpressBotDialog(pc, [here], None, output_factory=lambda: SimpleNamespace())
    other = Keying(main)
    other.claim([d])
    dlg.start()
    assert said and "กำลังคีย์" in said[0] and dlg.worker is None and not dlg._renew.isActive()
    other.release()
    monkeypatch.setattr(dlg, "_tick", lambda: None)
    dlg.start()
    assert dlg.worker is not None and dlg._renew.isActive() and main.mobile.bot.owner == "PC-2"
    answers = []
    monkeypatch.setattr(dlg.worker, "answer", answers.append)
    monkeypatch.setattr(dlg, "ask_saved", lambda _l: "saved")
    offline(pc)
    dlg._stop_reached(here.doc_no)
    assert answers == [False] and dlg.keying.unsent  # it stops, and the note waits
    pc.link.online = True
    dlg._finished([here.doc_no], "")
    assert d.keyed_at and not dlg.keying.unsent and not main.mobile.bot.taken and dlg.worker is None
    dlg.deleteLater()


# ---- the helpers, and a PC alone -----------------------------------------------------------------------------------------
def test_the_helpers(app, tmp_path):  # noqa: F811
    a, b = [1], [1]
    assert without([a, b], a)[0] is b
    said = []
    state = SimpleNamespace(role="main", notify=said.append)

    def no():
        raise NotSaved("ไม่ได้")

    assert not beside(state, no) and "ไม่ได้" in said[0] and beside(state, lambda: None)
    box, saved = [5], []
    boxes = SharedBoxes(state, [(lambda: box[0], lambda v: box.__setitem__(0, v))])
    boxes.save(lambda: saved.append(1))
    assert not saved  # nothing was changed here
    box[0] = 6
    boxes.save(no)
    boxes.save(lambda: saved.append(1))
    assert not saved  # the same trial value is not sent again and again
    boxes.load([9])
    assert box == [6]  # it stays
    box[0] = 7
    boxes.save(lambda: saved.append(1))
    boxes.load([9])
    assert saved == [1] and box == [9]


def test_a_pc_alone_works_as_before(app, tmp_path, pages, yes, monkeypatch):  # noqa: F811
    from test_shelf import fill

    s = state_mod.AppState(data_dir=tmp_path / "alone")
    phones(s)
    fill(s)
    s.save_library()
    page = pages(MovementsPage, s, Actions(), None)
    doc = page.new_doc("PD", [DocLine("T-001", "ฝา", 2)], job=JOB, remark="จ่ายชิ้นส่วน")
    page.post_doc()
    assert doc.status == ST_POSTED and s.jobs[0].parts[0].issued == 2
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("ทดสอบ", True))
    page.cancel_doc()
    assert s.jobs[0].parts[0].issued == 0 and item(s, "T-001").on_hand == 10
    x = pages(ExpressPage, s, Actions(), None, None)
    x.add_xref()
    x.xref_table.item(1, 0).setText("T-002")
    x.xref_table.item(1, 1).setText("01-0002")
    assert [(e.code_a, e.code_b) for e in s.xref.entries] == [("T-001", "01-0001"), ("T-002", "01-0002")]
    k = Keying(s)
    d = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    s.post_doc(d)
    k.claim([d])
    k.mark(d, "partial")
    k.mark(d, "keyed")
    k.release()
    assert d.keyed_at and not d.key_partial
    again = state_mod.AppState(data_dir=tmp_path / "alone")
    assert again.ledger.find(d.doc_no).keyed_at == d.keyed_at and s.shelf is None
    assert (tmp_path / "alone" / "library.json").read_text(encoding="utf-8").count('"uid"') == 0


# ---- what is typed is meant for what was on the screen ----------------------------------------------------------------------
@pytest.mark.parametrize("where", ["joined", "main"])
def test_a_balance_typed_over_one_that_moved(app, main, pc, pages, where):  # noqa: F811
    """The cell shows 10, a document takes 3 out on the other PC, 11 is typed: 11 was meant for 10."""
    from partlist_studio.core.stock import STOCK_KEYS

    here, there = (pc, main) if where == "joined" else (main, pc)
    page = pages(StockPage, here, Actions())
    page.show()
    at, col = [i.code for i in here.stock.items].index("T-001"), STOCK_KEYS.index("on_hand")
    index = page.stock_proxy.mapFromSource(page.stock_model.index(at, col))
    page.stock_view.setCurrentIndex(index)
    page.stock_view.edit(index)
    editor = next(w for w in page.stock_view.viewport().findChildren(QWidget) if w.metaObject().userProperty().isValid() and w.isVisible())
    there.post_job_doc(there.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 3)]))
    pc.link.feed()
    said = []
    page.stock_model.stale.connect(said.append)
    page.stock_model.stale.disconnect(page._stock_moved)
    editor.setProperty(editor.metaObject().userProperty().name(), 11.0)
    page.stock_view.commitData(editor)
    app.processEvents()
    assert item(main, "T-001").on_hand == item(pc, "T-001").on_hand == 7
    assert [(c.yours, c.now) for c in said] == [(11, 7)]
    quiet(app, page._stock_moved, said[0])
    page.stock_view.closeEditor(editor, page.stock_view.itemDelegate().EndEditHint.NoHint)
    app.processEvents()
    # opened again it shows 7: what is typed now is meant for that
    page.stock_model.opened(page.stock_model.index(at, col))
    assert page.stock_model.setData(page.stock_model.index(at, col), 11)
    pc.link.feed()
    assert item(main, "T-001").on_hand == item(pc, "T-001").on_hand == 11


def test_a_place_typed_over_one_that_moved(app, main, pc, pages):  # noqa: F811
    from partlist_studio.ui.pages.parts_ready import COL_LOCATION, PartsReadyTab

    page = pages(PartsReadyTab, pc, Actions())
    page.refresh()
    row = [r.code for r in page.shown].index("T-001")
    main.catalog.set_location("T-001", "P-NEW-01")
    main.save_catalog()
    pc.busy_editing = lambda: True
    pc.link.feed()
    cell = page.table.item(row, COL_LOCATION)
    page.table.blockSignals(True)
    cell.setText("P-OLD-09")
    page.table.blockSignals(False)
    e = quiet(app, page._edited, cell)
    assert e.clashes[0].now == "P-NEW-01" == main.catalog.location_of("T-001") == pc.catalog.location_of("T-001")


def test_a_draft_somebody_changed_is_not_saved_unseen(app, main, pc, pages, yes, monkeypatch):  # noqa: F811
    doc = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    main.save_library()
    pc.link.feed()
    here = pc.ledger.find(doc.doc_no)
    doc.lines[0].qty = 8  # on the main PC, and the news is still on its way
    main.save_library()
    e = quiet(app, pc.post_job_doc, here)
    assert doc.status == ST_DRAFT and item(main, "T-001").on_hand == 10 and doc.doc_no in e.text
    assert here.lines[0].qty == 8 and pc.post_job_doc(here) == []  # it is on the screen now
    assert item(main, "T-001").on_hand == 2
    # the news came, but the page still shows the lines from before; and while the question is asked
    doc = main.ledger.new_doc("OU", [DocLine("T-002", "เสา", 1)])
    main.save_library()
    pc.link.feed()
    page = pages(MovementsPage, pc, Actions(), None)
    page.open_doc(doc.doc_no)
    before = item(main, "T-002").on_hand
    pc.busy_editing = lambda: True
    pc.emit_sections = lambda *_a: None  # nobody draws the page again yet
    doc.lines[0].qty = 2
    main.save_library()
    pc.link.feed()
    quiet(app, page.post_doc)
    assert doc.status == ST_DRAFT and page.lines.item(0, 3).text() == "2"

    def asked(*_a, **_k):
        doc.lines[0].qty = 3
        main.save_library()
        pc.link.feed()
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", asked)
    quiet(app, page.post_doc)
    assert doc.status == ST_DRAFT and item(main, "T-002").on_hand == before


def test_an_express_number_over_another_one(app, main, pc, pages):  # noqa: F811
    doc = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    main.post_job_doc(doc)
    pc.link.feed()
    page = pages(MovementsPage, pc, Actions(), None)
    page.open_doc(doc.doc_no)
    here = pc.ledger.find(doc.doc_no)
    main.set_express_no(doc, "OU0000001")
    main.save_library()
    quiet(app, pc.set_express_no, here, "OU0000002")  # the news is not here yet
    assert doc.express_no == "OU0000001" == here.express_no
    main.set_express_no(doc, "OU0000003")
    main.save_library()
    page._load_header(here)
    page.express_no.setText("OU0000004")
    page.express_no.setModified(True)
    main.set_express_no(doc, "OU0000005")
    main.save_library()
    pc.link.feed()  # it is here, but the box is being typed in
    app.processEvents()
    page.express_no.setText("OU0000004")
    page.express_no.setModified(True)
    quiet(app, page._save_header)
    assert doc.express_no == "OU0000005" == page.express_no.text()
    assert pc.set_express_no(here, "OU0000004") and doc.express_no == "OU0000004"
    equal(main, pc)


def test_pieces_typed_over_a_number_that_moved(app, main, pc, pages):  # noqa: F811
    page = pages(ProductionPage, pc, Actions())
    part = main.jobs[0].parts[0]
    main.record_parts(main.jobs[0], [(part, "พับ", 1)])  # the news is still on its way: the cell shows 0
    cell = page.parts.item(0, STEP_COL0 + 1)
    page.parts.blockSignals(True)
    cell.setText("2")
    page.parts.blockSignals(False)
    quiet(app, page._cell_edited, cell)
    assert part.done["พับ"] == 1
    page.advance  # noqa: B018 - the buttons that add pieces go on counting what is waiting now
    assert pc.record_parts(pc.jobs[0], [(pc.jobs[0].parts[0], "พับ", 1)]) == [1] and part.done["พับ"] == 2


# ---- the store map -----------------------------------------------------------------------------------------------------------
def _rack(code, **kw):
    from partlist_studio.core.store_map import Rack

    return Rack(code, **kw)


def _map(s):
    return {r.code: r.name for r in s.mobile.data.store_map.racks}


def test_two_people_on_the_store_map(app, main, pc, pages, yes, monkeypatch):  # noqa: F811
    from partlist_studio.ui.pages.mobile import MobilePage
    from partlist_studio.ui.pc_link import RemoteService

    page = MobilePage.__new__(MobilePage)
    QWidget.__init__(page)
    page.hub = SimpleNamespace(service=RemoteService(pc, pc.data_dir() / "mobile"))
    page.hub.service.data = pc.mobile.data
    page.state, page.map_view, page.refresh = pc, SimpleNamespace(set_racks=lambda _r: None), lambda: page._fill_racks()
    from partlist_studio.ui.widgets import table

    page.racks = table(["x"] * 9, [50] * 9, editable=True)
    main.mobile.set_racks([_rack("A", name="ก"), _rack("B", name="ข"), _rack("C", name="ค")])
    pc.link.feed()
    page._fill_racks()
    page.racks.itemChanged.connect(page._rack_edited)

    def type_in(r, c, text):
        page.racks.blockSignals(True)
        page.racks.item(r, c).setText(text)
        page.racks.blockSignals(False)
        return page.racks.item(r, c)

    # a rack added, another changed on the main PC while B is typed in here
    main.mobile.set_racks([_rack("A", name="ก ใหม่"), _rack("B", name="ข"), _rack("C", name="ค"), _rack("NEW")])
    page._rack_edited(type_in(1, 1, "ข ใหม่"))
    assert _map(main) == {"A": "ก ใหม่", "B": "ข ใหม่", "C": "ค", "NEW": ""}
    pc.link.feed()
    page._fill_racks()
    # the same rack
    main.mobile.set_racks([_rack(c, name="หลัก" if c == "C" else n) for c, n in _map(main).items()])
    e = quiet(app, page._rack_edited, type_in(2, 1, "ร่วม"))
    assert "C" in e.text and _map(main)["C"] == "หลัก"
    pc.link.feed()
    page._fill_racks()
    # taken off, added
    main.mobile.set_racks([*main.mobile.data.store_map.racks, _rack("LATE")])
    page.racks.selectRow(0)
    page.remove_racks()
    assert set(_map(main)) == {"B", "C", "NEW", "LATE"}
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("z-1", True))
    main.mobile.set_racks([*main.mobile.data.store_map.racks, _rack("LATER")])
    page.add_rack()
    assert set(_map(main)) == {"B", "C", "NEW", "LATE", "LATER", "Z-1"}
    pc.link.feed()
    equal(main, pc)
    page.deleteLater()


# ---- second check ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["main", "joined"])
@pytest.mark.parametrize("box", ["customer", "status", "due", "sets"])
def test_the_head_of_a_job_that_moved_while_somebody_typed(app, main, pc, pages, who, box):  # noqa: F811
    """The page is not drawn again while somebody types: what it still shows must not be written over the work of others."""
    here, there = (main, pc) if who == "main" else (pc, main)
    here.jobs[0].status, here.jobs[0].due = "เปิดงาน", "2026-02-01"
    here.save_jobs()
    pc.link.feed()
    app.processEvents()
    page = pages(ProductionPage, here, Actions())
    page.refresh = lambda: None  # held back
    here.jobs_changed.disconnect()
    page.customer.setText("ลูกค้าใหม่" if box == "customer" else page.customer.text())
    there.record_parts(there.jobs[0], [(there.jobs[0].parts[0], "ตัด", 1)])
    there.jobs[0].status, there.jobs[0].due = "กำลังผลิต", "2026-03-01"
    there.jobs[0].set_sets(9)
    there.save_jobs()
    pc.link.feed()
    if box == "customer":  # somewhere else in the head: both stay
        page.customer.editingFinished.emit()
        assert main.jobs[0].customer == "ลูกค้าใหม่"
    else:
        with pytest.raises(NotSaved) as e:
            if box == "sets":
                page._sets_edited(7)
            else:
                page.status.blockSignals(True), page.due.blockSignals(True)
                page.status.setCurrentText(JOB_STATUSES[-1]) if box == "status" else page.due.setDate(date(2026, 4, 1))
                page._info_edited()
        assert e.value.clashes[0].field == box
    j = main.jobs[0]
    assert (j.status, j.due, j.sets) == ("กำลังผลิต", "2026-03-01", 9)


def _book(path, *sheets):
    import io

    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as Picture
    from PIL import Image

    book = Workbook()
    book.remove(book.active)
    for n, name in enumerate(sheets):
        data = io.BytesIO()
        Image.new("RGB", (40, 30), (200, 80 * n, 10)).save(data, "PNG")
        data.seek(0)
        ws = book.create_sheet(name)
        ws.append(["ลำดับ", "รหัส", "รายการ", "ขนาด", "จำนวนที่ใช้", "หน่วย", "รูป"])
        ws.append([1, "X-1", "ฝาหน้า", "", 2, "ชิ้น", ""])
        ws.add_image(Picture(data), "G2")
    book.save(path)
    return path


def test_names_easily_typed_in_excel_are_no_question_of_rights(app, main, pc, pages, tmp_path, monkeypatch):  # noqa: F811
    from partlist_studio.core.shelf import DATA, picture_name
    from partlist_studio.ui.pages import models as mod

    monkeypatch.setattr(mod, "run_async", lambda fn, done, _fail, *a: done(fn(*a)))
    page = pages(ModelsPage, pc, Actions())
    page._look_for = lambda *a: None
    page.import_workbook(str(_book(tmp_path / "แบบ .xlsx", "T4H ", "T4H.", "No.", "CON", "ธรรมดา")))
    images = {m.name: m.rows[0].image for m in main.models if m.name.strip() in ("T4H", "T4H.", "No.", "CON", "ธรรมดา")}
    assert len(images) == 5 and len(set(images.values())) == 5  # every sheet its own picture
    for image in images.values():
        name = image[len(DATA):] if image.startswith(DATA) else str(main.data_dir().__class__(image).relative_to(main.data_dir()).as_posix())
        assert picture_name(name), image


def test_a_drawing_nothing_can_show_is_left_out(tmp_path, monkeypatch):
    from pathlib import Path

    from partlist_studio.core import company_files

    def keep(data, dest, _px):
        dest = Path(dest).with_suffix(".emf")
        dest.write_bytes(data)
        return dest

    monkeypatch.setattr(company_files, "_save_picture", keep)
    book = company_files.read_company_workbook(_book(tmp_path / "a.xlsx", "T4H"), tmp_path / "images")
    assert book.models[0].rows[0].image == "" and not list((tmp_path / "images").rglob("*.emf"))


def test_the_pictures_of_a_part_list_from_somewhere_else(app, main, pc, tmp_path):  # noqa: F811
    """Saved as a model on a joined PC: a picture that is here goes along, one that is not is left out."""
    from pathlib import Path

    from partlist_studio.core.company_files import ModelBOM, ModelRow

    folder = "แบบ_" if os.name == "nt" else "แบบ "  # Windows makes no folder with a space at the end
    old = pc.base_dir() / "images" / folder / "row1.png"  # of the data this PC had before it was joined
    old.parent.mkdir(parents=True)
    old.write_bytes(b"one")
    far = tmp_path / "row1.png"
    far.write_bytes(b"two")
    rows = [ModelRow(item_no="1", name="ก", image=str(old)), ModelRow(item_no="2", name="ข", image=str(far)),
            ModelRow(item_no="3", name="ค", image="Z:/gone/row1.png"), ModelRow(item_no="4", name="ง")]
    pc.models.append(ModelBOM("จากที่อื่น", rows=rows))
    pc.save_library()
    there = next(m for m in main.models if m.name == "จากที่อื่น")
    assert [Path(r.image).parts[-2:] if r.image else "" for r in there.rows] == [("แบบ_", "row1.png"), ("Part List", "row1.png"), "", ""]
    here = next(m for m in pc.models if m.name == "จากที่อื่น")
    assert [Path(r.image).read_bytes() for r in here.rows[:2]] == [b"one", b"two"] and old.is_file()
    equal(main, pc)


def test_every_line_of_a_big_change_is_in_the_log(app, main, pc, monkeypatch):  # noqa: F811
    from partlist_studio.ui.item_dialogs import ask_location

    main.stock_sources["m"] = StockList(source="m", items=[StockItem(f"Q-{i}", f"n{i}") for i in range(250)])
    main.active_sources.append("m")
    main.rebuild_stock()
    main.save_library()
    pc.link.feed()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("P-POST-01", True))
    ask_location(pc, pc.mobile, [f"Q-{i}" for i in range(250)], None)
    app.processEvents()
    assert sum(r["action"] == "stock.location" for r in main.audit.records()) == 250
    # lines without any change behind them stay few, and it is said how many were left out
    item(pc, "T-001").min_qty = 77
    lines = [{"action": "stock.params", "type": "item", "id": "T-001"}] * 500
    pc.link.commit(pc.shelf.diff(), lines)
    last = main.audit.records()[-1]
    assert last["action"] == "pc.log_left_out" and last["after"] == {"lines": 299}
