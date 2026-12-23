"""ติดตามใบสั่งซื้อ: the PO tables of Express (made here, never the company's), ใบขอซื้อ, what came and what is late."""

from datetime import date, timedelta

import pytest
from test_express_db import make_dbf

from partlist_studio.core import express_po as xpo
from partlist_studio.core import purchasing as buy
from partlist_studio.core.catalog import code_finder
from partlist_studio.core.movements import DocLine, Ledger, StockDoc
from partlist_studio.core.replenish import RS_COMING, RS_ORDER, SRC_BOUGHT, SRC_CURRENT, compute
from partlist_studio.core.stock import StockItem, StockList, _key

TODAY = date.today()
HEAD = [("PORECTYP", "C", 1, 0), ("PONUM", "C", 12, 0), ("PODAT", "D", 8, 0), ("SUPCOD", "C", 10, 0), ("YOUREF", "C", 30, 0),
        ("RCVDAT", "D", 8, 0), ("CMPLDAT", "D", 8, 0), ("DOCSTAT", "C", 1, 0)]
BODY = [("PORECTYP", "C", 1, 0), ("PONUM", "C", 12, 0), ("STKCOD", "C", 20, 0), ("STKDES", "C", 50, 0), ("ORDQTY", "B", 8, 2),
        ("CANCELQTY", "B", 8, 2), ("REMQTY", "B", 8, 2), ("UNITPR", "B", 8, 2), ("TQUCOD", "C", 2, 0), ("TFACTOR", "B", 8, 2)]


def ago(n):
    return TODAY - timedelta(days=n)


@pytest.fixture
def folder(tmp_path):
    """Two suppliers: V1 delivers within 4 days (6 complete POs), V2 has not enough history."""
    root = tmp_path / "DATA"
    root.mkdir()
    head = [["0", "PO*NEW**", ago(1), "V1", "", ago(1), None, "N"]]
    body = []

    def po(no, day, sup, status, lines, ref="", due=None, done=None):
        head.append(["0", no, day, sup, ref, due or day, done, status])
        for code, name, qty, off, left, price, unit, factor in lines:
            body.append(["0", no, code, name, qty, off, left, price, unit, factor])

    for i in range(6):
        po(f"PO690000{i}", ago(150 - i * 20), "V1", "M", [("A-01", "แผ่นเหล็ก", 10.0, 0.0, 0.0, 100.0 + i, "01", 1.0)],
           done=ago(150 - i * 20 - (4 if i == 5 else 2)))
    po("PO6900010", ago(9), "V1", "N", [("A-01", "แผ่นเหล็ก", 20.0, 0.0, 12.0, 0.0, "01", 1.0), ("B-02", "น็อต", 5.0, 1.0, 0.0, 2.0, "02", 1.0)], "STOCK")
    po("PO6900011", ago(1), "V2", "N", [("B-02", "น็อต", 3.0, 0.0, 3.0, 1200.0, "03", 100.0)], due=TODAY + timedelta(days=5))
    po("PO6900012", ago(2), "V2", "C", [])
    po("PO6800001", ago(300), "V2", "N", [("C-03", "ของที่ลืมปิด", 4.0, 0.0, 4.0, 9.0, "01", 1.0)])
    po("PO6900013", ago(4), "V1", "N", [])  # no lines yet
    make_dbf(root / "POPR.DBF", HEAD, head)
    make_dbf(root / "POPRIT.DBF", BODY, body, deleted={0}, eof=True)
    make_dbf(root / "apmas.dbf", [("SUPCOD", "C", 10, 0), ("PRENAM", "C", 15, 0), ("SUPNAM", "C", 60, 0)],
             [["V1", "บจก.", "เหล็กตัวอย่าง"], ["V2", "", "ร้านน็อตตัวอย่าง"]])
    make_dbf(root / "istab.dbf", [("TABTYP", "C", 2, 0), ("TYPCOD", "C", 4, 0), ("SHORTNAM", "C", 15, 0), ("TYPDES", "C", 50, 0)],
             [["20", "01", "แผ่น", "แผ่น"], ["20", "02", "ตัว", "ตัว"], ["20", "03", "กล่อง", "กล่อง"], ["21", "01", "อื่น", "ไม่ใช่หน่วย"]])
    return root


