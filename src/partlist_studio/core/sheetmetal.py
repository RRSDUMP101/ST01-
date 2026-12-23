"""รูปทรงเหล็กพับ ท่อ ตะแกรง และชิ้นกลึง: the shapes a body is built of, made from their sizes.

A folded sheet is its profile (a line with rounded corners) drawn along a length, with real thickness and with holes and slots
in its flat parts; a tube is the same with its profile closed. All shapes are closed skins of triangles whose edges fit one
another, faces outwards, so that the view, the studio and the reader of holes take them as they take a part of a CAD file.
Everything here is (n, 3, 3) arrays of mm.
"""

from __future__ import annotations

import math

import numpy as np

X, Y, Z = np.eye(3)


# --------------------------------------------------------------------------- outlines
def circle(u: float, v: float, d: float, sides: int = 20) -> tuple:
    """A round hole in a flat: (its middle, its corners against the clock)."""
    return (u, v), [(u + d / 2 * math.cos(2 * math.pi * k / sides), v + d / 2 * math.sin(2 * math.pi * k / sides)) for k in range(sides)]


def slot(u: float, v: float, d: float, long: float, along_v: bool = True, sides: int = 20) -> tuple:
    """A slot `long` from end to end and `d` wide."""
    half = max(long - d, 0.0) / 2
    out = []
    for k in range(sides):
        a = 2 * math.pi * k / sides
        c, s = math.cos(a), math.sin(a)
        push = 0.0 if abs(s if along_v else c) < 1e-9 else math.copysign(half, s if along_v else c)
        out.append((u + d / 2 * c + (0 if along_v else push), v + d / 2 * s + (push if along_v else 0)))
    if along_v:  # where the straight sides begin the outline has two corners, not one
        out = _doubled(out, v, half, 1)
    else:
        out = _doubled(out, u, half, 0)
    return (u, v), out


def _doubled(points: list, middle: float, half: float, k: int) -> list:
    out = []
    for i, p in enumerate(points):
        if abs(p[k] - middle) < 1e-9 and half > 0:
            before = points[i - 1][k] - middle
            for s in (math.copysign(half, before), -math.copysign(half, before)):
                q = list(p)
                q[k] = middle + s
                out.append(tuple(q))
        else:
            out.append(p)
    return out


def window(u: float, v: float, w: float, h: float, r: float = 8.0) -> tuple:
    """An opening w (along u) × h (along v) with rounded corners."""
    r = min(r, w / 2 - 0.1, h / 2 - 0.1)
    out = []
    for q, (cx, cy) in enumerate(((w / 2 - r, h / 2 - r), (r - w / 2, h / 2 - r), (r - w / 2, r - h / 2), (w / 2 - r, r - h / 2))):
        out += [(u + cx + r * math.cos((q + k / 4) * math.pi / 2), v + cy + r * math.sin((q + k / 4) * math.pi / 2)) for k in range(5)]
    return (u, v), out


