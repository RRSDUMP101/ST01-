"""Which way a part really goes in: found from the shapes, not guessed.

What can be slid out without running into anything can be fitted the same way back. For each part (or for the parts that
are fitted as one unit) the six directions are tried against everything that is already there, with a depth picture taken
along the direction: at every pixel of the part, is something in its way within the length it has to travel? A screw
comes out on the side of its head, a hinge pin along the hinge, a side panel outwards. numpy only.
"""

from __future__ import annotations

import numpy as np

from . import zbuffer
from .assembly3d import Part3D

SLACK = (1.0, 8.0)  # mm: parts drawn into one another by so little (a weld, a tight hole) are only touching: 15 % of the
#                      thinnest side of the part, within these
FREE = 0.05  # of the part's own picture: less than this in the way is a flaw of the drawing, not an obstacle
PIXELS = 160  # along the longest side of the part
AXES = {"+x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0), "+y": (0.0, 1.0, 0.0), "-y": (0.0, -1.0, 0.0), "+z": (0.0, 0.0, 1.0), "-z": (0.0, 0.0, -1.0)}


class Shapes:
    """The triangles and the box of every part, made when first asked for."""

    def __init__(self):
        self._tri: dict[int, np.ndarray] = {}
        self._box: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        self._held: list[Part3D] = []  # a part that is gone would give its id to another

    def tri(self, p: Part3D) -> np.ndarray:
        if id(p) not in self._tri:
            faces = p.mesh if p.shape == "mesh" else [f for f, _e in p.faces()]
            try:
                t = np.asarray(faces, dtype=float)
                if t.ndim != 3 or t.shape[1:] != (3, 3):
                    raise ValueError
            except ValueError:
                t = np.asarray([(f[0], f[k], f[k + 1]) for f in faces for k in range(1, len(f) - 1)], dtype=float).reshape(-1, 3, 3)
            self._tri[id(p)] = t
            self._held.append(p)
        return self._tri[id(p)]

    def box(self, p: Part3D) -> tuple[np.ndarray, np.ndarray]:
        if id(p) not in self._box:
            lo, hi = p.bounds()
            self._box[id(p)] = np.array(lo), np.array(hi)
            self._held.append(p)
        return self._box[id(p)]


def in_the_way(shapes: Shapes, unit: list[Part3D], there: list[Part3D], way: str, travel: float) -> float:
    """The share of the unit's picture (0 … 1) that would run into the parts that are there on `travel` mm that way."""
    e = np.array(AXES[way])
    axis = int(np.argmax(np.abs(e)))
    sign = e[axis]
    a, b = (axis + 1) % 3, (axis + 2) % 3
    lo = np.min([shapes.box(p)[0] for p in unit], axis=0)
    hi = np.max([shapes.box(p)[1] for p in unit], axis=0)
    slack = min(max(0.15 * float((hi - lo).min()), SLACK[0]), SLACK[1])
    from_lo, from_hi = lo.copy(), hi.copy()  # the room it sweeps through
    if sign > 0:
        from_hi[axis] += travel
    else:
        from_lo[axis] -= travel
    from_lo[axis] += slack
    from_hi[axis] -= slack
    near = [p for p in there if (shapes.box(p)[0] < from_hi).all() and (shapes.box(p)[1] > from_lo).all()]
    if not near:
        return 0.0
    grid = max(max(hi[a] - lo[a], hi[b] - lo[b]) / PIXELS, 0.4)
    w, h = int((hi[a] - lo[a]) / grid) + 2, int((hi[b] - lo[b]) / grid) + 2

    def picture(parts: list[Part3D], toward: float, limit: float | None = None) -> np.ndarray:
        buffer = zbuffer.new_buffer(w, h)
        for p in parts:
            t = shapes.tri(p)
            s = t[:, :, axis] * sign
            if limit is not None:
                keep = s.min(axis=1) < limit
                t, s = t[keep], s[keep]
            zbuffer.fill(buffer, w, h, np.stack(((t[:, :, a] - lo[a]) / grid + 1, (t[:, :, b] - lo[b]) / grid + 1, s * toward), axis=2))
        return buffer

    back = picture(unit, 1.0)  # the end of the unit that comes last
    mine = back != zbuffer.EMPTY
    if not mine.any():
        return 0.0
    end = (hi[axis] if sign > 0 else -lo[axis]) + travel
    front = picture(near, -1.0, end)  # what stands farthest that way, as far as the unit has to go
    both = mine & (front != zbuffer.EMPTY)
    hit = -zbuffer.depth_of(front[both]) > zbuffer.depth_of(back[both]) + slack
    return float(hit.sum()) / float(mine.sum())


def way_out(shapes: Shapes, units: list[tuple[list[Part3D], dict[str, str]]], there: list[Part3D], wanted: list[str], travel: float) -> tuple[str, float]:
    """The first of the wanted ways that is free; if none is, the one with the least in it: (way, share in the way).
    The ways are words ('out', 'back', 'up' …) that each unit turns into an axis of its own: what is on the left and what
    is on the right of the vehicle are fitted alike."""
    best = ("", 2.0)
    for way in wanted:
        share = sum(in_the_way(shapes, unit, there, axes[way], travel) for unit, axes in units) / len(units)
        if share < FREE:
            return way, share
        if share < best[1] - 0.02:
            best = (way, share)
    return best


def along(shapes: Shapes, p: Part3D) -> list[str]:
    """The ways a screw, bolt or pin can go: along its own axis. One with a head comes out on the side of the head; a
    plain pin either way. Nothing for a washer or a nut, which has no long side."""
    lo, hi = shapes.box(p)
    size = hi - lo
    axis = int(np.argmax(size))
    a, b = (axis + 1) % 3, (axis + 2) % 3
    if size[axis] < 1.3 * max(size[a], size[b]):
        return []
    pts = shapes.tri(p).reshape(-1, 3)
    r = np.hypot(pts[:, a] - (lo[a] + hi[a]) / 2, pts[:, b] - (lo[b] + hi[b]) / 2)
    end = 0.18 * size[axis]
    low, high = r[pts[:, axis] < lo[axis] + end].max(initial=0.0), r[pts[:, axis] > hi[axis] - end].max(initial=0.0)
    name = "xyz"[axis]
    if high > 1.25 * low:
        return [f"+{name}"]
    if low > 1.25 * high:
        return [f"-{name}"]
    return [f"+{name}", f"-{name}"]