@pytest.fixture
def stock():
    return StockList([StockItem(code="A-01", name="เหล็กแผ่น", unit="แผ่น", on_hand=2, min_qty=5, max_qty=15),
                      StockItem(code="B-02", name="น็อต", unit="ตัว", on_hand=0, min_qty=10, max_qty=20)])


def rr(ref, lines, status="บันทึกแล้ว"):
    return StockDoc("RR", f"RR-{ref}-{len(lines)}", ref=ref, status=status, lines=[DocLine(c, "", q) for c, q in lines])


# ---- the tables of Express -------------------------------------------------------------------------------------------
def test_reads_what_is_ordered_and_not_here(folder):
    assert xpo.has_orders(folder) and not xpo.has_orders(folder.parent) and not xpo.has_orders("")
    d = xpo.read(folder)
    by = {o.no: o for o in d.orders}
    assert "PO6900010" in by and "PO6900013" not in by and "PO6900012" not in by and "PO*NEW**" not in by
    assert "PO6900000" not in by  # complete long ago
    o = by["PO6900010"]
    assert (o.vendor, o.ref, o.due, o.status) == ("บจก. เหล็กตัวอย่าง", "STOCK", None, "N")
    assert [(x.code, x.ordered, x.left, x.unit) for x in o.lines] == [("A-01", 20, 12, "แผ่น"), ("B-02", 4, 0, "ตัว")]
    box = by["PO6900011"]
    assert (box.lines[0].ordered, box.lines[0].left, box.lines[0].price) == (300, 300, 12)  # 3 boxes of 100, in stock units
    assert box.due == TODAY + timedelta(days=5)
    assert d.usual["V1"].n == 6 and d.usual["V1"].middle == 2 and d.usual_of("V1").most == 2
    assert d.usual_of("V2") is d.usual_all
    last = d.last[_key("A-01")]
    assert last.when == ago(9) and last.price == 105 and last.vendor == "บจก. เหล็กตัวอย่าง"  # the last PO has no price: the one before
    assert sum(d.bought[_key("A-01")].values()) == 50 + 8  # the first line of the file is deleted


def test_the_stamp_tells_when_to_read_again(folder):
    before = xpo.stamp(folder)
    assert before and xpo.stamp(folder.parent) == () and xpo.read(folder).stamp == before
    f = folder / "POPR.DBF"
    f.write_bytes(f.read_bytes() + b"\0")
    assert xpo.stamp(folder) != before
    with pytest.raises(ValueError):
        xpo.read(folder.parent)


# ---- one list ----------------------------------------------------------------------------------------------------------
def test_late_waiting_and_forgotten(folder, stock):
    rows = {o.no: o for o in buy.orders(buy.RequestBook(), xpo.read(folder), [], code_finder(stock))}
    late, soon, old = rows["PO6900010"], rows["PO6900011"], rows["PO6800001"]
    assert late.status == buy.PO_PART and late.late and late.usual == 2 and late.days == 9
    assert [x.code for x in late.left_lines] == ["A-01"] and late.lines[0].name == "แผ่นเหล็ก"
    assert soon.status == buy.PO_WAIT and not soon.late and soon.expected == (TODAY + timedelta(days=5)).isoformat()
    assert old.old and not old.late  # open for 300 days: forgotten in Express, not late
    assert [o.no for o in buy.sort_for_work(list(rows.values())) if o.is_open] == ["PO6900010", "PO6900011", "PO6800001"]
    on = buy.on_order(list(rows.values()))
    assert on[_key("A-01")].qty == 12 and on[_key("B-02")].qty == 300 and _key("C-03") not in on


