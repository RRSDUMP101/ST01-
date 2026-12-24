"""บันทึกแรงขันจริง: the torque a technician read off the wrench, for every bolt of one vehicle.

What the bolt should get stands in the drawing's card (BEMM 1.12); what it got is asked for by the people who come after the
technician - quality, the office, the customer's file. So it is written down where the technician stands anyway, kept with the
job (`InstallJob.torque`), judged against the range at once, and given on as a workbook, a page or rows of a sheet. Each
entry says for itself what it was measured on: it can be read without the 3D model, and stays true when the drawing changes.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import assembly3d as a3
from . import fixings, shop_names
from .assembly3d import AssemblyModel, Part3D
from .install_manual import FAIL, PASS, InstallJob, torque_for

NOTED = "ไม่มีเกณฑ์"  # measured, and nothing to judge it by
OPEN = "ยังไม่ได้วัด"
MOST = 3000.0  # Nm: more than that is a slip of the finger
NEAR = 4.0  # mm: a point this close to where the wrench was put is the same one in a new edition of the drawing
KEEP = 12  # so many earlier readings of one bolt are kept
RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*[–\-~]\s*(\d+(?:\.\d+)?)\s*(?:Nm|N·m|นิวตัน)", re.IGNORECASE)
COLUMNS = ("ลำดับ", "ขั้น", "งานในขั้น", "จุด", "ชิ้นส่วน / ยึดอะไร", "ช่างเรียก", "ขนาด", "เกรด", "เกณฑ์ (Nm)", "แรงขันจริง (Nm)", "ผล", "ผู้วัด", "วันเวลา", "หมายเหตุ")


@dataclass(frozen=True)
class Spec:
    """What is asked of one bolt (or of a step whose bolts are not in the drawing)."""

    key: str
    pos: tuple[float, ...] = ()
    lo: float | None = None  # Nm; None = there is no range to judge by
    hi: float | None = None
    text: str = ""  # '95–125 Nm'
    source: str = ""  # whose value that is
    what: str = ""
    size: str = ""
    grade: str = ""
    of_step: bool = False


def _key(pos) -> str:
    return "p:" + ",".join(str(round(v)) for v in pos)


def _from_text(text: str, thread: str = "") -> tuple[float, float] | None:
    """The range a step names for this thread: 'M12 เกรด 10.9: 95–125 Nm · ขั้ว M6: 9 Nm'. A text with one range is for all."""
    found = [(m.start(), float(m.group(1)), float(m.group(2))) for m in RANGE.finditer(text)]
    if thread:
        for at, lo, hi in found:
            before = re.findall(r"M\d+", text[:at])
            if before and before[-1] == thread:
                return lo, hi
        if re.search(r"M\d", text):
            return None  # it speaks of other bolts
    return found[0][1:] if len(found) == 1 else None


def has_own(part: Part3D) -> bool:
    """Is this a bolt that a wrench is put on?"""
    if part.fix:
        return part.fix["kind"] in ("โบลต์", fixings.SUNK)
    spec = a3.fastener_spec(part.name) if part.step > 0 else {}
    return bool(spec) and spec["kind"] != "แหวนรอง" and (bool(spec.get("thread")) or not re.search(r"(?i)\bpin\b|ปิ้น|สปริง", part.name))


def spec_of(model: AssemblyModel, part: Part3D, job: InstallJob | None) -> Spec | None:
    """What torque belongs to this part; None = nothing is tightened here (a rivet, a washer, a sheet)."""
    if job is None or part is None or part.step <= 0:
        return None
    step = model.steps[part.step - 1] if part.step <= len(model.steps) else a3.Step("")
    if has_own(part):
        if part.fix:
            size, grade, pos, what = part.fix["size"], part.fix.get("grade", ""), tuple(part.fix["at"]), f"{fixings.text_of(part.fix)} – {part.fix['what']}"
        else:
            named = a3.fastener_spec(part.name)
            size, grade, pos, what = named.get("thread", ""), named.get("grade", ""), tuple(part.centre()), part.name
        ford = torque_for(size, grade)
        got = (ford[1], ford[0]) if ford else _from_text(step.torque, size)
        source = "คู่มือ Ford" if ford else "ขั้นตอนประกอบ"
        key, of_step = _key(pos), False
    elif step.torque and not any(has_own(p) for p in model.parts_of_step(part.step)):
        size, grade, pos, what, key, of_step = "", "", (), f"ทั้งขั้น: {step.title}", f"s:{step.title}", True
        got, source = _from_text(step.torque), "ขั้นตอนประกอบ"
    else:
        return None
    text = f"{got[0]:g}–{got[1]:g} Nm" if got else step.torque if of_step else ""
    if not job.is_ford and got:  # the range is Ford's, not that of the maker of this vehicle: said, not judged by
        return Spec(key, pos, None, None, f"{text} (อ้างอิง)", "ตารางของ Ford – ยึดตามคู่มือผู้ผลิตรถ", what, size, grade, of_step)
    return Spec(key, pos, *(got or (None, None)), text, source if text else "", what, size, grade, of_step)


def judge(value: float | None, lo: float | None, hi: float | None) -> str:
    if value is None:
        return OPEN
    if lo is None or hi is None:
        return NOTED
    return PASS if lo <= value <= hi else FAIL


def read_number(text: str) -> float | None:
    """What was typed: '110', '110.5 Nm', '1,050', '๑๑๐'. None = nothing. ValueError with words when it makes no sense."""
    text = re.sub(r"(?i)\s*(n\s*[.·]?\s*m|นิวตัน[\s.\-]*เมตร)\s*$", "", str(text).strip())
    if not text:
        return None
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        raise ValueError("ใส่เป็นตัวเลข (Nm) เช่น 110") from None
    if not math.isfinite(value) or not 0 < value <= MOST:
        raise ValueError(f"ต้องมากกว่า 0 และไม่เกิน {MOST:,.0f} Nm")
    return round(value, 2)


# --------------------------------------------------------------------------- one reading
def find(job: InstallJob, spec: Spec) -> dict | None:
    """The entry of this bolt: where the wrench was put, or - after a new edition of the drawing - right beside it."""
    entry = job.torque.get(spec.key)
    if entry is not None or not spec.pos:
        return entry
    near = [(math.dist(spec.pos, e["pos"]), k) for k, e in job.torque.items() if len(e.get("pos") or ()) == 3 and e.get("size", "") == spec.size]
    best = min(near, default=(NEAR + 1, ""))
    return job.torque[best[1]] if best[0] <= NEAR else None


def value_of(job: InstallJob, model: AssemblyModel, part: Part3D) -> float | None:
    spec = spec_of(model, part, job)
    entry = find(job, spec) if spec else None
    return entry.get("value") if entry else None


def save(job: InstallJob, model: AssemblyModel, part: Part3D, value: float | None, by: str = "", note: str | None = None) -> str:
    """Write a reading down (None = it is taken away). The reading before it is kept with it. Returns PASS, FAIL, NOTED or
    OPEN."""
    spec = spec_of(model, part, job)
    if spec is None:
        raise ValueError("ชิ้นนี้ไม่มีจุดที่ต้องขัน")
    old = find(job, spec)
    if old is None and value is None and not note:
        return OPEN
    entry = old if old is not None else job.torque.setdefault(spec.key, {"before": []})
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    if entry.get("value") is not None and entry["value"] != value:
        entry["before"] = [{"value": entry["value"], "by": entry.get("by", ""), "time": entry.get("time", "")}, *entry.get("before", [])][:KEEP]
    step = model.steps[part.step - 1].title if 0 < part.step <= len(model.steps) else ""
    entry.update(pos=[round(v, 1) for v in spec.pos], value=value, lo=spec.lo, hi=spec.hi, spec=spec.text, what=spec.what, call=shop_names.call_of(part) if not spec.of_step else "",
                 size=spec.size, grade=spec.grade, step=part.step, step_title=step, by=by, time=now, vin=job.vin, job_no=job.job_no, where=place_words(model, part) if spec.pos else "")
    if note is not None:
        entry["note"] = " ".join(note.split())
    return judge(value, spec.lo, spec.hi)


def refresh(job: InstallJob, model: AssemblyModel) -> int:
    """The bolt of a point was corrected (M12 in the proposal, M14 on the vehicle): its reading is judged by the range of the
    bolt that is really there. Returns how many readings that concerned."""
    count = 0
    for p in model.parts if job.torque else []:
        spec = spec_of(model, p, job)
        entry = find(job, spec) if spec and not spec.of_step else None
        if entry is not None and (entry.get("size"), entry.get("grade"), entry.get("lo"), entry.get("hi")) != (spec.size, spec.grade, spec.lo, spec.hi):
            entry.update(lo=spec.lo, hi=spec.hi, spec=spec.text, what=spec.what, size=spec.size, grade=spec.grade, call=shop_names.call_of(p))
            count += 1
    return count


def like(model: AssemblyModel, part: Part3D) -> list[Part3D]:
    """The bolts that are the same as this one: same size, same step, holding the same things."""
    if part.fix:
        key = fixings.key_of(part.fix)
        same = [p for p in fixings.fixings(model) if fixings.key_of(p.fix) == key]
    elif has_own(part):
        same = [p for p in model.parts if p.name == part.name and p.step == part.step and not p.fix]
    else:
        return [part]
    return sorted(same, key=lambda p: (round(p.centre()[0] / 60), p.centre()[1]))


def place_words(model: AssemblyModel, part: Part3D) -> str:
    """'จุด 3/8 ขวา': which of its like it is, counted from the front, and on which side of the vehicle."""
    same = like(model, part)
    ys = [p.centre()[1] for p in same]
    middle, y = (min(ys) + max(ys)) / 2, part.centre()[1]
    side = "" if max(ys) - min(ys) < 200 or abs(y - middle) < 50 else " ขวา" if y > middle else " ซ้าย"
    return f"จุด {next((n for n, p in enumerate(same, 1) if p is part), 1)}/{len(same)}{side}"


# --------------------------------------------------------------------------- all of a vehicle
def _row(key: str, entry: dict, job: InstallJob, part_id: str = "", spec: Spec | None = None, step: int = 0, step_title: str = "", where: str = "", call: str = "", lost: bool = False) -> dict:
    value = entry.get("value")
    lo, hi = (spec.lo, spec.hi) if spec else (entry.get("lo"), entry.get("hi"))
    warn = []
    if value is not None and entry.get("vin") and job.vin and entry["vin"] != job.vin:
        warn.append(f"วัดไว้ตอน VIN {entry['vin']}")
    if value is not None and spec and entry.get("size", "") != spec.size:
        warn.append(f"ตอนวัดเป็น {entry.get('size') or '-'}")
    if lost and value is not None:
        warn.append("จุดนี้ไม่อยู่ในโมเดลที่เปิดอยู่")
    return {"key": key, "id": part_id, "step": step or entry.get("step", 0), "step_title": step_title or entry.get("step_title", ""), "where": where or entry.get("where", ""),
            "what": spec.what if spec else entry.get("what", ""), "call": call or entry.get("call", ""), "size": spec.size if spec else entry.get("size", ""),
            "grade": spec.grade if spec else entry.get("grade", ""), "spec": spec.text if spec else entry.get("spec", ""), "lo": lo, "hi": hi, "value": value,
            "result": judge(value, lo, hi), "by": entry.get("by", "") if value is not None else "", "time": entry.get("time", "") if value is not None else "",
            "note": entry.get("note", ""), "warn": " · ".join(warn), "before": entry.get("before", [])}


def rows(job: InstallJob, model: AssemblyModel | None = None) -> list[dict]:
    """Every bolt of the model that is tightened, measured or not, and every reading whose bolt is not in it; without a model
    the readings alone. In the order of the steps."""
    out, seen, done_steps = [], set(), set()
    groups: dict[tuple, dict[int, str]] = {}
    for p in model.parts if model else []:
        spec = spec_of(model, p, job)
        if spec is None or spec.of_step and spec.key in done_steps:
            continue
        where = ""
        if spec.of_step:
            done_steps.add(spec.key)
        else:
            family = fixings.key_of(p.fix) if p.fix else (p.name, p.step)
            if family not in groups:  # counted once for all of them
                groups[family] = {id(q): w for q, w in _places(like(model, p))}
            where = groups[family].get(id(p), "")
        entry = find(job, spec) or {}
        seen.add(id(entry))
        out.append(_row(spec.key, entry, job, p.id, spec, p.step, model.steps[p.step - 1].title if p.step <= len(model.steps) else "", where, "" if spec.of_step else shop_names.call_of(p)))
    out += [_row(k, e, job, lost=model is not None) for k, e in job.torque.items() if id(e) not in seen and (e.get("value") is not None or e.get("note"))]
    return sorted(out, key=lambda r: (r["step"], r["what"], _number(r["where"])))


def row_of(spec: Spec, job: InstallJob, row: dict) -> dict:
    """The same row again, after its reading was changed."""
    return _row(spec.key, find(job, spec) or {}, job, row["id"], spec, row["step"], row["step_title"], row["where"], row["call"])


def _places(same: list[Part3D]) -> list[tuple[Part3D, str]]:
    ys = [p.centre()[1] for p in same]
    middle, wide = (min(ys) + max(ys)) / 2, max(ys) - min(ys)
    return [(p, f"จุด {n}/{len(same)}" + ("" if wide < 200 or abs(y - middle) < 50 else " ขวา" if y > middle else " ซ้าย")) for n, (p, y) in enumerate(zip(same, ys), 1)]


def _number(text: str) -> int:
    found = re.search(r"\d+", text)
    return int(found.group()) if found else 0


def summary(table: list[dict]) -> dict:
    """{'need': bolts with a range, 'done': measured, 'ok', 'bad', 'left': with a range and not measured}."""
    need = [r for r in table if r["lo"] is not None]
    return {"need": len(need), "done": sum(r["value"] is not None for r in table), "ok": sum(r["result"] == PASS for r in table), "bad": sum(r["result"] == FAIL for r in table),
            "left": sum(r["value"] is None for r in need)}


def about(job: InstallJob) -> list[tuple[str, str]]:
    """Which vehicle this is."""
    return [("เลขที่งาน / SO", job.job_no), ("ลูกค้า", job.customer), ("VIN", job.vin), ("รถ", f"Ford Ranger Super Duty – {job.vehicle_name}" if job.is_ford else job.vehicle_name),
            ("ผลิตภัณฑ์", job.product_spec.name)]


def summary_text(job: InstallJob, table: list[dict]) -> str:
    """A few lines to paste into a chat."""
    s = summary(table)
    head = " · ".join(f"{k} {v}" for k, v in about(job)[:3] if v) or "ยังไม่ได้ใส่เลขงาน / VIN"
    lines = [f"บันทึกแรงขัน – {head}", job.product_spec.name, f"วัดแล้ว {s['done']} จุด · ผ่าน {s['ok']} · ไม่ผ่าน {s['bad']} · ยังไม่ได้วัด {s['left']} จาก {s['need']} จุดที่มีเกณฑ์"]
    lines += [f"✖ ขั้น {r['step']} {r['what']} ({r['where']}): {r['value']:g} Nm เกณฑ์ {r['spec']}" for r in table if r["result"] == FAIL][:20]
    return "\n".join(lines)


def values(table: list[dict]) -> list[list]:
    """The rows as they stand in the workbook and in a sheet."""
    return [[n, r["step"] or None, r["step_title"], r["where"], r["what"], r["call"], r["size"], r["grade"], r["spec"], r["value"], r["result"], r["by"], r["time"],
             " · ".join(x for x in (r["note"], r["warn"]) if x)] for n, r in enumerate(table, 1)]


def flat(job: InstallJob, table: list[dict]) -> list[list]:
    """One line for each reading with the vehicle in it: what another program or another department takes in."""
    who = [v for _k, v in about(job)]
    return [[*who, *line[1:]] for line in values([r for r in table if r["value"] is not None])]


FLAT_COLUMNS = ("เลขที่งาน / SO", "ลูกค้า", "VIN", "รถ", "ผลิตภัณฑ์", *COLUMNS[1:])


# --------------------------------------------------------------------------- given on
def to_xlsx(job: InstallJob, table: list[dict], path: str | Path, others: list[tuple[InstallJob, list[dict]]] = ()) -> int:
    """The record of this vehicle as a form to sign, and as plain rows ('ข้อมูล') for whoever takes the figures over; with
    `others` the rows of those vehicles too. Returns the number of readings."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    book, font, thin = Workbook(), "Tahoma", Side(style="thin", color="C9CED6")
    box, dark = Border(left=thin, right=thin, top=thin, bottom=thin), PatternFill("solid", fgColor="1F3A5F")
    colour = {PASS: PatternFill("solid", fgColor="E2F3E5"), FAIL: PatternFill("solid", fgColor="FBE3E1"), OPEN: PatternFill("solid", fgColor="FFF6CC")}

    def head(ws, r: int, columns, widths) -> None:
        for c, (text, width) in enumerate(zip(columns, widths), 1):
            cell = ws.cell(r, c, text)
            cell.font, cell.fill, cell.border = Font(name=font, size=10, bold=True, color="FFFFFF"), dark, box
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[cell.column_letter].width = width

    def lines(ws, r: int, data: list[list], centre: tuple) -> int:
        for line in data:
            for c, v in enumerate(line, 1):
                cell = ws.cell(r, c, v)
                _as_text(cell)
                cell.font, cell.border = Font(name=font, size=10), box
                cell.alignment = Alignment(vertical="center", wrap_text=True, horizontal="center" if c in centre else None)
            r += 1
        return r

    sheet = book.active
    sheet.title = "บันทึกแรงขัน"
    sheet["A1"] = "บันทึกแรงขันจริง"
    sheet["A1"].font = Font(name=font, size=15, bold=True, color="1F3A5F")
    s = summary(table)
    facts = [*about(job), ("สรุป", f"วัดแล้ว {s['done']} จุด · ผ่าน {s['ok']} · ไม่ผ่าน {s['bad']} · ยังไม่ได้วัด {s['left']} จาก {s['need']} จุดที่มีเกณฑ์"), ("พิมพ์เมื่อ", f"{datetime.now():%d/%m/%Y %H:%M}")]
    for r, (k, v) in enumerate(facts, 2):
        sheet.cell(r, 1, k).font, sheet.cell(r, 4, v or "–").font = Font(name=font, size=10, bold=True), Font(name=font, size=10)
        _as_text(sheet.cell(r, 4))
    r = len(facts) + 3
    head(sheet, r, COLUMNS, (7, 6, 30, 13, 46, 36, 8, 7, 14, 13, 11, 18, 17, 30))
    sheet.freeze_panes = f"A{r + 1}"
    top = r
    r = lines(sheet, r + 1, values(table), (1, 2, 4, 7, 8, 9, 10, 11, 13))
    for k in range(top + 1, r):
        cell = sheet.cell(k, 11)
        cell.fill = colour.get(cell.value, PatternFill())
    if table:
        sheet.auto_filter.ref = f"A{top}:N{r - 1}"
    for c, who in ((2, "ผู้ขัน / ผู้วัด"), (5, "ผู้ตรวจสอบ (QC)"), (9, "ผู้รับข้อมูล")):
        sheet.cell(r + 2, c, f"{who} ______________________").font = Font(name=font, size=10)
        sheet.cell(r + 4, c, "วันที่ ____ /____ /________").font = Font(name=font, size=10)
    sheet.page_setup.orientation, sheet.page_setup.paperSize, sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = "landscape", 9, 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_title_rows = f"{top}:{top}"
    data = book.create_sheet("ข้อมูล")
    head(data, 1, FLAT_COLUMNS, (16, 22, 22, 34, 34, 6, 30, 13, 46, 36, 8, 7, 14, 13, 11, 18, 17, 30))
    data.freeze_panes = "A2"
    readings = flat(job, table) + [line for other, its in others for line in flat(other, its)]
    end = lines(data, 2, readings, (6, 8, 11, 12, 13, 14, 15, 17))
    if readings:
        data.auto_filter.ref = f"A1:R{end - 1}"
    book.save(str(path))
    return len(readings)


