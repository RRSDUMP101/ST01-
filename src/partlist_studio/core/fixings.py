"""น็อต โบลต์ สกรู ที่ต้องใช้แต่ละจุด: what fastens the parts at every point, read from the holes in the drawing.

The drawing of a body rarely has its bolts in it, but it has the holes they go through. Where the holes of two parts are
behind one another there is a fastening point; the narrowest hole gives the size (clearance of ISO 273), the thickness of
what is held the length. Every point is a PROPOSAL: it says so ('รอยืนยัน') until a person at RRS has confirmed it, and what
was confirmed or changed is kept when the points are worked out again. Bolts that are in the drawing are left alone.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache

import numpy as np

from . import fitting, holes
from .assembly3d import DUMP_PHASES, DUMP_RIDERS, FASTENER, LAST_TURN, MIRROR, REF_GROUP, SIDE, AssemblyModel, Part3D
from .install_manual import torque_for

GROUP = "น็อต โบลต์ สกรู"
WAITING, CONFIRMED = "รอยืนยัน", "ยืนยันแล้ว"
SUNK = "สกรูหัวเตเปอร์"  # a flat head that lies in a countersink (ISO 10642)
KINDS = ("โบลต์", SUNK, "รีเวต", "สลัก")
HEADS = {"M4": 8.0, "M5": 10.0, "M6": 12.0, "M8": 16.0, "M10": 20.0, "M12": 24.0}  # mm: across a flat head
# ISO 273: the narrowest hole each bolt goes through without force
CLEAR = {"M4": 4.3, "M5": 5.3, "M6": 6.4, "M8": 8.4, "M10": 10.5, "M12": 13.0, "M14": 15.0, "M16": 17.0, "M20": 21.0, "M24": 25.0}
NORMAL = {"M4": 4.5, "M5": 5.5, "M6": 6.6, "M8": 9.0, "M10": 11.0, "M12": 13.5, "M14": 15.5, "M16": 17.5, "M20": 22.0, "M24": 26.0}
#          across flats (DIN 931 / 933, the number on the spanner: see shop_names), head, nut (with its nylon ring),
#          washer: outside, thickness - ISO 4014, 7040, 7089
SIZES = {"M4": (7, 2.8, 5, 9, 0.8), "M5": (8, 3.5, 6.3, 10, 1.0), "M6": (10, 4.0, 8, 12, 1.6), "M8": (13, 5.3, 9.5, 16, 1.6),
         "M10": (17, 6.4, 11.9, 20, 2.0), "M12": (19, 7.5, 14.9, 24, 2.5), "M14": (22, 8.8, 17, 28, 2.5), "M16": (24, 10, 19.1, 30, 3.0),
         "M20": (30, 12.5, 22.8, 37, 3.0), "M24": (36, 15, 27.1, 44, 4.0)}
PITCH = {"M4": 0.7, "M5": 0.8, "M6": 1.0, "M8": 1.25, "M10": 1.5, "M12": 1.75, "M14": 2.0, "M16": 2.0, "M20": 2.5, "M24": 3.0}
LENGTHS = (10, 12, 16, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 90, 100, 110, 120, 130, 140, 150)
GAP = 8.0  # mm: a hole looks this far for the part behind it
FORD_PAD = 8.0  # mm: taken for the thickness of Ford's mounting pad; not in the manual


def size_for(width: float) -> str:
    """The biggest bolt that goes through a hole ('' for a hole that is too small: a rivet)."""
    return next((m for m, d in reversed(CLEAR.items()) if width >= d - 0.05), "")


def length_for(size: str, grip: float, washers: float | None = None) -> int:
    """Through what is held, two washers and the nut, with two threads showing: the next length that is sold."""
    _flats, _head, nut, _out, thick = SIZES[size]
    need = grip + (2 * thick if washers is None else washers) + nut + 2 * PITCH[size]
    return next((n for n in LENGTHS if n >= need - 0.3), LENGTHS[-1])


M12_USUAL, M12_REAR = 35, 50  # mm – what RRS uses (25 Dec 2026): M12 as a rule; Ford's rearmost mounts


def _rrs_lengths(fixes: list[dict], job=None) -> list[dict]:
    """The lengths of the M12 bolts as RRS uses them, in place of the ones worked out from the drawing. What a person decided
    stays. Returns the points that have changed."""
    on_mounts = [f["at"][0] for f in fixes if by_ford(f)]
    rear = max(on_mounts) - 150 if on_mounts and max(on_mounts) - min(on_mounts) > 300 else math.inf
    out = []
    for f in fixes:
        if f["kind"] != "โบลต์" or f["size"] != "M12" or f.get("confirmed") or f.get("edited"):
            continue
        mount = by_ford(f) and getattr(job, "is_ford", True)
        length = (M12_REAR if f["at"][0] > rear else M12_USUAL) if mount else max(f["length"], M12_USUAL)
        if length == f["length"]:
            continue
        f["length"] = length
        if mount and length < f["grip"] + 10 + SIZES["M12"][2]:
            f["warn"] = (f"ยาว {length} มม. ตามที่ RRS ใช้ – แต่ตามแบบ (แท่นสมมติ {FORD_PAD:g} มม. + แหวนหนา 2 ตัว) เกลียวอาจไม่พ้นน็อตล็อก "
                         "ตรวจกับของจริง · ") + f["warn"]
        out.append(f)
    return out


def settle(model: AssemblyModel, job=None) -> int:
    """A model that was kept before RRS had settled the bolts: its points and the torque its step names take them over."""
    if job is not None and job.product_spec.bolt and job.bolt_size == job.product_spec.bolt:
        says = [f"{size} เกรด {job.bolt_grade}: {t[1]:g}–{t[0]:g} Nm" for size in ("M14", job.bolt_size) if (t := torque_for(size, job.bolt_grade))]
        for step in model.steps if len(says) == 2 else []:
            step.torque = step.torque.replace(*says)
    changed = {id(f) for f in _rrs_lengths([p.fix for p in fixings(model)], job)}
    for p in fixings(model):
        if id(p.fix) in changed:
            refresh(p)
    return len(changed)


def text_of(fix: dict) -> str:
    """'โบลต์ M8×25 + แหวน 2 + น็อตล็อก' – the name of the point's parts in lists and pictures."""
    if fix["kind"] == "โบลต์":
        washers = "แหวนหนา Ø50×5 2 ตัว" if by_ford(fix) else "แหวน 2"
        return f"โบลต์ {fix['size']}×{fix['length']} + {washers} + น็อตล็อก"
    if fix["kind"] == SUNK:
        return f"{SUNK} {fix['size']}×{fix['length']} + แหวน + น็อตล็อก"
    return f"{fix['kind']} {fix['size']}×{fix['length']}" + (" + ปิ้นล็อก" if fix["kind"] == "สลัก" else "")


