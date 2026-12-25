"""The store on the PC: แดชบอร์ดสโตร์, the cards with pictures, เบิก / รับ / นับ / ขอซื้อ of one item."""

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import ROOT  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partlist_studio.core.access import Perm  # noqa: E402
from partlist_studio.ui.picture_viewer import PictureDialog  # noqa: E402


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


def _wait(app, until, seconds=40.0):  # an older Mac draws a picture in 3-20 s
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


def test_a_store_without_movements_starts_with_its_stock_and_leads_to_the_cards(window, app):
    """A PC without the folder of Express and without a single issue: the list was empty and nothing could be opened."""
    state, page, stock = window.state, window.pages["board"], window.pages["stock"]
    with_moves, state.move_data = state.move_data, None
    docs, state.ledger.docs = state.ledger.docs, []
    moves, state.ledger.movements = state.ledger.movements, []
    state.orders_changed.emit()
    window.mobile_hub.service.bump()
    window.go("board")
    page.refresh()
    assert not page.data["used"] and page.kind.currentData() == "stock" and page.table.rowCount() > 0
    assert page.selected() is not None and page.open_btn.isEnabled() and "ดับเบิลคลิก" in page.hint.text()
    # chosen by hand it stays, says why it is empty, and still leads on
    page.kind.setCurrentIndex(page.kind.findData("used"))
    page.refresh()
    assert page.kind.currentData() == "used" and page.table.rowCount() == 0 and "Express" in page.table._empty_hint.text()
    assert page.open_btn.isEnabled() and page.open_btn.text() == "ดูสต็อกทั้งหมด ›"
    stock.stock_search.setText("ปะกับ")
    page.open_btn.click()
    assert window.current_page() == "stock" and stock.is_cards() and not stock.stock_search.text()
    assert stock.stock_proxy.rowCount() == len(state.stock.items) and stock.panel.item is not None
    window.go("board")
    page.cards_btn.click()
    assert window.current_page() == "stock" and stock.is_cards() and state.settings.get("stock/view", "table") == "table"
    # the first list of a store that has issues is what is used often
    state.move_data, state.ledger.docs, state.ledger.movements = with_moves, docs, moves
    page._asked = False
    window.mobile_hub.service.bump()
    page.refresh()
    assert page.kind.currentData() == "used" and page.table.rowCount() > 0


def _press(window, button) -> None:
    """A click where the button is on the screen: it has to be there, whole, with nothing over it."""
    at = button.mapTo(window, button.rect().center())
    assert button.isVisible() and window.rect().contains(at) and window.childAt(at) is button, button.text()
    assert button.width() >= button.minimumSizeHint().width(), button.text()
    QTest.mouseClick(button, Qt.LeftButton)


@pytest.mark.parametrize("size, least", [((1366, 768), 3), ((1500, 961), 4), ((1024, 700), 1)])
def test_from_the_dashboard_to_the_cards_with_the_mouse(window, app, size, least):
    """What a person sees and presses, with the fonts and the sizes of the computer the test runs on (also a Mac)."""
    board, stock = window.pages["board"], window.pages["stock"]
    window.resize(*size)
    window.go("board")
    _wait(app, lambda: False, 0.3)
    _press(window, board.cards_btn)
    assert _wait(app, lambda: stock.is_cards() and stock.cards.isVisible())
    _wait(app, lambda: False, 0.3)
    area = stock.cards.viewport().rect()
    seen = [r for r in range(stock.stock_proxy.rowCount()) if stock.cards.visualRect(stock.stock_proxy.index(r, 0)).intersects(area)]
    assert len(seen) >= least and area.height() >= 200, (len(seen), area)
    assert stock.panel.isVisible() and stock.panel.item is not None
    _press(window, stock.view_buttons["table"])
    assert not stock.is_cards() and stock.stock_view.isVisible()
    _press(window, stock.view_buttons["cards"])
    assert stock.is_cards()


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
    assert _wait(app, lambda: list(drawn.glob("*.jpg")) and not page.pictures.busy, 150)
    assert not list(drawn.glob("*.tmp"))
    kinds = {i.code: page.pictures.info(i)["kind"] for i in w.state.stock.items}
    assert kinds["RRS-T-022-L-84"] == "sim" and kinds["RRS-A-127"] in ("standard", "taken", "sim", "")
    before = page.stock_proxy.rowCount()
    page.stock_search.setText("เสาหลัง")
    assert page.stock_proxy.rowCount() == 2 < before and page.panel.item is not None
    page.stock_search.clear()
    page.view_buttons["table"].click()
    assert not page.is_cards() and page.src_box.isVisible() and not page.panel.isVisible()


