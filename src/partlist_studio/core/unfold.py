"""รูปคลี่จากแบบ 3 มิติ: the flat sheet that a folded part of a CAD model is made from.

A mesh knows nothing of sheet and bends. They are found again: the thickness is how far it is through the steel almost
everywhere; what has that much steel under it is skin, the rest are cut edges. One of the two skins, moved to the middle of the
steel (the K factor), is laid down triangle by triangle: each one against an edge of one that lies already. What closes round
itself (a tube), swells both ways (a pressed part) or is no sheet at all is refused, with the reason in words. Whether the
result is right is weighed: twice its area and its cut edges must make the surface of the part.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

import numpy as np

from .. import native
from . import surface

THIN, THICK = 0.4, 26.0  # mm: what counts as sheet
MOST = 25000  # triangles: a part with more is no plain sheet
K = 0.44  # where in the thickness the length stays as it is, from the inside of the bend: usual for steel folded round R = t


ROUND = "ชิ้นนี้พับปิดรอบตัวเอง (ท่อ / กล่องเหล็กรูปพรรณ) – ไม่ได้ทำจากแผ่นคลี่"


class NotSheet(ValueError):
    """Why there is no flat pattern, in words for the technician."""


@dataclass
class Bend:
    a: tuple[float, float]  # its middle line in the flat sheet, from … to
    b: tuple[float, float]
    angle: float  # degrees it is folded by
    radius: float  # mm, inside; 0 = drawn with a sharp corner
    up: bool  # towards whoever looks at the pattern


@dataclass
class Flat:
    outline: list = field(default_factory=list)  # [outer, hole …] of (x, y) in mm, from the lower left corner
    bends: list = field(default_factory=list)
    thickness: float = 0.0
    source: str = ""  # where it comes from, in words
    warn: str = ""
    k: float = 0.0  # 0: it was drawn, not worked out

    @property
    def size(self) -> tuple[float, float]:
        p = np.array(self.outline[0])
        return tuple(float(v) for v in np.ptp(p, axis=0))

    @property
    def area(self) -> float:
        """mm², without the holes."""
        return abs(_area(self.outline[0])) - sum(abs(_area(h)) for h in self.outline[1:])

    @property
    def cut(self) -> float:
        """mm the laser goes."""
        return sum(_length(loop) for loop in self.outline)

    def holes(self) -> list[tuple[str, int]]:
        """('Ø14', 4), ('14×20', 2) …: what the holes are and how many, the round ones first."""
        count: dict[str, int] = {}
        for loop in self.outline[1:]:
            count[hole_name(loop)] = count.get(hole_name(loop), 0) + 1
        return sorted(count.items(), key=lambda c: (not c[0].startswith("Ø"), -c[1], c[0]))


def from_library(pattern) -> Flat:
    """The flat pattern of the 2D drawing (laser.FlatPattern), which goes before one that is worked out."""
    low = np.array(pattern.outline[0], dtype=float).min(axis=0)
    move = lambda p: (float(p[0] - low[0]), float(p[1] - low[1]))  # noqa: E731
    bends = [Bend(move(line[0]), move(line[-1]), 0.0, 0.0, True) for line in pattern.bend_lines if len(line) > 1]
    return Flat([[move(p) for p in loop] for loop in pattern.outline], bends, pattern.thickness,
                f"แบบ 2 มิติ {pattern.drawing_no or pattern.code}" + (f" Rev.{pattern.revision}" if pattern.revision else ""))


def to_dxf(flat: Flat, path: str, name: str = "") -> None:
    """For the laser or the drawing office, in mm: outline and holes on CUT, bend lines on BEND, what it is on TEXT."""
    import ezdxf
    from ezdxf import units

    doc = ezdxf.new("R2010", setup=True)
    doc.units = units.MM
    for layer, colour, line in (("CUT", 7, "CONTINUOUS"), ("BEND", 3, "DASHED"), ("TEXT", 8, "CONTINUOUS")):
        doc.layers.add(layer, color=colour, linetype=line)
    space = doc.modelspace()
    for loop in flat.outline:
        r = hole_circle(loop) if loop is not flat.outline[0] else None
        if r:
            space.add_circle(r[0], r[1], dxfattribs={"layer": "CUT"})
        else:
            space.add_lwpolyline(loop, close=True, dxfattribs={"layer": "CUT"})
    for b in flat.bends:
        space.add_line(b.a, b.b, dxfattribs={"layer": "BEND"})
    high = max(min(flat.size) * 0.05, 4.0)
    for n, text in enumerate([f"{name}  t={flat.thickness:g}  {flat.size[0]:.1f} x {flat.size[1]:.1f} mm".strip(), *([f"K={flat.k:g}"] if flat.k else [])]):
        space.add_text(text, height=high, dxfattribs={"layer": "TEXT"}).set_placement((0, -(n + 2) * high * 1.4))
    doc.saveas(path)


def _area(loop) -> float:
    p = np.asarray(loop, dtype=float)
    q = np.roll(p, -1, axis=0)
    return float((p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]).sum()) / 2


def _length(loop) -> float:
    p = np.asarray(loop, dtype=float)
    return float(np.linalg.norm(p - np.roll(p, -1, axis=0), axis=1).sum())


def hole_circle(loop) -> tuple[tuple[float, float], float] | None:
    """(the middle, the radius) of a round hole."""
    p = np.asarray(loop, dtype=float)
    if len(p) < 8:
        return None
    c = _middle(p)
    r = np.linalg.norm(p - c, axis=1)
    return ((float(c[0]), float(c[1])), float(r.max())) if np.ptp(r) < 0.06 * r.mean() + 0.05 else None  # the corners lie on the circle


def hole_name(loop) -> str:
    """'Ø14' of a round hole, else how long and wide it is: '14×20'."""
    p = np.asarray(loop, dtype=float)
    area = abs(_area(p))
    if (circle := hole_circle(loop)) is not None:
        return f"Ø{_mm(2 * circle[1])}"
    side = p - np.roll(p, 1, axis=0)
    way = side[int(np.argmax(np.linalg.norm(side, axis=1)))]
    way = way / max(np.linalg.norm(way), 1e-9)
    a, b = np.ptp(p @ way), np.ptp(p @ np.array((-way[1], way[0])))
    if area <= 0:
        return "?"
    return f"{_mm(min(a, b))}×{_mm(max(a, b))}"


def _middle(p: np.ndarray) -> np.ndarray:
    """The middle of the area of a loop."""
    q = np.roll(p, -1, axis=0)
    cross = p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]
    total = cross.sum()
    return p.mean(axis=0) if abs(total) < 1e-9 else ((p + q) * cross[:, None]).sum(axis=0) / (3 * total)


def _mm(v: float) -> str:
    return f"{round(v * 2) / 2:g}" if v >= 5 else f"{v:.1f}".rstrip("0").rstrip(".")


# --------------------------------------------------------------------------- the skins of the sheet
def _through(tri: np.ndarray, at: np.ndarray, way: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """From points along their directions: (how far to the next triangle, its number; inf, -1 where there is none)."""
    if native.LIB:
        return native.through(tri, at, way)
    e1, e2, p0 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0], tri[:, 0]
    far, which = np.full(len(at), np.inf), np.full(len(at), -1)
    step = max(1, 3_000_000 // max(len(tri), 1))
    for i in range(0, len(at), step):
        o, d = at[i:i + step, None, :], way[i:i + step, None, :]
        h = np.cross(d, e2[None])
        det = (h * e1[None]).sum(axis=2)
        with np.errstate(divide="ignore", invalid="ignore"):
            s = o - p0[None]
            u = (s * h).sum(axis=2) / det
            q = np.cross(s, e1[None])
            v = (d * q).sum(axis=2) / det
            t = (e2[None] * q).sum(axis=2) / det
            good = (np.abs(det) > 1e-9) & (u > -1e-4) & (v > -1e-4) & (u + v < 1.0001) & (t > 0.05)
        t = np.where(good, t, np.inf)
        k = t.argmin(axis=1)
        rows = np.arange(len(k))
        far[i:i + step] = t[rows, k]
        which[i:i + step] = np.where(np.isfinite(t[rows, k]), k, -1)
    return far, which


def _skins(tri: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """(the thickness, which triangles have the other side of the sheet under them, their normals pointing out of the steel)."""
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = np.linalg.norm(n, axis=1) / 2
    n = n / np.maximum(2 * area, 1e-12)[:, None]
    middle = tri.mean(axis=1)
    into, hit = _through(tri, middle, -n)
    if np.isinf(into).mean() > 0.5:  # wound the other way, or not at all
        n = -n
        into, hit = _through(tri, middle, -n)
    facing = np.where(hit >= 0, np.abs((n * n[hit]).sum(axis=1)), 0)
    good = np.isfinite(into) & (facing > 0.94)
    if not good.any():
        raise NotSheet("ชิ้นนี้ไม่มีความหนาสม่ำเสมอแบบเหล็กแผ่น")
    # the thickness most of the surface has
    order = np.argsort(into[good])
    d, w = into[good][order], area[good][order]
    best, t = 0.0, 0.0
    total = np.cumsum(w)
    ends = np.searchsorted(d, d * 1.03 + 0.02, side="right") - 1
    share = total[ends] - np.concatenate([[0.0], total])[np.arange(len(d))]
    k = int(np.argmax(share))
    best, t = float(share[k]), float(np.average(d[k:ends[k] + 1], weights=w[k:ends[k] + 1]))
    if not THIN <= t <= THICK or best < 0.55 * area.sum():
        raise NotSheet("ชิ้นนี้ไม่ใช่เหล็กแผ่น (หนาไม่เท่ากันทั้งชิ้น เช่น ชิ้นหล่อ ชิ้นกลึง น็อต ยาง)")
    return t, good & (np.abs(into - t) < 0.14 * t + 0.05), n


# --------------------------------------------------------------------------- laid flat
def unfold(mesh, k: float = K) -> Flat:
    """The flat pattern of a part from its triangles (mm). NotSheet says why there is none."""
    tri = np.asarray(mesh, dtype=float).reshape(-1, 3, 3) if len(mesh) else np.zeros((0, 3, 3))
    if len(tri) > MOST:
        raise NotSheet("ชิ้นนี้ละเอียดเกินกว่าเหล็กแผ่นพับธรรมดา จึงไม่คลี่ให้")
    size = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2 if len(tri) else np.zeros(0)
    tri = tri[size > 1e-7]
    if len(tri) < 4:
        raise NotSheet("ชิ้นนี้ไม่มีรูปทรงในแบบให้คลี่")
    whole = float(size.sum())
    t, skin, normal = _skins(tri)
    size = size[size > 1e-7]
    corner = surface._vertices(tri)
    pairs = _pairs(corner)
    where = np.nonzero(_whole_faces(tri, size, pairs, skin, normal, t))[0]
    pieces = _pieces(len(where), _pairs(corner[where]))
    sheets = sorted((where[p] for p in pieces), key=lambda p: -size[p].sum())
    areas = [float(size[s].sum()) for s in sheets]
    if not sheets or np.linalg.norm((normal[sheets[0]] * size[sheets[0], None]).sum(axis=0)) < 0.04 * areas[0]:
        raise NotSheet(ROUND)  # it looks to all sides alike
    if len(sheets) < 2 or areas[1] < 0.75 * areas[0]:
        raise NotSheet("หาผิวสองด้านของแผ่นไม่พบ – อาจเป็นหลายชิ้นเชื่อมติดกัน หรือผิวในแบบไม่ปิด")
    if sum(areas[2:]) > 0.12 * (areas[0] + areas[1]):
        raise NotSheet("ชิ้นนี้ประกอบจากเหล็กหลายแผ่น จึงไม่มีรูปคลี่แผ่นเดียว")
    problem: NotSheet | None = None
    good: list[Flat] = []
    for sheet in sheets[:2]:
        try:
            flat = _lay(tri[sheet], corner[sheet], normal[sheet], t, k)
        except NotSheet as wrong:
            problem = wrong
            continue
        made = 2 * flat.area + flat.cut * t
        if abs(made - whole) > 0.08 * whole:
            problem = NotSheet("คลี่แล้วพื้นที่ไม่ตรงกับชิ้นในแบบ – น่าจะเป็นชิ้นปั๊มขึ้นรูป หรือหลายชิ้นรวมกัน")
            continue
        good.append(flat)
    if not good:
        raise problem
    if len(good) == 2 and abs(good[0].area - good[1].area) > 0.004 * good[0].area:
        return max(good, key=lambda f: f.area)  # a countersink makes the holes of one side bigger than they are cut
    return max(good, key=lambda f: sum(math.dist(b.a, b.b) * (1 if b.up else -1) for b in f.bends))  # as it lies at the press: bends upwards


def _edges(corner: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Of each side of each triangle: (its two points, the lower number first)."""
    a, b = corner, np.roll(corner, -1, axis=1)
    return np.minimum(a, b).ravel(), np.maximum(a, b).ravel(), np.repeat(np.arange(len(corner)), 3)