def by_ford(fix: dict) -> bool:
    """A bracket on the chassis: bolted by Ford's rules, with its thick washers."""
    return fix["from"].startswith("ขายึด")


def torque_text(fix: dict) -> str:
    t = torque_for(fix["size"], fix.get("grade", "")) if fix["kind"] in ("โบลต์", SUNK) else None
    return f"{t[1]:g}–{t[0]:g} Nm" if t else ""


def fixings(model: AssemblyModel) -> list[Part3D]:
    out = [p for p in model.parts if p.fix]
    for p in out:
        p.fix["step"] = p.step  # the steps may have been moved, or the point put into another one
    return out


def lines(model: AssemblyModel, step: int | None = None, part: Part3D | None = None) -> list[tuple[dict, list[Part3D]]]:
    """The points as a list: those that hold the same things with the same bolt on one line. `part`: only what holds it."""
    out: dict[tuple, list[Part3D]] = {}
    for p in fixings(model):
        if (step is None or p.step == step) and (part is None or part.id in p.fix["holds"]):
            out.setdefault((*key_of(p.fix), p.fix["warn"]), []).append(p)
    return [(ps[0].fix, ps) for ps in out.values()]


def key_of(fix: dict) -> tuple:
    return (fix["step"], fix["what"], fix["holes"], fix["kind"], fix["size"], fix["length"], fix["confirmed"])


def plain_name(name: str) -> str:
    """The name of a part without its side and copy number."""
    full = name
    name = re.split(r"\s*(?:(?<!^)เหล็ก(?!คั่น)|HILUX|แบบปรับใหม่|ปรับใหม่|_Default|\d+x\d+)", SIDE.sub("", MIRROR.sub("", name)))[0]
    name = name or full
    return re.sub(r"\s+", " ", re.sub(r"\s\d\d$", "", name)).strip(" -(") or name


# --------------------------------------------------------------------------- finding the points
def find(model: AssemblyModel, job=None, decided: list[dict] = ()) -> int:
    """Put the fastening points on the model, as parts of their own (`Part3D.fix`). Returns how many. `decided`: points of an
    earlier version of the drawing that a person changed or confirmed – where the same holes still are, that stands."""
    kept = {_place(f): f for f in decided}
    kept |= {_place(p.fix): p.fix for p in fixings(model) if p.fix["confirmed"] or p.fix.get("edited")}
    model.parts = [p for p in model.parts if not p.fix]
    real = [p for p in model.parts if p.step > 0]
    found = [h for p in real if not FASTENER.search(p.name) for h in holes.holes_of(p)]
    _same_seats(found)
    phases = [s.phase for s in model.steps]
    dump = any(p in DUMP_PHASES[:2] for p in phases)
    jig = sum("จิ๊ก" in p for p in phases)  # so many steps of welding come first
    late = next((n for n, p in enumerate(phases, 1) if p == DUMP_PHASES[-1]), 1)  # the first step on the vehicle
    pivot = [h for h in found if dump and h.width >= 40 and h.part.step in (5, 10)]
    ids = {id(h) for h in pivot}
    found = [h for h in found if id(h) not in ids]
    shapes = fitting.Shapes()
    used: set[int] = set()
    out: list[dict] = []
    # first the holes that meet, then those with air between the sheets, then those that were only meant to meet
    for off_line, apart in ((holes.OFF_LINE, holes.APART), (holes.OFF_LINE, GAP), (7.0, holes.APART)):
        for joint in holes.joints([h for h in found if id(h) not in used and (off_line < 2 or h.width < 20)], off_line, apart):
            if off_line > 2 and joint.off > 0.75 * max(h.width for h in joint.holes):
                continue
            used.update(id(h) for h in joint.holes)
            if not _filled(shapes, joint, real):
                out.append(_from_joint(joint))
    out += _pivots(pivot)
    single = [h for h in found if id(h) not in used]
    if dump:
        out += _to_chassis(single, job) + _no_partner(single)
    out += _drill(shapes, [h for h in single if h.part.step >= late], real)
    out = [f for f in out if f]
    alike: dict[tuple, list[dict]] = {}
    for fix in out:
        _perhaps_welded(fix, jig)
        alike.setdefault((fix["step"], fix["what"], fix["kind"], fix["size"]), []).append(fix)
    for same in alike.values():  # nobody sorts M5×12 from M5×16 at one joint: the longer one everywhere
        long = max(f["length"] for f in same)
        for fix in same:
            fix["length"] = long if long - fix["length"] <= 5 else fix["length"]
    _rrs_lengths(out, job)
    for n, fix in enumerate(out, 1):
        old = kept.get(_place(fix))
        if old:
            fix.update({k: old[k] for k in ("kind", "size", "length", "grade", "confirmed") if k in old}, edited=True)
        part = Part3D(f"fix{n}", "", GROUP, "mesh", color="#C3C8CD", step=fix["step"], cull=False)
        part.turn = LAST_TURN + 1
        part.fix = fix
        _choose_side(shapes, fix, real)
        refresh(part)
        model.parts.append(part)
        if model.steps and fix["step"] <= len(model.steps):
            model.steps[fix["step"] - 1].no_parts = False
    return len(out)