def _cards(w, app, code):
    w.go("stock")
    page = w.pages["stock"]
    page.show_item(code)
    assert _wait(app, lambda: (page.panel.picture.repaint(), page.panel.picture.there)[1], 60)
    return page, page.panel.picture


def _photo(path, wide, high):
    from PIL import Image

    Image.effect_noise((wide, high), 80).convert("RGB").save(path, "JPEG")
    return str(path)


def test_what_all_pictures_need_is_made_after_the_start_and_only_with_a_stock(window, app, monkeypatch):
    from PySide6.QtCore import QThread

    from partlist_studio.core import still_room
    from partlist_studio.ui import stock_cards

    got = []
    stock_cards.run_quiet(stock_cards._low, got.append, got.append, lambda: (QThread.currentThread() is app.thread(), QThread.currentThread().priority()))
    assert _wait(app, lambda: got) and got == [(False, QThread.LowPriority)]  # not in the way of anything
    # no turn of the event loop from here on: the windows of other tests cannot ask in between
    pictures, asked = window.pages["stock"].pictures, []
    monkeypatch.setattr(stock_cards, "run_quiet", lambda fn, _done, _failed, *args: asked.append((fn, *args)))
    pictures.prepare()
    (fn, what, stopped), = asked
    assert fn is stock_cards._low and what is still_room.prepare and stopped() is False
    monkeypatch.setattr(pictures.service.state.stock, "items", [])
    pictures.prepare()
    assert len(asked) == 1
    monkeypatch.setattr(pictures, "_closing", True)
    assert stopped() is True  # the program is being closed


def test_a_click_on_the_picture_opens_it_big_and_a_finer_one_takes_its_place(window, app):
    from partlist_studio.core import still

    page, small = _cards(window, app, "RRS-T-022-L-84")
    assert page.pictures.info(page.panel.item)["kind"] == "sim" and "ไม่ใช่รูปถ่าย" in page.panel.note.text()
    QTest.mouseClick(small, Qt.LeftButton, pos=QPoint(40, 40))
    dlg = window.findChild(PictureDialog)
    assert dlg.isVisible() and "RRS-T-022-L-84" in dlg.title.text() and "ไม่ใช่รูปถ่าย" in dlg.note.text()
    view = dlg.view
    assert view.item.pixmap().width() == still.SIZE[0] and "กำลังสร้างภาพละเอียด" in dlg.note.text()  # something to see at once
    view.zoom_to(3)
    assert _wait(app, lambda: view.item.pixmap().width() == still.BIG[0], 60) and "กำลังสร้าง" not in dlg.note.text()
    dlg.reject()
    app.processEvents()
    app.sendPostedEvents(None, 52)  # DeferredDelete
    assert window.findChild(PictureDialog) is None
    again = page.panel.enlarge()  # kept: big from the start
    assert again.view.item.pixmap().width() == still.BIG[0]
    again.close()


