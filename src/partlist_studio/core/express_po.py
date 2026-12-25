"""ใบสั่งซื้อ (PO) ของ Express, read only: what was ordered, from whom, and how much of it has not come yet.

Where Express keeps it (seen in a company folder of this Express, the numbers agree with the item master):
    POPR.DBF     one record per PO: PONUM, PODAT (date), SUPCOD, YOUREF (อ้างอิง), RCVDAT (กำหนดรับ), CMPLDAT (complete on),
                 DOCSTAT N = not complete yet · M = everything received · C = cancelled
    POPRIT.DBF   its lines: STKCOD, STKDES, ORDQTY (ordered), CANCELQTY, REMQTY (ค้างรับ), UNITPR, TQUCOD (unit),
                 TFACTOR (stock units in one of it: everything here is in stock units)
    APMAS.DBF    suppliers: SUPCOD, PRENAM, SUPNAM      ISTAB.DBF  TABTYP 20 = units
กำหนดรับ is nearly always left on the date of the PO, so it says nothing about being late: the days the supplier normally
needs (from the POs that are complete) are used instead.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import express_db
from .stock import _key

FILES = ("POPR.DBF", "POPRIT.DBF")
ST_OPEN, ST_DONE, ST_CANCEL = "N", "M", "C"
KEEP_DAYS = 60  # complete ones of the last days are read too: "it came already"
HISTORY_DAYS = 400  # for the last price / supplier of an item
BOUGHT_DAYS = 180  # for how much of an item is bought per day
MIN_SAMPLES = 5  # POs of a supplier needed before its own days are believed
DEFAULT_DAYS = 7


@dataclass
class ExpressLine:
    code: str
    name: str
    unit: str
    ordered: float  # without what was cancelled
    left: float
    price: float = 0


@dataclass
class ExpressPO:
    no: str
    date: date
    vendor_code: str = ""
    vendor: str = ""
    ref: str = ""
    due: date | None = None  # กำหนดรับ, only when it is later than the PO itself
    done: date | None = None
    status: str = ST_OPEN
    lines: list[ExpressLine] = field(default_factory=list)


@dataclass
class Usual:
    """Days from the PO to everything received: the middle one, and the one 8 of 10 are within."""

    middle: float = DEFAULT_DAYS
    most: float = DEFAULT_DAYS
    n: int = 0


@dataclass
class Bought:
    when: date
    vendor_code: str
    vendor: str
    price: float


@dataclass
class PoData:
    folder: str = ""
    company: str = ""
    read_at: datetime = field(default_factory=datetime.now)
    stamp: tuple = ()
    orders: list[ExpressPO] = field(default_factory=list)
    usual: dict[str, Usual] = field(default_factory=dict)  # supplier code -> days
    usual_all: Usual = field(default_factory=Usual)
    last: dict[str, Bought] = field(default_factory=dict)  # _key(code) -> bought last
    bought: dict[str, dict[str, float]] = field(default_factory=dict)  # _key(code) -> {day of the PO: received}

    def usual_of(self, vendor_code: str) -> Usual:
        u = self.usual.get(vendor_code)
        return u if u is not None and u.n >= MIN_SAMPLES else self.usual_all

    def to_dict(self) -> dict:
        """For the other PCs (JSON): they do not read Express themselves. Without the folder - it is of this PC only."""
        days = lambda u: [u.middle, u.most, u.n]  # noqa: E731
        return {
            "company": self.company, "read_at": self.read_at.isoformat(timespec="seconds"), "stamp": self.stamp,
            "orders": [[o.no, _iso(o.date), o.vendor_code, o.vendor, o.ref, _iso(o.due), _iso(o.done), o.status,
                        [[x.code, x.name, x.unit, x.ordered, x.left, x.price] for x in o.lines]] for o in self.orders],
            "usual": {k: days(u) for k, u in self.usual.items()}, "usual_all": days(self.usual_all),
            "last": {k: [_iso(b.when), b.vendor_code, b.vendor, b.price] for k, b in self.last.items()}, "bought": self.bought}

    @classmethod
    def from_dict(cls, d: dict) -> PoData:
        return cls(
            company=str(d.get("company") or ""), read_at=datetime.fromisoformat(d["read_at"]), stamp=as_stamp(d.get("stamp")),
            orders=[ExpressPO(o[0], _day(o[1]), o[2], o[3], o[4], _day(o[5]), _day(o[6]), o[7], [ExpressLine(*x) for x in o[8]])
                    for o in d["orders"]],
            usual={k: Usual(*u) for k, u in d["usual"].items()}, usual_all=Usual(*d["usual_all"]),
            last={k: Bought(_day(b[0]), *b[1:]) for k, b in d["last"].items()},
            bought={k: {str(day): float(n) for day, n in days.items()} for k, days in d["bought"].items()})


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def as_stamp(rows) -> tuple:
    """The stamp of the files again as it was before it went through JSON."""
    return tuple(tuple(r) if isinstance(r, list) else r for r in rows or ())


def has_orders(folder: str | Path) -> bool:
    """The folder holds the PO tables of a company."""
    return bool(folder) and all(name in express_db._files(Path(folder)) for name in FILES)


def stamp(folder: str | Path) -> tuple:
    """Changes when Express saved a PO or a receipt (time and size of the two files); () when they are not there."""
    files = express_db._files(Path(folder)) if folder else {}
    try:
        return tuple((n, files[n].stat().st_mtime_ns, files[n].stat().st_size) for n in FILES)
    except (KeyError, OSError):
        return ()


def _suppliers(folder) -> dict[str, str]:
    t = express_db.table(folder, "APMAS")
    if t is None:
        return {}
    out = {}
    for code, pre, name in t.pick(("SUPCOD", "PRENAM", "SUPNAM")):
        out[express_db.clean(code)] = express_db.clean(f"{pre or ''} {name or ''}")
    return out


def units(folder) -> dict[str, str]:
    t = express_db.table(folder, "ISTAB")
    if t is None:
        return {}
    return {express_db.clean(code): express_db.clean(long or short or code)
            for typ, code, short, long in t.pick(("TABTYP", "TYPCOD", "SHORTNAM", "TYPDES")) if (typ or "").strip() == "20"}


def _usual(days: list[int]) -> Usual:
    days = sorted(days)
    return Usual(statistics.median(days), days[min(len(days) - 1, int(len(days) * 0.8))], len(days)) if days else Usual()


def read(folder: str | Path, today: date | None = None) -> PoData:
    """Every PO that is not complete, the complete ones of the last weeks, and what they teach. Slow on a network drive
    (a few seconds): called off the UI thread."""
    today = today or date.today()
    mark = stamp(folder)
    head, body = express_db.table(folder, "POPR"), express_db.table(folder, "POPRIT")
    if head is None or body is None:
        raise ValueError("โฟลเดอร์นี้ไม่มีไฟล์ใบสั่งซื้อของ Express (POPR.DBF, POPRIT.DBF)")
    vendors, unit_names = _suppliers(folder), units(folder)
    found = next(iter(express_db.companies(folder)), None)
    data = PoData(str(folder), found.name if found else Path(folder).name, stamp=mark)

    recent, history = today - timedelta(days=KEEP_DAYS), today - timedelta(days=HISTORY_DAYS)
    orders: dict[str, ExpressPO] = {}
    took: dict[str, list[int]] = {}
    for no, day, sup, ref, due, done, status in head.pick(("PONUM", "PODAT", "SUPCOD", "YOUREF", "RCVDAT", "CMPLDAT", "DOCSTAT")):
        no, sup, status = express_db.clean(no), express_db.clean(sup), (status or "").strip()
        if not no or day is None or "*" in no:  # PO**NEW: being typed in
            continue
        if status == ST_DONE and done and done >= day and done >= history:
            took.setdefault(sup, []).append((done - day).days)
        if status == ST_OPEN or day >= history:
            orders[no] = ExpressPO(no, day, sup, vendors.get(sup, sup), express_db.clean(ref),
                                   due if due and due > day else None, done, status)
    data.usual = {k: _usual(v) for k, v in took.items()}
    data.usual_all = _usual([d for v in took.values() for d in v])

    want = {no.encode("ascii", "replace") for no in orders}
    at = next(f for f in body.fields if f.name == "PONUM")
    since = today - timedelta(days=BOUGHT_DAYS)
    for no, code, name, qty, off, left, price, unit, factor in body.pick(
            ("PONUM", "STKCOD", "STKDES", "ORDQTY", "CANCELQTY", "REMQTY", "UNITPR", "TQUCOD", "TFACTOR"),
            keep=lambda raw: raw[at.offset:at.offset + at.length].strip(b" \0") in want):
        po = orders[express_db.clean(no)]
        code, unit = express_db.clean(code), express_db.clean(unit)
        factor = factor if factor and factor > 0 else 1
        ordered, left, price = round(max(0.0, (qty or 0) - (off or 0)) * factor, 6), (left or 0) * factor, (price or 0) / factor
        line = ExpressLine(code, express_db.clean(name), unit_names.get(unit, unit), ordered,
                           round(min(max(left, 0.0), ordered), 6) if po.status == ST_OPEN else 0.0, price)
        po.lines.append(line)
        key = _key(code)
        if po.status == ST_CANCEL or not key:
            continue
        old = data.last.get(key)
        if old is None or (po.date, line.price > 0) >= (old.when, old.price > 0):
            data.last[key] = Bought(po.date, po.vendor_code, po.vendor, line.price or (old.price if old else 0))
        came = line.ordered - line.left
        if came > 0 and po.date >= since:
            days = data.bought.setdefault(key, {})
            days[po.date.isoformat()] = days.get(po.date.isoformat(), 0) + came
    data.orders = [po for po in orders.values() if po.lines and (po.status == ST_OPEN or po.date >= recent
                                                                 or (po.done is not None and po.done >= recent))]
    data.orders.sort(key=lambda p: (p.date, p.no), reverse=True)
    return data