def _same_seats(found: list[holes.Hole]) -> None:
    """The copies of a part have the same countersinks: where the mesh of one did not show it, the others tell. (On which
    side is then not known: `sink_side` 0, away from what the part lies on.)"""
    alike: dict[tuple, list[holes.Hole]] = {}
    for h in found:
        alike.setdefault((plain_name(h.part.name), round(h.width, 1)), []).append(h)
    for same in alike.values():
        sunk = [h.sink for h in same if h.sink]
        if len(sunk) > 0.3 * len(same):
            for h in same:
                h.sink = h.sink or sunk[0]


def _place(fix: dict) -> tuple:
    return (*(round(v / 3) for v in fix["at"]), fix["what"])


def _filled(shapes: fitting.Shapes, joint: holes.Joint, real: list[Part3D]) -> bool:
    """Is something in the hole already: a bolt of the drawing, a pin, a bush?"""
    mine = {id(p) for p in joint.parts}
    r = joint.width / 2
    side = 1.0 - np.abs(joint.axis)
    for p in real:
        lo, hi = shapes.box(p)
        mid, half = (lo + hi) / 2, (hi - lo) / 2
        if (np.abs(mid - joint.centre) > half + joint.grip).any():
            continue
        off = np.abs((mid - joint.centre) - ((mid - joint.centre) @ joint.axis) * joint.axis)
        across = float((half * side).max())
        if off.max() < 2.0 and abs((mid - joint.centre) @ joint.axis) < half @ np.abs(joint.axis) + joint.grip / 2:
            if FASTENER.search(p.name) or (across < r + 1.0 and (id(p) not in mine)):
                return True
        if id(p) not in mine and _stuck_in(shapes.tri(p), joint.centre, joint.axis, r, joint.grip):
            return True
    return False