# --------------------------------------------------------------------------- folded sheets and tubes
def formed(corners: list[tuple[float, float]], t: float, length: float, radius: float | None = None, closed: bool = False,
           holes: dict[int, list] | None = None, steps: int = 4) -> np.ndarray:
    """A sheet `t` thick folded along the line through `corners` (its middle layer), drawn `length` along the third axis.
    `holes`: number of the flat (0 = between the first two corners) → outlines in it, u from the start of that flat along
    the line, v along the length."""
    pts = [np.array(c, dtype=float) for c in corners]
    n = len(pts)
    r = (1.5 * t if radius is None else radius) + t / 2  # of the middle layer
    legs = [(k, (k + 1) % n) for k in range(n if closed else n - 1)]
    way = [(pts[b] - pts[a]) / np.linalg.norm(pts[b] - pts[a]) for a, b in legs]
    trim = [0.0] * n  # how much of the legs a rounded corner takes
    for k in range(n):
        if closed or 0 < k < n - 1:
            turn = math.acos(max(-1.0, min(1.0, float(way[k - 1] @ way[k % len(way)]))))
            trim[k] = min(r * math.tan(turn / 2), 0.45 * min(np.linalg.norm(pts[k] - pts[k - 1]), np.linalg.norm(pts[(k + 1) % n] - pts[k])))
    flats = []  # (start, way, width) of each
    for (a, b), w in zip(legs, way):
        start = pts[a] + w * trim[a]
        flats.append((start, w, float((pts[b] - w * trim[b] - start) @ w), trim[a]))
    # a hole that does not lie in its flat is left out (a short rail behind the wheel arch has no room for it)
    holes = {k: [(c, o) for c, o in hs if all(0.5 < u < flats[k][2] - 0.5 and 0.5 < v < length - 0.5 for u, v in o)]
             for k, hs in (holes or {}).items() if k < len(flats)}
    marks = sorted({round(c[1], 3) for hs in holes.values() for c, _o in hs})
    stops = [0.0]
    for a, b in zip(marks, marks[1:]):
        if b - a > 1.0:
            stops.append((a + b) / 2)
    stops.append(length)
    rows = list(zip(stops, stops[1:]))
    out: list[np.ndarray] = []

    def quad(a, b, c, d) -> None:
        out.append(np.array([[a, b, c], [a, c, d]]))

    def at(p: np.ndarray, normal: np.ndarray, side: float, v: float) -> tuple:
        q = p + normal * side * t / 2
        return float(q[0]), float(q[1]), v

    def strip(p, np_, q, nq) -> None:
        """A piece of the profile with no holes between two of its points."""
        for v0, v1 in rows:
            quad(at(p, np_, 1, v0), at(p, np_, 1, v1), at(q, nq, 1, v1), at(q, nq, 1, v0))
            quad(at(p, np_, -1, v0), at(q, nq, -1, v0), at(q, nq, -1, v1), at(p, np_, -1, v1))
        for v, turn in ((0.0, False), (length, True)):
            ring = [at(p, np_, -1, v), at(p, np_, 1, v), at(q, nq, 1, v), at(q, nq, -1, v)]
            quad(*(ring[::-1] if turn else ring))

    for k, (start, w, width, _t) in enumerate(flats):
        normal = np.array((-w[1], w[0]))
        cut = [h for h in holes.get(k, ())]
        if not cut:
            strip(start, normal, start + w * width, normal)
        else:
            us = [0.0]
            mu = sorted({round(c[0], 3) for c, _o in cut})
            us += [(a + b) / 2 for a, b in zip(mu, mu[1:]) if b - a > 1.0]
            us.append(width)
            cells = {}
            for c, o in cut:
                i = next(i for i in range(len(us) - 1) if us[i] <= c[0] <= us[i + 1])
                j = next(j for j, (a, b) in enumerate(rows) if a <= c[1] <= b)
                cells[i, j] = (c, o)
            for i in range(len(us) - 1):
                for j, (v0, v1) in enumerate(rows):
                    tri = _cell(us[i], us[i + 1], v0, v1, cells.get((i, j)))  # against the clock in (u, v)
                    for side in (1, -1):
                        q = start + tri[:, :, :1] * w + normal * side * t / 2
                        face = np.concatenate([q, tri[:, :, 1:]], axis=2)
                        out.append(face[:, ::-1] if side > 0 else face)
                    if (i, j) in cells:
                        o = cells[i, j][1]
                        for (u0, w0), (u1, w1) in zip(o, o[1:] + o[:1]):
                            quad(at(start + w * u0, normal, 1, w0), at(start + w * u0, normal, -1, w0), at(start + w * u1, normal, -1, w1),
                                 at(start + w * u1, normal, 1, w1))
            for v, turn in ((0.0, False), (length, True)):
                for a, b in zip(us, us[1:]):
                    ring = [at(start + w * a, normal, -1, v), at(start + w * a, normal, 1, v), at(start + w * b, normal, 1, v), at(start + w * b, normal, -1, v)]
                    quad(*(ring[::-1] if turn else ring))
        # the bend after this flat
        nxt = k + 1 if k + 1 < len(flats) else 0 if closed else None
        if nxt is None:
            continue
        p, q = start + w * width, flats[nxt][0]
        w2 = flats[nxt][1]
        angle = math.atan2(w[0] * w2[1] - w[1] * w2[0], float(w @ w2))
        if abs(angle) < 1e-6 or np.linalg.norm(q - p) < 1e-6:
            continue
        real = np.linalg.norm(q - p) / (2 * math.sin(abs(angle) / 2))
        side = 1.0 if angle > 0 else -1.0
        centre = p + normal * side * real
        many = max(2, int(math.ceil(steps * abs(angle) / (math.pi / 2))))
        before = (p, normal)
        for i in range(1, many + 1):
            a = angle * i / many
            c, s = math.cos(a), math.sin(a)
            normal_i = np.array((c * normal[0] - s * normal[1], s * normal[0] + c * normal[1]))
            here = (centre - normal_i * side * real, normal_i)
            strip(*before, *here)
            before = here
    if not closed:
        s0, w0, _w, _t = flats[0]
        n0 = np.array((-w0[1], w0[0]))
        s1, w1, width, _t = flats[-1]
        n1 = np.array((-w1[1], w1[0]))
        for v0, v1 in rows:
            quad(at(s0, n0, -1, v0), at(s0, n0, -1, v1), at(s0, n0, 1, v1), at(s0, n0, 1, v0))
            e = s1 + w1 * width
            quad(at(e, n1, -1, v0), at(e, n1, 1, v0), at(e, n1, 1, v1), at(e, n1, -1, v1))
    return _outwards(np.concatenate(out))


