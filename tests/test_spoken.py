"""ค้นหาด้วยเสียง: Thai as a phone writes it down → what the search finds."""

import pytest
from conftest import ROOT

from partlist_studio.core.spoken import choose, variants

ROWS = [("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84", "P-POST-04"), ("RRS-T-022-R-84", "เสาหลัง(ขวา) 84", "P-POST-05"), ("RRS-T-023-R-60", "เสาหน้า(ขวา) 60", ""),
        ("RRS-A-017", "ตะขอเกี่ยว", ""), ("04-B00-012", "ท่อกลม 2 นิ้ว", ""), ("01-B00-025", "เหล็กแผ่นดำ 2.5 มม. 4x8 ฟุต", ""), ("X-1", "เหล็กสี่เหลี่ยม", "")]


@pytest.mark.parametrize("said, written", [
    ("อาร์อาร์เอส ที ศูนย์สองสอง", "rrs t 022"), ("อาร์อาร์เอสทีศูนย์สองสองขีดแปดสิบสี่", "rrst 022-84"), ("เสาหน้าหกสิบขวา", "เสาหน้า 60 ขวา"),
    ("ฝาข้างสองจุดห้า", "ฝาข้าง 2.5"), ("หนึ่งร้อยยี่สิบเอ็ด", "121"), ("สองพันห้าร้อย", "2500"), ("ท่อกลมสองนิ้ว", "ท่อกลม 2 นิ้ว"), ("เอ ศูนย์ หนึ่ง เจ็ด", "a 017"),
])
def test_codes_and_numbers_said_in_words(said, written):
    assert written in variants(said) and variants(said)[0] == said


@pytest.mark.parametrize("word", ["ห้ามใช้", "เหล็กสี่เหลี่ยม", "น้ำมันดีเซล", "เอาของออก", "ที่เก็บของ", "สีเทา"])
def test_words_stay_words(word):
    assert variants(word) == [word]


@pytest.mark.parametrize("heard, code", [
    (["อาร์อาร์เอส ที ศูนย์สองสอง แอล"], "RRS-T-022-L-84"), (["rrs t 022 r 84"], "RRS-T-022-R-84"), (["เสาหน้าหกสิบขวา"], "RRS-T-023-R-60"),
    (["เอ ศูนย์ หนึ่ง เจ็ด"], "RRS-A-017"), (["เหล็กแผ่นดำสองจุดห้า"], "01-B00-025"), (["ท่อกลมสองนิ้ว"], "04-B00-012"),
    (["เหล็กสี่เหลี่ยม"], "X-1"), (["อาหารที่ 022", "อาร์อาร์เอสที 022 แอล"], "RRS-T-022-L-84"),  # the first guess is wrong, the second is found
])
def test_the_guess_that_finds_something_is_taken(heard, code):
    from partlist_studio.core.smart_search import find

    text, hits = choose(heard, ROWS)
    assert hits >= 1 and ROWS[find(text, ROWS)[0][0]][0] == code


def test_nothing_found_and_nothing_said():
    assert choose(["ช้างบินได้"], ROWS) == ("ช้างบินได้", 0)
    assert choose(["ทีเก้าเก้าเก้า"], ROWS) == ("t 999", 0)  # as it would be typed: one letter may be put right
    assert choose([], ROWS) == ("", 0) and choose(["  "], ROWS) == ("", 0)


def test_the_phone_asks_for_items_slots_and_orders(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    from mobile_demo import build_demo

    from partlist_studio.core.mobile import MobileError

    _state, s = build_demo(tmp_path)
    store, _t = s.pair(s.new_pair_code(role="store"), "แอน")
    worker, _t = s.pair(s.new_pair_code(role="station"), "สมชาย")
    assert s.heard(worker, ["เสาหน้าแปดสิบสี่ขวา"])["text"] == "เสาหน้า 84 ขวา"
    assert s.heard(store, ["พี โพสต์ ศูนย์สี่", "p-post ศูนย์สี่"], "locations")["text"] == "p-post 04"
    assert s.heard(store, ["ร้านเหล็กตัวอย่าง"], "orders")["hits"] == 1
    with pytest.raises(MobileError):
        s.heard(worker, ["ร้านเหล็กตัวอย่าง"], "orders")  # orders are not for every phone, spoken to or typed
    with pytest.raises(MobileError):
        s.heard(store, [])
    assert s.heard(store, ["x" * 5000] * 50)["hits"] == 0
