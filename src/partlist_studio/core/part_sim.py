"""โมเดล 3D ชั่วคราว – a 3D model of a part, worked out until its real drawing is imported (mobile app).

Sources, the first that gives something:

1. drawing  its own flat pattern (DWG), bent along its bend lines. Without bend lines the model is exactly the drawing;
            with them the directions of the bends are worked out (the drawing does not tell up or down)
2. mirror   the drawing of the other side (ซ้าย <-> ขวา), mirrored
3. sibling  the drawing of the same part in another size or for another brand; another length is made by moving the ends
            apart where no hole is cut - holes and flanges keep their size
4. guess    a shape built from the name and the sizes in it (part_shapes)

`analyse` only decides (fast: the scanner asks for many labels a second), `Model.to_json` builds the bodies. Everything
that is not from the drawing of the very part is told in Thai: `basis` (what it is from) and `assumed`.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import part_shapes
from .part_picture import LIKE, compare, read_name
from .part_shapes import Ask, Built
from .solid import Mesh, best_angles, fold, plate, thinned

log = logging.getLogger(__name__)

DRAWING, MIRROR, SIBLING, GUESS = "drawing", "mirror", "sibling", "guess"
REAL_TITLE = "จากแบบ DWG จริง"
TITLE = "ชั่วคราว · รอยืนยันจากแบบจริง"
SHAPES_VERSION = "1"  # changes when the shapes are drawn another way: the phones fetch the models again


@dataclass
class Model:
    code: str
    name: str
    kind: str
    flat: object = None  # FlatPattern of the drawing it is from
    longer: float = 0.0  # mm the drawing of the sibling is made longer
    spec: str = ""
    material: str = ""
    thickness: float = 0.0
    basis: str = ""
    assumed: list[str] = field(default_factory=list)

    @property
    def confirmed(self) -> bool:
        return self.kind == DRAWING and not self.flat.bend_lines

    @property
    def title(self) -> str:
        return REAL_TITLE if self.confirmed else TITLE

    @property
    def version(self) -> str:
        f = self.flat
        seen = (SHAPES_VERSION, self.kind, self.name, self.spec, self.material, self.thickness, self.longer,
                (f.code, f.saved, f.revision, f.thickness, f.size, len(f.bend_lines), [len(x) for x in f.outline]) if f else "")
        return hashlib.sha1(repr(seen).encode()).hexdigest()[:10]

    def flag(self) -> dict:
        """What lists and scan results carry of it."""
        return {"has": True, "kind": self.kind, "confirmed": self.confirmed, "title": self.title, "version": self.version}

    def bodies(self) -> tuple[Built, list[str], str]:
        """(bodies on the floor, assumptions, basis)."""
        if self.flat is None:
            ask = Ask(self.code, self.name, self.spec, self.thickness)
            built = part_shapes.build(ask)
            if built is None or not built.parts:
                raise ValueError("no shape")
            read = list(dict.fromkeys(ask.read))
            basis = f"วิเคราะห์จากชื่อ “{self.name}” – {built.title}" + (f" ({', '.join(read)})" if read else "")
            return built, [*self.assumed, *dict.fromkeys(ask.assumed)], basis
        built, notes = _bent(self.flat, self.longer, self.thickness)
        if self.kind == MIRROR:
            built.parts = [(m.mirrored("x"), f) for m, f in built.parts]
        built.parts = part_shapes.on_floor(built.parts)
        built.material = self.material or self.flat.material
        return built, [*self.assumed, *notes], self.basis

    def to_json(self) -> dict:
        built, assumed, basis = self.bodies()
        parts = []
        for mesh, finish in _by_finish(built.parts):
            v, i = mesh.packed()
            parts.append({"finish": finish, "v": v, "i": i})
        boxes = [m.bbox() for m, _f in built.parts]
        size = [max(b[1][k] for b in boxes) - min(b[0][k] for b in boxes) for k in range(3)]
        return {"code": self.code, "name": self.name, "kind": self.kind, "confirmed": self.confirmed, "title": self.title,
                "basis": basis, "from": self.flat.code if self.flat and self.kind != DRAWING else "", "assumed": assumed,
                "dims": {"l": round(size[0], 1), "w": round(size[1], 1), "h": round(size[2], 1), "t": round(built.t, 2)},
                "material": self.material or built.material, "version": self.version, "parts": parts,
                "tris": sum(len(p["i"]) for p in parts) // 3}


def _by_finish(parts: list[tuple[Mesh, str]]) -> list[tuple[Mesh, str]]:
    groups: dict[str, list[Mesh]] = {}
    for mesh, finish in parts:
        groups.setdefault(finish, []).append(mesh)
    return [(ms[0].joined(*ms[1:]) if len(ms) > 1 else ms[0], finish) for finish, ms in groups.items()]


def analyse(code: str, name: str, *, flat=None, flats: Iterable = (), spec: str = "", material: str = "",
            thickness: float = 0.0) -> Model | None:
    """flat: the drawing of the code itself; flats: the drawings with the same part number. None: nothing honest to show."""
    code, name = (code or "").strip(), (name or "").strip()
    base = {"spec": spec or "", "material": material or "", "thickness": float(thickness or 0)}
    if flat is not None and flat.outline:
        model = Model(code, name or flat.name, DRAWING, flat, **base)
        drawing = " ".join(x for x in (flat.drawing_no, f"Rev.{flat.revision}" if flat.revision else "") if x)
        model.basis = "รูปคลี่จากแบบ DWG" + (f" {drawing}" if drawing else "")
        if flat.bend_lines:
            model.basis += f" พับตามเส้นพับ {len(flat.bend_lines)} เส้น"
            model.assumed.append("ขนาดและรูมาจากแบบจริง แต่แบบไม่ได้บอกทิศและองศาพับ – สมมติพับฉาก 90°")
        return model
    said = read_name(name)
    best: tuple | None = None
    for other in flats:
        if not other.outline or not name or compare(said, read_name(other.name or name)) < LIKE:
            continue
        there = read_name(other.name or "")
        longer = _longer(name, code, other)
        if longer is None:
            continue
        mirror = bool(said.side and there.side and said.side != there.side)
        rank = (abs(longer) > 0.5, mirror, there.brand != said.brand, abs(longer), other.code)
        if best is None or rank < best[0]:
            best = (rank, other, longer, mirror)
    if best is not None:
        _rank, other, longer, mirror = best
        model = Model(code, name, MIRROR if mirror else SIBLING, other, longer, **base)
        model.basis = f"จากแบบ DWG ของ {other.code} {other.name}".strip() + (" กลับด้านซ้าย–ขวา" if mirror else "")
        if abs(longer) > 0.5:
            model.assumed.append(f"{'ยืด' if longer > 0 else 'ย่อ'}ความยาวจากแบบเดิม {abs(longer):g} มม. ให้ตรงขนาดในชื่อ")
        elif not mirror:
            model.assumed.append("ใช้แบบของชิ้นเลขเดียวกัน (คนละรุ่นหรือคนละยี่ห้อ) – ตำแหน่งรูอาจต่างจากของจริง")
        if other.bend_lines:
            model.assumed.append("ทิศและองศาพับสมมติเป็นพับฉาก 90°")
        return model
    if name and part_shapes.find_shape(name) is not None:
        return Model(code, name, GUESS, **base)
    return None


def _sizes(name: str, code: str) -> list[float]:
    """The sizes in mm a name tells (cm, or m below 10), biggest first."""
    out = {n * unit if unit else n * 1000 if n < 10 else n * 10 for n, unit in Ask(code, name)._numbers()}
    return sorted((x for x in out if 250 <= x <= 3200), reverse=True)


def _longer(name: str, code: str, other) -> float | None:
    """How much longer than the drawing of `other` this part is, None when that cannot be told or made."""
    mine, theirs = _sizes(name, code), _sizes(other.name, other.code)
    if not mine or not theirs or mine[0] == theirs[0]:
        return 0.0 if mine == theirs or not mine else None
    delta = mine[0] - theirs[0]
    if abs(max(other.size) - theirs[0]) > 0.35 * theirs[0] or abs(delta) > 0.6 * theirs[0]:
        return None  # the size in the name is not the length of the drawing
    return delta if _gap(other, delta) is not None else None


def _gap(flat, delta: float) -> tuple[int, float] | None:
    """(axis, place) across the long side of the flat where it can be made longer or shorter without touching a hole
    or a corner: the free place nearest to the middle."""
    w, h = flat.size
    axis = 0 if w >= h else 1
    length = (w, h)[axis]
    need = max(0.0, -delta) + 4
    taken = sorted([(min(p[axis] for p in lp), max(p[axis] for p in lp)) for lp in flat.outline[1:]]
                   + [(p[axis], p[axis]) for p in flat.outline[0]] + [(p[axis], p[axis]) for ln in flat.bend_lines for p in ln])
    best, reach = None, 0.0
    for a, b in [*taken, (length, length)]:
        if a - reach >= need:
            place = min(max(length / 2, reach + 2), a - need + 2)
            if best is None or abs(place - length / 2) < abs(best - length / 2):
                best = place
        reach = max(reach, b)
    return None if best is None else (axis, best)


def _stretched(flat, delta: float):
    found = _gap(flat, delta) if abs(delta) > 0.5 else None
    if found is None:
        return flat.outline, flat.bend_lines
    axis, place = found

    def move(points):
        return [tuple(v + (delta if k == axis and p[axis] > place else 0) for k, v in enumerate(p)) for p in points]

    return [move(lp) for lp in flat.outline], [move(ln) for ln in flat.bend_lines]


def _bent(flat, longer: float, thickness: float) -> tuple[Built, list[str]]:
    outline, bends = _stretched(flat, longer)
    t = flat.thickness or thickness or 3.0
    notes: list[str] = [] if flat.thickness or thickness else ["แบบไม่ได้บอกความหนา – ใช้ 3 มม."]
    points = sum(len(lp) for lp in outline)
    loops = thinned(outline, 0.05 if points < 800 else 0.15)
    mesh = None
    if bends:
        angles = best_angles(loops, bends, t)
        mesh = fold(loops, bends, t, angles, notes=notes)
    if mesh is None or not mesh.f:
        mesh = plate(loops, t)
    x, y, _z = mesh.size()
    if y > x:
        mesh = mesh.turned("z", 90)
    return Built([(mesh, finish_of(flat.material))], t=t), notes


def finish_of(material: str) -> str:
    text = (material or "").upper()
    if re.search(r"SUS|สแตน|STAINLESS|\b(201|304|316)\b", text):
        return "stainless"
    if re.search(r"\bAL|อลู|\bA?5052\b", text):
        return "alu"
    return "zinc" if re.search(r"ZINC|SECC|SGCC|\bGI\b|ชุบ|ซิ้งค์", text) else "mill"
