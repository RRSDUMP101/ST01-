"""โมเดลตัวอย่างที่ละเอียดเหมือนชิ้นงานจริง: the models made from the sizes of a job, with the shapes a workshop would make.

`assembly3d.build_tray` / `build_box` decide which parts a body has, how big they are and where they lie; here each gets its
real form - folded channels with their holes, ribbed sides, a grille, hinges, latches, wheels - and the small parts that
belong to it. The box trailer is built here altogether, after the drawing of RRS (docs/TRAILER_INSTALL.md): its main sizes
follow the job, its sections and fittings are those of the drawing.
"""

from __future__ import annotations

import math

import numpy as np

from . import assembly3d as a3
from . import sheetmetal as sm
from .assembly3d import REF_GROUP, AssemblyModel, Part3D
from .sheetmetal import X, Y, Z, angle, channel, circle, formed, joined, pipe, placed, plate, rod, rounded, sheet, slot, tube, turned, window

GLASS = "#5E6B78"


def _set(p: Part3D, *shapes: np.ndarray, look: str = "") -> None:
    p.shape, p.mesh, p.cull = "mesh", joined(*shapes), True
    p.look = look or p.look


class _Maker:
    """Adds parts to a model."""

    def __init__(self, model: AssemblyModel, prefix: str = "d"):
        self.model, self.prefix, self.n = model, prefix, 0

    def __call__(self, name: str, group: str, step: int, *shapes: np.ndarray, look: str = "", size: str = "", cull: bool = True, note: str = "") -> Part3D:
        self.n += 1
        p = Part3D(f"{self.prefix}{self.n}", name, group, "mesh", step=step, size=size, note=note, look=look, color="#A0A0A0" if step else a3.VEHICLE)
        p.mesh, p.cull = joined(*shapes), cull
        self.model.parts.append(p)
        return p


# --------------------------------------------------------------------------- small parts that come again and again
def bolt(d: float, length: float) -> np.ndarray:
    """A hexagon bolt with its nut: the underside of the head at 0, the shank down to −length."""
    flats = {6: 10, 8: 13, 10: 16, 12: 18, 14: 21, 16: 24}.get(int(d), d * 1.5)
    r = flats / 2 / math.cos(math.pi / 6)
    head = turned([(0, 0), (0, r), (d * 0.55, r), (d * 0.62, flats / 2 * 0.95), (d * 0.62, 0)], 6)
    shank = turned([(-length, 0), (-length, d * 0.4), (d * 0.1 - length, d / 2), (0, d / 2), (0, 0)], 14)
    nut = turned([(-length + d * 0.3, d / 2), (-length + d * 0.3, flats / 2 * 0.95), (-length + d * 0.36, r), (-length + d * 1.1, r), (-length + d * 1.2, flats / 2 * 0.95),
                  (-length + d * 1.2, d / 2), (-length + d * 0.3, d / 2)], 6)
    return np.concatenate([head, shank, nut])


def washer(inner: float, outer: float, t: float) -> np.ndarray:
    return turned([(0, inner / 2), (0, outer / 2), (t, outer / 2), (t, inner / 2), (0, inner / 2)], 28)


def hinge(width: float = 100.0) -> np.ndarray:
    """A hinge as RRS cuts them: a plate that narrows upwards on the side, one below on the frame, the knuckles between; lying
    in the plane of a (along the hinge) and b (up), its face towards +c. The knuckle's middle at 0."""
    w = width / 2
    up = plate([(-w, 6), (w, 6), (w, 22), (w * 0.45, 58), (-w * 0.45, 58), (-w, 22)], 5)
    down = plate([(-w, -46), (w, -46), (w, -6), (-w, -6)], 5)
    knuckles = [placed(rod(19, width / 3 - 1, 18), (-w + k * width / 3 + 0.5, 0, 5), Y, Z, X) for k in range(3)]
    screws = [placed(turned([(0, 0), (0, 5.4), (0.8, 5.4), (0.8, 2.2), (0.1, 2.0), (0.1, 0)], 16), (x, y, 5)) for x, y in ((0, 46), (-w * 0.62, 18), (w * 0.62, 18),
                                                                                                   (-w * 0.66, -34), (w * 0.66, -34))]
    return np.concatenate([up, down, *knuckles, *screws])


def latch() -> np.ndarray:
    """A corner latch: its plate and its bent handle, upright, face towards +c, its lower edge at 0."""
    base = plate(rounded(62, 230, 8), 4)
    handle = pipe([(31, 205, 6), (31, 200, 30), (31, 120, 22), (31, 60, 40)], 15, 14, 12)
    eye = placed(rod(22, 14, 18), (31, 205, 3))
    return np.concatenate([base, handle, eye])


def rope_hook() -> np.ndarray:
    """A hook for the ropes of the canvas: a bent bar on a small plate; the plate at c = 0, the hook towards +c and −b."""
    return np.concatenate([plate([(-14, -10), (14, -10), (14, 14), (-14, 14)], 4), pipe([(0, 0, 3), (0, 0, 26), (0, -46, 26), (0, -50, 12)], 9, 9, 10)])


def lashing_ring() -> np.ndarray:
    """A ring in a pan, let into a floor: the rim at 0, everything below."""
    pan = formed([(0, 0), (6, 0), (12, -26), (48, -26), (54, 0), (60, 0)], 2, 110)
    ring = pipe([(30, -8, 18), (12, -8, 18), (12, -8, 88), (48, -8, 88), (48, -8, 18), (30, -8, 18)], 10, 14, 10)
    return np.concatenate([pan - (30, 0, 55), ring - (30, 0, 55)])


