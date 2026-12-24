"""GUI smoke tests (run headless with QT_QPA_PLATFORM=offscreen)."""

import json
import os
from collections import Counter

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from conftest import SAMPLES  # noqa: E402


@pytest.fixture(scope="module")
def app():
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    application.setOrganizationName("RRS-tests")
    application.setApplicationName("PartListStudio-tests")
    yield application


@pytest.fixture
def window(app, tmp_path):
    from PySide6.QtCore import QSettings

    from partlist_studio.ui import theme
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    QSettings().clear()
    app.setStyleSheet(theme.STYLE_SHEET)
    w = MainWindow(AppState(data_dir=tmp_path / "data"))
    w.show()
    yield w
    w.state.dirty = False
    w.close()
    QSettings().clear()


def test_all_pages_open(window, app):
    from partlist_studio.ui.main_window import NAV

    for key, _label in NAV:
        window.go(key)
        app.processEvents()
        assert window.stack.currentWidget().widget() is window.pages[key] and window.current_page() == key
    headers = [window.nav.item(r) for r in range(window.nav.count()) if not window.nav.item(r).data(0x0100)]
    assert headers and all(not (h.flags() & h.flags().ItemIsSelectable) for h in headers)  # group titles


def test_the_menu_has_a_side_for_the_production_and_one_for_the_store(window, app):
    from partlist_studio.ui.sidebar import SIDE

    sides, colours, side = {}, {}, ""
    for r in range(window.nav.count()):
        item = window.nav.item(r)
        side = side if item.data(0x0100) else item.text()
        if item.data(0x0100):
            sides.setdefault(side, []).append(item.data(0x0100))
        colours.setdefault(side, set()).add(item.data(SIDE))
    assert sides["ฝั่งงานผลิต"] == ["drawings", "parts", "production", "nesting", "models"]
    assert sides["ฝั่งงานสโตร์"] == ["today", "stock", "movements", "board"]
    assert set(sum(sides.values(), [])) == set(window.pages)
    assert len(colours["ฝั่งงานผลิต"]) == len(colours["ฝั่งงานสโตร์"]) == 1 and colours["ฝั่งงานผลิต"] != colours["ฝั่งงานสโตร์"]
    for size in ((1366, 690), (1366, 768), (1500, 961)):  # a laptop with its taskbar, and bigger: nothing to scroll
        window.resize(*size)
        window.go("settings")
        for _ in range(4):
            app.processEvents()
        assert window.nav.verticalScrollBar().maximum() == 0, size
        page = window.nav.visualItemRect(window.nav.currentItem())
        assert window.nav.viewport().rect().contains(page) and not window.nav.grab().isNull()


def test_work_path_and_next_step(window, app, monkeypatch):
    from partlist_studio.core import dwg_io, production
    from partlist_studio.ui import workflow

    state = window.state
    assert workflow.next_action(state).action == "import_drawings"  # nothing yet: start with a drawing
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.partlist.parts = parts
    state.flats.add_parts(parts)
    state.mark_dirty()
    nxt = workflow.next_action(state)
    assert (nxt.key, nxt.action) == ("production", "new_job")  # a Part List without a job: open the job
    state.jobs.append(production.job_from_parts("SO-W1", parts, 1, None, False))
    state.save_jobs()
    nxt = workflow.next_action(state)
    assert nxt.key == "nesting" and nxt.tab == 0 and str(workflow.pieces_to_plan(state)) in nxt.text
    steps = {s.key: s for s in workflow.workflow_steps(state)}
    assert [s.num for s in steps.values()] == [1, 2, 3, 4, 5, 6] and steps["nesting"].waiting
    window.go("parts")
    app.processEvents()
    window.refresh_steps()
    assert window.steps.isVisible() and window.steps.buttons["parts"].property("step") == "current"
    assert window.steps.buttons["nesting"].property("step") == "wait" and "วางแผนตัด" in window.steps.next_btn.text()
    window.run_next()  # opens the laser plan
    assert window.current_page() == "nesting" and window.pages["nesting"].tabs.currentIndex() == 0
    window.go("dashboard")
    app.processEvents()
    assert not window.steps.isVisible() and "วางแผนตัด" in window.pages["dashboard"].next_btn.text()


def test_partlist_flow(window, app):
    from partlist_studio.core import dwg_io
    from partlist_studio.core.stock import StockList

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-AS-100_tailgate_assembly.dxf")
    state.partlist.parts.extend(c.part for c in dwg_io.drawing_to_candidates(data))
    state.partlist.drawings.append(dwg_io.drawing_record(data, 5))
    state.mark_dirty()
    page = window.pages["parts"]
    assert page.model.rowCount() == 5
    assert "*" in window.windowTitle()

    page.search.setText("บานพับ")
    assert page.proxy.rowCount() == 1
    page.search.clear()

    from partlist_studio.core.models import COLUMN_KEYS

    idx = page.model.index(0, COLUMN_KEYS.index("qty"))
    assert page.model.setData(idx, "7")
    assert state.partlist.parts[0].qty == 7

    window.pages["stock"].set_stock(StockList.from_file(SAMPLES / "store_stock.csv"))
    window.pages["stock"].run_check()
    assert window.pages["stock"].req_model.rowCount() > 0
    window.pages["stock"].apply_status()
    assert any(p.status == "ขาด" for p in state.partlist.parts)
    assert window.pages["drawings"].table.rowCount() == 1


def test_drawing_dialog_selection(app):
    from partlist_studio.core import dwg_io
    from partlist_studio.ui.dialogs import DrawingImportDialog

    drawings = [dwg_io.read_drawing(SAMPLES / "RRS-TB-001_side_panel.dxf"),
                dwg_io.read_drawing(SAMPLES / "RRS-AS-100_tailgate_assembly.dxf")]
    dialog = DrawingImportDialog(drawings, dwg_io.DEFAULT_DENSITIES)
    dialog.files.setCurrentRow(1)
    dialog.table.item(0, 0).setCheckState(dialog.table.item(0, 0).checkState().__class__.Unchecked)
    dialog.files.setCurrentRow(0)
    dialog.accept()
    selected = dict((d.file_name, parts) for d, parts in dialog.selected_parts())
    assert len(selected["RRS-TB-001_side_panel.dxf"]) == 1
    assert len(selected["RRS-AS-100_tailgate_assembly.dxf"]) == 4  # 5 BOM rows, first unticked


def test_drawing_dialog_thickness(app):
    from partlist_studio.core import dwg_io
    from partlist_studio.ui.dialogs import DrawingImportDialog

    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    dialog = DrawingImportDialog([data], dwg_io.DEFAULT_DENSITIES)
    cands = dialog.candidates[0]
    col = dialog._col("thickness")
    assert [c.part.part_no for c in cands] == [f"RRS-T-00{i}" for i in range(1, 6)]
    assert dialog.table.item(0, dialog._col("name")).text() == "เฟรมบน"
    assert dialog.table.item(0, col).text() == "3"
    qcol, qsrc = dialog._col("qty"), dialog._col("_qty_source")
    assert dialog.table.item(0, qcol).text() == "16"
    assert dialog.table.item(0, qsrc).text() == dwg_io.QTY_FROM_PART
    assert dialog.table.item(3, qsrc).text() == dwg_io.QTY_DEFAULT
    dialog.table.item(3, qcol).setText("6")  # typed in the table
    assert cands[3].part.qty == 6 and cands[3].qty_source == dwg_io.QTY_MANUAL
    assert dialog.table.item(3, qsrc).text() == dwg_io.QTY_MANUAL
    w = cands[0].part.weight
    dialog.table.item(0, col).setText("6")  # typed in the table
    assert cands[0].part.thickness == 6 and cands[0].thickness_source == dwg_io.THK_MANUAL
    assert cands[0].part.weight == pytest.approx(w * 2, abs=2e-3)
    assert dialog.table.item(0, dialog._col("spec")).text() == "t6 x 150 x 60"
    # one value for every part; the row typed by hand keeps its value
    dialog.thk_value.setValue(2.5)
    dialog.thk_mode.setCurrentIndex(dialog.thk_mode.findData("fixed"))
    assert [c.part.thickness for c in cands] == [6, 2.5, 2.5, 2.5, 2.5]
    dialog.table.selectRow(1)
    dialog.thk_value.setValue(5)
    dialog._apply_selected()
    assert cands[1].part.thickness == 5
    dialog.table.clearSelection()
    dialog._reset_selected()  # nothing selected: the whole drawing back to what it says
    assert [c.part.thickness for c in cands] == [3, 3.2, 4, 2, 2.3]
    dialog.thk_mode.setCurrentIndex(dialog.thk_mode.findData("drawing"))
    dialog.accept()
    [(_d, parts)] = dialog.selected_parts()
    assert [p.thickness for p in parts] == [3, 3.2, 4, 2, 2.3]
    assert [p.qty for p in parts] == [16, 2, 4, 6, 1]
    assert dialog.thickness_mode == "drawing" and dialog.default_thickness == 5


def test_drawing_dialog_material(app):
    from partlist_studio.core import dwg_io
    from partlist_studio.ui.dialogs import DrawingImportDialog

    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    dialog = DrawingImportDialog([data], dwg_io.DEFAULT_DENSITIES)
    cands = dialog.candidates[0]
    col, src = dialog._col("material"), dialog._col("_mat_source")
    assert [dialog.table.item(r, col).text() for r in range(5)] == ["Steel", "Stainless", "SS400", "SS400", "SS400"]
    assert [dialog.table.item(r, src).text() for r in range(3)] == [dwg_io.MAT_FROM_PART, dwg_io.MAT_FROM_PART,
                                                                    dwg_io.MAT_FROM_TITLE]
    assert dialog.table.itemDelegateForColumn(col) is dialog._mat_delegate
    w = cands[0].part.weight
    dialog.table.item(0, col).setText("Aluminium")  # picked in the table
    assert cands[0].part.material == "Aluminium" and cands[0].material_source == dwg_io.MAT_MANUAL
    assert cands[0].part.weight == pytest.approx(w * 2.70 / 7.85, rel=0.02)
    assert dialog.table.item(0, src).text() == dwg_io.MAT_MANUAL
    dialog.table.selectRow(3)
    dialog.mat_value.setCurrentText("SUS304")
    dialog._apply_material()  # the bar: the chosen rows only
    assert [c.part.material for c in cands] == ["Aluminium", "Stainless", "SS400", "SUS304", "SS400"]
    dialog.table.selectRow(0)
    dialog._reset_material()
    assert cands[0].part.material == "Steel" and cands[0].material_source == dwg_io.MAT_AS_DRAWN
    assert cands[0].part.weight == pytest.approx(w, rel=1e-3)
    dialog.accept()
    [(_d, parts)] = dialog.selected_parts()
    assert [p.material for p in parts] == ["Steel", "Stainless", "SS400", "SUS304", "SS400"]
    assert parts[1].drawing_material == "Stainless" and "M=Stainless" in parts[1].material_source


def test_partlist_material_edit_and_dialog(window, app):
    from PySide6.QtCore import Qt

    from partlist_studio.core import dwg_io
    from partlist_studio.core.models import COLUMN_KEYS
    from partlist_studio.ui.work_dialogs import MaterialDialog

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.partlist.parts.extend(parts)
    state.flats.add_parts(parts, "RRS-T-SET")
    state.mark_dirty()
    page = window.pages["parts"]
    index = page.model.index(1, COLUMN_KEYS.index("material"))
    assert "M=Stainless" in page.model.data(index, Qt.ToolTipRole)
    w = parts[1].weight
    assert page.model.setData(index, "Aluminium")  # chosen in the table later
    assert parts[1].material == "Aluminium" and parts[1].weight == pytest.approx(w * 2.70 / 7.93, rel=0.02)
    assert parts[1].material_source.startswith(dwg_io.MAT_MANUAL)
    assert state.flats.get("RRS-T-002").material == "Aluminium"  # the laser plan cuts it as aluminium
    dialog = MaterialDialog(state.partlist.parts, [2, 3], page)
    assert dialog.targets() == [2, 3]
    dialog.value.setCurrentText("Stainless")
    page.materials_changed(dialog.apply())
    assert [p.material for p in parts] == ["Steel", "Aluminium", "Stainless", "Stainless", "SS400"]
    assert state.flats.get("RRS-T-004").material == "Stainless"
    dialog.scope.button(1).setChecked(True)  # every row
    dialog.action.button(1).setChecked(True)  # back to the drawing (M= / Title Block)
    page.materials_changed(dialog.apply())
    dialog.deleteLater()
    assert [p.material for p in parts] == ["Steel", "Stainless", "SS400", "SS400", "SS400"]
    assert parts[1].weight == pytest.approx(w, rel=1e-3) and state.flats.get("RRS-T-002").material == "Stainless"