def test_a_receipt_counts_at_once_and_only_once(folder, stock):
    data, find = xpo.read(folder), code_finder(stock)

    def left(docs):
        o = next(o for o in buy.orders(buy.RequestBook(), data, docs, find) if o.no == "PO6900010")
        return o.lines[0].left, o.status

    assert left([rr("PO6900010", [("A-01", 8)])]) == (12, buy.PO_PART)  # the 8 Express knows already
    assert left([rr("po 6900010", [("A-01", 8)]), rr("6900010", [("a-01", 5)])]) == (7, buy.PO_PART)  # 5 more, not keyed yet
    assert left([rr("PO6900010", [("A-01", 30)])]) == (0, buy.PO_DONE)  # more than ordered: nothing left
    assert left([rr("PO6900010", [("A-01", 20)], "ยกเลิก")]) == (12, buy.PO_PART)
    more = rr("PO6900010", [("A-01", 8)])  # Express knew 8 when this was saved: these are 8 others
    buy.note_seen(more, data)
    assert more.po_seen == {_key("A-01"): 8, _key("B-02"): 4} and left([more]) == (4, buy.PO_PART)
    data.orders = [o for o in data.orders if o.no == "PO6900010"]
    data.orders[0].lines[0].left = 4  # keyed into Express now: still 4 to come
    assert left([more]) == (4, buy.PO_PART)
    data.orders[0].lines[0].left = 12
    draft = [rr("PO6900010", [("A-01", 5)], "ร่าง")]
    o = next(o for o in buy.orders(buy.RequestBook(), data, draft, find) if o.no == "PO6900010")
    assert o.lines[0].left == 12 and o.waiting == [draft[0].doc_no]


def test_two_lines_of_one_item_share_a_receipt():
    lines = [buy.OrderLine("A", "", "", 10, 4), buy.OrderLine("A", "", "", 10, 0)]
    buy._share(lines, {_key("A"): 13}, _key)
    assert [x.received for x in lines] == [10, 3]


# ---- ใบขอซื้อ ----------------------------------------------------------------------------------------------------------
def test_request_to_po_to_received_without_express(stock):
    book, find, docs = buy.RequestBook(), code_finder(stock), []
    req = book.new([buy.RequestLine("A-01", "เหล็กแผ่น", 10, "แผ่น"), buy.RequestLine("B-02", "น็อต", 5, "ตัว")], vendor="ร้าน ก")
    assert req.no == f"PR{(TODAY.year + 543) % 100:02d}{TODAY.month:02d}-0001" and book.new([], "").no.endswith("-0002")
    book.requests.pop()

    def now():
        return buy.orders(book, None, docs, find)[0]

    assert now().status == buy.PR_WAIT and now().no == req.no
    assert buy.on_order([now()])[_key("A-01")].asked == 10
    req.po_no, req.po_at = "PO6912099", TODAY.isoformat()
    o = now()
    assert (o.no, o.pr_no, o.status, o.express) == ("PO6912099", req.no, buy.PO_WAIT, False)
    docs.append(rr("PO6912099", [("A-01", 4)]))
    docs.append(rr(req.no, [("A-01", 6), ("B-02", 1)]))  # received on the number of the request: the same order
    assert now().status == buy.PO_PART and [x.left for x in now().lines] == [0, 4]
    req.closed = buy.PO_CLOSED
    assert now().status == buy.PO_CLOSED and not buy.on_order([now()])
    again = buy.RequestBook.from_dict(book.to_dict())
    assert again.requests[0] == req and again.counters == book.counters and again.find(req.no) is again.requests[0]


def test_a_request_finds_its_po_in_express(folder, stock):
    book = buy.RequestBook()
    req = book.new([buy.RequestLine("A-01", "เหล็กแผ่น", 20, "แผ่น")], ago(10).isoformat(), vendor_code="V1")
    data = xpo.read(folder)
    assert buy.link_requests(book, data) == []
    choice = buy.po_choices(req, data, code_finder(stock))
    assert choice[0][0] == "PO6900010" and "ตรง 1/1 รายการ" in choice[0][1]
    assert buy.po_choices(req, data, code_finder(stock), taken=["PO6900010"]) == []
    next(o for o in data.orders if o.no == "PO6900010").ref = f"stock {req.no.lower()}"  # typed in the box อ้างอิง
    assert buy.link_requests(book, data) == [req] and req.po_no == "PO6900010"
    rows = buy.orders(book, data, [], code_finder(stock))
    assert sum(1 for o in rows if req.no in (o.no, o.pr_no)) == 1 and next(o for o in rows if o.pr_no).express


def test_one_request_per_supplier_with_the_last_price(folder):
    data = xpo.read(folder)
    lines = [buy.RequestLine("A-01", "", 1), buy.RequestLine("B-02", "", 2), buy.RequestLine("NEW", "", 3)]
    groups = buy.split_by_vendor(lines, data)
    assert [(g[0], [x.code for x in g[2]]) for g in groups] == [("V2", ["B-02"]), ("V1", ["A-01"]), ("", ["NEW"])] or \
        [(g[0], [x.code for x in g[2]]) for g in groups] == [("V1", ["A-01"]), ("V2", ["B-02"]), ("", ["NEW"])]
    assert lines[0].price == 105 and lines[1].price == 12 and lines[2].price == 0