def frame_holes(length: float, h: float, pitch: float = 300.0) -> list:
    """The web of a long channel: a big hole by turns with two bolt holes and a slot, as in the frames of RRS."""
    out = []
    n = max(1, int((length - 160) // pitch))
    for k in range(n + 1):
        v = 80 + (length - 160) * k / max(n, 1)
        out += [circle(h / 2, v, min(42.0, h * 0.42))] if k % 2 else [slot(h * 0.32, v, 13, 34), circle(h * 0.68, v, 13)]
    return out


def side_panel(depth: float, height: float, t: float, length: float) -> np.ndarray:
    """A ribbed side: two deep folds and a rim at the top and the bottom. a = across (the outer face at `depth`), b = up."""
    d, h = depth - t / 2, height
    i = t / 2
    return formed([(i, 14), (i, i), (d, i), (d, 0.20 * h), (0.40 * d, 0.29 * h), (0.40 * d, 0.41 * h), (d, 0.50 * h), (d, 0.60 * h), (0.40 * d, 0.68 * h),
                   (0.40 * d, 0.80 * h), (d, 0.88 * h), (d, h - i), (i, h - i), (i, h - 26)], t, length)


# --------------------------------------------------------------------------- the vehicle, for the position only
def cab_back(front: float, mid: float, low: float, high: float) -> list[tuple[str, list, str]]:
    """The back of the cab with its window: (name, mesh, colour), its rear face at x = `front`."""
    w, h = 1760.0, high - low
    glass = (w * 0.68, min(430.0, h * 0.36))
    v = h - 130 - glass[1] / 2
    wall = sheet(w, h, 26, [window(w / 2, v, *glass, 60)])
    pane = placed(plate(rounded(glass[0] - 2, glass[1] - 2, 58), 5), (front - 16, mid - glass[0] / 2 + 1, low + v - glass[1] / 2 + 1), Y, Z, X)
    return [("ผนังหลังเก๋ง", joined(placed(wall, (front, mid - w / 2, low), Y, -X, Z)), a3.VEHICLE), ("กระจกหลังเก๋ง", joined(pane), GLASS)]


def rail_shape(x: float, y: float, z: float, length: float, h: float, side: int) -> list:
    """A rail of the Ford's frame from its lower corner on: a channel open to the inside, with holes in its web."""
    web = [circle(h / 2, 200 + 330 * k, 30) for k in range(max(1, int((length - 300) // 330)))]
    c = channel(h, 70, 5, length, {1: web})
    return joined(placed(c, (x, y + (70 if side > 0 else 0), z), -Y if side > 0 else Y, Z, X))


# --------------------------------------------------------------------------- the flat tray and the box body
def detail(model: AssemblyModel, job) -> None:
    """Real shapes for the parts of a tray or a box body made by `assembly3d`, and the hardware on them."""
    from .install_manual import VEHICLE as FORD

    make = _Maker(model)
    length, width = float(job.body_length), float(job.body_width)
    tray = any(p.name == "ฝาท้าย" for p in model.parts)
    step = {"weld": 4, "sides": 8, "mud": 10, "fuel": 11, "lamps": 12} if tray else {}
    by_name: dict[str, list[Part3D]] = {}
    for p in model.parts:
        by_name.setdefault(p.name, []).append(p)
    bolts = [p for p in model.parts if p.name.startswith("สลัก ")]
    along = sorted({round(p.pos[0], 1) for p in bolts})
    for p in list(model.parts):
        lo, hi = (np.array(v) for v in p.bounds())
        size = hi - lo
        side = 1 if (lo[1] + hi[1]) / 2 > 0 else -1
        if p.group == REF_GROUP:
            if p.name.startswith("แชสซีรถ"):
                p.shape, p.mesh, p.cull = "mesh", rail_shape(lo[0], lo[1], lo[2], size[0], size[2], side), True
            elif p.name == "ผนังหลังเก๋ง":
                (_n, wall, _c), (name, pane, colour) = cab_back(hi[0], 0.0, lo[2], hi[2])
                p.shape, p.mesh, p.cull = "mesh", wall, True
                model.parts.insert(model.parts.index(p) + 1, Part3D("ford_glass", name, REF_GROUP, "mesh", mesh=pane, color=colour, cull=True))
            continue
        if p.name.startswith("คานตามยาว"):
            feet = [circle(25, v, 15) for v in along if 30 < v < length - 30]
            c = channel(100, 50, 5, length, {1: frame_holes(length, 90), 0: feet})
            flip = side < 0  # the web outside
            _set(p, placed(c, (lo[0], lo[1] if flip else hi[1], lo[2]), Y if flip else -Y, Z, X), look="ดำ")
        elif p.name == "คานขวาง":
            c = channel(size[2], size[0], 4, size[1], {1: frame_holes(size[1], size[2] - 8, 420.0)})
            _set(p, placed(c, (lo[0], lo[1], lo[2]), X, Z, Y), look="ดำ")
        elif p.name.startswith("คานข้าง") or p.name in ("คานหัว", "คานท้าย"):
            long = 0 if p.name.startswith("คานข้าง") else 1
            b, h, t = 50.0, size[2], 3.0
            m = t / 2
            holes = {2: [circle(h * 0.3, 150 + 300 * k, 9) for k in range(int((size[long] - 200) // 300) + 1)]}
            c = formed([(b - m, 14), (b - m, m), (m, m), (m, h - m), (b - m, h - m), (b - m, h - 14)], t, size[long], holes=holes)
            if long == 0:
                _set(p, placed(c, (lo[0], lo[1] if side < 0 else hi[1], lo[2]), Y if side < 0 else -Y, Z, X), look="ขาว")
            else:
                front = p.name == "คานหัว"
                _set(p, placed(c, (lo[0] if front else hi[0], lo[1], lo[2]), X if front else -X, Z, Y), look="ขาว")
        elif p.name.startswith("แผ่นพื้น"):
            wells = [0.14, 0.38, 0.62, 0.86] if length > 1500 else [0.2, 0.8]
            u = 130.0 if side < 0 else size[1] - 130.0
            cut = [window(u, length * f, 62, 112, 8) for f in wells]
            _set(p, placed(sheet(size[1], length, size[2], cut), (lo[0], lo[1], lo[2]), Y, Z, X), look="ขาว")
            for f in wells:
                if tray:
                    make(f"ห่วงตะขอผูกรัดในพื้น {'ซ้าย' if side < 0 else 'ขวา'}", "ตะขอผูกรัด", step["weld"],
                         placed(lashing_ring(), (lo[0] + length * f, lo[1] + u, hi[2]), Y, Z, X), look="ชุบซิงค์", size="60×110")
        elif p.name == "แหวนรอง Ø50×5":
            _set(p, placed(washer(15, 50, 5), (p.pos[0], p.pos[1], lo[2])), look="ชุบซิงค์")
        elif p.name.startswith("สลัก "):
            _set(p, placed(bolt(float(job.bolt_size.lstrip("M")), 48), (p.pos[0], p.pos[1], lo[2])), look="ชุบซิงค์")
        elif p.name.startswith("แท่นยึดบนแชสซี"):
            cut = [circle(size[1] / 2, size[0] / 2 + s * 35, 15.5) for s in (-1, 1)]
            _set(p, placed(sheet(size[1], size[0], size[2], cut), (lo[0], lo[1], lo[2]), Y, Z, X))
        elif p.name.startswith("เสาโครงกันหัว"):
            _set(p, placed(tube(50, 50, 3, size[2]), lo), look="ขาว")
        elif p.name == "คานบนโครงกันหัว":
            _set(p, placed(tube(50, 50, 3, size[1]), (lo[0], hi[1], lo[2]), X, Z, -Y), look="ขาว")
        elif p.name == "ตะแกรงกันหัว":
            _headboard(p, make, lo, hi)
        elif p.name.startswith("ฝาข้าง"):
            c = side_panel(size[1] + 14, size[2], 1.6, size[0])
            _set(p, placed(c, (lo[0], lo[1] - 14 if side > 0 else hi[1] + 14, lo[2]), Y if side > 0 else -Y, Z, X), look="ขาว")
        elif p.name == "ฝาท้าย":
            c = side_panel(size[0] + 14, size[2], 1.6, size[1])
            _set(p, placed(c, (lo[0] - 14, hi[1], lo[2]), X, Z, -Y), look="ขาว")
        elif p.group == "ไฟ & ป้าย":
            _lamp(p, make, lo, hi, side)
        elif p.group in ("ผนังตู้", "ประตู"):
            _panel(p, lo, hi)
    if tray:
        _tray_hardware(make, model, job, length, width, step)
    else:
        _box_hardware(make, model, length, width)
    # ---- the rear axle of the vehicle: BEMM 1.11.1 D, 5.1.3
    cab = job.cab_spec
    axle = FORD.cab_gap_min - float(job.cab_gap) + cab.body_front_to_rear_axle
    middle = a3.TYRE_LOADED - cab.pad_height_mro
    for side in (-1, 1):
        tyre, rim = a3.wheel_meshes(axle, side * FORD.track / 2, middle, side, ground=middle - a3.TYRE_LOADED)
        for name, mesh, look in ((f"ล้อหลัง – ยาง {a3.TYRE[0]}", tyre, "ยาง"), ("ล้อหลัง – กระทะ 18 นิ้ว", rim, "เงิน")):
            model.parts.append(Part3D(f"ford{len(model.parts)}", name, REF_GROUP, "mesh", mesh=mesh, look=look, color="#33363B",
                                      note="ของรถ – ใช้ดูตำแหน่งเท่านั้น ขนาดโดยประมาณจากคู่มือ Ford"))
    if tray:
        for side, word in ((-1, "ซ้าย"), (1, "ขวา")):
            y = side * (width / 2 - 6)
            guard = formed([(-470, -190), (-300, 40), (300, 40), (470, -190)], 2, 300)
            make(f"บังโคลน {word}", "บังโคลน", step["mud"], placed(guard, (axle, y if side < 0 else y - 300, 50), X, Z, Y), look="ดำ", size="t2 พับ")
            for dx in (-250, 250):
                make(f"ขายึดบังโคลน {word}", "บังโคลน", step["mud"], placed(angle(40, 45, 4, 200), (axle + dx, y + (50 if side < 0 else -250), 100), X, -Z, Y), look="ดำ", size="L40×45×4")


def _headboard(p: Part3D, make: _Maker, lo: np.ndarray, hi: np.ndarray) -> None:
    """The lower half a plain sheet, the upper a grille with six-sided openings behind posts, as on the tray of RRS."""
    w, h = hi[1] - lo[1], hi[2] - lo[2]
    solid = min(310.0, 0.4 * h)
    grille = sm.honeycomb(w - 6, h - solid - 6, 2.0)
    got = grille.reshape(-1, 3)
    span = got.max(axis=0) - got.min(axis=0)
    grille = grille * ((w - 4) / span[0], (h - solid - 4) / span[1], 1)
    _set(p, placed(grille, (lo[0] + 2, lo[1] + 2, lo[2] + solid + 2), Y, Z, X), look="ขาว")
    p.cull = False
    rib = formed([(0, 0), (0, solid * 0.3), (12, solid * 0.4), (12, solid * 0.6), (0, solid * 0.7), (0, solid)], 2, w)
    make("แผ่นล่างตะแกรงกันหัว", p.group, p.step, placed(rib, (lo[0], hi[1], lo[2]), X, Z, -Y), look="ขาว", size=f"t2 {w:g}×{solid:g}")
    for y in (-90.0, 90.0):
        make("เสาตั้งกลางตะแกรงกันหัว", p.group, p.step, placed(tube(25, 25, 2, h - solid), (lo[0] + 6, y - 12.5, lo[2] + solid)), look="ขาว", size="□25×25")
    for side in (-1, 1):
        a, b = np.array((side * 0.36 * w, solid)), np.array((side * 0.21 * w, h))
        way = (b - a) / np.linalg.norm(b - a)
        make("เสาเฉียงตะแกรงกันหัว", p.group, p.step, placed(tube(25, 25, 2, float(np.linalg.norm(b - a))), (lo[0] + 6, a[0] - 12.5, lo[2] + a[1]), X,
                                                                     np.array((0, way[1], -way[0])), np.array((0, way[0], way[1]))), look="ขาว", size="□25×25")


def _lamp(p: Part3D, make: _Maker, lo: np.ndarray, hi: np.ndarray, side: int) -> None:
    size = hi - lo
    if p.name.startswith("ขาแขวน"):
        _set(p, placed(tube(size[0], size[1], 3, size[2]), lo), look="ดำ")
    elif p.name == "คานไฟท้าย":
        c = formed([(size[0], 1.5), (1.5, 1.5), (1.5, size[2] - 1.5), (size[0], size[2] - 1.5)], 3, size[1], radius=3)
        _set(p, placed(c, (hi[0], hi[1], lo[2]), -X, Z, -Y), look="ขาว")
    elif p.name.startswith("ไฟท้ายรวม"):
        frame = placed(plate(rounded(size[1], size[2], 8), size[0] * 0.55), (lo[0], lo[1], lo[2]), Y, Z, X)
        lens = lambda a, b: placed(plate(rounded((b - a) * size[1] - 6, size[2] - 12, 4), 9),  # noqa: E731
                                   (lo[0] + size[0] * 0.55, lo[1] + a * size[1] + 3, lo[2] + 6), Y, Z, X)
        cut = [(0.0, 0.5), (0.5, 0.78), (0.78, 1.0)] if side < 0 else [(0.5, 1.0), (0.22, 0.5), (0.0, 0.22)]
        _set(p, lens(*cut[0]), look="เลนส์แดง")
        word = p.name.split()[-1]
        make(f"ไฟเลี้ยว {word}", p.group, p.step, lens(*cut[1]), look="เลนส์ส้ม")
        make(f"ไฟถอย {word}", p.group, p.step, lens(*cut[2]), look="ขาว")
        make(f"กรอบโคมไฟท้าย {word}", p.group, p.step, frame, look="พลาสติกดำ", size=f"{size[1]:g}×{size[2]:g}")
    else:
        _set(p, placed(sheet(size[2], size[1], 3, [circle(25, 60, 9), circle(25, size[1] - 60, 9)]), (lo[0], hi[1], hi[2]), -Z, X, -Y), look="ดำ")
        make("ป้ายทะเบียน", p.group, p.step, placed(plate(rounded(340, 150, 10), 1.5), (lo[0] + 5, -170, lo[2] + 5), Y, Z, X), look="เงิน", size="340×150")


def _panel(p: Part3D, lo: np.ndarray, hi: np.ndarray) -> None:
    """A wall, a roof or a door leaf of a box: a sandwich panel with rounded edges."""
    k = int(np.argmin(hi - lo))
    a, b = [i for i in range(3) if i != k]
    ways = np.eye(3)
    size = hi - lo
    _set(p, placed(plate(rounded(size[a], size[b], 6), size[k]), lo, ways[a], ways[b], ways[k]), look="ขาว")


def _tray_hardware(make: _Maker, model: AssemblyModel, job, length: float, width: float, step: dict) -> None:
    floor = 179.0
    gate = min(350.0, max(400.0, float(job.body_height) - floor))
    at = [length * f for f in ((0.17, 0.5, 0.83) if length > 2000 else (0.25, 0.75))]
    for side, word in ((-1, "ซ้าย"), (1, "ขวา")):
        y = side * width / 2
        out = Y * side
        for x in at:
            make(f"บานพับ {word}", "บานพับ", step["weld"], placed(hinge(), (x, y, floor + 4), X * -side, Z, out), look="ชุบซิงค์", size="100×104")
        for k in range(5):
            x = length * (0.07 + 0.215 * k)
            make(f"ตะขอผ้าใบ {word}", "ตะขอผ้าใบ", step["weld"], placed(rope_hook(), (x, y, 118), X * -side, Z, out), look="ชุบซิงค์", size="Ø9")
        for x, end in ((56, "หน้า"), (length - 90, "ท้าย")):
            make(f"กลอนฝาข้าง {word} {end}", "กลอนฝาข้าง / ฝาท้าย", step["sides"], placed(latch(), (x + (62 if side > 0 else 0), y, floor + gate - 262), X * -side, Z, out),
                 look="ชุบซิงค์", size="62×230")
        make(f"แผ่นมุมท้ายใต้พื้น {word}", "แผ่นมุมใต้พื้น", step["weld"],
             placed(plate([(0, 0), (150, 0), (180, 120), (180, 170), (0, 170)] if side < 0 else [(0, 0), (30, -50), (180, -50), (180, 120), (0, 120)], 4),
                    (length - 182, y, -70 if side < 0 else -20), X, Z, out), look="ขาว", size="t4")
    for y in (-0.36 * width, 0.0, 0.36 * width):
        make("บานพับฝาท้าย", "บานพับ", step["weld"], placed(hinge(), (length, y, floor + 4), Y, Z, X), look="ชุบซิงค์", size="100×104")
    # ---- the hoop at the rear, the filler neck on the left
    y, z = width / 2 - 62, float(job.body_height) - 20
    hoop = pipe([(length - 150, -y, floor), (length - 150, -y, z - 150), (length - 150, -y + 210, z), (length - 150, y - 210, z),
                 (length - 150, y, z - 150), (length - 150, y, floor)], 60, 90)
    make("โรบาหลัง", "โรบาหลัง", 9, hoop, look="ขาว", size="Ø60")
    for s in (-1, 1):
        make("ฐานโรบาหลัง", "โรบาหลัง", 9, placed(sheet(110, 150, 6, [circle(20, 25, 13), circle(90, 25, 13), circle(20, 125, 13), circle(90, 125, 13)]),
                                                       (length - 225, s * y - 55, floor), Y, Z, X), look="ขาว", size="150×110×6")
    neck = turned([(0, 26), (0, 30), (70, 30), (72, 41), (96, 41), (99, 37), (99, 0), (95, 0), (95, 26), (0, 26)], 28)
    slope = np.array((0.0, -math.cos(math.radians(30)), math.sin(math.radians(30))))
    side_way = np.cross(slope, X)
    make("คอเติมน้ำมัน", "คอเติมน้ำมัน", step["fuel"], placed(neck, np.array((330.0, -width / 2 + 95, 20)), X, side_way, slope), look="พลาสติกดำ", size="Ø60 เอียง 30°")
    make("แผ่นยึดคอเติมน้ำมัน", "คอเติมน้ำมัน", step["fuel"], placed(sheet(190, 150, 3, [circle(95, 75, 66), circle(20, 20, 9), circle(170, 20, 9), circle(20, 130, 9), circle(170, 130, 9)]),
                                                                        (255, -width / 2 + 40, 100), -Z, -Y, X), look="ดำ", size="190×150×3")


def _box_hardware(make: _Maker, model: AssemblyModel, length: float, width: float) -> None:
    doors = [p for p in model.parts if p.name.startswith("ประตูท้าย")]
    walls = [p for p in model.parts if p.name.startswith("ผนังข้าง")]
    roof = next(p for p in model.parts if p.name == "หลังคา")
    lo, hi = walls[0].bounds()
    top, low, x = roof.bounds()[1][2], lo[2], length
    for side, word in ((-1, "ซ้าย"), (1, "ขวา")):
        for at, end in ((0.0, "หน้า"), (length, "ท้าย")):
            sx = 1 if at == 0 else -1
            make(f"ฉากมุมตู้ {word} {end}", "ผนังตู้", walls[0].step, placed(angle(60, 60, 3, top - low), (at - sx * 2, side * (width / 2 + 2), low), X * sx, Y * -side, Z),
                 look="อะลูมิเนียม", size="L60×60×3")
        make(f"ฉากขอบหลังคา {word}", "ผนังตู้", roof.step, placed(angle(60, 60, 3, length), (0, side * (width / 2 + 2), top + 2), Y * -side, -Z, X), look="อะลูมิเนียม",
             size="L60×60×3")
    for p in doors:
        (a, b), side = (p.bounds()[0][1], p.bounds()[1][1]), 1 if p.centre()[1] > 0 else -1
        word = "ขวา" if side > 0 else "ซ้าย"
        edge = b if side > 0 else a
        for k in range(4):
            z = low + (top - low - 60) * (0.08 + 0.27 * k) + 30
            make(f"บานพับประตูท้าย {word}", p.group, p.step, placed(hinge(90), (x, edge - side * 14, z), Z, Y * -side, X), look="ชุบซิงค์", size="90×104")
        _lock_rod(make, p.group, p.step, word, np.array((x, (a + b) / 2 - side * 0.28 * (b - a), low + 6)), top - low - 48, X, Y * side)


def _lock_rod(make: _Maker, group: str, step: int, word: str, foot: np.ndarray, height: float, out: np.ndarray, along: np.ndarray, pitch: tuple = (0.05, 0.42, 0.72, 0.95)) -> None:
    """A door locked like a container: an upright rod in its guides, a cam at both ends, the handle and its keeper. `out`: away
    from the door, `along`: the way the handle lies."""
    axis = foot + out * 24
    m = lambda t, p, a=along, b=out, c=Z: placed(t, p, a, b, c)  # noqa: E731
    make(f"ก้านล็อกประตู {word}", group, step, m(rod(34, height, 22), axis), look="ชุบซิงค์", size=f"Ø34 L={height:g}")
    for f in pitch[1:-1]:
        strap = formed([(-49, 1.5), (-20, 1.5), (-20, 43), (20, 43), (20, 1.5), (49, 1.5)], 3, 40, radius=7)
        make(f"ขารับก้านล็อก {word}", group, step, m(strap, foot + Z * (height * f - 20)), look="ชุบซิงค์", size="98×47×40")
    for f in (pitch[0], pitch[-1]):
        strap = formed([(-49, 1.5), (-22, 1.5), (-22, 45), (22, 45), (22, 1.5), (49, 1.5)], 3, 220, radius=9,
                       holes={0: [circle(12, 40, 9), circle(12, 180, 9)], 4: [circle(15, 40, 9), circle(15, 180, 9)]})
        make(f"ปลอกครอบหัวก้านล็อก {word}", group, step, m(strap, foot + Z * min(max(height * f - 110, 10), height - 232)), look="ชุบซิงค์", size="220×98×47")
    z = height * 0.24
    grip = formed([(0, 2), (60, 2), (110, 16), (250, 16), (330, 4)], 6, 30, radius=12)
    make(f"มือจับก้านล็อก {word}", group, step, m(grip, axis + out * 10 + along * 6 + Z * (z - 15)), look="ชุบซิงค์", size="340×30×6")
    keep = np.concatenate([m(plate(rounded(47, 127, 6), 4), foot + along * 150 + Z * (z - 64), along, Z, out), m(formed([(0, 0), (0, 20), (26, 20)], 5, 47, radius=6),
                                                                                                           foot + along * 150 + Z * (z - 34) + out * 4, Z, out, along)])
    make(f"ตัวล็อกมือจับ {word}", group, step, keep, look="ชุบซิงค์", size="47×127")


# --------------------------------------------------------------------------- the box trailer
def build_trailer(job) -> AssemblyModel:
    """หางลากพื้นเรียบตู้ทึบ: 0 is the front of the box on the ground, +X the rear. Length, width and height of the box are the
    job's; what is not (sections, the drawbar, the axles, eight door leaves) is as in the drawing of RRS."""
    from . import z3_model as z3

    length, width, height = float(job.body_length), float(job.body_width), float(job.body_height)
    model = AssemblyModel(f"หางลากพื้นเรียบตู้ทึบ {width / 1000:.2f} × {length / 1000:.2f} × {height / 1000:.2f} ม.", source="auto")
    model.steps = z3.trailer_sequence()
    make = _Maker(model, "t")
    half, floor, top = width / 2, 705.0, 705.0 + height
    SIDES = ((-1, "ซ้าย"), (1, "ขวา"))

    def beam(name, group, step, b, h, a, c, t=3.0, look="ดำ", up=Z, holes=None):
        """A square tube from the point a to the point c (its middle line), b wide and h high."""
        a, c = np.array(a, dtype=float), np.array(c, dtype=float)
        way = (c - a) / np.linalg.norm(c - a)
        across = np.cross(np.asarray(up, dtype=float), way)
        across /= np.linalg.norm(across)
        high = np.cross(way, across)
        long = float(np.linalg.norm(c - a))
        make(name, group, step, placed(tube(b, h, t, long, holes), a - across * b / 2 - high * h / 2, across, high, way), look=look, size=f"□{b:g}×{h:g} L={long:,.0f}")

    main, cross, long_, bar, run, deck = "คานแม่", "คานขวาง", "คานตามยาว / รองพื้น", "คันลาก", "ชุดล้อ + บังโคลน", "พื้นตู้"
    rail = half - 63
    axle = (0.398 * length, 0.563 * length)
    for side, word in SIDES:
        y = side * rail
        beam(f"คานข้างแชสซี {word}", main, 4, 50, 100, (0, y, 598), (length, y, 598), holes={1: [circle(50, 200 + 600 * k, 14) for k in range(int((length - 300) // 600) + 1)]})
        for a, b, end in ((18, axle[0] - 710, "ช่วงหน้า"), (axle[1] + 280, length - 90, "ช่วงหลัง")):
            lip = formed([(27, 1.5), (1.5, 1.5), (1.5, 118.5), (27, 118.5)], 3, b - a, holes={1: [circle(60, 100 + 300 * k, 24) for k in range(max(1, int((b - a - 150) // 300) + 1))]})
            make(f"คานแม่{end} {word}", main, 4, placed(lip, (a, y + side * 44, 425), Y * -side, Z, X), look="ดำ", size=f"C120×27×3 L={b - a:,.0f}")
        beam(f"คานขอบพื้นข้าง {word}", long_, 6, 38, 75, (0, side * (half - 19), 660), (length, side * (half - 19), 660))
        beam(f"คานตามยาวรองพื้น {word}", long_, 6, 50, 100, (0, side * 428, 648), (length, side * 428, 648))
    beam("คานกลางตามยาว", long_, 6, 38, 75, (30, 0, 660), (length - 38, 0, 660))
    beam("คานขอบพื้นหน้า", cross, 5, 38, 75, (19, -half, 660), (19, half, 660))
    beam("คานขอบพื้นท้าย", cross, 5, 38, 75, (length - 19, -half, 660), (length - 19, half, 660))
    n = max(2, round((length - 900) / 600))
    for k in range(n + 1):
        x = 450 + (length - 900) * k / n
        beam("คานขวางรับพื้น", cross, 5, 50, 50, (x, -half + 23, 673), (x, half - 23, 673))
    for x, name in ((25, "คานขวางหน้าแชสซี"), (axle[0] - 590, "คานขวางกลาง"), (axle[1] + 590, "คานขวางกลาง"), (length - 43, "คานขวางท้าย")):
        beam(name, cross, 5, 50, 100, (x, -rail + 25, 598), (x, rail - 25, 598))
    # ---- the drawbar
    nose = -1556.0
    for side, word in SIDES:
        beam(f"แขนคันลาก {word}", bar, 7, 50, 100, (nose + 60, side * 62, 498), (720, side * (rail - 8), 498), t=4)
        beam(f"ค้ำแขนคันลาก {word}", bar, 7, 50, 50, (-296, side * 50, 523), (-296, side * 480, 523))
    beam("ท่อกลางคันลาก", bar, 7, 100, 50, (nose + 20, 0, 523), (670, 0, 523), t=4)
    for x, y, name in ((-980, 250, "ตัวหน้า"), (8, rail - 30, "ตัวกลาง"), (642, rail - 30, "ตัวหลัง")):
        beam(f"คานขวางคันลาก {name}", bar, 7, 50, 100, (x, -y, 498), (x, y, 498))
    tongue = [(0, 95), (215, 150), (215, -150), (0, -95)][::-1]
    for z, name in ((441, "แผ่นประกบใต้หัวคันลาก"), (549, "แผ่นประกบบนหัวคันลาก")):
        make(name, bar, 7, placed(plate(tongue, 7), (nose, 0, z)), look="ดำ", size="t7 300×215")
    head = [placed(turned([(0, 0), (0, 44), (10, 47), (48, 47), (62, 38), (66, 0)], 28), (nose - 120, 0, 556)),
            placed(tube(76, 60, 5, 330), (nose - 95, 38, 558), -Y, Z, X), pipe([(nose + 40, 0, 622), (nose - 20, 0, 668), (nose - 150, 0, 690), (nose - 190, 0, 676)], 16, 30, 12)]
    make("หัวลาก (คอปเปอร์) Ø50", bar, 7, *head, look="ชุบซิงค์", size="ชิ้นซื้อ", note="รูปทั่วไป – ใช้รุ่นที่ RRS กำหนดให้ตรงกับลูกบอลชุดลาก Ford")
    jack = [placed(rod(48, 560, 20), (nose + 330, 130, 190)), placed(rod(60, 300, 20), (nose + 330, 130, 470)), pipe([(nose + 330, 130, 772), (nose + 330, 130, 800), (nose + 330, 210, 800), (nose + 330, 210, 850)], 14, 12, 12)]
    make("ขาตั้งล้อหน้า", bar, 7, *jack, look="ชุบซิงค์", size="ชิ้นซื้อ")
    ty, rm = a3.wheel_meshes(nose + 330, 175, 105, 1, 105, 32, 62, nuts=4)
    make("ล้อขาตั้ง – ยาง", bar, 7, np.array(ty), look="ยาง", cull=False)
    make("ล้อขาตั้ง – กระทะ", bar, 7, np.array(rm), look="เงิน", cull=False)
    # ---- axles, springs, wheels, mudguards
    for x in axle:
        make("เพลา", run, 8, placed(tube(60, 60, 5, 2 * half + 60), (x - 30, -half - 30, 296), X, Z, Y), look="ดำ", size=f"□60×60 L={2 * half + 60:,.0f}")
        for side, word in SIDES:
            leaves = []
            for k, reach in enumerate((330, 270, 200, 130)):
                n_ = 10
                line = [(u, 60.0 * (u / 330) ** 2 - 7.0 * k) for u in (reach * (2 * i / n_ - 1) for i in range(n_ + 1))]
                leaves.append(placed(formed(line, 6.4, 60, radius=200), (x, side * (rail - 5) - 30, 372), X, Z, Y))
            make(f"แหนบ {word}", run, 8, *leaves, look="ดำ", size="4 แผ่น 60×6", note="รูปทั่วไป – ช่วงล่างจริงให้ RRS ยืนยัน")
            for dx in (-330, 330):
                hanger = [placed(plate(rounded(70, 175, 14), 6), (x + dx - 35, side * (rail - 5) + s * 36 - 3, 373), X, Z, -Y) for s in (-1, 1)]
                make(f"หูแหนบ {word}", run, 8, *hanger, placed(rod(16, 90, 16), (x + dx, side * (rail - 5) - 45, 438), X, -Z, Y), look="ดำ", size="t6")
            tyre, rim = a3.wheel_meshes(x, side * (half + 160), 326, side, 325, 100, 190.5, ground=1.0, nuts=6)
            make(f"ล้อ – ยาง {word}", run, 8, np.array(tyre), look="ยาง", size="Ø650×200", cull=False)
            make(f"ล้อ – กระทะเหล็ก {word}", run, 8, np.array(rim), look="เงิน", size="15 นิ้ว", cull=False)
            make(f"ดุมล้อ {word}", run, 8, placed(rod(120, 60, 28), (x, side * (half + 28) - 30, 326), X, -Z, Y), look="ชุบซิงค์", size="Ø120")
    middle = sum(axle) / 2
    r = (axle[1] - axle[0]) / 2
    for side, word in SIDES:
        guard = formed([(-r - 470, -230), (-r - 300, 0), (r + 300, 0), (r + 470, -230)], 3, 251)
        y = side * (half + 42)
        make(f"บังโคลนรถลาก {word}", run, 8, placed(guard, (middle, y if side > 0 else y - 251, 677), X, Z, Y), look="ดำ", size="t3 กว้าง 251")
    # ---- the floor
    pieces = max(2, round(length / 1200))
    for k in range(pieces):
        a, b = 30 + (length - 60) * k / pieces, 30 + (length - 60) * (k + 1) / pieces
        wells = [window(s, (b - a) / 2, 62, 112, 8) for s in (110, 2 * half - 118 - 110)] if k % 2 == 0 else []
        fix = [circle(u, v, 7) for u in (330, 841, 1350) if u < 2 * half - 300 for v in (60, b - a - 60)]
        make("แผ่นพื้นตีนไก่", deck, 9, placed(sheet(2 * half - 118, b - a, 3.2, wells + fix), (a, -half + 59, floor - 3.2), Y, Z, X), look="แผ่นตีนไก่", size=f"t3 {2 * half - 118:,.0f}×{b - a:,.0f}")
        if wells:
            for s in (-half + 59 + 110, half - 59 - 110):
                make("ถาดห่วงผูกรัดในพื้น", deck, 9, placed(lashing_ring(), ((a + b) / 2, s, floor), Y, Z, X), look="ชุบซิงค์", size="60×110")
    for side, word in SIDES:
        for a, b, end in ((0, length / 2, "ช่วงหน้า"), (length / 2, length, "ช่วงหลัง")):
            edge = formed([(1.5, 60), (1.5, 1.5), (83, 1.5), (83, 100)], 3, b - a, holes={2: [circle(50, 120 + 400 * i, 9) for i in range(max(1, int((b - a - 200) // 400) + 1))]})
            make(f"ขอบพื้นข้าง {end} {word}", deck, 9, placed(edge, (a, side * (half - 85), 627), Y * side, Z, X), look="ดำ", size=f"t3 85×102 L={b - a:,.0f}")
    if height > 300:
        _trailer_box(make, beam, length, half, floor, top, SIDES)
    # ---- lamps, plate, camera
    lamps = 18
    skirt = sheet(225, 2 * half + 6, 3, [window(112, 160, 60, 250, 10), window(112, 2 * half - 154, 60, 250, 10), window(112, half + 3, 120, 360, 14)])
    make("ปิดท้าย", "ไฟ + ป้าย", lamps, placed(skirt, (length + 2, half + 3, 700), -Z, X, -Y), look="ขาว", size="t3 225")
    for side, word in SIDES:
        for u, name, look in ((0, "ไฟท้าย / เบรก", "เลนส์แดง"), (1, "ไฟเลี้ยว", "เลนส์ส้ม"), (2, "ไฟถอย", "ขาว")):
            y = side * (half - 60 - 78 * u) - (74 if side > 0 else 0)
            make(f"{name} {word}", "ไฟ + ป้าย", lamps, placed(plate(rounded(74, 54, 8), 14), (length + 5, y, 561), Y, Z, X), look=look, size="74×54")
        for u, name, look in ((0, "ไฟหรี่ขอบบนสีแดง", "เลนส์แดง"), (1, "ไฟหรี่ขอบบนสีเหลือง", "เลนส์ส้ม")):
            make(f"{name} {word}", "ไฟ + ป้าย", lamps, placed(turned([(0, 0), (0, 33), (12, 33), (18, 26), (21, 0)], 28), (length + 6, side * (half - 150 - 120 * u), top - 110), Y, Z, X),
                 look=look, size="Ø66")
    make("ป้ายทะเบียน", "ไฟ + ป้าย", lamps, placed(plate(rounded(340, 150, 10), 2), (length + 6, -170, 513), Y, Z, X), look="เงิน", size="340×150")
    make("กล้องมองหลัง Ford", "อุปกรณ์ของ Ford", lamps, placed(plate(rounded(70, 46, 8), 30), (length + 6, -35, top - 132), Y, Z, X),
         placed(turned([(0, 0), (0, 14), (9, 14), (9, 9), (6, 0)], 24), (length + 36, 0, top - 109), Y, Z, X), look="พลาสติกดำ")
    for number, s in enumerate(model.steps, 1):
        s.no_parts = not model.parts_of_step(number)
        if s.title.startswith(("ตั้งโครงตู้", "หลังคา")):
            s.without = "ประตูข้าง"
        elif s.title.startswith("แขวนประตูข้าง"):
            s.brings = "ประตูข้าง"
    model.note = ("โมเดลตัวอย่างสร้างจากขนาดในงานตามแบบหางลากของ RRS (หน้าตัดเหล็ก คันลาก ประตู 8 บาน) – ช่วงล่าง หัวลาก ขาตั้ง เป็นรูปทั่วไป ไม่ใช่แบบผลิต"
                  " · นำเข้า STEP ของหางเพื่อใช้แบบจริง")
    return model


def _trailer_box(make: _Maker, beam, length: float, half: float, floor: float, top: float, sides: tuple) -> None:
    from .sequences import DOORS, HINGES, RODS

    frame, roof, walls = "โครงตู้", "หลังคา", "ประตูหน้า / ท้าย"
    for side, word in sides:
        for x, end in ((50, "หน้า"), (length - 50, "ท้าย")):
            beam(f"เสามุมตู้ {word} {end}", frame, 11, 50, 100, (x, side * (half - 25), floor - 7), (x, side * (half - 25), top - 100), look="ขาว", up=-X)
            sx = 1 if end == "หน้า" else -1
            make(f"ฉากหุ้มเสามุม {word} {end}", frame, 11, placed(angle(101, 101, 3, top - floor - 50), ((0 if sx > 0 else length) - sx * 4, side * (half + 4), floor), X * sx, Y * -side, Z),
                 look="ขาว", size="L101×101×3")
        beam(f"รางหลังคา {word}", roof, 12, 50, 100, (0, side * (half - 25), top - 50), (length, side * (half - 25), top - 50), look="ขาว")
        make(f"กันน้ำบนหลังคา {word}", roof, 12, placed(angle(30, 25, 2, length), (0, side * (half + 20), top + 1), Y * -side, Z, X), look="ขาว", size="L30×25×2")
    for x, end in ((25, "หน้า"), (length - 25, "ท้าย")):
        beam(f"คานบน{end}ตู้", frame, 11, 50, 100, (x, -half + 50, top - 50), (x, half - 50, top - 50), look="ขาว")
        beam(f"คานล่าง{end}ตู้", frame, 11, 100, 50, (x + (25 if end == "หน้า" else -25), -half + 50, floor + 20), (x + (25 if end == "หน้า" else -25), half - 50, floor + 20), look="ขาว")
        # ---- front and rear wall: posts, rails, two skins
        way = -1 if end == "หน้า" else 1
        inner = 10 if end == "หน้า" else length - 10
        for y in (-292, 292):
            beam(f"โครงผนังตั้ง {end}", walls, 16, 19, 19, (inner, y, floor + 45), (inner, y, top - 100), t=1.6, look="ขาว", up=Y)
        for f in (0.25, 0.5, 0.75):
            z = floor + 45 + (top - floor - 145) * f
            beam(f"โครงผนังนอน {end}", walls, 16, 19, 38, (inner, -half + 41, z), (inner, half - 41, z), t=1.6, look="ขาว")
        for k in range(2):
            h = (top - floor) / 2
            make(f"แผ่นผนัง{end}", walls, 16, placed(plate(rounded(2 * half - 4, h - 1, 3), 1.5), ((0 if way < 0 else length) + way * (1 if way > 0 else 2.5), -half + 2, floor + k * h), Y, Z, X),
                 look="ขาว", size=f"t1.5 {2 * half - 4:,.0f}×{h:,.0f}")
    n = max(2, round(length / 1135))
    for k in range(n):
        a, b = length * k / n, length * (k + 1) / n
        make("แผ่นหลังคา", roof, 12, placed(plate(rounded(2 * half + 4, b - a - 1, 3), 1.5), (a, half + 2, top + 0.5), -Y, X, Z), look="ขาว", size=f"t1.5 {2 * half + 4:,.0f}×{b - a:,.0f}")
        if k:
            beam("โครงหลังคา ขวาง", roof, 12, 38, 19, (a, -half + 50, top - 20), (a, half - 50, top - 20), t=1.6, look="ขาว")
    for y in (-302, 302):
        beam("โครงหลังคา ตามยาว", roof, 12, 19, 19, (50, y, top - 10), (length - 50, y, top - 10), t=1.6, look="ขาว")
    make("ฝาครอบท้ายบน", roof, 12, placed(formed([(0, 54), (0, 1.5), (149, 1.5), (149, 20)], 3, 2 * half + 8), (length - 45, half + 4, top + 5), X, -Z, -Y), look="ขาว", size="t3 150×54")
    # ---- four leaves a side; the outer ones hang on the corner posts
    leaf_w, z0, z1 = (length - 210) / 4, floor + 14, top - 122
    for side, word in sides:
        out, face = Y * side, side * (half + 2)
        for k in range(4):
            a = 105 + k * leaf_w + 2
            w = leaf_w - 4
            inside = face - side * 10.5
            note = f"ประตูข้าง{word} บานที่ {k + 1}"
            before = len(make.model.parts)
            for z in (z0 + 19, z1 - 19):
                beam("โครงบานประตู", DOORS, 10, 19, 38, (a, inside, z), (a + w, inside, z), t=1.6, look="ขาว")
            for x in (a + 19, a + w - 19):
                beam("โครงบานประตู", DOORS, 10, 19, 38, (x, inside, z0 + 38), (x, inside, z1 - 38), t=1.6, look="ขาว", up=X)
            for f in (0.26, 0.5, 0.74):
                beam("โครงบานประตู", DOORS, 10, 19, 19, (a + w * f, inside, z0 + 38), (a + w * f, inside, z1 - 38), t=1.6, look="ขาว", up=X)
            for f in (0.18, 0.34, 0.5, 0.66, 0.82):
                z = z0 + (z1 - z0) * f
                beam("โครงบานประตู", DOORS, 10, 19, 19, (a + 38, inside, z), (a + w - 38, inside, z), t=1.6, look="ขาว")
            skin = plate(rounded(w, z1 - z0, 4), 1.2)
            make("แผ่นผิวประตู", DOORS, 13, placed(skin, (a if side < 0 else a + w, face, z0), X * -side, Z, out), look="ขาว", size=f"t1.2 {w:,.0f}×{z1 - z0:,.0f}")
            if k in (0, 3):
                edge, back = (a, 1) if k == 0 else (a + w, -1)
                for i in range(5):
                    z = floor + 190 + (top - floor - 480) * i / 4
                    strap = [placed(plate([(0, 0), (230, 0), (262, 25), (262, 65), (230, 90), (0, 90)] if back * side < 0 else [(0, 0), (0, 90), (-230, 90), (-262, 65), (-262, 25), (-230, 0)], 6),
                                    (edge - back * 8, face + side * 2, z - 45), X * -side, Z, out)]
                    strap.append(placed(rod(26, 92, 20), (edge - back * 14, face + side * 16, z - 46)))
                    make("บานพับประตู – แผ่นยึดบาน", HINGES, 14, *strap, look="ชุบซิงค์", size="298×90×6")
                    ear = [placed(plate(rounded(66, 44, 10), 6), (edge - (47 if back > 0 else 19), face - side * 8 - (44 if side < 0 else 0), z + dz)) for dz in (-54, 48)]
                    make("บานพับประตู – หูยึดเสา", HINGES, 14, *ear, look="ชุบซิงค์", size="66×44×6")
            for f in (0.36, 0.82):
                _lock_rod(make, RODS, 14, "", np.array((a + w * f, face + side * 1.4, floor - 5)), top - floor - 100, out, -X, (0.06, 0.42, 0.74, 0.94))
            for p in make.model.parts[before:]:
                p.note = f"{note} · {p.note}".strip(" ·")
                p.name = p.name.strip()
    # ---- the tool box on the drawbar
    face = half - 68
    box = formed([(0, 0), (293, 0), (293, 150), (0, 270)][::-1], 2.5, 2 * face, closed=True, radius=6)
    ends = [placed(plate([(1, 1), (292, 1), (292, 149), (1, 269)], 2.5), (-3, s * face - (2.5 if s > 0 else 0), 552), -X, Z, Y) for s in (-1, 1)]
    make("กล่องเก็บของหน้าตู้ – ตัวกล่อง", "กล่องเก็บของหน้าตู้", 17, placed(box, (-3, -face, 552), -X, Z, Y), *ends, look="อะลูมิเนียม", size=f"{2 * face:,.0f}×293×270")
    lid = formed([(-4, 262), (0, 274), (296, 153), (299, 138)], 2.5, 2 * face - 40)
    make("กล่องเก็บของหน้าตู้ – ฝา", "กล่องเก็บของหน้าตู้", 17, placed(lid, (-3, -face + 20, 555), -X, Z, Y), look="แผ่นตีนไก่", size=f"{2 * face - 40:,.0f}×320")
    for y in (-0.55 * face, 0.55 * face):
        make("กุญแจฝากล่อง", "กล่องเก็บของหน้าตู้", 17, placed(plate(rounded(90, 60, 12), 5), (-298, y + 45, 600), -Y, Z, -X),
             look="ชุบซิงค์", size="90×60")
