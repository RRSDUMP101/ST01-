"""Bodies of steel parts as closed triangle meshes (mm), in plain Python: the geometry of the temporary 3D models.

    flat pattern + bend lines ─► fold()       a real drawing, bent
    sizes of a section        ─► profile()    channel, L, hat, corrugated gate: a strip pressed along its length
    a panel and its flanges   ─► tray()       posts with a closed head, boxes, covers
    the rest                  ─► plate, tube, sweep, box_tube, box_frame, lathe, bolt, nut, washer, weld
Every mesh is closed (each edge belongs to exactly two triangles) and its faces look outward. A bad drawing never raises
here: what cannot be used is left out (fold tells it through `notes`), an outline with nothing left gives an empty mesh.

How fold works: the flat is triangulated and the triangles are cut along both borders of every bend zone (as wide as the
arc of the neutral layer). Flooding finds the panels and the zones between them; from the biggest panel outward every
point is moved with its panel or round the arc of its zone. Where a bend ends inside the sheet - a flange on a part of
an edge without a relief notch - the sheet is torn at that place, as the press brake would do.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

from ezdxf.math import Vec3
from ezdxf.math.triangulation import earcut  # what mapbox_earcut_2d calls; it gives back the very points it was given

SAME = 0.004  # mm: two points this close are one (drawings are rounded to 0.01 mm)
ON = 0.02  # mm: a point this close to the border of a bend zone lies on it
SAG = 0.05  # mm: how far a chord may lie inside its circle
STEP = 15.0  # degrees of a bend in one flat strip
STRICT = False  # tests: let an error in fold / plate through instead of falling back


# --------------------------------------------------------------------------
# Meshes
# --------------------------------------------------------------------------
def _cos_sin(degrees: float) -> tuple[float, float]:
    quarter = degrees / 90.0
    if quarter == round(quarter):  # exact: a part turned by 90 degrees keeps its round numbers
        return ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[round(quarter) % 4]
    a = math.radians(degrees)
    return math.cos(a), math.sin(a)


@dataclass
class Mesh:
    """A closed triangle mesh: points (mm) and triangles, counter-clockwise seen from outside."""

    v: list = field(default_factory=list)  # [(x, y, z)…]
    f: list = field(default_factory=list)  # [(a, b, c)…]

    @property
    def tris(self) -> int:
        return len(self.f)

    def moved(self, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> Mesh:
        return Mesh([(x + dx, y + dy, z + dz) for x, y, z in self.v], list(self.f))

    def turned(self, axis: str, degrees: float, about=(0.0, 0.0, 0.0)) -> Mesh:
        """Turned round the axis through `about`, right-handed: +90 round z takes x to y, round x takes y to z,
        round y takes z to x."""
        c, s = _cos_sin(degrees)
        ax, ay, az = about
        if axis == "x":
            v = [(x, ay + (y - ay) * c - (z - az) * s, az + (y - ay) * s + (z - az) * c) for x, y, z in self.v]
        elif axis == "y":
            v = [(ax + (x - ax) * c + (z - az) * s, y, az - (x - ax) * s + (z - az) * c) for x, y, z in self.v]
        else:
            v = [(ax + (x - ax) * c - (y - ay) * s, ay + (x - ax) * s + (y - ay) * c, z) for x, y, z in self.v]
        return Mesh(v, list(self.f))

    def mirrored(self, axis: str) -> Mesh:
        """The mirror image: `x` swaps left and right (x becomes -x); the faces keep looking outward."""
        i = "xyz".index(axis)
        return Mesh([tuple(-c if k == i else c for k, c in enumerate(p)) for p in self.v],
                    [(c, b, a) for a, b, c in self.f])

    def aimed(self, p, q) -> Mesh:
        """Its z axis laid along p -> q and its origin put on p: bolts, bushes and stubs in any direction."""
        w = _unit(_sub(q, p)) or (0.0, 0.0, 1.0)
        u, n = _across(w)
        return Mesh([(p[0] + x * u[0] + y * n[0] + z * w[0], p[1] + x * u[1] + y * n[1] + z * w[1],
                      p[2] + x * u[2] + y * n[2] + z * w[2]) for x, y, z in self.v], list(self.f))

    def joined(self, *others) -> Mesh:
        """This mesh and the others in one (they keep their own points: every body stays closed)."""
        v, f = list(self.v), list(self.f)
        for m in others:
            k = len(v)
            v.extend(m.v)
            f.extend((a + k, b + k, c + k) for a, b, c in m.f)
        return Mesh(v, f)

    def bbox(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        if not self.v:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        xs, ys, zs = zip(*self.v)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def size(self) -> tuple[float, float, float]:
        a, b = self.bbox()
        return b[0] - a[0], b[1] - a[1], b[2] - a[2]

    def volume(self) -> float:
        """mm3; positive when the faces look outward."""
        if not self.v:
            return 0.0
        ox, oy, oz = self.v[0]
        v = [(x - ox, y - oy, z - oz) for x, y, z in self.v]
        total = 0.0
        for a, b, c in self.f:
            (ax, ay, az), (bx, by, bz), (cx, cy, cz) = v[a], v[b], v[c]
            total += ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
        return total / 6

    def is_closed(self) -> bool:
        """Every edge belongs to exactly two triangles, which run through it in opposite directions."""
        edges = set()
        for a, b, c in self.f:
            for e in ((a, b), (b, c), (c, a)):
                if e in edges or e[0] == e[1]:
                    return False
                edges.add(e)
        return bool(edges) and all((b, a) in edges for a, b in edges)

    def settled(self) -> Mesh:
        """Centred on x = 0, y = 0 with its lowest point on the floor (z = 0)."""
        a, b = self.bbox()
        return self.moved(-(a[0] + b[0]) / 2, -(a[1] + b[1]) / 2, -a[2])

    def packed(self) -> tuple[list[int], list[int]]:
        """For JSON: the coordinates as integers of 0.1 mm [x, y, z, x…] and the triangles [a, b, c, a…]. Points that
        fall together at this precision become one, triangles that shrink to nothing are left out."""
        ids: dict[tuple, int] = {}
        where = [ids.setdefault((round(x * 10), round(y * 10), round(z * 10)), len(ids)) for x, y, z in self.v]
        f: list[int] = []
        for a, b, c in self.f:
            a, b, c = where[a], where[b], where[c]
            if a != b and b != c and c != a:
                f += (a, b, c)
        return [c for p in ids for c in p], f


def join(meshes) -> Mesh:
    """Several bodies as one mesh."""
    return Mesh().joined(*meshes)


def _sub(p, q):
    return p[0] - q[0], p[1] - q[1], p[2] - q[2]


def _dot(p, q) -> float:
    return p[0] * q[0] + p[1] * q[1] + p[2] * q[2]


def _cross(p, q):
    return p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]


def _unit(p):
    n = math.sqrt(_dot(p, p))
    return (p[0] / n, p[1] / n, p[2] / n) if n > 1e-9 else None


def _across(w):
    """Two unit vectors square to w (and to each other): u level when it can be, w = u x n."""
    if abs(w[0]) < 1e-9 and abs(w[1]) < 1e-9:
        u = (1.0, 0.0, 0.0)
    else:
        u = _unit((-w[1], w[0], 0.0))
    return u, _cross(w, u)


# --------------------------------------------------------------------------
# Flat shapes: a loop is a list of (x, y), a shape is [outer loop, hole, hole…]
# --------------------------------------------------------------------------
def _ring_steps(r: float) -> int:
    """Corners of a circle: a multiple of 4, enough to stay within SAG of the true circle."""
    n = math.pi / math.acos(1 - SAG / r) if r > 2 * SAG else 8
    return 4 * max(3, min(32, math.ceil(n / 4)))


def _arc(cx: float, cy: float, r: float, start: float, end: float) -> list:
    """Points from the angle start to end (degrees), both ends included."""
    n = max(1, math.ceil(abs(end - start) / 360 * _ring_steps(r) - 1e-6))
    out = []
    for i in range(n + 1):
        c, s = _cos_sin(start + (end - start) * i / n)
        out.append((cx + r * c, cy + r * s))
    return out


def rect(w: float, h: float, r: float = 0, cx: float = 0, cy: float = 0) -> list:
    """A rectangle w (along x) by h round its centre, corners rounded with r."""
    x, y = abs(w) / 2, abs(h) / 2
    return polygon([(cx - x, cy - y), (cx + x, cy - y), (cx + x, cy + y), (cx - x, cy + y)], r)


def circle(d: float, cx: float = 0, cy: float = 0) -> list:
    return _arc(cx, cy, abs(d) / 2, 0, 360)[:-1]


def slot(length: float, width: float, cx: float = 0, cy: float = 0, angle: float = 0) -> list:
    """A slot with round ends, `length` over all from tip to tip, turned by `angle` degrees."""
    r = min(abs(width), abs(length)) / 2
    half = abs(length) / 2 - r
    if half < SAME:
        return circle(2 * r, cx, cy)
    return spun(_arc(cx + half, cy, r, -90, 90) + _arc(cx - half, cy, r, 90, 270), angle, cx, cy)


def polygon(points, r=0) -> list:
    """A loop through the points with rounded corners: one radius for all, or a list with one per corner."""
    pts = [(float(p[0]), float(p[1])) for p in points]
    n = len(pts)
    radii = [float(r[i]) if i < len(r) else 0.0 for i in range(n)] if isinstance(r, (list, tuple)) else [float(r)] * n
    out = []
    for i, (q, rad) in enumerate(zip(pts, radii)):
        p, s = pts[i - 1], pts[(i + 1) % n]
        a, b = math.dist(p, q), math.dist(q, s)
        if rad <= SAME or a < SAME or b < SAME:
            out.append(q)
            continue
        ux, uy, vx, vy = (q[0] - p[0]) / a, (q[1] - p[1]) / a, (s[0] - q[0]) / b, (s[1] - q[1]) / b
        turn = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        if abs(turn) < 0.01 or abs(turn) > 3.13:
            out.append(q)
            continue
        # a side is shared by the arcs of its two corners
        cut = min(rad * math.tan(abs(turn) / 2), a if radii[i - 1] <= SAME else a / 2,
                  b if radii[(i + 1) % n] <= SAME else b / 2)
        rad = cut / math.tan(abs(turn) / 2)
        side = 1 if turn > 0 else -1
        cx, cy = q[0] - ux * cut - uy * rad * side, q[1] - uy * cut + ux * rad * side
        start = math.degrees(math.atan2(-ux * side, uy * side))
        out.extend(_arc(cx, cy, rad, start, start + math.degrees(turn)))
    return out


def _each(loops, move):
    """Apply to a loop or to every loop of a shape."""
    if loops and isinstance(loops[0][0], (int, float)):
        return [move(p[0], p[1]) for p in loops]
    return [[move(p[0], p[1]) for p in loop] for loop in loops]


def shifted(loops, dx: float = 0, dy: float = 0) -> list:
    """A loop (or a whole shape) moved."""
    return _each(loops, lambda x, y: (x + dx, y + dy))


def spun(loops, degrees: float, cx: float = 0, cy: float = 0) -> list:
    """A loop (or a whole shape) turned round (cx, cy)."""
    c, s = _cos_sin(degrees)
    return _each(loops, lambda x, y: (cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c))


def flipped(loops, axis: str = "x") -> list:
    """The mirror image of a loop (or a whole shape): `x` turns x into -x."""
    return _each(loops, (lambda x, y: (-x, y)) if axis == "x" else (lambda x, y: (x, -y)))


def loop_area(loop) -> float:
    """Signed area: positive when the loop runs counter-clockwise."""
    s = 0.0
    x0, y0 = loop[-1] if loop else (0, 0)
    for x1, y1 in loop:
        s += x0 * y1 - x1 * y0
        x0, y0 = x1, y1
    return s / 2


def shape_area(loops) -> float:
    """Net area of [outer, hole…]."""
    return abs(loop_area(loops[0])) - sum(abs(loop_area(h)) for h in loops[1:]) if loops else 0.0


def thinned(loops, tol: float = 0.05) -> list:
    """The shape with fewer points: no point left out lies further than tol from the new outline."""
    out = []
    for loop in loops:
        n = len(loop)
        if n < 5:
            out.append(list(loop))
            continue
        far = max(range(n), key=lambda i, a=loop[0]: (loop[i][0] - a[0]) ** 2 + (loop[i][1] - a[1]) ** 2)
        keep, todo = {0, far}, [(0, far), (far, n)]
        while todo:
            i, j = todo.pop()
            (ax, ay), (bx, by) = loop[i], loop[j % n]
            dx, dy = bx - ax, by - ay
            size = math.hypot(dx, dy) or 1.0
            worst, at = tol, -1
            for k in range(i + 1, j):
                d = abs((loop[k][0] - ax) * dy - (loop[k][1] - ay) * dx) / size
                if d > worst:
                    worst, at = d, k
            if at >= 0:
                keep.add(at)
                todo += [(i, at), (at, j)]
        new = [loop[i] for i in sorted(keep)]
        out.append(new if len(new) > 2 else list(loop))
    return out


def _clean(loop) -> list:
    """The good points of a loop: finite numbers, no repeated point, no point on a straight side, no spike without
    width. [] when nothing is left."""
    pts = []
    try:
        for p in loop or ():
            try:
                x, y = float(p[0]), float(p[1])
            except (TypeError, ValueError, IndexError, KeyError):
                continue
            if abs(x) < 1e6 and abs(y) < 1e6:  # false for nan as well
                pts.append((x, y))
    except TypeError:
        return []
    while len(pts) > 2:
        n, apart = len(pts), []
        px, py = pts[-1]
        for qx, qy in pts:  # first the repeated points (many drawings end a loop with its first point again)
            if (qx - px) ** 2 + (qy - py) ** 2 >= SAME * SAME:
                apart.append((qx, qy))
                px, py = qx, qy
        out = []
        px, py = apart[-1] if apart else (0.0, 0.0)
        for i, (qx, qy) in enumerate(apart):
            rx, ry = apart[i + 1 - len(apart)]
            ax, ay, bx, by = qx - px, qy - py, rx - px, ry - py
            size = bx * bx + by * by
            if size >= SAME * SAME and (ax * by - ay * bx) ** 2 >= 1e-6 * size:
                out.append((qx, qy))
                px, py = qx, qy
        if len(out) == n:
            return pts
        pts = out
    return []


# ---- shapes made of others: the union of some loops minus others ----------
def _crossings(segs: list) -> list[list]:
    """Where the segments [(x0, y0, x1, y1)…] meet: for each the points (part of its length, x, y) to split it at."""
    cuts: list[list] = [[] for _ in segs]
    tol = SAME / 2
    order = sorted(range(len(segs)), key=lambda i: min(segs[i][0], segs[i][2]))
    active: list[int] = []

    def touch(i: int, x: float, y: float) -> bool:
        """The point lies on segment i, not at its ends."""
        x0, y0, x1, y1 = segs[i]
        dx, dy = x1 - x0, y1 - y0
        size = math.hypot(dx, dy)
        along = ((x - x0) * dx + (y - y0) * dy) / size
        if tol < along < size - tol and abs((x - x0) * dy - (y - y0) * dx) <= tol * size:
            cuts[i].append((along / size, x, y))
            return True
        return False

    for i in order:
        x0, y0, x1, y1 = segs[i]
        left, low, high = min(x0, x1) - tol, min(y0, y1) - tol, max(y0, y1) + tol
        active = [j for j in active if max(segs[j][0], segs[j][2]) >= left]
        for j in active:
            u0, v0, u1, v1 = segs[j]
            if (v0 < low and v1 < low) or (v0 > high and v1 > high):
                continue
            hit = touch(i, u0, v0) | touch(i, u1, v1) | touch(j, x0, y0) | touch(j, x1, y1)
            if hit:
                continue
            dx, dy, ex, ey = x1 - x0, y1 - y0, u1 - u0, v1 - v0
            den = dx * ey - dy * ex
            if abs(den) < 1e-12:
                continue
            a = ((u0 - x0) * ey - (v0 - y0) * ex) / den
            b = ((u0 - x0) * dy - (v0 - y0) * dx) / den
            if 0 < a < 1 and 0 < b < 1:
                x, y = x0 + a * dx, y0 + a * dy
                if min(a, 1 - a) * math.hypot(dx, dy) > tol:
                    cuts[i].append((a, x, y))
                if min(b, 1 - b) * math.hypot(ex, ey) > tol:
                    cuts[j].append((b, x, y))
        active.append(i)
    return cuts


def pieces(add, cut=()) -> list[list]:
    """The union of the loops `add` minus the loops `cut`, as shapes [outer, hole…], the biggest first. Loops may run
    either way, touch, overlap or cross themselves.

    All sides are split where they meet; they divide the plane into faces. How often each loop goes round a face follows
    from the face next to it, so the answer is the same from every side and the outlines always close."""
    loops = [(lp, True) for lp in map(_clean, add) if lp] + [(lp, False) for lp in map(_clean, cut) if lp]
    segs, owner = [], []
    for k, (loop, _plus) in enumerate(loops):
        for (x0, y0), (x1, y1) in zip(loop[-1:] + loop[:-1], loop):
            segs.append((x0, y0, x1, y1))
            owner.append(k)
    if not segs:
        return []
    # points that coincide become one
    xy: list[tuple[float, float]] = []
    grid: dict[tuple[int, int], int] = {}

    def node(x: float, y: float) -> int:
        gx, gy = round(x / SAME), round(y / SAME)
        for key in ((gx, gy), (gx - 1, gy), (gx + 1, gy), (gx, gy - 1), (gx, gy + 1), (gx - 1, gy - 1),
                    (gx + 1, gy + 1), (gx - 1, gy + 1), (gx + 1, gy - 1)):
            i = grid.get(key)
            if i is not None and abs(xy[i][0] - x) <= SAME and abs(xy[i][1] - y) <= SAME:
                return i
        grid[gx, gy] = len(xy)
        xy.append((x, y))
        return len(xy) - 1

    runs: dict[tuple[int, int], dict[int, int]] = {}  # side (a < b) -> loop -> how often it runs from a to b (- back)
    start = {}  # a point of every loop
    for (x0, y0, x1, y1), k, cuts in zip(segs, owner, _crossings(segs)):
        chain = [node(x0, y0)] + [node(x, y) for _a, x, y in sorted(cuts)] + [node(x1, y1)]
        for a, b in zip(chain, chain[1:]):
            if a != b:
                run = runs.setdefault((a, b) if a < b else (b, a), {})
                run[k] = run.get(k, 0) + (1 if a < b else -1)
    around: dict[int, list[int]] = {}
    for (a, b), run in runs.items():
        for k, count in run.items():
            if count:
                start.setdefault(k, a)
        if any(run.values()):
            around.setdefault(a, []).append(b)
            around.setdefault(b, []).append(a)
    for a, near in around.items():
        if len(near) > 2:  # clockwise
            near.sort(key=lambda b, a=a: -math.atan2(xy[b][1] - xy[a][1], xy[b][0] - xy[a][0]))
    # the face on the left of every side: at its end turn into the next side clockwise
    face: dict[tuple[int, int], int] = {}
    size: list[float] = []
    for p, near in around.items():
        for q in near:
            if (p, q) in face:
                continue
            a, b, total = p, q, 0.0
            while (a, b) not in face:
                face[a, b] = len(size)
                total += xy[a][0] * xy[b][1] - xy[b][0] * xy[a][1]
                ways = around[b]
                a, b = b, ways[ways.index(a) + 1 - len(ways)]
            size.append(total)
    beside: list[list] = [[] for _ in size]  # face -> [(the face beyond a side, that side)…]
    for a, b in face:
        beside[face[a, b]].append((face[b, a], (a, b)))
    # how often every loop goes round a face
    inside: list[dict | None] = [None] * len(size)
    boxes = [(min(c[0] for c in lp), min(c[1] for c in lp), max(c[0] for c in lp), max(c[1] for c in lp))
             for lp, _plus in loops]
    for first in range(len(size)):
        if inside[first] is not None:
            continue
        group, spot = [first], None  # all faces that hang together
        inside[first] = {}
        for i in group:
            for j, side in beside[i]:
                spot = spot or side[0]
                if inside[j] is None:
                    inside[j] = {}
                    group.append(j)
        outer = min(group, key=lambda i: size[i])  # the one that runs clockwise: the plane round them
        mine = set(group)
        own = {k for k, a in start.items() if face[a, around[a][0]] in mine}
        x, y = xy[spot]
        base = {}
        for k, (loop, _plus) in enumerate(loops):
            low_x, low_y, high_x, high_y = boxes[k]
            if k not in own and low_x < x < high_x and low_y < y < high_y:
                turns, (x0, y0) = 0, loop[-1]
                for x1, y1 in loop:
                    if (y0 <= y) != (y1 <= y) and x0 + (y - y0) / (y1 - y0) * (x1 - x0) > x:
                        turns += 1 if y1 > y0 else -1
                    x0, y0 = x1, y1
                if turns:
                    base[k] = turns
        inside[outer] = base
        seen, todo = {outer}, [outer]
        for i in todo:
            for j, (a, b) in beside[i]:
                if j in seen:
                    continue
                seen.add(j)
                todo.append(j)
                now, sign = dict(inside[i]), 1 if a < b else -1  # from the left of a-b to its right
                for k, count in runs[(a, b) if a < b else (b, a)].items():
                    now[k] = now.get(k, 0) - sign * count
                inside[j] = {k: n for k, n in now.items() if n}
    metal = [bool(rounds) and all(loops[k][1] for k in rounds) for rounds in inside]
    edge = {(a, b) for a, b in face if metal[face[a, b]] and not metal[face[b, a]]}  # metal on the left only
    outers, holes = [], []
    while edge:
        a, b = first = next(iter(edge))
        loop = []
        while (a, b) in edge:
            edge.discard((a, b))
            loop.append(xy[a])
            ways = around[b]
            i = ways.index(a)
            for step in range(1, len(ways) + 1):  # several shapes meet in this point: keep to the same metal
                c = ways[i + step - len(ways)]
                if (b, c) in edge or (b, c) == first:
                    break
            a, b = b, c
        points = _clean(loop)
        area = loop_area(points)
        if abs(area) > 0.05:
            (outers if area > 0 else holes).append((abs(area), points))
    outers.sort(key=lambda o: -o[0])
    shapes = [[points] for _area, points in outers]
    for _area, hole in holes:
        mx, my = (hole[0][0] + hole[1][0]) / 2, (hole[0][1] + hole[1][1]) / 2
        for shape in reversed(shapes):  # the smallest one round it
            if _inside(shape[0], mx, my):
                shape.append(hole)
                break
    return shapes


def outline(add, cut=()) -> list:
    """One shape [outer, hole…] from simple ones: the union of the loops `add` minus the loops `cut` (which may run over
    the edge: notches). Only the biggest piece is kept."""
    return (pieces(add, cut) or [[]])[0]


def _inside(loop, x: float, y: float) -> bool:
    inside = False
    x0, y0 = loop[-1]
    for x1, y1 in loop:
        if (y0 <= y) != (y1 <= y) and x0 + (y - y0) / (y1 - y0) * (x1 - x0) > x:
            inside = not inside
        x0, y0 = x1, y1
    return inside


# --------------------------------------------------------------------------
# From a flat shape to triangles
# --------------------------------------------------------------------------
def _fill(xy, loops) -> tuple[list, float]:
    """Triangles (a, b, c), counter-clockwise, of a polygon whose loops [outer, hole…] are lists of point numbers;
    and their area (too much when some overlap)."""
    rings = [[Vec3(xy[i][0], xy[i][1], i) for i in loop] for loop in loops]
    out, total, signed = [], 0.0, 0.0
    for p, q, r in earcut(rings[0], rings[1:]):
        size = (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)
        total += abs(size)
        signed += size
        a, b, c = int(p.z), int(q.z), int(r.z)
        if a != b and b != c and c != a:
            out.append((a, b, c))
    if signed < 0:  # all of them run the same way, those without area (three points on a line) as well
        out = [(a, c, b) for a, b, c in out]
    return out, total / 2


def _numbered(shapes) -> tuple[list, list]:
    """Points of the shapes, each once, and the shapes as loops of point numbers."""
    xy: list[tuple[float, float]] = []
    ids: dict[tuple[float, float], int] = {}
    out = []
    for shape in shapes:
        loops = []
        for loop in shape:
            nums = []
            for p in loop:
                i = ids.get(p)
                if i is None:
                    i = ids[p] = len(xy)
                    xy.append(p)
                nums.append(i)
            loops.append(nums)
        out.append(loops)
    return xy, out


def _flat(loops, say=None) -> tuple[list, list, list]:
    """Any outline as clean shapes and their triangles: (shapes, points, triangles). An outline that crosses itself, or
    whose holes leave the sheet or run into each other, is redrawn first."""
    try:
        clean = [lp for lp in map(_clean, loops or ()) if lp]
    except TypeError:
        clean = []
    if not clean:
        return [], [], []
    marks = []  # (size of the box round it, area, its corners) of every loop
    for lp in clean:
        xs, ys = zip(*lp)
        box = (min(xs), min(ys), max(xs), max(ys))
        marks.append(((box[2] - box[0]) * (box[3] - box[1]), abs(loop_area(lp)), box))
    first = max(range(len(clean)), key=lambda i: (round(marks[i][0], 1), marks[i][1]))
    outer, (_size, whole, frame) = clean[first], marks[first]
    seen, holes = set(), []
    for i, (hole, (_size, area, box)) in enumerate(zip(clean, marks)):
        sign = (len(hole), round(area, 1), round(box[0], 1), round(box[1], 1))
        if i == first or area <= 0.05 or sign in seen:  # a hole drawn twice is one hole
            continue
        if area > 0.97 * whole and all(abs(p - q) < 0.5 for p, q in zip(box, frame)):  # the outline drawn twice
            continue
        seen.add(sign)
        holes.append(hole)
    shape = [lp if (loop_area(lp) > 0) == (i == 0) else lp[::-1] for i, lp in enumerate([outer, *holes])]
    xy, (rings,) = _numbered([shape])
    tris, area = _fill(xy, rings)
    want = shape_area(shape)
    if want > 0.05 and abs(area - want) <= max(0.02, 1e-7 * want):
        return [shape], xy, tris
    shapes = pieces([outer], holes)
    if say and shapes:
        say("เส้นขอบในแบบตัดกันเอง ใช้รูปที่แก้ให้แล้ว")
    xy, rings = _numbered(shapes)
    return shapes, xy, [tri for loops in rings for tri in _fill(xy, loops)[0]]


# --------------------------------------------------------------------------
# The solid between the two faces of a sheet
# --------------------------------------------------------------------------
def _solid(tris, place, glued=None) -> Mesh:
    """The closed mesh of a sheet: triangles (a, b, c, region) become its two faces, every edge without a neighbour gets
    a wall. place(region, point) -> the point on the upper and on the lower face; glued(r, s, a, b): the regions r and s
    hang together along the edge a-b (else the sheet is torn there)."""
    edge: dict[tuple[int, int], int] = {}
    sheet = []
    for tri in tris:
        a, b, c = tri[0], tri[1], tri[2]
        if (a, b) in edge or (b, c) in edge or (c, a) in edge:  # lies on top of another one (bad outline)
            continue
        edge[a, b] = edge[b, c] = edge[c, a] = len(sheet)
        sheet.append(tri)
    walls = []
    for i, (a, b, c, r) in enumerate(sheet):
        for p, q in ((a, b), (b, c), (c, a)):
            j = edge.get((q, p))
            if j is None or (sheet[j][3] != r and not glued(r, sheet[j][3], p, q)):
                walls.append((i, p, q))
    starts: dict[int, int] = {}
    for _i, p, _q in walls:
        starts[p] = starts.get(p, 0) + 1
    if glued:  # a tear of a single edge with both ends in the sheet cannot open: leave it closed
        shut = {(p, q) for _i, p, q in walls if starts[p] == 1 and starts[q] == 1 and (q, p) in edge}
        if shut:
            walls = [w for w in walls if (w[1], w[2]) not in shut]
    # a point where the border passes twice (a tear, two corners that touch) becomes two points, one for each side
    torn = {(p, q) for _i, p, q in walls}
    copies: dict[tuple[int, int], int] = {}  # (triangle, point) -> number, for those points
    v: list[tuple] = []

    def make(region: int, p: int) -> int:
        top, bottom = place(region, p)
        v.append(top)
        v.append(bottom)
        return len(v) - 2

    for i, p, q in walls:
        if starts[p] < 2:
            continue
        fan, j, end = [], i, q
        while True:
            fan.append(j)
            a, b, c, _r = sheet[j]
            end = c if end == b and p == a else a if end == c and p == b else b  # the third corner
            if (end, p) in torn or (p, end) not in edge:
                break
            j = edge[p, end]
        n = make(min(sheet[j][3] for j in fan), p)
        for j in fan:
            copies[j, p] = n
    region: dict[int, int] = {}
    for a, b, c, r in sheet:  # the panels have the lowest numbers: a point on a border belongs to the panel
        for p in (a, b, c):
            if region.get(p, r) >= r:
                region[p] = r
    single = {p: make(r, p) for p, r in region.items() if starts.get(p, 0) < 2}
    f = []
    if copies:
        def num(i: int, p: int) -> int:
            n = single.get(p)
            return n if n is not None else copies[i, p]
        for i, (a, b, c, _r) in enumerate(sheet):
            a, b, c = num(i, a), num(i, b), num(i, c)
            f.append((a, b, c))
            f.append((c + 1, b + 1, a + 1))
        walls = [(num(i, p), num(i, q)) for i, p, q in walls]
    else:
        for a, b, c, _r in sheet:
            a, b, c = single[a], single[b], single[c]
            f.append((a, b, c))
            f.append((c + 1, b + 1, a + 1))
        walls = [(single[p], single[q]) for _i, p, q in walls]
    for p, q in walls:
        f.append((p, p + 1, q + 1))
        f.append((p, q + 1, q))
    return Mesh(v, f)


def _thickness(t) -> float:
    try:
        t = float(t)
    except (TypeError, ValueError):
        return 1.0
    return t if 0.1 <= t <= 1000 else 1.0 if not t > 1000 else 1000.0


def plate(loops, t: float) -> Mesh:
    """A flat sheet or an extruded block: [outer, hole…] from z = 0 to t."""
    t = _thickness(t)
    try:
        _shapes, xy, tris = _flat(loops)
        return _solid([(a, b, c, 0) for a, b, c in tris],
                      lambda _r, p: ((xy[p][0], xy[p][1], t), (xy[p][0], xy[p][1], 0.0)))
    except Exception:  # noqa: BLE001 - a drawing must never stop the page
        if STRICT:
            raise
        return Mesh()


# --------------------------------------------------------------------------
# Folding a flat pattern: the bend lines
# --------------------------------------------------------------------------
@dataclass
class _Line:
    """A bend line, or several drawn on one axis. `across` is positive on the left of its direction."""

    ids: list  # their numbers in the caller's list
    ox: float
    oy: float
    dx: float
    dy: float
    spans: list  # [(from, to)…] along the axis, as drawn
    turn: float  # degrees, + up
    r: float  # inside radius
    h: float  # half the width of its zone in the flat

    def along(self, x: float, y: float) -> float:
        return (x - self.ox) * self.dx + (y - self.oy) * self.dy

    def across(self, x: float, y: float) -> float:
        return (y - self.oy) * self.dx - (x - self.ox) * self.dy

    def point(self, along: float) -> tuple[float, float]:
        return self.ox + along * self.dx, self.oy + along * self.dy

    def squeeze(self, part: float, t: float, k: float) -> None:
        """A narrower zone (there is no room for the full arc): a tighter radius."""
        self.h *= part
        self.r = max(0.05 * t, 2 * self.h / math.radians(abs(self.turn)) - k * t)


@dataclass
class _Zone:
    """The strip of the flat that becomes the arc of one bend: |across| < h, along between lo and hi (which differ on
    the two sides of the line where the outline runs askew). tears: (along, from, to across) cuts at its ends."""

    line: _Line
    start: float  # the bend itself, along its line
    end: float
    lo: list
    hi: list
    tears: list

    @property
    def length(self) -> float:
        return self.end - self.start


def _number(value, default: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def _nth(values, i: int, default: float) -> float:
    """`values` is one number for every bend or a list with one each."""
    if isinstance(values, (list, tuple)):
        values = values[i] if i < len(values) else None
    return default if values is None else _number(values, default)


def _bend_lines(bends, t: float, angles, radius, k: float, why: dict) -> list[_Line]:
    """The usable bend lines, longest first; lines drawn twice or in pieces become one. why: number of a bend that was
    left out -> the reason (Thai)."""
    raw = []
    for i, bend in enumerate(bends or ()):
        try:
            p, q = ((float(e[0]), float(e[1])) for e in (bend[0], bend[-1]))
            size = math.dist(p, q)
        except (TypeError, ValueError, IndexError, KeyError):
            size = math.nan
        turn = _nth(angles, i, 90.0)
        if abs(turn) < 0.5:
            continue
        if not 0.5 < size < 1e6:
            why[i] = "สั้นเกินไป"
            continue
        raw.append((-size, i, p, q, max(-340.0, min(340.0, turn)), max(_nth(radius, i, t), 0.05 * t)))
    lines: list[_Line] = []
    close = max(0.6, 0.45 * t)  # two bends can never be this close to each other
    for size, i, p, q, turn, r in sorted(raw, key=lambda b: b[:2]):
        dx, dy = (q[0] - p[0]) / -size, (q[1] - p[1]) / -size
        if dx < -1e-9 or (abs(dx) <= 1e-9 and dy < 0):  # drawn the other way round: the same bend
            p, dx, dy = q, -dx, -dy
        for line in lines:
            if abs(dx * line.dy - dy * line.dx) > 0.03:
                continue
            ends = [(p[0], p[1]), (p[0] - dx * size, p[1] - dy * size)]
            if max(abs(line.across(*e)) for e in ends) > close:
                continue
            a, b = sorted(line.along(*e) for e in ends)
            if turn == line.turn or any(min(b, d) - max(a, c) > 0.1 * min(b - a, d - c) for c, d in line.spans):
                line.spans.append((a, b))
                line.ids.append(i)
                break
        else:
            lines.append(_Line([i], p[0], p[1], dx, dy, [(0.0, -size)], turn, r,
                               math.radians(abs(turn)) * (r + k * t) / 2))
    # neighbours side by side share the room between them
    gone: list[_Line] = []
    for n, a in enumerate(lines):
        for b in lines[n + 1:]:
            if a in gone or b in gone or abs(a.dx * b.dy - a.dy * b.dx) > 0.21:
                continue
            room = _room(a, b)
            if room >= a.h + b.h + 0.1:
                continue
            least = 0.6 * (0.05 + k) * t * math.radians(abs(a.turn) + abs(b.turn)) / 2  # not even with a sharp corner
            if room - 0.1 < max(least, 0.05):
                gone.append(b)
                why[b.ids[0]] = "ชิดหรือตัดกับเส้นพับอื่น"
            else:
                part = (room - 0.1) / (a.h + b.h)
                a.squeeze(part, t, k)
                b.squeeze(part, t, k)
    return [line for line in lines if line not in gone]


def _room(a: _Line, b: _Line) -> float:
    """The smallest distance between two (nearly) parallel bend lines where they run side by side; inf: nowhere."""
    best = math.inf
    for lo, hi in b.spans:
        ends = []
        for w in (lo, hi):
            x, y = b.point(w)
            ends.append((a.along(x, y), a.across(x, y)))
        (u0, s0), (u1, s1) = sorted(ends)
        for c, d in a.spans:
            left, right = max(u0, c), min(u1, d)
            if right - left < 0.5:
                continue
            slope = (s1 - s0) / (u1 - u0)
            p, q = s0 + slope * (left - u0), s0 + slope * (right - u0)
            best = min(best, 0.0 if p * q <= 0 else min(abs(p), abs(q)))
    return best


# ---- where a bend line runs in the metal ----------------------------------
def _row(edges: list, s: float) -> list:
    """Where the line at the distance s beside the bend line runs inside the sheet: [(from, to, loop, loop)…] with the
    loops its two ends lie on. edges: the sides of the outline near the bend [(s0, u0, s1, u1, loop)…]."""
    cuts = []
    for s0, u0, s1, u1, loop in edges:
        if (s0 <= s) != (s1 <= s):
            cuts.append((u0 + (s - s0) / (s1 - s0) * (u1 - u0), loop))
    cuts.sort()
    return [(cuts[i][0], cuts[i + 1][0], cuts[i][1], cuts[i + 1][1]) for i in range(0, len(cuts) - 1, 2)]


def _common(one: list, two: list) -> list:
    """The parts two rows have in common."""
    out = []
    for a, b, p, q in one:
        for c, d, r, s in two:
            lo, hi = max(a, c), min(b, d)
            if hi - lo > SAME:
                out.append((lo, hi, p if a >= c else r, q if b <= d else s))
    return out


def _bent(edges: list, line: _Line, touch: float) -> tuple[list, str]:
    """The parts of a bend line that can bend: [(from, to, loop, loop)…] (loop None: the part ends inside the sheet, at
    a corner of the outline beside it) - and why there are none."""
    h = line.h
    e = min(2 * ON, 0.1 * h)
    both = _common(_row(edges, -e), _row(edges, e))
    if not both:
        return [], "อยู่นอกแผ่น"
    deep = _common(_row(edges, -h / 2), _row(edges, h / 2))
    out, why = [], "อยู่นอกแผ่น"
    for a, b, p, q in both:
        solid = [(max(a, c), min(b, d)) for c, d, _r, _s in deep if min(b, d) - max(a, c) > 1.0]
        if sum(d - c for c, d in solid) > 0.3 * (b - a):
            # beside the flange the notch does not quite reach the bend line: the sliver there is no flange
            if solid[0][0] - a > 1.2 * h:
                a, p = solid[0][0], None
            if b - solid[-1][1] > 1.2 * h:
                b, q = solid[-1][1], None
        drawn = sorted((max(a, c), min(b, d)) for c, d in line.spans if min(b, d) - max(a, c) > 0.2)
        if not drawn:
            continue
        lo, hi = drawn[0][0], max(d for _c, d in drawn)
        covered, at = 0.0, lo
        for c, d in drawn:
            covered += max(0.0, d - max(c, at))
            at = max(at, d)
        enough = covered >= 0.5 * (b - a) or (lo - a <= touch and b - hi <= touch)
        fits = True
        ends = []
        for end, limit, loop in ((lo, a, p), (hi, b, q)):
            if abs(end - limit) <= touch:
                ends.append((limit, loop))
                continue
            corner = min(((abs(u - end) + abs(s), u) for s, u, _s1, _u1, _l in edges
                          if abs(s) <= h / 2 + ON and abs(u - end) <= touch), default=None)
            if corner:  # the flange ends at this corner of the outline, the sheet goes on beside it
                ends.append((corner[1], None))
            elif enough:
                ends.append((limit, loop))
            else:
                fits = False
        if not fits or ends[1][0] - ends[0][0] < 1.0:
            why = "จบกลางแผ่น"
            continue
        out.append((ends[0][0], ends[1][0], ends[0][1], ends[1][1]))
    return out, why


def _beyond(rows: list, u: float, way: int, h: float) -> tuple[float, bool]:
    """How far the metal on one side of a bend goes on beyond the end u of the bend line, and whether the sheet has to
    be torn there: at a mitred or round corner it narrows (the zone takes it along), beside a flange it goes on."""
    most = last = jump = 0.0
    for row in rows:
        e = 0.0
        for a, b, _p, _q in row:
            if way > 0 and a <= u + 1.5 * ON < b:
                e = b - u
            elif way < 0 and a < u - 1.5 * ON <= b:
                e = u - a
        jump = max(jump, abs(e - last))
        most = max(most, e)
        last = e
    if most > 0.35 * h and (jump > 0.6 * most or most > 6 * h):
        return 0.0, True
    return most, False


SIDES = (0.06, 0.2, 0.35, 0.5, 0.65, 0.8, 0.9, 0.995)  # where the metal beside a bend line is probed, parts of h


def _zones(loops, lines: list[_Line], t: float, why: dict) -> list[_Zone]:
    """The bend zones fitted to the outline, longest first."""
    round_loops = []
    for loop in loops:
        xs, ys = [p[0] for p in loop], [p[1] for p in loop]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        round_loops.append((loop, cx, cy, math.hypot(max(xs) - cx, max(ys) - cy)))
    found = []  # (line, its parts in the metal, the rows on both sides)
    for line in lines:
        ox, oy, dx, dy, m = line.ox, line.oy, line.dx, line.dy, line.h + 0.1
        edges = []
        for n, (loop, cx, cy, size) in enumerate(round_loops):
            if abs(line.across(cx, cy)) > size + m:
                continue
            su = [((y - oy) * dx - (x - ox) * dy, (x - ox) * dx + (y - oy) * dy) for x, y in loop]
            s0, u0 = su[-1]
            for s1, u1 in su:
                if not ((s0 > m and s1 > m) or (s0 < -m and s1 < -m)):
                    edges.append((s0, u0, s1, u1, n))
                s0, u0 = s1, u1
        parts, reason = _bent(edges, line, max(3.0, 0.8 * line.h))
        if parts:
            rows = {side: [_row(edges, side * part * line.h) for part in SIDES] for side in (-1, 1)}
            found.append((line, parts, rows))
        else:
            why[line.ids[0]] = reason
    out: list[_Zone] = []
    for line, parts, rows in found:
        h = line.h
        for a, b in _whole(line, parts, rows, [(o, ps) for o, ps, _rows in found if o is not line], max(3.0, h)):
            lo, hi, tears = [a, a], [b, b], []
            for i, side in enumerate((-1, 1)):
                more, torn = _beyond(rows[side], a, -1, h)
                lo[i] = a if torn else a - more - ON
                if torn:
                    tears.append((a, side))
                more, torn = _beyond(rows[side], b, 1, h)
                hi[i] = b if torn else b + more + ON
                if torn:
                    tears.append((b, side))
            out.append(_Zone(line, a, b, lo, hi, tears))
    out.sort(key=lambda z: -z.length)
    kept: list[_Zone] = []
    for zone in out:
        if any(_cross_over(zone, other) for other in kept):
            why[zone.line.ids[0]] = "ตัดกับเส้นพับอื่น"
        else:
            kept.append(zone)
    return kept


def _whole(line: _Line, parts: list, rows: dict, others: list, touch: float) -> list:
    """The parts of a bend line as the bends they are: [(from, to)…]. A hole or a narrow slit in the way does not end a
    bend; a notch at which another bend line ends does (a channel with a kink)."""
    h, stops = line.h, []
    for other, their in others:
        den = line.dx * other.dy - line.dy * other.dx
        if abs(den) < 0.1:
            continue
        x, y = other.ox - line.ox, other.oy - line.oy
        u, w = (x * other.dy - y * other.dx) / den, (x * line.dy - y * line.dx) / den
        if any(min(abs(w - a), abs(w - b)) <= touch + h for a, b, _p, _q in their):
            stops.append(u)
    cut = []
    for part in parts:
        a, b, p, q = part
        for u in sorted(stops):
            open_ = any(not any(c - ON <= u <= d + ON for c, d, _p, _q in rows[side][i]) for side in (-1, 1)
                        for i in (3, 7))
            if a + h < u < b - h and open_:
                cut.append([a, u, p, None])
                a, p = u, None
        cut.append([a, b, p, q])
    whole = [cut[0]]
    for part in cut[1:]:
        a, b, loop = whole[-1][1], part[0], whole[-1][3]
        hole = loop is not None and loop == part[2] and loop > 0
        goes_on = all(any(c <= a and b <= d for c, d, _p, _q in rows[side][-2]) for side in (-1, 1))
        if (b - a <= 2 * h or (hole and b - a <= 12 * h) or goes_on) and not any(a - h <= u <= b + h for u in stops):
            whole[-1][1], whole[-1][3] = part[1], part[3]
        else:
            whole.append(part)
    return [(a, b) for a, b, _p, _q in whole]


def _cross_over(one: _Zone, two: _Zone) -> bool:
    """The two bends cross in the middle of the sheet (not where they meet at a corner): only one can be folded."""
    a, b = one.line, two.line
    den = a.dx * b.dy - a.dy * b.dx
    if abs(den) < 0.02:
        return False
    x, y = b.ox - a.ox, b.oy - a.oy
    for zone, w, other in ((one, (x * b.dy - y * b.dx) / den, b), (two, (x * a.dy - y * a.dx) / den, a)):
        m = 1.5 * other.h / max(abs(den), 0.3)
        if not max(zone.lo) + m < w < min(zone.hi) - m:
            return False
    return True


# --------------------------------------------------------------------------
# Folding: cutting the flat along the zones
# --------------------------------------------------------------------------
def _split(tri, cuts, x, y) -> list:
    """A triangle with new points on some of its sides, as smaller triangles."""
    a, b, c, tag = tri
    ab = cuts.get((a, b) if a < b else (b, a))
    bc = cuts.get((b, c) if b < c else (c, b))
    ca = cuts.get((c, a) if c < a else (a, c))
    n = (ab is not None) + (bc is not None) + (ca is not None)
    if n == 0:
        return [tri]
    if n == 1:
        while ab is None:
            a, b, c, ab, bc, ca = b, c, a, bc, ca, ab
        return [(a, ab, c, tag), (ab, b, c, tag)]
    if n == 2:
        while bc is not None:
            a, b, c, ab, bc, ca = b, c, a, bc, ca, ab
        if (x[ab] - x[c]) ** 2 + (y[ab] - y[c]) ** 2 < (x[b] - x[ca]) ** 2 + (y[b] - y[ca]) ** 2:
            return [(a, ab, ca, tag), (ab, b, c, tag), (ab, c, ca, tag)]
        return [(a, ab, ca, tag), (ab, b, ca, tag), (b, c, ca, tag)]
    return [(a, ab, ca, tag), (ab, b, bc, tag), (ca, bc, c, tag), (ab, bc, ca, tag)]


class _Net:
    """The flat pattern as triangles (a, b, c, tag) that can be cut along lines. Both triangles of an edge are always
    cut at the same point, so the net never opens. tag: -1 panel, z bend zone z, (z, y…) claimed by several zones."""

    def __init__(self, xy, tris):
        self.x = [p[0] for p in xy]
        self.y = [p[1] for p in xy]
        self.first = len(xy)  # points from here on were made by cutting
        self.tris = tris

    def frame(self, ox, oy, dx, dy) -> tuple[list, list]:
        """(along, across) of every point for the line through (ox, oy)."""
        x, y = self.x, self.y
        return ([(a - ox) * dx + (b - oy) * dy for a, b in zip(x, y)],
                [(b - oy) * dx - (a - ox) * dy for a, b in zip(x, y)])

    def cut(self, near: list, far: list, s: list, u: list, level: float, lo: float, hi: float,
            check: bool = False) -> tuple[list, list]:
        """Cut along s = level between u = lo and hi. near: the triangles that can lie there, far: the others (looked at
        only when `check` or a cut edge reaches out to them)."""
        up, down = level + ON, level - ON
        out, todo, at, cuts = [], [], {}, {}
        reach_lo, reach_hi = lo - 0.5, hi + 0.5
        for tri in near:
            a, b, c, _tag = tri
            sa, sb, sc = s[a], s[b], s[c]
            if (sa > down and sb > down and sc > down) or (sa < up and sb < up and sc < up):
                out.append(tri)
                continue
            ends, keys = [], []
            for p, q, sp, sq in ((a, b, sa, sb), (b, c, sb, sc), (c, a, sc, sa)):
                if (sp >= up and sq <= down) or (sp <= down and sq >= up):
                    key = (p, q) if p < q else (q, p)
                    w = at.get(key)
                    if w is None:
                        i, j = key
                        w = at[key] = u[i] + (level - s[i]) / (s[j] - s[i]) * (u[j] - u[i])
                    ends.append(w)
                    keys.append(key)
                elif down < sp < up:
                    ends.append(u[p])
            if max(ends) > lo + ON and min(ends) < hi - ON:
                for key in keys:
                    cuts[key] = -1
            todo.append(tri)
        if not cuts:
            return out + todo, far
        x, y = self.x, self.y
        for key in cuts:
            i, j = key
            f = (level - s[i]) / (s[j] - s[i])
            cuts[key] = len(x)
            x.append(x[i] + f * (x[j] - x[i]))
            y.append(y[i] + f * (y[j] - y[i]))
            s.append(level)
            u.append(at[key])
            if not reach_lo < at[key] < reach_hi:
                check = True
        for tri in todo:
            out.extend(_split(tri, cuts, x, y))
        if check:
            far = [new for tri in far for new in _split(tri, cuts, x, y)]
        return out, far

    def carve(self, zones: list[_Zone]) -> None:
        """Cut out every zone and tag its triangles."""
        for z, zone in enumerate(zones):
            line, h = zone.line, zone.line.h
            u, s = self.frame(line.ox, line.oy, line.dx, line.dy)
            left, right, m = min(zone.lo) - 0.1, max(zone.hi) + 0.1, h + 0.1
            near, far = [], []
            for tri in self.tris:
                a, b, c, _tag = tri
                sa, sb, sc = s[a], s[b], s[c]
                if (sa > m and sb > m and sc > m) or (sa < -m and sb < -m and sc < -m):
                    far.append(tri)
                    continue
                ua, ub, uc = u[a], u[b], u[c]
                if (ua < left and ub < left and uc < left) or (ua > right and ub > right and uc > right):
                    far.append(tri)
                else:
                    near.append(tri)
            for w in {w for w, _side in zone.tears}:
                sides = {side for v, side in zone.tears if v == w}
                near, far = self.cut(near, far, u, s, w, -h if -1 in sides else -0.3 * h, h if 1 in sides else 0.3 * h,
                                     True)
            near, far = self.cut(near, far, s, u, -h, zone.lo[0], zone.hi[0])
            near, far = self.cut(near, far, s, u, h, zone.lo[1], zone.hi[1])
            if abs(zone.lo[0] - zone.lo[1]) > 1.5 * ON or abs(zone.hi[0] - zone.hi[1]) > 1.5 * ON:
                near, far = self.cut(near, far, s, u, 0.0, min(zone.lo), max(zone.hi))
            for tri in near:
                a, b, c, tag = tri
                across, w = (s[a] + s[b] + s[c]) / 3, (u[a] + u[b] + u[c]) / 3
                side = across > 0
                if -h < across < h and zone.lo[side] < w < zone.hi[side]:
                    tri = (a, b, c, z if tag == -1 else (*tag, z) if isinstance(tag, tuple) else (tag, z))
                far.append(tri)
            self.tris = far
        pairs = {(p, q) for tag in {tri[3] for tri in self.tris} if isinstance(tag, tuple)
                 for n, p in enumerate(tag) for q in tag[n + 1:]}
        if pairs:
            self._share(zones, pairs)

    def _share(self, zones, pairs) -> None:
        """Where two bends meet in a corner each zone keeps the part next to its own line: a mitre."""
        sides = {side for a, b, c, tag in self.tris if isinstance(tag, tuple) for side in ((b, a), (c, b), (a, c))}
        local, rest = [], []  # only these triangles and those beside them can be cut here
        for tri in self.tris:
            a, b, c, tag = tri
            beside = isinstance(tag, tuple) or (a, b) in sides or (b, c) in sides or (c, a) in sides
            (local if beside else rest).append(tri)
        for p, q in pairs:
            a, b = zones[p].line, zones[q].line
            den = a.dx * b.dy - a.dy * b.dx
            if abs(den) < 0.02:
                continue
            w = ((b.ox - a.ox) * b.dy - (b.oy - a.oy) * b.dx) / den
            x, y = a.point(w)  # where the lines cross
            for sign in (-1, 1):
                vx, vy = (sign * b.h * a.dx + a.h * b.dx) / den, (sign * b.h * a.dy + a.h * b.dy) / den
                size = math.hypot(vx, vy)
                near, far = [], []
                for tri in local:
                    tag = tri[3]
                    (near if isinstance(tag, tuple) and p in tag and q in tag else far).append(tri)
                if not near:
                    continue
                u, s = [0.0] * len(self.x), [0.0] * len(self.x)
                for i in {i for tri in near for i in tri[:3]}:
                    dx, dy = self.x[i] - x, self.y[i] - y
                    u[i], s[i] = (dx * vx + dy * vy) / size, (dy * vx - dx * vy) / size
                near, far = self.cut(near, far, s, u, 0.0, -size, size, True)
                local = near + far
        self.tris = rest + local
        meets: dict[int, list] = {}
        for p, q in pairs:
            for one, two in ((zones[p], q), (zones[q], p)):
                x, y = one.line.point((one.start + one.end) / 2)
                meets.setdefault(p if two == q else q, []).append((zones[two].line, zones[two].line.across(x, y)))
        out = []
        for tri in self.tris:
            a, b, c, tag = tri
            if tag != -1 and (isinstance(tag, tuple) or tag in meets):
                x, y = (self.x[a] + self.x[b] + self.x[c]) / 3, (self.y[a] + self.y[b] + self.y[c]) / 3
                if isinstance(tag, tuple):
                    tag = min(tag, key=lambda z: abs(zones[z].line.across(x, y)) / zones[z].line.h)
                zone = zones[tag]
                if not zone.start <= zone.line.along(x, y) <= zone.end and any(
                        abs(other.across(x, y)) > other.h and other.across(x, y) * home < 0
                        for other, home in meets[tag]):
                    tag = -1  # past its end and behind the other bend: that is the flange over there
                tri = (a, b, c, tag)
            out.append(tri)
        self.tris = out


# --------------------------------------------------------------------------
# Folding: panels, arcs and where they go
# --------------------------------------------------------------------------
class _Arc:
    """The bent piece of one zone, seen from the panel it starts at: where its points go, and the frame of the sheet
    beyond it. A frame is (X, Y, Z, T): the flat point (x, y) lies at x X + y Y + T, Z is the upper side."""

    def __init__(self, line: _Line, frame, side: int, t: float, turn: float):
        X, Y, Z, T = frame
        dx, dy = line.dx, line.dy
        nx, ny = (-dy, dx) if side < 0 else (dy, -dx)  # away from that panel
        self.line, self.t, self.up = line, t, 1.0 if turn > 0 else -1.0
        self.angle = math.radians(abs(turn))
        self.R = line.r + t / 2  # the middle of the sheet
        self.flat = (dx, dy, nx, ny)
        self.D = tuple(dx * a + dy * b for a, b in zip(X, Y))
        self.N = tuple(nx * a + ny * b for a, b in zip(X, Y))
        self.Z = Z
        x, y = line.ox - line.h * nx, line.oy - line.h * ny
        self.start = tuple(x * a + y * b + c for a, b, c in zip(X, Y, T))

    def at(self, x: float, y: float) -> tuple:
        """(upper, lower) point."""
        line = self.line
        dx, dy, nx, ny = self.flat
        x, y, h = x - line.ox, y - line.oy, line.h
        a = self.angle * max(0.0, min(1.0, (x * nx + y * ny + h) / (2 * h)))
        c, s, w = math.cos(a), math.sin(a), x * dx + y * dy
        R, up, half = self.R, self.up, self.t / 2
        out = []
        for z in (half, -half):
            n, k = (R - up * z) * s, up * (R - (R - up * z) * c)
            out.append(tuple(p + w * d + n * e + k * g for p, d, e, g in zip(self.start, self.D, self.N, self.Z)))
        return out[0], out[1]

    def beyond(self) -> tuple:
        c, s, up, R, line = math.cos(self.angle), math.sin(self.angle), self.up, self.R, self.line
        dx, dy, nx, ny = self.flat
        N = tuple(c * a + up * s * b for a, b in zip(self.N, self.Z))
        Z = tuple(c * b - up * s * a for a, b in zip(self.N, self.Z))
        X = tuple(dx * a + nx * b for a, b in zip(self.D, N))
        Y = tuple(dy * a + ny * b for a, b in zip(self.D, N))
        x, y = line.ox + line.h * nx, line.oy + line.h * ny
        T = tuple(p + R * s * n + up * R * (1 - c) * z - x * a - y * b
                  for p, n, z, a, b in zip(self.start, self.N, self.Z, X, Y))
        return X, Y, Z, T


class _Plan:
    """A flat pattern cut into panels and bent pieces (regions; the panels come first) and how they hang together."""

    def __init__(self, net: _Net, zones: list[_Zone], t: float, base=None):
        self.net, self.zones, self.t = net, zones, t
        tris, x, y = net.tris, net.x, net.y
        edge: dict[tuple[int, int], int] = {}
        for i, (a, b, c, _tag) in enumerate(tris):
            edge[a, b] = edge[b, c] = edge[c, a] = i
        find = edge.get
        region = [-1] * len(tris)
        self.tag: list[int] = []  # of every region: -1 panel, else its zone
        self.members: list[list[int]] = []
        self.border: list[list] = []  # its sides, metal on the left
        self.links: list[dict] = []  # of a bent piece: panel -> its sides {-1, 1}
        self.area: list[float] = []
        self.panels = 0
        for panels in (True, False):
            for i, first in enumerate(tris):
                tag = first[3]
                if region[i] >= 0 or (tag < 0) != panels:
                    continue
                n = region[i] = len(self.tag)
                members, border, links, size = [i], [], {}, 0.0
                for m in members:  # grows while it is walked
                    a, b, c, _tag = tris[m]
                    for p, q in ((a, b), (b, c), (c, a)):
                        j = find((q, p))
                        if j is not None and tris[j][3] == tag:
                            if region[j] < 0:
                                region[j] = n
                                members.append(j)
                            continue
                        border.append((p, q))
                        size += x[p] * y[q] - x[q] * y[p]
                        if j is not None and tag >= 0 and tris[j][3] < 0:
                            side = self._side(tag, p, q)
                            if side:
                                links.setdefault(region[j], set()).add(side)
                self.tag.append(tag)
                self.members.append(members)
                self.border.append(border)
                self.links.append(links)
                self.area.append(size / 2)
            if panels:
                self.panels = len(self.tag)
        self.edge, self.region = edge, region
        order = sorted(range(self.panels), key=lambda r: -self.area[r])
        if base is not None:
            for i, (a, b, c, tag) in enumerate(tris):
                if tag < 0 and _inside([(x[a], y[a]), (x[b], y[b]), (x[c], y[c])], *base):
                    order.sort(key=lambda r: r != region[i])
                    break
        self.order = order

    def _side(self, z: int, p: int, q: int) -> int:
        """On which border of its zone the edge p-q lies: -1, 1 or 0 (at an end)."""
        line, x, y = self.zones[z].line, self.net.x, self.net.y
        a, b = line.across(x[p], y[p]), line.across(x[q], y[q])
        limit = line.h - 3 * ON
        return 1 if a > limit and b > limit else -1 if a < -limit and b < -limit else 0

    def walk(self, turns=None) -> tuple[list, set]:
        """Where every region goes: a frame for a panel, an _Arc for a bent piece - and the zones that cannot bend (the
        sheet goes round their end, or they cross a longer bend). turns: degrees of each zone instead of the drawn."""
        t, zones, tag = self.t, self.zones, self.tag
        turns = turns or [z.line.turn for z in zones]
        place: list = [None] * len(tag)
        self.came: dict[int, tuple[int, int]] = {}  # panel -> (the zone that leads to it, the panel before)
        bad: set[int] = set()
        near: dict[int, list[int]] = {}
        for r in range(self.panels, len(tag)):
            for panel, sides in self.links[r].items():
                near.setdefault(panel, []).append(r)
                if len(sides) > 1:
                    bad.add(tag[r])
        flat = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, t / 2))
        for root in self.order:
            if place[root] is not None:
                continue
            place[root] = flat
            heap = [(-zones[tag[r]].length, r, root) for r in near.get(root, ())]
            heapq.heapify(heap)
            while heap:
                _size, r, panel = heapq.heappop(heap)
                if place[r] is not None or tag[r] in bad:
                    continue
                side = next(iter(self.links[r][panel]))
                arc = place[r] = _Arc(zones[tag[r]].line, place[panel], side, t, turns[tag[r]])
                far = arc.beyond()
                for other, sides in self.links[r].items():
                    want = place[panel] if side in sides else far
                    if place[other] is None:
                        place[other] = want
                        self.came[other] = (tag[r], panel)
                        for n in near[other]:
                            if place[n] is None:
                                heapq.heappush(heap, (-zones[tag[n]].length, n, other))
                    elif not self._same(other, place[other], want):
                        bad.add(tag[r])
        for r in range(self.panels, len(tag)):  # scraps of a zone that touch no panel go with the rest of it
            if place[r] is None:
                place[r] = next((place[n] for n in range(self.panels, len(tag)) if tag[n] == tag[r] and place[n]),
                                None) or _Arc(zones[tag[r]].line, flat, -1, t, turns[tag[r]])
        return place, bad

    def _same(self, panel: int, one, two) -> bool:
        if one is two:
            return True
        x, y = self.net.x, self.net.y
        for i in self.members[panel][:2]:
            for p in self.net.tris[i][:3]:
                a, b = ([x[p] * X + y[p] * Y + T for X, Y, _Z, T in zip(*frame)] for frame in (one, two))
                if math.dist(a, b) > max(0.05, 0.25 * self.t):
                    return False
        return _dot(one[2], two[2]) > 0.98

    # ---- clean triangles ----------------------------------------------------
    def tidy(self) -> list:
        """Every region triangulated anew from its border alone (cutting left many thin triangles and needless points)
        -> triangles (a, b, c, region). self.loops: the corners of every region."""
        net, edge, region, tris = self.net, self.edge, self.region, self.net.tris
        xy = list(zip(net.x, net.y))
        needed = set(range(net.first))  # points that some region needs as a corner: all its neighbours get them too
        rough: list[list[list[int]]] = []
        self.loops: list[list[list[int]]] = []
        for r, border in enumerate(self.border):
            left = dict.fromkeys(border)
            loops, corners = [], []
            while left:
                a, b = first = next(iter(left))
                loop = []
                while (a, b) in left:
                    del left[a, b]
                    loop.append(a)
                    j = edge[a, b]
                    while True:  # turn round b inside the region to the next side of the border
                        p, q, s, _tag = tris[j]
                        c = s if p == a else p if q == a else q
                        j = edge.get((c, b))
                        if j is None or region[j] != r:
                            break
                        a = c
                    a, b = b, c
                if (a, b) != first:
                    loop = []  # cannot happen with a sound net; the region keeps its triangles
                loops.append(loop)
                keep = []
                px, py = xy[loop[-1]] if loop else (0, 0)
                for i, q in enumerate(loop):
                    qx, qy = xy[q]
                    rx, ry = xy[loop[i + 1 - len(loop)]]
                    ax, ay, bx, by = qx - px, qy - py, rx - qx, ry - qy
                    if abs(ax * by - ay * bx) > 1e-6 * (abs(ax + bx) + abs(ay + by)) or ax * bx + ay * by <= 0:
                        keep.append(q)
                        needed.add(q)
                    px, py = qx, qy
                corners.append(keep)
            rough.append(loops)
            self.loops.append(corners)
        done: list = []
        for r, corners in enumerate(self.loops):
            new = None
            if corners and all(len(c) > 2 for c in corners):
                if len(corners) == 1 and len(corners[0]) == 3:
                    new = [tuple(corners[0])]
                else:
                    sizes = [loop_area([xy[i] for i in c]) for c in corners]
                    outer = sizes.index(max(sizes))
                    if sum(size > 0 for size in sizes) == 1:
                        new, area = _fill(xy, [corners[outer]] + corners[:outer] + corners[outer + 1:])
                        if (abs(area - self.area[r]) > 1e-3 + 1e-6 * area
                                or len(new) != sum(map(len, corners)) + 2 * len(corners) - 4):
                            new = None
            done.append(new)
            if new is None:
                needed.update(p for e in self.border[r] for p in e)
        out = []
        for r, new in enumerate(done):
            if new is None:
                out.extend((a, b, c, r) for a, b, c, _tag in (tris[i] for i in self.members[r]))
                continue
            runs = {}  # side of the new border -> points on it that a neighbour needs
            for loop, keep in zip(rough[r], self.loops[r]):
                if len(loop) == len(keep):
                    continue
                corner, at = set(keep), loop.index(keep[0])
                a, between = keep[0], []
                for p in loop[at + 1:] + loop[:at + 1]:
                    if p in corner:
                        if between:
                            runs[a, p] = between
                        a, between = p, []
                    elif p in needed:
                        between.append(p)
            if runs:
                new = _studded(new, runs)
            out.extend((a, b, c, r) for a, b, c in new)
        return out

    def solid(self, place, tris) -> Mesh:
        """The folded sheet."""
        net, t, tag = self.net, self.t, self.tag
        flat = [tri for tri in tris if tag[tri[3]] < 0]
        bent: dict[int, list] = {}
        for tri in tris:
            if tag[tri[3]] >= 0:
                bent.setdefault(tag[tri[3]], []).append(tri)
        for z, near in bent.items():  # the arcs in flat strips
            line = self.zones[z].line
            step = min(STEP, math.degrees(2 * math.acos(1 - min(0.5, 2 * SAG / (line.r + t)))))
            count = max(2, math.ceil(abs(line.turn) / max(step, 3.0) - 1e-6))
            u, s = net.frame(line.ox, line.oy, line.dx, line.dy)
            for i in range(1, count):
                near, _far = net.cut(near, [], s, u, line.h * (2 * i / count - 1), -math.inf, math.inf)
            flat += near
        x, y, half = net.x, net.y, t / 2

        def put(r: int, p: int) -> tuple:
            where = place[r]
            if isinstance(where, _Arc):
                return where.at(x[p], y[p])
            X, Y, Z, T = where
            a, b = x[p], y[p]
            px, py, pz = a * X[0] + b * Y[0] + T[0], a * X[1] + b * Y[1] + T[1], a * X[2] + b * Y[2] + T[2]
            return ((px + half * Z[0], py + half * Z[1], pz + half * Z[2]),
                    (px - half * Z[0], py - half * Z[1], pz - half * Z[2]))

        def glued(r: int, s: int, p: int, q: int) -> bool:
            z = max(tag[r], tag[s])
            return min(tag[r], tag[s]) < 0 <= z and self._side(z, p, q) != 0

        return _solid(flat, put, glued)


def _studded(tris: list, runs: dict) -> list:
    """Triangles whose sides (a, b) get the points runs[a, b] = [p, q…]: each such triangle becomes a fan."""
    out, todo = [], list(tris)
    while todo:
        a, b, c = todo.pop()
        for _turn in range(3):
            points = runs.pop((a, b), None)
            if points:
                chain = [a, *points, b]
                todo.extend((p, q, c) for p, q in zip(chain, chain[1:]))
                break
            a, b, c = b, c, a
        else:
            out.append((a, b, c))
    return out


def _plan(loops, bends, t: float, angles, radius, k: float, base, say) -> _Plan | None:
    """Cut the flat into panels and bends; bends that cannot work are left out and the rest is planned again."""
    shapes, xy, tris = _flat(loops, say)
    if not tris:
        return None
    outlines = [loop for shape in shapes for loop in shape]
    why: dict[int, str] = {}
    zones = _zones(outlines, _bend_lines(bends, t, angles, radius, k, why), t, why)
    for left in (5, 4, 3, 2, 1, 0):
        net = _Net(xy, [(a, b, c, -1) for a, b, c in tris])
        net.carve(zones)
        plan = _Plan(net, zones, t, base)
        _place, bad = plan.walk()
        if not bad:
            break
        for i in bad if left > 1 else range(len(zones)):
            why[zones[i].line.ids[0]] = "พับไม่ได้ เพราะแผ่นยังต่อกันรอบปลายเส้น หรือตัดกับเส้นพับอื่น"
        zones = [z for i, z in enumerate(zones) if i not in bad] if left > 1 else []
    used = {z.line.ids[0] for z in zones}
    for n in sorted(why):
        say(f"เส้นพับที่ {n + 1} {why[n]}" + (" จึงพับเพียงบางช่วง" if n in used else " จึงไม่ได้พับ"))
    return plan


def fold(loops, bends, t: float, angles=None, radius=None, notes: list | None = None, k: float = 0.5,
         base=None) -> Mesh:
    """The bent part from its flat pattern: loops [outer, hole…] and bend lines [((x, y), (x, y))…].

    angles: degrees of each bend, + up (default all +90); 0 leaves it flat. radius: inside, one or a list (default t).
    k: the K-factor the flat was developed with (where the neutral layer lies): a bend takes angle × (radius + k t) of
    the flat, half of it on each side of its line. The biggest panel (or the one round the point `base`) stays where it
    is drawn, from z = 0 to t. Bend lines that are drawn twice, in pieces, a little short or too long are put right;
    one that cannot be used is left out and told in Thai in `notes`."""
    t = _thickness(t)

    def say(text: str) -> None:
        if notes is not None and text not in notes:
            notes.append(text)

    try:
        k = max(0.0, min(1.0, _number(k, 0.5)))
        plan = _plan(loops, bends, t, angles, radius, k, base, say)
        if plan is None:
            return Mesh()
        place, _bad = plan.walk()
        return plan.solid(place, plan.tidy())
    except Exception:  # noqa: BLE001 - a drawing must never stop the page
        if STRICT:
            raise
        say("พับตามแบบไม่ได้ แสดงเป็นแผ่นเรียบ")
        return plate(loops, t)


# --------------------------------------------------------------------------
# Which way does an unknown bend go?
# --------------------------------------------------------------------------
def _hits(plan: _Plan, place: list, tris: list, all_: bool = False) -> list[tuple[int, int]]:
    """Pairs of panels that run through each other (thickness included; a touch at an edge or corner does not count)."""
    x, y, t = plan.net.x, plan.net.y, plan.t
    reach, margin = 0.8 * t, 1.1 * t
    sheets = []
    for r in range(plan.panels):
        X, Y, _Z, T = place[r]
        loops = [[(x[i], y[i]) for i in loop] for loop in plan.loops[r]]
        points = [[(a * X[0] + b * Y[0] + T[0], a * X[1] + b * Y[1] + T[1], a * X[2] + b * Y[2] + T[2])
                   for a, b in loop] for loop in loops]
        flat = [p for loop in points for p in loop]
        if plan.area[r] < 4 * t * t or not flat:
            continue
        big = sorted(((x[b] - x[a]) * (y[c] - y[a]) - (y[b] - y[a]) * (x[c] - x[a]), a, b, c)
                     for a, b, c, region in tris if region == r)[-2:]
        middle = [tuple((x[a] + x[b] + x[c]) / 3 * u + (y[a] + y[b] + y[c]) / 3 * v + w for u, v, w in zip(X, Y, T))
                  for _size, a, b, c in big]
        lo, hi = tuple(map(min, zip(*flat))), tuple(map(max, zip(*flat)))
        sides = [(*p, *q) for loop in loops for p, q in zip(loop[-1:] + loop[:-1], loop)]
        sheets.append((r, place[r], sides, points, middle, lo, hi))
    out = []

    def deep(sides, a: float, b: float) -> bool:
        """The point lies inside the panel, further than the margin from its border."""
        inside = False
        for x0, y0, x1, y1 in sides:
            if (y0 <= b) != (y1 <= b) and x0 + (b - y0) / (y1 - y0) * (x1 - x0) > a:
                inside = not inside
            dx, dy = x1 - x0, y1 - y0
            w = max(0.0, min(1.0, ((a - x0) * dx + (b - y0) * dy) / (dx * dx + dy * dy)))
            if (x0 + w * dx - a) ** 2 + (y0 + w * dy - b) ** 2 < margin * margin:
                return False
        return inside

    def through(one, two) -> bool:
        """An edge or the middle of the panel `two` lies in the metal of `one`."""
        _r, (X, Y, Z, T), sides = one[:3]
        for loop in two[3]:
            seen = []
            for p in loop:
                d = _sub(p, T)
                seen.append((_dot(d, X), _dot(d, Y), _dot(d, Z)))
            a0, b0, c0 = seen[-1]
            for a1, b1, c1 in seen:
                if not ((c0 > reach and c1 > reach) or (c0 < -reach and c1 < -reach)):
                    lo, hi = 0.0, 1.0
                    if abs(c1 - c0) > 1e-9:
                        lo, hi = sorted(((-reach - c0) / (c1 - c0), (reach - c0) / (c1 - c0)))
                        lo, hi = max(lo, 0.0), min(hi, 1.0)
                    n = max(2, min(12, int((hi - lo) * math.hypot(a1 - a0, b1 - b0) / (4 * margin))))
                    for i in range(n + 1):
                        w = lo + (hi - lo) * i / n
                        if deep(sides, a0 + w * (a1 - a0), b0 + w * (b1 - b0)):
                            return True
                a0, b0, c0 = a1, b1, c1
        for p in two[4]:
            d = _sub(p, T)
            if abs(_dot(d, Z)) < reach and deep(sides, _dot(d, X), _dot(d, Y)):
                return True
        return False

    for n, one in enumerate(sheets):
        for two in sheets[n + 1:]:
            if any(a > d + reach or c > b + reach for a, b, c, d in zip(one[5], one[6], two[5], two[6])):
                continue
            if through(one, two) or through(two, one):
                out.append((one[0], two[0]))
                if not all_:
                    return out
    return out


def self_hits(loops, bends, t: float, angles=None, radius=None) -> int:
    """How many pairs of panels of the bent part run through each other."""
    try:
        t = _thickness(t)
        plan = _plan(loops, bends, t, angles, radius, 0.5, None, lambda _text: None)
        if plan is None:
            return 0
        tris = plan.tidy()
        return len(_hits(plan, plan.walk()[0], tris, all_=True))
    except Exception:  # noqa: BLE001
        if STRICT:
            raise
        return 0


def folds_clear(loops, bends, t: float, angles=None, radius=None) -> bool:
    """The bent part does not run into itself."""
    return self_hits(loops, bends, t, angles, radius) == 0


def _sections(lines: list[_Line]) -> list[list[int]]:
    """Likely directions (+1 / -1 for each line) of bends that all run side by side: channels and boxes, then
    corrugated sheets, then steps."""
    n = len(lines)
    first = lines[0]
    order = sorted(range(n), key=lambda i: first.across(*lines[i].point(sum(lines[i].spans[0]) / 2)))
    at = [first.across(*lines[i].point(sum(lines[i].spans[0]) / 2)) for i in order]
    room = [b - a for a, b in zip(at, at[1:])]
    ribs, i = [], 0
    while i + 3 < n:  # flank, crest, flank: the flanks alike and narrower than what lies beside them
        a, c = room[i], room[i + 2]
        beside = [room[j] for j in (i - 1, i + 3) if 0 <= j < n - 1]
        if abs(a - c) <= 2 + 0.15 * max(a, c) and all(b > 1.1 * max(a, c) for b in beside):
            ribs.append(i)
            i += 4
        else:
            i += 1
    out = []
    for up in ((1, -1, -1, 1), (-1, 1, 1, -1)):
        if ribs:
            signs = [1] * n
            for i in ribs:
                signs[i:i + 4] = up
            out.append(signs)
    for edge in range(min(4, n // 2)):  # some flanges at both edges, waves between them
        inner = n - 2 * edge
        if inner >= 4 and inner % 4 == 0:
            for wave in ((1, -1, -1, 1), (-1, 1, 1, -1)):
                out.append([1] * edge + list(wave) * (inner // 4) + [1] * edge)
    out.append([1 if i % 2 == 0 else -1 for i in range(n)])
    out.append([1 if i % 4 < 2 else -1 for i in range(n)])
    placed = []
    for signs in out:
        by_line = [0] * n
        for i, sign in zip(order, signs):
            by_line[i] = sign
        placed.append(by_line)
    return placed


def _twins(plan: _Plan, lines: list[_Line], which: list[int]) -> list[list[int]]:
    """For every bend line those that belong with it by symmetry (itself too): as long, as far from the middle of the
    base and as many bends away from it. They go the same way."""
    x, y = plan.net.x, plan.net.y
    corners = [(x[p], y[p]) for i in plan.members[plan.order[0]] for p in plan.net.tris[i][:3]]
    cx, cy = ((min(c) + max(c)) / 2 for c in zip(*corners))
    sign = [(0.0, 0.0, 0.0)] * len(lines)
    for zone, before in plan.came.values():
        steps = 0
        while before in plan.came:
            before = plan.came[before][1]
            steps += 1
        line = lines[which[zone]]
        sign[which[zone]] = (steps * 1e6, plan.zones[zone].length, abs(line.across(cx, cy)))
    return [[j for j, two in enumerate(sign) if all(abs(a - b) <= 1 + 0.02 * a for a, b in zip(one, two))] or [i]
            for i, one in enumerate(sign)]


def best_angles(loops, bends, t: float, radius=None, turn: float = 90.0) -> list[float]:
    """Directions for bend lines whose side is not known: all up (channels, boxes); if the part would run into itself
    corrugations and steps; else bends are turned over (with their twins on the other sides) until it is clear -> one
    angle per bend line."""
    bends = bends if isinstance(bends, (list, tuple)) else []
    count = len(bends)
    turn = abs(_number(turn, 90.0)) or 90.0
    out = [turn] * count
    try:
        t = _thickness(t)
        rough = [loop for i, loop in enumerate(thinned([_clean(lp) for lp in loops or ()], 0.1))
                 if loop and (i == 0 or max(max(c) - min(c) for c in zip(*loop)) > 12 * t)]  # small holes do not matter
        plan = _plan(rough, bends, t, [turn] * count, radius, 0.5, None, lambda _text: None)
        if plan is None or len(plan.zones) < 2:
            return out
        tris = plan.tidy()
        lines: list[_Line] = []
        for zone in plan.zones:
            if not any(zone.line is line for line in lines):
                lines.append(zone.line)
        which = [next(i for i, line in enumerate(lines) if line is zone.line) for zone in plan.zones]

        def meet(signs: list[int]) -> list[tuple[int, int]]:
            return _hits(plan, plan.walk([signs[i] * turn for i in which])[0], tris)

        signs = [1] * len(lines)
        hit = meet(signs)
        if hit and all(abs(lines[0].dx * line.dy - lines[0].dy * line.dx) < 0.05 for line in lines):
            for trial in _sections(lines):
                if not meet(trial):
                    signs, hit = trial, []
                    break
        for twins in (_twins(plan, lines, which), [[i] for i in range(len(lines))]) if hit else ():
            signs, flips = [1] * len(lines), [0] * len(lines)
            hit = meet(signs)
            for _round in range(3 * len(lines)):
                if not hit:
                    break
                chain = []  # the bends between the two panels, those nearest to the ends first
                for panel in hit[0]:
                    while panel in plan.came:
                        zone, panel = plan.came[panel]
                        chain.append(which[zone])
                least = min(chain, key=lambda i: (flips[i], chain.index(i)), default=0)
                for i in twins[least]:
                    signs[i] = -signs[i]
                    flips[i] += 1
                hit = meet(signs)
            if not hit:
                break
        if hit:
            signs = [1] * len(lines)
        for line, sign in zip(lines, signs):
            for i in line.ids:
                out[i] = sign * turn
    except Exception:  # noqa: BLE001
        if STRICT:
            raise
        return [turn] * count
    return out


# --------------------------------------------------------------------------
# Pressed sections and trays: the flat is worked out from outside sizes and then folded like a drawing
# --------------------------------------------------------------------------
K = 0.5  # where the neutral layer of a bend lies, parts of the thickness


def _setback(turn: float, r: float, t: float) -> float:
    """From the outer corner (where the two outside faces would meet) to the start of the bend."""
    return (r + t) * math.tan(math.radians(min(abs(turn), 90.0)) / 2)


def _strips(widths, angles, radius, t: float) -> tuple[list, list, list, list]:
    """A chain of strips given by their outside sizes, developed: (degrees, inside radii, setbacks of the bends, flat
    widths between the bends). A strip without room for its bends gets tighter ones."""
    n = len(widths)
    if isinstance(angles, (int, float)):
        angles = [angles] * (n - 1)
    turns = [max(-340.0, min(340.0, _nth(angles, i, 90.0))) for i in range(n - 1)]
    radii = [max(_nth(radius, i, t), 0.05 * t) for i in range(n - 1)]
    for i, w in enumerate(widths):
        beside = [b for b in (i - 1, i) if 0 <= b < n - 1]
        lack = sum(_setback(turns[b], radii[b], t) for b in beside) - (w - 0.1)
        give = sum(_setback(turns[b], radii[b], t) - _setback(turns[b], 0.05 * t, t) for b in beside)
        if lack > 0 and give > 0:
            for b in beside:
                radii[b] -= (radii[b] - 0.05 * t) * min(1.0, lack / give)
    back = [_setback(turn, r, t) for turn, r in zip(turns, radii)]
    flat = [max(0.1, w - (back[i - 1] if i else 0.0) - (back[i] if i < n - 1 else 0.0)) for i, w in enumerate(widths)]
    return turns, radii, back, flat


def _arc_flat(turn: float, r: float, t: float) -> float:
    """What a bend takes of the flat."""
    return math.radians(abs(turn)) * (r + K * t) if abs(turn) >= 0.5 else 0.0


def _metal_at(shape, y: float) -> tuple[float, float] | None:
    """The middle of the longest stretch of metal on the level y."""
    xs = []
    for loop in shape:
        x0, y0 = loop[-1]
        for x1, y1 in loop:
            if (y0 <= y) != (y1 <= y):
                xs.append(x0 + (y - y0) / (y1 - y0) * (x1 - x0))
            x0, y0 = x1, y1
    xs.sort()
    best = max(zip(xs[::2], xs[1::2]), key=lambda ab: ab[1] - ab[0], default=None)
    return ((best[0] + best[1]) / 2, y) if best else None


def profile(widths, angles, length: float, t: float, radius=None, cuts=None, ends=None,
            base: int | None = None) -> Mesh:
    """A strip of sheet pressed along its length (x): channel, L, hat, corrugated gate.

    widths: the outside size of every strip; angles: degrees between them, + up (one number for all or a list); radius:
    inside, one or a list (default t). The widest strip (or the strip number `base`) lies on z = 0 to t with the middle
    of its outside width on y = 0; the strips after it follow on the side of +y.
    cuts: holes and notches [(strip number, loop)…], x from the middle of the length, y from the middle of the strip's
    outside width toward the next strip; a loop may run over an edge or across a bend.
    ends: (at -x, at +x) how much shorter the strips are there: a number, or a list with one entry per strip, a number
    or (at its first edge, at its second edge) for a slanted cut. Between strips of different length the longer one
    sticks out as a tongue."""
    t = _thickness(t)
    widths = [max(abs(_number(w, 0.0)), 0.2) for w in widths]
    n, half = len(widths), abs(_number(length, 0.0)) / 2
    if not n or half < 0.05:
        return Mesh()
    turns, radii, back, flat = _strips(widths, angles, radius, t)
    lows, y = [], 0.0
    for i in range(n):
        lows.append(y)
        y += flat[i] + (_arc_flat(turns[i], radii[i], t) if i < n - 1 else 0.0)
    outer = [(lows[i] - (back[i - 1] if i else 0.0), lows[i] + flat[i] + (back[i] if i < n - 1 else 0.0))
             for i in range(n)]
    if base is None or not 0 <= base < n:
        base = max(range(n), key=lambda i: (round(flat[i], 1), -abs(i - (n - 1) / 2)))
    shift = -sum(outer[base]) / 2
    lows = [low + shift for low in lows]
    middle = [sum(o) / 2 + shift for o in outer]

    def edge(end) -> list[tuple[float, float]]:
        """(cut back, y) along one end of the strip."""
        out: list[tuple[float, float]] = []
        for i in range(n):
            cut = end
            if isinstance(end, (list, tuple)):
                cut = end[i] if i < len(end) else 0
            a, b = cut if isinstance(cut, (list, tuple)) else (cut, cut)
            a, b = _number(a, 0.0), _number(b, 0.0)
            wide = outer[i][1] - outer[i][0]
            p = a + (b - a) * (lows[i] - shift - outer[i][0]) / wide
            q = a + (b - a) * (lows[i] + flat[i] - shift - outer[i][0]) / wide
            if out and abs(p - out[-1][0]) > max(1.0, 2 * (lows[i] - out[-1][1])):  # a step: the bend is as short as
                was, at = out[-1]  # the shorter strip, so that the longer one ends in a tongue
                out.append((p, at) if p > was else (was, lows[i]))
            out += [(p, lows[i]), (q, lows[i] + flat[i])]
        return out

    left, right = ends if ends else (None, None)
    loop = ([(half - min(c, 2 * half), y) for c, y in edge(right or 0)]
            + [(min(c, 2 * half) - half, y) for c, y in reversed(edge(left or 0))])
    holes = [shifted(hole, 0, middle[i]) for i, hole in cuts or () if 0 <= i < n and hole]
    shapes = _flat([loop, *holes])[0] if _fits(loop, holes) else pieces([loop], holes)
    if not shapes:
        return Mesh()
    bends = [((-half, y), (half, y)) for y in (lows[i] + flat[i] + _arc_flat(turns[i], radii[i], t) / 2
                                               for i in range(n - 1))]
    return fold(shapes[0], bends, t, turns, radii, k=K, base=_metal_at(shapes[0], lows[base] + flat[base] / 2))


def _fits(outer, holes) -> bool:
    """All holes lie inside a (nearly) rectangular outline and clear of each other: judged by their boxes."""
    if not holes:
        return True
    boxes = [(min(p[0] for p in h), min(p[1] for p in h), max(p[0] for p in h), max(p[1] for p in h)) for h in holes]
    if any(not _inside(outer, x, y) for a, b, c, d in boxes for x, y in ((a, b), (c, b), (c, d), (a, d))):
        return False
    if len(outer) > 4 and any(a <= x <= c and b <= y <= d for x, y in outer for a, b, c, d in boxes):
        return False
    boxes.sort()
    return not any(q[0] <= p[2] and q[1] <= p[3] and p[1] <= q[3]
                   for i, p in enumerate(boxes) for q in boxes[i + 1:i + 40])


def corrugated(width: float, ribs: int, depth: float, top: float, t: float, angle: float = 60.0, edge=(), edge2=None,
               first: float | None = None) -> tuple[list, list]:
    """The strips of a corrugated sheet for profile(): (widths, angles). `width` over all, with `ribs` equal ridges up,
    `depth` high over all (thickness included), `top` wide on their crest (outside), flanks standing at `angle`
    degrees. The flats between the ridges are equal; `first`: the flat outside the first and the last ridge instead.
    edge: strips bent up from both long edges [(outside size, degrees)…] from the panel outward, edge2: other ones on
    the far side (+y)."""
    ribs = max(0, int(ribs))
    angle = max(10.0, min(90.0, abs(angle)))
    c, s = _cos_sin(angle)
    flank = (depth - t * c) / s
    level = width - ribs * (top + 2 * (flank * c - t * s))  # left for the flats
    if ribs == 0:
        flats = [width]
    elif first is None:
        flats = [level / (ribs + 1)] * (ribs + 1)
    else:
        flats = [first] + [(level - 2 * first) / max(ribs - 1, 1)] * (ribs - 1) + [first]
    flats = [max(f, 2 * t) for f in flats]
    widths, angles = [flats[0]], []
    for f in flats[1:]:
        widths += [flank, top, flank, f]
        angles += [angle, -angle, -angle, angle]
    far = edge if edge2 is None else edge2
    return ([size for size, _a in reversed(edge)] + widths + [size for size, _a in far],
            [a for _s, a in reversed(edge)] + angles + [a for _s, a in far])


@dataclass
class Flange:
    """A bent side of a tray: its outside height and angle (+ up), further strips bent from its edge, what it is shorter
    at its two ends (toward -x / -y first) and its holes (x along the side, y from its middle away from the panel)."""

    size: float
    angle: float = 90.0
    lips: list = field(default_factory=list)  # [(outside size, degrees)…], e.g. [(15, 90)] = a lip turned inward
    inset: tuple = (0.0, 0.0)
    cuts: list = field(default_factory=list)


def tray(w: float, h: float, t: float, left=None, right=None, front=None, back=None, holes=(), radius=None,
         relief: float | None = None, gap: float = 0.3) -> Mesh:
    """A panel w (x) by h (y) with flanges on its sides, outside sizes: a post with a closed head, a box, a cover, a
    bracket with tabs. The panel lies on z = 0 to t round the origin.

    left (-x), right (+x), front (-y), back (+y): the height of the flange, a Flange, or a list of Flanges (tabs: tell
    them apart by `inset`). Where two flanges meet at 60 degrees or more, the one on the longer side runs to the corner
    and the other ends behind it, `gap` apart; the corner gets a relief notch of `relief` mm (default half the
    thickness, at least 1). holes: loops in the panel, from its middle (they may run over its edges)."""
    t = _thickness(t)
    half = {"front": (w / 2, h / 2), "back": (w / 2, h / 2), "left": (h / 2, w / 2), "right": (h / 2, w / 2)}
    c = max(1.0, t / 2) if relief is None else max(0.2, relief)
    sides: dict[str, list[Flange]] = {}
    for name, given in (("left", left), ("right", right), ("front", front), ("back", back)):
        given = given if isinstance(given, (list, tuple)) else [given]
        sides[name] = [f if isinstance(f, Flange) else Flange(f) for f in given if f]

    def put(name: str, a0: float, o0: float, a1: float, o1: float) -> list:
        """A rectangle beside the panel: along the side from a0 to a1, outward from its edge from o0 to o1."""
        out = []
        for a, o in ((a0, o0), (a1, o0), (a1, o1), (a0, o1)):
            o += half[name][1]
            out.append({"front": (a, -o), "back": (a, o), "left": (-o, a), "right": (o, a)}[name])
        return out

    long_ = ("front", "back") if w >= h else ("left", "right")  # these run past the corners
    chains = {name: [_strips([1e6, f.size, *(size for size, _a in f.lips)], [f.angle, *(a for _s, a in f.lips)],
                             radius, t) for f in fs] for name, fs in sides.items()}
    notches, strips, bends, turns, radii, cuts = [], [], [], [], [], []
    for name, fs in sides.items():
        full = half[name][0]
        for f, (degrees, rs, back_, flat) in zip(fs, chains[name]):
            neck, strip, lip = [], [], []
            for end in (0, 1):
                other = {"front": ("left", "right"), "left": ("front", "back")}[
                    "front" if name in ("front", "back") else "left"][end]
                mate = next(((g, chain) for g, chain in zip(sides[other], chains[other])
                             if g.inset[1 if name in ("back", "right") else 0] < 1e-6), None)
                inset = max(0.0, _number(f.inset[end], 0.0))
                n = s = p = full - inset
                if inset > 1e-6:
                    if inset > c:
                        o = -back_[0] - c
                        notches.append(put(name, *((n, o, n + c, 1) if end else (-n - c, o, -n, 1))))
                elif mate:
                    g, (_d, _r, behind, _f) = mate
                    n = full - behind[0] - c
                    if f.angle * g.angle > 0 and min(abs(f.angle), abs(g.angle)) >= 60:
                        s = full if name in long_ else full - t - gap
                        inner = max([t] + [size for size, a in g.lips[:1] if a * g.angle > 0 and name not in long_])
                        p = full - inner - gap
                    else:
                        s = p = n
                    if name in long_:
                        o = -back_[0] - c
                        corner = put(name, *((n, o, full + 1, 1) if end else (-full - 1, o, -n, 1)))
                        notches.append(corner)
                for ranges, v in ((neck, n), (strip, s), (lip, p)):
                    ranges.append(v if end else -v)
            o = -back_[0]
            strips.append(put(name, neck[0], o - 0.5 * c, neck[1], o + _arc_flat(degrees[0], rs[0], t) + 0.2 * flat[1]))
            for i in range(1, len(flat)):
                lo, hi = strip if i == 1 else lip
                bend = _arc_flat(degrees[i - 1], rs[i - 1], t)
                line = put(name, *((neck[0], o + bend / 2, neck[1], 0) if i == 1 else (lo, o + bend / 2, hi, 0)))
                bends.append((line[0], line[1]))
                turns.append(degrees[i - 1])
                radii.append(rs[i - 1])
                begin = o + (bend if i == 1 else -0.2 * flat[i - 1])
                o += bend
                if i == 1:
                    mid = o - back_[0] + (flat[1] + back_[0] + (back_[1] if len(back_) > 1 else 0.0)) / 2
                    cuts += [[put(name, x, mid + y, x, mid + y)[0] for x, y in hole] for hole in f.cuts]
                strips.append(put(name, lo, begin, hi, o + flat[i]))
                o += flat[i]
    panel = outline([rect(w, h)], notches) if notches else [rect(w, h)]
    shape = outline([*panel[:1], *strips], [*panel[1:], *holes, *cuts])
    if not shape:
        return Mesh()
    middle = next((p for p in (_metal_at(shape, h * part) for part in (0.0, 0.2, -0.2, 0.35, -0.35))
                   if p and abs(p[0]) < w / 2), None)
    return fold(shape, bends, t, turns, radii, k=K, base=middle)


# --------------------------------------------------------------------------
# Tubes and frames: a section drawn along a path
# --------------------------------------------------------------------------
def _route(path, closed: bool) -> list:
    """The good points of a 3D path, no point twice."""
    pts = []
    for p in path:
        p = (float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0)
        if all(map(math.isfinite, p)) and (not pts or math.dist(p, pts[-1]) > SAME):
            pts.append(p)
    if closed and len(pts) > 1 and math.dist(pts[0], pts[-1]) <= SAME:
        pts.pop()
    return pts


def sweep(section, path, up=(0.0, 0.0, 1.0), closed: bool = False, ends=(None, None)) -> Mesh:
    """A section [outer loop, hole…] drawn along a path of 3D points, its corners mitred: tubes of any shape, frames
    (closed), mouldings. The section's x goes to the left of the path, its y toward `up`.
    ends: the direction (x, y, z) square to a slanted cut at the start / the finish (None = cut square)."""
    pts = _route(path, closed)
    shapes = _flat(section)[0]
    n = len(pts)
    if n < 2 or not shapes:
        return Mesh()
    closed = closed and n > 2
    way = [_unit(_sub(q, p)) for p, q in zip(pts, pts[1:] + (pts[:1] if closed else []))]
    u = _unit(_cross(up, way[0])) or _across(way[0])[0]
    frames = [(u, _cross(way[0], u))]
    for a, b in zip(way, way[1:]):  # the section turns with the path, never round it
        axis, c = _cross(a, b), _dot(a, b)
        turned = []
        for p in frames[-1]:
            q = _cross(axis, p)
            r = _cross(axis, q)
            turned.append(tuple(x + y + z / max(1 + c, 1e-3) for x, y, z in zip(p, q, r)))
        frames.append(tuple(turned))
    xy, (loops,) = _numbered(shapes[:1])
    caps, _area = _fill(xy, loops)
    size, v = len(xy), []
    for i, p in enumerate(pts):
        if closed or 0 < i < n - 1:  # cut in the middle between the two directions
            k = i - 1 if i else n - 1
            cut = _unit(tuple(a + b for a, b in zip(way[k], way[i]))) or way[k]
        else:
            k = max(i - 1, 0)
            cut = _unit(ends[1 if i else 0] or way[k]) or way[k]
        (ux, uy, uz), (nx, ny, nz) = frames[k]
        wx, wy, wz = way[k]
        steep = _dot(way[k], cut)
        steep = math.copysign(max(abs(steep), 0.1), steep)
        du, dn = -_dot(frames[k][0], cut) / steep, -_dot(frames[k][1], cut) / steep
        for a, b in xy:
            d = a * du + b * dn
            v.append((p[0] + a * ux + b * nx + d * wx, p[1] + a * uy + b * ny + d * wy,
                      p[2] + a * uz + b * nz + d * wz))
    f = []
    for i in range(n if closed else n - 1):
        a, b = i * size, (i + 1) % n * size
        for loop in loops:
            p = loop[-1]
            for q in loop:
                f.append((a + p, a + q, b + q))
                f.append((a + p, b + q, b + p))
                p = q
    if not closed:
        last = (n - 1) * size
        f += [(c, b, a) for a, b, c in caps] + [(a + last, b + last, c + last) for a, b, c in caps]
    return Mesh(v, f)


def rounded(path, radius: float, d: float = 0.0, closed: bool = False) -> list:
    """A 3D path with round corners, as a bent pipe runs (d: its diameter, for the fineness). Where a side is too short
    for the radius the corner gets a tighter one."""
    pts = _route(path, closed)
    n = len(pts)
    if n < 3 or radius <= SAME:
        return pts
    out = []
    for i, q in enumerate(pts):
        if not closed and i in (0, n - 1):
            out.append(q)
            continue
        p, s = pts[i - 1], pts[(i + 1) % n]
        a, b, u, w = math.dist(p, q), math.dist(q, s), _unit(_sub(q, p)), _unit(_sub(s, q))
        turn = math.acos(max(-1.0, min(1.0, _dot(u, w))))
        if turn < 0.01 or turn > 3.1:
            out.append(q)
            continue
        cut = min(radius * math.tan(turn / 2), a * (0.5 if closed or i > 1 else 0.98),
                  b * (0.5 if closed or i < n - 2 else 0.98))
        r = cut / math.tan(turn / 2)
        side = _unit(tuple(y - x * _dot(u, w) for x, y in zip(u, w)))  # from the start of the arc to its middle point
        step = max(math.radians(7.5), min(math.radians(15), 2 * math.acos(1 - min(0.5, 0.1 / (r + d / 2)))))
        count = max(1, math.ceil(turn / step - 1e-6))
        for k in range(count + 1):
            x = turn * k / count
            on, off = r * math.sin(x) - cut, r * (1 - math.cos(x))
            out.append(tuple(c + on * e + off * g for c, e, g in zip(q, u, side)))
    return _route(out, closed)


def _sides(r: float) -> int:
    """Corners of a tube, a bolt, a bush (coarser than a hole in a sheet: there are many rings of them)."""
    return max(12, min(32, _ring_steps(r)))


def tube(path, d: float, wall: float = 0, bend_radius: float | None = None, closed: bool = False, ends=(None, None),
         sides: int | None = None) -> Mesh:
    """A round pipe (wall > 0) or rod along a 3D polyline. bend_radius: of the centre line at the corners (default 2 d,
    a rod 1.5 d; 0 = mitred). closed: a ring; ends: see sweep()."""
    d = abs(d)
    if bend_radius is None:
        bend_radius = d * (2.0 if wall else 1.5)
    n = sides or _sides(d / 2)

    def ring(r: float) -> list:
        return [(r * c, r * s) for c, s in (_cos_sin(360 * i / n) for i in range(n))]

    section = [ring(d / 2)] + ([ring(d / 2 - wall)] if 0 < wall < d / 2 - 0.05 else [])
    return sweep(section, rounded(path, bend_radius, d, closed), closed=closed, ends=ends)


def bent_pipe(length: float, drop: float, d: float, wall: float = 0, angle: float = 90.0,
              bend_radius: float | None = None) -> Mesh:
    """A pipe lying along x with both ends bent toward -y (a hand rail, a bow): `length` and `drop` are its sizes over
    all, `angle` how far the ends are bent (90 = square to it). It lies on the floor (z = 0 to d)."""
    c, s = _cos_sin(max(5.0, min(150.0, abs(angle))))
    x, deep, pipe = length / 2 - d, drop - d, Mesh()
    for _again in range(3):  # what sticks out at the bends and the square ends is measured and taken off
        x, deep = max(x, 0.5 * d), max(deep, 0.3 * d)
        leg = deep / s
        pipe = tube([(-x - leg * c, -deep), (-x, 0), (x, 0), (x + leg * c, -deep)], d, wall, bend_radius)
        over = pipe.size()
        if abs(over[0] - length) < 0.01 and abs(over[1] - drop) < 0.01:
            break
        x, deep = x - (over[0] - length) / 2, deep - (over[1] - drop)
    return pipe.settled()


def box_tube(length: float, w: float, h: float, wall: float, r: float | None = None, ends=(None, None)) -> Mesh:
    """A rectangular tube along x, open at both ends: w across (y) and h high (z = 0 to h), centred on x and y. r: outer
    corner radius (default 1.5 x wall). ends: the direction square to a slanted cut, e.g. (1, 1, 0) = a mitre of 45;
    `length` is over all, from tip to tip."""
    section = box_section(w, h, wall, r)
    out = sweep(section, [(-length / 2, 0, h / 2), (length / 2, 0, h / 2)], ends=ends)
    if any(ends):
        low, high = out.bbox()
        a, b = -length / 2 - low[0], high[0] - length / 2  # what the tips stand out
        out = sweep(section, [(a - length / 2, 0, h / 2), (length / 2 - b, 0, h / 2)], ends=ends)
    return out


def box_section(w: float, h: float, wall: float, r: float | None = None) -> list:
    """The section of a rectangular tube for sweep(): [outer, inner]; solid when the wall fills it."""
    r = min(1.5 * wall if r is None else r, w / 2 - 0.01, h / 2 - 0.01)
    if not 0 < wall < min(w, h) / 2 - 0.05:
        return [rect(w, h, max(r, 0) if wall else 0)]
    return [rect(w, h, r), rect(w - 2 * wall, h - 2 * wall, max(r - wall, 0))]


def box_frame(length: float, width: float, w: float, h: float, wall: float, across=0, along=0, r: float | None = None,
              bar: tuple | None = None) -> Mesh:
    """A rectangular frame of box tube lying on the floor, its corners mitred: length (x) by width (y) outside, the tube
    w wide (seen from above) and h high. across: bars from side to side inside it, their x or how many (evenly spaced);
    along: bars that run lengthwise, their y or how many; they are cut between the bars across.
    bar: (w, h, wall) of the inner bars when it is another tube; they lie in the middle of the height."""
    x, y = length / 2 - w / 2, width / 2 - w / 2
    corners = [(-x, -y, h / 2), (x, -y, h / 2), (x, y, h / 2), (-x, y, h / 2)]
    out = [sweep(box_section(w, h, wall, r), corners, closed=True)]
    bw, bh, bwall = bar or (w, h, wall)
    x, y = x - w / 2, y - w / 2  # inside

    def spread(bars, size: float) -> list:
        if isinstance(bars, (int, float)):
            return [size * (2 * (i + 1) / (int(bars) + 1) - 1) for i in range(int(bars))]
        return sorted(bars)

    xs = spread(across, x)
    for at in xs:
        out.append(sweep(box_section(bw, bh, bwall, r), [(at, -y, h / 2), (at, y, h / 2)]))
    stops = [-x, *(v for at in xs for v in (at - bw / 2, at + bw / 2)), x]
    for at in spread(along, y):
        for a, b in zip(stops[::2], stops[1::2]):
            if b - a > 1:
                out.append(sweep(box_section(bw, bh, bwall, r), [(a, at, h / 2), (b, at, h / 2)]))
    return join(out)


# --------------------------------------------------------------------------
# Turned parts, bolts and nuts, welds
# --------------------------------------------------------------------------
def _stack(rings: list, loop: bool = False) -> Mesh:
    """A closed body from rings of points round the z axis, all with the same number of points counter-clockwise, or of
    a single point on the axis. The rings follow the outline with the metal on the left (up on the outside, then inward,
    down along a bore); loop: the last ring joins the first."""
    v, first = [], []
    for ring in rings:
        first.append(len(v))
        v.extend(ring)
    f = []
    pairs = list(zip(range(len(rings)), range(1, len(rings)))) + ([(len(rings) - 1, 0)] if loop else [])
    for a, b in pairs:
        n = max(len(rings[a]), len(rings[b]))
        if n < 3:
            continue
        for j in range(n):
            k = (j + 1) % n
            if len(rings[a]) > 1:
                f.append((first[a] + j, first[a] + k, first[b] + (k if len(rings[b]) > 1 else 0)))
            if len(rings[b]) > 1:
                f.append((first[a] + (j if len(rings[a]) > 1 else 0), first[b] + k, first[b] + j))
    return Mesh(v, f)


def _ring(r: float, z: float, n: int, turn: float = 0.0) -> list:
    if r < 1e-6:
        return [(0.0, 0.0, z)]
    return [(r * c, r * s, z) for c, s in (_cos_sin(turn + 360 * i / n) for i in range(n))]


def lathe(profile, sides: int | None = None) -> Mesh:
    """A turned part round the z axis from the outline of its half section [(radius, z)…]; the outline closes by itself
    from the last point to the first: (0, 0) (10, 0) (10, 30) (0, 30) is a pin, without points on the axis it is a
    ring."""
    pts = [(max(0.0, float(r)), float(z)) for r, z in profile]
    pts = [p for i, p in enumerate(pts) if math.dist(p, pts[i - 1]) > 1e-6 or len(pts) == 1]
    if len(pts) == 2:  # only the side of a pin
        pts = [(0.0, pts[0][1]), *pts, (0.0, pts[1][1])]
    turned = sum((a * a + a * b + b * b) * (z - y) for (a, y), (b, z) in zip(pts, pts[1:] + pts[:1]))  # its volume
    if len(pts) < 3 or abs(turned) < 1e-6:
        return Mesh()
    if turned < 0:
        pts.reverse()
    n = sides or max(12, min(48, _ring_steps(max(r for r, _z in pts))))
    return _stack([_ring(r, z, n) for r, z in pts], loop=True)


def hex_prism(across_flats: float, height: float, bore: float = 0) -> Mesh:
    """A hexagon bar from z = 0 to height, with a round hole through it."""
    r = across_flats / math.sqrt(3)
    loops = [[(r * c, r * s) for c, s in (_cos_sin(60 * i) for i in range(6))]]
    return plate(loops + ([circle(bore)] if 0 < bore < across_flats else []), height)


# metric sizes: diameter -> (across flats, height of head, height of nut, pitch, washer: hole, outside, thickness)
METRIC = {3: (5.5, 2, 2.4, 0.5, 3.2, 7, 0.5), 4: (7, 2.8, 3.2, 0.7, 4.3, 9, 0.8), 5: (8, 3.5, 4, 0.8, 5.3, 10, 1),
          6: (10, 4, 5, 1, 6.4, 12.5, 1.6), 8: (13, 5.5, 6.5, 1.25, 8.4, 17, 1.6), 10: (17, 7, 8, 1.5, 10.5, 21, 2),
          12: (19, 8, 10, 1.75, 13, 24, 2.5), 14: (22, 9, 11, 2, 15, 28, 2.5), 16: (24, 10, 13, 2, 17, 30, 3),
          18: (27, 12, 15, 2.5, 19, 34, 3), 20: (30, 13, 16, 2.5, 21, 37, 3), 22: (32, 14, 18, 2.5, 23, 39, 3),
          24: (36, 15, 19, 3, 25, 44, 4), 27: (41, 17, 22, 3, 28, 50, 4), 30: (46, 19, 24, 3.5, 31, 56, 4)}


def _metric(d: float) -> tuple:
    """The sizes of the metric thread d; between two sizes in proportion."""
    low = max((k for k in METRIC if k <= d + 0.01), default=3)
    if abs(low - d) < 0.3:
        return METRIC[low]
    high = min((k for k in METRIC if k > d), default=30)
    if high <= low:
        return tuple(v * d / low for v in METRIC[low])
    w = (d - low) / (high - low)
    return tuple(a + w * (b - a) for a, b in zip(METRIC[low], METRIC[high]))


HEX = 24  # points of the rings of bolts and nuts: every fourth one on a corner of the hexagon


def _hexagon(flats: float) -> list[tuple[float, float, float, float]]:
    """(radius, cos, sin, how far the 30 degree chamfer comes down there) round a hexagon."""
    out = []
    for i in range(HEX):
        c, s = _cos_sin(360 * i / HEX)
        r = flats / 2 / math.cos(math.radians(360 / HEX * abs(i % 4 - 2)))
        out.append((r, c, s, (r - 0.475 * flats) * math.tan(math.radians(30))))
    return out


def _thread(r: float, pitch: float, low: float, high: float, inside: bool = False) -> list:
    """The rings of a thread from z = low up to high: grooves side by side (as good as a helix to the eye)."""
    count = max(1, min(40, round((high - low) / pitch)))
    pitch = (high - low) / count
    deep = min(0.6 * pitch, 0.18 * r)
    crest, root = (r + deep, r) if inside else (r, r - deep)
    out = []
    for i in range(count):
        out += [(crest, low + (i + 0.06) * pitch), (root, low + (i + 0.5) * pitch)]
    return out + [(crest, high)]


def bolt(d: float, length: float, thread: float | None = None) -> Mesh:
    """A hexagon bolt pointing down: the head stands on z = 0, the shank reaches to z = -length. thread: length of the
    threaded part (default 2 d + 6)."""
    flats, high, _nut, pitch = _metric(d)[:4]
    r, tip = d / 2, 0.12 * d
    long_ = min(length, max(2 * d + 6 if thread is None else thread, 2 * tip))
    hexagon = _hexagon(flats)
    sides = [(0.0, -length), (r - tip, -length)] + _thread(r, pitch, tip - length, long_ - length)
    if length - long_ > 0.1:
        sides += [(r, long_ - length + 0.3 * tip), (r, 0.0)]
    else:
        sides[-1] = (r, 0.0)
    rings = [_ring(a, z, HEX) for a, z in sides]
    rings.append([(a * c, a * s, 0.0) for a, c, s, _down in hexagon])
    rings.append([(a * c, a * s, high - down) for a, c, s, down in hexagon])
    rings += [_ring(0.475 * flats, high, HEX), [(0.0, 0.0, high)]]
    return _stack(rings)


def nut(d: float, height: float | None = None) -> Mesh:
    """A hexagon nut from z = 0 up."""
    flats, _head, high, pitch = _metric(d)[:4]
    high = height or high
    r, edge = d / 2, 0.06 * d
    hexagon = _hexagon(flats)
    rings = [_ring(0.475 * flats, 0.0, HEX), [(a * c, a * s, down) for a, c, s, down in hexagon],
             [(a * c, a * s, high - down) for a, c, s, down in hexagon], _ring(0.475 * flats, high, HEX),
             _ring(r + edge, high, HEX)]
    rings += [_ring(a, z, HEX) for a, z in reversed(_thread(r, pitch, edge, high - edge, inside=True))]
    return _stack(rings + [_ring(r + edge, 0.0, HEX)], loop=True)


def washer(d: float, outside: float | None = None, t: float | None = None, spring: bool = False) -> Mesh:
    """A flat washer for the bolt d, from z = 0 up; spring: a split spring washer."""
    hole, wide, thick = _metric(d)[4:]
    wide, thick = outside or (d * 1.7 if spring else wide), t or (0.22 * d if spring else thick)
    if spring:
        r, w = (hole + wide) / 4, (wide - hole) / 2
        path = [(*(r * v for v in _cos_sin(6 + 348 * i / 30)), thick * (0.5 + 0.7 * i / 30)) for i in range(31)]
        return sweep([rect(w, thick)], path)
    e = min(0.12 * thick, 0.1 * (wide - hole))
    return lathe([(hole / 2, 0), (wide / 2 - e, 0), (wide / 2, e), (wide / 2, thick - e), (wide / 2 - e, thick),
                  (hole / 2, thick)])


def weld(p, q, size: float, up=(0.0, 0.0, 1.0)) -> Mesh:
    """A weld bead with ripples from p to q, about `size` thick. Its middle runs along p-q: put the line where the two
    plates touch. up: the side it is seen from (the ripples bend that way)."""
    return weld_path([p, q], size, up)


def weld_ring(d: float, size: float, z: float = 0.0) -> Mesh:
    """The bead round a bush or a pipe of the diameter d that stands on the level z."""
    r = d / 2
    return weld_path([(r * c, r * s, z) for c, s in (_cos_sin(15 * i) for i in range(24))], size, closed=True)


def weld_path(path, size: float, up=(0.0, 0.0, 1.0), closed: bool = False) -> Mesh:
    """A weld bead along a line of points (round a bracket, a bush…)."""
    pts = _route(path, closed)
    if len(pts) < 2:
        return Mesh()
    legs = list(zip(pts, pts[1:] + (pts[:1] if closed else [])))
    total = sum(math.dist(p, q) for p, q in legs)
    count = max(2, min(90, round(total / (0.55 * size))))  # ripples
    step, rings = total / count, []

    def at(w: float) -> tuple:
        """The point after the length w and the direction there."""
        w = w % total if closed else max(0.0, min(total, w))
        for p, q in legs:
            size_ = math.dist(p, q)
            if w <= size_ + 1e-9:
                break
            w -= size_
        way = _unit(_sub(q, p))
        return tuple(a + w * b for a, b in zip(p, way)), way

    n = 8
    turn = [(math.cos(math.tau * j / n), math.sin(math.tau * j / n)) for j in range(n)]
    marks = [(i + e, part) for i in range(count) for e, part in ((0.0, 0.91), (0.35, 1.0), (0.78, 0.98))]
    if not closed:
        marks.append((float(count), 0.91))
    for w, part in marks:
        near = min(1.0, 0.45 + 0.55 * min(w, count - w)) if not closed else 1.0  # thinner at both ends
        r = size * 0.6 * part * near * (1 + 0.05 * math.sin(2.4 * w))
        spot, way = at(w * step)
        before, after = at(w * step - 0.3 * size)[1], at(w * step + 0.3 * size)[1]
        way = _unit(tuple(a + b for a, b in zip(before, after))) or way
        side = _unit(_cross(up, way)) or _across(way)[0]
        crown = _cross(way, side)
        lag = 0.0 if not closed and w in (0.0, float(count)) else 0.3 * size
        rings.append([tuple(a + r * (c * b + s * g) + lag * (abs(s) - 0.6) * e
                            for a, b, g, e in zip(spot, side, crown, way)) for c, s in turn])
    if closed:
        return _stack(rings, loop=True)
    mid = [tuple(sum(c) / n for c in zip(*ring)) for ring in (rings[0], rings[-1])]
    return _stack([[mid[0]], *rings, [mid[1]]])
