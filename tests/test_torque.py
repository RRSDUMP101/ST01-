"""แรงขันจริง: typed in the card or the table, judged at once, kept with the vehicle, and given on to other departments."""

import os
import re
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from test_fixings import _hinged

from partlist_studio.core import assembly3d as a3
from partlist_studio.core import fixings, torque_log
from partlist_studio.core import install_manual as im
from partlist_studio.core.install_manual import FAIL, PASS
from partlist_studio.core.job_shelf import JobShelf, new_id


def _job(**more) -> im.InstallJob:
    job = im.InstallJob(job_no="SO6912-001", vin="VIN1", uid=new_id(), **more)
    job.apply_product()
    return job


@pytest.fixture
def tray():
    """The sample tray: 12 bolts M14 10.9 on the mounts of the chassis, 150–200 Nm."""
    job = _job()
    model = a3.build_for_job(job)
    return job, model, [p for p in model.parts if torque_log.has_own(p)]


def _model_with_points() -> a3.AssemblyModel:
    """Four sheets with a bolt M8 8.8 each."""
    model = _hinged()
    assert fixings.find(model, im.InstallJob()) > 0
    for n, p in enumerate(fixings.fixings(model)):
        fixings.change(model, p, kind="โบลต์", size="M8", length=25, grade="8.8", confirmed=False)
    return model


# --------------------------------------------------------------------------- what is asked, and what it got
def test_which_torque_belongs_to_a_part(tray):
    job, model, bolts = tray
    spec = torque_log.spec_of(model, bolts[0], job)
    assert len(bolts) == 12 and (spec.lo, spec.hi, spec.text, spec.size, spec.grade) == (150, 200, "150–200 Nm", "M14", "10.9") and "Ford" in spec.source
    floor = next(p for p in model.parts if p.name.startswith("พื้น") or "พื้น" in p.group)
    assert torque_log.spec_of(model, floor, job) is None  # nothing is tightened there
    model = _model_with_points()
    point = fixings.fixings(model)[0]
    assert (torque_log.spec_of(model, point, job).lo, torque_log.spec_of(model, point, job).hi) == (20, 28)
    fixings.change(model, point, kind="รีเวต", size="Ø4.8", length=12, grade="", confirmed=False)
    assert torque_log.spec_of(model, point, job) is None  # a rivet
    # a step that names a torque, and no bolt of its own in the drawing: one reading for the step
    model = a3.AssemblyModel("ม", [a3.Part3D("a", "แผ่น", "ก", step=1, dims=[9, 9, 9]), a3.Part3D("b", "แผ่น 2", "ก", step=1, dims=[9, 9, 9])], [a3.Step("ยึดแผ่น", torque="M10 เกรด 8.8: 41–55 Nm")])
    spec = torque_log.spec_of(model, model.parts[0], job)
    assert spec.of_step and (spec.lo, spec.hi) == (41, 55) and len(torque_log.rows(job, model)) == 1
    # the range of the step for the bolt it speaks of
    model = a3.AssemblyModel("ม", [a3.Part3D("a", "สกรู M8x20", "ก", step=1, dims=[9, 9, 9]), a3.Part3D("w", "Washer ISO 7090-8-200HV", "ก", step=1, dims=[9, 9, 9])],
                             [a3.Step("ยึด", torque="M8: 20–28 Nm · M12 เกรด 10.9: 95–125 Nm")])
    assert torque_log.spec_of(model, model.parts[0], job).lo == 20 and torque_log.spec_of(model, model.parts[1], job) is None


def test_what_is_typed_is_read_as_a_torque_or_refused():
    read = torque_log.read_number
    assert read("110") == read(" 110 Nm") == read("110.0 N·m") == read("๑๑๐") == 110 and read("110,5") == 110.5 and read("1,050") == 1050 and read("  ") is None
    for bad in ("แน่น", "-5", "0", "nan", "inf", "99999", "11o"):
        with pytest.raises(ValueError):
            read(bad)
    assert [torque_log.judge(v, 95, 125) for v in (95, 125, 94.9, 125.1, None)] == [PASS, PASS, FAIL, FAIL, torque_log.OPEN]
    assert torque_log.judge(50, None, None) == torque_log.NOTED