def _pairs(corner: np.ndarray) -> np.ndarray:
    """(n, 4): two triangles that share an edge, and which side of each it is."""
    a, b, owner = _edges(corner)
    side = np.tile(np.arange(3), len(corner))
    order = np.lexsort((b, a))
    same = (a[order][1:] == a[order][:-1]) & (b[order][1:] == b[order][:-1])
    i, j = order[:-1][same], order[1:][same]
    return np.stack([owner[i], owner[j], side[i], side[j]], axis=1)


def _whole_faces(tri: np.ndarray, size: np.ndarray, pairs: np.ndarray, skin: np.ndarray, out: np.ndarray, t: float) -> np.ndarray:
    """A face that runs on without a corner is skin as a whole, or a cut edge as a whole: over a hole of the other side there
    is no steel under it, and between two holes the edge of one may be as far from the other as the sheet is thick."""
    i, j, si, _sj = pairs.T
    long = np.linalg.norm(tri[i, si] - tri[i, (si + 1) % 3], axis=1)
    smooth = (out[i] * out[j]).sum(axis=1) > math.cos(math.radians(36))
    is_skin = np.zeros(len(tri), bool)
    side = np.linalg.norm(tri - np.roll(tri, -1, axis=1), axis=2).sum(axis=1)
    inside = np.zeros(len(tri))
    np.add.at(inside, i[smooth], long[smooth]), np.add.at(inside, j[smooth], long[smooth])
    for face in _pieces(len(tri), pairs[smooth]):
        area, round_it = size[face].sum(), max(float((side - inside)[face].sum()), 1e-9)
        wide = 2 * area / round_it  # of a long strip: how wide it is
        is_skin[face] = size[face][skin[face]].sum() > 0.55 * area and wide > 1.25 * t
    return is_skin