def test_partlist_thickness_edit_and_dialog(window, app):
    from partlist_studio.core import dwg_io
    from partlist_studio.core.models import COLUMN_KEYS
    from partlist_studio.ui.work_dialogs import ThicknessDialog

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.partlist.parts.extend(parts)
    state.partlist.drawings.append(dwg_io.drawing_record(data, len(parts), parts))
    state.mark_dirty()
    register = window.pages["drawings"].table
    headers = [register.horizontalHeaderItem(c).text() for c in range(register.columnCount())]
    assert register.item(0, headers.index("จำนวนชิ้น")).text() == "24"
    page = window.pages["parts"]
    from PySide6.QtCore import Qt

    tip = page.model.data(page.model.index(0, COLUMN_KEYS.index("qty")), Qt.ToolTipRole)
    assert "16 ชิ้น" in tip
    part = state.partlist.parts[0]
    w = part.weight
    assert page.model.setData(page.model.index(0, COLUMN_KEYS.index("thickness")), "4.5")
    assert part.thickness == 4.5 and part.spec.startswith("t4.5")
    assert part.weight == pytest.approx(w * 1.5, abs=2e-3)
    dialog = ThicknessDialog(state.partlist.parts, [1, 2], 8)
    dialog.apply()
    assert [p.thickness for p in state.partlist.parts] == [4.5, 8, 8, 2, 2.3]
    dialog.scope.button(1).setChecked(True)  # every plate part
    dialog.action.button(1).setChecked(True)  # back to the drawing
    assert dialog.apply() == 3
    assert [p.thickness for p in state.partlist.parts] == [3, 3.2, 4, 2, 2.3]


def test_models_and_sources_flow(window, app, tmp_path, monkeypatch):
    from partlist_studio.core.company_files import ModelBOM, ModelRow
    from partlist_studio.core.stock import StockItem, StockList
    from partlist_studio.ui import work_dialogs

    state = window.state
    state.set_models([ModelBOM("แบบ A", "แบบทดสอบ", [ModelRow("1", "RRS-A-1", ["RRS-A-1"], "เฟรม", "", "1+1", 2)])])
    page = window.pages["models"]
    assert page.list.count() == 1 and page.table.rowCount() == 1
    monkeypatch.setattr(work_dialogs.VariantDialog, "exec", lambda self: (self.sets.setValue(2), 1)[1])
    page._use()
    assert [(p.part_no, p.qty) for p in state.partlist.parts] == [("RRS-A-1", 2)]  # per bed
    assert state.partlist.info.build_qty == 2
    state.add_stock_source("นับสต๊อค", StockList(items=[StockItem(code="RRS-A-1", on_hand=10, unit="ชิ้น")]))
    state.add_stock_source("สำรอง", StockList(items=[StockItem(code="RRS-A-1", on_hand=1)]), activate=False)
    assert state.stock.items[0].on_hand == 10
    assert window.pages["stock"].sources.count() == 2
    assert window.pages["stock"].run_check(show=False)
    assert state.requirements[0].status == "พอ"
    express = window.pages["express"]
    express.check_codes()
    assert express.result.rowCount() == 1
    # data survives a restart
    from partlist_studio.ui.state import AppState

    again = AppState(data_dir=state.data_dir())
    assert again.models[0].name == "แบบ A" and again.active_sources == ["นับสต๊อค"]


def test_express_codes_for_models(window, app, tmp_path, monkeypatch):
    import time

    from PySide6.QtWidgets import QMessageBox

    from partlist_studio.core.company_files import ModelBOM, ModelRow
    from partlist_studio.core.express import read_express_file

    state = window.state
    express, _ = read_express_file(SAMPLES / "express_item_detail_STMASR0200.txt")
    state.add_stock_source("Express: STMASR0200.txt", express)
    state.set_models([ModelBOM("กระบะคอกสูง3ราว", "Toyota คอกสูง 3 ราว", [
        ModelRow(item_no="1", raw_code="RRS-T-023", codes=["RRS-T-023"], name="เสาหลัง 80", qty_text="1+1", qty=2)])])
    page = window.pages["express"]
    out = tmp_path / "all.xlsx"
    monkeypatch.setattr(page.actions, "save_path", lambda *a: str(out))
    page.export_partlist_express()
    deadline = time.time() + 20
    while page.result.rowCount() == 0 and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    assert out.is_file() and page.result.rowCount() == 2

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page.apply_express_codes()
    assert [r.code for r in state.models[0].rows] == ["RRS-A-102-L-80", "RRS-A-102-R-80"]