def test_a_reading_is_kept_changed_and_taken_away(tray, tmp_path):
    job, model, bolts = tray
    assert torque_log.save(job, model, bolts[0], 170, "ช่างเอ") == PASS and torque_log.save(job, model, bolts[1], 90, "ช่างเอ") == FAIL
    assert torque_log.save(job, model, bolts[1], 165, "ช่างบี", note="ขันซ้ำ") == PASS
    assert torque_log.value_of(job, model, bolts[1]) == 165 and torque_log.value_of(job, model, bolts[2]) is None
    entry = torque_log.find(job, torque_log.spec_of(model, bolts[1], job))
    assert entry["before"][0]["value"] == 90 and entry["before"][0]["by"] == "ช่างเอ" and entry["by"] == "ช่างบี" and entry["vin"] == "VIN1"  # the bad one is not forgotten
    job.save(tmp_path / "a.rrsinst")
    back = im.InstallJob.load(tmp_path / "a.rrsinst")
    assert back.torque == job.torque and back.uid == job.uid and torque_log.value_of(back, model, bolts[0]) == 170
    assert torque_log.save(job, model, bolts[0], None) == torque_log.OPEN and torque_log.value_of(job, model, bolts[0]) is None
    table = torque_log.rows(job, model)
    assert torque_log.summary(table) == {"need": 12, "done": 1, "ok": 1, "bad": 0, "left": 11}
    assert [r["where"] for r in table][:2] == ["จุด 1/12 ซ้าย", "จุด 2/12 ขวา"] and len({r["key"] for r in table}) == 12


def test_a_reading_stays_with_its_bolt_when_the_drawing_changes(tray):
    job, model, bolts = tray
    torque_log.save(job, model, bolts[3], 180, "ก")

    def moved(by: float) -> None:
        bolts[3].mesh = [[[x + by, y, z] for x, y, z in f] for f in bolts[3].mesh]

    moved(2.0)  # the new edition: 2 mm off
    assert torque_log.value_of(job, model, bolts[3]) == 180 and torque_log.value_of(job, model, bolts[4]) is None
    moved(300.0)  # somewhere else: not the bolt that was measured, and nothing is lost
    table = torque_log.rows(job, model)
    lost = [r for r in table if r["warn"]]
    assert torque_log.value_of(job, model, bolts[3]) is None and len(table) == 13 and lost[0]["value"] == 180 and "ไม่อยู่ในโมเดล" in lost[0]["warn"]
    # another vehicle in the same file: said, not hidden
    job.vin = "VIN2"
    assert "VIN VIN1" in next(r for r in torque_log.rows(job, model) if r["value"] == 180)["warn"]


def test_a_corrected_bolt_is_judged_by_its_own_range():
    job, model = _job(), _model_with_points()
    point = fixings.fixings(model)[0]
    assert torque_log.save(job, model, point, 50, "ก") == FAIL  # M8: 20–28
    fixings.change(model, point, kind="โบลต์", size="M10", length=25, grade="8.8", confirmed=True)
    assert torque_log.refresh(job, model) == 1 and torque_log.refresh(job, model) == 0
    entry = next(iter(job.torque.values()))
    assert (entry["lo"], entry["hi"], entry["size"], entry["value"]) == (41, 55, "M10", 50)
    row = next(r for r in torque_log.rows(job, model) if r["value"] == 50)
    assert row["result"] == PASS and row["warn"] == ""


def test_another_make_of_vehicle_is_not_judged_by_fords_range(tray):
    job, model, bolts = tray
    job.cab, job.vehicle = im.OTHER, "Isuzu NLR"
    spec = torque_log.spec_of(model, bolts[0], job)
    assert spec.lo is None and "อ้างอิง" in spec.text and torque_log.save(job, model, bolts[0], 20) == torque_log.NOTED


def test_a_damaged_job_file_does_not_stop_the_program():
    job = im.InstallJob.from_dict({"torque": {"a": 3, "b": {"value": "x"}, "c": {"value": float("nan")}, "d": {"value": 5, "pos": [1]}, "e": {}}, "uid": None})
    assert set(job.torque) == {"d", "e"}
    model = a3.build_for_job(_job())
    assert torque_log.rows(job, model) and torque_log.rows(job) and im.render_html(job)


