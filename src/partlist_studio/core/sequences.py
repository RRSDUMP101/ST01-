"""โมเดลที่นำเข้าทุกชนิดให้ละเอียดสมจริงเหมือนกัน: what every imported model gets, whatever it is.

A file is read (cad_import, load_obj, load_stl) and then sorted here: is it a dump body, a flat tray, a box trailer or
something nobody has seen before? Each gets its steps, the way every part really goes in (worked out from the shapes), what
its parts are made of, the vehicle under it where the drawing tells where that is, and the nuts, bolts and screws that its
holes ask for.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

import numpy as np

from . import assembly3d as a3
from . import drafts, fitting
from .assembly3d import LAST_TURN, AssemblyModel, Known, Part3D
from .revise import Changes, carry

DUMP, TRAY, TRAILER = "dump", "tray", "trailer"
STRANGE = 0.25  # so many of the parts may be unknown to the 13 steps of a flat tray
TITLES = {DUMP: "ลำดับกระบะดั้มพ์ 15 ขั้น (ร่าง)", TRAY: "ลำดับกระบะพื้นเรียบ 13 ขั้น", TRAILER: "ลำดับหางลาก {n} ขั้น"}


@dataclass
class Sorted:
    """What was made of a model, to be said to the user."""

    kind: str = ""  # '' = none of the bodies RRS builds
    title: str = ""
    unsorted: int = 0  # parts whose name does not say what they are
    points: int = 0  # fastening points found
    changes: Changes | None = None  # against the drawing of the same product before this one


def kind_of(model: AssemblyModel) -> str:
    """Told from the names: a hoist and a rear pivot make a dump body, long beams and a drawbar a trailer."""
    if a3.dump_sequence_fits(model) >= 3:
        return DUMP
    if trailer_fits(model):
        return TRAILER
    steps = a3.tray_sequence_fits(model)
    if steps < 4:
        return ""
    # any body has beams, a floor, a flap and lamps: the 13 steps are for one whose parts are (nearly) all known in them
    real = [p for p in model.parts if p.group != a3.REF_GROUP and not p.fix]
    return TRAY if steps >= 8 or len(real) < drafts.LEAST_PARTS or len(a3.tray_unsorted(model)) <= STRANGE * len(real) else ""


def sort_model(model: AssemblyModel, job=None, kind: str | None = None, tidy: bool = True, levels: dict[str, str] | None = None,
               decided: list[dict] = (), before: AssemblyModel | None = None) -> Sorted:
    """Steps, ways, materials, vehicle and fastening points for a model that was just read. `kind`: what it is, when the
    caller knows. `levels`: see apply_tray_sequence. `decided`: the bolts that were confirmed on the model of this product
    before this one; `before`: that model, whose names, steps and Part No. go over to this one."""
    from . import fixings

    kind = kind_of(model) if kind is None else kind
    out = Sorted(kind)
    if kind == DUMP:
        out.unsorted = len(a3.dump_unsorted(model))
        a3.apply_dump_sequence(model, job, tidy=tidy)
    elif kind == TRAY:
        out.unsorted = len(a3.tray_unsorted(model, levels))
        a3.apply_tray_sequence(model, job, levels=levels, tidy=tidy)
        dress_tray(model)
    elif kind == TRAILER:
        out.unsorted = apply_trailer_sequence(model, tidy=tidy)
    elif drafts.fits(model):
        out.unsorted = drafts.apply(model, job, tidy=tidy)
        out.title = f"ลำดับร่าง {len(model.steps)} ขั้น"
    else:
        a3.auto_steps(model)
        for p in model.parts:
            p.look = look_of(p)
    if kind != DUMP and has_shapes(model):
        fit_ways(model)
    if has_shapes(model):
        _skins(model)
    out.title = out.title or TITLES.get(kind, "").format(n=len(model.steps))
    if before is not None:
        out.changes = carry(before, model)
        if out.changes:
            out.title = ""  # the steps are those a person has worked on
            if out.changes.any():
                model.note = f"ต่างจากแบบก่อน: {out.changes.text()}" + (f" · {model.note}" if model.note else "")
    if has_shapes(model):
        out.points = fixings.find(model, job, decided)
    return out


def _skins(model: AssemblyModel) -> None:
    """A mesh of an OBJ or STL file that closes: its faces turned outwards, so that the view can leave out its back."""
    from .cad_import import _closed

    for p in model.parts:
        if p.cull or p.fix or p.shape != "mesh" or not p.id.startswith("m") or not p.mesh or any(len(f) != 3 for f in p.mesh):
            continue
        tri = np.asarray(p.mesh, dtype=float)
        closed, volume = _closed(tri)
        if closed and abs(volume) > 1e-6:
            p.cull = True
            if volume < 0:
                p.mesh = tri[:, ::-1].tolist()


def has_shapes(model: AssemblyModel) -> bool:
    return any(p.shape == "mesh" and p.mesh for p in model.parts if p.step > 0)


# --------------------------------------------------------------------------- which way every part goes in
def fit_ways(model: AssemblyModel) -> None:
    """For each part the turn it is fitted in and the way it comes from: out of the six ways the one that is free and the
    most natural - a sheet square to itself, what is on the outside from outside, what lies on something from above, a
    screw along its hole. Left and right are fitted alike."""
    shapes = fitting.Shapes()
    real = [p for p in model.parts if p.step > 0 and not p.fix]
    if not real:
        return
    lo, hi = (np.array(v) for v in model.bounds(real))
    mid, half = (lo + hi) / 2, np.maximum((hi - lo) / 2, 1.0)
    whole = float(np.linalg.norm(hi - lo))
    there: list[Part3D] = []
    for n in range(1, len(model.steps) + 1):
        parts = [p for p in model.parts_of_step(n) if not p.fix]
        jig = "จิ๊ก" in model.steps[n - 1].phase or n == 1
        reach = max((float(np.linalg.norm(shapes.box(p)[1] - shapes.box(p)[0])) for p in parts), default=1.0)
        for p in parts:
            size = float(np.linalg.norm(shapes.box(p)[1] - shapes.box(p)[0]))
            p.turn = LAST_TURN if a3.FASTENER.search(p.name) else p.turn or (0 if size > 0.45 * reach else 1 if size > 0.12 * reach else 2)
        for k, turn in enumerate(sorted({p.turn for p in parts})):
            small = turn == LAST_TURN
            now = [p for p in parts if p.turn == turn]
            families: dict[tuple, dict[str, list[Part3D]]] = {}  # what is fitted alike → its units, left and right
            for p in now:
                c = (shapes.box(p)[0] + shapes.box(p)[1]) / 2
                side = "" if abs(c[1] - mid[1]) < 0.12 * half[1] else "L" if c[1] < mid[1] else "R"
                name = re.sub(r"\s+\d+$", "", a3.SIDE.sub("", p.name)).strip()
                hole = tuple(fitting.along(shapes, p)) if small else ()
                key = (p.id, "", hole) if small else (name, "" if not side else "s", ())
                # parts of one name at both ends of the body, or at the top and the bottom, each go their own way
                ends = tuple(int(np.sign(v) * (abs(v) > 0.55)) for v in ((c - mid) / half)[[0, 2]])
                families.setdefault((*key, ends), {}).setdefault(side, []).append(p)
            for (_name, _side, hole, _ends), units in families.items():
                sided = []
                for unit in units.values():
                    left = sum(p.centre()[1] for p in unit) / len(unit) < mid[1]
                    sided.append((unit, {"up": "+z", "down": "-z", "back": "+x", "front": "-x", "out": "-y" if left else "+y", "in": "+y" if left else "-y"}))
                words = {v: w for w, v in sided[0][1].items()}
                unit = sided[0][0]
                box = np.min([shapes.box(p)[0] for p in unit], axis=0), np.max([shapes.box(p)[1] for p in unit], axis=0)
                if hole:
                    ways = [words[h] for h in hole]
                else:
                    ways = [words[a] for a in _wishes(shapes, unit, (box[0] + box[1]) / 2, mid, half, jig)]
                length = float((box[1] - box[0]).max())
                travel = min(length * 1.1, 0.03 * whole) if small else min(350.0, 0.12 * whole)
                if not small and ways[0] == "down" and fitting.way_out(shapes, sided, there, ["down"], travel)[1] >= fitting.FREE > \
                        fitting.way_out(shapes, sided, there, ["up"], travel)[1]:
                    ways = ["up", *(w for w in ways if w != "up")]  # a floor lies on its beams
                # the first wish is taken even when a cover drawn round it is a little in the way (a wall under its corner strips)
                way = ways[0] if not small and fitting.way_out(shapes, sided, there, ways[:1], travel)[1] < 0.3 else \
                    fitting.way_out(shapes, sided, there, ways, travel)[0]
                far = min(160.0, 0.05 * whole) if small else min(0.15 * whole, 700.0, max(0.05 * whole, 1.6 * length)) * (1.0 + 0.12 * min(k, 4))
                for unit, axes in sided:
                    for p in unit:
                        p.explode = [float(v) * far for v in fitting.AXES[axes[way]]]
            there += now


def _wishes(shapes: fitting.Shapes, unit: list[Part3D], centre: np.ndarray, mid: np.ndarray, half: np.ndarray, jig: bool) -> list[str]:
    """The six ways, the most natural first, for parts whose middle is at `centre`."""
    size = np.mean([shapes.box(p)[1] - shapes.box(p)[0] for p in unit], axis=0)
    thin = 1.0 - size / max(float(size.max()), 1.0)  # square to a sheet, across a beam: not along it
    outward = (centre - mid) / half
    score = {}
    for name, axis in fitting.AXES.items():
        k = int(np.argmax(np.abs(axis)))
        s = axis[k]
        score[name] = 1.1 * float(outward[k]) * s + 0.8 * float(thin[k])
        if k == 2:
            score[name] += (0.9 if jig else 0.25) * s
        if k == 0:
            score[name] -= 0.15
    return sorted(score, key=lambda a: -score[a])


# --------------------------------------------------------------------------- what the parts are made of
ZINC = re.compile(r"(?i)บานพับ|กลอน|มือจับ|ก้านล็อก|ตะขอ|สลัก|หูร้อย|โซ่|hinge|latch|handle|\bhook|clevis|shackle|\bchain")
TREAD = re.compile(r"(?i)ตีนไก่|กันลื่น|checker|chequer|tread ?plate|อะลู|อลู|alumin")
RUBBER = re.compile(r"(?i)ลูกยาง|ยางกัน|ยางรอง|ซีล|rubber|gasket|\bseal|tyre|\btire")
LAMP = re.compile(r"(?i)ไฟ(?!ฟ้า)|lamp|\blight|\bled\b|reflector|สะท้อนแสง|13b504")
PLASTIC = re.compile(r"(?i)camera|กล้อง|rvc|19h391|connector|ปลั๊ก|j28370|shld")
GREYS = 0.06  # a colour with less between its strongest and its weakest channel is the grey CAD gives to what nobody painted


def look_of(part: Part3D) -> str:
    """The material a name (and the colour of the drawing) tells of; '' when they do not: the colour of the drawing."""
    text = f"{part.name} {part.group}"
    if a3.FASTENER.search(part.name) or ZINC.search(part.name):
        return "ชุบซิงค์"
    if TREAD.search(part.name):
        return "อะลูมิเนียม" if re.search(r"(?i)อะลู|อลู|alumin", part.name) else "แผ่นตีนไก่"
    if RUBBER.search(part.name):
        return "ยาง"
    try:
        r, g, b = (int(part.color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    except ValueError:
        return ""
    if LAMP.search(text):
        if max(r, g, b) < 0.45:
            return "พลาสติกดำ"
        if "แดง" in part.name or r > 0.6 and g < 0.35 and b < 0.35 and "เหลือง" not in part.name:
            return "เลนส์แดง"
        return "เลนส์ส้ม" if "เหลือง" in part.name or "ส้ม" in part.name or r > 0.6 and 0.4 < g < 0.9 and b < 0.35 else ""
    if PLASTIC.search(text):
        return "พลาสติกดำ"
    if max(r, g, b) - min(r, g, b) < GREYS and 0.35 < r < 0.85:
        return "เหล็ก"
    return ""


# --------------------------------------------------------------------------- the flat tray
TRAY_BLACK = re.compile(r"โครงล่าง(?! (?:หน้า|หลัง))|โครงตัวล่าง|ซับเฟรม|คานตามยาว|คานขวาง|ขาเต้า|เต้า|แท่นยึด|ขายึดบังโคลน")
TRAY_FEET = re.compile(r"^(รอง)?ขาเต้า")


def dress_tray(model: AssemblyModel) -> None:
    """Materials of a flat tray, and the Ford under it: its brackets (ขาเต้า) stand on the mounts of the chassis."""
    for p in model.parts:
        if p.group == a3.REF_GROUP or p.fix:
            continue
        p.look = look_of(p)
        if p.look in ("", "เหล็ก"):
            p.look = "ดำ" if p.step in (5, 6) or TRAY_BLACK.search(f"{p.name} {p.group}") else "ขาว"
    a3.add_vehicle(model, tray_feet(model))


def tray_feet(model: AssemblyModel) -> list[Part3D]:
    return [p for p in model.parts if p.step > 0 and TRAY_FEET.search(p.name) and p.name.startswith("ขาเต้า")]


# --------------------------------------------------------------------------- the box trailer
LEAF = re.compile(r"^ประตูตู้ [12](?!\d)")
DOORS, RODS = "ประตูข้าง", "ก้านล็อก + มือจับประตู"
HINGES = "บานพับ + หูรับกลอน"
# The bodies of 'รวมหางลาก ford มีตู้' (STEP of 5 Dec 2026), whose names only count them: known by that name and their size,
# named for the technician by what they are and where (for RRS to confirm). The name in the file stays in the note.
TRAILER_KNOWN = tuple(Known(*row) for row in (
    ("เสากลาง", (34, 34, 2254), "ก้านล็อกประตู", RODS, 14), ("เสากลาง", (19, 30, 340), "มือจับก้านล็อก", RODS, 14),
    ("เสากลาง", (40, 47, 98), "ขารับก้านล็อก", RODS, 14), ("เสากลาง", (47, 98, 220), "ปลอกครอบหัวก้านล็อก", RODS, 14),
    ("เสากลาง", (12, 47, 127), "ตัวล็อกมือจับ", RODS, 14), ("เสากลาง", (19, 23, 30), "หูยึดมือจับ", RODS, 14),
    ("บานพับ ใหญ่", (65, 90, 298), "บานพับประตู – แผ่นยึดบาน", HINGES, 14), ("บานพับ ใหญ่", (40, 66, 105), "บานพับประตู – หูยึดเสา", HINGES, 14),
    ("part002", (25, 37, 65), "หูรับกลอนประตู", HINGES, 14),
    ("4x5500 p2", (27, 120, 1539), "คานแม่ช่วงหน้า", "คานแม่", 4), ("4x5500 p2", (27, 120, 2116), "คานแม่ช่วงหลัง", "คานแม่", 4),
    ("4x5500 p2", (3, 32, 40), "แผ่นรองรูคานแม่", "คานแม่", 4),
    ("บน p2", (38, 75, 1800), "คานขอบพื้นหน้า", "คานขวาง", 5), ("บน p4", (50, 50, 1754), "คานขวางรับพื้น", "คานขวาง", 5),
    ("บน p8", (50, 50, 1624), "คานขวางเสริมหน้า", "คานขวาง", 5), ("บน p9", (50, 50, 644), "คานกลางต่อคันลาก", "คานขวาง", 5),
    ("คาน", (50, 100, 1624), "คานขวางกลาง", "คานขวาง", 5), ("คาน1", (50, 100, 1624), "คานขวางท้าย", "คานขวาง", 5),
    ("คานกลาง3มิล", (50, 75, 1754), "คานขวางกลาง 3 มม.", "คานขวาง", 5),
    ("บน p1", (38, 75, 5700), "คานขอบพื้นข้าง", "คานตามยาว / รองพื้น", 6), ("บน p3", (50, 100, 5679), "คานข้างแชสซี", "คานตามยาว / รองพื้น", 6),
    ("บน p3", (2, 50, 100), "แผ่นปิดปลายคานข้าง", "คานตามยาว / รองพื้น", 6), ("บน p5", (38, 75, 5636), "คานกลางตามยาว", "คานตามยาว / รองพื้น", 6),
    ("บน p6", (38, 75, 1800), "คานขอบพื้นท้าย", "คานตามยาว / รองพื้น", 6), ("บน p7", (50, 100, 1724), "คานขวางหน้าแชสซี", "คานตามยาว / รองพื้น", 6),
    ("กล่อง 1x1", (25, 25, 5662), "เหล็กกล่อง 1×1 นิ้ว รองพื้น", "คานตามยาว / รองพื้น", 6),
    ("i ban", (50, 100, 5700), "คานตามยาวรองพื้น", "คานตามยาว / รองพื้น", 6), ("ชิ้นที่", (2, 154, 1804), "แผ่นปิดหน้าโครงพื้น", "คานตามยาว / รองพื้น", 6),
    ("ล่าง p1", (100, 861, 2302), "แขนคันลาก", "คันลาก", 7), ("ล่าง p2", (50, 50, 648), "ค้ำแขนคันลาก", "คันลาก", 7),
    ("ล่าง p3", (50, 100, 1722), "คานขวางคันลาก ตัวหลัง", "คันลาก", 7), ("ล่าง p4", (50, 100, 2205), "ท่อกลางคันลาก", "คันลาก", 7),
    ("ล่าง p5", (50, 100, 1614), "คานขวางคันลาก ตัวกลาง", "คันลาก", 7), ("ล่าง p6", (50, 100, 607), "คานขวางคันลาก ตัวหน้า", "คันลาก", 7),
    ("ตัวประกบล่าง", (7, 89, 150), "แผ่นประกบคันลาก ตัวล่าง", "คันลาก", 7), ("ตัวประกบล่าง", (7, 125, 150), "แผ่นประกบคันลาก ตัวล่าง", "คันลาก", 7),
    ("ตัวประกบบน", (7, 92, 150), "แผ่นประกบคันลาก ตัวบน", "คันลาก", 7), ("ตัวประกบบน", (7, 150, 152), "แผ่นประกบคันลาก ตัวบน", "คันลาก", 7),
    ("ตัวประกบล่าง1", (6, 117, 250), "แผ่นประกบค้ำคันลาก ตัวกลาง", "คันลาก", 7), ("ตัวประกบล่าง1", (6, 117, 119), "แผ่นประกบค้ำคันลาก ตัวข้าง", "คันลาก", 7),
    ("part006", (7, 215, 300), "แผ่นประกบใต้หัวคันลาก", "คันลาก", 7), ("ชิ้นที่", (6, 316, 321), "แผ่นประกบบนหัวคันลาก", "คันลาก", 7),
    ("พื้นหน้า", (85, 102, 2850), "ขอบพื้นข้าง ช่วงหน้า", "พื้นตู้", 9), ("พื้น", (85, 102, 2850), "ขอบพื้นข้าง ช่วงหน้า", "พื้นตู้", 9),
    ("พื้นหลัง", (85, 102, 2850), "ขอบพื้นข้าง ช่วงหลัง", "พื้นตู้", 9),
    ("พื้นตีนไก่", (6, 1200, 1682), "แผ่นพื้นตีนไก่", "พื้นตู้", 9), ("พื้นตีนไก่", (6, 1012, 1682), "แผ่นพื้นตีนไก่ (หัว–ท้าย)", "พื้นตู้", 9),
    ("พื้นตีนไก่", (4, 136, 181), "ถาดช่องผูกรัดใต้พื้น", "พื้นตู้", 9), ("พื้นตีนไก่", (4, 136, 169), "ถาดช่องผูกรัดใต้พื้น", "พื้นตู้", 9),
    ("ตู้ p1", (50, 100, 2254), "เสามุมตู้", "โครงตู้", 11), ("ตู้ p3", (50, 100, 1800), "คานบนหน้าตู้", "โครงตู้", 11),
    ("ตู้ p4", (50, 100, 1700), "คานล่างหน้าตู้", "โครงตู้", 11), ("ตู้ p5", (50, 100, 1800), "คานบนท้ายตู้", "โครงตู้", 11),
    ("ตู้ p6", (50, 100, 1700), "คานล่างท้ายตู้", "โครงตู้", 11), ("part003", (101, 101, 2300), "ฉากหุ้มเสามุม", "โครงตู้", 11),
    ("part004", (101, 101, 1800), "ฉากหุ้มคานบน", "โครงตู้", 11), ("ชิ้นที่", (6, 87, 116), "แผ่นฐานเสามุม", "โครงตู้", 11),
    ("ตู้ p2", (50, 100, 5700), "รางหลังคา", "หลังคา", 12), ("part005", (54, 150, 1808), "ฝาครอบท้ายบน", "หลังคา", 12),
    ("ประตูตู้2", (19, 19, 5602), "โครงหลังคา ตามยาว", "หลังคา", 12), ("ประตูตู้2", (19, 38, 1700), "โครงหลังคา ขวาง", "หลังคา", 12),
    *(("ประตูตู้2", (1, w, 1804), "แผ่นหลังคา", "หลังคา", 12) for w in (1133, 1136, 1152)),
    *((f"ประตูตู้{end}", size, f"{what}{'หน้า' if end == 'หน้า' else 'ท้าย'}", "ประตูหน้า / ท้าย", 16) for end in ("หน้า", "ท้าย")
      for size, what in (((1, 1150, 1800), "แผ่นผนัง"), ((19, 19, 2249), "โครงผนังตั้ง "), ((19, 38, 1718), "โครงผนังนอน "))),
    ("แบบกล่องใหม่", (286, 300, 1665), "กล่องเก็บของหน้าตู้ – ตัวกล่อง", "กล่องเก็บของหน้าตู้", 17),
    ("แบบกล่องใหม่", (149, 254, 1598), "กล่องเก็บของหน้าตู้ – ฝา", "กล่องเก็บของหน้าตู้", 17), ("ล้อ", (90, 90, 1920), "เพลา", "ชุดล้อ + บังโคลน", 8),
))
TRAILER_LOOKS = {  # group → what it is made of (videos of the factory, Nov 2026: black frames, white panels)
    "คานแม่": "ดำ", "คานขวาง": "ดำ", "คานตามยาว / รองพื้น": "ดำ", "คันลาก": "ดำ", "ชุดล้อ + บังโคลน": "ดำ", "พื้นตู้": "แผ่นตีนไก่",
    DOORS: "ขาว", "โครงตู้": "ขาว", "หลังคา": "ขาว", "บานพับ + หูรับกลอน": "ชุบซิงค์", RODS: "ชุบซิงค์", "ประตูหน้า / ท้าย": "ขาว",
    "กล่องเก็บของหน้าตู้": "อะลูมิเนียม", "ไฟ + ป้าย": "ขาว", "อุปกรณ์ของ Ford": "พลาสติกดำ",
}


def _plain(name: str) -> str:
    """'บน p3_Mirror 02' → 'บน p3'."""
    from .z3_model import _base

    return re.sub(r"\s\d\d$|(?<=^ชิ้นที่)\s\d+$", "", _base(name)).strip()


def _known(base: str, size: list[float]) -> Known | None:
    """The part of the RRS trailer with this name and size."""
    rows = [k for k in TRAILER_KNOWN if k.file == base.lower() and all(abs(a - b) <= max(2.5, 0.01 * b) for a, b in zip(size, k.size))]
    return min(rows, key=lambda k: math.dist(size, k.size), default=None)


def trailer_fits(model: AssemblyModel) -> bool:
    from .z3_model import TRAILER_FITS, trailer_group

    real = [p for p in model.parts if p.group != a3.REF_GROUP]
    found = [trailer_group(_plain(a3.file_name(p))) or trailer_group(_plain(p.group)) for p in real]
    groups = {g[0] for g in found if g}
    return {"คานแม่", "คันลาก"} <= groups and sum(1 for g in found if g) >= TRAILER_FITS * len(real)


def apply_trailer_sequence(model: AssemblyModel, tidy: bool = True) -> int:
    """The steps of the RRS trailer on a model with its real shapes (from a STEP or IGES), turned so that its rear is
    where the program has the rear. Returns how many parts nothing was known of."""
    from . import z3_model as z3

    model.parts = [p for p in model.parts if not p.fix]
    real = [p for p in model.parts if p.group != a3.REF_GROUP]
    base = {p.id: _plain(a3.file_name(p)) for p in real}
    file_group = {p.id: a3._base_group(p) for p in real}
    found: dict[str, tuple[str, int]] = {}
    unsorted = 0
    shapes = fitting.Shapes()
    for p in real:
        lo, hi = shapes.box(p)
        size = sorted(float(v) for v in hi - lo)
        leaf = LEAF.match(_plain(file_group[p.id])) or LEAF.match(base[p.id])
        known = _known(base[p.id], size)
        if known:
            found[p.id] = (known.group, known.step)
        elif leaf and base[p.id].startswith("ประตูตู้"):
            skin = size[0] < 2.0 and size[1] * size[2] > 0.3e6
            found[p.id] = (DOORS, 13 if skin else 10)
        else:
            got = z3.trailer_group(base[p.id]) or z3.trailer_group(_plain(file_group[p.id]))
            if got is None and _beam(size):  # 'i ban': a long tube under the floor
                got = ("คานตามยาว / รองพื้น", 6)
            unsorted += got is None
            found[p.id] = got or (z3.UNSORTED, z3.TRAILER_UNSORTED_STEP)
    _turn_rear(model, [p for p in real if found[p.id][0] == "คันลาก"], real)
    model.steps = z3.trailer_sequence()
    for p in real:
        p.group, p.step = found[p.id]
    if not any(p.step in (10, 11) for p in real):  # the flat trailer: no box is put on it
        gone = [n for n, s in enumerate(model.steps, 1) if s.phase == z3.TRAILER_PHASES[2] and not model.parts_of_step(n)]
        for n in reversed(gone):
            a3.remove_step(model, n)
    for n, step in enumerate(model.steps, 1):
        step.no_parts = not model.parts_of_step(n)
        if step.title.startswith(("ตั้งโครงตู้", "หลังคา")):
            step.without = DOORS  # the leaves lie on the floor until they are hung
        elif step.title.startswith("แขวนประตูข้าง"):
            step.brings = DOORS
    if tidy:
        _name_trailer(model, real, base, file_group)
    for p in real:
        p.look = look_of(p) if found[p.id][0] in ("ไฟ + ป้าย", z3.UNSORTED) else ""
        if p.look in ("", "เหล็ก"):
            p.look = TRAILER_LOOKS.get(found[p.id][0], p.look)
        if base[p.id].startswith("พื้น") and not p.name.startswith("แผ่นพื้น"):
            p.look = "ดำ"  # the side rails of the floor
    real_wheels(model)
    return unsorted


def _beam(size: list[float]) -> bool:
    return size[2] > 1500 and size[1] < 160


def _turn_rear(model: AssemblyModel, front: list[Part3D], real: list[Part3D]) -> None:
    """Turned about the upright axis until what is in front is at −X (+X is the rear, +Y the right of the vehicle)."""
    lo, hi = model.bounds(real)
    a, b = model.bounds(front) if front else (lo, hi)
    way = [(a[i] + b[i]) / 2 - (lo[i] + hi[i]) / 2 for i in (0, 1)]
    if abs(way[1]) > abs(way[0]):
        turn = 1 if way[1] < 0 else 3  # quarter turns: front at −Y → X = Y, Y = −X
    else:
        turn = 0 if way[0] <= 0 else 2
    turn_model(model, turn)


def turn_model(model: AssemblyModel, quarters: int) -> None:
    """The whole model turned about Z by quarters: one takes −Y to −X."""
    quarters %= 4
    if not quarters:
        return
    c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[quarters]

    def turned(points: list) -> list:
        try:
            t = np.asarray(points, dtype=float)
            if t.ndim != 3:
                raise ValueError
            return np.round(np.stack((c * t[..., 0] + s * t[..., 1], -s * t[..., 0] + c * t[..., 1], t[..., 2]), axis=-1), 4).tolist()
        except ValueError:  # faces of several numbers of corners (OBJ)
            return [[[c * x + s * y, -s * x + c * y, z] for x, y, z in f] for f in points]

    for p in model.parts:
        if p.detail:
            p.detail = turned(p.detail)
        if p.shape == "mesh":
            p.mesh = turned(p.mesh)
        elif p.shape == "box":
            lo, hi = p.bounds()
            corner = [(c * x + s * y, -s * x + c * y) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])]
            xs, ys = zip(*corner)
            p.pos, p.dims = [min(xs), min(ys), lo[2]], [max(xs) - min(xs), max(ys) - min(ys), hi[2] - lo[2]]
        x, y, z = p.explode
        p.explode = [c * x + s * y, -s * x + c * y, z]


def _name_trailer(model: AssemblyModel, real: list[Part3D], base: dict[str, str], file_group: dict[str, str]) -> None:
    leaves: dict[str, list[Part3D]] = {}
    for p in real:
        if LEAF.match(_plain(file_group[p.id])) or LEAF.match(base[p.id]):
            leaves.setdefault(file_group[p.id], []).append(p)
    # the 8 leaves: by their side and their place from the front
    place = {}
    middle = {g: (sum(p.centre()[0] for p in ps) / len(ps), sum(p.centre()[1] for p in ps) / len(ps)) for g, ps in leaves.items()}
    for sign, side in ((-1, "ซ้าย"), (1, "ขวา")):
        for n, g in enumerate(sorted((g for g, m in middle.items() if (m[1] > 0) == (sign > 0)), key=lambda g: middle[g][0]), 1):
            place[g] = f"ประตูข้าง{side} บานที่ {n}"
    for p in real:
        old, kept = a3.file_name(p), p.note
        lo, hi = p.bounds()
        size = sorted(hi[i] - lo[i] for i in range(3))
        known = _known(base[p.id], size)
        new = ""
        if known:
            new = known.name
        elif p.group == DOORS:
            new = "แผ่นผิวประตู" if p.step == 13 else "โครงบานประตู" if size[2] > 1000 and size[0] > 5 else "แผ่นรองในบานประตู"
        if new and a3.IN_FILE not in kept:
            p.note = f"{kept} · {a3.IN_FILE}{old}".strip(" ·")
            p.name = new + ("_Mirror" if a3.MIRROR.search(old) else "")
        if file_group[p.id] in place and place[file_group[p.id]] not in p.note:
            p.note = f"{place[file_group[p.id]]} · {p.note}".strip(" ·")
        p.file_group, p.auto_group = file_group[p.id], p.group
    a3.tidy_names(model, rear=1.0)


# --------------------------------------------------------------------------- wheels
def real_wheels(model: AssemblyModel) -> int:
    """A wheel that is drawn as one smooth lump gets a tyre and a steel rim of the same size in the same place."""
    count = 0
    for p in list(model.parts):
        if not re.match(r"(?i)^(ล้อ|wheel)", p.name) or p.shape != "mesh" or p.fix or a3.REF_GROUP == p.group or "กระทะ" in p.name or "ยาง" in p.name:
            continue
        lo, hi = (np.array(v) for v in p.bounds())
        size, mid = hi - lo, (lo + hi) / 2
        if abs(size[0] - size[2]) > 0.06 * size[2] or not 0.15 < size[1] / size[2] < 0.6 or not 250 < size[2] < 1400:
            continue
        side = 1 if mid[1] > np.mean([q.centre()[1] for q in model.parts if q.step > 0]) else -1
        rim = _rim_of(p, mid)
        meshes = list(a3.wheel_meshes(float(mid[0]), float(mid[1]), float(mid[2]), side, float(size[2]) / 2, float(size[1]) / 2, rim))
        note = f"ในแบบเป็นก้อนเรียบ – โปรแกรมวาดล้อขนาดเท่าแบบ Ø{size[2]:,.0f} × {size[1]:,.0f} มม."
        place = model.parts.index(p)
        steel = replace(p, id=f"{p.id}r", name=p.name.replace("ล้อ", "ล้อ – กระทะเหล็ก", 1), mesh=meshes[1], look="เงิน", cull=False, note=note)
        p.name, p.mesh, p.look, p.cull = p.name.replace("ล้อ", "ล้อ – ยาง", 1), meshes[0], "ยาง", False
        p.note = f"{note} · {p.note}".strip(" ·")
        model.parts.insert(place + 1, steel)
        count += 1
    return count


def _rim_of(p: Part3D, mid: np.ndarray) -> float:
    """Radius of the rim: of the usual wheels (13 to 18 inch) the one that leaves a tyre wall of a trailer."""
    lo, hi = p.bounds()
    r = (hi[2] - lo[2]) / 2
    return min((inch * 25.4 / 2 for inch in (10, 12, 13, 14, 15, 16, 17, 18, 20, 22.5)), key=lambda v: abs(v - 0.585 * r))