def _pieces(count: int, pairs: np.ndarray) -> list[np.ndarray]:
    """The triangles that hang together by these edges."""
    parent = np.arange(count)

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j, _s, _r in pairs.tolist():
        parent[root(i)] = root(j)
    roots = np.array([root(i) for i in range(count)], dtype=np.int64)
    order = np.argsort(roots, kind="stable")
    return np.split(order, np.nonzero(np.diff(roots[order]))[0] + 1) if count else []


def _lay(tri: np.ndarray, corner: np.ndarray, out: np.ndarray, t: float, k: float) -> Flat:
    points, first, number = np.unique(corner, return_index=True, return_inverse=True)
    number = number.reshape(-1, 3)
    place = tri.reshape(-1, 3)[first]
    pairs = _pairs(number)
    crowded = np.zeros(len(number) * 3, np.int64)
    np.add.at(crowded, pairs[:, 0] * 3 + pairs[:, 2], 1), np.add.at(crowded, pairs[:, 1] * 3 + pairs[:, 3], 1)
    if (crowded > 1).sum() > 2:
        raise NotSheet("ผิวของชิ้นนี้แตกแขนง – เป็นหลายแผ่นเชื่อมติดกัน")
    i, j, si = pairs[:, 0], pairs[:, 1], pairs[:, 2]
    a, b = place[number[i, si]], place[number[i, (si + 1) % 3]]
    turn = np.degrees(np.arccos(np.clip((out[i] * out[j]).sum(axis=1), -1, 1)))
    # folded away from whoever looks at this skin (it is the outside of the bend), or towards them
    away = ((tri[j].mean(axis=1) - (a + b) / 2) * out[i]).sum(axis=1) < 0
    # ---- to where the length stays: every face goes so far into the steel
    deep = np.full(len(points), 0.5)
    folds = turn > 1.0
    for v, share in ((np.concatenate([number[i, si][folds & away], number[i, (si + 1) % 3][folds & away]]), 1 - k),
                     (np.concatenate([number[i, si][folds & ~away], number[i, (si + 1) % 3][folds & ~away]]), k)):
        deep[v] = share
    place = place - _inwards(number, out, tri, len(points)) * (deep * t)[:, None]
    mesh = place[number]
    flat, clash = _unroll(mesh, number, pairs, out)
    # ---- the outline: the edges that only one triangle has
    once = crowded.reshape(-1, 3) == 0
    if clash:
        raise NotSheet(clash)
    loops = _loops(flat, number, once)
    if not loops:
        raise NotSheet("หาเส้นรอบรูปของแผ่นไม่ได้")
    loops.sort(key=lambda p: -abs(_area(p)))
    bends = _bends(flat, number, pairs, turn, ~away, out, t, k)
    if any(b.angle > 250 for b in bends):
        raise NotSheet(ROUND)
    # ---- the long side lies along x, the lower left corner is at 0, 0
    outer = loops[0]
    way = _long_side(outer, bends)
    spin = np.array([[way[0], way[1]], [-way[1], way[0]]])
    loops = [p @ spin.T for p in loops]
    low = loops[0].min(axis=0)
    loops = [_plain(p - low) for p in loops]
    for bend in bends:
        bend.a, bend.b = (tuple(float(v) for v in spin @ np.asarray(p) - low) for p in (bend.a, bend.b))
    loops = [loops[0]] + [p for p in loops[1:] if abs(_area(p)) > 0.5]
    said = "ในแบบมุมพับเป็นมุมคม ไม่มีรัศมี – ระยะคลี่จริงต่างได้ราว 1 ความหนาต่อรอยพับ" if any(b.radius <= 0 for b in bends) else ""
    return Flat([[(float(x), float(y)) for x, y in p] for p in loops], bends, round(t * 20) / 20, "คำนวณจากโมเดล 3 มิติ", said, k if bends else 0.0)


