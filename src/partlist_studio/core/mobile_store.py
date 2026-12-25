"""What the store does on the phone beside asking (core/mobile.py): put a part in a slot, confirm the documents other
phones sent, and see the work of today.

Who may:
    a location        every phone but ดูอย่างเดียว
    count one item    every phone but ดูอย่างเดียว: counted, confirmed by the person on the same screen, saved at once as an
                      adjustment (AJ) - unless that is switched off on the PC (option count_direct), then it waits there
    confirm / refuse  only phones given that right on the PC (มือถือ & AR → อุปกรณ์), one phone at a time - and never a
                      list of counts sent for the PC to check: that adjustment is saved by accounting
Everything is written in the audit log with the name of the phone.
"""

from __future__ import annotations

import re
from dataclasses import replace

from . import assistant as brain
from .access import Perm, phone_actor
from .smart_search import find as find_rows
from .stock import _key
from .store_map import norm, parse_location
from .store_today import first_rows, store_today

PLACE_ROLES = ("station", "store", "planner")
CONFIRM_ROLES = ("store", "planner")  # may be given the right to confirm
CONFIRM_KINDS = ("doc", "pick")
OUT_DOCS = ("PD", "OU")
REJECT_REASONS = ["จำนวนไม่ตรงของจริง", "ส่งซ้ำ", "ผิดงาน / ผิดรหัส", "ของไม่พอ"]
MAX_LOCATION = 30
_LOCATION = re.compile(r"[0-9A-Z\u0e00-\u0e7f][0-9A-Z\u0e00-\u0e7f./-]*")