# --------------------------------------------------------------------------- given on
def test_the_workbook_for_the_other_departments(tray, tmp_path):
    from openpyxl import load_workbook

    job, model, bolts = tray
    job.customer = "=บริษัท"
    torque_log.save(job, model, bolts[0], 170, "ช่างเอ", note="ประแจเบอร์ 3")
    torque_log.save(job, model, bolts[1], 90, "ช่างเอ")
    other = _job()
    other.job_no, other.vin = "0012", "VIN9"
    torque_log.save(other, model, bolts[5], 160, "ช่างซี")
    assert torque_log.to_xlsx(job, torque_log.rows(job, model), tmp_path / "t.xlsx", [(other, torque_log.rows(other))]) == 3
    book = load_workbook(tmp_path / "t.xlsx")
    assert book.sheetnames == ["บันทึกแรงขัน", "ข้อมูล"]
    form = [[c.value for c in r] for r in book["บันทึกแรงขัน"].iter_rows()]
    head = next(r for r in form if r[0] == "ลำดับ")
    assert tuple(head) == torque_log.COLUMNS and any(r[3] == "=บริษัท" for r in form) and sum(r[9] is not None and r[0] != "ลำดับ" for r in form) == 2
    data = [[c.value for c in r] for r in book["ข้อมูล"].iter_rows()]
    assert tuple(data[0]) == torque_log.FLAT_COLUMNS and len(data) == 4  # one line for a reading, the vehicle in each
    line = dict(zip(data[0], data[1]))
    assert (line["เลขที่งาน / SO"], line["VIN"], line["แรงขันจริง (Nm)"], line["ผล"], line["ผู้วัด"], line["เกณฑ์ (Nm)"]) == ("SO6912-001", "VIN1", 170, PASS, "ช่างเอ", "150–200 Nm")
    assert "ประแจเบอร์ 3" in line["หมายเหตุ"] and data[3][0] == "0012" and book["ข้อมูล"]["B2"].data_type == "s"
    assert torque_log.for_sheet([["0012", "=1+1", "ก", 5]]) == [["'0012", "'=1+1", "ก", 5]]


def test_the_page_the_summary_and_the_sheets_of_the_job(tray):
    job, model, bolts = tray
    torque_log.save(job, model, bolts[0], 170, "ช่าง <เอ>")
    torque_log.save(job, model, bolts[1], 90, "ช่างเอ")
    table = torque_log.rows(job, model)
    page = torque_log.render_html(job, table, "")
    assert "SO6912-001" in page and "&lt;เอ&gt;" in page and "ยังไม่ได้วัด 10 จุด" in page and "170" in page
    text = torque_log.summary_text(job, table)
    assert "วัดแล้ว 2 จุด · ผ่าน 1 · ไม่ผ่าน 1" in text and "✖" in text and "90 Nm" in text
    sheet = im.render_html(job)  # the sheet of the installation has them too
    assert "แรงขันจริงที่วัดได้ 2 จุด" in sheet and "ไม่อยู่ในโมเดล" not in sheet
    assert "แรงขันจริงที่วัดได้" not in im.render_html(_job())


# --------------------------------------------------------------------------- kept without anybody pressing 'save'
def test_the_program_keeps_every_job(tray, tmp_path):
    job, model, bolts = tray
    shelf = JobShelf(tmp_path / "jobs")
    empty = im.InstallJob(uid=new_id())
    assert not shelf.put(empty) and shelf.recent() == [] and shelf.current() == ""
    torque_log.save(job, model, bolts[0], 170)
    assert shelf.put(job, "C:/งาน/a.rrsinst") and not shelf.put(job, "C:/งาน/a.rrsinst")  # nothing new: nothing written
    back, file, product = JobShelf(tmp_path / "jobs").get(shelf.current())
    assert back.torque == job.torque and file == "C:/งาน/a.rrsinst" and product["key"] == "flat_tray"
    assert "SO6912-001" in shelf.recent()[0][1] and "แรงขัน 1 จุด" in shelf.recent()[0][1]
    (tmp_path / "jobs" / "bad.rrsinst").write_text("{", encoding="utf-8")
    assert shelf.get("bad") is None and shelf.get("../../x") is None and len(shelf.recent()) == 1
    # the file a person saved is older than what the program kept: the readings since then come back
    old = im.InstallJob.from_dict({**job.to_dict(), "torque": {}})
    assert torque_log.absorb(old, job) == 1 and old.torque == job.torque and torque_log.absorb(old, job) == 0
    old.torque, old.vin = {}, "VIN2"
    assert torque_log.absorb(old, job) == 0  # that is another vehicle