def _inwards(number: np.ndarray, out: np.ndarray, tri: np.ndarray, count: int) -> np.ndarray:
    """For each point the way into the steel that takes every face at it 1 mm down: along a bend that is the radius."""
    normals: list[list[np.ndarray]] = [[] for _ in range(count)]
    for f in range(len(number)):
        for v in number[f]:
            if all(abs(float(m @ out[f])) < 0.99995 for m in normals[v]):
                normals[v].append(out[f])
    way = np.empty((count, 3))
    for v, ns in enumerate(normals):
        m = np.array(ns)
        way[v] = m[0] if len(m) == 1 else np.linalg.lstsq(m, np.ones(len(m)), rcond=0.02)[0]
    return way


def _unroll(mesh: np.ndarray, number: np.ndarray, pairs: np.ndarray, out: np.ndarray) -> tuple[np.ndarray, str]:
    """Each triangle laid down against the longest edge it shares with one that lies already: (their corners in the plane,
    what is wrong with it)."""
    beside: list[list[tuple]] = [[] for _ in range(len(mesh))]
    for i, j, si, sj in pairs.tolist():
        long = float(np.linalg.norm(mesh[i, si] - mesh[i, (si + 1) % 3]))
        beside[i].append((j, si, sj, long))
        beside[j].append((i, sj, si, long))
    side = np.linalg.norm(mesh - np.roll(mesh, -1, axis=1), axis=2)
    # the triangles seen from outside the steel: against the clock where they are wound outwards
    wound = (np.cross(mesh[:, 1] - mesh[:, 0], mesh[:, 2] - mesh[:, 0]) * out).sum(axis=1) >= 0
    flat = np.full((len(mesh), 3, 2), np.nan)
    start = int(np.argmax(side.prod(axis=1)))
    flat[start, 0], flat[start, 1] = (0, 0), (side[start, 0], 0)
    flat[start, 2] = _third(flat[start, 0], flat[start, 1], side[start, 2], side[start, 1], wound[start])
    lies = np.zeros(len(mesh), bool)
    lies[start] = True
    queue = [(-long, start, j, si, sj) for j, si, sj, long in beside[start]]
    heapq.heapify(queue)
    while queue:
        _long, i, j, si, sj = heapq.heappop(queue)
        if lies[j]:
            continue
        p, q = flat[i, si], flat[i, (si + 1) % 3]
        if number[i, si] != number[j, sj]:
            p, q = q, p
        flat[j, sj], flat[j, (sj + 1) % 3] = p, q
        flat[j, (sj + 2) % 3] = _third(p, q, side[j, (sj + 2) % 3], side[j, (sj + 1) % 3], wound[j])
        lies[j] = True
        for n, s1, s2, long in beside[j]:
            if not lies[n]:
                heapq.heappush(queue, (-long, j, n, s1, s2))
    # an edge that two triangles share must lie in one place, whichever way round one came to it
    i, j, si, sj = pairs.T
    p, q, r, s = flat[i, si], flat[i, (si + 1) % 3], flat[j, sj], flat[j, (sj + 1) % 3]
    swap = number[i, si] != number[j, sj]
    r, s = np.where(swap[:, None], s, r), np.where(swap[:, None], r, s)
    off = np.maximum(np.linalg.norm(p - r, axis=1), np.linalg.norm(q - s, axis=1))
    reach = float(np.ptp(mesh.reshape(-1, 3), axis=0).max())
    long = np.linalg.norm(p - q, axis=1)
    bad = off > 0.6 + 0.0015 * reach
    if bad.any():
        if off[bad].max() > 0.2 * reach and long[bad].sum() < 4 * reach:
            return flat, ROUND
        return flat, "ผิวของชิ้นนี้โค้งสองทาง (ปั๊มขึ้นรูป) คลี่ให้เรียบไม่ได้"
    return flat, ""


