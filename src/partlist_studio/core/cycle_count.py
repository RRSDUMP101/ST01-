"""ทยอยนับสต็อก: a few items to count every day, so that every balance is checked without closing the store.

Which ones today (plan): first those left over from the day before, then
    1. a balance below zero - surely wrong
    2. never counted - items that jobs need or that moved lately first, then balance 0, then the rest
    3. counted before and due again: what is used often every 30 days, sometimes 60, seldom 180
Among equals the slots next to each other are taken, and the list is in the order of the slots: one walk.
The list of a day is kept: it does not change while people count. Every count is remembered (last), wherever it was made:
one item confirmed on a phone, a list a phone sent, the page of the PC.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from .movements import DocLine, StockDoc
from .stock import _key

PER_DAY = 12
PER_DAY_RANGE = (3, 60)
LOOK_BACK = 90  # days of movements that say how often an item is used
OFTEN, SOMETIMES = 8, 2  # days with a movement in that time
EVERY = {"often": 30, "sometimes": 60, "seldom": 180}
WHY = {"left": "ค้างจากวันก่อน", "minus": "ยอดติดลบ", "never": "ยังไม่เคยนับ", "again": "ครบรอบนับใหม่"}


@dataclass
class LastCount:
    code: str
    when: str
    counted: float
    before: float  # the balance of the program then
    by: str = ""

    @property
    def right(self) -> bool:
        return abs(self.counted - self.before) < 1e-6


@dataclass
class CountBook:
    last: dict[str, LastCount] = field(default_factory=dict)  # _key(code) -> its last count
    day: str = ""  # the plan is of this day …
    keys: list[str] = field(default_factory=list)  # … these items, in the order of the walk
    why: dict[str, str] = field(default_factory=dict)
    per_day: int = PER_DAY

    def record(self, code: str, counted: float, before: float, by: str = "", when: str = "") -> None:
        key = _key(code)
        if key:
            self.last[key] = LastCount(code, when or datetime.now().isoformat(timespec="seconds"), float(counted), float(before), by)

    def to_dict(self) -> dict:
        return {"last": {k: asdict(v) for k, v in self.last.items()}, "day": self.day, "keys": self.keys, "why": self.why,
                "per_day": self.per_day}

    @classmethod
    def from_dict(cls, data: dict | None) -> CountBook:
        data = data or {}
        last = {}
        for k, v in (data.get("last") or {}).items():
            try:
                last[k] = LastCount(str(v["code"]), str(v["when"]), float(v["counted"]), float(v["before"]), str(v.get("by") or ""))
            except (KeyError, TypeError, ValueError):
                continue
        return cls(last, str(data.get("day") or ""), [str(k) for k in data.get("keys") or []],
                   {str(k): str(v) for k, v in (data.get("why") or {}).items()}, clamp(data.get("per_day") or PER_DAY))


def clamp(n) -> int:
    try:
        return max(PER_DAY_RANGE[0], min(PER_DAY_RANGE[1], int(n)))
    except (TypeError, ValueError):
        return PER_DAY


def moved_days(movements, today: date) -> dict[str, int]:
    """_key(code) → on how many days of the last three months it moved (counts themselves left out)."""
    since = (today - timedelta(days=LOOK_BACK)).isoformat()
    days: dict[str, set] = {}
    for m in movements:
        if m.when >= since and m.doc_type != "AJ" and m.code:
            days.setdefault(_key(m.code), set()).add(m.when[:10])
    return {k: len(v) for k, v in days.items()}


def every(days_moved: int) -> int:
    """An item is counted again after this many days."""
    return EVERY["often" if days_moved >= OFTEN else "sometimes" if days_moved >= SOMETIMES else "seldom"]


def _choose(book: CountBook, items: dict, moved: dict[str, int], needed: set[str], where, today: date) -> list[tuple]:
    """(rank …, key, why) of everything that may be counted, the most useful first."""
    rows = []
    for key, item in items.items():
        used = moved.get(key, 0)
        last = book.last.get(key)
        slot = where(item)
        if item.on_hand < 0 and (last is None or last.when[:10] < today.isoformat()):
            rows.append((0, 0, 0, slot or "~", key, "minus"))
        elif last is None:
            live = 0 if key in needed or used >= OFTEN else 1 if used else 2 if (item.on_hand == 0 and slot) else 3 if item.on_hand > 0 or slot else 4
            rows.append((1, live, 0, slot or "~", key, "never"))
        else:
            try:
                age = (today - date.fromisoformat(last.when[:10])).days
            except ValueError:
                age = 9999
            turn = age / every(used)
            if turn >= 1:
                rows.append((2, 0, -round(turn, 1), slot or "~", key, "again"))
    return sorted(rows)


def plan(book: CountBook, stock, movements, needed=(), where=lambda item: "", today: date | None = None) -> tuple[list, bool]:
    """The items to count today and whether the plan was made or changed now (then it is worth saving)."""
    today = today or date.today()
    items = {}
    for i in stock.items:
        if i.code:
            items.setdefault(_key(i.code), i)
    before = (book.day, list(book.keys))
    done_today = {k for k, v in book.last.items() if v.when[:10] == today.isoformat()}
    if book.day != today.isoformat():
        left = [k for k in book.keys if k in items and (k not in book.last or book.last[k].when[:10] < book.day)]
        book.day, book.keys, book.why = today.isoformat(), left[:book.per_day], {k: "left" for k in left[:book.per_day]}
    else:
        book.keys = [k for k in book.keys if k in items]
    if len(book.keys) > book.per_day:  # fewer a day now: drop from what is not counted yet
        spare = [k for k in reversed(book.keys) if k not in done_today][:len(book.keys) - book.per_day]
        book.keys = [k for k in book.keys if k not in spare]
    room = book.per_day - len(book.keys)
    if room > 0:
        moved = moved_days(movements, today)
        have = set(book.keys)
        for *_rank, key, why in _choose(book, items, moved, {_key(c) for c in needed}, where, today):
            if room <= 0:
                break
            if key in have or key in done_today:
                continue
            book.keys.append(key)
            book.why[key] = why
            room -= 1
    book.keys.sort(key=lambda k: (where(items[k]) or "~", k))
    book.why = {k: book.why.get(k, "never") for k in book.keys}
    return [items[k] for k in book.keys], before != (book.day, book.keys)


def progress(book: CountBook, stock, today: date | None = None) -> dict:
    """How far: today, and over all items (never counted is the part that is still open)."""
    today = today or date.today()
    keys = {_key(i.code) for i in stock.items if i.code}
    counted = {k: v for k, v in book.last.items() if k in keys}
    never = len(keys) - len(counted)
    recent = [v for v in counted.values() if v.when[:10] >= (today - timedelta(days=LOOK_BACK)).isoformat()]
    done = [k for k in book.keys if k in counted and counted[k].when[:10] == today.isoformat()] if book.day == today.isoformat() else []
    return {"total": len(keys), "counted": len(counted), "never": never, "per_day": book.per_day,
            "days_left": -(-never // book.per_day) if never else 0, "today": len(book.keys), "done": len(done),
            "extra": sum(1 for k, v in counted.items() if v.when[:10] == today.isoformat() and k not in book.keys),
            "checked": len(recent), "right": sum(1 for v in recent if v.right)}


def adjustment(rows: list[tuple], by: str = "") -> StockDoc | None:
    """The AJ of a count made on the PC: rows of (item, counted). None when every balance was right."""
    lines = [DocLine(item.code, item.name, round(counted - item.on_hand, 6), item.unit_name, "01", item.unit_cost,
                     f"นับได้ {counted:g} (ระบบ {item.on_hand:g})" + (f" · {by}" if by else ""))
             for item, counted in rows if abs(counted - item.on_hand) > 1e-6]
    return StockDoc("AJ", remark="ทยอยนับสต็อก" + (f" ({by})" if by else ""), lines=lines) if lines else None


SHEET_HEADERS = ["ลำดับ", "ช่องเก็บ", "รหัสสินค้า", "รายการ", "หน่วย", "นับได้", "หมายเหตุ"]


def export_sheet(items: list, where, path, today: date | None = None) -> None:
    """ใบนับ to take along on paper: without the balance of the program, so that people count and do not copy."""
    from .movements import be_date
    from .tabular import write_table

    write_table(path, SHEET_HEADERS, [[n, where(i), i.code, i.name, i.unit_name, "", ""] for n, i in enumerate(items, start=1)],
                title_rows=[[f"ใบนับสต็อก {be_date((today or date.today()).isoformat())}"], ["ผู้นับ", "", "ผู้ตรวจ", ""]], sheet_title="ใบนับ")