def _as_text(cell) -> None:
    """A name that begins with '=' is a name, not a formula."""
    if isinstance(cell.value, str):
        cell.data_type = "s"


def for_sheet(data: list[list]) -> list[list]:
    """Google Sheets reads what it is given as if it were typed: '0012' became 12, '=…' a formula."""
    return [["'" + v if isinstance(v, str) and (v[:1] in ("=", "+", "-", "@") or v.isdigit()) else v for v in line] for line in data]


def table_html(table: list[dict]) -> str:
    e = html.escape
    cells = "".join(
        f"<tr><td align='center'>{r['step'] or ''}</td><td>{e(r['what'])}{' · ' + e(r['where']) if r['where'] else ''}{'<br><span class=muted>ช่างเรียก: ' + e(r['call']) + '</span>' if r['call'] else ''}</td>"
        f"<td align='center'>{e(r['size'])} {e(r['grade'])}</td><td align='center'>{e(r['spec']) or '–'}</td><td align='center'><b>{'' if r['value'] is None else format(r['value'], 'g')}</b></td>"
        f"<td align='center' class='s-{e(r['result'])}'>{e(r['result'])}</td><td>{e(r['by'])}<br><span class='muted'>{'<br>'.join(e(r['time']).split())}</span></td><td>{e(' · '.join(x for x in (r['note'], r['warn']) if x))}</td></tr>" for r in table)
    return ("<table width='100%'><tr><th width='5%'>ขั้น</th><th width='34%'>ชิ้นส่วน / ยึดอะไร</th><th width='8%'>ขนาด เกรด</th><th width='10%'>เกณฑ์ (Nm)</th><th width='9%'>แรงขันจริง</th>"
            f"<th width='8%'>ผล</th><th width='14%'>ผู้วัด</th><th width='12%'>หมายเหตุ</th></tr>{cells}</table>")