def _cell(u0: float, u1: float, v0: float, v1: float, hole: tuple | None) -> np.ndarray:
    """A rectangle of a flat, with at most one hole in it, as triangles (n, 3, 2) against the clock."""
    corner = [(u1, v1), (u0, v1), (u0, v0), (u1, v0)]  # by quadrant round the middle of the hole
    if hole is None:
        return np.array([[corner[2], corner[3], corner[0]], [corner[2], corner[0], corner[1]]])
    (cu, cv), o = hole

    def quadrant(p) -> int:
        du, dv = p[0] - cu, p[1] - cv
        return 0 if du >= 0 and dv >= 0 else 1 if du < 0 <= dv else 2 if du < 0 else 3

    out = []
    where = [quadrant(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)) for a, b in zip(o, o[1:] + o[:1])]
    for i, (a, b) in enumerate(zip(o, o[1:] + o[:1])):
        q, nxt = where[i], where[(i + 1) % len(o)]
        out.append([b, a, corner[q]])
        while q != nxt:  # round the corner: the side of the rectangle between them
            out.append([corner[q], corner[(q + 1) % 4], b])
            q = (q + 1) % 4
    return np.array(out)


def _outwards(tri: np.ndarray) -> np.ndarray:
    volume = float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum())
    return tri[:, ::-1] if volume < 0 else tri


def channel(h: float, b: float, t: float, length: float, holes: dict | None = None) -> np.ndarray:
    """[-shape, web upright at a = 0, open towards +a. Flats: 0 the lower flange (from its edge), 1 the web, 2 the upper."""
    m = t / 2
    return formed([(b, m), (m, m), (m, h - m), (b, h - m)], t, length, holes=holes)


def tube(b: float, h: float, t: float, length: float, holes: dict | None = None) -> np.ndarray:
    """A square tube b (along a) × h (along b), its corner at 0. Flats: 0 bottom, 1 the side at a = b, 2 top, 3 the side at 0."""
    m = t / 2
    return formed([(m, m), (b - m, m), (b - m, h - m), (m, h - m)], t, length, closed=True, holes=holes, radius=t)


def angle(a: float, b: float, t: float, length: float, holes: dict | None = None) -> np.ndarray:
    m = t / 2
    return formed([(a, m), (m, m), (m, b)], t, length, holes=holes)


def sheet(w: float, length: float, t: float, holes: list | None = None) -> np.ndarray:
    """A flat plate w (along a) × length (along the third axis), its underside at b = 0."""
    return formed([(0, t / 2), (w, t / 2)], t, length, holes={0: holes} if holes else None)


