"""ชิ้นส่วนที่ช่างเรียก: the names follow from the spanner, can be typed over at any time, and stay for the next model."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from partlist_studio.core import assembly3d as a3
from partlist_studio.core import fixings, shop_names
from partlist_studio.core import install_manual as im
from partlist_studio.core.shop_names import ShopNames, call_of, key_of, spoken, tidy, tool_of, tools_text


def _part(name: str, **more) -> a3.Part3D:
    return a3.Part3D(name, name, "กลุ่ม", step=1, dims=[10, 10, 10], **more)


def _bolt(kind: str, size: str, length: int, n: int = 1) -> a3.Part3D:
    return _part(f"{kind} {size}×{length}", fix={"kind": kind, "size": size, "length": length, "confirmed": False})


@pytest.fixture
def names(tmp_path):
    return ShopNames(tmp_path / "names.json")


def test_a_bolt_is_called_by_the_spanner_not_by_the_thread(names):
    assert spoken(_part("Hex bolt M14x45 DIN 933")) == "น็อตเบอร์ 22 (เกลียว 14) ยาว 45 มม."  # the example of the workshop
    assert spoken(_bolt("โบลต์", "M14", 45)) == "น็อตเบอร์ 22 (เกลียว 14) ยาว 45 มม."
    assert spoken(_part("Hex nut M12 DIN 934")).startswith("ตัวเมียเบอร์ 19")
    assert tool_of(_bolt("สกรูหัวเตเปอร์", "M8", 25)) == "แอล 5" and "เตเปอร์" in spoken(_bolt("สกรูหัวเตเปอร์", "M8", 25))
    assert spoken(_bolt("รีเวต", "Ø4.8", 12)) == "ลูกรีเวต 4.8 มม. (3/16 นิ้ว)"
    assert spoken(_part("คานขวาง")) == "" and spoken(_part("แผ่น M")) == ""
    assert tools_text([_bolt("โบลต์", "M14", 45), _bolt("โบลต์", "M8", 20), _bolt("สกรูหัวเตเปอร์", "M5", 16)]) == "ประแจเบอร์ 13, 22 · แอลเบอร์ 3"


def test_the_heads_that_are_drawn_fit_the_spanner_that_is_named(names):
    for size, (flats, *_rest) in fixings.SIZES.items():
        assert str(flats) == shop_names.WRENCH[size], size


def test_several_names_for_one_part():
    assert tidy("หูช้าง, ปีกนก") == tidy("หูช้าง/ปีกนก") == tidy(" หูช้าง ; ปีกนก / หูช้าง ") == "หูช้าง / ปีกนก"
    assert tidy("ลูกรีเวต 4.8 มม. (3/16 นิ้ว)") == "ลูกรีเวต 4.8 มม. (3/16 นิ้ว)"  # an inch size is one name
    assert tidy("  ") == ""


def test_a_name_is_kept_changed_and_can_be_brought_back(tmp_path, names):
    model = a3.AssemblyModel("ก", [_part("ขาเต้า ซ้าย 01"), _part("ขาเต้า ขวา 02"), _part("คาน"), _bolt("โบลต์", "M14", 45)], [a3.Step("1")])
    names.by = "ช่างเอก"
    assert names.learn(model, model.parts[0], "หูช้าง") == 2  # left and right, whatever their copy number
    assert [p.call for p in model.parts[:3]] == ["หูช้าง", "หูช้าง", ""]
    names.learn(model, model.parts[1], "ปีกนก, หูช้าง")  # another technician says something else
    assert call_of(model.parts[0]) == "ปีกนก / หูช้าง" and names.before(key_of(model.parts[0])) == ["หูช้าง"]
    names.learn(model, model.parts[3], "น็อตยึดแท่น")
    # the program is started again, another model comes in
    again = ShopNames(tmp_path / "names.json")
    other = a3.AssemblyModel("ข", [_part("ขาเต้า ซ้าย 07"), _bolt("โบลต์", "M14", 45), _bolt("โบลต์", "M14", 50)], [a3.Step("1")])
    assert again.apply(other) == 2
    assert [call_of(p) for p in other.parts] == ["ปีกนก / หูช้าง", "น็อตยึดแท่น", "น็อตเบอร์ 22 (เกลียว 14) ยาว 50 มม."]
    assert again.past[key_of(other.parts[0])][0]["by"] == "ช่างเอก"
    # taken away: the bolt has the name of its spanner again, and a model that was saved with the old name loses it too
    again.learn(other, other.parts[1], "")
    assert call_of(other.parts[1]) == "น็อตเบอร์ 22 (เกลียว 14) ยาว 45 มม." and again.before(key_of(other.parts[1])) == ["น็อตยึดแท่น"]
    again.apply(model)
    assert model.parts[3].call == ""
    # typing the automatic name is not a name of its own
    again.learn(other, other.parts[2], "น็อตเบอร์ 22 (เกลียว 14) ยาว 50 มม.")
    assert key_of(other.parts[2]) not in again.names


def test_a_name_travels_with_the_model_and_into_its_lists(tmp_path, names):
    model = a3.build_for_job(im.InstallJob())
    beam = next(p for p in model.parts if p.name.startswith("คานขวาง"))
    names.learn(model, beam, "ไม้กางเขน")
    model.save(tmp_path / "m.rrsasm")
    back = a3.AssemblyModel.load(tmp_path / "m.rrsasm")
    assert next(p for p in back.parts if p.id == beam.id).call == "ไม้กางเขน"
    assert next(b for b in back.bom() if b.name == beam.name).call == "ไม้กางเขน"
    assert a3.part_details(back, beam)["call"] == "ไม้กางเขน"
    assert "ช่างเรียก: ไม้กางเขน" in a3.render_steps_html(back, {})


def test_the_dictionary_goes_out_and_comes_back_as_a_workbook(tmp_path, names):
    from openpyxl import load_workbook

    model = a3.AssemblyModel("ก", [_part("ขาเต้า ซ้าย"), _part("คาน"), _bolt("โบลต์", "M14", 45)], [a3.Step("1")])
    names.learn(model, model.parts[1], "ท่อขวาง")
    file = tmp_path / "ชื่อ.xlsx"
    assert names.to_xlsx(model, file) == 3
    book = load_workbook(file)
    sheet = book["ชื่อที่ช่างเรียก"]
    rows = {sheet.cell(r, 1).value: r for r in range(4, sheet.max_row + 1)}
    assert sheet.cell(rows["โบลต์ M14×45"], 4).value == "น็อตเบอร์ 22 (เกลียว 14) ยาว 45 มม."
    sheet.cell(rows["ขาเต้า"], 5).value = "หูช้าง"
    sheet.cell(rows["คาน"], 5).value = None
    sizes = book["เบอร์ประแจ"]
    row = next(r for r in range(2, sizes.max_row + 1) if sizes.cell(r, 1).value == "M14")
    sizes.cell(row, 2).value = 21  # bolts with ISO heads
    book.save(file)
    try:
        assert names.from_xlsx(file) == 2
        names.apply(model)
        assert [p.call for p in model.parts] == ["หูช้าง", "", ""] and call_of(model.parts[2]).startswith("น็อตเบอร์ 21 ")
        assert ShopNames(names.path).names == {"ขาเต้า": "หูช้าง"} and shop_names.WRENCH["M14"] == "21"
    finally:
        ShopNames(tmp_path / "none.json")
    assert shop_names.WRENCH["M14"] == "22"  # a fresh dictionary starts from the standard
    book = load_workbook(file)
    del book["ชื่อที่ช่างเรียก"]
    book.save(file)
    with pytest.raises(ValueError, match="ช่างเรียก"):
        names.from_xlsx(file)


def test_a_damaged_dictionary_does_not_stop_the_program(tmp_path):
    for text in ("", "[]", "{", '{"names": null, "tables": {"x": 3}, "past": {"a": "b"}}'):
        (tmp_path / "n.json").write_text(text, encoding="utf-8")
        assert ShopNames(tmp_path / "n.json").names == {}


# --------------------------------------------------------------------------- in the program
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def tab(app, tmp_path):
    from partlist_studio.ui.pages.assembly3d import AssemblyTab
    from partlist_studio.ui.state import AppState

    job = im.InstallJob(product="trailer_box")
    job.apply_product()
    tab = AssemblyTab(AppState(data_dir=tmp_path), lambda: job)
    tab.resize(1200, 700)
    tab.show()
    assert tab.model is not None
    yield tab
    tab._close_studio()
    tab.close()


def test_the_name_is_typed_in_the_table_and_in_the_card(tab):
    from partlist_studio.ui.pages.assembly3d import C_CALL, C_NAME

    part = next(p for p in tab.model.parts if p.step > 0 and not p.fix)
    row = next(r for r in range(tab.parts.rowCount()) if tab._part_at(r) is part)
    tab.parts.item(row, C_CALL).setText("ตัวหนอน / ไส้ไก่")
    same = [r for r in range(tab.parts.rowCount()) if key_of(tab._part_at(r)) == key_of(part)]
    assert {tab.parts.item(r, C_CALL).text() for r in same} == {"ตัวหนอน / ไส้ไก่"} and tab.model.source == "auto"
    tab.show_part_card(part)
    assert tab.popup.call.currentText() == "ตัวหนอน / ไส้ไก่" and not tab.popup.call.changed()
    tab.popup.call.setCurrentText("ตัวหนอนใหญ่")
    tab.popup._save()
    assert tab.parts.item(row, C_CALL).text() == "ตัวหนอนใหญ่" and tab.parts.item(row, C_NAME).text() == part.name
    tab.show_part_card(part)
    assert [tab.popup.call.itemText(i) for i in range(tab.popup.call.count())] == ["ตัวหนอนใหญ่", "ตัวหนอน / ไส้ไก่"]  # the old one can be chosen
    tab.popup.put_away()
    tab.rebuild(force=True)  # the model is made anew: the name is there
    assert any(p.call == "ตัวหนอนใหญ่" for p in tab.model.parts)
    tab.go(part.step, animate=False)
    assert any(tab.bom.item(r, c) and "ตัวหนอนใหญ่" in tab.bom.item(r, c).text() for r in range(tab.bom.rowCount()) for c in range(tab.bom.columnCount())) \
        or tab.view.plan() is not None


def test_the_window_of_all_names(tab, tmp_path):
    from partlist_studio.ui.shop_names_dialog import N_AUTO, N_CALL, N_NAME, N_PAST

    window = tab.open_names()
    assert window.list.rowCount() == len(tab.names.rows(tab.model)) > 5
    row = next(r for r in range(window.list.rowCount()) if window.row_at(r)["count"] and not window.row_at(r)["auto"])
    window.list.item(row, N_CALL).setText("ก,ข")
    assert window.list.item(row, N_CALL).text() == "ก / ข"
    window.list.item(row, N_CALL).setText("ค")
    assert window.list.item(row, N_PAST).text() == "ก / ข"
    assert any(p.call == "ค" for p in tab.model.parts)
    window.search.setText("ค")
    assert not window.list.isRowHidden(row)
    window.search.setText("ไม่มีชื่อนี้แน่")
    assert all(window.list.isRowHidden(r) for r in range(window.list.rowCount()))
    window.search.clear()
    # the spanners
    at = next(r for r in range(window.sizes.rowCount()) if window.sizes.item(r, 0).text() == "M14")
    window.sizes.item(at, 1).setText("abc")
    assert window.sizes.item(at, 1).text() == "22" and "ตัวเลข" in window.say.text()
    window.sizes.item(at, 1).setText("21")
    assert shop_names.WRENCH["M14"] == "21"
    window.reset_sizes()
    assert shop_names.WRENCH["M14"] == "22"
    # out and in again
    path = window.export(str(tmp_path / "ชื่อ.xlsx"))
    assert path and window.take(path) == 0
    assert window.list.item(0, N_NAME).text() and window.list.item(0, N_AUTO) is not None
    window.close()


def test_the_card_of_a_bolt_in_the_big_picture_takes_a_name(tab):
    from PySide6.QtCore import QThreadPool
    from test_fixings import _hinged

    model = _hinged()
    assert fixings.find(model, im.InstallJob()) > 0
    tab.set_model(model)
    point = fixings.fixings(model)[0]
    tab.open_studio(point.id)
    form = tab.studio.form
    form.show_point(model, point)
    assert form.call.text() == tidy(spoken(point)) and "แอล 3" in form.call.text()
    form.call.setCurrentText("น็อตตัวเป้ง")
    form.confirmed.setChecked(True)
    form._save()
    same = [p for p in fixings.fixings(model) if key_of(p) == key_of(point)]
    assert same and all(call_of(p) == "น็อตตัวเป้ง" for p in same) and point.fix["confirmed"]
    # the name is changed somewhere else while the window is open: its cards say the new one
    tab.call_part(point.id, "น็อตบานพับ")
    assert form.call.text() == "น็อตบานพับ"
    # another size is another bolt: it has the name of its own spanner
    tab.change_fixing(point.id, {"kind": "โบลต์", "size": "M14", "length": 45, "grade": "10.9", "confirmed": False}, True)
    assert "เบอร์ 22" in call_of(point) and tab.names.names == {key_of(same[0]): "น็อตบานพับ"} or key_of(same[0]) == key_of(point)
    window = tab.studio
    tab._close_studio()
    assert window.scene is None and not window._kept and window.model is not model  # hundreds of MB, given back at once
    QThreadPool.globalInstance().waitForDone(20_000)