def test_production_documents_nesting_minmax(window, app, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from partlist_studio.core import dwg_io
    from partlist_studio.core.stock import StockItem, StockList
    from partlist_studio.ui.work_dialogs import CompareDialog, NewCodeDialog

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-TB-001_side_panel.dxf")
    state.partlist.parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.partlist.info.build_qty = 2
    state.add_stock_source("สต็อก", StockList(items=[
        StockItem(code="RRS-TB-001", name="แผ่นข้างตู้ ซ้าย", unit="ชิ้น", on_hand=1),
        StockItem(code="01-B00 -0004", name="เหล็กแผ่นดำ 3.2 มม.4x8ฟุต 1219x2440", unit="แผ่น", spec="t3.2",
                  material="SS400", on_hand=5)]))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("SO-T1", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    prod = window.pages["production"]
    prod.new_from_partlist()
    job = state.jobs[0]
    assert job.job_no == "SO-T1" and prod.parts.rowCount() == len(job.parts)
    prod.parts.selectRow(0)
    prod.finish()
    assert job.parts[0].status == "เสร็จ"
    prod.make_documents()
    moves = window.pages["movements"]
    assert window.stack.currentWidget().widget() is moves and moves.docs.rowCount() >= 1
    fr = next(d for d in state.ledger.docs if d.doc_type == "FR")
    moves._show_doc(fr)
    moves.post_doc()
    assert fr.status == "บันทึกแล้ว" and job.parts[0].received == job.parts[0].to_make
    assert moves.history.rowCount() == len(fr.lines)

    nest = window.pages["nesting"]
    nest.run()
    assert nest.groups and nest.table.rowCount() >= 1
    stock_page = window.pages["stock"]
    stock_page.replenish.run()
    assert stock_page.replenish.table.rowCount() == len(state.stock.items)

    dialog = CompareDialog(state, window.actions, window)
    dialog.sources[0][0].setCurrentIndex(1)  # Part List ปัจจุบัน vs itself
    dialog.run()
    assert dialog.changes and all(c.kind == "เหมือนเดิม" for c in dialog.changes)
    code = NewCodeDialog(state, "ฝาข้างใหม่(ซ้าย)", window)
    assert code.result.code.startswith("RRS-A-") and code.result.code.endswith("-L")

    from partlist_studio.ui.state import AppState

    again = AppState(data_dir=state.data_dir())
    assert again.jobs[0].job_no == "SO-T1" and again.ledger.docs[0].doc_no == state.ledger.docs[0].doc_no


def test_laser_page_from_jobs_to_cut(window, app, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from partlist_studio.core import dwg_io, laser, production
    from partlist_studio.ui.pages import nesting as page_mod

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    assert state.flats.add_parts(parts) == 5
    state.jobs.append(production.job_from_parts("SO6910-020", parts, 2, None, False))
    state.save_jobs()
    page = window.pages["nesting"]
    page.source.setCurrentIndex(page.source.findData(page_mod.SRC_JOBS))
    assert page.jobs.count() == 1 and page.jobs.item(0).checkState().name == "Checked"
    page.run()
    assert page.groups and page.make_btn.isEnabled()
    page.make_programs()
    queue = state.cut_queue
    assert queue.programs and page.programs.rowCount() == len(queue.open_programs())
    page.run()  # everything is in the queue now: nothing left to plan
    assert not page.groups
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    page.export_package(False)
    [folder] = list(tmp_path.glob("LaserPackage_*"))
    assert (folder / "ใบสั่งตัดเลเซอร์.xlsx").is_file() and list((folder / "programs").rglob("*.dxf"))
    t3 = next(p for p in queue.programs if p.thickness == 3)
    page.programs.selectRow(page._programs.index(t3))
    monkeypatch.setattr(page_mod.CutDialog, "exec", lambda self: 1)
    page.record_cut()
    job = state.jobs[-1]
    assert t3.status == laser.ST_DONE and job.parts[0].status_text == "รอพับ 32"
    assert any(d.doc_type == "PD" and t3.no in d.remark for d in state.ledger.docs)
    from partlist_studio.ui.state import AppState

    again = AppState(data_dir=state.data_dir())  # queue and library are saved
    assert again.cut_queue.find(t3.no).status == laser.ST_DONE and again.flats.get("RRS-T-001")


def test_laser_settings_dialog(app):
    from partlist_studio.core import laser
    from partlist_studio.ui.pages.nesting import LaserSettingsDialog

    dialog = LaserSettingsDialog(laser.LaserParams())
    row = next(r for r in range(dialog.speeds.rowCount()) if dialog.speeds.item(r, 0).text() == "3")
    dialog.speeds.item(row, 1).setText("3800")
    dialog.mark.setChecked(True)
    p = dialog.result_params()
    assert p.speed("STEEL", 3) == 3800 and p.mark_codes and p.speed("SUS", 3) == 26000
    assert p.machine == "HSG 12,000W" and p.bed_l == 8000
    dialog.machine.setCurrentText("Fiber 3,000W (ทั่วไป)")
    dialog._use_machine()
    p = dialog.result_params()
    assert p.speed("STEEL", 3) == 4500 and p.bed_l == 3000 and p.machine.startswith("Fiber 3,000W")


def test_precut_settings_tab(app):
    from partlist_studio.core import laser
    from partlist_studio.ui.pages.nesting import LaserSettingsDialog

    dialog = LaserSettingsDialog(laser.LaserParams())
    assert dialog.tabs.count() == 2 and dialog.tabs.tabText(1).startswith("ก่อนส่งตัด")
    dialog.mark_bends.setCurrentIndex(dialog.mark_bends.findData("ticks"))
    dialog.mark_tick.setValue(8)
    dialog.joints.setCurrentIndex(dialog.joints.findData("small"))
    dialog.joint_width.setValue(0.8)
    dialog.joint_count.setValue(1)  # one Gap at the end of the contour
    dialog.gap_per_mm.setValue(1.5)
    dialog.align.setChecked(False)
    p = laser.LaserParams.from_dict(dialog.result_params().to_dict())  # saved and read back
    assert (p.mark_bends, p.mark_tick, p.joints, p.joint_width, p.joint_count) == ("ticks", 8, "small", 0.8, 1)
    assert p.gap_per_mm == 1.5 and not p.align_parts and p.nest_params().gap_for(10) == 15
    dialog.deleteLater()


def test_drawing_dialog_precut_check(app, monkeypatch, tmp_path):
    import ezdxf
    from PySide6.QtWidgets import QFileDialog

    from partlist_studio.core import cad_fix, dwg_io, laser
    from partlist_studio.ui.dialogs import DrawingImportDialog

    data = dwg_io.read_drawing(SAMPLES / "RRS-T-FIX_broken_lines.dxf")
    params = laser.LaserParams(mark_bends="full")
    dialog = DrawingImportDialog([data], dwg_io.DEFAULT_DENSITIES, laser_params=params)
    assert dialog.tabs.tabText(2) == "ตรวจแบบก่อนตัด (แก้ 11 · ต้องแก้ 1)"
    table = dialog.check_table
    assert table.rowCount() == len(data.fixes) and table.item(0, 0).text() == "ต้องแก้แบบ"
    assert "ปลายห่าง 3.0 มม." in table.item(0, 3).text()
    states = [table.item(r, 0).text() for r in range(table.rowCount())]
    assert states.count("แก้แล้ว") == 11 and states.count("ข้อมูล") == 4
    codes = {table.item(r, 2).text() for r in range(table.rowCount()) if table.item(r, 1).text().startswith("ต่อเส้น")}
    assert codes == {"RRS-T-101", "RRS-T-104"}
    assert "ต้องแก้ในแบบ 1 จุด" in dialog.info_labels["open"].text()
    table.selectRow(0)  # zooms to the corner that does not meet
    assert dialog.preview._focus_item is not None
    # the drawing office can have the repaired lines back, ready for the laser software
    out = tmp_path / "clean.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    dialog._save_clean()
    ents = list(ezdxf.readfile(out).modelspace())
    layers = Counter(e.dxf.layer for e in ents)
    assert layers[params.layer_outer] == 3 and layers[params.layer_inner] == 1 and layers[params.layer_mark] == 2
    assert not any(e.dxftype() in ("TEXT", "MTEXT") for e in ents)
    # read again as drawn: the side panel falls apart, nothing is repaired
    dialog.fix_on.setChecked(False)
    dialog._recheck()
    assert not dialog.drawings[0].fixes and dialog.check_table.rowCount() == 0
    assert "RRS-T-101" not in [c.part.part_no for c in dialog.candidates[0]]
    # and with a wider tolerance the 3 mm corner is joined too
    dialog.fix_on.setChecked(True)
    dialog.fix_tol.setValue(3.5)
    dialog._recheck()
    assert "RRS-T-103" in [c.part.part_no for c in dialog.candidates[0]]
    assert all(f.fixed for f in dialog.drawings[0].fixes) and dialog.drawings[0].gap_tol == 3.5
    assert dialog.table.rowCount() == len(dialog.candidates[0])
    dialog.accept()
    [(_d, parts)] = dialog.selected_parts()
    side = next(p for p in parts if p.part_no == "RRS-T-101")
    assert side.bend_lines and any(t.startswith(cad_fix.FIX_LABELS[cad_fix.FIX_GAP]) for t in side.cad_fixes)
    dialog.deleteLater()


def test_parts_ready_tab_readiness_tickets_and_scan(window, app, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog

    from partlist_studio.core import catalog, production, qr
    from partlist_studio.core.stock import StockItem, StockList

    state = window.state
    state.add_stock_source("Express", StockList(items=[
        StockItem(code="RRS-T-024-L-84", name="บังอาย Champ 84(ซ้าย)", unit="ชิ้น", on_hand=4),
        StockItem(code="RRS-A-102-L-80", name="เสาหลัง(ซ้าย) 80", unit="ต้น", on_hand=1),
        StockItem(code="01-B00-0004", name="เหล็กแผ่นดำ 3.2 มม.", unit="แผ่น", on_hand=5)]))
    job = production.job_from_parts("SO-R1", [], 3, None, False, title="คอกสูง 3 ราว")
    job.parts = [production.JobPart("1", "RRS-T-024-L-84", "บังอาย Champ 84(ซ้าย)", 2, 6, from_stock=2,
                                    route=["ตัด", "พับ"], done={"ตัด": 3}),
                 production.JobPart("2", "RRS-A-102-L-80", "เสาหลัง(ซ้าย) 80", 1, 3, from_stock=3, route=[])]
    state.jobs.append(job)
    state.save_jobs()
    stock_page = window.pages["stock"]
    window.go("stock")
    stock_page.tabs.setCurrentWidget(stock_page.ready)
    tab = stock_page.ready
    assert tab.table.rowCount() == 2 and tab.groups.count() == 3  # ทุกกลุ่ม, FRONT, POST
    tab.search.setText(qr.item_payload("RRS-A-102-L-80", "x"))  # a scanned shelf label
    assert tab.table.rowCount() == 1 and tab.table.item(0, 1).text() == "RRS-A-102-L-80"
    tab.search.clear()
    cell = tab.table.item(0, catalog.PART_STOCK_HEADERS.index("ตำแหน่ง"))
    cell.setText("P-FRONT-01")  # typed in the table: saved, and the table is not rebuilt under the user
    assert state.catalog.location_of("RRS-T-024-L-84") == "P-FRONT-01" and tab.shown[0].location == "P-FRONT-01"
    assert tab.table.item(0, catalog.PART_STOCK_HEADERS.index("ตำแหน่ง")) is cell
    tab.table.selectRow(0)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("FIX – หู / ตัวยึด / ล็อก", True))
    tab.set_group()
    assert state.catalog.group_of("RRS-T-024-L-84", "บังอาย") == "FIX" and tab.groups.count() == 3
    monkeypatch.setattr(window.actions, "save_path", lambda caption, name, filters: str(tmp_path / name))
    tab.print_labels()
    assert (tmp_path / "ป้ายชั้นวาง.pdf").read_bytes()[:4] == b"%PDF"
    tab.export()
    assert (tmp_path / "ชิ้นส่วนพร้อมประกอบ_แยกกลุ่ม.xlsx").is_file()

    prod = window.pages["production"]
    window.go("production")
    prod._select_job("SO-R1")
    prod.tabs.setCurrentIndex(1)
    assert prod.ready_groups.rowCount() == 2 and "พร้อมประกอบ" in prod.ready_label.text()
    assert prod.ready_groups.item(0, 0).text() == "เสา / ซองเสา"  # FIX is listed after POST
    prod.parts.clearSelection()
    prod.print_tickets()  # nothing selected: every part the job makes
    assert (tmp_path / "ใบงาน_SO-R1.pdf").read_bytes()[:4] == b"%PDF"
    assert prod.ticket_layout.currentData() == 4  # 4 tickets per A4 unless another layout was chosen
    prod.ticket_layout.setCurrentIndex(prod.ticket_layout.findData(8))
    assert state.settings.get("tickets/per_page") == "8"
    prod.print_tickets()
    assert (tmp_path / "ใบงาน_SO-R1.pdf").read_bytes()[:4] == b"%PDF"
    prod.export_kitting()
    assert (tmp_path / "ใบจัดชุด_SO-R1.xlsx").is_file()
    prod.scan.setText(qr.ticket_payload("SO-R1", 1, "RRS-T-024-L-84", 4))
    prod.scanned()
    assert prod.tabs.currentIndex() == 0 and [i.row() for i in prod.parts.selectionModel().selectedRows()] == [0]
    prod.scan.setText("เสาหลัง")
    prod.scanned()
    assert [i.row() for i in prod.parts.selectionModel().selectedRows()] == [1]
    from partlist_studio.ui.state import AppState

    again = AppState(data_dir=state.data_dir())  # what was set by hand is saved
    assert again.catalog.group_of("RRS-T-024-L-84") == "FIX" and again.catalog.location_of("RRS-T-024-L-84") == "P-FRONT-01"


def test_beds_edited_in_one_place(window, app):
    from partlist_studio.core import production
    from partlist_studio.core.models import Part

    state = window.state
    state.partlist.parts = [Part(part_no="RRS-T-001", name="เฟรมบน", qty=2)]
    state.partlist.info.build_qty = 3
    state.mark_dirty()
    stock, nest = window.pages["stock"], window.pages["nesting"]
    assert "3 คัน" in stock.build.text() and "3 คัน" in nest.sets.text()  # shown, not edited there
    dash = window.pages["dashboard"]
    dash.build_qty.setValue(5)  # the one place for the Part List
    assert state.partlist.info.build_qty == 5 and "5 คัน" in stock.build.text() and "5 คัน" in nest.sets.text()
    job = production.job_from_parts("SO-K1", state.partlist.parts, 5, None, False)
    state.jobs.append(job)
    state.save_jobs()
    prod = window.pages["production"]
    prod._select_job("SO-K1")
    assert prod.sets.value() == 5
    prod.sets.setValue(4)  # an open job: its beds are changed on the job page
    assert job.sets == 4 and job.parts[0].required == 8 and state.partlist.info.build_qty == 5


def test_stock_check_matches_drawing_parts_by_name(window, app, tmp_path):
    import openpyxl
    from PySide6.QtCore import Qt

    from partlist_studio.core import part_match as pm
    from partlist_studio.core.models import Part

    state = window.state
    state.partlist.parts.extend([Part(part_no="RRS-T-027", name="หูช้าง", drawing_no="toyota-4", qty=2),
                                 Part(part_no="RRS-T-003", name="ราง 4 คู่หน้าเฟรมบน", drawing_no="toyota-4"),
                                 Part(part_no="RRS-T-009", name="กระดูกข้างเฟรมบน", drawing_no="toyota-4", qty=2),
                                 Part(part_no="RRS-T-037", name="ชิ้นที่ 5", drawing_no="toyota-4")])
    wb = openpyxl.Workbook()
    wb.active.title = "คำแนะนำ"
    ws = wb.create_sheet("นับสต็อก")
    ws.append(["รหัสสินค้า", "รายการ", "ยอดคงเหลือ", "หน่วย"])
    for row in (("RRS-A-027-L", "หูช้าง(ซ้าย)", 5, "ชิ้น"), ("RRS-A-027-R", "หูช้าง(ขวา)", 0, "ชิ้น"),
                ("RRS-A-003", "ราง 4 คู่หน้าเฟรม(ใช้กับทุกรุ่น)", 10, "ชิ้น"),
                ("RRS-T-009-L", "กระดูกข้าง T(ซ้าย)", 2, "ชิ้น"), ("RRS-T-009-R-", "กระดูกข้าง T(ขวา)", 2, "ชิ้น"),
                ("RRS-I-009-L", "กระดูกข้าง I (ซ้าย)", 4, "ชิ้น"), ("RRS-I-009-R", "กระดูกข้าง I (ขวา)", 4, "ชิ้น"),
                ("RRS-A-037-PR", "บังโคลนพื้นเรียบ", 4, "ชิ้น")):
        ws.append(list(row))
    path = tmp_path / "count.xlsx"
    wb.save(path)
    page = window.pages["stock"]
    page.import_stock(str(path))  # importing the stock checks the Part List against it at once
    assert state.requirements and len(state.part_matches) == 4
    assert page.check_tabs.tabText(1) == "จับคู่ชิ้นส่วน ↔ สต็อก (ใกล้เคียง 1 · ไม่พบ 0)"
    table = page.match_table
    assert table.item(0, 0).text() == "RRS-T-037" and table.item(0, 5).text() == pm.M_PART_CLOSE  # close first
    assert table.item(0, 2).text() == "RRS-A-037-PR" and "A = ทุกยี่ห้อ" in table.item(0, 6).text()
    methods = dict((p.part_no, m.method) for p, m in state.part_matches)
    assert methods["RRS-T-009"] == pm.M_PART_NO and methods["RRS-T-003"] == pm.M_PART_NO
    headers = [page.req_model.headerData(c, Qt.Horizontal) for c in range(page.req_model.columnCount())]
    assert headers[-1] == "การจับคู่"
    page.confirm_matches()  # nothing selected: every row matched from a close result
    assert state.partlist.parts[3].stock_code == "RRS-A-037-PR"
    assert dict((p.part_no, m.method) for p, m in state.part_matches)["RRS-T-037"] == pm.M_STOCK_CODE
    assert page.check_tabs.tabText(1) == "จับคู่ชิ้นส่วน ↔ สต็อก"
    table.selectRow(next(r for r in range(table.rowCount()) if table.item(r, 0).text() == "RRS-T-037"))
    page.clear_matches()  # matched again from its code and name
    assert state.partlist.parts[3].stock_code == ""
    assert dict((p.part_no, m.method) for p, m in state.part_matches)["RRS-T-037"] == pm.M_PART_CLOSE
    # not found by code or name: the nearest result, unless switched off on the match tab
    state.partlist.parts.append(Part(part_no="RRS-T-045", name="กระดูกหมาชิ้นที่1", drawing_no="toyota-4"))
    page.run_check(show=False)
    assert page.nearest.isChecked() and dict((p.part_no, m.method) for p, m in state.part_matches)["RRS-T-045"] \
        == pm.M_NEAREST
    page.nearest.setChecked(False)
    assert state.settings.get("match/nearest") == "0"
    assert dict((p.part_no, m.method) for p, m in state.part_matches)["RRS-T-045"] == pm.M_NONE
    page.nearest.setChecked(True)
    state.partlist.parts.pop()
    # the brand chosen on the dashboard (2nd place of the codes): Isuzu items instead of the drawing's T
    dash = window.pages["dashboard"]
    assert dash.brand.itemText(0) == "อัตโนมัติ: T (Toyota)"  # read from the drawing's codes
    dash.brand.setCurrentIndex(dash.brand.findData("I"))
    assert state.partlist.info.vehicle_brand == "I"
    match = dict((p.part_no, m) for p, m in state.part_matches)["RRS-T-009"]  # checked again at once
    assert [i.code for i, _s in match.items] == ["RRS-I-009-L", "RRS-I-009-R"]


def test_laser_fill_free_space_by_hand(window, app, monkeypatch):
    from partlist_studio.core import dwg_io, laser, production
    from partlist_studio.ui.pages import nesting as page_mod

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.flats.add_parts(parts)
    state.jobs.append(production.job_from_parts("SO6910-021", parts, 1, None, False))
    state.save_jobs()
    page = window.pages["nesting"]
    page.source.setCurrentIndex(page.source.findData(page_mod.SRC_JOBS))
    page.run()
    row = next(r for r, g in enumerate(page._row_group) if g.thickness == 3)
    page.table.selectRow(row)
    assert page.fill_plan_btn.isEnabled()
    group = page._group()
    before = sum(len(s.placements) for s in group.sheets)
    seen = {}

    def run_dialog(dialog):  # pick the 3 mm part, ask for 4 pieces
        seen["codes"] = [f.code for f in dialog._shown]
        dialog.qty.setValue(4)
        seen["info"] = dialog.info.text()
        return 1

    monkeypatch.setattr(page_mod.FillDialog, "exec", run_dialog)
    page.fill_plan()
    assert seen["codes"] == ["RRS-T-001"] and "วาง RRS-T-001 ได้ 4 ชิ้น/แผ่น" in seen["info"]
    assert sum(len(s.placements) for s in group.sheets) == before + 4
    page.make_programs()
    prog = next(p for p in state.cut_queue.programs if p.thickness == 3)
    assert sum(1 for p in prog.placements if p["key"].startswith(laser.EXTRA_KEY)) == 4
    page.programs.selectRow(page._programs.index(prog))
    count = len(prog.placements)
    monkeypatch.setattr(page_mod.FillDialog, "exec", lambda dialog: (dialog.qty.setValue(0), 1)[1])  # fill it up
    page.fill_program()
    assert len(prog.placements) > count and "เพิ่มเอง RRS-T-001" in prog.note
    from partlist_studio.ui.state import AppState

    again = AppState(data_dir=state.data_dir())
    assert len(again.cut_queue.find(prog.no).placements) == len(prog.placements)  # saved


def test_build_quantity_stepper_shows_and_steps(window, app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dash = window.pages["dashboard"]
    window.go("dashboard")
    stepper = dash.build_qty
    stepper.setValue(3)
    app.processEvents()
    assert stepper.edit.text() == "3" and stepper.edit.width() > 40  # the number is there and visible
    assert window.state.partlist.info.build_qty == 3
    stepper.plus.click()
    stepper.plus.click()
    assert stepper.value() == 5 and window.state.partlist.info.build_qty == 5
    stepper.minus.click()
    assert window.state.partlist.info.build_qty == 4
    stepper.edit.setFocus()
    stepper.edit.selectAll()
    QTest.keyClicks(stepper.edit, "12")  # typed
    assert window.state.partlist.info.build_qty == 12
    stepper.setValue(1)
    assert not stepper.minus.isEnabled()  # never below 1 car
    QTest.keyClick(stepper.edit, Qt.Key_Tab)
    assert stepper.edit.text() == "1"


def test_tickets_several_per_a4(app, tmp_path):
    import re

    from partlist_studio.core import catalog, dwg_io, laser, production
    from partlist_studio.ui import printing

    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    lib = laser.FlatLibrary()
    lib.add_parts(parts)
    job = production.job_from_parts("SO-A4", parts, 1, None, False)
    tickets = catalog.job_tickets(job, None, catalog.Catalog(), None, lib) * 2  # 10 tickets
    for per_page, sheets in ((1, 10), (2, 5), (4, 3), (8, 2)):
        scale, cells = printing.ticket_cells(per_page)
        _size, landscape, cols, rows = printing.TICKET_LAYOUTS[per_page]
        page_w, page_h = (297, 210) if landscape else (210, 297)
        assert len(cells) == per_page == cols * rows
        if per_page > 1:  # inside the printable area of the A4 sheet
            assert all(x >= printing.PRINT_MARGIN - 1e-6 and y >= printing.PRINT_MARGIN - 1e-6 for x, y in cells)
            assert all(x + printing.TICKET_W * scale <= page_w - printing.PRINT_MARGIN + 1e-6 and
                       y + printing.TICKET_H * scale <= page_h - printing.PRINT_MARGIN + 1e-6 for x, y in cells)
        path = tmp_path / f"t{per_page}.pdf"
        assert printing.write_tickets_pdf(path, tickets, per_page) == 10
        assert len(re.findall(rb"/Type\s*/Page[^s]", path.read_bytes())) == sheets
    assert printing.ticket_cells(4)[0] == pytest.approx(200 / 210)  # 4 per A4: 95 % of A6
    image = printing.tickets_page_image(tickets, 4, 40)
    assert image.width() > image.height()  # A4 landscape


def test_laser_sheet_size_choice_and_sizes_added_by_hand(window, app, monkeypatch):
    from partlist_studio.core import dwg_io, production
    from partlist_studio.ui.pages import nesting as page_mod

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.flats.add_parts(parts)
    state.jobs.append(production.job_from_parts("SO6910-022", parts, 1, None, False))
    state.save_jobs()
    page = window.pages["nesting"]
    page.source.setCurrentIndex(page.source.findData(page_mod.SRC_JOBS))
    page.run()
    row = next(r for r, g in enumerate(page._row_group) if g.thickness == 3)
    page.table.selectRow(row)
    box = page.sheet_choice
    assert box.isEnabled() and box.itemData(0) is None and box.count() >= 3  # automatic + 4x8 + 5x10

    def add_sizes(dialog):  # 1500x3000 from the list + one typed by hand
        dialog.preset.setCurrentIndex(dialog.preset.findText("1500x3000", flags=page_mod.Qt.MatchStartsWith))
        dialog._preset(dialog.preset.currentIndex())
        dialog._add(9000, 1500, 0, "ใหญ่เกินโต๊ะ")
        assert dialog.table.item(1, 0).background().color() == page_mod.theme.ERROR_BG
        assert dialog.table.item(0, 4).text() == "4.92 x 9.84"  # = ฟุต, the feet the plan names the sheet with
        return 1

    monkeypatch.setattr(page_mod.SheetSizesDialog, "exec", add_sizes)
    page.edit_sheet_sizes()
    assert state.settings.custom_sheets == [(1500.0, 3000.0, 0.0, "1500x3000"), (9000.0, 1500.0, 0.0, "ใหญ่เกินโต๊ะ")]
    group = page._group()
    assert group.thickness == 3 and any(o[:2] == (1500, 3000) for o in group.options)
    at = next(i for i in range(box.count()) if (box.itemData(i) or (0, 0))[:2] == (1500, 3000))
    assert "เพิ่มเอง" in box.itemText(at)
    box.setCurrentIndex(at)
    page._sheet_chosen(at)
    group = page._group()
    assert group.thickness == 3 and group.chosen and {s.size for s in group.sheets} == {"1500x3000"}
    assert box.currentIndex() == at and page.sheet_chosen[group.key] == (1500, 3000, "")
    # แผ่นที่ใช้: the size added by hand named like the plates of the stock, its feet converted from the mm
    col, row = page_mod.nesting.PLAN_HEADERS.index("แผ่นที่ใช้"), page._row_group.index(group)
    assert page.table.item(row, col).text() == "เพิ่มเอง 3มม. 4.92x9.84ฟุต 1500x3000"
    assert page.table.cellWidget(row, col).currentText() == "เพิ่มเอง 3มม. 4.92x9.84ฟุต 1500x3000 · ไม่มีในสต็อก"
    assert box.itemText(at) == page.table.cellWidget(row, col).currentText()
    others = [g for g in page.groups if g.key != group.key]
    assert all(not g.chosen for g in others)  # only the selected thickness changes
    page._sheet_chosen(0)  # automatic again
    assert not page._group().chosen and group.key not in page.sheet_chosen


def test_drawing_dialog_left_and_right(app):
    """Pieces drawn side by side: ซ้าย / ขวา in the ข้าง column (green = read from the layout), changed by hand."""
    from partlist_studio.core import dwg_io
    from partlist_studio.ui import theme
    from partlist_studio.ui.dialogs import SIDE_COL, DrawingImportDialog

    data = dwg_io.read_drawing(SAMPLES / "RRS-T-LR_left_right_pairs.dxf")
    dialog = DrawingImportDialog([data], dwg_io.DEFAULT_DENSITIES)
    cands = dialog.candidates[0]
    col, name = dialog._col(SIDE_COL), dialog._col("name")
    rows = {dialog.table.item(r, name).text(): r for r in range(dialog.table.rowCount())}
    left, right = rows["หูช้าง (ซ้าย)"], rows["หูช้าง (ขวา)"]
    assert dialog.table.item(left, col).text() == "ซ้าย (L)" and dialog.table.item(right, col).text() == "ขวา (R)"
    assert dialog.table.item(left, col).background().color() == theme.OK_BG
    assert "ชิ้นที่วางฝั่งซ้าย" in dialog.table.item(left, col).toolTip()
    assert dialog.table.item(rows["ข้างเฟรมบน"], col).text() == ""  # one above the other: no side
    assert dialog.table.itemDelegateForColumn(col) is dialog._side_delegate
    sides_drawn = [t.text() for t in dialog.preview.scene().items() if hasattr(t, "text") and t.text() in
                   ("ซ้าย L", "ขวา R")]
    assert sorted(sides_drawn) == ["ขวา R", "ซ้าย L"]
    dialog.table.item(right, col).setText("ซ้าย (L)")  # picked by hand: the name follows
    assert cands[right].part.name == "หูช้าง (ซ้าย)" and cands[right].side_source == dwg_io.SIDE_MANUAL
    dialog.table.item(right, name).setText("หูช้าง")  # the side taken out of the name
    assert dialog.table.item(right, col).text() == "" and not cands[right].part.side_source
    dialog.table.item(right, col).setText("ขวา (R)")
    dialog.accept()
    [(_d, parts)] = dialog.selected_parts()
    ears = [p for p in parts if p.part_no == "RRS-T-027"]
    assert [(p.name, p.qty, p.thickness) for p in ears] == [("หูช้าง (ซ้าย)", 1, 3), ("หูช้าง (ขวา)", 1, 3)]
    assert ears[0].drawing_box and ears[0].side_source.startswith(dwg_io.SIDE_FROM_LAYOUT)


def test_steel_stock_tab_and_laser_sheet_dropdown(window, app, monkeypatch):
    """สต็อกเหล็ก: the register gives the size, Express the balance (merged by code); counts become an AJ draft;
    the laser plan picks the plate in a drop-down of its row."""
    from partlist_studio.core import dwg_io, production
    from partlist_studio.core.stock import StockItem, StockList
    from partlist_studio.ui.pages import nesting as page_mod
    from partlist_studio.ui.pages import steel as steel_page

    state = window.state
    express = StockList(items=[StockItem(code="01-B00 -0103", name="เหล็กแผ่นดำ 3 มม.4x8ฟุต", unit="แผ่น", on_hand=6)],
                        source="express")
    state.add_stock_source("Express: express.csv", express)
    tab = window.pages["stock"].steel
    tab.import_file(str(SAMPLES / "steel_stock_sample.xlsx"))
    merged = next(i for i in state.stock.items if i.code == "01-B00 -0103")
    assert merged is express.items[0] and merged.on_hand == 6  # the balance of Express …
    assert merged.extra["width_mm"] == 1219 and merged.material == "STEEL"  # … with the size of the register
    line = next(s for s in tab.lines if s.item is merged)
    assert line.counted and line.status == "พอ" and line.source == "Express: express.csv"
    other = next(s for s in tab.lines if s.item.code == "01-B00 -0105")
    assert not other.counted and other.status == "ยังไม่มียอด"
    tab.kind.setCurrentIndex(list(steel_page.KINDS).index("เหล็กแผ่น"))
    assert tab.table.rowCount() == 9
    tab.search.setText("5x10")
    assert {tab.table.item(r, 0).text() for r in range(tab.table.rowCount())} == {"01-B00 -0105", "01-B00 -0106"}
    tab.search.clear()
    row = next(r for r, s in enumerate(tab._shown) if s.item.code == "01-B00 -0105")
    tab.table.selectRow(row)
    monkeypatch.setattr(steel_page.QtyDialog, "exec", lambda d: (d.spins[0].setValue(4), 1)[1])
    tab.make_doc("AJ")
    doc = state.ledger.docs[-1]
    assert (doc.doc_type, doc.status, doc.lines[0].code, doc.lines[0].qty) == ("AJ", "ร่าง", "01-B00 -0105", 4)
    state.post_doc(doc)
    assert next(s for s in tab.lines if s.item.code == "01-B00 -0105").on_hand == 4  # counted: a balance now

    # laser plan: a drop-down in the แผ่นที่ใช้ column of the 3 mm row
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.flats.add_parts(parts)
    state.jobs.append(production.job_from_parts("SO6910-030", parts, 2, None, False))
    state.save_jobs()
    page = window.pages["nesting"]
    page.source.setCurrentIndex(page.source.findData(page_mod.SRC_JOBS))
    page.run()
    row = next(r for r, g in enumerate(page._row_group) if g.thickness == 3)
    col = page_mod.nesting.PLAN_HEADERS.index("แผ่นที่ใช้")
    box = page.table.cellWidget(row, col)
    assert box is not None and box.currentIndex() == 0 and "(อัตโนมัติ)" in box.currentText()
    labels = [box.itemText(i) for i in range(box.count())]
    assert any(t.startswith("01-B00 -0103 ") and "คงเหลือ 6 แผ่น" in t for t in labels)
    at = next(i for i in range(box.count()) if (box.itemData(i) or ("", "", ""))[2] == "01-B00 -0105")
    box.setCurrentIndex(at)
    box.activated.emit(at)
    group = next(g for g in page.groups if g.thickness == 3)
    assert group.chosen and group.sheet_code == "01-B00 -0105" and page.sheet_chosen[group.key][2] == "01-B00 -0105"
    new_box = page.table.cellWidget(page._row_group.index(group), col)
    assert new_box.itemData(new_box.currentIndex())[2] == "01-B00 -0105"


def test_laser_plan_dropdown_on_every_row(window, app):
    """Every row of the plan has its drop-down: the first one the main sheet, the next ones the sheet of the
    parts too big for it (only the sizes they fit on)."""
    from partlist_studio.core import laser, nesting
    from partlist_studio.core.stock import StockItem, StockList
    from partlist_studio.ui.pages import nesting as page_mod

    state = window.state
    state.add_stock_source("Express: plates.csv", StockList(items=[
        StockItem(code="01-B00-0003", name="เหล็กแผ่นดำ 3 มม. 4x8 ฟุต", spec="3 มม.", unit="แผ่น", on_hand=7),
        StockItem(code="01-B00-0005", name="เหล็กแผ่นดำ 3 มม. 5x10 ฟุต", spec="3 มม.", unit="แผ่น", on_hand=2),
        StockItem(code="01-B00-0007", name="เหล็กแผ่นดำ 3 มม. 5x20 ฟุต", spec="3 มม.", unit="แผ่น", on_hand=1)],
        source="express"))

    def box(w, h):
        return [[(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]]

    page = window.pages["nesting"]
    page.demand = laser.Demand(parts=[
        nesting.NestPart("s", "RRS-T-019", "ฝาข้าง", "SS400", 3, 400, 300, 12, outline=box(400, 300)),
        nesting.NestPart("b", "RRS-T-020", "พื้นกระบะ", "SS400", 3, 1300, 2000, 1, outline=box(1300, 2000))])
    page._lay_out(page.laser_params())
    col = page_mod.nesting.PLAN_HEADERS.index("แผ่นที่ใช้")
    assert page.table.rowCount() == 2 and [page.table.item(r, 3).text() for r in (0, 1)] == ["01-B00-0003",
                                                                                           "01-B00-0005"]
    main, over = page.table.cellWidget(0, col), page.table.cellWidget(1, col)
    assert main is not None and over is not None and over is not main
    assert "(อัตโนมัติ – ชิ้นใหญ่เกินแผ่นหลัก)" in over.currentText()
    codes = [over.itemData(i)[2] for i in range(1, over.count())]
    assert codes == ["01-B00-0005", "01-B00-0007"]  # 4x8 is too small for พื้นกระบะ: not offered
    at = codes.index("01-B00-0007") + 1
    over.setCurrentIndex(at)
    over.activated.emit(at)
    group = page.groups[0]
    assert [c for _s, c, _n, _k in group.sheet_counts()] == ["01-B00-0003", "01-B00-0007"]
    assert page.sheet_chosen[group.key] == (1219.2, 2438.4, "01-B00-0003")  # the main sheet stays
    assert page.table.item(1, 3).text() == "01-B00-0007"
    new = page.table.cellWidget(1, col)
    assert new.itemData(new.currentIndex())[2] == "01-B00-0007" and new.itemText(0).startswith("อัตโนมัติ")
    new.setCurrentIndex(0)
    new.activated.emit(0)  # automatic again
    assert group.key not in page.sheet_overflow and page.table.item(1, 3).text() == "01-B00-0005"


def test_drawing_dialog_tick_all_and_many_rows(app):
    """เลือกทั้งหมด ticks / unticks every row of the drawing; ticking one of several selected rows ticks them all."""
    from PySide6.QtCore import QItemSelectionModel, Qt

    from partlist_studio.core import dwg_io
    from partlist_studio.ui.dialogs import DrawingImportDialog

    dialog = DrawingImportDialog([dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")],
                                 dwg_io.DEFAULT_DENSITIES)
    cands, table = dialog.candidates[0], dialog.table
    assert dialog.check_all.checkState() == Qt.Checked and dialog.tick_count.text().startswith("ติ๊กเพิ่ม 5 จาก 5")
    dialog.check_all.click()  # everything out
    assert not any(c.selected for c in cands) and dialog.check_all.checkState() == Qt.Unchecked
    for r in (1, 2, 3):
        table.selectionModel().select(table.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    table.item(2, 0).setCheckState(Qt.Checked)  # one tick in the selection: all three
    assert [c.selected for c in cands] == [False, True, True, True, False]
    assert dialog.check_all.checkState() == Qt.PartiallyChecked and "3 จาก 5" in dialog.tick_count.text()
    dialog.untick_btn.click()
    assert not any(c.selected for c in cands)
    dialog.tick_btn.click()
    dialog.invert_btn.click()  # the selected rows only
    assert [c.selected for c in cands] == [False, False, False, False, False]
    table.clearSelection()
    dialog.invert_btn.click()  # no selection: the whole drawing
    assert all(c.selected for c in cands) and dialog.check_all.checkState() == Qt.Checked
    table.horizontalHeader().sectionClicked.emit(0)  # the header of the เพิ่ม column: all out
    assert not any(c.selected for c in cands)
    table.item(4, 0).setCheckState(Qt.Checked)  # a row outside the selection: only that one
    dialog.accept()
    [(_d, parts)] = dialog.selected_parts()
    assert [p.part_no for p in parts] == ["RRS-T-005"]
    assert "เลือกแล้ว 1 รายการ" in dialog.summary.text()


def test_command_palette_shortcuts_and_session(window, app, tmp_path):
    """Ctrl+K finds every page, tab, menu command and button; Ctrl+0…6 go to the steps; the window comes back
    on the page it was left; recent files."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from partlist_studio.core.models import Part
    from partlist_studio.ui.palette import CommandPalette, rank

    cmds = window.commands()
    titles = {c.title for c in cmds}
    assert {"ไปหน้า Part List", "Min / Max & เตือนสั่งซื้อ", "คำนวณแผนตัด", "บันทึก"} <= titles
    assert rank(cmds, "min max")[0].title == "Min / Max & เตือนสั่งซื้อ"
    rank(cmds, "min max")[0].run()
    assert window.current_page() == "stock" and window.pages["stock"].tabs.currentIndex() == 2
    google = [c for c in rank(cmds, "part list google") if c.title.startswith("⬆")]
    assert google and "Part List" in google[0].detail
    palette = CommandPalette(cmds, window)
    palette.input.setText("คิวเลเซอร์")
    assert palette.list.count() and palette.list.currentRow() == 0
    QTest.keyClick(palette.input, Qt.Key_Down)
    assert palette.list.currentRow() == 1
    QTest.keyClick(palette.input, Qt.Key_Return)
    assert palette.chosen is not None and palette.chosen.title == palette.list.item(1).data(Qt.UserRole).title

    from PySide6.QtGui import QKeySequence, QShortcut

    keys = {s.key().toString(): s for s in window.findChildren(QShortcut)}  # (a test window is never active)
    keys["Ctrl+4"].activated.emit()
    assert window.current_page() == "nesting"
    keys["Ctrl+0"].activated.emit()
    assert window.current_page() == "dashboard"
    assert keys[QKeySequence(QKeySequence.Find).toString()] is not None

    window.go("production")
    window.save_session()
    other = type(window)(window.state)
    other.restore_session()
    assert other.current_page() == "production"
    other.state.dirty = False
    other.deleteLater()

    window.state.partlist.parts = [Part(part_no="RRS-T-001", name="เฟรมบน", qty=1)]
    path = tmp_path / "job.rrspl"
    window.state.path = str(path)
    assert window.actions.save()
    assert window.actions.recent_files() == [str(path)]
    window._fill_recent()
    assert [a.text() for a in window.recent_menu.actions()] == ["job.rrspl"]


def test_stock_search_sort_and_small_screen_layouts(window, app):
    """The stock list is searched and sorted without changing the stock; rows removed through the search are
    the right ones; the laser queue buttons wait for a program; the drawing status boxes are kept."""
    from PySide6.QtCore import Qt

    from partlist_studio.core import dwg_io
    from partlist_studio.core.stock import StockList
    from partlist_studio.ui.widgets import FlowLayout

    page = window.pages["stock"]
    page.set_stock(StockList.from_file(SAMPLES / "store_stock.csv"), "store_stock.csv")
    items = list(window.state.stock.items)
    page.stock_search.setText("SUS")
    shown = page.stock_proxy.rowCount()
    assert 0 < shown < len(items) and page.source_label.text().startswith(f"พบ {shown} จาก {len(items)}")
    code = page.stock_proxy.index(0, 0).data()
    page.stock_view.selectRow(0)
    page._remove_items()
    assert code not in {i.code for i in window.state.stock.items}
    assert len(window.state.stock.items) == len(items) - 1
    page.stock_search.clear()
    page.stock_view.sortByColumn(0, Qt.DescendingOrder)
    codes = [page.stock_proxy.index(r, 0).data() for r in range(page.stock_proxy.rowCount())]
    assert codes == sorted(codes, reverse=True)
    assert [i.code for i in window.state.stock.items] == [i.code for i in items if i.code != code]  # untouched
    assert page.tabs.tabText(2) == "Min / Max && เตือนสั่งซื้อ"  # shows as one '&', not an underlined letter

    nest = window.pages["nesting"]
    assert all(not b.isEnabled() for b in nest._queue_one)  # nothing in the queue: nothing to act on

    box = QtWidgets.QWidget()
    flow = FlowLayout(box)
    for _ in range(6):
        b = QtWidgets.QPushButton("ปุ่มทดสอบยาว ๆ")
        b.setFixedWidth(150)
        flow.addWidget(b)
    assert flow.heightForWidth(400) > flow.heightForWidth(1200)  # wraps on a narrow window

    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    window.state.partlist.drawings.append(dwg_io.drawing_record(data, 5, []))
    drawings = window.pages["drawings"]
    drawings.refresh()
    combo = drawings.table.cellWidget(0, drawings.table.columnCount() - 1)
    drawings.refresh()
    assert drawings.table.cellWidget(0, drawings.table.columnCount() - 1) is combo  # kept, not stacked up
    combo.setCurrentText("อนุมัติแล้ว")
    assert window.state.partlist.drawings[0].status == "อนุมัติแล้ว"


def test_laser_layout_by_hand_on_sheet_sizes_added_by_hand(window, app, monkeypatch):
    """แผ่นขนาดที่เพิ่มเอง: เพิ่มชิ้นลงที่ว่าง opens the layout editor - pieces added automatically or one by one by
    hand, moved and turned to any angle; the plan and then the program take the layout. Sizes typed in feet."""
    from PySide6.QtCore import Qt

    from partlist_studio.core import dwg_io, laser, nesting, production
    from partlist_studio.ui.pages import nesting as page_mod
    from partlist_studio.ui.pages import sheet_editor

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.flats.add_parts(parts)
    state.jobs.append(production.job_from_parts("SO6910-060", parts, 1, None, False))
    state.save_jobs()

    def sizes(dialog):  # 1000 x 4 ฟุต typed in feet: 1219.2 มม.
        dialog._add(1000, 1000, 0, "เศษแผ่น")
        dialog.table.item(dialog.table.rowCount() - 1, 1).setText("4 ฟุต")
        assert dialog.table.item(dialog.table.rowCount() - 1, 4).text() == "3.28 x 4"
        return 1

    monkeypatch.setattr(page_mod.SheetSizesDialog, "exec", sizes)
    page = window.pages["nesting"]
    page.edit_sheet_sizes()
    assert state.settings.custom_sheets[-1][:2] == (1000, 1219.2)
    page.source.setCurrentIndex(page.source.findData(page_mod.SRC_JOBS))
    page.run()
    group = next(g for g in page.groups if g.thickness == 3)
    custom = next(o for o in group.options if o[3].startswith(nesting.CUSTOM))
    page._sheet_picked(group.key, (custom[0], custom[1], ""))
    group = next(g for g in page.groups if g.key == group.key)
    page.table.selectRow(page._row_group.index(group))
    before = len(group.sheets[0].placements)

    def lay_out(editor):
        assert editor.flat_table.rowCount() and editor.ok.isEnabled()
        rows = editor.flat_table.rowCount()
        editor.check_all.click()  # เลือกทั้งหมด
        assert len(editor.checked()) == rows and editor.check_all.checkState() == Qt.Checked
        editor.flat_table.item(rows - 1, 0).setCheckState(Qt.Unchecked)  # one taken out: partly (or none)
        assert len(editor._rows_ticked()) == rows - 1
        assert editor.check_all.checkState() == (Qt.PartiallyChecked if rows > 1 else Qt.Unchecked)
        editor._header_clicked(0)  # the เพิ่ม header ticks all again
        assert len(editor.checked()) == rows
        code = editor._shown_flats[0].code
        editor.search.setText(code)  # a search keeps the ticks
        editor.search.setText("")
        assert len(editor.checked()) == rows and f"ติ๊ก {rows} จาก {rows}" in editor.tick_count.text()
        editor.check_all.click()  # none
        assert editor.check_all.checkState() == Qt.Unchecked and not editor._ticked
        editor.flat_table.item(0, 0).setCheckState(Qt.Checked)
        editor.flat_table.item(0, 2).setText("2")
        editor.add_checked()  # automatically, in the free space
        assert len(editor.sheet.placements) == before + 2
        editor.manual.setChecked(True)
        editor.flat_table.item(0, 2).setText("1")
        editor.add_checked()  # by hand: one click on the sheet
        assert editor.pending
        editor.drop_at(800, 1000)
        new = editor.items[-1]
        new.setSelected(True)
        editor.angle.setValue(30)
        editor._angle_typed()
        assert editor.problems == {} and editor.ok.isEnabled()
        editor.items[-1].setSelected(True)
        editor.nudge(-800, 0)  # onto the other pieces / off the sheet: cannot be saved
        assert editor.problems and not editor.ok.isEnabled()
        editor.undo_last()
        assert editor.ok.isEnabled()
        return 1

    monkeypatch.setattr(sheet_editor.SheetEditor, "exec", lay_out)
    page.fill_plan()
    group = next(g for g in page.groups if g.key == group.key)
    placed = group.sheets[0].placements
    assert len(placed) == before + 3
    extra = [p for p in group.parts if p.key.startswith(laser.EXTRA_KEY)]
    assert len(extra) == 1 and extra[0].qty == 3
    assert nesting.placement_angle(placed[-1]) == 30 and (placed[-1].x + placed[-1].w / 2) == pytest.approx(800)

    page.make_programs()
    prog = next(p for p in state.cut_queue.programs if p.sheet_name.startswith(nesting.CUSTOM) and p.thickness == 3)
    assert prog.placements[-1]["angle"] == 30 and prog.pieces == before + 3
    page.programs.selectRow(page._programs.index(prog))

    def turn_all(editor):
        for item in editor.items:
            item.setSelected(True)
        editor.repack()  # every piece again automatically
        assert all(nesting.placement_angle(p) in (0, 90) for p in editor.sheet.placements)
        return 1

    monkeypatch.setattr(sheet_editor.SheetEditor, "exec", turn_all)
    page.fill_program()
    assert all("angle" not in raw for raw in prog.placements) and "จัดวางเอง" in prog.note


def test_mobile_page_pairs_a_phone_and_confirms_its_work(window, app, monkeypatch, tmp_path):
    import json
    import ssl
    import threading
    import urllib.request

    from PySide6.QtCore import QEventLoop, QTimer

    from partlist_studio.core.models import Part
    from partlist_studio.core.production import job_from_parts
    from partlist_studio.core.stock import StockItem, StockList

    state = window.state
    state.add_stock_source("ไฟล์นับสต๊อค", StockList(items=[StockItem(code="RRS-T-022-L-84", name="เสาหลัง(ซ้าย) 84",
                                                                        unit="ต้น", on_hand=4)], has_quantities=True))
    state.catalog.set_location("RRS-T-022-L-84", "P-POST-04")
    state.jobs = [job_from_parts("SO6910-015", [Part(item_no="1", part_no="RRS-T-022-L-84", name="เสาหลัง(ซ้าย) 84",
                                                     qty=1)], 2, state.stock)]
    state.save_jobs()
    window.go("mobile")
    page = window.pages["mobile"]
    hub = window.mobile_hub
    hub.set_options(port=0, http_port=0)
    page.toggle()
    assert hub.running and "เปิดอยู่" in page.status.text() and not page.qr.pixmap().isNull()
    assert len(page.code.text().replace(" ", "")) == 8
    from PySide6.QtTest import QTest

    for _ in range(100):  # the pictures of the Part Lists are read between the events of the program, then it rests
        if not hub._warming.isActive():
            break
        QTest.qWait(30)
    assert not hub._warming.isActive()
    ctx = ssl.create_default_context(cafile=str(hub.folder / "certs" / "ca.pem"))
    result = {}

    def phone():  # a phone on the Wi-Fi: pair, count, report a problem
        def post(path, body, token=""):
            req = urllib.request.Request(f"https://127.0.0.1:{hub.server.port}/api/{path}", json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, context=ctx, timeout=10) as res:
                return json.loads(res.read())

        try:
            token = post("pair", {"code": hub.service.pair_code, "name": "แอน 2", "role": "store"})["token"]
            post("count", {"lines": [{"code": "RRS-T-022-L-84", "counted": 6}]}, token)
            post("problem", {"text": "เครื่องพับเสีย", "job_no": "SO6910-015", "index": 0, "step": "ตัด"}, token)
            result["ok"] = True
        except Exception as e:  # noqa: BLE001
            result["error"] = repr(e)

    thread = threading.Thread(target=phone)
    thread.start()
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: None if thread.is_alive() else loop.quit())
    timer.start(20)
    QTimer.singleShot(20000, loop.quit)
    loop.exec()  # the phone's calls run on this (main) thread
    timer.stop()
    thread.join(5)
    assert result.get("ok"), result
    app.processEvents()
    assert page.devices.rowCount() == 1 and page.inbox.rowCount() == 2
    nav = [window.nav.item(r).text() for r in range(window.nav.count())]
    assert any(t.endswith("มือถือ & AR  (2)") for t in nav)
    page.tabs.setCurrentIndex(2)
    count_row = next(r for r in range(page.inbox.rowCount()) if page.inbox.item(r, 1).text() == "นับสต็อก")
    page.inbox.selectRow(count_row)
    assert page.lines.rowCount() == 1 and page.lines.item(0, 5).text() == "+2"
    page.confirm_post()
    item = next(i for i in state.stock.items if i.code == "RRS-T-022-L-84")
    assert item.on_hand == 6 and any(d.doc_type == "AJ" and d.status == "บันทึกแล้ว" for d in state.ledger.docs)
    page.inbox.selectRow(0)
    assert page.solve_btn.isEnabled() and not page.confirm_btn.isEnabled()  # the problem left
    page.solve()
    nav = [window.nav.item(r).text() for r in range(window.nav.count())]
    assert page.inbox.rowCount() == 0 and "▯   มือถือ & AR" in nav  # nothing waits: no number on the menu
    # store map from the shelf locations, labels to print
    page.tabs.setCurrentIndex(3)
    page.auto_racks()
    assert page.racks.item(0, 0).text() == "P-POST"
    page.racks.item(0, 5).setText("2")  # levels
    page.racks.item(0, 6).setText("4")  # slots per level
    rack = hub.service.data.store_map.racks[0]
    assert (rack.levels, rack.slots) == (2, 4)
    labels = page.location_labels()
    assert len(labels) == 8 and labels[3][0] == "RRS1|L|P-POST-04" and "ชั้นที่ 1" in labels[3][2]
    out = tmp_path / "labels.pdf"
    monkeypatch.setattr("partlist_studio.ui.pages.mobile.QFileDialog.getSaveFileName", lambda *a, **k: (str(out), ""))
    page.print_labels()
    assert out.stat().st_size > 2000
    page.toggle()
    assert not hub.running and "ปิดอยู่" in page.status.text()


def test_mobile_page_online_link_from_outside(window, app, monkeypatch):
    """ใช้จากนอกโรงงาน: a link of my own (Tailscale Funnel …) - the phones learn it (hello), the QR can show it, and the
    pairing code goes into it only when pairing from outside is allowed."""
    import time

    from partlist_studio.core import tunnel as tunnels
    from partlist_studio.ui.pages import mobile as page_mod

    window.go("mobile")
    page = window.pages["mobile"]
    hub = window.mobile_hub
    hub.set_options(port=0, http_port=0)
    page.online_mode.setCurrentIndex(page.online_mode.findData(tunnels.OWN))
    assert hub.option("online_mode") == tunnels.OWN and page.online_url.isVisibleTo(page)
    assert not page.online_token.isVisibleTo(page)
    page.online_url.setText("pc-office.tailnet-abc.ts.net/")
    page.toggle_online()  # starts the server too
    app.processEvents()
    assert hub.running and hub.online and hub.online_url() == "https://pc-office.tailnet-abc.ts.net"
    assert hub.service.online_url == hub.online_url() and "ออนไลน์" in page.online_status.text()
    at = page.address.findData(page_mod.ONLINE)
    assert at >= 0
    page.address.setCurrentIndex(at)
    assert page._link() == "https://pc-office.tailnet-abc.ts.net/"  # no pairing code: pair on the Wi-Fi first
    page.remote_pair.setChecked(True)
    assert page._link().endswith(f"#pair={hub.service.pair_code}") and page.qr.toolTip() == page._link()
    page.remote_pair.setChecked(False)
    # a quick tunnel's long link gets a short one to send (is.gd) - the phones see both
    monkeypatch.setattr(page_mod.tunnels, "shorten", lambda url: "https://is.gd/RRSabc")
    hub.set_options(online_mode=tunnels.QUICK)
    hub.reshorten()
    for _ in range(100):
        app.processEvents()
        if hub.short_url:
            break
        time.sleep(0.02)
    assert hub.short_url == "https://is.gd/RRSabc" and hub.service.online_short == hub.short_url
    assert page._link() == "https://is.gd/RRSabc" and "is.gd/RRSabc" in page.online_status.text()
    # เชิญเครื่องใหม่: one link for one phone, shortened, in a message to paste in LINE
    from PySide6.QtGui import QGuiApplication

    from partlist_studio.ui.invite_dialog import InviteDialog

    assert page.invite_btn.isEnabled()
    monkeypatch.setattr(page_mod.tunnels, "shorten", lambda url: "https://is.gd/INV1" if "?pair=" in url else "")
    dlg = InviteDialog(window.state, hub, page)
    dlg.role.setCurrentIndex(dlg.role.findData("store"))
    dlg.name.setText("แอน 2")
    dlg.make()
    code = dlg.code
    assert hub.service.invite(code)["role"] == "store" and dlg.link == f"https://pc-office.tailnet-abc.ts.net/?pair={code}"
    for _ in range(100):
        app.processEvents()
        if "is.gd/INV1" in dlg.message.toPlainText():
            break
        time.sleep(0.02)
    text = dlg.message.toPlainText()
    assert "https://is.gd/INV1" in text and "สโตร์" in text and "(แอน 2)" in text and "1 เครื่อง" in text
    dlg.copy()
    assert QGuiApplication.clipboard().text() == text
    dlg.cancel_invite()
    assert hub.service.invite(code) is None and not dlg.result.isVisibleTo(dlg)
    dlg.done(0)
    hub.set_options(online_mode=tunnels.OWN)
    page.toggle_online()  # off again: the phones stop seeing the link
    app.processEvents()
    assert not hub.online and hub.service.online_url == "" and page.address.findData(page_mod.ONLINE) < 0
    hub.stop()


def test_laser_add_sheets_each_size_a_new_row(window, app, monkeypatch):
    """+ เพิ่มแผ่น: sheets of several sizes (at most 20 at a time) for the material/thickness of the row - each size
    a new row of the plan with its own drop-down (change the count, take it out)."""
    from partlist_studio.core import dwg_io, production
    from partlist_studio.ui.pages import nesting as page_mod

    state = window.state
    data = dwg_io.read_drawing(SAMPLES / "RRS-T-SET_frame_parts.dxf")
    parts = [c.part for c in dwg_io.drawing_to_candidates(data)]
    state.flats.add_parts(parts)
    state.jobs.append(production.job_from_parts("SO6910-023", parts, 1, None, False))
    state.save_jobs()
    state.settings.custom_sheets = [(2121.0, 2533.0, 0.0, ""), (2333.0, 2440.0, 0.0, "")]
    page = window.pages["nesting"]
    page.source.setCurrentIndex(page.source.findData(page_mod.SRC_JOBS))
    page.run()
    row = next(r for r, g in enumerate(page._row_group) if g.thickness == 3)
    page.table.selectRow(row)
    assert page.add_sheets_btn.isEnabled()

    def choose(dialog):
        def size(combo, w, h):
            combo.setCurrentIndex(next(i for i in range(combo.count())
                                       if combo.itemData(i)[:2] == (w, h) and not combo.itemData(i)[2]))
        size(dialog.table.cellWidget(0, 0), 2121, 2533)
        dialog.table.cellWidget(0, 1).setValue(2)
        dialog.add_row()
        size(dialog.table.cellWidget(1, 0), 2333, 2440)
        dialog.table.cellWidget(1, 1).setValue(19)
        assert not dialog.ok.isEnabled() and "เกิน 20" in dialog.total.text()  # 21 sheets: too many at a time
        dialog.table.cellWidget(1, 1).setValue(3)
        assert dialog.ok.isEnabled() and dialog.total.text() == "รวม 5 แผ่น"
        return 1

    monkeypatch.setattr(page_mod.AddSheetsDialog, "exec", choose)
    page.add_sheets()
    group = next(g for g in page.groups if g.thickness == 3)
    first = page._row_group.index(group)
    sizes = [c[0] for c in group.sheet_counts()]
    assert sizes[:2] == ["2121x2533", "2333x2440"]  # a row each, before the rest
    col = page_mod.nesting.PLAN_HEADERS.index("แผ่นที่ใช้")
    box = page.table.cellWidget(first + 1, col)
    assert box.currentText() == "เพิ่มเอง 3มม. 7.65x8ฟุต 2333x2440 · เพิ่มเอง 3 แผ่น"
    assert page.table.item(first + 1, 2).text() == "เพิ่มเอง 3มม. 7.65x8ฟุต 2333x2440"
    # บันทึกการจัดวาง on one size: the other sheets added with it (empty ones too) stay in the plan
    monkeypatch.setattr(page_mod.SheetEditor, "exec", lambda self: 1)
    page.table.selectRow(first)
    page.fill_plan()
    group = next(g for g in page.groups if g.thickness == 3)
    counts = {s: n for s, _c, _name, n in group.sheet_counts()}
    assert counts["2121x2533"] == 2 and counts["2333x2440"] == 3
    first = page._row_group.index(group)
    assert page.table.cellWidget(first + 1, col).currentText().endswith("เพิ่มเอง 3 แผ่น")
    monkeypatch.setattr(page_mod.QInputDialog, "getInt", lambda *a, **k: (1, True))
    page._extra_picked(group, 1, "count")  # 3 -> 1 sheet
    group = next(g for g in page.groups if g.thickness == 3)
    assert page.sheet_extra[group.key] == [(2121.0, 2533.0, "", 2), (2333.0, 2440.0, "", 1)]
    page._extra_picked(group, 0, "remove")
    group = next(g for g in page.groups if g.thickness == 3)
    assert [e[:2] for e in page.sheet_extra[group.key]] == [(2333.0, 2440.0)]
    assert group.sheet_counts()[0][0] == "2333x2440"


def test_express_outbox_card(window, app, tmp_path, monkeypatch):
    """ส่งเข้า Express: saved documents without an Express number are listed; typing the number takes them off."""
    from partlist_studio.core.movements import DocLine
    from partlist_studio.core.stock import StockItem, StockList

    state = window.state
    state.add_stock_source("Express: items.xlsx", StockList(items=[StockItem(code="ST69-0001", name="กระดาษทราย",
                                                                             unit="แผ่น", on_hand=40)]))
    doc = state.ledger.new_doc("OU", [DocLine("ST69-0001", "กระดาษทราย", 15, "แผ่น")], remark="ช่างท๊อปฟู")
    state.post_doc(doc)
    page = window.pages["express"]
    app.processEvents()
    assert page.outbox_table.rowCount() == 1 and page.outbox_table.item(0, 2).text() == doc.doc_no
    assert "OU 1 ใบ" in page.outbox_info.text()
    out = tmp_path / "to_express.xlsx"
    monkeypatch.setattr(window.actions, "save_path", lambda *a, **k: str(out))
    page.export_outbox()
    assert out.is_file()
    page.outbox_table.item(0, 8).setText("OU6900001")
    app.processEvents()
    assert doc.express_no == "OU6900001" and page.outbox_table.rowCount() == 0


def test_express_bot_dialog_types_and_asks_the_number(window, app, monkeypatch):
    """คีย์เข้า Express อัตโนมัติ: the dialog types the ticked documents (a stand-in keyboard here), stops before saving and
    takes the Express number."""
    import time

    from partlist_studio.core import express_bot as bot
    from partlist_studio.core.movements import DocLine
    from partlist_studio.ui import express_bot_dialog as dlg_mod

    state = window.state
    doc = state.ledger.new_doc("OU", [DocLine("ST69-0001", "กระดาษทราย", 15, "แผ่น")], remark="ช่างท๊อปฟู",
                               department="ST01")
    state.post_doc(doc)

    class Fake(bot.Output):
        typed = []

        def activate(self, title):
            return True

        def text(self, text, paste=False):
            self.typed.append(text)

        def key(self, name, times=1):
            self.typed.append("{" + name + "}")

    monkeypatch.setattr(dlg_mod.QInputDialog, "getText", staticmethod(lambda *a, **k: ("OU6900001", True)))
    asked = []
    monkeypatch.setattr(dlg_mod.QMessageBox, "question", staticmethod(lambda *a, **k: dlg_mod.QMessageBox.Yes))
    d = dlg_mod.ExpressBotDialog(state, [doc], window, output_factory=Fake)
    d.ask_saved = lambda label: "saved"
    d.ask_confirm = lambda doc_no, q: asked.append((q, d.confirm_text(doc_no, q))) or True
    d.countdown_s = 0
    d.delay.setValue(0)
    for e in d.tpl_edits["OU"].values():  # no waits in the test
        e.setPlainText(e.toPlainText().replace("{WAIT 1200}", "").replace("{WAIT 600}", "").replace("{WAIT 400}", "")
                       .replace("{WAIT 300}", "").replace("{WAIT 200}", ""))
    assert "พิมพ์  “ST69-0001”" in d.preview.toPlainText()
    d.start()
    deadline = time.monotonic() + 10
    while d.worker is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert d.worker is None
    # เลขที่เอกสาร first (Enter keeps Express's number), วันที่, สำหรับแผนก left empty, หมายเหตุ = job + แผนก
    assert Fake.typed[:2] == ["{F4}", "{ENTER}"] and Fake.typed[3:6] == ["{ENTER}", "{ENTER}", "ST01"]
    assert "ช่างท๊อปฟู" not in Fake.typed and "ST69-0001" in Fake.typed and "15" in Fake.typed
    assert doc.express_no == "OU6900001" and doc.keyed_at and not doc.key_partial
    assert any("หน้าจอเอกสารชนิดนี้" in q for q, _t in asked)  # the {CONFIRM} before the new-document key
    tone, body = asked[0][1]  # the box over Express: which window, which screen, what is typed
    assert "ST01" in body and "1 รายการ" in body and "OU - จ่ายสินค้าใช้ภายใน" in body and tone == "check"
    # the title of the window says the screen: right one = green, another one = the run stops before typing
    Fake.title = lambda self: "Express Accounting - OU - จ่ายสินค้าใช้ภายใน"
    d.worker = type("W", (), {"out": Fake()})()
    tone, body = d.confirm_text(doc.doc_no, "?")
    assert tone == "go" and "ถูกต้อง" in body
    d.worker = None
    # the boxes are on top of every window (over Express), the one at {STOP} leaves the keyboard to Express
    box = dlg_mod.OnTopPrompt("t", "b", [("saved", "a", "primary"), ("stop", "c", "")], focus=False, place="corner")
    assert box.windowFlags() & dlg_mod.Qt.WindowStaysOnTopHint and box.testAttribute(dlg_mod.Qt.WA_ShowWithoutActivating)
    dlg_mod.QTimer.singleShot(50, lambda: box.buttons["saved"].click())
    assert box.ask() == "saved"
    box = dlg_mod.OnTopPrompt("t", "b", [("yes", "a", "primary"), ("no", "c", "")])
    dlg_mod.QTimer.singleShot(50, box.reject)
    assert box.ask() == "no"  # closed = the last button
    # the keying dialog is modal (exec): a box apart from it was blocked by it - on top but deaf to clicks, with no
    # way to close it. The box is modal itself (above the dialog, it takes the clicks) and has a close button (×)
    from PySide6.QtGui import QGuiApplication

    d.setWindowModality(dlg_mod.Qt.ApplicationModal)
    d.show()
    box = dlg_mod.OnTopPrompt("t", "b", [("saved", "a", "primary"), ("stop", "c", "")], focus=False, place="corner")
    seen = {}

    def look():
        seen["modal"] = QGuiApplication.modalWindow() is box.windowHandle()
        seen["close"] = bool(box.windowFlags() & dlg_mod.Qt.WindowCloseButtonHint)
        box.close()  # the × of its title bar

    dlg_mod.QTimer.singleShot(50, look)
    assert box.ask() == "stop" and seen == {"modal": True, "close": True}
    d.depts_edit.setText("ST01, 08 ACC")
    assert d._read_options().departments == ["ST01", "08", "ACC"]
    assert "ได้เลขที่" in d.log.toPlainText()
    assert "OU" in json.loads(state.settings.get(dlg_mod.SETTINGS_KEY))["templates"]
    d.close()


def test_sign_in_users_and_roles(window, app, monkeypatch):
    """ผู้ใช้และสิทธิ์: the first admin turns sign-in on; a PIN signs in; the role limits what can be done."""
    from partlist_studio.core import access
    from partlist_studio.ui import login_dialog as ld

    state = window.state
    assert not state.signin_on and "ยังไม่ได้ตั้งผู้ใช้" in window.user_btn.text()
    admin, code = state.users.add("นุ๊ก", ["admin"], "4821")
    ann, _ = state.users.add("แอน", ["store"], "7351")
    d = ld.LoginDialog(state, window)
    rows = [d.names.item(i).data(ld.Qt.UserRole) for i in range(d.names.count())]
    d.names.setCurrentRow(rows.index(ann.id))
    d.pin.setText("0000")
    d.sign_in()
    assert "PIN ไม่ถูกต้อง" in d.message.text() and state.actor.id != ann.id
    d.pin.setText("7351")
    d.sign_in()
    assert state.actor.id == ann.id and "แอน" in window.user_btn.text()
    assert not state.can(access.Perm.EXPRESS_KEY)
    errors = []
    monkeypatch.setattr(window.actions, "error", lambda title, text: errors.append(text))
    window.pages["express"].key_into_express()
    assert errors and "คีย์เข้า Express" in errors[-1]
    window.open_users()  # the store cannot manage users
    assert "จัดการผู้ใช้" in errors[-1]
    u = ld.UsersDialog(state, window)
    assert u.table.rowCount() == 2 and "user.sign_in" in u.audit_text.toPlainText()
    u.close()
    d.view_only()
    assert state.actor is access.VIEWER


def test_express_practice_with_examples(window, app, monkeypatch, tmp_path):
    """ฝึกคีย์ (ตัวอย่าง): example documents typed into Notepad - nothing of the program changes; the example file."""
    import time

    from partlist_studio.core import express_bot as bot
    from partlist_studio.ui import express_bot_dialog as dlg_mod
    from partlist_studio.ui.pages import express as express_page

    state = window.state
    before = (len(state.ledger.docs), len(state.ledger.movements))

    class Fake(bot.Output):
        typed = []

        def activate(self, title):
            Fake.window = title
            return True

        def text(self, text, paste=False):
            self.typed.append(text)

        def key(self, name, times=1):
            self.typed.append("{" + name + "}")

    monkeypatch.setattr(dlg_mod.QInputDialog, "getText", staticmethod(lambda *a, **k: ("PD0000526", True)))
    monkeypatch.setattr(dlg_mod.QMessageBox, "question", staticmethod(lambda *a, **k: dlg_mod.QMessageBox.Yes))
    from partlist_studio.core import express_out

    d = dlg_mod.ExpressBotDialog(state, express_out.example_docs(), window, output_factory=Fake, practice=True)
    assert d.window_edit.text() == "Notepad" and d.doc_list.count() == 4
    d.ask_saved = lambda label: "saved"
    d.ask_confirm = lambda doc_no, q: "โหมดฝึก" in d.confirm_text(doc_no, q)[1]
    steps = []
    d.ask_step = lambda doc_no, where, what: steps.append(what) or "doc"
    d.step_box.setChecked(True)
    d.countdown_s = 0
    import re

    for t in d.tpl_edits.values():  # no waits in the test
        for e in t.values():
            e.setPlainText(re.sub(r"\{WAIT \d+\}", "", e.toPlainText()))
    d.delay.setValue(0)
    d.start()
    deadline = time.monotonic() + 30
    while d.worker is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert d.worker is None and Fake.window == "Notepad" and "SO6700001 SET" in Fake.typed
    assert (len(state.ledger.docs), len(state.ledger.movements)) == before and "ฝึกเสร็จ" in d.status.text()
    assert steps[0] == "กด F4" and len(steps) == 4  # ทีละขั้น: asked once per document ("doc" = the rest of it)
    d.close()
    out = tmp_path / "example.xlsx"
    monkeypatch.setattr(window.actions, "save_path", lambda *a, **k: str(out))
    monkeypatch.setattr(express_page, "open_document", lambda p: None)
    window.pages["express"].example_file()
    import openpyxl

    assert {"รายการส่ง Express", "ตัวอย่าง-PD", "ตัวอย่าง-JU"} <= set(openpyxl.load_workbook(out).sheetnames)


def test_express_bot_reads_the_number_express_gave(window, app, monkeypatch, tmp_path):
    """After บันทึกใน Express แล้ว the keying dialog reads the number Express gave (its files, read only): the new
    last number of the type, put in the box of เลขที่ Express - the person checks it and presses OK."""
    import time
    from datetime import date

    from test_express_db import make_dbf

    from partlist_studio.core import express_bot as bot
    from partlist_studio.core.movements import DocLine
    from partlist_studio.ui import express_bot_dialog as dlg_mod

    folder = tmp_path / "ffff"
    folder.mkdir()
    make_dbf(folder / "ISINFO.DBF", [("THINAM", "C", 60, 0)], [["บริษัทตัวอย่าง จำกัด"]])
    head = [("DOCNUM", "C", 12, 0), ("DOCDAT", "D", 8, 0)]
    rows = [["PD0000544", date(2026, 11, 10)], ["PD0000545", date(2026, 11, 12)]]
    make_dbf(folder / "STCRDH.DBF", head, rows)
    state = window.state
    doc = state.ledger.new_doc("PD", [DocLine("RRS-A-012", "ราง 3 คู่หน้าเฟรมล่าง", 1, "ชิ้น")], job="JOB-001")
    state.post_doc(doc)

    class Fake(bot.Output):
        def activate(self, title):
            return True

        def text(self, text, paste=False):
            pass

        def key(self, name, times=1):
            pass

    asked = []
    monkeypatch.setattr(dlg_mod.QInputDialog, "getText",
                        staticmethod(lambda *a, **k: asked.append(a) or (a[4] if len(a) > 4 else "", True)))
    monkeypatch.setattr(dlg_mod.QMessageBox, "question", staticmethod(lambda *a, **k: dlg_mod.QMessageBox.Yes))
    d = dlg_mod.ExpressBotDialog(state, [doc], window, output_factory=Fake)
    d.data_folder.setText(str(folder))
    d._folder_changed()
    assert "บริษัทตัวอย่าง" in d.folder_note.text()

    def saved_in_express(label):  # the person saves: Express writes the new document
        make_dbf(folder / "STCRDH.DBF", head, [*rows, ["PD0000546", date(2026, 11, 13)]])
        return "saved"

    d.ask_saved = saved_in_express
    d.ask_confirm = lambda doc_no, q: True
    d.countdown_s = 0
    d.delay.setValue(0)
    d.start()
    deadline = time.monotonic() + 20
    while d.worker is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert d.worker is None and doc.express_no == "PD0000546"
    assert "อ่านจาก Express ได้ PD0000546" in asked[0][2] and asked[0][4] == "PD0000546"
    assert state.settings.get(dlg_mod.DATA_FOLDER_KEY) == str(folder)
    d.close()


def test_windows_fit_a_small_screen(window, app):
    """A laptop at 125-150 % leaves about 1280 x 670: the bottom buttons of a dialog went off the screen (เริ่มคีย์
    เข้า Express could not be pressed). A dialog wanting more than the screen scrolls its content, its last row of
    buttons stays on the screen; a page wanting more than the window scrolls in it."""
    from PySide6.QtCore import QSize

    from partlist_studio.core import express_out, laser
    from partlist_studio.core.models import Part
    from partlist_studio.ui import express_bot_dialog as bd
    from partlist_studio.ui import login_dialog as ld
    from partlist_studio.ui import widgets, work_dialogs as wd
    from partlist_studio.ui.pages import nesting as nest_page

    widgets.FIT_SCREEN = QSize(1024, 600)
    try:
        makes = {
            "keying": lambda: bd.ExpressBotDialog(window.state, express_out.example_docs(), window,
                                                 output_factory=lambda: None, practice=True),
            "users": lambda: ld.UsersDialog(window.state, window),
            "sign-in": lambda: ld.LoginDialog(window.state, window),
            "laser": lambda: nest_page.LaserSettingsDialog(laser.LaserParams(), window),
            "new code": lambda: wd.NewCodeDialog(window.state, "ฝาข้าง", window),
            "thickness": lambda: wd.ThicknessDialog([Part(name="a", thickness=3)], [0], 3, window),
            "material": lambda: wd.MaterialDialog([Part(name="a", material="Steel")], [0], window),
        }
        for name, make in makes.items():
            d = make()
            d.show()
            app.processEvents()
            assert d.width() <= 1024 and d.height() <= 600, (name, d.size())
            body = d.findChild(widgets.QWidget, "DialogBody")  # what scrolls: its buttons are reached by scrolling
            buttons = [b for b in d.findChildren(widgets.QPushButton)
                       if b.isVisible() and (body is None or not body.isAncestorOf(b))]
            assert buttons, name
            last = max(buttons, key=lambda b: b.mapTo(d, b.rect().bottomLeft()).y())
            assert last.mapTo(d, last.rect().bottomLeft()).y() <= d.height(), name  # the bottom button is on it
            d.close()
        keying = makes["keying"]()
        keying.show()
        app.processEvents()
        assert keying.property("_scrolled") and keying.run_btn.isVisible()
        keying.close()
    finally:
        widgets.FIT_SCREEN = None
    assert window.minimumWidth() <= 800 and window.minimumHeight() <= 500
    window.resize(1000, 600)
    for key in window.pages:
        window.go(key)
        app.processEvents()
        assert window.width() <= 1000 and window.height() <= 600, key  # the page scrolls, the window stays


def test_store_today_page_does_what_it_shows(window, app, monkeypatch):
    """งานวันนี้ของสโตร์: every tile opens its rows, the button goes to the right place, the badge counts the work."""
    from partlist_studio.core.models import Part
    from partlist_studio.core.production import job_from_parts
    from partlist_studio.core.stock import StockItem, StockList
    from partlist_studio.ui import item_dialogs
    from partlist_studio.ui.pages import mobile as mobile_mod

    state = window.state
    state.add_stock_source("ไฟล์นับสต๊อค", StockList(items=[
        StockItem(code="Q-1", name="เสา (ซ้าย)", unit="ต้น", on_hand=4), StockItem(code="Q-2", name="ปะกับ", unit="ชิ้น", on_hand=9)],
        has_quantities=True))
    job = job_from_parts("SO-T1", [Part(item_no="1", part_no="Q-1", name="เสา (ซ้าย)", qty=1),
                                   Part(item_no="2", part_no="Q-3", name="คาน", qty=1)], 2, state.stock, True)
    state.jobs = [job]
    make = next(p for p in job.parts if p.code == "Q-3")
    for step in make.route:
        job.record(make, step, make.to_make)
    state.save_jobs()
    window.go("today")
    page = window.pages["today"]
    page.refresh()
    s = window.mobile_hub.service
    phone, _t = s.pair(s.new_pair_code(role="store"), "แอน")
    sub = s.submit_doc(phone, "PD", [{"code": "Q-1", "qty": 1}])
    page.refresh()
    assert {k: d["count"] for k, d in page.data.items() if d["count"]}.keys() >= {"confirm", "pick", "receive", "place"}
    assert any("งานวันนี้ของสโตร์  (" in window.nav.item(r).text() for r in range(window.nav.count()))
    page.show_section("confirm")
    page.run()
    mobile = window.pages["mobile"]
    assert window.current_page() == "mobile" and mobile._selected_sub().id == sub["id"]
    # the right to confirm on that phone: asked, kept, shown
    monkeypatch.setattr(mobile_mod.QMessageBox, "question", lambda *a, **k: mobile_mod.QMessageBox.Yes)
    mobile.devices.selectRow(0)
    mobile.toggle_confirm()
    assert s.data.devices[0].may_confirm and mobile.devices.item(0, 6).text() == "ได้"
    # a count confirmed on the phone is saved at once; switched off here it waits in the inbox
    code = "Q-2"
    assert mobile.count_direct.isChecked()
    ans = s.count_now(s.data.devices[0], code, 7)
    assert ans["posted"] and window.state.ledger.find(ans["doc_no"]).doc_type == "AJ"
    mobile.count_direct.click()
    assert not mobile.hub.option("count_direct")
    waiting = len(s.pending())
    assert not s.count_now(s.data.devices[0], code, 9)["posted"] and len(s.pending()) == waiting + 1
    s.reject(s.pending()[-1].id)
    mobile.count_direct.click()
    s.confirm_from_phone(s.data.devices[0], sub["id"])
    assert next(i for i in state.stock.items if i.code == "Q-1").on_hand == 3
    assert {"device.confirm_right", "phone.confirm"} <= {r["action"] for r in state.audit.records()}
    page.show_section("receive")
    page.run()
    doc = window.pages["movements"].doc
    assert window.current_page() == "movements" and doc.doc_type == "FR" and doc.job == "SO-T1"
    page.refresh()
    assert page.data["receive"]["rows"][0]["waiting"] and page.data["draft"]["count"] == 1
    page.show_section("receive")
    page.run()  # again: the same draft, not a second one
    assert sum(d.doc_type == "FR" for d in state.ledger.docs) == 1
    page.show_section("pick")
    page.run()
    assert window.current_page() == "production" and window.pages["production"]._job().job_no == "SO-T1"
    window.go("today")
    page.show_section("place")
    n = page.data["place"]["count"]
    page.table.selectAll()
    monkeypatch.setattr(item_dialogs.QInputDialog, "getItem", lambda *a, **k: ("p-post-01", True))
    page.run()
    page.refresh()
    assert n and page.data["place"]["count"] == 0 and state.catalog.location_of("Q-1") == "P-POST-01"
    page.show_section("low")
    assert page.table.rowCount() == page.data["low"]["count"]


@pytest.fixture
def store(window, tmp_path, monkeypatch):
    """The window with the made-up store of the demo: jobs, stock, slots, POs, one ใบขอซื้อ."""
    from conftest import ROOT

    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    from mobile_demo import build_demo

    demo, _s = build_demo(tmp_path / "demo")
    st = window.state
    monkeypatch.setattr(window.orders_feed, "refresh", lambda *a: None)  # no Express folder: it would clear the POs
    st.add_stock_source("ไฟล์นับสต๊อค", demo.stock)
    st.jobs, st.catalog, st.requests, st.po_data = demo.jobs, demo.catalog, demo.requests, demo.po_data
    st.save_jobs()
    st.orders_changed.emit()
    window.go("today")
    window.pages["today"].refresh()
    return window


def test_counting_a_few_items_a_day_on_the_pc(store, app, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    st, page = store.state, store.pages["today"]
    page.show_section("count")
    assert page.table.rowCount() == 12 and "วันนี้ 0/12" in page.hint.text() and page.more.text() == "พิมพ์ใบนับ…"
    out = tmp_path / "count.xlsx"
    monkeypatch.setattr(store.actions, "save_path", lambda *a: str(out))
    page.run_more()
    sheet = load_workbook(out).active
    text = [[c.value for c in r] for r in sheet.iter_rows()]
    assert any("RRS-A-033" in r for r in text) and not any(40 in r for r in text)  # on paper: not what the program has
    dlg = page.count()
    dlg.table.item(0, 4).setText("38")
    dlg.table.item(1, 4).setText(dlg.table.item(1, 3).text())
    dlg.table.item(2, 4).setText("x")
    assert (dlg.table.item(0, 5).text(), dlg.table.item(1, 5).text(), dlg.table.item(2, 5).text()) == ("-2", "ตรง", "")
    assert dlg.ok.text() == "บันทึกยอดนับ 2 รายการ"
    phone, _t = store.mobile_hub.service.pair(store.mobile_hub.service.new_pair_code(role="store"), "แอน")
    store.mobile_hub.service.count_now(phone, dlg.rows[1]["code"], 11)  # a phone was quicker
    dlg.save()
    hook = next(i for i in st.stock.items if i.code == "RRS-A-033")
    assert hook.on_hand == 38 and st.ledger.docs[-1].doc_type == "AJ" and st.counts.last["RRSA033"].before == 40
    assert next(i for i in st.stock.items if i.code == "RRS-A-127").on_hand == 11  # not overwritten
    dlg.per_day.setValue(5)
    dlg._per_day()
    assert st.counts.per_day == 5 and len(dlg.rows) == 3
    dlg.reject()
    app.processEvents()
    assert page.data["count"]["count"] == 3
    from partlist_studio.ui.state import AppState

    st.save_library()
    assert AppState(data_dir=st.data_dir()).counts.last["RRSA033"].counted == 38  # still known tomorrow


def test_from_a_low_item_to_the_goods_in_the_store(store, app, monkeypatch, tmp_path):
    """ต่ำกว่า Min → ใบขอซื้อ → PO → รับบางส่วน → ครบ, and nothing is asked for twice."""
    from partlist_studio.core import express_po
    from partlist_studio.core.express_po import ExpressLine, ExpressPO
    from partlist_studio.ui import request_dialog
    from partlist_studio.ui.pages import orders as orders_mod

    st, page, tab = store.state, store.pages["today"], store.pages["stock"].orders
    page.show_section("low")
    assert [r["code"] for r in page.selected()] == ["04-B00-012"]

    def fill_in(dlg):
        assert [x.code for x in dlg.lines()] == ["04-B00-012"] and "ร้านเหล็กตัวอย่าง" in dlg.table.item(0, 5).text()
        dlg.table.item(0, 2).setText("20")
        dlg.find.setText("ปะกับ")
        dlg.add_typed()
        assert dlg.ok.text() == "บันทึกใบขอซื้อ 2 ใบ"  # two shops
        dlg.save()
        return 1
    monkeypatch.setattr(request_dialog.RequestDialog, "exec", fill_in)
    page.run()
    made = sorted(st.requests.requests[-2:], key=lambda r: r.lines[0].code)
    assert [r.lines[0].code for r in made] == ["04-B00-012", "RRS-A-127"] and store.current_page() == "today"
    page.refresh()
    low = page.data["low"]["rows"]
    assert not [r for r in low if r["code"] == "04-B00-012"]  # asked for: no alarm any more
    # its PO, typed by hand
    store.go("stock")
    page.open_order(made[0].no)
    assert tab.order().pr_no == made[0].no and tab.po_btn.isEnabled() and not tab.receive_btn.isEnabled()
    monkeypatch.setattr(orders_mod.QInputDialog, "getItem", lambda *a, **k: ("po6912099", True))
    tab.set_po()
    assert made[0].po_no == "PO6912099" and tab.order().status == "รอรับ"
    # part of it comes
    tab.receive()
    moves = store.pages["movements"]
    doc = moves.doc
    assert store.current_page() == "movements" and (doc.doc_type, doc.ref, doc.lines[0].qty) == ("RR", "PO6912099", 20)
    assert moves.lines.item(0, 0).text() == "04-B00-012"
    page.open_order("PO6912099", receive=True)
    assert moves.doc is doc and sum(d.doc_type == "RR" for d in st.ledger.docs) == 1  # the draft that waits, not another one
    doc.lines[0].qty = 15
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    moves.post_doc()
    assert next(i for i in st.stock.items if i.code == "04-B00-012").on_hand == 21
    page.open_order("PO6912099")
    assert tab.order().status == "รับบางส่วน" and tab.lines.item(0, 4).text() == "5"
    # Express has the PO now, with the receipt keyed there: nothing is counted twice
    st.po_data.orders.append(ExpressPO("PO6912099", express_po.date.today(), "V-001", "ร้านเหล็กตัวอย่าง", made[0].no, None, False, "N",
                                       [ExpressLine("04-B00-012", "ท่อกลม", "เส้น", 20, 5, 320)]))
    st.orders_changed.emit()
    tab.refresh()
    assert tab.order().no == "PO6912099" and tab.order().lines[0].left == 5
    out = tmp_path / "po.xlsx"
    monkeypatch.setattr(store.actions, "save_path", lambda *a: str(out))
    tab.export()
    assert out.exists() and out.stat().st_size > 1000
    # the other request is not bought after all
    tab.show_order(made[1].no)
    monkeypatch.setattr(orders_mod.QInputDialog, "getItem", lambda *a, **k: ("ไม่ซื้อแล้ว", True))
    tab.close_request()
    assert made[1].closed == "ยกเลิก" and made[1].reason == "ไม่ซื้อแล้ว"
    assert {"pr.new", "pr.po", "pr.close"} <= {r["action"] for r in st.audit.records()}
    from partlist_studio.ui.state import AppState

    again = AppState(data_dir=st.data_dir()).requests
    assert again.find(made[0].no).po_no == "PO6912099" and again.find(made[1].no).closed == "ยกเลิก"


def test_the_bar_that_warns(store, app):
    from partlist_studio.core.movements import DocLine

    st, bar = store.state, store.alert_bar
    assert bar.isVisible() and "ต่ำกว่า Min 1 รายการ" in bar.label.text() and "PO เพิ่งเลยกำหนด 1 ใบ" in bar.label.text()
    bar.late.click()
    assert store.current_page() == "today" and store.pages["today"].key == "po"
    assert store.pages["today"].selected()[0]["no"] == "PO6912001"
    bar.low.click()
    assert store.pages["today"].key == "low"
    bar.away.click()
    store.pages["today"].refresh()
    assert not bar.isVisible()  # not again today …
    plate = next(i for i in st.stock.items if i.code == "01-B00-030")
    st.post_doc(st.ledger.new_doc("OU", [DocLine("01-B00-030", "เหล็กแผ่น", plate.on_hand - 2, "แผ่น", "01")]))
    store.pages["today"].refresh()
    assert bar.isVisible() and bar.label.text().startswith("⚠  เพิ่งต่ำกว่า Min: 01-B00-030")  # … unless something new runs low


def test_the_document_list_shows_the_lines_of_the_chosen_document(window, app):
    from partlist_studio.core.movements import DocLine

    page = window.pages["movements"]
    page.new_doc("OU", [DocLine("A-1", "หนึ่ง", 1, "ชิ้น", "01")], remark="ใบแรก")
    page.new_doc("RR", [DocLine("B-2", "สอง", 2, "ชิ้น", "01")], ref="PO1")
    assert page.lines.item(0, 0).text() == "B-2" and page.ref.text() == "PO1"  # the newest is on the same row as the one before
    page.open_doc(window.state.ledger.docs[0].doc_no)
    assert page.lines.item(0, 0).text() == "A-1" and page.remark.text() == "ใบแรก"
    assert (window.state.ledger.docs[0].ref, window.state.ledger.docs[1].ref) == ("", "PO1")
