"""Documents that were cancelled before the program took their quantities off the job again: which jobs still count them.

Saving a document of a job adds to เบิกแล้ว (issued) or รับเข้าแล้ว (received) of its parts. Cancelling it gave the stock back
but, in older versions, left those numbers as they were. production.cancelled_counts works out what every cancelled document
still adds. Here each of its rows is looked at once more: only where the numbers of the job are exactly those of its documents
is an amount proposed. Everything else is a row 'ตรวจเอง' with the reason in words and no amount - a person has to look.

Nothing is changed here. The page shows the rows, a person ticks some, and AppState.undo_cancelled changes them (all or none,
with a line in the audit log).
"""

from __future__ import annotations

from dataclasses import dataclass

from .movements import ST_CANCELLED, ST_POSTED, StockDoc
from .production import Job, Uncount, _doc_quantities, _marked, _part_key, cancelled_counts, counts_on_job

LOOK = "ตรวจเอง"
EPS = 1e-6


@dataclass
class Row:
    """One number of a job part and one cancelled document. sure: `row` may be given to AppState.undo_cancelled."""

    row: Uncount
    doc: StockDoc
    sure: bool
    why: str = ""  # why it has to be looked at by a person

    @property
    def number(self) -> tuple[str, int, str]:
        """The number it is about: several documents may be in the same one."""
        return self.row.job_no, self.row.at, self.row.field

    @property
    def amount(self) -> float | None:
        return self.row.qty if self.sure else None


def find(jobs: list[Job], docs: list[StockDoc]) -> list[Row]:
    """The rows to show, those that are sure first within a job; [] = the jobs count no cancelled document."""
    by_no: dict[str, list[Job]] = {}
    for j in jobs:
        by_no.setdefault(j.job_no, []).append(j)
    of_doc: dict[str, list[StockDoc]] = {}
    of_job: dict[str, list[StockDoc]] = {}
    for d in docs:
        of_doc.setdefault(d.doc_no, []).append(d)
        if d.job in by_no:
            of_job.setdefault(d.job, []).append(d)
    out = []
    for r in cancelled_counts(jobs, docs):
        doc = next((d for d in of_doc[r.doc_no] if d.status == ST_CANCELLED and d.job == r.job_no), of_doc[r.doc_no][0])
        why = _doubt(r, doc, by_no[r.job_no], of_job[r.job_no], len(of_doc[r.doc_no]))
        out.append(Row(r, doc, not why, why))
    order = {no: i for i, no in enumerate(by_no)}
    return sorted(out, key=lambda x: (order[x.row.job_no], not x.sure, x.row.at))


def _doubt(r: Uncount, doc: StockDoc, same_no: list[Job], docs: list[StockDoc], twice: int) -> str:
    """Why the amount of a row is not certain ('' = it is)."""
    if len(same_no) > 1:
        return f"มีงานเลขที่ {r.job_no} มากกว่า 1 งาน"
    if twice > 1:
        return f"มีเอกสารเลขที่ {r.doc_no} มากกว่า 1 ใบ"
    if doc.marked is not None:
        return ""  # the document itself knows what it added
    job = same_no[0]
    if job.created and doc.posted_at and doc.posted_at[:10] < job.created[:10]:
        return "เอกสารบันทึกก่อนวันที่เปิดงานนี้"
    key = _part_key(job.parts[r.at].code, job.parts[r.at].name)
    places = [p for p in job.parts if _part_key(p.code, p.name) == key]
    if len(places) > 1:
        return f"รหัสนี้อยู่ในงาน {len(places)} แถว – ไม่รู้ว่าใบนี้นับไว้แถวไหน"
    alive = gone = 0.0
    for d in docs:
        noted = _marked(d, r.job_no, key, r.field)
        whole = _doc_quantities(d).get(key, 0.0) if counts_on_job(d) == r.field and d.posted_at else 0.0
        # one that is in use has taken all of its pieces out, also when the number was full and it could add nothing
        qty = max(noted, whole) if d.status == ST_POSTED else whole if d.marked is None else noted
        if d.status == ST_POSTED:
            alive += qty
        elif d.status == ST_CANCELLED:
            gone += qty
    counted = getattr(places[0], r.field)
    if abs(counted - alive - gone) > EPS:
        return (f"ในใบงาน {counted:g} แต่เอกสารที่ใช้อยู่ {alive:g} + ที่ยกเลิก {gone:g} = {alive + gone:g} – "
                "ตัวเลขไม่ลงตัว ต้องดูเอกสารของงานนี้เอง")
    return ""


def after_ticks(rows: list[Row], ticked: set[int]) -> dict[int, float]:
    """What the number of every ticked row (its place in `rows`) will be, one after the other: two cancelled documents may
    be in the same number."""
    left: dict[tuple, float] = {}
    out = {}
    for x in rows:  # what the job has now: the first row of a number still has all of it
        left[x.number] = max(left.get(x.number, 0.0), x.row.now)
    for i, x in enumerate(rows):
        if i in ticked and x.sure:
            left[x.number] = out[i] = round(max(0.0, left[x.number] - x.row.qty), 6)
    return out


def summary(rows: list[Row]) -> str:
    sure, look = sum(x.sure for x in rows), sum(not x.sure for x in rows)
    jobs = len({x.row.job_no for x in rows})
    return f"พบ {len(rows)} รายการ ใน {jobs} งาน · แก้ให้ได้ {sure}" + (f" · {LOOK} {look}" if look else "")