def _third(p, q, from_p: float, from_q: float, left: bool) -> np.ndarray:
    """The corner so far from two others, on the left of the way from the one to the other, or on the right."""
    d = q - p if isinstance(p, np.ndarray) else np.subtract(q, p)
    long = max(float(np.hypot(*d)), 1e-9)
    d = d / long
    x = (from_p ** 2 - from_q ** 2 + long ** 2) / (2 * long)
    y = math.sqrt(max(from_p ** 2 - x * x, 0.0)) * (1 if left else -1)
    return np.asarray(p) + d * x + np.array((-d[1], d[0])) * y


def _loops(flat: np.ndarray, number: np.ndarray, once: np.ndarray) -> list[np.ndarray]:
    """The edges of the sheet, one after the other: closed lines."""
    f, s = np.nonzero(once)
    a, b = number[f, s], number[f, (s + 1) % 3]
    pa, pb = flat[f, s], flat[f, (s + 1) % 3]
    at: dict[int, list[int]] = {}
    for n in range(len(f)):
        at.setdefault(int(a[n]), []).append(n)
        at.setdefault(int(b[n]), []).append(n)
    left, out = set(range(len(f))), []
    while left:
        n = left.pop()
        begin, here, loop = int(a[n]), int(b[n]), [pa[n], pb[n]]
        while here != begin:
            nxt = [m for m in at[here] if m in left]
            if not nxt:
                break
            if len(nxt) > 1:  # two openings touch in one point: straight on
                d = loop[-1] - loop[-2]
                nxt.sort(key=lambda m: -float(d @ ((pb[m] if a[m] == here else pa[m]) - loop[-1])))
            m = nxt[0]
            left.discard(m)
            here, p = (int(b[m]), pb[m]) if a[m] == here else (int(a[m]), pa[m])
            loop.append(p)
        if here == begin and len(loop) > 3:
            out.append(np.array(loop[:-1]))
        elif len(loop) > 6:
            raise NotSheet("เส้นรอบรูปของแผ่นไม่ปิด – ผิวในแบบขาด")
    return out


