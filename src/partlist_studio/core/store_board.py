"""แดชบอร์ดสโตร์: how the store is doing, the same on the PC and on the phone (a part of MobileService, core/mobile.py).

    tiles    มีของกี่รายการ · ไม่เคลื่อนไหว · ยอดติดลบ · ขาด / ต่ำกว่า Min · นับแล้วกี่ % · สั่งไว้ยังไม่มา
    still    ของที่มียอด แยกตามวันที่เคลื่อนไหวครั้งสุดท้าย
    months   แต่ละเดือนมีกี่รายการที่ยอดเพิ่ม / ลด
    used     ของที่ใช้บ่อย: เบิกออกกี่เดือนใน 12 เดือน, เดือนละเท่าไร, ที่เหลือพอใช้อีกกี่เดือน

Two sources: the documents saved in the program, and the stock tables of Express when its folder is set
(core/express_moves.py, read only). The same issue is in both once it is keyed into Express, so the two are never added up:
the one that knows more counts. Items Express has and the program does not are shown too (known = False).
In the tables of Express a labour charge is an item as well, and so is the finished body that is sold: they go out and out and
their balance falls for ever. Services are left out everywhere (is_service); what went out without ever coming in is a group
of its own in "ยอดติดลบ" (never) and not among the goods used often - counting it would not put the balance right.
Numbers of items and pieces only: no prices, no value of the stock anywhere (asked for by the company).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from .movements import IN_TYPES, OUT_TYPES, ST_CANCELLED, be_date
from .replenish import usage_by_item
from .smart_search import find as find_rows
from .stock import _key

MONTHS = 12
LONG = 180  # days without a movement: "ไม่เคลื่อนไหว"
RECENT = 90  # days of ใบเบิก in the program beside the months of Express
STILL = (("d30", "ไม่เกิน 1 เดือน", 30), ("d90", "1–3 เดือน", 90), ("d180", "3–6 เดือน", LONG), ("d365", "6–12 เดือน", 365),
         ("old", "เกิน 1 ปี", 10 ** 6))
UNKNOWN = ("none", "ไม่มีวันที่")
STILL_TITLES = {k: t for k, t, *_ in (*STILL, UNKNOWN)}
MONTH_NAMES = ("ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.")
LISTS = {"stock": "มีของในสต็อก", "still": "ไม่เคลื่อนไหวเกิน 6 เดือน", "minus": "ยอดติดลบ", "used": "ของที่ใช้บ่อย", "month": "เดือน"}
MINUS = {"real": "ยอดติดลบ – เคยรับเข้า", "never": "ยอดติดลบ – ไม่เคยรับเข้า"}
PHONE_ROWS = 60


def _n(v) -> float:
    v = round(float(v or 0), 3)
    return int(v) if v.is_integer() else v


def month_name(month: str) -> str:
    """'2026-11' → 'พ.ย. 69'"""
    y, m = month.split("-")
    return f"{MONTH_NAMES[int(m) - 1]} {(int(y) + 543) % 100:02d}"


def last_months(today: date | None = None, count: int = MONTHS) -> list[str]:
    today = today or date.today()
    now = today.year * 12 + today.month - 1
    return [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(now - count + 1, now + 1)]


def bucket_of(days: int | None) -> str:
    return UNKNOWN[0] if days is None else next(k for k, _t, most in STILL if days <= most)


def is_service(name: str, unit: str) -> bool:
    """ค่าแรง, ค่าขนส่ง, งานที่คิดเป็นครั้ง: nothing that lies on a shelf."""
    return unit.strip() == "ครั้ง" or re.sub(r"^\s*\(.*?\)\s*", "", name).strip().startswith("ค่า")


class StoreBoard:
    """Part of MobileService."""

    def board_items(self) -> list[dict]:
        """Every item of the program and of Express with what is known about its movements. Kept until something changes."""
        self._day()
        if "board_items" not in self._cache:
            self._cache["board_items"] = self._board_items(date.today())
        return self._cache["board_items"]

    def _board_items(self, today: date) -> list[dict]:
        state, moves = self.state, getattr(self.state, "move_data", None)
        find, months = self._find(), last_months(today)
        slots = dict(moves.slots(today, MONTHS)) if moves is not None else {}
        cancelled = {(d.doc_type, d.doc_no) for d in state.ledger.docs if d.status == ST_CANCELLED}
        last: dict[str, str] = {}
        change: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))  # item → month → [in, out]
        for m in state.ledger.movements:
            if m.doc_type not in (*IN_TYPES, *OUT_TYPES) or (m.doc_type, m.doc_no) in cancelled:
                continue  # a count (AJ) does not move anything
            key, day = _key(m.code) or "#" + m.name, m.when[:10]
            last[key] = max(last.get(key, ""), day)
            change[key][day[:7]][m.qty < 0] += abs(m.qty)
        usage = usage_by_item(state.stock, state.ledger.daily_out())  # with the daily issues of the steel sheet
        here: dict[str, object] = {}
        for i in state.stock.items:
            here.setdefault(_key(i.code) or "#" + i.name, i)
        express: dict[str, object] = {}
        for key, x in (moves.items if moves is not None else {}).items():
            item = here.get(key) or find(x.code)
            mine = (_key(item.code) or "#" + item.name) if item is not None else key
            if mine not in express or key == mine:
                express[mine] = x
        rows = []
        for key in [*here, *(k for k in express if k not in here)]:
            item, x = here.get(key), express.get(key)
            if is_service((item.name if item is not None else "") or (x.name if x is not None else ""),
                          (item.unit_name if item is not None else "") or (x.unit if x is not None else "")):
                continue
            days_out = {d: q for d, q in usage.get(key, {}).items() if q > 0}
            by_month: dict[str, float] = defaultdict(float)
            for d, q in days_out.items():
                by_month[d[:7]] += q
            net = {m: x.months[slots[m]] for m in months if m in slots} if x is not None else {}
            out_there = [-q for q in net.values() if q < 0]
            out_here = [by_month[m] for m in months if m in by_month]
            when = max(last.get(key, ""), max(days_out, default=""), x.last.isoformat() if x is not None and x.last else "")
            try:
                days = max(0, (today - date.fromisoformat(when[:10])).days) if when else None
            except ValueError:
                days = None
            on_hand = item.on_hand if item is not None else x.balance
            minus = ([("ในโปรแกรม", _n(item.on_hand))] if item is not None and item.on_hand < 0 else []) + \
                ([(f"Express คลัง {w or '-'}", _n(q)) for w, q in sorted(x.places.items()) if q < 0] if x is not None else [])
            used = max(sum(out_there), sum(out_here))
            never = x is not None and not x.came and on_hand <= 0 and not any(a for a, _b in change.get(key, {}).values())
            rows.append({
                "key": key, "code": (item.code if item is not None else x.code), "name": (item.name if item is not None else "") or
                (x.name if x is not None else ""), "unit": (item.unit_name if item is not None else "") or (x.unit if x is not None else ""),
                "on_hand": _n(on_hand), "min": _n(item.min_qty if item is not None else 0), "known": item is not None,
                "location": self._location(item.code, item) if item is not None else "", "last": when[:10], "days": days,
                "bucket": bucket_of(days), "minus": minus, "never": never, "used": _n(used), "used_months": max(len(out_there), len(out_here)),
                "used_recent": _n(sum(q for d, q in days_out.items() if (today - _day_of(d, today)).days <= RECENT)),
                "cover": round(on_hand / (used / MONTHS), 1) if used > 0 and on_hand > 0 else None,
                "net": {m: _n(q) for m, q in net.items() if q}, "own": {m: (_n(a), _n(b)) for m, (a, b) in change.get(key, {}).items()},
            })
        return rows

    # ---- the lists behind the numbers -------------------------------------------------------------------------------
    def board_list(self, kind: str, which: str = "", query: str = "") -> list[dict]:
        """The rows of one number of the dashboard, the most pressing first. which: a group of STILL, or a month."""
        rows = self.board_items()
        if kind == "still":
            groups = (which,) if which in STILL_TITLES else ("d365", "old")
            rows = sorted((r for r in rows if r["on_hand"] > 0 and r["bucket"] in groups), key=lambda r: (r["last"] or "9999", r["code"]))
        elif kind == "minus":
            rows = sorted((r for r in rows if r["minus"] and (which not in MINUS or r["never"] == (which == "never"))),
                          key=lambda r: (r["never"], not r["known"], r["code"]))
        elif kind == "used":
            rows = sorted((r for r in rows if r["used"] > 0 and not r["never"]), key=lambda r: (-r["used_months"], -r["used_recent"], r["cover"] or 0, r["code"]))
        elif kind == "month":
            rows = [{**r, "plus": a, "less": b} for r in rows if not r["never"] for a, b in [self._month_of(r, which)] if a or b]
            rows.sort(key=lambda r: (not r["less"], r["code"]))
        else:
            rows = sorted((r for r in rows if r["on_hand"] > 0), key=lambda r: r["code"])
        if query.strip():
            rows = [rows[i] for i, _score in find_rows(query, [(r["code"], r["name"], r["location"]) for r in rows])]
        return rows

    def _month_of(self, row: dict, month: str) -> tuple[float, float]:
        """(more, less) of an item in a month: from Express when it is read, else from the documents of the program."""
        if self._month_source() == "express":
            q = row["net"].get(month, 0)
            return (q, 0) if q > 0 else (0, _n(-q))
        return row["own"].get(month, (0, 0))

    def _month_source(self) -> str:
        moves = getattr(self.state, "move_data", None)
        return "express" if moves is not None and moves.first is not None else "program"

    # ---- the page ------------------------------------------------------------------------------------------------------
    def board(self) -> dict:
        self._day()
        if "board" not in self._cache:
            self._cache["board"] = self._board()
        return self._cache["board"]

    def _board(self) -> dict:
        rows = self.board_items()
        have = [r for r in rows if r["on_hand"] > 0]
        groups = Counter(r["bucket"] for r in have)
        still = groups["d365"] + groups["old"]
        never = sum(1 for r in rows if r["minus"] and r["never"])
        minus = sum(1 for r in rows if r["minus"]) - never
        alerts, count = self.alerts(), self.count_today()
        po = next(s for s in self.today(True)["sections"] if s["key"] == "po")
        counted = round(100 * count["counted"] / count["total"]) if count["total"] else 0
        right = f"ยอดตรง {round(100 * count['right'] / count['checked'])}% · " if count["checked"] else ""
        short = alerts["short"] + alerts["low"]
        dated = any(r["days"] is not None for r in have)

        def tile(key, title, value, sub, tone, go):
            return {"key": key, "title": title, "value": value, "sub": sub, "tone": tone, "go": go}

        months = []
        for m in last_months():
            pairs = [self._month_of(r, m) for r in rows if not r["never"]]
            months.append({"month": m, "label": MONTH_NAMES[int(m[5:]) - 1], "title": month_name(m), "plus": sum(1 for a, _b in pairs if a),
                           "less": sum(1 for _a, b in pairs if b)})
        return {
            "tiles": [
                tile("stock", "มีของในสต็อก", len(have), f"จาก {len(rows):,} รายการ", "info", "list"),
                tile("still", "ไม่เคลื่อนไหวเกิน 6 เดือน", still if dated else "–",
                     f"{round(100 * still / len(have))}% ของที่มีของ" if dated and have else "ยังไม่มีวันที่เคลื่อนไหว", "none" if not dated else "warn" if still else "ok", "list"),
                tile("minus", "ยอดติดลบ", minus, f"+{never:,} ไม่เคยรับเข้า" if never else "ควรนับแล้วปรับยอด" if minus else "ไม่มี",
                     "bad" if minus else "ok", "list"),
                tile("low", "ขาด / ต่ำกว่า Min", short, f"งานขาด {alerts['short']} · ต่ำกว่า Min {alerts['low']}", "bad" if short else "ok", "low"),
                tile("count", "นับสต็อกแล้ว", f"{counted}%", f"{right}{count['counted']:,} จาก {count['total']:,} รายการ",
                     "ok" if counted >= 100 else "info", "count"),
                tile("po", "สั่งไว้ ยังไม่มา", po["count"], f"เพิ่งเลยกำหนด {alerts['late']} ใบ" if alerts["late"] else "ใบขอซื้อและ PO",
                     "bad" if alerts["late"] else "info", "po"),
            ],
            "still": [{"key": k, "title": STILL_TITLES[k], "count": groups[k], "long": k in ("d365", "old")} for k in STILL_TITLES
                      if k != UNKNOWN[0] or groups[k]],
            "dated": dated, "moved": any(m["plus"] or m["less"] for m in months), "months": months, "month_source": self._month_source(), "used": [self._short(r) for r in self.board_list("used")[:8]],
            "minus": {"real": minus, "never": never}, "source": self._move_source(), "has_stock": bool(rows),
        }

    def _move_source(self) -> str:
        moves = getattr(self.state, "move_data", None)
        if moves is None:
            return "จากเอกสารในโปรแกรม – ตั้งโฟลเดอร์ข้อมูล Express บนคอม เพื่อเห็นการเคลื่อนไหวย้อนหลังของทุกรายการ"
        text = f"จาก Express · อ่านเมื่อ {moves.read_at:%H:%M} น. และเอกสารในโปรแกรม"
        return text if moves.first is not None else text + " (ไม่ทราบเดือนของยอดใน Express)"

    @staticmethod
    def _short(r: dict) -> dict:
        """What a phone needs of a row."""
        out = {k: r[k] for k in ("key", "code", "name", "unit", "on_hand", "location", "known", "days", "used", "used_months", "cover", "never")}
        out["last"] = be_date(r["last"]) if r["last"] else ""
        out["minus"] = " · ".join(f"{where} {q:g}" for where, q in r["minus"])
        out["per_month"] = _n(round(r["used"] / MONTHS, 1))
        out.update({k: r[k] for k in ("plus", "less") if k in r})
        return out

    def phone_board_list(self, kind: str, which: str = "", query: str = "") -> dict:
        kind = kind if kind in LISTS else "stock"
        rows = self.board_list(kind, which, query)
        return {"title": board_title(kind, which), "count": len(rows), "rows": [self._short(r) for r in rows[:PHONE_ROWS]]}


def board_title(kind: str, which: str = "") -> str:
    if kind == "still" and which in STILL_TITLES:
        return ("เคลื่อนไหวล่าสุด " if which != UNKNOWN[0] else "") + STILL_TITLES[which]
    if kind == "minus" and which in MINUS:
        return MINUS[which]
    if kind == "month" and which:
        return f"ยอดเปลี่ยนใน {month_name(which)}"
    return LISTS.get(kind, "")


def _day_of(text: str, other: date) -> date:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return other


BOARD_HEADERS = {
    "stock": ["รหัสสินค้า", "รายการ", "คงเหลือ", "หน่วย", "ช่องเก็บ", "เคลื่อนไหวล่าสุด", "ค้างมา (วัน)"],
    "minus": ["รหัสสินค้า", "รายการ", "คงเหลือ", "หน่วย", "ช่องเก็บ", "เคลื่อนไหวล่าสุด", "ติดลบที่"],
    "used": ["รหัสสินค้า", "รายการ", "คงเหลือ", "หน่วย", "ช่องเก็บ", "เดือนที่เบิก (จาก 12)", "เบิกรวม 12 เดือน", "พอใช้อีก (เดือน)"],
    "month": ["รหัสสินค้า", "รายการ", "คงเหลือ", "หน่วย", "ช่องเก็บ", "ยอดเพิ่ม", "ยอดลด"],
}
BOARD_HEADERS["still"] = BOARD_HEADERS["stock"]


def board_row(kind: str, r: dict) -> list:
    first = [r["code"], r["name"], r["on_hand"], r["unit"], r["location"] if r["known"] else "ยังไม่มีในโปรแกรม"]
    if kind == "used":
        return [*first, r["used_months"], r["used"], "" if r["cover"] is None else r["cover"]]
    if kind == "month":
        return [*first, r["plus"] or "", r["less"] or ""]
    when = be_date(r["last"]) if r["last"] else ""
    if kind == "minus":
        return [*first, when, " · ".join(f"{where} {q:g}" for where, q in r["minus"])]
    return [*first, when, "" if r["days"] is None else r["days"]]


def export_board(kind: str, which: str, rows: list[dict], path: str | Path) -> None:
    from .tabular import write_table

    write_table(path, BOARD_HEADERS[kind], [board_row(kind, r) for r in rows],
                title_rows=[[f"{board_title(kind, which)} ณ {be_date(date.today().isoformat())}"]], sheet_title="Store")