# --------------------------------------------------------------------------- plates of any outline, turned parts, pipes, grilles
def plate(outline: list[tuple[float, float]], t: float) -> np.ndarray:
    """A plate of a convex outline (against the clock), from 0 to t along the third axis."""
    p = np.array(outline, dtype=float)
    n = len(p)
    low, high = np.column_stack([p, np.zeros(n)]), np.column_stack([p, np.full(n, t)])
    out = [np.array([low[0], low[k + 1], low[k]]) for k in range(1, n - 1)] + [np.array([high[0], high[k], high[k + 1]]) for k in range(1, n - 1)]
    for k in range(n):
        j = (k + 1) % n
        out += [np.array([low[k], low[j], high[j]]), np.array([low[k], high[j], high[k]])]
    return _outwards(np.array(out))


def rounded(w: float, h: float, r: float) -> list[tuple[float, float]]:
    """The outline of a rectangle with round corners, its corner at 0."""
    return window(w / 2, h / 2, w, h, r)[1]


def turned(profile: list[tuple[float, float]], sides: int = 24, phase: float = 0.0) -> np.ndarray:
    """(height, radius) … turned round the third axis. From axis to axis it is a solid."""
    a = np.arange(sides + 1) * 2 * math.pi / sides + phase
    c, s = np.cos(a), np.sin(a)
    out = []
    for (h0, r0), (h1, r1) in zip(profile, profile[1:]):
        p = np.stack([c * r0, s * r0, np.full_like(a, h0)], axis=1)
        q = np.stack([c * r1, s * r1, np.full_like(a, h1)], axis=1)
        if r1 > 1e-9:
            out.append(np.stack([p[:-1], q[1:], q[:-1]], axis=1))
        if r0 > 1e-9:
            out.append(np.stack([p[:-1], p[1:], q[1:]], axis=1))
    return _outwards(np.concatenate(out))


def rod(d: float, length: float, sides: int = 20) -> np.ndarray:
    c = min(1.0, d * 0.08)
    return turned([(0, 0), (0, d / 2 - c), (c, d / 2), (length - c, d / 2), (length, d / 2 - c), (length, 0)], sides)


def pipe(points: list, d: float, bend: float = 60.0, sides: int = 18, steps: int = 6) -> np.ndarray:
    """A round bar or pipe through `points`, bent at them."""
    pts = [np.array(p, dtype=float) for p in points]
    line = [pts[0]]
    for a, p, b in zip(pts, pts[1:], pts[2:]):
        u, v = (a - p) / np.linalg.norm(a - p), (b - p) / np.linalg.norm(b - p)
        turn = math.pi - math.acos(max(-1.0, min(1.0, float(u @ v))))
        if turn < 1e-3:
            continue
        cut = min(bend * math.tan(turn / 2), 0.45 * np.linalg.norm(a - p), 0.45 * np.linalg.norm(b - p))
        r = cut / math.tan(turn / 2)
        middle = (u + v) / np.linalg.norm(u + v)
        centre = p + middle * r / math.cos(turn / 2)
        start, end = p + u * cut - centre, p + v * cut - centre
        for k in range(steps + 1):
            f = k / steps
            line.append(centre + (math.sin((1 - f) * turn) * start + math.sin(f * turn) * end) / math.sin(turn))
    line.append(pts[-1])
    line = np.array(line)
    ways = np.diff(line, axis=0)
    ways /= np.linalg.norm(ways, axis=1)[:, None]
    tangent = np.concatenate([ways[:1], ways[:-1] + ways[1:], ways[-1:]])
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    side = np.cross(tangent[0], X if abs(tangent[0][0]) < 0.8 else Y)
    side /= np.linalg.norm(side)
    a = np.arange(sides) * 2 * math.pi / sides
    rings = []
    for p, w in zip(line, tangent):
        side = side - w * (side @ w)  # carried along the line without a twist
        side /= np.linalg.norm(side)
        up = np.cross(w, side)
        rings.append(p + d / 2 * (np.cos(a)[:, None] * side + np.sin(a)[:, None] * up))
    out = []
    for p, q in zip(rings, rings[1:]):
        p1, q1 = np.roll(p, -1, axis=0), np.roll(q, -1, axis=0)
        out += [np.stack([p, p1, q1], axis=1), np.stack([p, q1, q], axis=1)]
    for ring, middle, flip in ((rings[0], line[0], True), (rings[-1], line[-1], False)):
        cap = np.stack([np.repeat(middle[None], sides, axis=0), ring, np.roll(ring, -1, axis=0)], axis=1)
        out.append(cap[:, ::-1] if flip else cap)
    return _outwards(np.concatenate(out))


