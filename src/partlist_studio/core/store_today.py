"""งานวันนี้ของสโตร์: everything that waits for the store on one page, the same on the PC and on the phone.

    confirm   ใบเบิก / รับ / หยิบ / ผลนับ ที่มือถือส่งมา รอยืนยัน
    pick      งานที่มีชิ้นส่วนพร้อมให้หยิบ (งานส่งก่อนขึ้นก่อน)
    receive   ชิ้นงานที่ผลิตเสร็จแล้ว ยังไม่ได้รับเข้าสต็อก (FR)
    count     ทยอยนับสต็อก: รายการที่เลือกให้นับวันนี้ (core/cycle_count.py)
    draft     เอกสารร่างที่ยังไม่ได้บันทึก
    low       ของที่งานต้องใช้แต่ขาด และของที่ต่ำกว่าจุดสั่งซื้อ
    po        ของที่ขอซื้อ / สั่งไว้แล้วยังไม่มา ใบที่เลยกำหนดขึ้นก่อน (core/purchasing.py)
    place     ของที่มียอดแต่ยังไม่ได้ตั้งตำแหน่งเก็บ
    express   เอกสารที่บันทึกแล้ว รอคีย์เข้า Express

Nothing here changes data: each row says where to go to do it.
"""

from __future__ import annotations

from .express_out import pending_docs
from .movements import ST_DRAFT
from .production import CLOSED, reserved_by_jobs
from .purchasing import PR_WAIT, sort_for_work
from .replenish import RS_ORDER, compute

ROWS = 30  # rows of a section sent; its count is always the whole number
TITLES = {
    "confirm": "รอยืนยันจากมือถือ", "pick": "รอหยิบให้งาน", "receive": "ผลิตเสร็จ รอรับเข้า", "count": "นับสต็อกวันนี้",
    "draft": "เอกสารร่างรอบันทึก", "low": "ของขาด / ต้องสั่งซื้อ", "po": "สั่งไว้ ยังไม่มา", "place": "ยังไม่มีตำแหน่งเก็บ", "express": "รอคีย์เข้า Express",
}
EMPTY = {
    "confirm": "ไม่มีรายการค้างยืนยัน", "pick": "ไม่มีงานที่พร้อมให้หยิบ", "receive": "ไม่มีชิ้นงานรอรับเข้า", "count": "นับครบของวันนี้แล้ว",
    "draft": "ไม่มีเอกสารร่างค้าง", "low": "ไม่มีของขาดหรือต่ำกว่าจุดสั่งซื้อ", "po": "ไม่มีของที่สั่งไว้ค้างรับ", "place": "ของที่มียอดมีตำแหน่งเก็บครบแล้ว", "express": "ไม่มีเอกสารค้างคีย์",
}
TONES = {"confirm": "warn", "pick": "info", "receive": "ok", "count": "info", "draft": "warn", "low": "bad", "po": "info", "place": "muted", "express": "muted"}
TO_DO = ("confirm", "pick", "receive", "draft")  # work of today: these make the number of the page


def _n(v) -> float:
    v = round(float(v or 0), 3)
    return int(v) if v.is_integer() else v


def _confirm(service) -> list[dict]:
    rows = [service.inbox_row(s) for s in service.pending() if s.kind != "problem"]
    return sorted(rows, key=lambda r: r["created"])  # the one that waits longest first


def _pick(service) -> list[dict]:
    rows = []
    for p in service.picklists():
        if not p["ready_lines"] or p["pending"]:  # already picked, waits in "confirm"
            continue
        rows.append({"job_no": p["job_no"], "title": p["title"] or p["model"], "sub": p["customer"],
                     "due": p["due"], "due_text": p["due_text"], "overdue": p["overdue"], "ready": p["ready_lines"],
                     "lines": p["lines"], "pieces": p["pieces"]})
    return sorted(rows, key=lambda r: (r["due"] or "9999", r["job_no"]))