def render_html(job: InstallJob, table: list[dict], css: str) -> str:
    """One vehicle as a page to print: what was measured, and what still has to be."""
    e, s = html.escape, summary(table)
    facts = "".join(f"<tr><th width='18%'>{e(k)}</th><td>{e(v) or '–'}</td></tr>" for k, v in about(job))
    left: dict[tuple, int] = {}  # one line for each kind of bolt: the page is about what was measured
    for r in table:
        if r["value"] is None and r["lo"] is not None:
            left[r["step"], r["what"], r["call"], r["spec"]] = left.get((r["step"], r["what"], r["call"], r["spec"]), 0) + 1
    lines = "".join(f"<tr><td align='center'>{step}</td><td>{e(what)}{'<br><span class=muted>ช่างเรียก: ' + e(call) + '</span>' if call else ''}</td><td align='center'>{e(spec)}</td>"
                    f"<td align='center'>{count}</td></tr>" for (step, what, call, spec), count in left.items())
    more = (f"<h2>ยังไม่ได้วัด {sum(left.values())} จุด</h2><table width='100%'><tr><th width='6%'>ขั้น</th><th width='66%'>ชิ้นส่วน / ยึดอะไร</th><th width='16%'>เกณฑ์ (Nm)</th>"
            f"<th width='12%'>เหลือ (จุด)</th></tr>{lines}</table>") if left else ""
    return f"""<html><head><meta charset="utf-8"><title>บันทึกแรงขัน {e(job.job_no)}</title><style>{css}</style></head><body>
<h1>บันทึกแรงขันจริง</h1><p class="muted">RRS · พิมพ์ {datetime.now():%d/%m/%Y %H:%M}</p><table width="100%">{facts}</table>
<h2>วัดแล้ว {s['done']} จุด – ผ่าน {s['ok']} · ไม่ผ่าน {s['bad']}</h2>{table_html([r for r in table if r['value'] is not None])}{more}
<h2>ลงนาม</h2><table width="100%"><tr><td>ผู้ขัน / ผู้วัด<br><br>.................................. วันที่ ........</td><td>ผู้ตรวจสอบ (QC)<br><br>.................................. วันที่ ........</td>
<td>ผู้รับข้อมูล<br><br>.................................. วันที่ ........</td></tr></table></body></html>"""


def absorb(job: InstallJob, other: InstallJob) -> int:
    """Readings and marks of `other` - the same job as the program kept it - that `job`, from a file, does not have or has in an
    older state. Returns how many were taken."""
    if job.vin and other.vin and job.vin != other.vin:
        return 0
    count = 0
    for mine, its, stamp in ((job.torque, other.torque, "time"), (job.record, other.record, "at")):
        for k, e in its.items():
            if k not in mine or str(mine[k].get(stamp, "")) < str(e.get(stamp, "")):
                mine[k] = e
                count += 1
    return count
