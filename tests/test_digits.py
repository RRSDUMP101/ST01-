"""Thai digits never show: what is typed, read from a file or sent by a phone becomes 0-9."""

import json
import os
import re
from pathlib import Path

import pytest

from partlist_studio.core import digits, express_bot, qr, smart_search, store_map, tabular
from partlist_studio.core.digits import arabic, arabic_data, load_json, thai

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
T = thai  # test texts are written with 0-9 and turned into Thai digits here


def test_no_thai_digit_is_written_anywhere_in_the_program_or_its_papers():
    found = []
    files = [p for d in ("src", "docs", "samples", "packaging") for p in (ROOT / d).rglob("*")] + [ROOT / "README.md"]
    for p in files:
        if p.suffix not in {".py", ".js", ".html", ".css", ".md", ".txt", ".csv", ".webmanifest", ".json"} or "vendor" in p.parts:
            continue
        text = p.read_bytes().decode("utf-8", "ignore")
        text = re.sub(r"\[[^\]\n]*[ก-ฮ]-" + digits.THAI[-1] + r"[^\]\n]*\]", "", text)  # a range of letters in a pattern
        found += [f"{p.relative_to(ROOT)}: {m.group()}" for m in re.finditer(rf".{{0,30}}[{digits.THAI}]", text)]
        if p.suffix == ".js":
            found += [f"{p.name}: {m.group()}" for m in re.finditer(r"toLocale\w*\((?!'en-US').{0,20}", text)]
    assert not found


def test_text_and_data():
    assert arabic(T("เหล็ก 3 มม. 16 ชิ้น")) == "เหล็ก 3 มม. 16 ชิ้น"
    assert arabic(16) == 16 and arabic(None) is None
    old = {T("A-1"): [T("12"), 5, {"name": T("เสา 84"), "image": T("/data/รูป 9.png")}], "note": T("C:/งาน 7/แบบ 8.dwg")}
    new = arabic_data(old)
    assert new["A-1"][0] == "12" and new["A-1"][2]["name"] == "เสา 84"
    assert new["A-1"][2]["image"] == T("/data/รูป 9.png") and new["note"] == T("C:/งาน 7/แบบ 8.dwg")  # files are still found
    named = {"stock_sources": {T("งาน 1 / แผ่น 2.xlsx"): {}, T("Express 3"): {}}, "active_sources": [T("งาน 1 / แผ่น 2.xlsx"), T("Express 3")]}
    plain = arabic_data(named)
    assert plain["active_sources"] == list(plain["stock_sources"]) and "Express 3" in plain["active_sources"]
    both = {"A1": 1, T("A1"): 2}
    assert len(arabic_data(both)) == 2  # nothing is lost
    for ascii_only in (True, False):
        assert load_json(json.dumps({"q": T("40")}, ensure_ascii=ascii_only)) == {"q": "40"}


def test_files_that_are_read_and_written(tmp_path):
    from partlist_studio.core import company_files

    csv_file = tmp_path / "a.csv"
    csv_file.write_bytes(T("รหัส,จำนวน\nRRS-T-018,25\n").encode("cp874"))
    assert tabular.read_table(csv_file)[1] == ["RRS-T-018", "25"]
    import openpyxl

    book = openpyxl.Workbook()
    book.active.append(["RRS-T-018", T("หนา 4.5"), 7])
    book.save(tmp_path / "b.xlsx")
    assert tabular.read_table(tmp_path / "b.xlsx") == [["RRS-T-018", "หนา 4.5", 7]]
    assert company_files._raw_rows(tmp_path / "b.xlsx", "Sheet")[0] == ["RRS-T-018", "หนา 4.5", 7]
    for name in ("out.csv", "out.xlsx"):
        tabular.write_table(tmp_path / name, [T("ช่อง 1")], [[T("20")], [3]], [[T("ใบที่ 9")]])
    assert not re.search(f"[{digits.THAI}]", (tmp_path / "out.csv").read_text(encoding="utf-8-sig"))
    ws = openpyxl.load_workbook(tmp_path / "out.xlsx").active
    assert not re.search(f"[{digits.THAI}]", " ".join(str(c) for row in ws.iter_rows(values_only=True) for c in row))