def _receive(service) -> list[dict]:
    state, rows = service.state, []
    asked = {s.job_no for s in service.pending() if s.kind == "doc" and s.step == "FR"}
    asked |= {d.job for d in state.ledger.docs if d.doc_type == "FR" and d.status == ST_DRAFT}
    for job in state.jobs:
        if job.status in CLOSED:
            continue
        left = job.unreceived()
        if left:
            rows.append({"job_no": job.job_no, "title": job.title or job.model, "lines": len(left), "waiting": job.job_no in asked,
                         "pieces": _n(sum(q for _p, q in left)),
                         "codes": [{"code": p.code, "name": p.name, "qty": _n(q), "unit": p.unit} for p, q in left[:8]]})
    return rows


def _docs(docs) -> list[dict]:
    return [{"doc_no": d.doc_no, "doc_type": d.doc_type, "type_name": d.type_name, "date": d.date, "job": d.job,
             "lines": len(d.lines), "by": d.created_by, "remark": d.remark} for d in docs]


def _low(service) -> list[dict]:
    state = service.state
    rows, seen = [], set()
    coming = service.on_order()
    for key, r in service._parts().items():
        if r.short > 0:  # open jobs need it and nothing is on the way
            seen.add(key)
            rows.append({"code": r.code, "name": r.name, "unit": r.unit, "on_hand": _n(r.on_hand), "free": _n(r.free), "need": _n(r.short),
                         "why": "งานขาด", "jobs": list(r.jobs)[:4], "min": _n(r.min_qty),
                         "ordered": service.ordered_text(r.code)})
    rows.sort(key=lambda r: (bool(r["ordered"]), -r["need"]))  # nobody ordered it yet: first
    settings = getattr(state, "settings", None)
    lines = compute(state.stock, getattr(settings, "replenish", None), state.ledger.daily_out(),
                    reserved_by_jobs(state.jobs), state.models,
                    coming={k: v.total for k, v in coming.items()}) if state.stock.items else []
    from .stock import _key

    order = [{"code": x.code, "name": x.name, "unit": x.unit, "on_hand": _n(x.on_hand), "free": _n(x.available), "need": _n(x.order_qty),
              "why": "ต่ำกว่า Min", "min": _n(x.min_new), "jobs": [], "ordered": service.ordered_text(x.code)}
             for x in lines if x.status == RS_ORDER and _key(x.code) not in seen]
    return rows + sorted(order, key=lambda r: (r["on_hand"] - r["min"], r["code"]))


def _place(service) -> list[dict]:
    state = service.state
    rows = [{"code": i.code, "name": i.name, "unit": i.unit_name, "on_hand": _n(i.on_hand)}
            for i in state.stock.items if i.code and i.on_hand > 0 and not service._location(i.code, i)]
    return sorted(rows, key=lambda r: r["code"])


def _count(service) -> list[dict]:
    return [r for r in service.count_today()["rows"] if not r["done"]] if service.state.stock.items else []


def _po(service) -> list[dict]:
    rows = [o for o in service.orders() if (o.is_open and not o.old) or o.status == PR_WAIT]
    return [service.order_json(o) for o in sort_for_work(rows)]


def store_today(service) -> dict:
    """The sections in the order of the work: {key, title, count, tone, empty, rows}. first_rows() cuts them short."""
    state = service.state
    found = {
        "confirm": _confirm(service), "pick": _pick(service), "receive": _receive(service), "count": _count(service),
        "draft": _docs([d for d in state.ledger.docs if d.status == ST_DRAFT]), "low": _low(service),
        "po": _po(service), "place": _place(service), "express": _docs(pending_docs(state.ledger)),
    }
    sections = [{"key": k, "title": TITLES[k], "count": len(rows), "tone": TONES[k] if rows else "ok",
                 "empty": EMPTY[k], "rows": rows} for k, rows in found.items()]
    late = sum(1 for r in found["po"] if r["late"])
    if late:
        po = next(s for s in sections if s["key"] == "po")
        po["title"], po["tone"] = f"{TITLES['po']} · เลยกำหนด {late}", "bad"
    return {"sections": sections, "to_do": sum(len(found[k]) for k in TO_DO), "has_stock": bool(state.stock.items)}


def first_rows(today: dict) -> dict:
    return {**today, "sections": [{**s, "rows": s["rows"][:ROWS]} for s in today["sections"]]}
