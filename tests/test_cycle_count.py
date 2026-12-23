"""ทยอยนับสต็อก: which items today, the walk, when they come again, how far."""

from datetime import date, timedelta

from partlist_studio.core import cycle_count as cc
from partlist_studio.core.movements import Movement
from partlist_studio.core.stock import StockItem, StockList, _key

TODAY = date(2026, 12, 7)


def stock(n=40):
    return StockList([StockItem(code=f"P-{i:02d}", name=f"ชิ้น {i}", on_hand=5 if i % 2 else 0, location=f"S-{(n - i):02d}") for i in range(n)])


def where(item):
    return item.location


def moves(code, days, doc_type="PD"):
    return [Movement((TODAY - timedelta(days=d)).isoformat(), doc_type, "x", code, "", -1) for d in days]


def test_the_most_useful_first_and_one_walk():
    s, book = stock(), cc.CountBook(per_day=5)
    s.items[4].on_hand = -3
    used = moves("P-10", range(1, 12)) + moves("P-11", range(1, 9), "AJ")
    items, new = cc.plan(book, s, used, needed=["P-20"], where=where, today=TODAY)
    codes = {i.code for i in items}
    assert new and len(items) == 5 and {"P-04", "P-10", "P-20"} <= codes  # negative, used, needed by a job
    assert [i.location for i in items] == sorted(i.location for i in items)
    assert book.why[_key("P-04")] == "minus" and book.why[_key("P-10")] == "never"
    again, new = cc.plan(book, s, used, needed=["P-20"], where=where, today=TODAY)
    assert not new and again == items  # the list of a day stays


def test_what_was_not_counted_comes_first_tomorrow():
    s, book = stock(), cc.CountBook(per_day=4)
    first, _ = cc.plan(book, s, [], where=where, today=TODAY)
    book.record(first[0].code, 5, 5, "แอน", TODAY.isoformat() + "T09:00:00")
    p = cc.progress(book, s, TODAY)
    assert (p["today"], p["done"], p["never"], p["days_left"], p["right"], p["checked"]) == (4, 1, 39, 10, 1, 1)
    second, _ = cc.plan(book, s, [], where=where, today=TODAY + timedelta(days=1))
    codes = {i.code for i in second}
    assert {i.code for i in first[1:]} <= codes and first[0].code not in codes and len(second) == 4
    assert [book.why[_key(i.code)] for i in first[1:]] == ["left"] * 3


def test_everything_is_counted_in_time_and_starts_again():
    s, book, day, seen = stock(30), cc.CountBook(per_day=7), TODAY, []
    busy = moves("P-03", range(0, 60, 5))
    for _ in range(5):
        items, _new = cc.plan(book, s, busy, where=where, today=day)
        for i in items:
            seen.append(i.code)
            book.record(i.code, i.on_hand + (1 if i.code == "P-05" else 0), i.on_hand, "", day.isoformat() + "T10:00:00")
        day += timedelta(days=1)
    assert sorted(seen) == sorted(i.code for i in s.items)  # each once, then nothing is due
    assert cc.plan(book, s, busy, where=where, today=day)[0] == []
    p = cc.progress(book, s, day)
    assert p["never"] == 0 and p["days_left"] == 0 and (p["checked"], p["right"]) == (30, 29)
    later, _ = cc.plan(book, s, moves("P-03", range(0, 60, 5)), where=where, today=TODAY + timedelta(days=33))
    assert [i.code for i in later] == ["P-03"]  # used often: after 30 days


def test_fewer_or_more_a_day():
    s, book = stock(), cc.CountBook(per_day=6)
    items, _ = cc.plan(book, s, [], where=where, today=TODAY)
    book.record(items[5].code, 1, 1, "", TODAY.isoformat())
    book.per_day = cc.clamp(3)
    fewer, _ = cc.plan(book, s, [], where=where, today=TODAY)
    assert len(fewer) == 3 and items[5].code in {i.code for i in fewer}  # what is counted stays on the list
    book.per_day = cc.clamp("10")
    assert len(cc.plan(book, s, [], where=where, today=TODAY)[0]) == 10
    assert cc.clamp(1000) == 60 and cc.clamp("x") == cc.PER_DAY


def test_kept_on_disk_and_a_bad_line_is_left_out():
    book = cc.CountBook(per_day=9)
    book.record("P-01", 3, 5, "แอน")
    data = book.to_dict()
    data["last"]["BAD"] = {"code": "x"}
    again = cc.CountBook.from_dict(data)
    assert again.per_day == 9 and list(again.last) == [_key("P-01")] and not again.last[_key("P-01")].right
    assert cc.CountBook.from_dict(None).per_day == cc.PER_DAY


def test_adjustment_and_the_paper(tmp_path):
    from openpyxl import load_workbook

    s = stock(4)
    doc = cc.adjustment([(s.items[1], 7), (s.items[3], 5)], "แอน")
    assert doc.doc_type == "AJ" and [(x.code, x.qty) for x in doc.lines] == [("P-01", 2)] and "นับได้ 7 (ระบบ 5)" in doc.lines[0].remark
    assert cc.adjustment([(s.items[3], 5)]) is None
    cc.export_sheet(s.items, where, tmp_path / "n.xlsx")
    rows = [[c.value for c in r] for r in load_workbook(tmp_path / "n.xlsx").active.iter_rows()]
    assert any("P-01" in r for r in rows) and "คงเหลือ" not in str(rows)  # counting blind