def test_receiving_makes_an_rr_that_names_the_po(folder, stock):
    o = next(o for o in buy.orders(buy.RequestBook(), xpo.read(folder), [], code_finder(stock)) if o.no == "PO6900010")
    doc = buy.receipt(o, {0: 12, 1: 0}, "ST01")
    assert (doc.doc_type, doc.ref, doc.vendor) == ("RR", "PO6900010", "V1")
    assert [(x.code, x.qty, x.warehouse) for x in doc.lines] == [("A-01", 12, "ST01")]
    ledger = Ledger([doc])
    doc.doc_no = "RR1"
    buy.note_seen(doc, xpo.read(folder))
    ledger.post(doc, stock, StockList())
    after = next(x for x in buy.orders(buy.RequestBook(), xpo.read(folder), ledger.docs, code_finder(stock)) if x.no == o.no)
    assert stock.items[0].on_hand == 14 and after.lines[0].left == 0


def test_files_for_express_and_excel(folder, stock, tmp_path):
    from openpyxl import load_workbook

    book = buy.RequestBook()
    req = book.new([buy.RequestLine("A-01", "เหล็กแผ่น", 20, "แผ่น", 105)], vendor="บจก. เหล็กตัวอย่าง")
    buy.export_request(req, tmp_path / "pr.xlsx")
    cells = [c.value for row in load_workbook(tmp_path / "pr.xlsx").active.iter_rows() for c in row]
    assert any(req.no in str(c) for c in cells) and 2100 in cells
    rows = buy.orders(book, xpo.read(folder), [], code_finder(stock))
    buy.export_orders([o for o in rows if o.is_open], tmp_path / "po.xlsx")
    cells = [c.value for row in load_workbook(tmp_path / "po.xlsx").active.iter_rows() for c in row]
    assert "PO6900010" in cells and "PO6900011" in cells


# ---- what is ordered already is not asked for again ----------------------------------------------------------------------
def test_ordered_items_are_not_suggested_again(stock):
    def line(code, **kw):
        return next(x for x in compute(stock, **kw) if x.code == code)

    assert line("A-01").status == RS_ORDER and line("A-01").order_qty == 13
    x = line("A-01", coming={_key("A-01"): 12})
    assert x.status == RS_COMING and x.order_qty == 0
    x = line("A-01", coming={_key("A-01"): 2})  # not enough is coming
    assert x.status == RS_ORDER and x.order_qty == 11


def test_min_from_what_is_bought(stock):
    stock.items.append(StockItem(code="D-04", name="ไม่เคยเบิกในโปรแกรม", on_hand=1))
    buys = {_key("D-04"): {ago(n).isoformat(): 30.0 for n in (10, 60, 120)}, _key("A-01"): {ago(5).isoformat(): 9.0}}
    rows = {x.code: x for x in compute(stock, bought=buys)}
    assert rows["D-04"].source == SRC_BOUGHT and rows["D-04"].min_new == 7 and rows["D-04"].max_new == 14  # 0.5 a day
    assert rows["A-01"].source == SRC_CURRENT  # what a person set stays
    assert next(x for x in compute(stock) if x.code == "D-04").source == ""


def test_only_those_that_got_late_lately_are_warned_about():
    def po(no, days, usual):
        day = date(2026, 12, 5) - timedelta(days=days)
        return buy.Order(no, express=True, date=day.isoformat(), days=days,
                                expected=(day + timedelta(days=usual)).isoformat(), lines=[buy.OrderLine("A", "", "", 5)])

    rows = [po("soon", 3, 10), po("today", 10, 10), po("just", 12, 10), po("long", 60, 10), po("old", 200, 10)]
    assert [(o.no, o.overdue, o.late, o.just_late) for o in rows] == [
        ("soon", 0, False, False), ("today", 0, False, False), ("just", 2, True, True), ("long", 50, True, False),
        ("old", 0, False, False)]
    assert [o.no for o in buy.sort_for_work(rows)] == ["just", "long", "today", "soon", "old"]
