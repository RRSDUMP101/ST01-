"""เข้า/ออก และวันเคลื่อนไหวล่าสุดของทุกรายการ, from the stock tables of Express. READ ONLY - nothing is ever written there.

    STLOC.DBF    one record per item and warehouse: LOCBAL (balance now), LMOVDAT / LPURDAT / LSELDAT (last movement, purchase,
                 sale), BEGBAL (brought forward) and QTY1 … QTY12, QTY1NY … QTY12NY: what the balance changed by in each of the
                 24 months of two business years. BEGBAL + the 24 months = LOCBAL, checked on the data of the company.
    STMAS.DBF    the name and the unit of an item

The tables do not say which month QTY1 is (that depends on the business year of the company), so it is worked out: the last month
an item changed in is nearly always the month of its LMOVDAT, and all the items vote. A month holds one number per item, in minus
out: an item received and issued in the same month shows the difference only - said so wherever it is shown.
Prices and values are not read at all.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import express_db
from .express_po import as_stamp
from .stock import _key

FILES = ("STLOC.DBF", "STMAS.DBF")
MONTHS = 24
_QTY = tuple(f"QTY{i}" for i in range(1, 13)) + tuple(f"QTY{i}NY" for i in range(1, 13))
_VOTES = 20  # so many items have to agree on the month (all of them in a small company), or the months are not believed


@dataclass
class ItemMoves:
    code: str
    name: str = ""
    unit: str = ""
    last: date | None = None  # the last day anything happened to it
    balance: float = 0  # all warehouses
    came: bool = False  # it was ever received, bought, or brought forward: labour and finished goods only ever go out
    places: dict[str, float] = field(default_factory=dict)  # warehouse -> balance, those that are not 0
    months: list[float] = field(default_factory=lambda: [0.0] * MONTHS)  # in minus out, the oldest first


@dataclass
class MoveData:
    folder: str = ""
    read_at: datetime = field(default_factory=datetime.now)
    stamp: tuple = ()
    first: int | None = None  # the month of months[0] as year * 12 + month - 1; None: not known
    items: dict[str, ItemMoves] = field(default_factory=dict)  # _key(code) -> …

    def slots(self, today: date | None = None, count: int = 12) -> list[tuple[str, int]]:
        """[('2026-11', index into months)] of the last `count` months up to this one, the oldest first."""
        if self.first is None:
            return []
        today = today or date.today()
        now = today.year * 12 + today.month - 1
        return [(month_text(n), n - self.first) for n in range(now - count + 1, now + 1) if 0 <= n - self.first < MONTHS]

    def to_dict(self) -> dict:
        """For the other PCs (JSON), see PoData.to_dict."""
        return {"read_at": self.read_at.isoformat(timespec="seconds"), "stamp": self.stamp, "first": self.first, "items": {
            k: [m.code, m.name, m.unit, m.last.isoformat() if m.last else None, m.balance, m.came, m.places, m.months]
            for k, m in self.items.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> MoveData:
        items = {k: ItemMoves(m[0], m[1], m[2], date.fromisoformat(m[3]) if m[3] else None, m[4], bool(m[5]), dict(m[6]), list(m[7]))
                 for k, m in d["items"].items()}
        return cls(read_at=datetime.fromisoformat(d["read_at"]), stamp=as_stamp(d.get("stamp")), first=d["first"], items=items)


def month_text(n: int) -> str:
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def has_moves(folder: str | Path) -> bool:
    return bool(folder) and all(name in express_db._files(Path(folder)) for name in FILES)


def stamp(folder: str | Path) -> tuple:
    files = express_db._files(Path(folder)) if folder else {}
    try:
        return tuple((n, files[n].stat().st_mtime_ns, files[n].stat().st_size) for n in FILES)
    except (KeyError, OSError):
        return ()


def read(folder: str | Path, units: dict[str, str] | None = None) -> MoveData:
    mark = stamp(folder)
    places, names = express_db.table(folder, "STLOC"), express_db.table(folder, "STMAS")
    if places is None or names is None:
        raise ValueError("โฟลเดอร์นี้ไม่มีไฟล์สต็อกของ Express (STLOC.DBF, STMAS.DBF)")
    data = MoveData(str(folder), stamp=mark)
    votes: Counter[int] = Counter()
    for code, place, balance, begin, moved, bought, sold, *months in places.pick(
            ("STKCOD", "LOCCOD", "LOCBAL", "BEGBAL", "LMOVDAT", "LPURDAT", "LSELDAT", *_QTY)):
        code = express_db.clean(code)
        key = _key(code)
        if not key:
            continue
        item = data.items.setdefault(key, ItemMoves(code))
        balance = round(balance or 0, 6)
        item.balance = round(item.balance + balance, 6)
        if balance:
            place = express_db.clean(place)
            item.places[place] = round(item.places.get(place, 0) + balance, 6)
        item.last = max(filter(None, (item.last, moved, bought, sold)), default=None)
        item.came = item.came or bool(bought) or (begin or 0) > 0 or any(q and q > 0 for q in months)
        last = None
        for i, q in enumerate(months):
            if q:
                item.months[i] = round(item.months[i] + q, 6)  # from one warehouse to another: 0 together
                last = i
        if moved and last is not None:
            votes[moved.year * 12 + moved.month - 1 - last] += 1
    if votes:
        (first, n), = votes.most_common(1)
        if n >= min(_VOTES, max(1, len(data.items))) and n * 2 > sum(votes.values()):
            data.first = first
    units = units or {}
    for code, name, unit in names.pick(("STKCOD", "STKDES", "QUCOD")):
        item = data.items.get(_key(express_db.clean(code)))
        if item is not None:
            unit = express_db.clean(unit)
            item.name, item.unit = express_db.clean(name), units.get(unit, unit)
    return data
