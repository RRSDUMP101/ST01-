"""ยอดแม่น ไม่ขาดของ: the items to count today, what is ordered and has not come, and what to warn about - for the phones and
the PC alike (a part of MobileService, core/mobile.py, which the PC pages use too).

    count_today   ทยอยนับสต็อก (core/cycle_count.py): the list of the day, what was counted of it
    orders        ใบขอซื้อ + PO of Express (core/purchasing.py); receiving one makes an RR that names it
    alerts        ของที่งานขาด · ต่ำกว่า Min · PO เลยกำหนด, the same numbers when the program opens and on the phone's first screen
"""

from __future__ import annotations

from datetime import date

from . import cycle_count, purchasing
from .movements import be_date
from .production import CLOSED
from .purchasing import PR_WAIT, Order
from .stock import _key

BUY_ROLES = ("store", "planner")  # who sees the POs on a phone
PHONE_ORDERS = 120


def _n(v) -> float:
    v = round(float(v or 0), 3)
    return int(v) if v.is_integer() else v


class StoreCare:
    """Part of MobileService."""

    def _day(self) -> None:
        """The program stays open over night: what was worked out yesterday is not of today."""
        today = date.today().isoformat()
        if self._cache.get("day") != today:
            self._cache.clear()
            self._cache["day"] = today

    # ---- ทยอยนับสต็อก ---------------------------------------------------------------------------------------------
    @property
    def counts(self) -> cycle_count.CountBook:
        book = getattr(self.state, "counts", None)
        if book is None:
            book = self.state.counts = cycle_count.CountBook()
        return book

    def _where(self, item) -> str:
        return self._location(item.code, item)

    def count_items(self) -> list:
        """The stock items to count today (made once a day)."""
        self._day()
        if "count_items" not in self._cache:
            state = self.state
            needed = {p.code for j in state.jobs if j.status not in CLOSED for p in j.parts if p.required - p.issued > 0}
            items, changed = cycle_count.plan(self.counts, state.stock, state.ledger.movements, needed, self._where)
            if changed and items:
                state.save_library()
            self._cache["count_items"] = items
        return self._cache["count_items"]

    def count_today(self) -> dict:
        items = self.count_items()
        if "count_today" not in self._cache:
            book, today = self.counts, date.today().isoformat()
            waiting = {ln.get("key") for s in self.data.inbox if s.kind == "count" and s.is_open for ln in s.lines
                       if not ln.get("replaced")}
            rows = []
            for item in items:
                key = _key(item.code)
                last = book.last.get(key)
                done = last is not None and last.when[:10] == today
                loc = self._where(item)
                rows.append({"key": key, "code": item.code, "name": item.name, "unit": item.unit_name, "location": loc,
                             "slot": self._slot(loc) if loc else None, "on_hand": _n(item.on_hand), "done": done,
                             "waiting": key in waiting and not done, "why": cycle_count.WHY.get(book.why.get(key, ""), ""),
                             "last": be_date(last.when[:10]) if last else "", "counted": _n(last.counted) if done else None,
                             "diff": _n(last.counted - last.before) if done else None, "by": last.by if done else ""})
            self._cache["count_today"] = {"rows": rows, **cycle_count.progress(book, self.state.stock)}
        return self._cache["count_today"]

    def set_per_day(self, n) -> int:
        self.counts.per_day = cycle_count.clamp(n)
        self._cache.pop("count_items", None)
        self.count_items()
        self.state.save_library()
        self.bump("counts")
        return self.counts.per_day

    def note_counts(self, lines, by: str, when: str = "") -> None:
        """Remember when each item was counted: lines of a phone's count ({code, counted, system, replaced})."""
        for ln in lines:
            if not ln.get("replaced") and ln.get("counted") is not None:
                self.counts.record(ln["code"], ln["counted"], ln.get("system") or 0, by, when)

    # ---- ใบสั่งซื้อ -----------------------------------------------------------------------------------------------
    def orders(self) -> list[Order]:
        self._day()
        if "orders" not in self._cache:
            self._cache["orders"] = purchasing.of_state(self.state, self.pending(), self._find())
        return self._cache["orders"]

    def on_order(self) -> dict[str, purchasing.OnOrder]:
        if "on_order" not in self._cache:
            self._cache["on_order"] = purchasing.on_order(self.orders())
        return self._cache["on_order"]

    def order(self, no: str) -> Order | None:
        key = purchasing.ref_key(no)
        return next((o for o in self.orders() if key in (purchasing.ref_key(o.no), purchasing.ref_key(o.pr_no))), None) if key else None

    def ordered_text(self, code: str) -> str:
        """'สั่งแล้ว 20 · PO6912001' for an item, "" when nothing is ordered."""
        x = self.on_order().get(_key(code))
        if x is None:
            return ""
        what = "สั่งแล้ว" if x.qty else "ขอซื้อแล้ว"
        more = f" +{len(x.orders) - 1}" if len(x.orders) > 1 else ""
        return f"{what} {_n(x.total):g} · {x.orders[0]}{more}"

    @staticmethod
    def order_json(o: Order, lines: bool = False) -> dict:
        out = {"no": o.no, "pr_no": o.pr_no, "express": o.express, "date": be_date(o.date), "vendor": o.vendor, "ref": o.ref,
               "status": o.status, "days": o.days, "usual": _n(o.usual), "late": o.late, "old": o.old, "is_open": o.is_open,
               "expected": be_date(o.expected) if o.expected else "", "came": round(o.came, 3), "lines": len(o.lines),
               "left": len(o.left_lines), "waiting": o.waiting,
               "codes": [x.code or x.name for x in (o.left_lines or o.lines)[:3]]}
        if lines:
            out["items"] = [{"index": i, "code": x.code, "name": x.name, "unit": x.unit, "ordered": _n(x.ordered),
                             "received": _n(x.received), "left": _n(x.left), "known": x.known} for i, x in enumerate(o.lines)]
        return out

    def phone_orders(self, device, query: str = "", old: bool = False) -> dict:
        """What is ordered and has not come, the late ones first; prices stay on the PC."""
        from .smart_search import find as find_rows

        self._see_orders(device)
        rows = [o for o in purchasing.sort_for_work([o for o in self.orders() if o.is_open]) if o.old == old]
        n_old = sum(1 for o in self.orders() if o.old)
        if query.strip():
            hits = find_rows(query, [self._order_words(o) for o in rows])
            rows = [rows[i] for i, _score in hits]
        return {"orders": [self.order_json(o) for o in rows[:PHONE_ORDERS]], "count": len(rows), "old": n_old,
                "asked": sum(1 for o in self.orders() if o.status == PR_WAIT), "late": sum(1 for o in rows if o.late),
                "source": self._order_source()}

    @staticmethod
    def _order_words(o) -> tuple:
        return (o.no, o.pr_no, o.vendor, o.ref, *(f"{x.code} {x.name}" for x in o.left_lines))

    def order_words(self, device) -> list[tuple]:
        """The open orders as they are searched (ค้นหาด้วยเสียง)."""
        self._see_orders(device)
        return [self._order_words(o) for o in self.orders() if o.is_open]

    def _order_source(self) -> str:
        data = getattr(self.state, "po_data", None)
        return f"Express · อ่านเมื่อ {data.read_at:%H:%M} น." if data is not None else ""

    def phone_order(self, device, no: str) -> dict:
        from .mobile import MobileError

        self._see_orders(device)
        o = self.order(no)
        if o is None:
            raise MobileError(f"ไม่พบใบสั่งซื้อ {no}", 404)
        return self.order_json(o, lines=True)

    @staticmethod
    def _see_orders(device) -> None:
        from .mobile import MobileError

        if device.role not in BUY_ROLES:
            raise MobileError("ใบสั่งซื้อดูได้จากเครื่องของสโตร์และวางแผน", 403)

    def receive_order(self, device, no: str, lines: list, note: str = "") -> dict:
        """What came of a PO, counted at the door: an RR request that names the PO (confirmed like every other one)."""
        from .mobile import MobileError, _qty

        self._see_orders(device)
        o = self.order(no)
        if o is None:
            raise MobileError(f"ไม่พบใบสั่งซื้อ {no}", 404)
        if not o.is_open:
            raise MobileError(f"{o.no} {o.status} – รับเพิ่มไม่ได้", 409)
        out = []
        for raw in lines or []:
            try:
                at = int(raw.get("index"))
                x = o.lines[at if at >= 0 else len(o.lines)]
            except (TypeError, ValueError, IndexError):
                raise MobileError("รายการใน PO เปลี่ยนไป – เปิดใบนี้ใหม่") from None
            if raw.get("code") and _key(str(raw["code"])) != _key(x.code):
                raise MobileError("รายการใน PO เปลี่ยนไป – เปิดใบนี้ใหม่", 409)
            if not raw.get("qty"):
                continue
            if not x.code:
                raise MobileError(f"{x.name or 'บรรทัดนี้'} ไม่มีรหัสสินค้า – รับที่คอม")
            qty = _qty(raw["qty"])
            over = f"เกิน PO {_n(qty - x.left):g}" if qty > x.left + 1e-6 else ""
            out.append({"code": x.code, "name": x.name, "unit": x.unit, "qty": qty, "note": over})
        if not out:
            raise MobileError("ใส่จำนวนที่รับจริงอย่างน้อย 1 รายการ")
        ans = self.submit_doc(device, "RR", out, "", note, ref=o.no, vendor=o.vendor_code or o.vendor)
        self._audit(device, "po.receive", "po", o.no, None, {"lines": len(out), "submission": ans["id"]})
        return ans

    # ---- เตือน ----------------------------------------------------------------------------------------------------
    def alerts(self) -> dict:
        """What the store should know first: numbers and the first rows of each kind."""
        self._day()
        if "alerts" not in self._cache:
            low = next(s for s in self.today(True)["sections"] if s["key"] == "low")["rows"]
            short = [r for r in low if r["why"] == "งานขาด"]
            under = [r for r in low if r["why"] != "งานขาด"]
            late = [o for o in purchasing.sort_for_work(self.orders()) if o.just_late]
            bits = []
            if short:
                have = sum(1 for r in short if r["ordered"])
                bits.append(f"งานขาดของ {len(short)} รายการ" + (f" (สั่งแล้ว {have})" if have else ""))
            if under:
                bits.append(f"ต่ำกว่า Min {len(under)} รายการ")
            if late:
                bits.append(f"PO เพิ่งเลยกำหนด {len(late)} ใบ")
            self._cache["alerts"] = {
                "short": len(short), "low": len(under), "late": len(late), "text": " · ".join(bits),
                "items": sorted(low, key=lambda r: bool(r["ordered"]))[:8], "late_orders": [self.order_json(o) for o in late[:5]]}
        return self._cache["alerts"]

