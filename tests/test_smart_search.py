"""The search of the program: words in any order, without dashes and brackets, numbers by their beginning."""

import pytest

from partlist_studio.core.smart_search import Matcher, find, matcher_for, words

ROWS = [
    ("RRS-A-022-R-60", "เสาหน้า(ขวา) 60"), ("RRS-A-099-L-60", "เสาหน้า(ซ้าย) 60"), ("RRS-A-022-R-260", "เสาหน้า(ขวา) 260"),
    ("RRS-A-017", "หน้าโปร 80"), ("RRS-A-017-40", "หน้าโปร 40"), ("RRS-T-024-80-L", "บังอาย T80(ซ้าย)"),
    ("RRS-A-019-209-2-50", "ฝาข้าง(209)กระบะ2.50"), ("RRS-A-019-188-5-2-30", "ฝาข้าง(188.5)กระบะ2.30"),
    ("04-B00 -0001", "ท่อเหล็กกลมดำ 2\"x2มม"), ("01-B00 -0004", "เหล็กแผ่นดำ 3 มม.4x8ฟุต"), ("RRS-T-030-L", "หูยึด Champ"),
    ("01-B00 -0099", "เหล็กแผ่นดำ 14x80"),
]


def codes(query):
    return [ROWS[i][0] for i, _s in find(query, ROWS)]


@pytest.mark.parametrize("query, first", [
    ("เสาหน้า 60 ขวา", "RRS-A-022-R-60"), ("ขวา 60 เสาหน้า", "RRS-A-022-R-60"), ("เสาหน้าขวา60", "RRS-A-022-R-60"),
    ("rrsa017", "RRS-A-017"), ("a-017-40", "RRS-A-017-40"), ("บังอายซ้าย", "RRS-T-024-80-L"),
    ("ฝาข้าง 2.5", "RRS-A-019-209-2-50"), ("ฝาข้าง 2.50", "RRS-A-019-209-2-50"), ("099 60", "RRS-A-099-L-60"),
    ("99 60", "RRS-A-099-L-60"), ("ท่อ 2 นิ้ว", "04-B00 -0001"), ("แผ่น 4*8 3 mm", "01-B00 -0004"),
    ("a-22-60", "RRS-A-022-R-60"), ("champ ซ้าย", "RRS-T-030-L"),
])
def test_found_the_way_people_type(query, first):
    assert codes(query)[0] == first


def test_numbers_begin_where_a_number_begins():
    assert codes("เสาหน้า 60 ขวา") == ["RRS-A-022-R-60"]  # not the 260
    assert "01-B00 -0099" not in codes("4x8")
    assert codes("18")[:1] == ["RRS-A-019-188-5-2-30"]
    assert codes("ฝาข้าง 2.3") == ["RRS-A-019-188-5-2-30"]


def test_loose_only_when_nothing_is_found():
    assert set(codes("เสาหนา")) == {"RRS-A-022-R-60", "RRS-A-099-L-60", "RRS-A-022-R-260"}  # the tone mark forgotten
    assert codes("ท่อกลม") == ["04-B00 -0001"]  # ท่อ…กลม
    assert codes("ไม่มีของนี้") == [] and codes("xyz-9") == []
    assert not matcher_for("หน้าโปร", ROWS).loose and matcher_for("เสาหนา", ROWS).loose


def test_the_side_of_the_name_wins_over_the_code():
    assert Matcher("ขวา")(("RRS-T-1-R", "หูยึด"))
    assert not Matcher("ขวา")(("RRS-T-1-R", "หูยึด(ซ้าย)"))


def test_empty_and_odd_queries():
    assert len(find("", ROWS)) == len(ROWS) and len(find("  - () ", ROWS)) == len(ROWS)
    assert words("เสาหน้า(ขวา) 60") == ["เสาหน้า", "ขวา", "60"]
    for odd in ("[", "\\", "*", "..", "\u0e51\u0e52", "\u0e49", "a" * 300, "ก" * 200):
        find(odd, ROWS)
    assert Matcher("60")(()) == 0 and Matcher("60")(("", None)) == 0