def test_zooming_a_picture(window, app, tmp_path, monkeypatch):
    page, small = _cards(window, app, "RRS-T-022-L-84")
    photo = {"path": _photo(tmp_path / "p.jpg", 1600, 1200), "kind": "taken", "source": "ถ่ายจากมือถือ", "note": ""}
    monkeypatch.setattr(window.mobile_hub.service, "photo", lambda code, name: photo)
    page.pictures.forget()
    small.setFocus()
    assert _wait(app, lambda: (small.repaint(), small.there)[1])
    QTest.keyClick(small, Qt.Key_Return)
    dlg = window.findChild(PictureDialog)
    view = dlg.view
    assert view.item.pixmap().width() == 1600 and "ถ่ายจากมือถือ" in dlg.note.text() and "จำลอง" not in dlg.note.text()
    app.processEvents()
    assert view.zoom == 1 and not dlg.less.isEnabled() and dlg.much.text() == "100%"
    whole = view.mapToScene(view.viewport().rect()).boundingRect()
    assert whole.contains(view.sceneRect().adjusted(2, 2, -2, -2))  # all of it is seen
    # what is under the pointer stays there
    at = QPoint(view.viewport().width() // 2 + 90, view.viewport().height() // 2 - 60)
    where = QPointF(at)
    app.sendEvent(view.viewport(), QWheelEvent(where, QPointF(view.viewport().mapToGlobal(at)), QPoint(), QPoint(0, 120), Qt.NoButton,
                                               Qt.NoModifier, Qt.NoScrollPhase, False))
    assert view.zoom == 1.25
    view.zoom_to(2, at)
    before = view.mapToScene(at)
    view.zoom_to(4, at)
    after = view.mapToScene(at)
    assert abs(before.x() - after.x()) < 2 and abs(before.y() - after.y()) < 2
    assert dlg.much.text() == "400%" and dlg.less.isEnabled() and dlg.whole.isEnabled()
    QTest.mousePress(view.viewport(), Qt.LeftButton, pos=at)  # dragged: the picture goes with the pointer
    QTest.mouseMove(view.viewport(), at + QPoint(-60, 40))
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, pos=at + QPoint(-60, 40))
    dragged = view.mapToScene(at + QPoint(-60, 40))
    assert abs(dragged.x() - before.x()) < 3 and abs(dragged.y() - before.y()) < 3
    QTest.keyClick(dlg, Qt.Key_Plus)
    assert view.zoom == 5
    QTest.keyClick(dlg, Qt.Key_0)
    assert view.zoom == 1
    QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=at)
    assert view.zoom == 3
    QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=at)
    assert view.zoom == 1
    for _ in range(20):
        dlg.more.click()
    assert view.zoom == 12 and not dlg.more.isEnabled()
    dlg.resize(700, 500)
    app.processEvents()
    assert view.zoom == 12  # another size of the window: as close as before
    QTest.keyClick(dlg, Qt.Key_Escape)
    assert not dlg.isVisible()


def _plate(path, wide, high):
    """A small real picture: a plate with holes on a floor."""
    from PIL import Image, ImageDraw

    im = Image.effect_noise((wide * 4, high * 4), 24).convert("RGB")
    d = ImageDraw.Draw(im)
    d.polygon([(wide * .8, high * 1.4), (wide * 3.2, high), (wide * 3.3, high * 2.6), (wide * .7, high * 2.8)], fill=(60, 66, 74))
    for i in range(4):
        x = wide * (1.1 + .55 * i)
        d.ellipse((x, high * 1.8, x + wide * .16, high * 1.8 + wide * .16), fill=(15, 15, 18), outline=(170, 175, 180), width=2)
    im.resize((wide, high), Image.LANCZOS).save(path, "JPEG", quality=80)
    return str(path)


def test_a_small_real_picture_is_made_clearer_and_the_first_is_a_button_away(window, app, tmp_path, monkeypatch):
    page, small = _cards(window, app, "RRS-T-022-L-84")
    path = _plate(tmp_path / "small.jpg", 240, 180)
    before = Path(path).read_bytes()
    monkeypatch.setattr(window.mobile_hub.service, "photo",
                        lambda code, name: {"path": path, "kind": "standard", "source": "Part List มาตรฐาน", "note": ""})
    page.pictures.forget()
    item = _item(window, "RRS-T-022-L-84")
    assert page.pictures.info(item)["clear"] == "wait" and page.pictures.info(item)["path"] == path  # shown at once as it is
    dlg = page.panel.enlarge()
    assert "กำลังปรับรูปให้คมชัด" in dlg.note.text() and dlg.first_btn.isHidden() and dlg.view.item.pixmap().width() == 240
    dlg.view.zoom_to(2)
    assert _wait(app, lambda: page.pictures.info(item)["clear"] == "made")
    assert _wait(app, lambda: dlg.view.item.pixmap().width() == 960) and dlg.view.zoom == 2  # the clearer one, just as close
    assert "ปรับให้คมชัดโดยโปรแกรม" in dlg.note.text() and "จำลอง" not in dlg.note.text() and dlg.first_btn.isVisible()
    dlg.first_btn.click()
    assert dlg.view.item.pixmap().width() == 240 and dlg.view.zoom == 2
    dlg.first_btn.click()
    assert dlg.view.item.pixmap().width() == 960
    dlg.reject()
    small.repaint()
    assert _wait(app, lambda: (small.repaint(), "ปรับให้คมชัด" in page.panel.note.text())[1]) and page.pictures.info(item)["path"] != path
    assert Path(path).read_bytes() == before  # the photo itself is never changed