class StoreWork:
    """Part of MobileService."""

    # ---- ตำแหน่งเก็บ --------------------------------------------------------------------------------------------
    def known_location(self, location: str) -> bool:
        """On the store map, or used already."""
        loc = norm(location)
        slot = parse_location(loc, self.data.store_map.racks)
        if slot.rack is not None and slot.number:
            rack = slot.rack
            if not rack.slots or (slot.level <= rack.levels and slot.column <= rack.slots):
                return True
        return _key(loc) in {_key(x) for x in self.all_locations()}

    def locations(self, query: str = "", limit: int = 40) -> list[dict]:
        """The slots to choose from: those of the store map and those in use, with the number of items in each."""
        used: dict[str, int] = {}
        for item in self.state.stock.items:
            loc = self._location(item.code, item)
            if loc:
                used[norm(loc)] = used.get(norm(loc), 0) + 1
        slots = {norm(x) for x in self.all_locations()}
        for rack in self.data.store_map.racks:
            slots |= {f"{rack.code}-{n:02d}" for n in range(1, rack.levels * rack.slots + 1)}
        rows = []
        for loc in sorted(slots):
            slot = parse_location(loc, self.data.store_map.racks)
            rows.append({"location": loc, "items": used.get(loc, 0), "where": slot.rack.where if slot.rack else "",
                         "name": slot.rack.name if slot.rack else ""})
        found = [rows[i] for i, _s in find_rows(query, [(r["location"], r["name"], r["where"]) for r in rows])]
        return found[:max(1, min(int(limit or 40), 300))]

    def set_location(self, device, location: str, codes: list, new_ok: bool = False) -> dict:
        """Put the items in a slot ("" = no location any more). Answers what each had before (to undo)."""
        from .mobile import MobileError

        self._need(device)
        if device.role not in PLACE_ROLES:
            raise MobileError("บทบาทของเครื่องนี้ตั้งตำแหน่งเก็บไม่ได้", 403)
        return self.put_in_slot(location, codes, new_ok, lambda *line: self._audit(device, *line))

    def put_in_slot(self, location: str, codes: list, new_ok: bool, audit) -> dict:
        """The same for a phone and another PC; audit(action, type, id, before, after) writes the log."""
        from .mobile import MobileError

        loc = norm(location)
        if loc:
            if len(loc) > MAX_LOCATION or not _LOCATION.fullmatch(loc):
                raise MobileError("ตำแหน่งเก็บใช้ตัวอักษร ตัวเลข และขีด เช่น P-POST-04")
            if self._find()(loc) is not None:
                raise MobileError(f"{loc} เป็นรหัสสินค้า ไม่ใช่ตำแหน่งเก็บ")
            if not new_ok and not self.known_location(loc):
                raise MobileError(f"ยังไม่มีช่อง {loc} ในผังสโตร์", 409)
        find, parts = self._find(), self._parts()
        done = []
        for code in list(codes or [])[:200]:
            code = str(code or "").strip()
            item = find(code)
            row = parts.get(_key(item.code if item else code))
            if item is None and row is None:
                raise MobileError(f"ไม่พบ {code} ในสต็อก")
            done.append((item.code if item else row.code, item.name if item else row.name, item))
        if not done:
            raise MobileError("ยังไม่ได้เลือกสินค้า")
        out = []
        for code, name, item in done:
            before = self._location(code, item)
            self.state.catalog.set_location(code, loc)
            after = self._location(code, item)
            out.append({"key": _key(code), "code": code, "name": name, "before": before, "location": after})
            audit("stock.location", "item", code, {"location": before}, {"location": after})
        self.state.save_catalog()
        self._event("location", None)
        return {"location": loc, "slot": self._slot(loc) if loc else None, "items": out}

    # ---- นับรายการนี้: count, confirm, saved --------------------------------------------------------------------------
    def count_now(self, device, code: str, counted, seen=None, location: str = "", method: str = "",
                  note: str = "") -> dict:
        """One item counted and confirmed on the phone. seen: the balance the person looked at; when it has moved since,
        nothing is saved and the phone shows the new one. Answers {posted, doc_no, before, after, diff, unit}."""
        from .mobile import MobileError, _qty

        self._need(device)
        item = self._find()(str(code or "").strip())
        if item is None:
            raise MobileError(f"ไม่พบ {code} ในสต็อก – ให้คอมเพิ่มสินค้าก่อน", 404)
        if seen is not None and abs(_qty_or(seen, item.on_hand) - item.on_hand) > 1e-6:
            raise MobileError(f"ยอดในระบบเพิ่งเปลี่ยนเป็น {_num(item.on_hand):g} – ตรวจแล้วกดยืนยันอีกครั้ง", 409)
        counted = _qty(counted, allow_zero=True)
        code, unit, before = item.code, item.unit_name, _num(item.on_hand)
        direct = bool(self.data.option("count_direct"))
        sub = self._new_count(device, [{"code": code, "counted": counted, "location": location, "method": method,
                                        "note": note}])
        if direct:
            actor = phone_actor(device)  # the right to adjust is for this one count only
            actor = replace(actor, perms=actor.perms | {Perm.DOC_POST_AJ})
            self.confirm(sub.id, f"{device.name} (มือถือ)", post=True, actor=actor)
            self._audit(device, "stock.count", "item", code, {"on_hand": before}, {"on_hand": _num(counted), "doc_no": sub.doc_no})
            self._event("counted", sub)
        else:
            self._event("count", sub)
        self._replace_counts(device, _key(code), keep=sub.id, every=direct)
        return {"posted": direct, "id": sub.id, "status": sub.status, "doc_no": sub.doc_no, "code": code, "unit": unit,
                "before": before, "after": _num(counted), "diff": _num(counted - before)}

    def _replace_counts(self, device, key: str, keep: str, every: bool) -> None:
        """This item was counted again (keep): what still waits in the inbox for it must not adjust the balance a second time.
        every: those of all phones (the balance is set now); else only what this phone sent before."""
        for sub in [s for s in self.data.inbox if s.kind == "count" and s.is_open and s.id != keep
                    and (every or s.device == device.id)]:
            for ln in [x for x in sub.lines if x.get("key") == key and not x.get("replaced")]:
                ln.update(diff=0, replaced=True, note=f"นับใหม่แล้ว ({device.name})")
            if all(x.get("replaced") for x in sub.lines):
                self.reject(sub.id, f"{device.name} (มือถือ)", "นับใหม่แล้ว")
        self.save()

    # ---- ยืนยันบนมือถือ --------------------------------------------------------------------------------------------
    def inbox_row(self, sub) -> dict:
        return {"id": sub.id, "kind": sub.kind, "kind_name": sub.kind_name, "summary": sub.summary(), "by": sub.by,
                "device": sub.device, "created": sub.created, "job_no": sub.job_no, "step": sub.step, "lines": len(sub.lines),
                "text": sub.text, "phone_ok": sub.kind in CONFIRM_KINDS}

    def inbox_item(self, device, sub_id: str) -> dict:
        """One thing to confirm, with the balance of now and what it will be."""
        from .mobile import MobileError

        sub = self._submission(sub_id)
        if sub.kind == "problem":
            raise MobileError("ไม่ใช่รายการที่ต้องยืนยัน")
        out = self.inbox_row(sub)
        out.update({"status": sub.status, "is_open": sub.is_open, "doc_no": sub.doc_no, "reason": sub.reason,
                    "can_confirm": device.may_confirm and sub.is_open and sub.kind in CONFIRM_KINDS, "mine": sub.device == device.id})
        rows, blocked = self._effect(sub)
        out["items"] = rows
        out["short"] = sum(1 for r in rows if r["short"])
        out["blocked"] = blocked
        return out

    def _effect(self, sub) -> tuple[list[dict], str]:
        """Each line with the balance now and after; a reason when the phone may not confirm it."""
        find = self._find()
        out_of_stock = sub.kind == "pick" or sub.step in OUT_DOCS
        sign = -1 if out_of_stock else 1
        rows, left, unknown = [], {}, []
        for ln in sub.lines:
            item = find(ln["code"])
            key = _key(item.code if item else ln["code"])
            qty = float(ln.get("diff") or 0) if sub.kind == "count" else float(ln.get("qty") or 0) * sign
            now = left.get(key, item.on_hand if item else 0)
            left[key] = after = round(now + qty, 6)
            if item is None:
                unknown.append(ln["code"])
            rows.append({"code": ln["code"], "name": ln.get("name", ""), "unit": ln.get("unit", ""), "qty": abs(_num(qty)),
                         "sign": 1 if qty >= 0 else -1, "now": _num(now), "after": _num(after),
                         "short": out_of_stock and after < 0, "location": ln.get("location", ""),
                         "verified": bool(ln.get("verified")) if sub.kind == "pick" else None, "found": item is not None,
                         "note": ln.get("note", "")})
        blocked = ""
        if sub.kind == "count":
            blocked = "ใบปรับยอดจากการนับ บัญชีเป็นคนบันทึกที่คอม"
        elif unknown:
            blocked = f"ไม่พบ {', '.join(unknown[:3])} ในสต็อก – ยืนยันที่คอม"
        return rows, blocked

    def _may_confirm(self, device, sub) -> None:
        from .mobile import MobileError

        if not device.may_confirm:
            raise MobileError("เครื่องนี้ยังไม่ได้รับสิทธิ์ยืนยัน – ให้ผู้ดูแลเปิดที่คอม: มือถือ & AR → อุปกรณ์", 403)
        if not sub.is_open:
            raise MobileError(f"รายการนี้ปิดแล้ว ({sub.status}{f' โดย {sub.closed_by}' if sub.closed_by else ''})", 409)
        if sub.kind not in CONFIRM_KINDS:
            raise MobileError("ใบปรับยอดจากการนับ บัญชีเป็นคนบันทึกที่คอม" if sub.kind == "count" else "ไม่ใช่รายการที่ต้องยืนยัน", 403)

    def confirm_from_phone(self, device, sub_id: str, short_ok: bool = False) -> dict:
        """The document of a request, posted from a phone with the right to do so."""
        from .mobile import MobileError

        sub = self._submission(sub_id)
        self._may_confirm(device, sub)
        rows, blocked = self._effect(sub)
        if blocked:
            raise MobileError(blocked)
        short = [r["code"] for r in rows if r["short"]]
        if short and not short_ok:
            raise MobileError(f"คงเหลือไม่พอ: {', '.join(short[:4])} – ยอดจะติดลบ", 409)
        doc = self.confirm(sub.id, f"{device.name} (มือถือ)", post=True, actor=phone_actor(device))
        self._audit(device, "phone.confirm", "submission", sub.id, None,
                    {"doc_no": sub.doc_no, "own": sub.device == device.id, **({"short": short} if short else {})})
        return {"doc_no": doc.doc_no if doc else "", "status": sub.status, "type_name": doc.type_name if doc else ""}

    def reject_from_phone(self, device, sub_id: str, reason: str = "") -> dict:
        sub = self._submission(sub_id)
        self._may_confirm(device, sub)
        self.reject(sub.id, f"{device.name} (มือถือ)", " ".join(str(reason or "").split())[:120])
        self._audit(device, "phone.reject", "submission", sub.id, None, {"reason": sub.reason})
        return {"status": sub.status}

    # ---- งานวันนี้ -------------------------------------------------------------------------------------------------
    def today(self, all_rows: bool = False) -> dict:
        self._day()
        if "today" not in self._cache:
            self._cache["today"] = store_today(self)
        return self._cache["today"] if all_rows else first_rows(self._cache["today"])

    def assistant(self, device, question: str = "", topic: str = "", page: str = "") -> dict:
        """ผู้ช่วย on the phone: the answer to a question, one topic, or what the screen it was opened on is for."""
        from .mobile import MobileError

        if topic:
            if topic not in brain.BY_KEY:
                raise MobileError("ไม่พบเรื่องนี้ – ลองพิมพ์ถามแทน", 404)
            return brain.topic(topic, phone=True)
        if question.strip():
            return brain.answer(self, question, page, phone=True, role=device.role)
        return brain.page_help(page, True, device.role) if page in brain.PHONE_PAGES and page != "home" else brain.start(True, device.role)

    def _audit(self, device, action: str, kind: str, ident: str, before=None, after=None) -> None:
        log = getattr(self.state, "log", None)
        if log is not None:
            log(action, kind, ident, before, after, source="phone", actor=phone_actor(device))


def _qty_or(v, other: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return other


def _num(v) -> float:
    v = round(float(v or 0), 3)
    return int(v) if v.is_integer() else v
