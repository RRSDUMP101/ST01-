"""แดชบอร์ดสโตร์ and the stock movements of Express (made-up tables): what moves, what lies still, what is below 0 - never money."""

import json
import os
from datetime import date, timedelta

import pytest
from conftest import ROOT
from test_express_db import make_dbf

from partlist_studio.core import express_moves, store_board
from partlist_studio.core.express_moves import MONTHS, month_text
from partlist_studio.core.movements import DocLine
from partlist_studio.core.stock import StockItem, _key

TODAY = date.today()
NOW = TODAY.year * 12 + TODAY.month - 1


@pytest.fixture()
def service(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    from mobile_demo import build_demo

    return build_demo(tmp_path)[1]


def _express(folder, movers=30, idle=0, first=NOW - 23):
    """STLOC / STMAS: `movers` items each with one issue in the month of its last movement, and four of a kind."""
    folder.mkdir(exist_ok=True)
    fields = [("STKCOD", "C", 20, 0), ("LOCCOD", "C", 4, 0), ("LOCBAL", "N", 14, 2), ("BEGBAL", "N", 14, 2), ("LMOVDAT", "D", 8, 0),
              ("LPURDAT", "D", 8, 0), ("LSELDAT", "D", 8, 0), *((f"QTY{i}", "N", 14, 2) for i in range(1, 13)),
              *((f"QTY{i}NY", "N", 14, 2) for i in range(1, 13))]

    def row(code, place, balance, begin, last, months, bought=None):
        return [code, place, balance, begin, last, bought, None, *(months.get(first + i, 0) for i in range(MONTHS))]

    rows, names = [], []
    for i in range(movers):
        day = TODAY - timedelta(days=11 * i)
        rows.append(row(f"M-{i:02d}", "01", 5, 9, day, {day.year * 12 + day.month - 1: -4}))
        names.append([f"M-{i:02d}", f"ของ {i}", "01"])
    for i in range(idle):
        rows.append(row(f"I-{i:02d}", "01", 1, 1, None, {}))
        names.append([f"I-{i:02d}", "ของไม่ขยับ", "01"])
    rows += [row("TWO", "01", 7, 0, TODAY, {NOW: 10}, TODAY), row("TWO", "02", -3, 0, TODAY - timedelta(days=40), {NOW: -3}),
             row("SOLD", "01", -8, 0, TODAY, {NOW: -8}), row("", "01", 1, 1, None, {})]
    names += [["TWO", "ของสองคลัง", "01"], ["SOLD", "กระบะขาย", "02"]]
    make_dbf(folder / "STLOC.DBF", fields, rows)
    make_dbf(folder / "STMAS.DBF", [("STKCOD", "C", 20, 0), ("STKDES", "C", 50, 0), ("QUCOD", "C", 2, 0)], names)
    return folder


def test_express_tables_are_read_and_the_first_month_is_found(tmp_path):
    folder = _express(tmp_path / "xp")
    assert express_moves.has_moves(folder) and not express_moves.has_moves(tmp_path)
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    data = express_moves.read(folder, {"01": "ชิ้น", "02": "คัน"})
    assert data.first == NOW - 23 and data.slots()[-1] == (month_text(NOW), 23) and len(data.slots()) == 12
    two, sold = data.items[_key("TWO")], data.items[_key("SOLD")]
    assert (two.balance, two.places, two.last, two.came, two.unit) == (4, {"01": 7, "02": -3}, TODAY, True, "ชิ้น")
    assert two.months[23] == 7 and not sold.came and sold.unit == "คัน" and "" not in data.items
    assert before == {f.name: f.read_bytes() for f in folder.iterdir()}  # read only
    assert express_moves.stamp(folder) == data.stamp and express_moves.stamp("") == ()


def test_months_are_not_guessed_from_a_few_items(tmp_path):
    data = express_moves.read(_express(tmp_path / "few", movers=3, idle=40), {})
    assert data.first is None and data.slots() == [] and data.items


def test_a_number_for_every_question_and_the_lists_agree(service):
    d = service.board()
    tiles = {t["key"]: t["value"] for t in d["tiles"]}
    assert list(tiles) == ["stock", "still", "minus", "low", "count", "po"]
    assert tiles["stock"] == len(service.board_list("stock")) == sum(s["count"] for s in d["still"])
    assert tiles["still"] == len(service.board_list("still")) == sum(s["count"] for s in d["still"] if s["long"]) > 0
    assert tiles["minus"] == len(service.board_list("minus", "real")) == 1 and d["minus"]["never"] == len(service.board_list("minus", "never")) == 1
    for s in d["still"]:
        assert len(service.board_list("still", s["key"])) == s["count"], s
    for m in d["months"]:
        rows = service.board_list("month", m["month"])
        assert (sum(r["plus"] > 0 for r in rows), sum(r["less"] > 0 for r in rows)) == (m["plus"], m["less"])
    assert len(d["months"]) == 12 and d["months"][-1]["month"] == f"{TODAY:%Y-%m}" and d["moved"] and d["dated"]


def test_labour_is_no_stock_and_what_never_came_in_is_apart(service):
    codes = {k: [r["code"] for r in service.board_list(k)] for k in store_board.LISTS}
    assert not any("ZZ-LABOUR" in c for c in codes.values())
    assert [r["code"] for r in service.board_list("minus", "real")] == ["ZZ-WASH-08"]
    assert [r["code"] for r in service.board_list("minus", "never")] == ["ZZ-BODY-3R"] and "ZZ-BODY-3R" not in codes["used"]
    assert codes["used"][0] in ("ZZ-NUT-08", "ZZ-WASH-08", "RRS-A-033", "RRS-A-127", "01-B00-030", "04-B00-012", "RRS-T-004")
    assert codes["still"][0] == "ZZ-BELT-02"  # the longest without a movement first
    bolt = next(r for r in service.board_list("used") if r["code"] == "ZZ-NUT-08")
    assert bolt["used_months"] == 8 and not bolt["known"] and bolt["cover"] > 0  # 4 months more came in than went out


def test_no_money_is_sent_or_exported(service, tmp_path):
    for i in service.state.stock.items:
        i.unit_cost = 98765.4
    text = json.dumps([service.board(), *(service.phone_board_list(k) for k in store_board.LISTS)], ensure_ascii=False)
    assert "98765" not in text and not any(w in text for w in ("cost", "price", "บาท", "ราคา", "มูลค่า"))
    from openpyxl import load_workbook

    out = tmp_path / "still.xlsx"
    store_board.export_board("still", "", service.board_list("still"), out)
    cells = [str(c.value) for r in load_workbook(out).active.iter_rows() for c in r if c.value is not None]
    assert "ZZ-BELT-02" in cells and not any("98765" in c or "ราคา" in c for c in cells)


def test_without_express_the_documents_of_the_program_are_counted(service):
    state = service.state
    state.move_data = None
    service.bump()
    d = service.board()
    assert not d["dated"] and not d["moved"] and d["tiles"][1]["value"] == "–" and "ตั้งโฟลเดอร์" in d["source"]
    item = state.stock.items[0]
    doc = state.ledger.new_doc("OU", [DocLine(item.code, item.name, 2, item.unit_name, "01", 0)])
    state.post_doc(doc)
    service.bump()
    d = service.board()
    assert d["dated"] and d["months"][-1]["less"] == 1 and [r["code"] for r in service.board_list("used")] == [item.code]
    state.stock.items.append(StockItem(code="NEG", name="ติดลบ", unit="ชิ้น", on_hand=-3))
    service.bump()
    row = service.board_list("minus", "real")[0]
    assert row["code"] == "NEG" and row["minus"] == [("ในโปรแกรม", -3)]


def test_nothing_is_added_twice_when_a_document_was_keyed_into_express(service):
    """The same issue is in the program and in Express: the one that knows more counts."""
    state = service.state
    code = "RRS-A-033"
    before = next(r for r in service.board_list("used") if r["code"] == code)["used"]
    item = next(i for i in state.stock.items if i.code == code)
    state.post_doc(state.ledger.new_doc("OU", [DocLine(code, item.name, 1, item.unit_name, "01", 0)]))
    service.bump()
    assert next(r for r in service.board_list("used") if r["code"] == code)["used"] == before


def test_an_empty_store_says_so(service):
    service.state.stock.items.clear()
    service.state.move_data = None
    service.bump()
    d = service.board()
    assert not d["has_stock"] and d["used"] == [] and service.phone_board_list("nonsense")["rows"] == []


def test_the_simulated_picture_is_drawn_once_and_named_after_its_shape(service):
    from PIL import Image

    from partlist_studio.core import still

    item = next(i for i in service.state.stock.items if i.code == "RRS-T-022-L-84")
    path, model = service.still(item)
    data = still.picture(model)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    im = Image.open(path)
    assert im.format == "JPEG" and im.size == still.SIZE and len(data) < 120_000
    grey = im.convert("L")
    w, h = im.size
    floor, steel = grey.crop((0, 0, 60, h)), grey.crop((w // 2 - 60, h // 2 - 40, w // 2 + 60, h // 2 + 40))
    mean = sum(k * n for k, n in enumerate(floor.histogram())) / (60 * h)
    assert 70 < mean < 175 and sum(n > 0 for n in floor.histogram()) > 25  # concrete with its grit beside the piece, no blank paper
    low, high = steel.getextrema()
    assert high - low > 40  # light and shade on the steel
    assert still.picture(model) == data  # the same piece looks the same every time
    assert service.still(item)[0] == path and os.sep + "stills" + os.sep in str(path)


def test_a_simulated_picture_cannot_be_made_of_nothing():
    from partlist_studio.core import still

    with pytest.raises(ValueError):
        still.draw([])


def test_steel_and_concrete_are_worked_out_once_on_a_computer(tmp_path, monkeypatch):
    import numpy as np

    from partlist_studio.core import still_room as room

    makers = (room._metal, room._grain, room._floor)

    def next_start():
        for m in makers:
            m.cache_clear()

    monkeypatch.setattr(room, "_home", None)
    monkeypatch.setattr(room, "FLOORS", (300.0,))
    next_start()
    room.keep_in(tmp_path / "room")
    (tmp_path / "room").mkdir()
    (tmp_path / "room" / "metal-0.npy").write_bytes(b"made another way")
    room.prepare(lambda: True)  # the program is being closed
    assert [f.name for f in (tmp_path / "room").iterdir()] == ["metal-0.npy"]
    room.prepare()
    names = sorted(f.name for f in (tmp_path / "room").iterdir())
    assert names == sorted(f"{n}-{room.STYLE}.npy" for n in ("metal", "grain", "floor300"))
    first = [room.metal().data, room.grain().data, room.floor(200)[0].data]
    # from now on they are read
    next_start()
    for name in ("_make_metal", "_make_grain", "_make_floor"):
        monkeypatch.setattr(room, name, lambda *_a: pytest.fail("made again"))
    again = [room.metal().data, room.grain().data, room.floor(200)[0].data]
    assert all(np.array_equal(a, b) for a, b in zip(first, again))
    # a damaged file is no reason to go without a picture
    next_start()
    file = tmp_path / "room" / f"metal-{room.STYLE}.npy"
    good = file.read_bytes()
    file.write_bytes(good[:5000])
    monkeypatch.setattr(room, "_make_metal", lambda: first[0][:512 * 512].reshape(512, 512, 4))
    assert np.array_equal(room.metal().data, first[0]) and file.read_bytes() == good
    next_start()