def honeycomb(w: float, h: float, t: float, cell: float = 42.0, web: float = 6.0) -> np.ndarray:
    """An expanded grille with six-sided openings, at least w × h (a frame covers its edge), from 0 to t."""
    r, inner = cell / math.sqrt(3), (cell - web) / math.sqrt(3)
    a = np.pi / 6 + np.arange(6) * np.pi / 3
    ring = np.stack([np.cos(a), np.sin(a)], axis=1)
    big, small = np.column_stack([ring * r, np.zeros(6)]), np.column_stack([ring * inner, np.zeros(6)])
    up = np.array((0, 0, t))
    one = []
    for k in range(6):
        j = (k + 1) % 6
        one += [[big[k] + up, big[j] + up, small[j] + up], [big[k] + up, small[j] + up, small[k] + up],
                [big[j], big[k], small[k]], [big[j], small[k], small[j]],
                [small[k], small[j] + up, small[k] + up][::-1], [small[k], small[j], small[j] + up][::-1]]
    one = np.array(one)
    at = [(i * cell + (cell / 2 if j % 2 else 0) + cell / 2, j * 1.5 * r + r)
          for j in range(max(1, int(h / (1.5 * r)))) for i in range(max(1, int((w - (cell / 2 if j % 2 else 0)) / cell)))]
    return np.concatenate([one + (x, y, 0) for x, y in at])


def perforated(w: float, h: float, t: float, slot_long: float = 40.0, slot_wide: float = 9.0, pitch: float = 56.0, row: float = 24.0) -> np.ndarray:
    """A sheet with rows of slots, as the high sides of a tray have, from 0 to t."""
    nu, nv = max(1, int(w // pitch)), max(1, int(h // row))
    pu, pv = w / nu, h / nv
    out = []
    o = slot(pu / 2, pv / 2, slot_wide, slot_long, along_v=False, sides=8)
    flat = _cell(0, pu, 0, pv, o)
    top = np.concatenate([flat, np.full((*flat.shape[:2], 1), t)], axis=2)
    low = np.concatenate([flat, np.zeros((*flat.shape[:2], 1))], axis=2)[:, ::-1]
    wall = []
    for (u0, v0), (u1, v1) in zip(o[1], o[1][1:] + o[1][:1]):
        wall += [[(u0, v0, 0), (u0, v0, t), (u1, v1, t)], [(u0, v0, 0), (u1, v1, t), (u1, v1, 0)]]
    one = np.concatenate([top, low, np.array(wall)])
    for i in range(nu):
        for j in range(nv):
            out.append(one + (i * pu, j * pv, 0))
    rim = [(i * pu, 0.0) for i in range(nu)] + [(w, j * pv) for j in range(nv)] + [((nu - i) * pu, h) for i in range(nu)] + [(0.0, (nv - j) * pv) for j in range(nv)]
    for (u0, v0), (u1, v1) in zip(rim, rim[1:] + rim[:1]):
        out.append(np.array([[(u0, v0, 0), (u1, v1, 0), (u1, v1, t)], [(u0, v0, 0), (u1, v1, t), (u0, v0, t)]]))
    return np.concatenate(out)


# --------------------------------------------------------------------------- putting it in its place
def placed(tri: np.ndarray, origin, ea=X, eb=Y, ec=Z) -> np.ndarray:
    """The local axes a, b and length laid along these ways of the body, the local 0 at `origin`."""
    m = np.stack([np.asarray(ea, dtype=float), np.asarray(eb, dtype=float), np.asarray(ec, dtype=float)])
    out = tri @ m + np.asarray(origin, dtype=float)
    return out[:, ::-1] if np.linalg.det(m) < 0 else out


def joined(*shapes: np.ndarray) -> list:
    """Several shapes as the mesh of one part."""
    return np.round(np.concatenate(shapes), 2).tolist()
