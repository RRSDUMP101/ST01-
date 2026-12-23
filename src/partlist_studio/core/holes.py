"""The holes of the parts, read from their meshes, and the points where parts are fastened together through them.

A hole is a flat loop of sharp edges, round (or with two straight sides: a slot), whose wall looks towards the middle. Holes
of different parts on one line, one right behind the other, are one fastening point: how thick what is held is, and how
wide the narrowest hole. numpy only.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from . import surface
from .assembly3d import Part3D

SMALLEST, BIGGEST = 3.5, 62.0  # mm: from a rivet to the pin of the rear pivot
OFF_LINE = 1.6  # mm: the middles of two holes for one bolt
APART = 3.0  # mm: between two parts held together (paint, a washer drawn away)


PATTERN = 160  # rims of one width in one part (two to a hole): more is a grille


@dataclass
class Hole:
    part: Part3D
    centre: np.ndarray  # half way through the part
    axis: np.ndarray  # along the hole, its biggest component positive
    width: float  # mm: the diameter; of a slot, its narrow side
    slot: float = 0.0  # mm: how much longer than wide a slot is
    along: np.ndarray | None = None  # the long way of a slot
    start: float = 0.0  # where the hole begins and ends on its axis
    end: float = 0.0
    sink: float = 0.0  # mm: a countersink widens the hole to this diameter …
    sink_side: int = 0  # … at the end the axis points to (+1) or at the other (−1): the head of the screw lies in it

    @property
    def depth(self) -> float:
        return self.end - self.start

    def span(self, axis: np.ndarray) -> tuple[float, float]:
        """Where it begins and ends on another axis: a metre from the origin a quarter of a degree is 4 mm."""
        s = float(self.centre @ self.axis)
        a, b = (float((self.centre + self.axis * (e - s)) @ axis) for e in (self.start, self.end))
        return min(a, b), max(a, b)


def _loops(edges: np.ndarray, normals: np.ndarray):
    """The closed rings the edges make: (points, wall normals at them) each."""
    pts = edges.reshape(-1, 3)
    q = np.round((pts - pts.min(axis=0)) * 50).astype(np.int64)
    span = q.max(axis=0) + 1
    ids = np.unique((q[:, 0] * span[1] + q[:, 1]) * span[2] + q[:, 2], return_inverse=True)[1].reshape(-1, 2)
    n = int(ids.max()) + 1
    root = np.arange(n)
    # labels run along the edges until nothing changes: rings of a few dozen corners take a few rounds
    while True:
        low = np.minimum(root[ids[:, 0]], root[ids[:, 1]])
        new = root.copy()
        np.minimum.at(new, ids[:, 0], low)
        np.minimum.at(new, ids[:, 1], low)
        new = new[new]
        if np.array_equal(new, root):
            break
        root = new
    degree = np.bincount(ids.ravel(), minlength=n)
    ring_of = root[ids[:, 0]]
    order = np.argsort(ring_of, kind="stable")
    cuts = np.nonzero(np.diff(ring_of[order]))[0] + 1
    for group in np.split(order, cuts):
        if 6 <= len(group) <= 400 and (degree[ids[group].ravel()] == 2).all():
            yield edges[group], normals[group]


def _ring(edges: np.ndarray, normals: np.ndarray):
    """(centre, axis, width, slot, along, a cone goes on from it) of a round or slotted ring; None for any other shape."""
    p = edges[:, 0]
    middle = edges.mean(axis=1)
    c = (p.max(axis=0) + p.min(axis=0)) / 2
    _u, s, v = np.linalg.svd(p - p.mean(axis=0), full_matrices=False)
    axis = v[2]
    if np.abs((p - p.mean(axis=0)) @ axis).max() > 0.2:
        return None
    a, b = v[0], v[1]
    x, y = (p - c) @ a, (p - c) @ b
    c = c + a * (x.max() + x.min()) / 2 + b * (y.max() + y.min()) / 2
    x, y = (p - c) @ a, (p - c) @ b
    # the circle through the corners (least squares): the middle of a ring of few corners is not that of its box
    m = np.column_stack([2 * x, 2 * y, np.ones(len(x))])
    (dx, dy, k), *_rest = np.linalg.lstsq(m, x * x + y * y, rcond=None)
    round_ = float(np.sqrt(max(k + dx * dx + dy * dy, 0)))
    if np.abs(np.hypot(x - dx, y - dy) - round_).max() < max(0.012 * round_, 0.06):
        c = c + a * dx + b * dy
        width, slot = 2 * round_, 0.0
    else:
        half = float(np.abs(y).max())
        reach = float(np.abs(x).max()) - half
        if reach <= 0:
            return None
        off = np.hypot(np.maximum(np.abs(x) - reach, 0), y)
        if off.max() - off.min() > max(0.06 * half, 0.2):
            return None
        width, slot = 2 * half, 2 * reach
    side = np.abs(normals @ axis)  # of the two faces at each edge the one that runs along the axis is the wall
    wall = np.where((side[:, 0] < side[:, 1])[:, None], normals[:, 0], normals[:, 1])
    cone = side.min(axis=1).max() > 0.35  # a wall at a slant: the rim of a countersink
    if cone and (slot or side.min(axis=1).max() > 0.9):
        return None
    inward = np.einsum("ij,ij->i", wall, c - middle)
    if (inward > 0).mean() < 0.9:
        return None
    if axis[np.argmax(np.abs(axis))] < 0:
        axis = -axis
    return c, axis, width, slot, a, cone


def holes_of(part: Part3D) -> list[Hole]:
    if part.shape != "mesh" or not part.mesh:
        return []
    try:
        tri = np.asarray(part.mesh, dtype=float)
        if tri.ndim != 3 or tri.shape[1:] != (3, 3):
            return []
    except ValueError:
        return []
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
    edges, normals = surface.crease_edges(tri, n)
    if not len(edges):
        return []
    rings = [ring for e, m in _loops(edges, normals) if (ring := _ring(e, m)) is not None and SMALLEST <= ring[2] <= BIGGEST]
    # a perforated plate: hundreds of holes of one width are its pattern, no places for bolts
    count = Counter(round(r[2], 1) for r in rings)
    rings = [r for r in rings if count[round(r[2], 1)] <= PATTERN]
    sinks = [r for r in rings if r[5]]
    rings = [r for r in rings if not r[5]]
    out: list[Hole] = []
    used, taken = set(), set()  # rings, slanted rims that belong to a hole already
    for i, (c, axis, width, slot, along, _cone) in enumerate(rings):
        if i in used:
            continue
        # the other end of the hole: the nearest ring on the same line
        best = None
        for j in range(i + 1, len(rings)):
            d = rings[j][0] - c
            t = float(d @ axis)
            if j in used or abs(rings[j][1] @ axis) < 0.999 or np.linalg.norm(d - t * axis) > 0.6 or abs(t) < 0.2:
                continue
            if best is None or abs(t) < abs(best[1]):
                best = (j, t)
        if best is None or abs(best[1]) > (130 if width >= 17 else 60):
            continue  # it does not go through: a blind hole, the seat of a head
        j, t = best
        used.add(j)
        s = float(c @ axis)
        narrow = min((width, slot, along), (rings[j][2], rings[j][3], rings[j][4]), key=lambda r: r[0])
        out.append(Hole(part, c + axis * t / 2, axis, narrow[0], narrow[1], narrow[2] if narrow[1] else None, min(s, s + t), max(s, s + t)))
        if abs(width - rings[j][2]) > 1:  # wide at one end, narrow at the other: the whole hole is the seat of a flat head
            out[-1].sink = max(width, rings[j][2])
            out[-1].sink_side = (1 if t > 0 else -1) * (1 if rings[j][2] > width else -1)
        for k, (c2, axis2, wide, *_more) in enumerate(sinks):
            d = c2 - out[-1].centre
            along2 = float(d @ axis)
            if abs(axis2 @ axis) > 0.999 and np.linalg.norm(d - along2 * axis) < 0.6 and wide > narrow[0] + 1 and abs(along2) < 8 + abs(t) / 2:
                h = out[-1]
                h.sink, h.sink_side = max(h.sink, wide), 1 if along2 > 0 else -1
                at = float(c2 @ axis)
                h.start, h.end = min(h.start, at), max(h.end, at)  # the plate goes on to the rim
                taken.add(k)
    # thin sheet: the countersink goes right through, and there is a slant at both ends
    for i, (c, axis, width, _slot, _along, _cone) in enumerate(sinks):
        for j in range(i + 1, len(sinks)):
            d = sinks[j][0] - c
            t, other = float(d @ axis), sinks[j][2]
            if i in taken or j in taken or np.linalg.norm(d - t * axis) > 0.6 or not 0.2 < abs(t) < 15 or abs(width - other) < 1:
                continue
            taken |= {i, j}
            s = float(c @ axis)
            out.append(Hole(part, c + axis * t / 2, axis, min(width, other), 0.0, None, min(s, s + t), max(s, s + t), max(width, other),
                            (1 if t > 0 else -1) * (1 if other > width else -1)))
    return out


@dataclass
class Joint:
    """One place where a bolt goes: the holes behind one another."""

    holes: list[Hole]
    centre: np.ndarray = field(default_factory=lambda: np.zeros(3))

    def __post_init__(self):
        self.axis = self.holes[0].axis
        spans = [h.span(self.axis) for h in self.holes]
        self.start, self.end = min(s[0] for s in spans), max(s[1] for s in spans)
        spans.sort()
        self.apart = max((b[0] - a[1] for a, b in zip(spans, spans[1:])), default=0.0)  # mm of air between two of them
        self.width = min(h.width for h in self.holes)
        base = next((h for h in self.holes if not h.slot), self.holes[0]).centre  # a round hole tells where the bolt is
        self.centre = base + self.axis * ((self.start + self.end) / 2 - base @ self.axis)

    @property
    def off(self) -> float:
        """mm: how far the middles of the holes are from one line (along a slot does not count)."""
        worst = 0.0
        for h in self.holes:
            d = h.centre - self.centre
            d = d - (d @ self.axis) * self.axis
            if h.slot:
                t = float(d @ h.along)
                d = d - h.along * min(max(t, -h.slot / 2), h.slot / 2)
            worst = max(worst, float(np.linalg.norm(d)))
        return worst

    @property
    def grip(self) -> float:
        """mm: the thickness of what is held."""
        return self.end - self.start

    @property
    def parts(self) -> list[Part3D]:
        return list({id(h.part): h.part for h in self.holes}.values())


def joints(holes: list[Hole], off_line: float = OFF_LINE, apart: float = APART) -> list[Joint]:
    """The holes of different parts that are on one line (to `off_line` mm) and touch (to `apart` mm), as fastening points."""
    ways: list[tuple[np.ndarray, list[Hole]]] = []
    for h in holes:
        for axis, group in ways:
            if abs(axis @ h.axis) > 0.9995:
                group.append(h)
                break
        else:
            ways.append((h.axis, [h]))
    out = []
    for axis, group in ways:
        if len(group) < 2:
            continue
        a = np.eye(3)[int(np.argmin(np.abs(axis)))]
        a = np.cross(axis, a) / np.linalg.norm(np.cross(axis, a))
        b = np.cross(axis, a)
        at = np.array([(h.centre @ a, h.centre @ b) for h in group])
        reach = np.array([h.slot / 2 for h in group])
        spans = [h.span(axis) for h in group]
        left = set(range(len(group)))
        order = sorted(left, key=lambda i: spans[i][0])
        for i in order:
            if i not in left:
                continue
            chain = [i]
            left.discard(i)
            grown = True
            while grown:
                grown = False
                for j in sorted(left, key=lambda k: spans[k][0]):
                    end, start = max(spans[k][1] for k in chain), min(spans[k][0] for k in chain)
                    if spans[j][0] > end + apart or spans[j][1] < start - apart:
                        continue
                    if all(_on_line(at[j] - at[k], group[j], group[k], reach[j] + reach[k], a, b, off_line) for k in chain):
                        chain.append(j)
                        left.discard(j)
                        grown = True
                        break
            if len({id(group[k].part) for k in chain}) > 1:
                out.append(Joint([group[k] for k in sorted(chain, key=lambda k: spans[k][0])]))
    return out


def _on_line(d: np.ndarray, g: Hole, h: Hole, reach: float, a: np.ndarray, b: np.ndarray, off_line: float) -> bool:
    far = float(np.hypot(*d))
    if far <= off_line:
        return True
    if not reach or far > reach + off_line:
        return False
    way = g.along if g.slot >= h.slot else h.along  # a slot: anywhere along its long side
    u = np.array([way @ a, way @ b])
    u = u / (np.linalg.norm(u) or 1.0)
    return abs(float(d[0] * u[1] - d[1] * u[0])) <= off_line