def test_bigger_pictures_from_the_first_workbook(window, app, tmp_path, monkeypatch):
    import zipfile

    from PIL import Image

    from partlist_studio.core import company_files as models_file
    from partlist_studio.ui import photos
    from partlist_studio.ui.pages import models

    page, state, service = window.pages["models"], window.state, window.mobile_hub.service
    big = tmp_path / "big.jpg"
    _plate(big, 1200, 900)
    row = models_file.ModelRow(item_no="1", raw_code="RRS-A-901", codes=["RRS-A-901"], name="แผ่นเจาะรู", qty_text="2", qty=2)
    state.set_models([models_file.ModelBOM("แบบทดลอง", rows=[row])])
    row.image = str(tmp_path / "row.jpg")
    im = Image.open(big)
    im.thumbnail((260, 260), Image.LANCZOS)
    im.save(row.image, "JPEG", quality=75)
    page.list.setCurrentRow(0)
    page._show(0)
    with zipfile.ZipFile(tmp_path / "first.xlsx", "w") as z:
        z.write(big, "xl/media/image7.jpeg")
    said = []
    monkeypatch.setattr(models.QMessageBox, "information", lambda _w, _t, text: said.append(text))
    before = service.version
    page.take_originals([str(tmp_path / "first.xlsx")])
    assert _wait(app, lambda: said) and "ได้รูปขนาดใหญ่ 1 รูป" in said[0]
    assert service.version > before and service._kinds[-1][1] == "photo"  # the phones fetch it again
    assert Image.open(photos.best(row.image)).size == (1200, 900)
    assert page.table.item(0, 0).toolTip().startswith("<img src='data:image/png")  # bigger when it is pointed at
    said.clear()
    page.take_originals([str(tmp_path / "first.xlsx")])
    assert _wait(app, lambda: said) and "ได้รูปใหญ่ไว้แล้ว 1 รูป" in said[0]


def test_the_second_line_of_a_name_is_not_cut(app):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFont, QImage, QPainter

    from partlist_studio.ui.stock_cards import CardDelegate

    def ink(text, wide, high, lines=1):
        image = QImage(260, 160, QImage.Format_Grayscale8)
        image.fill(255)
        p = QPainter(image)
        font = QFont()
        font.setPointSize(10)
        p.setFont(font)
        CardDelegate._name(p, text, font, QRectF(5, 20, wide, high))
        p.end()
        return sum(255 - v for v in bytes(image.constBits()))

    one, two = "หน้าโปรคอกสูง", "ปู่ญู่ฎุ84"
    alone = ink(one, 250, 60) + ink(two, 250, 60)
    both = ink(f"{one} {two}", 110, 60)  # wraps between the words
    assert abs(both - alone) < .02 * alone
    assert ink("", 110, 60) == 0
    much = ink("เสาหน้า " * 30, 110, 60)  # more than two lines: … at the end, however long it goes on (fonts differ in width)
    assert much > ink("เสาหน้า", 250, 60) and much == ink("เสาหน้า " * 90, 110, 60)


def test_a_double_click_on_a_card_opens_its_picture(window, app):
    page, _small = _cards(window, app, "RRS-T-022-L-84")
    page.cards.doubleClicked.emit(page.cards.currentIndex())
    picture = window.findChild(PictureDialog)
    assert picture.isVisible()
    picture.close()


def test_a_simulated_picture_fills_its_box_and_keeps_the_part_in_it():
    from PySide6.QtCore import QSize

    from partlist_studio.core import still
    from partlist_studio.ui.stock_cards import cover

    full = QSize(*still.SIZE)
    for box in (QSize(238, 128), QSize(204, 128), QSize(302, 196), QSize(600, 196)):
        size = cover(full, box)
        assert size.height() >= box.height() - 1 and size.width() >= min(box.width(), 2.19 * box.height()) - 1
        assert min(box.height(), size.height()) / size.height() > .88  # the part is in the middle 1.5 : 1 of the picture
        assert box.width() >= 1.34 * size.height() - 1


def test_pictures_drawn_the_old_way_are_thrown_away(window):
    from partlist_studio.core import still

    pictures = window.pages["stock"].pictures
    folder = window.mobile_hub.service.data_dir / "stills"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("A-abc-1.jpg", f"A-abc-{still.STYLE}.jpg"):
        (folder / name).write_bytes(b"x")
    pictures.tidy()
    assert not (folder / "A-abc-1.jpg").exists() and (folder / f"A-abc-{still.STYLE}.jpg").exists()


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