# --------------------------------------------------------------------------- in the program
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from PySide6.QtCore import QSettings

    QSettings().remove("install/measured_by")
    window = _start(tmp_path)
    yield window
    window.close()
    QSettings().remove("install/measured_by")


def _start(tmp_path):
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    window = MainWindow(AppState(data_dir=tmp_path / "data"))
    window.resize(1500, 800)
    window.go("install")
    window.show()
    window.pages["install"].tabs.setCurrentWidget(window.pages["install"].assembly)
    return window


def _until(done, seconds: float = 10.0) -> bool:
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if done():
            return True
        time.sleep(0.01)
    return False


def _bolts(tab) -> list:
    return [p for p in tab.model.parts if torque_log.has_own(p)]


def test_the_field_in_the_card(window, tmp_path):
    page = window.pages["install"]
    tab, box = page.assembly, page.assembly.popup.torque
    bolts = _bolts(tab)
    tab.show_part_card(next(p for p in tab.model.parts if p.step and torque_log.spec_of(tab.model, p, page.job) is None))
    assert box.isHidden()
    tab.show_part_card(bolts[0])
    assert box.isVisible() and "150–200 Nm" in box.asked.text() and box.value.text() == "" and "ทั้ง 12 จุด" in box.all_like.text() and not box.all_like.isChecked()
    assert window.rect().contains(tab.popup.geometry())
    box.value.setText("แน่นแล้ว")
    box.save()
    assert page.job.torque == {} and "ตัวเลข" in box.state.text()  # said in the box, nothing is written
    box.by.setText("ช่างเอก")
    box.value.setText("172")
    box.save()
    assert torque_log.value_of(page.job, tab.model, bolts[0]) == 172 and "ผ่าน" in box.state.text() and "ช่างเอก" in box.state.text() and "วัดแล้ว 1/12" in box.state.text()
    assert "แรงขัน 1 จุด" in page.status["torque"].text() and not page.status["torque"].isHidden()
    # to the next one like it; the name of the technician stays
    box.next_btn.click()
    first = tab.popup.part_id
    assert first != bolts[0].id and first in {b.id for b in bolts} and box.value.text() == "" and box.by.text() == "ช่างเอก"
    box.value.setText("120")
    tab.popup._save()  # the button of the whole card saves it too
    assert torque_log.value_of(page.job, tab.model, tab.model.part(first)) == 120 and "ไม่ผ่าน 1" in page.status["torque"].text()
    # all at once, when they were tightened with one setting
    tab.show_part_card(bolts[2])
    box.all_like.setChecked(True)
    box.value.setText("175")
    box.save()
    assert {torque_log.value_of(page.job, tab.model, b) for b in bolts} == {175}
    tab.go(bolts[0].step, animate=False)
    assert "วัดแล้ว 12/12" in tab.step_info.text()
    # the program is closed without saving a file, and started again
    window.close()
    again = _start(tmp_path)
    job = again.pages["install"].job
    assert len([e for e in job.torque.values() if e["value"] == 175]) == 12 and job.uid == page.job.uid
    assert again.pages["install"].assembly.measurer() == "ช่างเอก"
    again.close()


