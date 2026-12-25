"""Documents cancelled before the program gave their quantities back to the job: found, shown, and changed only when a person
ticked the row and said yes. All rows are made up."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from partlist_studio.core import access, cancelled_docs  # noqa: E402
from partlist_studio.core.movements import ST_CANCELLED, ST_POSTED, DocLine, StockDoc  # noqa: E402
from partlist_studio.core.production import Job, JobPart  # noqa: E402
from partlist_studio.core.shelf import NotSaved  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402
from partlist_studio.ui import cancelled_dialog, state as state_mod  # noqa: E402
from partlist_studio.ui.cancelled_dialog import AFTER, NOW, OFF, TICK, CancelledDialog  # noqa: E402
from partlist_studio.ui.pages.movements import MovementsPage  # noqa: E402
from partlist_studio.ui.state import AppState  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _own_settings(app):
    app.setOrganizationName("RRS-tests")
    app.setApplicationName("CancelledTests")
    state_mod.Settings().q.clear()
    yield
    state_mod.Settings().q.clear()


def doc(no, qty, code="A-1", status=ST_CANCELLED, job="J-1", kind="PD", posted="2026-01-05T09:00:00", **kw):
    return StockDoc(kind, no, date="2026-01-05", job=job, remark="" if kind == "FR" else "จ่ายชิ้นส่วน",
                    lines=[DocLine(code, code, qty)], status=status, posted_at=posted, **kw)


def job(issued=0.0, received=0.0, no="J-1", **kw):
    return Job(no, created="2026-01-01", parts=[JobPart("1", "A-1", "ฝา", 1, 20, issued=issued, received=received)], **kw)


# ---- finding ------------------------------------------------------------------------------------------------------------
def test_a_number_that_adds_up_is_proposed_and_another_is_only_shown():
    live, gone = doc("PD1", 6, status=ST_POSTED), doc("PD2", 4)
    j = job(issued=10)
    rows = cancelled_docs.find([j], [live, gone])
    assert [(x.sure, x.amount, x.row.now, x.row.after, x.row.field_name) for x in rows] == [(True, 4, 10, 6, "เบิกแล้ว")]
    assert j.parts[0].issued == 10, "finding changes nothing"
    # somebody typed the number, or a document is missing: 9 is neither 10 nor 6
    j.parts[0].issued = 9
    (x,) = cancelled_docs.find([j], [live, gone])
    assert not x.sure and x.amount is None and "ไม่ลงตัว" in x.why and "9" in x.why
    # taken back already, or never counted
    j.parts[0].issued = 6
    assert cancelled_docs.find([j], [live, gone]) == []


def test_received_and_other_documents():
    assert [(x.sure, x.row.field, x.amount) for x in cancelled_docs.find([job(received=5)], [doc("FR1", 5, kind="FR")])] == [(True, "received", 5)]
    assert cancelled_docs.find([job(issued=5)], [doc("PD1", 5, posted="")]) == []  # a draft that was cancelled
    assert cancelled_docs.find([job(issued=5)], [doc("PD1", 5, job="J-9")]) == []  # of no job here
    assert cancelled_docs.find([job(issued=5)], [doc("PD1", 5, code="B-2")]) == []  # the part is not in the job
    assert cancelled_docs.find([job(issued=5)], [doc("AJ1", 5, kind="AJ")]) == []  # not a document of parts
    assert cancelled_docs.find([job(issued=5)], [doc("PD1", 5, marked=[])]) == []  # given back when it was cancelled


@pytest.mark.parametrize("case", ["twice in the job", "two jobs", "two documents", "older than the job"])
def test_doubtful_rows_are_for_a_person(case):
    jobs, docs = [job(issued=5)], [doc("PD1", 5)]
    if case == "twice in the job":
        jobs[0].parts.append(JobPart("2", "A-1", "ฝา", 1, 20))
    elif case == "two jobs":
        jobs.append(job(issued=1))
    elif case == "two documents":
        docs.append(doc("PD1", 1, code="B-2"))
    else:
        jobs[0].created = "2026-02-01"
    rows = cancelled_docs.find(jobs, docs)
    assert rows and not any(x.sure for x in rows) and all(x.why and x.amount is None for x in rows)
    assert cancelled_docs.LOOK in cancelled_docs.summary(rows)


def test_what_a_document_noted_itself_is_certain():
    """A newer document says which part it counted on: also when the job has the code twice."""
    j = job(issued=5)
    j.parts.append(JobPart("2", "A-1", "ฝา", 1, 20, issued=2))
    from partlist_studio.core.production import mark_document

    j2 = job()
    j2.parts.append(JobPart("2", "A-1", "ฝา", 1, 20))
    d = doc("PD1", 3, status=ST_POSTED)
    mark_document(j2, d)
    assert d.marked
    d.status = ST_CANCELLED
    rows = cancelled_docs.find([j2], [d])
    assert rows and all(x.sure for x in rows) and sum(x.amount for x in rows) == 3


def test_two_documents_in_one_number_are_worked_out_one_after_the_other():
    rows = cancelled_docs.find([job(issued=10)], [doc("PD1", 3), doc("PD2", 7)])
    assert [x.sure for x in rows] == [True, True]
    assert cancelled_docs.after_ticks(rows, {0, 1})[1] == 0
    both = cancelled_docs.after_ticks(rows, {0, 1})
    one = cancelled_docs.after_ticks(rows, {1})
    assert set(both) == {0, 1} and one == {1: 10 - rows[1].row.qty}


# ---- the window ---------------------------------------------------------------------------------------------------------
class Actions:
    def __init__(self):
        self.errors = []

    def error(self, title, text):
        self.errors.append((title, text))

    def go(self, *_a):
        pass


@pytest.fixture()
def state(app, tmp_path):
    s = AppState(data_dir=tmp_path / "data")
    s.stock_sources = {"คลัง": StockList(items=[StockItem(code=c, name=n, on_hand=100) for c, n in (("A-1", "ฝา"), ("B-2", "เสา"))])}
    s.active_sources = ["คลัง"]
    s._merge_stock()
    s.jobs = [Job("J-1", parts=[JobPart("1", "A-1", "ฝา", 1, 20), JobPart("2", "B-2", "เสา", 1, 20)])]
    for code, qty, cancel in (("A-1", 6, False), ("A-1", 4, True), ("B-2", 2, True)):
        d = s.ledger.new_doc("PD", [DocLine(code, code, qty)], job="J-1", remark="จ่ายชิ้นส่วน")
        s.post_job_doc(d)
        d.marked = None  # as an older version saved it
        if cancel:
            s.ledger.cancel(d, s.stock)
    s.jobs[0].parts[1].issued = 3  # and this one does not add up
    s.save_library()
    return s


def test_nothing_changes_until_ticked_and_confirmed(app, state, monkeypatch):
    part, before = state.jobs[0].parts[0], [i.on_hand for i in state.stock.items]
    dlg = CancelledDialog(state)
    assert [x.sure for x in dlg.rows] == [True, False] and not dlg.ok.isEnabled()
    cell = lambda r, c: dlg.table.item(r, c)  # noqa: E731
    assert (cell(0, NOW).text(), cell(0, OFF).text(), cell(0, AFTER).text()) == ("10", "4", "–")
    assert cell(1, OFF).text() == cancelled_docs.LOOK and not cell(1, TICK).flags() & Qt.ItemIsUserCheckable
    asked = []
    answer = [QMessageBox.No]
    monkeypatch.setattr(cancelled_dialog.QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answer[0])
    dlg.save()
    assert not asked  # nothing ticked: nothing to ask
    dlg.all_btn.click()
    assert dlg.ticked() == {0} and cell(0, AFTER).text() == "6" and dlg.ok.isEnabled()
    dlg.save()
    assert "10 → 6" in asked[0] and part.issued == 10
    answer[0] = QMessageBox.Yes
    dlg.save()
    assert part.issued == 6 and state.jobs[0].parts[1].issued == 3 and [i.on_hand for i in state.stock.items] == before
    last = [r for r in state.audit.records() if r["action"] == "job.undo_cancelled"]
    assert len(last) == 1 and "J-1" in str(last[0])
    assert [x.sure for x in dlg.rows] == [False] and not dlg.ok.isEnabled()
    again = AppState(data_dir=state.data_dir())
    assert again.jobs[0].parts[0].issued == 6
    dlg.deleteLater()


def test_not_saved_is_said_and_the_list_is_read_again(app, state, monkeypatch):
    dlg = CancelledDialog(state)
    dlg.all_btn.click()
    monkeypatch.setattr(cancelled_dialog.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)

    def moved(rows, actor=None):
        state.jobs[0].parts[0].issued = 6  # another PC did it a moment ago
        raise NotSaved("ยอดในใบงานเพิ่งเปลี่ยน")

    monkeypatch.setattr(state, "undo_cancelled", moved)
    dlg.save()
    assert "เพิ่งเปลี่ยน" in dlg.problem.text() and [x.sure for x in dlg.rows] == [False] and dlg.done_rows == 0
    dlg.deleteLater()


def test_who_may_not_cancel_only_looks(app, state):
    state.set_actor(access.VIEWER)
    dlg = CancelledDialog(state)
    dlg.all_btn.click()
    assert dlg.ticked() and not dlg.ok.isEnabled() and "ดูได้อย่างเดียว" in dlg.info.text()
    dlg.deleteLater()


def test_the_movements_page_shows_the_button_and_the_hint_once(app, state, monkeypatch):
    page = MovementsPage(state, Actions(), None)
    page.resize(1100, 640)
    page.show()
    assert page.found_btn.isVisible() and "(2)" in page.found_btn.text() and page.found_hint.isVisible()
    dlg = page.show_cancelled()
    assert dlg.isVisible() and not page.found_hint.isVisible()
    monkeypatch.setattr(cancelled_dialog.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg.all_btn.click()
    dlg.save()
    dlg.reject()
    assert "(1)" in page.found_btn.text() and not page.found_hint.isVisible()
    state.jobs[0].parts[1].issued = 0
    looked = []
    find = cancelled_docs.find
    monkeypatch.setattr(cancelled_docs, "find", lambda *a: looked.append(1) or find(*a))
    state.save_jobs()
    state.emit_sections(("ledger", "jobs"))  # what one saved document says
    end = time.monotonic() + 5
    while page.found_btn.isVisible() and time.monotonic() < end:
        app.processEvents()
    assert not page.found_btn.isVisible() and len(looked) == 1  # not once for every signal
    page.close()
    page.deleteLater()
    other = MovementsPage(state, Actions(), None)  # the program opened again: the hint was seen
    state.jobs[0].parts[1].issued = 3
    other.show()
    assert other.found_btn.isVisible() and not other.found_hint.isVisible()
    other.close()
    other.deleteLater()


# ---- several saved documents of one job -----------------------------------------------------------------------------------
def saved(j, docs, *new):
    from partlist_studio.core.production import mark_document

    for i, d in enumerate(new):
        d.posted_at = f"2026-01-06T09:0{i}:00"
        docs.append(d)
        mark_document(j, d)


@pytest.mark.parametrize("kind,field", [("PD", "issued"), ("FR", "received")])
def test_cancelling_one_of_two_leaves_what_the_other_accounts_for(kind, field):
    """The same pieces drafted twice and both saved: the second could add nothing, the number was full. When the first is
    cancelled the pieces of the second have still left the stock."""
    from partlist_studio.core.production import unmark_document

    j = job()
    p = j.parts[0]
    p.route, p.done, docs = ["ตัด"], {"ตัด": 20}, []
    a, b, c = (doc(n, q, kind=kind, status=ST_POSTED) for n, q in (("X1", 20), ("X2", 20), ("X3", 5)))
    saved(j, docs, a, b, c)
    assert getattr(p, field) == 20 and not b.marked
    a.status = ST_CANCELLED
    assert unmark_document(j, a, docs) == [] and getattr(p, field) == 20
    b.status = ST_CANCELLED
    (row,) = unmark_document(j, b, docs)
    assert (row.now, row.after) == (20, 5) and getattr(p, field) == 5
    c.status = ST_CANCELLED
    (row,) = unmark_document(j, c, docs)
    assert row.after == 0 and getattr(p, field) == 0 and not any(d.marked for d in docs)


@pytest.mark.parametrize("old,new,number", [(20, 20, 20), (12, 20, 20)])
def test_the_replacement_of_an_older_cancelled_document_keeps_its_pieces(old, new, number):
    """Cancelled by an older version and still counted, then the right one was saved: it could not add all it has."""
    j, docs = job(issued=old), [doc("PD1", old)]
    saved(j, docs, doc("PD2", new, status=ST_POSTED))
    assert j.parts[0].issued == number and sum(m["qty"] for m in docs[1].marked) == number - old
    assert not [x for x in cancelled_docs.find([j], docs) if x.sure]


def test_a_part_of_a_replacement_is_for_a_person():
    j, docs = job(issued=12), [doc("PD1", 12)]
    saved(j, docs, doc("PD2", 14, status=ST_POSTED))  # adds 8, has 14: the right number is 14
    assert not any(x.sure or x.row.after < 14 for x in cancelled_docs.find([j], docs))


def test_cancelling_through_the_program_with_a_document_made_twice(state):
    s = state
    s.ledger.docs.clear()
    p = s.jobs[0].parts[0]
    p.issued = 0
    before = s.stock.items[0].on_hand
    a, b = (s.ledger.new_doc("PD", [DocLine("A-1", "A-1", 20)], job="J-1", remark="จ่ายชิ้นส่วน") for _ in range(2))
    s.post_job_doc(a)
    s.post_job_doc(b)
    s.cancel_doc(a, "ทำซ้ำ")
    again = AppState(data_dir=s.data_dir())
    assert p.issued == again.jobs[0].parts[0].issued == 20 and s.stock.items[0].on_hand == before - 20
    s.cancel_doc(b, "")
    assert p.issued == 0 and s.stock.items[0].on_hand == before


@pytest.mark.parametrize("first", ["OLD", "NEW"])
def test_an_older_document_leaves_the_row_of_a_newer_one(first):
    """The same code in two rows of the job; OLD was saved by a version that noted nothing. Nothing is issued when both are gone."""
    from partlist_studio.core.production import unmark_document

    j, docs = Job("J-1", created="2026-01-01", parts=[JobPart("1", "A-1", "a", 1, 4), JobPart("2", "A-1", "a", 1, 12)]), []
    old, new = doc("OLD", 2, status=ST_POSTED), doc("NEW", 4, status=ST_POSTED)
    saved(j, docs, old, new)
    old.marked = None
    assert [p.issued for p in j.parts] == [4, 2]
    for d in (old, new) if first == "OLD" else (new, old):
        d.status = ST_CANCELLED
        unmark_document(j, d, docs)
        assert sum(p.issued for p in j.parts) == sum(x.lines[0].qty for x in docs if x.status == ST_POSTED)
    assert [p.issued for p in j.parts] == [0, 0]


def test_a_cancelled_document_is_only_compared_with_those_of_its_job(monkeypatch):
    """With thousands of documents the page stood still for a moment at every posting."""
    from partlist_studio.core import production

    jobs = [job(no=f"J-{n}") for n in range(150)]
    docs = [doc(f"X{n}", 1, job=f"J-{n % 150}", status=ST_CANCELLED if n % 12 == 0 else ST_POSTED) for n in range(3000)]
    seen, alive = [], production._alive
    monkeypatch.setattr(production, "_alive", lambda j, some, *a: seen.append(len(some)) or alive(j, some, *a))
    cancelled_docs.find(jobs, docs)
    assert seen and max(seen) == 20
