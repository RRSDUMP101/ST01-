"""อะไรอยู่ในภาพเสมือนจริง: the scene of a part with its bolts, of one fastening point, or of what the 3D view shows.

`core.studio` is the camera; here is decided what stands before it, from where it is looked at, and what is written beside
it. A part is shown with the bolts that hold it pulled out of their holes; a fastening point as an exploded close-up: the
bolt, a piece sawn out of each sheet it holds, the washer and the nut, in the order they are put together.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from . import fitting, fixings, shop_names, studio, surface
from .assembly3d import AssemblyModel, Part3D

NOTE = "ภาพจำลองจากแบบ CAD – ไม่ใช่รูปถ่าย"
TO_CONFIRM = "น็อต โบลต์ สกรู เป็นข้อเสนอจากรูในแบบ – รอยืนยัน"
SMALL = (680, 364)  # the picture in the detail card
LARGE = (1500, 940)


@dataclass
class Mark:
    """Something written in the picture: the number of a line of the list, or the name of a thing."""

    text: str
    at: tuple  # the point it belongs to
    hole: tuple | None = None  # … and the place that thing goes to: a thin line is drawn between the two
    ring: float = 0.0  # a ring round it, so many mm


@dataclass
class Card:
    """One entry of the list beside the picture. `what`: 'place' = where the part itself goes, 'point' = a kind of fastening
    point, 'note' = words only."""

    what: str
    no: int = 0
    words: str = ""
    ids: tuple = ()  # the part, or the points of this kind: the first is the one that is shown from close by
    call: str = ""  # what the workshop calls it


@dataclass
class Map:
    """The whole product, small, with the place marked in it."""

    rgb: np.ndarray
    spots: list  # (x, y) of every place like it
    ring: tuple  # (x, y, radius) round the one in the picture


@dataclass
class Scene:
    title: str = ""
    solids: list = field(default_factory=list)
    yaw: float = 0.0
    pitch: float = 20.0
    frame: tuple | None = None
    floor: bool = True
    marks: list = field(default_factory=list)
    cards: list | None = field(default_factory=list)  # None: the list stays as it is (the zoomed picture of one of its cards)
    waiting: bool = False  # something in it has not been confirmed yet
    lamps: int = 56
    fill: float = 0.80  # how much of the picture the parts (or the frame) take
    words: str = ""  # of a place: where it is
    hidden: list = field(default_factory=list)  # names of what was taken away to see it
    map: Map | None = None
    through: list = field(default_factory=list)  # what cannot be seen from anywhere: drawn over the picture, see-through
    ready: list = field(default_factory=list, repr=False)  # [studio.Shapes] once a picture was taken: the next one, from another side, is quicker

    @property
    def lines(self) -> list[tuple]:
        """The list in words: (number, what is written, the point it stands for or None)."""
        return [(c.no, c.words, c.ids[0] if c.ids else None) for c in self.cards or [] if c.what != "place"]


def take(scene: Scene, width: int, height: int, progress=None) -> studio.Shot:
    lamps = scene.lamps if width > SMALL[0] else min(scene.lamps, 48)
    if not scene.ready:
        scene.ready.append(studio.Shapes(scene.solids))
    return studio.shoot(scene.solids, scene.yaw, scene.pitch, width, height, lamps, margin=scene.fill, on_floor=scene.floor, progress=progress,
                        frame=scene.frame, plain=width < SMALL[0], shapes=scene.ready[0])


def line_text(fix: dict, count: int = 1) -> str:
    """One line of the list beside the picture: what, where, how tight."""
    more = [f"ยึด {fix['what']}"]
    torque = fixings.torque_text(fix)
    if fix.get("grade") and fix["kind"] in ("โบลต์", fixings.SUNK):
        more.append(f"เกรด {fix['grade']}" + (f" ขัน {torque}" if torque else ""))
    more.append(f"รู {fix['holes']}")
    more.append(fixings.CONFIRMED if fix["confirmed"] else fixings.WAITING)
    return f"{fixings.text_of(fix)}" + (f"  × {count} จุด" if count > 1 else "") + "\n" + " · ".join(more)


# --------------------------------------------------------------------------- a part and what holds it
def of_part(model: AssemblyModel, part: Part3D) -> Scene:
    if part.fix:
        return of_point(model, part)
    shapes = fitting.Shapes()
    real = part.detailed()
    tri = shapes.tri(real)
    if not len(tri):
        raise ValueError(studio.NOTHING)
    found = fixings.lines(model, part=part)
    scene = Scene(part.name, [studio.Solid(tri, surface.material_name(part, paint=model.paint))])
    if part.step > 0:
        scene.cards.append(Card("place", words=f"ตำแหน่งติดตั้ง – {part.name}", ids=(part.id,), call=shop_names.call_of(part)))
    lo, hi = tri.reshape(-1, 3).min(axis=0), tri.reshape(-1, 3).max(axis=0)
    heads = np.zeros(3)
    few = sum(len(points) for _fix, points in found) <= 16
    for no, (fix, points) in enumerate(found, 1):
        scene.cards.append(Card("point", no, line_text(fix, len(points)), tuple(p.id for p in points), shop_names.call_of(points[0])))
        scene.waiting |= not fix["confirmed"]
        for p in points:
            bolt, nut = fixings.pieces(p, few)
            way = np.array(p.fix["axis"]) * p.fix["side"]
            heads += way
            out = way * (p.fix["length"] * 0.95 + 6.0)
            back = way * -(p.fix["length"] * 0.45 + 6.0)
            scene.solids += [studio.Solid(bolt + out, "ชุบซิงค์")] + ([studio.Solid(nut + back, "ชุบซิงค์")] if len(nut) else [])
            seat = np.array(p.fix["at"]) + way * p.fix["grip"] / 2
            scene.marks.append(Mark(str(no), tuple((bolt + out).reshape(-1, 3).mean(axis=0) + way * p.fix["length"] * 0.4), tuple(seat)))
    scene.yaw, scene.pitch = _best_side(model, lo, hi, heads)
    return scene


def _best_side(model: AssemblyModel, lo: np.ndarray, hi: np.ndarray, heads: np.ndarray) -> tuple[float, float]:
    """Looked at from the broad side of the part, where the heads of its bolts are; else from outside the vehicle."""
    size = hi - lo
    k = int(np.argmin(size))
    real = [p for p in model.parts if p.step > 0 and not p.fix]
    a, b = (np.array(v) for v in model.bounds(real or None))
    out = ((lo + hi) / 2 - (a + b) / 2)
    if size[k] > 0.6 * np.sort(size)[1]:  # a bar, a block: no broad side
        k = int(np.argmax(np.abs(heads))) if np.abs(heads).max() > 0.5 else 1
    sign = np.sign(heads[k]) if abs(heads[k]) > 0.5 else (np.sign(out[k]) or 1.0)
    if k == 2:
        return -48.0 if out[1] < 0 else 48.0, 36.0
    if k == 1:
        return 62.0 * sign, 18.0
    turn = 30.0 if out[1] >= 0 else -30.0
    return (turn if sign > 0 else 180.0 - turn), 18.0


# --------------------------------------------------------------------------- one fastening point
def of_point(model: AssemblyModel, point: Part3D) -> Scene:
    """The bolt, a sawn-out piece of each sheet, the washer and the nut, pulled apart along the bolt. Upright bolts stand
    upright, all others lie as they do on the vehicle."""
    fix, shapes = point.fix, fitting.Shapes()
    way, at = np.array(fix["axis"]) * fix["side"], np.array(fix["at"])
    up = np.array((0.0, 0.0, 1.0))
    if abs(way[2]) > 0.75:
        z = way * np.sign(way[2])
        x = np.cross((0.0, 1.0, 0.0), z)
        x /= np.linalg.norm(x)
        turn = np.stack([x, np.cross(z, x), z])
        ahead, side = 2, float(np.sign(way[2]))
    else:
        z = up - (up @ way) * way
        z /= np.linalg.norm(z)
        turn = np.stack([way, np.cross(z, way), z])
        ahead, side = 0, 1.0
    local = lambda t: (t - at) @ turn.T  # noqa: E731
    along = np.eye(3)[ahead] * side  # the way of the head in the picture
    d = float(fix["size"].lstrip("MØ"))
    bolt, nut = (local(t) if len(t) else t for t in fixings.pieces(point, True))
    wide = max(np.ptp(t.reshape(-1, 3), axis=0)[[i for i in range(3) if i != ahead]].max() for t in (bolt, nut) if len(t))
    hole = max((float(v) for v in re.findall(r"[Ø×]([\d.]+)", fix["holes"])), default=d)
    half = max(wide * 0.6 + 4.0, 2.2 * d, hole * 0.5 + 5.0)
    gap = max(0.55 * d + 5.0, 0.16 * fix["length"])
    # ---- the sheets, from the head on: each sawn out round the hole
    sheets = []
    reach = fix["grip"] / 2 + min(0.7 * gap, 6.0)
    for q in (model.part(i) for i in fix["holds"]):
        if q is None:
            continue
        real = q.detailed()
        t = local(shapes.tri(real))
        lo, hi = np.full(3, -half), np.full(3, half)
        lo[ahead], hi[ahead] = -reach, reach
        lo, hi = lo * _uneven(ahead), hi * _uneven(ahead)
        t, face = studio.saw(t, lo, hi)
        if len(t):
            place = float((t.reshape(-1, 3) @ along).mean())
            sheets.append((place, q, t, face))
    sheets.sort(key=lambda s: -s[0])
    like = next((points for _f, points in fixings.lines(model, step=fix["step"]) if point in points), [point])
    scene = Scene(fixings.text_of(fix), floor=False, waiting=not fix["confirmed"], lamps=90,
                  cards=[Card("point", 0, line_text(fix, len(like)), (point.id, *(p.id for p in like if p is not point)), shop_names.call_of(point))])
    if fix["warn"]:
        scene.cards.append(Card("note", 0, "⚠ " + fix["warn"]))
    shift = gap * (len(sheets) - 1) / 2
    where = []
    for _place, q, t, face in sheets:
        move = along * shift
        scene.solids += [studio.Solid(t + move, surface.material_name(q, paint=model.paint)), studio.Solid(face + move, "รอยตัด")]
        corner = np.where(np.arange(3) == ahead, 0.0, 1.0) * half * np.array((0.0, -0.55, 0.9) if ahead == 0 else (0.75, -0.75, 0.0))
        mid = along * ((t.reshape(-1, 3) @ along).max() + (t.reshape(-1, 3) @ along).min()) / 2
        where.append(Mark(fixings.plain_name(q.name), tuple(corner + mid + move)))
        shift -= gap
    first = gap * max(len(sheets) - 1, 0) / 2
    out = along * (first + gap + (fix["length"] if fix["kind"] != "รีเวต" else fix["length"] * 0.8))
    scene.solids.append(studio.Solid(bolt + out, "ชุบซิงค์"))
    head = along * ((bolt.reshape(-1, 3) @ along).max() - 0.2 * d) + out
    scene.marks.append(Mark(f"{fix['kind']} {fix['size']}×{fix['length']}" + ("" if fix["kind"] != "โบลต์" else " + แหวนหนา Ø50×5" if fixings.by_ford(fix) else " + แหวน"), tuple(head), tuple(along * (fix["grip"] / 2 + first))))
    scene.marks += where
    if len(nut):
        back = along * -(first + 1.7 * gap)
        scene.solids.append(studio.Solid(nut + back, "ชุบซิงค์"))
        scene.marks.append(Mark(f"แหวน + น็อตล็อก {fix['size']}", tuple(along * ((nut.reshape(-1, 3) @ along).min() + 0.3 * d) + back),
                                tuple(along * -(fix["grip"] / 2 + first))))
    scene.yaw, scene.pitch = (-54.0, 20.0) if ahead == 0 else (-50.0, 24.0 if side > 0 else -18.0)
    return scene


def _uneven(ahead: int) -> np.ndarray:
    """The sawn-out piece is a little wider than high, so that no two edges of it fall together in the picture."""
    return np.array((1.0, 1.15, 0.92)) if ahead == 0 else np.array((1.15, 0.95, 1.0))


# --------------------------------------------------------------------------- what the 3D view shows
def cards_of_step(model: AssemblyModel, step: int, shown: set[str]) -> list[Card]:
    """The list beside the picture of a step: the bolts to be put in there and the parts that are fitted, as far as they are
    in the picture. Beside a picture of the whole body: how many there are, and where to find them."""
    found = [(fix, [p for p in points if p.id in shown]) for fix, points in fixings.lines(model, step=step or None)]
    found = [(fix, points) for fix, points in found if points]
    if step:
        cards = [Card("point", 0, line_text(fix, len(points)), tuple(p.id for p in points), shop_names.call_of(points[0])) for fix, points in found]
        same: dict[tuple, list[Part3D]] = {}
        for p in model.parts_of_step(step):
            if p.id in shown and not p.fix:
                same.setdefault((fixings.plain_name(p.name), p.size), []).append(p)
        return cards + [Card("place", 0, name + (f"  × {len(ps)} ชิ้น" if len(ps) > 1 else "") + (f"\n{size}" if size else ""), tuple(p.id for p in ps), shop_names.call_of(ps[0]))
                        for (name, size), ps in same.items()]
    count = sum(len(points) for _fix, points in found)
    return [Card("note", 0, f"ทั้งคันมีจุดยึด {count:,} จุด {len(found):,} รายการ – เปิดขั้นประกอบแล้วถ่ายภาพของขั้นนั้นเพื่อดูภาพซูมของแต่ละจุด "
                 "หรือกด “ตารางน็อต โบลต์…”")] if found else []


def of_view(parts: list[tuple[Part3D, np.ndarray]], yaw: float, pitch: float, title: str = "", paint: str = "") -> Scene:
    """The parts that are seen now, each with how far it is pulled off its place, from where the 3D view looks at them."""
    shapes = fitting.Shapes()
    solids = []
    for p, off in parts:
        if p.fix:  # the nut comes from the other side
            bolt, nut = fixings.pieces(p)
            solids += [studio.Solid(t + o, "ชุบซิงค์") for t, o in ((bolt, off), (nut, off * -0.6)) if len(t)]
            continue
        tri = shapes.tri(p.detailed())
        if len(tri):
            solids.append(studio.Solid(tri + off, surface.material_name(p, paint=paint)))
    scene = Scene(title, solids, yaw, pitch, floor=pitch > 2.0, waiting=any(p.fix and not p.fix["confirmed"] for p, _off in parts))
    if sum(len(s.tri) for s in solids) > 60_000:
        scene.lamps = 40
    return scene