def _plain(p: np.ndarray) -> np.ndarray:
    """Without the points that lie on a straight line between their neighbours."""
    keep = np.ones(len(p), bool)
    for _ in range(3):
        q = p[keep]
        if len(q) < 5:
            break
        a, b = np.roll(q, 1, axis=0), np.roll(q, -1, axis=0)
        d = b - a
        off = np.abs(d[:, 0] * (q - a)[:, 1] - d[:, 1] * (q - a)[:, 0]) / np.maximum(np.linalg.norm(d, axis=1), 1e-9)
        go = np.nonzero(off < 0.02)[0]
        go = go[np.concatenate([[True], np.diff(go) > 1])] if len(go) else go  # never two beside each other in one round
        if not len(go):
            break
        keep[np.nonzero(keep)[0][go]] = False
    return p[keep]


@dataclass
class _Rim:
    """Where a level face ends at a bend: a straight piece of its edge, in the plane."""

    face: int
    way: np.ndarray
    across: float  # how far from 0, 0 the line is
    begin: float
    end: float
    into: float  # +1: the bend lies on the side of growing `across`


def _bends(flat: np.ndarray, number: np.ndarray, pairs: np.ndarray, turn: np.ndarray, up: np.ndarray, out: np.ndarray, t: float, k: float) -> list[Bend]:
    """A bend is what lies between two level faces: its angle is that between them, its width in the flat sheet tells its
    radius. (The strips a bend is made of are cut up by the holes in it and by whoever thinned out the mesh.)"""
    i, j, si, _sj = pairs.T
    a, b = flat[i, si], flat[i, (si + 1) % 3]
    long = np.linalg.norm(b - a, axis=1)
    area = np.abs(np.cross(np.c_[flat[:, 1] - flat[:, 0], np.zeros(len(flat))], np.c_[flat[:, 2] - flat[:, 0], np.zeros(len(flat))])[:, 2]) / 2
    even = turn < 0.6
    face = np.empty(len(flat), np.int64)
    faces = _pieces(len(flat), pairs[even])
    level = np.zeros(len(faces), bool)
    round_it = np.linalg.norm(flat - np.roll(flat, -1, axis=1), axis=2).sum(axis=1)
    np.subtract.at(round_it, i[even], long[even]), np.subtract.at(round_it, j[even], long[even])
    for n, f in enumerate(faces):
        face[f] = n
        level[n] = 2 * area[f].sum() / max(float(round_it[f].sum()), 1e-9) > max(1.2 * t, 4.0) / 1.15
    normal = np.array([_mean(out[f], area[f]) for f in faces])
    fold = ~even & (long > 0.05)
    lies_i, lies_j = level[face[i]], level[face[j]]
    made: list[Bend] = []
    # ---- two level faces that meet in a sharp edge
    sharp = np.nonzero(fold & lies_i & lies_j & (turn > 2.5))[0]
    for f in {(min(p, q), max(p, q)) for p, q in zip(face[i[sharp]].tolist(), face[j[sharp]].tolist())}:
        some = sharp[(np.minimum(face[i[sharp]], face[j[sharp]]) == f[0]) & (np.maximum(face[i[sharp]], face[j[sharp]]) == f[1])]
        for rim in _rims(f[0], a[some], b[some], None):
            if rim.end - rim.begin > 1.0:
                made.append(_bend(rim, rim.across, float(np.average(turn[some], weights=long[some])), 0.0, _most(up[some], long[some])))
    made = _rolled(made, t)
    # ---- two level faces with a rounded strip between them
    curved = np.nonzero(~level[face])[0]
    if len(curved):
        row = np.full(len(flat), -1)
        row[curved] = np.arange(len(curved))
        inner = pairs[(row[i] >= 0) & (row[j] >= 0)].copy()
        inner[:, 0], inner[:, 1] = row[inner[:, 0]], row[inner[:, 1]]
        strip = np.full(len(flat), -1)
        for n, piece in enumerate(_pieces(len(curved), inner)):
            strip[curved[piece]] = n
        edge = np.nonzero(lies_i != lies_j)[0]
        on, off = np.where(lies_i[edge], i[edge], j[edge]), np.where(lies_i[edge], j[edge], i[edge])
        inside = np.nonzero((row[i] >= 0) | (row[j] >= 0))[0]
        of = np.where(row[i[inside]] >= 0, strip[i[inside]], strip[j[inside]])
        for n in range(strip.max() + 1):
            rims: list[_Rim] = []
            here = strip[off] == n
            for f in np.unique(face[on[here]]).tolist():
                some = here & (face[on] == f)
                rims += [r for r in _rims(f, a[edge[some]], b[edge[some]], flat[off[some]].mean(axis=1)) if r.end - r.begin > 1.0]
            mine = inside[of == n]
            towards = _most(up[mine], long[mine] * turn[mine])
            pairs_of = []
            for p, r in enumerate(rims):
                for q, s in enumerate(rims[:p]):
                    if r.face == s.face:
                        continue
                    same = 1.0 if r.way @ s.way > 0 else -1.0
                    if abs(r.way @ s.way) < math.cos(math.radians(2)):
                        continue
                    middle = r.way * (r.begin + r.end) / 2 + np.array((-r.way[1], r.way[0])) * r.across
                    gap = (np.array((-s.way[1], s.way[0])) @ middle - s.across) * s.into
                    lo, hi = sorted((s.begin * same, s.end * same))
                    angle = math.degrees(math.acos(min(max(float(normal[r.face] @ normal[s.face]), -1.0), 1.0)))
                    if gap > 0.05 and angle > 2.5 and min(hi, r.end) - max(lo, r.begin) > 0.5:
                        pairs_of.append((gap, p, q, angle, same, lo, hi))
            taken: set[int] = set()
            for gap, p, q, angle, _same, lo, hi in sorted(pairs_of):
                if p in taken or q in taken:
                    continue
                taken |= {p, q}
                r = rims[p]
                radius = max(gap / math.radians(angle) - k * t, 0.0)
                made.append(_bend(_Rim(r.face, r.way, r.across, min(r.begin, lo), max(r.end, hi), r.into), r.across + r.into * gap / 2, angle, radius, towards))
    return _joined(made)


