"""ติดตามใบสั่งซื้อ: ใบขอซื้อ (PR) → PO → รับบางส่วน → ค้างรับ.

Two sources on one list (orders()):
    Express     its own POs, read only (core/express_po.py) - nothing is typed twice
    the program ใบขอซื้อ made here (PR6912-0001). When the PO is typed in Express with that number in the box อ้างอิง the two are
                put together by themselves; or its PO number is typed here. Without the Express folder such an order
                is followed here alone.
How much of a line has come: what Express says (ordered - ค้างรับ), or what was received in this program (RR documents that
name the PO) on top of what Express had when they were saved (StockDoc.po_seen) - the larger of the two. So a receipt
counts at once here, and is not counted twice after it is keyed into Express, with or without its Express number.
Nothing here changes stock: receiving is an RR document as before.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .express_po import ST_CANCEL, ST_OPEN, PoData
from .movements import DocLine, StockDoc, ST_DRAFT, ST_POSTED, be_date
from .stock import _key

PR_WAIT = "ขอซื้อ รอออก PO"
PO_WAIT = "รอรับ"
PO_PART = "รับบางส่วน"
PO_DONE = "รับครบแล้ว"
PO_CLOSED = "ปิดใบแล้ว"
PO_CANCEL = "ยกเลิก"
OPEN_STATES = (PO_WAIT, PO_PART)
STATES = (PR_WAIT, PO_WAIT, PO_PART, PO_DONE, PO_CLOSED, PO_CANCEL)
OLD_DAYS = 90  # open longer than this: nearly always forgotten, not on its way
WARN_DAYS = 14  # a PO is warned about for so many days after it should have come


def ref_key(text: str) -> str:
    """'PO 6902914', 'po6902914' and '6902914' are the same PO."""
    key = re.sub(r"[^0-9A-Zก-๙]", "", (text or "").upper())
    return "PO" + key if re.fullmatch(r"\d{6,8}", key) else key


# ---- ใบขอซื้อ made in this program -----------------------------------------------------------------------------------
@dataclass
class RequestLine:
    code: str
    name: str
    qty: float
    unit: str = ""
    price: float = 0
    remark: str = ""


@dataclass
class Request:
    no: str
    date: str = field(default_factory=lambda: date.today().isoformat())
    vendor_code: str = ""
    vendor: str = ""
    job: str = ""
    due: str = ""  # wanted on
    remark: str = ""
    lines: list[RequestLine] = field(default_factory=list)
    po_no: str = ""  # number of the PO in Express
    po_at: str = ""
    closed: str = ""  # PO_CLOSED / PO_CANCEL
    closed_at: str = ""
    closed_by: str = ""
    reason: str = ""
    created_by: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> Request:
        lines = [RequestLine(**{k: v for k, v in x.items() if k in RequestLine.__dataclass_fields__})
                 for x in data.get("lines", [])]
        return cls(lines=lines, **{k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "lines"})


@dataclass
class RequestBook:
    requests: list[Request] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    numbers = None  # callable(date) on a PC that shares the data of another one: that one gives the numbers

    def next_no(self, when: str | None = None) -> str:
        """PR6912-0001: PR + Buddhist year (2 digits) + month + running number."""
        if self.numbers is not None:
            return self.numbers(when)
        d = date.fromisoformat((when or date.today().isoformat())[:10])
        prefix = f"PR{(d.year + 543) % 100:02d}{d.month:02d}"
        n, used = self.counters.get(prefix, 0) + 1, {r.no for r in self.requests}
        while f"{prefix}-{n:04d}" in used:
            n += 1
        self.counters[prefix] = n
        return f"{prefix}-{n:04d}"

    def new(self, lines: list[RequestLine], when: str = "", **kw) -> Request:
        when = when or date.today().isoformat()
        req = Request(self.next_no(when), when, lines=lines, **kw)
        self.requests.append(req)
        return req

    def find(self, no: str) -> Request | None:
        key = ref_key(no)
        return next((r for r in self.requests if key and key in (ref_key(r.no), ref_key(r.po_no))), None)

    def to_dict(self) -> dict:
        return {"requests": [asdict(r) for r in self.requests], "counters": self.counters}

    @classmethod
    def from_dict(cls, data: dict | None) -> RequestBook:
        data = data or {}
        return cls([Request.from_dict(r) for r in data.get("requests", []) if r.get("no")], dict(data.get("counters") or {}))


# ---- one list of both ----------------------------------------------------------------------------------------------
@dataclass
class OrderLine:
    code: str  # the code of the stock item when the program has it
    name: str
    unit: str
    ordered: float
    received: float = 0
    price: float = 0
    known: bool = True  # in the stock of the program

    @property
    def left(self) -> float:
        return round(max(0.0, self.ordered - self.received), 6)


@dataclass
class Order:
    no: str  # the PO number, or the PR number while there is no PO
    pr_no: str = ""
    express: bool = False  # read from Express
    date: str = ""
    vendor_code: str = ""
    vendor: str = ""
    ref: str = ""  # อ้างอิง in Express (chassis / customer), the job of a PR
    due: str = ""  # กำหนดรับ, when one was given
    expected: str = ""  # the day it should have come by
    usual: float = 0  # days this supplier normally needs
    days: int = 0  # since it was ordered
    status: str = PO_WAIT
    lines: list[OrderLine] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)  # receipts of it not saved yet: a draft RR, one a phone sent

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATES

    @property
    def old(self) -> bool:
        return self.is_open and self.days > OLD_DAYS

    @property
    def overdue(self) -> int:
        """Days past the day it should have come; 0 while there is time, and for the forgotten ones."""
        day, expected = _iso(self.date), _iso(self.expected)
        if not self.is_open or self.old or day is None or expected is None:
            return 0
        return max(0, (day + timedelta(days=self.days) - expected).days)

    @property
    def late(self) -> bool:
        return self.overdue > 0

    @property
    def just_late(self) -> bool:
        """Late, and somebody can still do something about it: these are warned about. Those that are late for longer
        are often complete but not closed in Express - they stay in the list, a warning that never ends is not read."""
        return 0 < self.overdue <= WARN_DAYS

    @property
    def came(self) -> float:
        """0 … 1: how much of it has come."""
        want = sum(x.ordered for x in self.lines)
        return sum(min(x.received, x.ordered) for x in self.lines) / want if want else 1.0

    @property
    def left_lines(self) -> list[OrderLine]:
        return [x for x in self.lines if x.left > 0]


def note_seen(doc: StockDoc, data: PoData | None) -> None:
    """An RR is being saved: remember what Express had received of its PO until now."""
    if doc.doc_type != "RR" or not doc.ref or data is None:
        return
    key = ref_key(doc.ref)
    seen: dict[str, float] = defaultdict(float)
    for po in data.orders:
        if ref_key(po.no) == key:
            for x in po.lines:
                seen[_key(x.code)] += x.ordered - x.left
    doc.po_seen = {k: round(q, 6) for k, q in seen.items() if q}


def receipts(docs) -> dict[str, list[StockDoc]]:
    """{ref_key: the saved RR documents that name this PO (or PR)}, in the order they were saved."""
    out: dict[str, list[StockDoc]] = defaultdict(list)
    for d in docs:
        if d.doc_type == "RR" and d.status == ST_POSTED and d.ref:
            out[ref_key(d.ref)].append(d)
    return out


def came_here(docs: list[StockDoc], canon) -> dict[str, float]:
    """{item: received}, going by the RR documents of one order."""
    out: dict[str, float] = defaultdict(float)
    for d in sorted(docs, key=lambda d: d.posted_at or d.date):
        for k, q in (d.po_seen or {}).items():
            out[canon(k)] = max(out[canon(k)], q)
        for ln in d.lines:
            out[canon(ln.code)] += ln.qty
    return out


def _share(lines: list[OrderLine], came: dict[str, float], canon) -> None:
    """What this program received, put on the lines one after the other; a line keeps what Express knows when that is more."""
    left = dict(came)
    express = defaultdict(float)
    for x in lines:
        express[canon(x.code)] += x.received
    for x in lines:
        key = canon(x.code)
        extra = left.get(key, 0) - express[key]
        if extra > 0:  # not in Express yet
            take = min(extra, x.left)
            x.received = round(x.received + take, 6)
            left[key] -= take


def _expected(day: date, due: date | None, most: float) -> str:
    return (due or day + timedelta(days=max(1, round(most)))).isoformat()


def _status(lines: list[OrderLine]) -> str:
    if not any(x.left > 0 for x in lines):
        return PO_DONE
    return PO_PART if any(x.received > 0 for x in lines) else PO_WAIT


def orders(book: RequestBook, data: PoData | None, docs, find=None, submissions=(), today: date | None = None) -> list[Order]:
    """Every order, the newest first. find(code) → the stock item (None: codes are compared as they are)."""
    today = today or date.today()
    find = find or (lambda _code: None)

    def canon(code: str) -> str:
        item = find(code)
        return _key(item.code if item is not None else code)

    here = receipts(docs)
    waits: dict[str, list[str]] = defaultdict(list)
    for d in docs:
        if d.doc_type == "RR" and d.status == ST_DRAFT and d.ref:
            waits[ref_key(d.ref)].append(d.doc_no)
    for s in submissions:
        if s.is_open and getattr(s, "ref", ""):
            waits[ref_key(s.ref)].append(f"มือถือ {s.by}")
    linked = {ref_key(r.po_no): r for r in book.requests if r.po_no}
    out: list[Order] = []
    seen: set[str] = set()

    def lines_of(rows) -> list[OrderLine]:
        lines = []
        for code, name, unit, qty, came, price in rows:
            item = find(code)
            lines.append(OrderLine(item.code if item is not None else code, name or (item.name if item is not None else ""),
                                   (item.unit_name if item is not None else "") or unit, qty, came, price, item is not None))
        return lines

    for po in (data.orders if data is not None else []):
        key = ref_key(po.no)
        seen.add(key)
        req = linked.get(key)
        usual = data.usual_of(po.vendor_code)
        order = Order(po.no, req.no if req else "", True, po.date.isoformat(), po.vendor_code, po.vendor, po.ref,
                      po.due.isoformat() if po.due else "", _expected(po.date, po.due, usual.most), usual.middle,
                      (today - po.date).days, lines=lines_of((x.code, x.name, x.unit, x.ordered, x.ordered - x.left, x.price)
                                                             for x in po.lines), waiting=waits.get(key, []))
        if po.status == ST_CANCEL:
            order.status = PO_CANCEL
        elif po.status == ST_OPEN:
            _share(order.lines, came_here([*here.get(key, []), *(here.get(ref_key(req.no), []) if req else [])], canon), canon)
            order.status = _status(order.lines)
        else:
            order.status = PO_DONE
        out.append(order)

    for req in book.requests:
        if req.po_no and ref_key(req.po_no) in seen:
            continue
        day = date.fromisoformat(((req.po_at if req.po_no else "") or req.date)[:10])
        due = _iso(req.due)
        usual = data.usual_of(req.vendor_code) if data is not None else None
        order = Order(req.po_no or req.no, req.no, False, day.isoformat(), req.vendor_code, req.vendor, req.job, req.due,
                      _expected(day, due, usual.most if usual else 7) if req.po_no else req.due, usual.middle if usual else 0,
                      (today - day).days, lines=lines_of((x.code, x.name, x.unit, x.qty, 0, x.price) for x in req.lines),
                      waiting=[*waits.get(ref_key(req.no), []), *(waits.get(ref_key(req.po_no), []) if req.po_no else [])])
        _share(order.lines, came_here([*here.get(ref_key(req.no), []), *(here.get(ref_key(req.po_no), []) if req.po_no else [])],
                                      canon), canon)
        status = _status(order.lines)
        order.status = req.closed or (status if req.po_no or status != PO_WAIT else PR_WAIT)
        out.append(order)
    out.sort(key=lambda o: (o.date, o.no), reverse=True)
    return out


def _iso(text: str) -> date | None:
    try:
        return date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


def sort_for_work(rows: list[Order]) -> list[Order]:
    """Those that got late lately first, then the ones late for longer, then those expected soonest; the forgotten last."""
    return sorted(rows, key=lambda o: (o.old, not o.just_late, not o.late, o.expected or "9999", o.no))


@dataclass
class OnOrder:
    qty: float = 0  # on its way (a PO)
    asked: float = 0  # in a ใบขอซื้อ without a PO yet
    orders: list[str] = field(default_factory=list)
    expected: str = ""  # the first of them

    @property
    def total(self) -> float:
        return self.qty + self.asked


def on_order(rows: list[Order]) -> dict[str, OnOrder]:
    """_key(code) → what is ordered and has not come. Forgotten POs are left out: nobody should wait for them."""
    out: dict[str, OnOrder] = {}
    for o in rows:
        if o.old or not (o.is_open or o.status == PR_WAIT):
            continue
        for x in o.left_lines:
            row = out.setdefault(_key(x.code), OnOrder())
            if o.status == PR_WAIT:
                row.asked = round(row.asked + x.left, 6)
            else:
                row.qty = round(row.qty + x.left, 6)
                row.expected = min(filter(None, (row.expected, o.expected)), default="")
            row.orders.append(o.no)
    return out


def of_state(state, submissions=(), find=None) -> list[Order]:
    """orders() of what the program holds now."""
    from .catalog import code_finder

    book = getattr(state, "requests", None) or RequestBook()
    data = getattr(state, "po_data", None)
    if not book.requests and data is None:
        return []
    return orders(book, data, state.ledger.docs, find or code_finder(state.stock), submissions)


# ---- putting a PR and its PO together -------------------------------------------------------------------------------
def link_requests(book: RequestBook, data: PoData | None) -> list[Request]:
    """PRs whose number was typed in the box อ้างอิง of a PO in Express get that PO number. Answers the ones found."""
    if data is None:
        return []
    refs = {}
    for po in data.orders:
        for no in re.findall(r"PR\W?\d{4}\W?\d{4}", po.ref.upper()):
            refs.setdefault(ref_key(no), po)
    found = []
    for req in book.requests:
        po = refs.get(ref_key(req.no))
        if po is not None and not req.po_no and not req.closed:
            req.po_no, req.po_at = po.no, po.date.isoformat()
            found.append(req)
    return found


def po_choices(req: Request, data: PoData | None, find=None, taken=(), limit: int = 8) -> list[tuple[str, str]]:
    """POs of Express that may be the one of this PR: (number, why), the best first."""
    if data is None:
        return []
    find = find or (lambda _c: None)

    def canon(code):
        item = find(code)
        return _key(item.code if item is not None else code)

    want = {canon(x.code): x.qty for x in req.lines}
    taken = {ref_key(t) for t in taken}
    rows = []
    for po in data.orders:
        if po.status == ST_CANCEL or po.date.isoformat() < req.date[:10] or ref_key(po.no) in taken:
            continue
        have = defaultdict(float)
        for x in po.lines:
            have[canon(x.code)] += x.ordered
        same = [k for k in want if k in have]
        if not same:
            continue
        exact = sum(1 for k in same if abs(have[k] - want[k]) < 1e-6)
        rows.append((len(same), exact, po.vendor_code == req.vendor_code, po.no,
                     f"{be_date(po.date.isoformat())} · {po.vendor} · ตรง {len(same)}/{len(want)} รายการ"))
    rows.sort(reverse=True)
    return [(r[3], r[4]) for r in rows[:limit]]


def split_by_vendor(lines: list[RequestLine], data: PoData | None) -> list[tuple[str, str, list[RequestLine]]]:
    """(supplier code, name, lines): one PR for each supplier the item was bought from last, its last price filled in."""
    groups: dict[str, tuple[str, str, list[RequestLine]]] = {}
    for x in lines:
        b = data.last.get(_key(x.code)) if data is not None else None
        code, name = (b.vendor_code, b.vendor) if b else ("", "")
        if b and not x.price:
            x.price = b.price
        groups.setdefault(code, (code, name, []))[2].append(x)
    return sorted(groups.values(), key=lambda g: (not g[0], g[1]))


# ---- receiving -----------------------------------------------------------------------------------------------------
def receipt(order: Order, quantities: dict[int, float], warehouse: str = "01", note: str = "") -> StockDoc:
    """The RR document of what came now: {line of the order: quantity}. Not saved yet."""
    lines = [DocLine(order.lines[i].code, order.lines[i].name, q, order.lines[i].unit, warehouse, order.lines[i].price)
             for i, q in sorted(quantities.items()) if q > 0]
    return StockDoc("RR", lines=lines, vendor=order.vendor_code or order.vendor, ref=order.no,
                    remark=" · ".join(x for x in (f"รับตาม {order.no}", order.vendor, note) if x))


# ---- files ---------------------------------------------------------------------------------------------------------
ORDER_HEADERS = ["เลขที่ PO", "ใบขอซื้อ", "วันที่สั่ง", "ผู้จำหน่าย", "อ้างอิง", "สถานะ", "ค้างมา (วัน)", "ปกติ (วัน)", "รหัสสินค้า", "รายการ",
                 "สั่ง", "รับแล้ว", "ค้างรับ", "หน่วย"]


def order_rows(rows: list[Order], only_left: bool = True) -> list[list]:
    out = []
    for o in rows:
        for x in (o.left_lines if only_left else o.lines):
            out.append([o.no if o.status != PR_WAIT else "", o.pr_no, be_date(o.date), o.vendor, o.ref, o.status, o.days, o.usual or "",
                        x.code, x.name, x.ordered, x.received, x.left, x.unit])
    return out


def export_orders(rows: list[Order], path: str | Path, title: str = "ใบสั่งซื้อที่ค้างรับ") -> None:
    from .tabular import write_table

    write_table(path, ORDER_HEADERS, order_rows(rows), title_rows=[[f"{title} ณ {be_date(date.today().isoformat())}"]],
                sheet_title="PO")


def export_request(req: Request, path: str | Path, company: str = "") -> None:
    """ใบขอซื้อ to print and sign, or to type into Express from."""
    from .tabular import write_table

    rows = [[i, x.code, x.name, x.qty, x.unit, x.price or "", round(x.qty * x.price, 2) if x.price else "", x.remark]
            for i, x in enumerate(req.lines, start=1)]
    total = sum(x.qty * x.price for x in req.lines)
    rows.append(["", "", "รวม", "", "", "", round(total, 2) if total else "", ""])
    write_table(path, ["ลำดับ", "รหัสสินค้า", "รายการ", "จำนวน", "หน่วย", "ราคาล่าสุด", "เป็นเงิน", "หมายเหตุ"], rows, title_rows=[
        [f"ใบขอซื้อ {req.no}" + (f" · {company}" if company else "")],
        ["วันที่", be_date(req.date), "ผู้จำหน่าย", f"{req.vendor_code} {req.vendor}".strip() or "-", "ต้องการภายใน", be_date(req.due) if req.due else "-"],
        ["งาน / SO", req.job or "-", "ผู้ขอ", req.created_by or "-", "หมายเหตุ", req.remark or "-"],
        [f"ตอนคีย์ PO ใน Express ให้ใส่ {req.no} ในช่อง อ้างอิง โปรแกรมจะจับคู่ใบนี้กับ PO ให้เอง"]], sheet_title=req.no)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")