def test_a_drawing(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    from partlist_studio.core import dwg_io

    doc = ezdxf.new("R2010")
    doc.modelspace().add_text(T("จำนวน 16 ชิ้น"), dxfattribs={"height": 5})
    doc.modelspace().add_mtext(T("PL 3.2 มม."), dxfattribs={"char_height": 5})
    items = [dwg_io._text_item(e, 1.0) for e in doc.modelspace()]
    assert [i.text for i in items] == ["จำนวน 16 ชิ้น", "PL 3.2 มม."]
    assert dwg_io.parse_qty(T("16 ชิ้น")) == 16


def test_searches_codes_and_what_is_keyed_into_express():
    assert smart_search.clean(T("เสา 84")) == smart_search.clean("เสา 84")
    assert store_map.norm(T("p-post-04")) == "P-POST-04"
    scan = qr.parse_payload(T("RRS1|J|JOB-001|2|RRS-T-018|5"))
    assert (scan.job_no, scan.line, scan.code, scan.qty) == ("JOB-001", 2, "RRS-T-018", 5)
    assert express_bot.fix_text(T("JOB-001 แผนก 2")) == ("JOB-001 แผนก 2", [])


def test_a_pin_of_either_digits_opens(tmp_path):
    from partlist_studio.core import users

    store = users.UserStore(tmp_path / "users.json")
    boss, _code = store.add(T("แอน 2"), ["admin"], T("4826"))
    assert boss.name == "แอน 2"
    assert store.check(boss.id, "4826") and store.check(boss.id, T("4826"))
    boss.pin_hash = users._hash(T("4826"), boss.pin_salt)  # set by an older version with a Thai keyboard
    assert store.check(boss.id, "4826") and store.check(boss.id, T("4826"))
    with pytest.raises(users.UserError):
        store.check(boss.id, "4827")


def test_why_a_picture_differs_is_said_with_0_to_9():
    from partlist_studio.core.part_picture import compare, read_name

    assert read_name(T("ราง 4 คู่")) == read_name("ราง 4 คู่")
    assert compare(read_name("ราง 4 คู่"), read_name(T("ราง 4 คู่"))) >= compare(read_name("ราง 4 คู่"), read_name("ราง 5 คู่"))


# ---- the boxes of the PC ---------------------------------------------------------------------------------------
@pytest.fixture
def keys():
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QLocale

    from partlist_studio.ui.digits import use_arabic_digits

    app = widgets.QApplication.instance() or widgets.QApplication([])
    before = QLocale()
    QLocale.setDefault(QLocale(QLocale.Language.Arabic, QLocale.Country.Egypt))  # a computer with digits of its own
    watch = use_arabic_digits(app)
    host = widgets.QWidget()
    lay = widgets.QVBoxLayout(host)

    def add(box):
        lay.addWidget(box)
        host.show()
        host.activateWindow()
        box.setFocus()
        app.processEvents()
        watch._moved(None, box)  # a machine without a screen may not hand out the focus
        return box

    yield add, app
    app.focusChanged.disconnect(watch._moved)
    watch.deleteLater()
    host.close()
    QLocale.setDefault(before)


def test_thai_keyboard_in_every_kind_of_box(keys):
    from PySide6.QtCore import QDate, Qt
    from PySide6.QtGui import QInputMethodEvent, QKeyEvent
    from PySide6.QtWidgets import (QComboBox, QDateEdit, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QSpinBox, QTableWidget)

    add, app = keys

    def type_thai(box, text):
        for ch in T(text):
            app.sendEvent(box, QKeyEvent(QKeyEvent.Type.KeyPress, ord(ch), Qt.KeyboardModifier.ShiftModifier, ch))

    line = add(QLineEdit())
    seen = []
    line.textEdited.connect(seen.append)
    type_thai(line, "ก 129")
    assert line.text() == "ก 129" and seen[-1] == "ก 129"
    line.setCursorPosition(1)
    line.insert(T("77"))  # pasted
    assert line.text() == "ก77 129" and line.cursorPosition() == 3
    commit = QInputMethodEvent()
    commit.setCommitString(T("5"))
    app.sendEvent(line, commit)
    assert line.text() == "ก775 129"

    note = add(QPlainTextEdit())
    type_thai(note, "40")
    note.insertPlainText(T(" หนา 3\n6"))
    assert note.toPlainText() == "40 หนา 3\n6"

    for kind in (QSpinBox, QDoubleSpinBox):
        box = add(kind())
        box.setMaximum(99999)
        box.selectAll()
        type_thai(box, "1250")
        assert box.value() == 1250 and box.text().replace(",", "").startswith("1250")

    pick = QComboBox()
    pick.setEditable(True)
    type_thai(add(pick), "84")
    assert pick.currentText() == "84"

    day = add(QDateEdit(QDate(2026, 12, 25)))
    day.setDisplayFormat("dd/MM/yyyy")
    assert day.text() == "25/12/2026"

    table = add(QTableWidget(1, 1))
    table.setCurrentCell(0, 0)
    type_thai(table, "3")  # typing on a cell opens its box
    editor = table.findChild(QLineEdit)
    assert editor is not None and editor.text() == "3"