def _mean(normals: np.ndarray, weight: np.ndarray) -> np.ndarray:
    v = (normals * weight[:, None]).sum(axis=0)
    return v / max(float(np.linalg.norm(v)), 1e-12)


def _most(yes: np.ndarray, weight: np.ndarray) -> bool:
    return float(weight[yes].sum()) > float(weight[~yes].sum())


def _bend(r: _Rim, across: float, angle: float, radius: float, up: bool) -> Bend:
    side = np.array((-r.way[1], r.way[0]))
    return Bend(tuple(r.way * r.begin + side * across), tuple(r.way * r.end + side * across), angle, radius, up)


def _rims(face: int, a: np.ndarray, b: np.ndarray, beyond: np.ndarray | None) -> list[_Rim]:
    """Some edges as straight lines: those on one line are one, whatever interrupts them. `beyond`: a point of the bend at each."""
    d = b - a
    long = np.linalg.norm(d, axis=1)
    left, out = long > 0.05, []
    while left.any():
        most, on = -1.0, left
        for n in np.argsort(-np.where(left, long, -1))[:8].tolist():  # the line with the most of the edges on it
            if not left[n]:
                break
            way = d[n] / long[n]
            across = np.array((-way[1], way[0]))
            here = left & (np.abs((a - a[n]) @ across) < 0.25) & (np.abs((b - a[n]) @ across) < 0.25)
            if long[here].sum() > most + 1e-6:
                most, on, e, side, at = float(long[here].sum()), here, way, across, float(a[n] @ across)
        left = left & ~on
        ends = np.concatenate([a[on] @ e, b[on] @ e])
        into = 1.0 if beyond is None or float(np.average(beyond[on] @ side - at, weights=long[on])) > 0 else -1.0
        out.append(_Rim(face, e, at, float(ends.min()), float(ends.max()), into))
    return out