def test_the_window_with_all_bolts(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from partlist_studio.ui.torque import T_NOTE, T_RESULT, T_VALUE

    page = window.pages["install"]
    tab = page.assembly
    asked = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **_k: asked.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **_k: asked.append(a[2]) or QMessageBox.Yes)
    d = tab.open_torque()
    assert d.list.rowCount() == 12 and "เลขงานหรือ VIN" in d.total.text()
    assert d.export("xlsx", str(tmp_path / "x.xlsx")) == "" and "ยังไม่มีค่า" in d.say.text()  # nothing to give on yet
    d.by.setText("ช่างเอก")
    d.list.item(0, T_VALUE).setText("abc")
    assert d.list.item(0, T_VALUE).text() == "" and "ตัวเลข" in d.say.text()
    d.list.item(0, T_VALUE).setText("180 Nm")
    assert (d.list.item(0, T_VALUE).text(), d.list.item(0, T_RESULT).text()) == ("180", PASS)
    for r in (3, 4, 5):  # several rows chosen: one value for all of them
        d.list.selectionModel().select(d.list.model().index(r, 0), d.list.selectionModel().SelectionFlag.Select | d.list.selectionModel().SelectionFlag.Rows)
    d.list.item(4, T_VALUE).setText("140")
    assert [d.list.item(r, T_RESULT).text() for r in (3, 4, 5)] == [FAIL] * 3 and len(page.job.torque) == 4
    d.list.item(0, T_NOTE).setText("ประแจ #3")
    assert "ประแจ #3" in d.list.item(0, T_NOTE).text() and torque_log.value_of(page.job, tab.model, tab.model.part(d._rows[0]["id"])) == 180
    d.shown.setCurrentText("ไม่ผ่านเกณฑ์")
    assert sum(not d.list.isRowHidden(r) for r in range(12)) == 3
    d.shown.setCurrentText("ทุกจุด")
    # which vehicle it is: typed here, it stands in the job too
    d.job_no.setText("SO-77")
    d.job_no.editingFinished.emit()
    assert page.job.job_no == "SO-77" and page.inputs["job_no"].text() == "SO-77"
    assert d.export("xlsx", str(tmp_path / "x.xlsx")) and (tmp_path / "x.xlsx").stat().st_size > 4000 and not asked  # no other vehicle: no question
    assert d.export("pdf", str(tmp_path / "x.pdf")) and (tmp_path / "x.pdf").read_bytes()[:4] == b"%PDF"
    assert "SO-77" in d.copy() and QApplication.clipboard().text().startswith("บันทึกแรงขัน")
    assert not d.push() and "Google Sheets" in asked[-1]  # not set up: said, nothing sent

    class Client:
        def write_rows(self, url, tab_name, rows):
            asked.append((tab_name, rows))
            return url

    assert d.push(Client()) and _until(lambda: "แล้ว" in d.say.text() and "แท็บ" in d.say.text())
    assert asked[-1][0] == "แรงขัน SO-77" and len(asked[-1][1]) == 5 and asked[-1][1][1][0] == "SO-77"
    d.close()
    # a new vehicle: empty, the one before is in the menu and in the rows of all
    page.new_job()
    assert page.job.torque == {} and page.job.uid and len(page.shelf.recent()) == 1
    tab.save_torque(_bolts(tab)[0].id, 160)
    d = tab.open_torque()
    assert d.export("xlsx", str(tmp_path / "all.xlsx")) and "อีก 1 คัน" in asked[-1] and "5 จุด" in d.say.text()
    d.close()
    assert page._open_kept(page.shelf.recent()[1][0]) and page.job.job_no == "SO-77" and len(page.job.torque) == 4


def test_what_was_typed_after_the_file_was_saved_comes_back(window, tmp_path):
    page = window.pages["install"]
    tab = page.assembly
    page.inputs["job_no"].setText("SO-5")
    page.save_job(str(tmp_path / "a.rrsinst"))
    tab.save_torque(_bolts(tab)[0].id, 160)
    page.new_job()
    said = []
    window.state.message.connect(said.append)
    page.open_job(str(tmp_path / "a.rrsinst"))
    assert torque_log.value_of(page.job, tab.model, _bolts(tab)[0]) == 160 and "1 รายการ" in said[-1]


def test_the_printed_manual_has_the_torque_that_was_read(app, tmp_path):
    from partlist_studio.ui import manual_pdf

    model = _model_with_points()
    model.steps = [a3.Step(f"ขั้น {n}") for n in range(1, max(p.step for p in model.parts) + 1)]
    points = fixings.fixings(model)
    drawn = []
    book = manual_pdf._Book("x")
    write = book.write
    book.write = lambda text, *a, **k: drawn.append(str(text)) or write(text, *a, **k)
    m = manual_pdf.Manual(model, "กระบะ", cards=manual_pdf.cards_of(model), torque={points[0].id: 24.5})
    book.page("x")
    manual_pdf._points(book, m, points[0].step)
    assert any(re.search(r"วัดได้ 24\.5 Nm \(1/\d+\)", t) for t in drawn)
