"""The store on the PC: แดชบอร์ดสโตร์, the cards with pictures, เบิก / รับ / นับ / ขอซื้อ of one item."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import ROOT  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partlist_studio.core.access import Perm  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(app, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    from mobile_demo import build_demo

    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    app.setOrganizationName("RRS-tests")
    app.setApplicationName("StorePcTests")
    state = AppState(data_dir=tmp_path / "data")
    state.settings.q.clear()
    demo, _s = build_demo(tmp_path / "demo")
    w = MainWindow(state)
    monkeypatch.setattr(w.orders_feed, "refresh", lambda *a: None)  # no Express folder: it would clear the POs
    state.add_stock_source("ไฟล์นับสต๊อค", demo.stock)
    state.jobs, state.catalog, state.requests, state.po_data, state.move_data = demo.jobs, demo.catalog, demo.requests, demo.po_data, demo.move_data
    state.save_jobs()
    state.orders_changed.emit()
    w.resize(1366, 768)
    w.show()
    yield w
    state.dirty = False
    w.close()
    state.settings.q.clear()
    w.deleteLater()
    app.processEvents()


def _wait(app, until, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(0.01)
    return until()


def _item(w, code):
    return next(i for i in w.state.stock.items if i.code == code)


# ---- the dashboard -------------------------------------------------------------------------------------------------------
def test_every_number_opens_its_list(window, app):
    window.go("board")
    page = window.pages["board"]
    app.processEvents()
    assert page.isVisible() and "มีของในสต็อก" in page.tiles["stock"].text() and page.kind.currentData() == "used"
    for key in ("stock", "still", "minus"):
        page.tiles[key].click()
        value = int(page.tiles[key].text().split("\n")[0].replace(",", ""))
        assert page.kind.currentData() == key and page.table.rowCount() == value == len(page.rows) and page.tiles[key].isChecked()
    page.which.setCurrentIndex(page.which.findData("never"))
    assert [r["code"] for r in page.rows] == ["ZZ-BODY-3R"] and page.not_here.isVisible() and not page.open_btn.isEnabled()
    page.still_chart.picked.emit("old")
    assert {r["bucket"] for r in page.rows} == {"old"} and page.still_chart.chosen == "old" and not page.tiles["still"].isChecked()
    month = page.data["months"][-2]
    page.month_chart.picked.emit(month["month"])
    assert page.kind.currentData() == "month" and page.which.currentData() == month["month"] and page.rows
    page.kind.setCurrentIndex(page.kind.findData("used"))
    page.find.setText("ปะกับ")
    page._fill()
    assert [r["code"] for r in page.rows] == ["RRS-A-127"]
    page.open_item()
    stock = window.pages["stock"]
    assert window.current_page() == "stock" and stock.is_cards() and stock.panel.item.code == "RRS-A-127"
    assert window.state.settings.get("stock/view", "table") == "table"  # opened once as a card: the choice of the person stays


def test_the_other_tiles_lead_to_the_work(window):
    window.go("board")
    page = window.pages["board"]
    page.tiles["low"].click()
    assert window.current_page() == "today"
    window.go("board")
    page.tiles["po"].click()
    assert window.current_page() == "stock" and window.pages["stock"].tabs.currentWidget() is window.pages["stock"].orders


def test_charts_answer_to_the_mouse_and_the_keyboard(window, app):
    window.go("board")
    page = window.pages["board"]
    app.processEvents()
    chart, got = page.month_chart, []
    chart.picked.connect(got.append)
    QTest.mouseClick(chart, Qt.LeftButton, pos=QPoint(chart.width() - 20, chart.height() // 2))
    assert got == [page.data["months"][-1]["month"]]
    chart.setFocus()
    QTest.keyClick(chart, Qt.Key_Left)
    QTest.keyClick(chart, Qt.Key_Return)
    assert got[-1] == page.data["months"][-2]["month"]


def test_a_hidden_dashboard_does_no_work(window, app, monkeypatch):
    page = window.pages["board"]
    window.go("dashboard")
    calls = []
    monkeypatch.setattr(page, "refresh", lambda: calls.append(1))
    window.state.stock_changed.emit()
    _wait(app, lambda: False, 0.4)
    assert not calls and page._stale


def test_the_list_is_exported_without_money(window, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    out = tmp_path / "out.xlsx"
    page = window.pages["board"]
    window.go("board")
    page.show_list("still")
    monkeypatch.setattr(window.actions, "save_path", lambda *a, **k: str(out))
    page.export()
    text = [str(c.value) for r in load_workbook(out).active.iter_rows() for c in r]
    assert "ZZ-BELT-02" in text and not any("ราคา" in t or "มูลค่า" in t for t in text)


# ---- the cards -----------------------------------------------------------------------------------------------------------
def test_cards_show_the_same_rows_with_pictures(window, app):
    w, page = window, window.pages["stock"]
    w.go("stock")
    page.view_buttons["cards"].click()
    assert page.is_cards() and page.panel.isVisible() and not page.src_box.isVisible() and w.state.settings.get("stock/view") == "cards"
    drawn = w.mobile_hub.service.data_dir / "stills"
    assert _wait(app, lambda: list(drawn.glob("*.jpg")) and not page.pictures.busy)
    kinds = {i.code: page.pictures.info(i)["kind"] for i in w.state.stock.items}
    assert kinds["RRS-T-022-L-84"] == "sim" and kinds["RRS-A-127"] in ("standard", "taken", "sim", "")
    before = page.stock_proxy.rowCount()
    page.stock_search.setText("เสาหลัง")
    assert page.stock_proxy.rowCount() == 2 < before and page.panel.item is not None
    page.stock_search.clear()
    page.view_buttons["table"].click()
    assert not page.is_cards() and page.src_box.isVisible() and not page.panel.isVisible()


def test_numbers_of_the_table_come_first_and_are_not_saved_as_edits(window, app, monkeypatch):
    page = window.pages["stock"]
    window.go("stock")
    head = page.stock_view.horizontalHeader()
    first = [page.stock_model.headerData(head.logicalIndex(i), Qt.Horizontal, Qt.DisplayRole) for i in range(6)]
    assert first == ["รหัสสินค้า", "ชื่อสินค้า", "ยอดคงเหลือ", "ใช้ได้", "ขาด", "สถานะ"]
    saved = []
    monkeypatch.setattr(window.state, "save_library", lambda *a: saved.append(1))
    page._numbers_changed()
    assert not saved
    cell = page.stock_model.index(0, 3)
    page.stock_model.setData(cell, "9", Qt.EditRole)
    assert saved
    extra = page.stock_model.index(0, page.stock_model.columnCount() - 1)
    assert not extra.flags() & Qt.ItemIsEditable


def test_the_filter_of_the_state(window):
    page = window.pages["stock"]
    window.go("stock")

    def shown(kind):
        page.show_what.setCurrentIndex(page.show_what.findData(kind))
        return {page.stock_proxy.index(r, 0).data() for r in range(page.stock_proxy.rowCount())}

    assert "04-B00-012" in shown("low") and "RRS-A-033" not in shown("low")
    _item(window, "RRS-T-002").on_hand = -1
    page._numbers_changed()
    assert shown("minus") == {"RRS-T-002"} and "RRS-T-002" not in shown("have")
    assert shown("place") == set() and len(shown("")) == len(window.state.stock.items)


def test_what_is_ordered_says_so_on_the_card(window):
    page = window.pages["stock"]
    item = _item(window, "RRS-A-033")
    item.min_qty = 500
    page._known.clear()
    assert page._numbers(item)["status"] == "สั่งแล้ว รอรับ"
    asked = _item(window, "RRS-T-003")
    asked.min_qty = 500
    page._known.clear()
    assert page._numbers(asked)["status"] == "ขอซื้อแล้ว"


# ---- one item ------------------------------------------------------------------------------------------------------------
def _panel(w, code):
    w.go("stock")
    page = w.pages["stock"]
    page.show_item(code)
    assert page.panel.item.code == code
    return page


def test_issue_from_the_card(window):
    page = _panel(window, "RRS-A-033")
    item, state = _item(window, "RRS-A-033"), window.state
    dlg = page.act("out")
    assert dlg.job.currentData() == "SO6910-015" and dlg.ok.isEnabled()  # the job that needs it is chosen
    dlg.qty.setValue(6)
    dlg.ok.click()
    doc = state.ledger.docs[-1]
    assert (doc.doc_type, doc.job, doc.lines[0].qty, item.on_hand) == ("PD", "SO6910-015", 6, 34)
    dlg = page.act("out")
    dlg.job.setCurrentIndex(0)
    dlg.qty.setValue(35)
    assert not dlg.ok.isEnabled() and "ไม่พอ" in dlg.after.text()
    dlg.draft_btn.click()
    assert state.ledger.docs[-1].doc_type == "OU" and item.on_hand == 34  # a draft changes nothing


def test_receive_from_the_card_and_from_its_po(window):
    page = _panel(window, "RRS-T-004")
    dlg = page.act("in")
    dlg.job.setCurrentIndex(0)
    dlg.qty.setValue(5)
    dlg.ref.setText("ใบส่งของ 12")
    dlg.ok.click()
    doc = window.state.ledger.docs[-1]
    assert (doc.doc_type, doc.ref, _item(window, "RRS-T-004").on_hand) == ("RR", "ใบส่งของ 12", 25)
    page.show_item("01-B00-030")
    n = len(window.state.ledger.docs)
    dlg = page.act("in")
    by_po = next(b for b in dlg.findChildren(type(dlg.ok)) if b.text().startswith("รับตามใบนี้"))
    by_po.click()
    assert window.current_page() == "movements" and len(window.state.ledger.docs) == n + 1  # the draft of the PO
    assert window.state.ledger.docs[-1].ref == "PO6912001"


def test_count_one_item(window):
    page = _panel(window, "RRS-A-127")
    item = _item(window, "RRS-A-127")
    dlg = page.act("count")
    dlg.qty.setValue(10)
    assert "-2" in dlg.diff.text()
    dlg.ok.click()
    assert item.on_hand == 10 and window.state.ledger.docs[-1].doc_type == "AJ"
    dlg = page.act("count")
    item.on_hand = 7  # a phone took three while the window was open
    dlg.ok.click()
    assert dlg.isVisible() and "เพิ่งเปลี่ยนเป็น 7" in dlg.diff.text() and item.on_hand == 7
    dlg.reject()


def test_a_place_and_a_request_from_the_card(window, monkeypatch):
    from partlist_studio.ui import item_dialogs
    from partlist_studio.ui.pages import orders as orders_mod

    page = _panel(window, "04-B00-012")
    monkeypatch.setattr(item_dialogs.QInputDialog, "getItem", lambda *a, **k: ("r-p-02", True))
    page.act("place")
    assert window.state.catalog.location_of("04-B00-012") == "R-P-02"
    asked = []
    monkeypatch.setattr(orders_mod.OrdersTab, "new_request", lambda self, lines=None: asked.extend(lines) or [])
    page.act("buy")
    assert (asked[0].code, asked[0].qty) == ("04-B00-012", 6)  # up to Min: 12 wanted, 6 there


def test_who_may_only_look_cannot_change_the_stock(window, monkeypatch):
    page = _panel(window, "RRS-A-033")
    monkeypatch.setattr(window.state, "can", lambda perm: perm == Perm.VIEW)
    dlg = page.act("out")
    assert not dlg.ok.isEnabled() and not dlg.draft_btn.isEnabled()
    dlg.reject()
    dlg = page.act("count")
    assert not dlg.ok.isEnabled()
    dlg.reject()


def test_a_photo_of_a_phone_takes_the_place_of_the_simulated_one(window, app):
    from PIL import Image

    page = _panel(window, "RRS-T-022-L-84")
    item, service = _item(window, "RRS-T-022-L-84"), window.mobile_hub.service
    assert _wait(app, lambda: "ภาพจำลอง" in page.panel.note.text()) and page.pictures.info(item)["kind"] == "sim"
    import base64
    import io

    buf = io.BytesIO()
    Image.effect_noise((640, 480), 80).convert("RGB").save(buf, "JPEG")
    phone, _t = service.pair(service.new_pair_code(role="store"), "แอน")
    service.save_photo(phone, item.code, "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    page._numbers_changed()
    assert page.pictures.info(item)["kind"] == "taken"


def test_a_small_window_keeps_the_page_in_it(window, app):
    from PySide6.QtWidgets import QScrollArea

    window.resize(1000, 640)
    stock = window.pages["stock"]
    for key, view in (("board", "table"), ("stock", "table"), ("stock", "cards")):
        window.go(key)
        stock.show_as(view, save=False)
        _wait(app, lambda: False, 0.1)
        area = window.pages[key].parent()
        while not isinstance(area, QScrollArea):
            area = area.parent()
        assert window.width() <= 1000 and area.horizontalScrollBar().maximum() == 0, (key, view)  # no scrolling sideways