def _on_line(p: Bend, q: Bend) -> tuple[float, float, np.ndarray] | None:
    """Two parallel bends: (how far the line of the one is beside that of the other, how much they overlap, their way)."""
    e = np.subtract(p.b, p.a)
    e = e / max(np.linalg.norm(e), 1e-9)
    f = np.subtract(q.b, q.a)
    if abs(float(e @ f)) < math.cos(math.radians(2)) * np.linalg.norm(f):
        return None
    side = np.array((-e[1], e[0]))
    middle = np.add(q.a, q.b) / 2
    (l0, h0), (l1, h1) = (sorted((float(e @ b.a), float(e @ b.b))) for b in (p, q))
    return float(side @ (middle - np.add(p.a, p.b) / 2)), min(h0, h1) - max(l0, l1), e


def _joined(bends: list[Bend]) -> list[Bend]:
    """One bend that a notch or a hole cuts in two is one line for whoever stands at the press."""
    out: list[Bend] = []
    for b in sorted(bends, key=lambda b: -math.dist(b.a, b.b)):
        for c in out:
            got = _on_line(c, b) if c.up == b.up and abs(c.angle - b.angle) < 2 and abs(c.radius - b.radius) < 1 else None
            if got and abs(got[0]) < 0.4:
                ends = sorted((c.a, c.b, b.a, b.b), key=lambda p: float(got[2] @ p))
                c.a, c.b = ends[0], ends[-1]
                break
        else:
            out.append(b)
    return out


def _rolled(bends: list[Bend], t: float) -> list[Bend]:
    """Many small bends side by side, as far apart as they turn: one sheet that is rolled."""
    left, out = sorted(bends, key=lambda b: -math.dist(b.a, b.b)), []
    while left:
        first = left.pop(0)
        row = [(0.0, first)]
        if first.angle < 32:
            beside = [(got[0], b) for b in left if b.up == first.up and b.angle < 32 and (got := _on_line(first, b)) and got[1] > 0]
            for sign in (1, -1):
                for off, b in sorted((x for x in beside if x[0] * sign > 0), key=lambda x: abs(x[0])):
                    near = max(row, key=lambda x: x[0] * sign)
                    gaps = np.diff(sorted(x[0] for x in row))
                    if abs(off - near[0]) < (1.7 * gaps.max() if len(gaps) else 14 * t + 60):
                        row.append((off, b))
        if len(row) < 3:
            out.append(first)
            continue
        row.sort(key=lambda x: x[0])
        for _off, b in row:
            if b is not first:
                left.remove(b)
        angle, wide = sum(b.angle for _o, b in row), row[-1][0] - row[0][0]
        way = np.subtract(first.b, first.a) / math.dist(first.a, first.b)
        move = np.array((-way[1], way[0])) * (row[0][0] + row[-1][0]) / 2
        out.append(Bend(tuple(np.add(first.a, move)), tuple(np.add(first.b, move)), angle, wide / math.radians(angle), first.up))
    return out


def _long_side(outer: np.ndarray, bends: list[Bend]) -> np.ndarray:
    """The way that is to lie level: that of most of the bends and straight sides, turned to the longer size."""
    p = _plain(outer)
    ways = np.concatenate([np.roll(p, -1, axis=0) - p, np.array([np.subtract(b.b, b.a) for b in bends]).reshape(-1, 2) * 1.5])
    long = np.linalg.norm(ways, axis=1)
    ways, long = ways[long > 0.02 * long.max()], long[long > 0.02 * long.max()]
    unit = ways / long[:, None]
    # along a side or square to it is the same frame
    dots = np.abs(unit @ unit.T)
    frame = ((np.maximum(dots, np.sqrt(np.clip(1 - dots ** 2, 0, 1))) > math.cos(math.radians(0.6))) * long[None]).sum(axis=1)
    way = unit[int(np.argmax(frame + 1e-6 * long))]
    alike = np.abs(unit @ way) > math.cos(math.radians(0.6))
    way = (unit * (np.sign(unit @ way) * long)[:, None])[alike].sum(axis=0)
    way = way / np.linalg.norm(way)
    other = np.array((-way[1], way[0]))
    if np.ptp(outer @ other) > np.ptp(outer @ way):
        way = other
    return way if way[0] > 0 or (abs(way[0]) < 1e-9 and way[1] > 0) else -way