def _stuck_in(tri: np.ndarray, at: np.ndarray, axis: np.ndarray, r: float, grip: float) -> bool:
    """Does the shank of this part fill the hole - a pin with a ring or a loop on its end, whose box says nothing? What stands
    in the hole faces away from its middle, the rim of another sheet towards it."""
    near = tri[(np.abs(tri.mean(axis=1) - at) < 400).all(axis=1)]
    if not len(near) or grip < 1.0:
        return False
    normal = np.cross(near[:, 1] - near[:, 0], near[:, 2] - near[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    a, b = near, near[:, [1, 2, 0]]  # the edges, as far as they are inside the hole: a shank is drawn with edges as long as itself
    from_, to = (a - at) @ axis, (b - at) @ axis
    with np.errstate(divide="ignore", invalid="ignore"):
        u, v = (-grip / 2 - from_) / (to - from_), (grip / 2 - from_) / (to - from_)
    level = np.abs(to - from_) < 1e-6
    t0, t1 = np.clip(np.where(level, 0.0, np.minimum(u, v)), 0, 1), np.clip(np.where(level, 1.0, np.maximum(u, v)), 0, 1)
    f = t0[..., None] + (t1 - t0)[..., None] * np.linspace(0, 1, 4)
    q = (a[:, :, None] + (b - a)[:, :, None] * f[..., None] - at).reshape(len(near), -1, 3)
    along = q @ axis
    out = q - along[..., None] * axis
    far = np.linalg.norm(out, axis=2)
    inside = (np.abs(along) < grip / 2 + 0.5) & (far < r + 0.4) & (far > 0.3 * r) & (np.einsum("ijk,ik->ij", out, normal) > 0.5 * far)
    if inside.sum() < 6:
        return False
    u = np.cross(axis, (1.0, 0.0, 0.0) if abs(axis[0]) < 0.8 else (0.0, 1.0, 0.0))
    v = np.cross(axis, u)
    sides = {(bool(a), bool(b)) for a, b in zip(out[inside] @ u > 0, out[inside] @ v > 0)}
    return len(sides) == 4 and float(np.ptp(along[inside])) > 0.7 * grip


def _base(joint_parts: list[Part3D], at: np.ndarray, axis: np.ndarray, start: float, end: float, widths: str) -> dict:
    names = [plain_name(p.name) for p in joint_parts]
    return {"step": max(p.step for p in joint_parts), "holds": [p.id for p in joint_parts], "what": " ↔ ".join(dict.fromkeys(names)),
            "at": [round(float(v), 2) for v in at], "axis": [round(float(v), 5) for v in axis], "grip": round(float(end - start), 1),
            "holes": widths, "side": 1, "grade": "", "from": "", "warn": "", "confirmed": False}


def _from_joint(joint: holes.Joint) -> dict | None:
    each = {}
    for h in joint.holes:
        each.setdefault(plain_name(h.part.name), []).append(_hole(h))
    parts = sorted(joint.parts, key=lambda p: plain_name(p.name))
    fix = _base(parts, joint.centre, joint.axis, joint.start, joint.end, " / ".join(each[n][0] for n in dict.fromkeys(plain_name(p.name) for p in parts)))
    fix["from"] = "รูของสองชิ้นตรงกัน"
    width, wide = joint.width, max(h.width for h in joint.holes)
    if joint.grip > 6 * width or (width >= 17 and joint.grip > 1.2 * width):
        return {**fix, "kind": "สลัก", "size": _pin(width), "length": int(math.ceil((joint.grip + 5) / 5) * 5),
                "from": "รูเรียงแนวเดียวกันยาวตลอด = แกนหมุน"}
    if width > 26:
        return None  # a bush, a passage for a pipe
    seat = next((h for h in joint.holes if h.sink), None)
    fix = _sized(fix, width, wide, seat, 1 if seat is not None and (seat.centre - joint.centre) @ joint.axis >= 0 else -1)
    if fix["kind"] in ("โบลต์", SUNK) and joint.off > (wide - _number(fix["size"])) / 2 + 0.3:
        fix["warn"] = " · ".join(x for x in (f"รูสองชิ้นเยื้องกันราว {_half(joint.off)} มม. ในแบบ – แก้ตำแหน่งรู หรือเจาะเป็นรูยาว", fix["warn"]) if x)
    if joint.apart > holes.APART:
        fix["warn"] = " · ".join(x for x in (_air(joint.apart), fix["warn"]) if x)
    return fix


def _air(gap: float) -> str:
    return f"ในแบบชิ้นห่างกันราว {_half(gap)} มม. – ต้องรองแผ่น หรือแก้ตำแหน่ง"


def _half(mm: float) -> str:
    """To half a mm: the copies of a part differ by a few hundredths and are one line of the list."""
    return f"{round(mm * 2) / 2:g}"


def _pin(width: float) -> str:
    return f"Ø{math.floor((width - 0.1) * 2 + 0.05) / 2:g}"


def _hole(h: holes.Hole) -> str:
    """'Ø14×20' – to the whole mm where the mesh is only a little off it."""
    w = round(h.width) if h.width >= 12 and abs(h.width - round(h.width)) < 0.36 else round(h.width, 1)
    return f"Ø{w:g}" + (f"×{h.width + h.slot:.0f}" if h.slot > 1 else "")


def _pivots(wide: list[holes.Hole]) -> list[dict]:
    """The rear pivot: the ears of the body on both sides of the sub-frame, on one pin (through a bush, if one is drawn)."""
    out = []
    for joint in holes.joints(wide, apart=60.0):
        if not any(h.part.step == 10 for h in joint.holes):
            continue
        fix = _base(sorted(joint.parts, key=lambda p: plain_name(p.name)), joint.centre, joint.axis, joint.start, joint.end, f"Ø{joint.width:.1f}")
        bush = any(h.depth > h.width for h in joint.holes)
        out.append({**fix, "step": 10, "kind": "สลัก", "size": _pin(joint.width), "length": int(math.ceil((joint.grip + 10) / 5) * 5),
                    "from": "จุดหมุนท้าย: รูหูช้างกับโครงล่างอยู่แนวเดียวกัน",
                    "warn": "" if bush else "ในแบบยังไม่มีบู๊ชและเพลา – ขนาดนี้คือวงนอกของบู๊ช (หรือเพลาถ้าไม่ใช้บู๊ช)"})
    return out


def _on_pad(h: holes.Hole, widths: str) -> dict:
    """A bracket with one more thickness of steel under it that is not in the drawing."""
    start = h.start - FORD_PAD
    return _base([h.part], h.centre + h.axis * ((start + h.end) / 2 - h.centre @ h.axis), h.axis, start, h.end, widths)


def _no_partner(single: list[holes.Hole]) -> list[dict]:
    """Bolt holes of the feet under a crane: what they are bolted to is not in the drawing."""
    out = []
    for h in single:
        if h.part.group != "ฐานเครน" or h.width < 17 or h.width > 26:
            continue
        fix = _on_pad(h, f"Ø{h.width:.1f}")
        size = size_for(h.width)
        out.append({**fix, "step": 7, "what": f"{plain_name(h.part.name)} ↔ (ไม่มีชิ้นคู่ในแบบ)", "kind": "โบลต์", "size": size,
                    "length": length_for(size, fix["grip"]), "grade": "10.9", "from": "รูที่เท้าขาเครน",
                    "warn": "ในแบบไม่บอกว่ายึดกับอะไร – ถ้ายึดกับแชสซี ห้ามเจาะเพิ่ม เว้นแต่ตามคู่มือ Ford ข้อ 5.6.4"})
    return out


def _sized(fix: dict, width: float, wide: float | None = None, sunk: holes.Hole | None = None, away: int = 1) -> dict:
    size = size_for(width)
    if sunk is not None and size and HEADS.get(size, 99) > sunk.sink + 0.5:  # the head would stand out of its seat
        size = next((m for m in reversed(HEADS) if HEADS[m] <= sunk.sink + 0.5 and float(m[1:]) < width), size)
    warn = [fix["warn"]] if fix["warn"] else []
    if not size:
        return {**fix, "kind": "รีเวต", "size": f"Ø{width - 0.1 if width % 1 > 0.05 else width:.0f}", "length": int(math.ceil((fix["grip"] + 5) / 2) * 2),
                "warn": "รูเล็กเกินโบลต์ – เดาว่าเป็นรีเวต (หรือสกรูเกลียวปล่อย)"}
    bigger = next((m for m in CLEAR if CLEAR[m] > width and float(m[1:]) <= width + 0.05), "")
    if bigger:
        warn.append(f"ถ้าตั้งใจใช้ {bigger} รู Ø{width:.1f} คับไป ต้องเปิดเป็น Ø{NORMAL[bigger]:g}")
    if wide and wide - width > 2.2:
        warn.append(f"รูสองชิ้นต่างกันมาก (Ø{width:.1f} กับ Ø{wide:.1f}) – อาจเผื่อรีเวตนัต หรือใช้แหวนใหญ่")
    if sunk is not None:
        fix["holes"] = fix["holes"].replace(_hole(sunk), f"{_hole(sunk)} ฝังหัว Ø{sunk.sink:.1f}", 1)
        return {**fix, "kind": SUNK, "size": size, "length": length_for(size, fix["grip"], SIZES[size][4]), "grade": "8.8", "side": sunk.sink_side or away,
                "sunk": True, "warn": " · ".join(warn)}
    return {**fix, "kind": "โบลต์", "size": size, "length": length_for(size, fix["grip"]), "grade": "8.8", "warn": " · ".join(warn)}


def _perhaps_welded(fix: dict, jig: int) -> None:
    """A hole of a part that is welded on is often there to hold it, or to weld through: it may need no bolt."""
    if fix["kind"] not in ("โบลต์", SUNK) or by_ford(fix):
        return
    if fix["step"] <= jig:
        word = "ขั้นงานเชื่อม – อาจเป็นรูจับชิ้นก่อนเชื่อม หรือรูเชื่อมอุด ไม่ต้องใช้โบลต์"
    elif any(a in fix["what"] and b.strip() in fix["what"] for a, b in DUMP_RIDERS):
        word = "สองชิ้นนี้เชื่อมติดกันมาแล้ว – อาจเป็นรูเชื่อมอุด ไม่ต้องใช้โบลต์"
    else:
        return
    fix["warn"] = " · ".join(x for x in (fix["warn"], word) if x)


def _to_chassis(single: list[holes.Hole], job) -> list[dict]:
    """The holes of the brackets that stand on the mounts of the vehicle: Ford's own rules."""
    out = []
    for h in single:
        if h.part.group != "ขายึดแชสซี" or abs(h.axis[2]) < 0.95:
            continue
        fix = _on_pad(h, _hole(h))
        wanted = getattr(job, "bolt_size", "M14")
        size = wanted if h.width >= CLEAR.get(wanted, 99) - 0.05 else size_for(h.width)
        warn = [f"หนาแท่นยึดของรถใช้ค่าสมมติ {FORD_PAD:g} มม. – วัดจริงก่อนสั่งความยาว"]
        if size != wanted:
            warn.insert(0, f"รูขายึด {_hole(h)} ใส่ {wanted} (ที่ตั้งไว้ในงาน) ไม่ได้ – ใช้ {size or '?'} หรือเปิดรูเป็น Ø{NORMAL.get(wanted, 0):g}")
        if not size or float(size[1:]) < 12:
            warn.insert(0, "เล็กกว่าขั้นต่ำของ Ford (M12 เกรด 10.9)")
            size = size or "M12"
        out.append({**fix, "step": 7, "what": f"{plain_name(h.part.name)} ↔ แท่นยึดแชสซี Ford", "kind": "โบลต์", "size": size,
                    "length": length_for(size, fix["grip"], 10.0), "grade": getattr(job, "bolt_grade", "10.9"),
                    "from": "ขายึดแชสซี – เกณฑ์ Ford BEMM 5.1.4: M12 ขึ้นไป เกรด 10.9 แหวนหนา Ø50×5 น็อตล็อก", "warn": " · ".join(warn)})
    return out


def _drill(shapes: fitting.Shapes, single: list[holes.Hole], real: list[Part3D]) -> list[dict]:
    """A hole that lies on another part which has none there: fitted on the vehicle, drilled through at assembly."""
    out = []
    for h in single:
        if h.width > 14 or h.depth > 12:
            continue
        for p in real:
            if p is h.part or FASTENER.search(p.name) or p.group == REF_GROUP:
                continue
            lo, hi = shapes.box(p)
            if (h.centre < lo - 12).any() or (h.centre > hi + 12).any():
                continue
            at = _through(shapes.tri(p), h.centre, h.axis)
            s = float(h.centre @ h.axis)
            hits = np.sort(at + s)
            after, before = hits[(hits > h.end - 0.6) & (hits < h.end + GAP)], hits[(hits < h.start + 0.6) & (hits > h.start - GAP)]
            if len(after):
                far = hits[hits > after[0] + 0.4]
                start, end = h.start, far[0] if len(far) else after[0]
            elif len(before):
                far = hits[hits < before[-1] - 0.4]
                start, end = far[-1] if len(far) else before[-1], h.end
            else:
                continue
            gap = max(float(after[0]) - h.end if len(after) else h.start - float(before[-1]), 0.0)
            if not 0.4 < end - start - h.depth - gap < 12:
                continue
            if _filled(shapes, holes.Joint([h]), real):
                break
            fix = _base([h.part, p], h.centre + h.axis * ((start + end) / 2 - s), h.axis, start, end,
                        _hole(h) + " / ยังไม่มีรู")
            fix["from"] = f"มีรูเฉพาะที่ {plain_name(h.part.name)}"
            fix["warn"] = f"{plain_name(p.name)} ยังไม่มีรูตรงนี้ในแบบ – เจาะตามตอนประกอบ หรือเพิ่มรูในแบบ"
            if gap > holes.APART:
                fix["warn"] = f"{_air(gap)} · {fix['warn']}"
            out.append(_sized(fix, h.width, None, h if h.sink else None, -1 if len(after) else 1))
            break
    return out


def _through(tri: np.ndarray, at: np.ndarray, way: np.ndarray) -> np.ndarray:
    """How far along the line `at` + t·`way` the triangles are (Möller–Trumbore)."""
    e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    p = np.cross(way, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-9
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = at - tri[:, 0]
    u = np.einsum("ij,ij->i", s, p) * inv
    q = np.cross(s, e1)
    v = (q @ way) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    return t[ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)]


def _choose_side(shapes: fitting.Shapes, fix: dict, real: list[Part3D]) -> None:
    """The head goes on the side the bolt can be put in from: outside, where a hand and a wrench reach."""
    if fix.get("sunk"):
        return  # the seat of the head tells
    axis, at = np.array(fix["axis"]), np.array(fix["at"])
    k = int(np.argmax(np.abs(axis)))
    lo, hi = np.min([shapes.box(p)[0] for p in real], axis=0), np.max([shapes.box(p)[1] for p in real], axis=0)
    out = 1 if (at - (lo + hi) / 2)[k] >= 0 else -1
    if k == 2:
        out = 1
    r = _number(fix["size"]) * 0.9 + 1
    there = [p for p in real if p.step <= fix["step"]]
    probe = Part3D("probe", "probe", "", "box", [2 * r] * 3, pos=[float(v) - r for v in at])
    probe.dims[k], probe.pos[k] = 2.0, float(at[k]) - 1.0
    share = {}
    for side in (out, -out):
        head = Part3D(f"probe{side}", "probe", "", "box", list(probe.dims), pos=list(probe.pos))
        head.pos[k] = float(at[k]) + side * (fix["grip"] / 2 + 1.5) - 1.0
        share[side] = fitting.in_the_way(shapes, [head], there, ("+" if side > 0 else "-") + "xyz"[k], fix["length"] + 25.0)
    fix["side"] = out if share[out] <= share[-out] + 0.1 else -out
    if min(share.values()) > 0.5 and fix["kind"] == "โบลต์":
        fix["warn"] = " · ".join(x for x in (fix["warn"], "ประแจเข้าไม่ถึงทั้งสองด้านในแบบ – ตรวจลำดับประกอบ") if x)


def _number(size: str) -> float:
    return float(size.lstrip("MØ"))


# --------------------------------------------------------------------------- what is drawn
def refresh(part: Part3D) -> None:
    """The name, the text and the shape of a point after its bolt was chosen or changed."""
    fix = part.fix
    if part.name and part.name != text_of(fix):
        part.call = ""  # another bolt has another name in the workshop
    part.name = text_of(fix)
    part.size = CONFIRMED if fix["confirmed"] else WAITING
    part.mesh, fix["nut_from"] = _shape(fix)
    axis = np.array(fix["axis"])
    way = np.eye(3)[int(np.argmax(np.abs(axis)))] * np.sign(axis[int(np.argmax(np.abs(axis)))]) * fix["side"]
    part.explode = [float(v) * (fix["length"] + 60.0) for v in way]


def _shape(fix: dict, fine: bool = False) -> tuple[list, int]:
    """The bolt with its washers and nut (a pin, a rivet) in its place, head on the side it is put in from; and which
    triangle the washer and the nut begin at, which are put on from the other side. `fine`: with its thread."""
    z = np.array(fix["axis"]) * fix["side"]
    a = np.eye(3)[int(np.argmin(np.abs(z)))]
    x = np.cross(z, a) / np.linalg.norm(np.cross(z, a))
    form, nut_from = _form(fix["kind"], fix["size"], fix["length"], round(fix["grip"], 1), by_ford(fix), fine)
    return np.round(np.array(fix["at"]) + form @ np.stack([x, np.cross(z, x), z]), 3 if fine else 2).tolist(), nut_from


@lru_cache(maxsize=512)
def _form(kind: str, size: str, length: float, grip: float, ford: bool, fine: bool) -> tuple[np.ndarray, int]:
    """The shape of a bolt by itself: upright, its head up, half way through what it holds at 0. (Most of the hundreds
    of a body are alike.)"""
    top = grip / 2  # the head sits on this side …
    d = _number(size)
    out: list = []
    nut_from = None

    def ring(profile, sides=20, turn=0.0):
        """(height, radius) turned round the bolt; 6 sides: a hexagon."""
        for (h0, r0), (h1, r1) in zip(profile, profile[1:]):
            for k in range(sides):
                t0, t1 = 2 * math.pi * k / sides + turn, 2 * math.pi * (k + 1) / sides + turn
                p, q, s, t = ((math.cos(c) * r, math.sin(c) * r, h) for h, r, c in ((h0, r0, t0), (h1, r1, t0), (h1, r1, t1), (h0, r0, t1)))
                if r1 > 1e-6:
                    out.append([p, s, q])
                if r0 > 1e-6:
                    out.append([p, t, s])

    many, some, few = (28, 20, 28) if fine else (18, 12, 10)  # sides of a washer, of the nylon ring, of the shank
    if kind in ("โบลต์", SUNK):
        flats, head, nut, washer, thick = SIZES[size]
        if ford:
            washer, thick = 50.0, 5.0
        hexagon = flats / 2 / math.cos(math.pi / 6)
        if kind == SUNK:
            wide = HEADS.get(size, d * 2) / 2
            b, key = top, d * 0.36  # the head in its seat, with the hole for the hexagon key
            ring([(b - (wide - d / 2), d / 2), (b - 0.4, wide), (b, wide), (b, key)], 32 if fine else 20)
            ring([(b, key), (b - d * 0.45, key), (b - d * 0.45, 0)], 6)
        else:
            ring([(top, d / 2), (top, washer / 2), (top + thick, washer / 2), (top + thick, 0)], many)
            b = top + thick
            ring([(b, hexagon), (b + head * 0.85, hexagon), (b + head, flats / 2 * 0.95), (b + head, 0)], 6)
        end = b - length
        neck = b if kind != SUNK else b - (wide - d / 2)
        shank, pitch = [(neck, d / 2)], PITCH[size]
        if fine:  # rings instead of a spiral: nobody can tell; as long as ISO 888 says, 2 d + 6
            turns = int(min(2 * d + 6, neck - end - pitch - d * 0.12) / pitch)
            for k in range(turns, 0, -1):
                h = end + d * 0.12 + k * pitch
                shank += [(h, d / 2), (h - pitch / 2, d / 2 - 0.61 * pitch)]
        ring([*shank, (end + d * 0.12, d / 2), (end, d * 0.38), (end, 0)][::-1], few)
        nut_from = len(out)
        low = -top - thick
        ring([(low, 0), (low, washer / 2), (-top, washer / 2), (-top, d / 2)], many)
        ring([(low - nut, d / 2), (low - nut, flats / 2 * 0.86), (low - nut * 0.72, flats / 2 * 0.9)], some)  # the nylon ring
        ring([(low - nut * 0.72, flats / 2 * 0.9), (low - nut * 0.68, hexagon), (low - nut * 0.06, hexagon), (low, flats / 2 * 0.95)], 6)
    elif kind == "สลัก":
        half = length / 2
        ring([(half + d * 0.35, 0), (half + d * 0.35, d * 0.8), (half, d * 0.85), (half, d / 2), (-half + 1, d / 2), (-half, d / 2 - 1), (-half, 0)][::-1], 28)
    else:
        ring([(top + d * 0.35, 0), (top + d * 0.3, d * 0.55), (top, d), (top, d / 2), (-top, d / 2), (-top, d * 0.75), (-top - d * 0.5, d * 0.7), (-top - d * 0.6, 0)][::-1], 18)
    return np.array(out), len(out) if nut_from is None else nut_from


# --------------------------------------------------------------------------- the user's word
def wrong(kind: str, size: str, length: str) -> str:
    """What cannot be a bolt (a rivet, a pin) in what a person typed; '' when all is well."""
    if kind == "โบลต์" and size not in SIZES:
        return f"ขนาดโบลต์ที่ใช้ได้: {' '.join(SIZES)}"
    if kind == SUNK and size not in HEADS:
        return f"ขนาดสกรูหัวเตเปอร์ที่ใช้ได้: {' '.join(HEADS)}"
    if kind not in ("โบลต์", SUNK) and not re.fullmatch(r"Ø\d{1,3}(\.\d+)?", size):
        return "ขนาดรีเวตและสลักเขียนแบบ Ø4.8 หรือ Ø12"
    if not re.fullmatch(r"\d{1,3}(\.\d+)?", length) or not 3 <= float(length) <= 500:
        return "ความยาวเป็นตัวเลข 3–500 มม."
    return ""


def change(model: AssemblyModel, part: Part3D, kind: str, size: str, length: int, grade: str, confirmed: bool, all_same: bool = True) -> int:
    """What a person decided for a point (and for all like it). Returns how many points were changed."""
    old = key_of(part.fix)
    todo = [p for p in fixings(model) if p is part or (all_same and key_of(p.fix) == old)]
    for p in todo:
        p.fix.update(kind=kind, size=size, length=int(length), grade=grade, confirmed=bool(confirmed), edited=True)
        refresh(p)
    return len(todo)


def pieces(part: Part3D, fine: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """The triangles of the bolt, and those of the washer and nut that go on from the other side (none: a pin, a rivet).
    `fine`: with the thread, for a picture of a few bolts."""
    mesh, n = _shape(part.fix, True) if fine else (part.mesh, part.fix["nut_from"])
    tri = np.asarray(mesh, dtype=float).reshape(-1, 3, 3)
    return tri[:n], tri[n:]


# --------------------------------------------------------------------------- the list to be confirmed
def rows(model: AssemblyModel) -> list[dict]:
    """Every kind of fastening point on one line, and the bolts that are in the drawing already."""
    from .shop_names import call_of

    out = []
    for fix, ps in sorted(lines(model), key=lambda x: (x[0]["step"], x[0]["what"])):
        out.append({"step": fix["step"], "what": fix["what"], "count": len(ps), "kind": fix["kind"], "size": fix["size"], "length": fix["length"],
                    "grade": fix["grade"], "washers": {"โบลต์": 2, SUNK: 1}.get(fix["kind"], 0), "nut": int(fix["kind"] in ("โบลต์", SUNK)),
                    "torque": torque_text(fix), "holes": fix["holes"], "grip": fix["grip"], "from": fix["from"], "warn": fix["warn"],
                    "state": CONFIRMED if fix["confirmed"] else WAITING, "call": call_of(ps[0])})
    drawn: dict[tuple, int] = {}
    calls: dict[str, str] = {}
    for p in model.parts:
        if p.step > 0 and not p.fix and FASTENER.search(p.name):
            calls[p.name] = call_of(p)
            drawn[(p.step, p.group, p.name)] = drawn.get((p.step, p.group, p.name), 0) + 1
    for (step, group, name), n in sorted(drawn.items()):
        out.append({"step": step, "what": group, "count": n, "kind": name, "size": "", "length": "", "grade": "", "washers": 0, "nut": 0, "torque": "",
                    "holes": "", "grip": "", "from": "มีชิ้นนี้ในแบบแล้ว", "warn": "", "state": "ตามแบบ", "call": calls[name]})
    return out


def to_xlsx(model: AssemblyModel, path) -> int:
    """The list as a workbook for RRS to confirm: one sheet of points, one of what to buy. Returns the number of lines."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    book = Workbook()
    sheet = book.active
    sheet.title = "จุดยึด"
    font, thin = "Tahoma", Side(style="thin", color="C9CED6")
    box, head = Border(left=thin, right=thin, top=thin, bottom=thin), PatternFill("solid", fgColor="1F3A5F")
    fill, warm = PatternFill("solid", fgColor="FFF6CC"), PatternFill("solid", fgColor="FDE7D9")

    def start(ws, title: str, note: str, columns: list[tuple[str, int]]) -> None:
        ws["A1"], ws["A2"] = title, note
        ws["A1"].font, ws["A2"].font = Font(name=font, size=14, bold=True, color="1F3A5F"), Font(name=font, size=10, color="555555")
        for i, (text, width) in enumerate(columns, 1):
            c = ws.cell(4, i, text)
            c.font, c.fill, c.border = Font(name=font, size=10, bold=True, color="FFFFFF"), head, box
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[c.column_letter].width = width
        ws.freeze_panes = "A5"
        ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True

    def write(ws, r: int, values: list, centre: tuple = ()) -> None:
        for i, v in enumerate(values, 1):
            c = ws.cell(r, i, v)
            c.font, c.border = Font(name=font, size=10), box
            c.alignment = Alignment(vertical="center", wrap_text=True, horizontal="center" if i in centre else None)

    start(sheet, f"น็อต โบลต์ สกรู แต่ละจุดยึด – {model.name}",
          "โปรแกรมเสนอจากรูในแบบ ยังไม่ใช่สเปกที่ยืนยัน · ช่องสีเหลือง: ใส่สเปกจริงที่ใช้ หรือพิมพ์ “ถูกต้อง”",
          [("ที่", 5), ("ขั้น", 6), ("ยึดอะไรกับอะไร", 36), ("จำนวนจุด", 9), ("ชนิด", 20), ("ขนาด", 8), ("ยาว (มม.)", 9), ("เกรด", 7), ("แหวน/จุด", 8),
           ("น็อต/จุด", 8), ("แรงขัน (Ford 1.12)", 15), ("รูในแบบ", 24), ("หนารวม (มม.)", 9), ("ที่มา", 28), ("ข้อสังเกต", 52), ("สถานะ", 11),
           ("สเปกจริงของ RRS", 26), ("ชิ้นส่วนที่ช่างเรียก", 38)])
    table = rows(model)
    for n, x in enumerate(table, 1):
        write(sheet, n + 4, [n, x["step"], x["what"], x["count"], x["kind"], x["size"], x["length"], x["grade"], x["washers"], x["nut"], x["torque"],
                             x["holes"], x["grip"], x["from"], x["warn"], x["state"], None, x["call"]], (1, 2, 4, 6, 7, 8, 9, 10, 11, 13, 16))
        sheet.cell(n + 4, 17).fill = fill
        if x["warn"]:
            sheet.cell(n + 4, 15).fill = warm
    last = len(table) + 4
    if table:
        sheet.auto_filter.ref = f"A4:R{last}"
    buy = book.create_sheet("สรุปจำนวนซื้อ")
    start(buy, "สรุปจำนวนที่ต้องใช้ต่อคัน", "นับจากแผ่น “จุดยึด” เฉพาะจุดที่โปรแกรมเสนอ (ไม่รวมชิ้นที่มีในแบบแล้ว) · ยังไม่เผื่อเสีย",
          [("รายการ", 40), ("ขนาด", 10), ("ยาว (มม.)", 10), ("เกรด", 8), ("จำนวน", 10), ("ชิ้นส่วนที่ช่างเรียก", 38)])
    calls = {(x["kind"], x["size"], x["length"], x["grade"]): x["call"] for x in table}
    kinds = list(dict.fromkeys((x["kind"], x["size"], x["length"], x["grade"]) for x in table if x["size"]))
    kinds.sort(key=lambda k: (KINDS.index(k[0]) if k[0] in KINDS else 9, _number(k[1]), k[2]))
    r = 5
    span = lambda col: f"'จุดยึด'!${col}$5:${col}${max(last, 5)}"  # noqa: E731
    for kind, size, length, grade in kinds:
        write(buy, r, [kind, size, length, grade or None, None, calls.get((kind, size, length, grade), "")], (2, 3, 4, 5))
        of_grade = f",{span('H')},D{r}" if grade else ""
        buy.cell(r, 5).value = f"=SUMIFS({span('D')},{span('E')},A{r},{span('F')},B{r},{span('G')},C{r}{of_grade})"
        r += 1
    chassis = f"(LEFT({span('N')},5)=\"ขายึด\")"  # their washers are Ford's thick ones
    for size in sorted({k[1] for k in kinds if k[0] in ("โบลต์", SUNK)}, key=_number):
        thick = any(x["size"] == size and x["from"].startswith("ขายึด") for x in table)
        plain = any(x["size"] == size and x["washers"] and not x["from"].startswith("ขายึด") for x in table)
        for text, col, only in ((("แหวน", "I", f"*(1-{chassis})"),) if plain else ()) + ((("แหวนหนา Ø50×5 (ขายึดแชสซี)", "I", f"*{chassis}"),) if thick else ()) \
                + (("น็อตล็อก (ไนลอน)", "J", ""),):
            write(buy, r, [text, size, None, None, None], (2, 5))
            buy.cell(r, 5).value = f"=SUMPRODUCT(({span('F')}=B{r})*({span('E')}<>\"สลัก\"){only}*{span('D')}*{span(col)})"
            r += 1
    book.save(str(path))
    return len(table)
