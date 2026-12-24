"""ภาพจำลองเสมือนจริง of a part for the PC: the 3D model of the part (core/part_sim.py) photographed on the floor of the workshop
(core/still_room.py) - the same picture the phones draw with their graphics card (js/sim/), here worked out with numpy, so it
looks the same on every PC. Whoever shows it says that it is not a photo.

A picture: which triangle is seen in every pixel, how much of the light of the hall gets there past the part itself (one small
shadow map for each direction the light comes from), what the steel mirrors, the floor with the shadow on it, and what a camera
makes of all that."""

from __future__ import annotations

import io
import math
import os
import re
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

import numpy as np

from . import still_room as room
from .still_room import mix, smooth

F = np.float32
SIZE = (704, 320)  # wider than the part needs: a card shows as much of the floor beside it as there is room for
BIG = (2240, 1400)  # to look at closely
FRAME = 1.5  # width / height of the middle of the picture, where the part is
STYLE = "2"  # changes when the pictures are drawn another way
FLOOR_TONE = (121, 119, 114)  # about the floor of the pictures, for the edges beside one
LIGHTS = 128  # directions the light comes from
TURNS = 4  # in a picture drawn twice as big each of the four pixels that become one takes every fourth of them
TILE = 208  # pixels of a shadow map
CHUNK = 60_000

# finish → what it mirrors + roughness, its own colour + bumps, streaks clouds specks pattern (as in js/sim/stage.js)
PAINTED, CHECKER, HOLES, ZINC, RUST = 1, 2, 3, 4, 5
LOOKS = {
    "mill": ((.272, .287, .288, .385), (.014, .023, .030, .5), (.42, .75, .45, 0)),
    "steel": ((.375, .378, .372, .49), (.034, .035, .035, .5), (.60, .45, .25, 0)),
    "machined": ((.47, .468, .455, .38), (.03, .03, .03, .5), (.38, .25, .10, 0)),
    "zinc": ((.45, .447, .42, .38), (.03, .03, .026, .4), (.20, .50, .25, ZINC)),
    "paint": ((.03, .032, .034, .42), (.040, .046, .052, .2), (.05, .10, .10, PAINTED)),
    "primer": ((.040, .036, .034, .50), (.105, .030, .021, .8), (.20, .90, .70, 0)),
    "olive": ((.046, .044, .034, .36), (.036, .035, .017, .5), (.15, .80, .50, 0)),
    "stainless": ((.56, .55, .53, .27), (.02, .02, .02, .2), (.80, .06, .05, 0)),
    "alu": ((.74, .745, .75, .38), (.04, .04, .04, .3), (.70, .20, .10, 0)),
    "checker": ((.255, .268, .270, .42), (.020, .028, .034, .5), (.20, .65, .50, CHECKER)),
    "mesh": ((.19, .21, .22, .42), (.022, .026, .029, .5), (.30, .50, .40, HOLES)),
    "weld": ((.27, .262, .25, .54), (.05, .046, .042, 1.6), (.20, 1.10, .80, 0)),
    "rubber": ((.045, .045, .045, .52), (.030, .030, .031, .9), (.05, .50, .60, 0)),
    "rust": ((.04, .034, .03, .80), (.120, .048, .022, 1.0), (.25, 1.30, .80, RUST)),
}
SHEET = {"mill", "steel", "stainless", "alu", "checker", "mesh", "rust"}  # their narrow sides are cuts of a laser or a saw
CREASE, FLAT = math.cos(math.radians(38)), math.cos(math.radians(.8))


def _look(finish: str, text: str):
    own = LOOKS.get(finish, LOOKS["mill"])
    if finish in ("checker", "mesh"):  # they come in other metals too
        metal = LOOKS["alu"] if re.search(r"\bAL\b|alu|อลู|อะลู", text, re.I) else \
            LOOKS["stainless"] if re.search(r"\bSUS|stainless|สแตนเลส|\b(201|304|316)\b", text, re.I) else None
        if metal:
            return metal[0], metal[1], (*metal[2][:3], own[2][3])
    return own


# ---- the part ----------------------------------------------------------------------------------------------------------------------
class _Surface:
    """Triangles of all bodies: corners, normals that are smooth over bends and round holes and sharp at creases, the sides that
    were cut, the axis the steel was rolled along, how far the corners are from the outer edges."""

    def __init__(self, parts, t: float):
        got = [g for i, (mesh, finish) in enumerate(parts) if len(mesh.f) and (g := _body(mesh, finish if finish in LOOKS else "mill", t, i))]
        if not got:
            raise ValueError("nothing to draw")
        self.p, self.n, self.flat, self.cut, self.axis, self.rim, self.finish, self.body, self.closed = (
            np.concatenate([g[k] for g in got]) for k in range(9))
        self.low, self.high = self.p.min((0, 1)), self.p.max((0, 1))
        self.size, self.mid = self.high - self.low, (self.high + self.low) / 2
        a, b = self.p[:, 1] - self.p[:, 0], self.p[:, 2] - self.p[:, 0]
        n = np.cross(a, b)
        two = (n * n).sum(1)[:, None]
        self.across = np.stack([np.cross(b, n) / two, np.cross(n, a) / two], 1).astype(F)  # place on the triangle: weights of corners 2, 3
        # how strongly it is bent, 1/mm: > 0 outer side of a bend
        self.bend = (((self.n[:, 1] - self.n[:, 0]) * self.across[:, 0]).sum(1) + ((self.n[:, 2] - self.n[:, 0]) * self.across[:, 1]).sum(1))


def _groups(count: int, one, two) -> np.ndarray:
    """A number for each thing, the same for all that are joined by the pairs one-two."""
    at = np.arange(count)
    while True:
        low = np.minimum(at[one], at[two])
        new = at.copy()
        np.minimum.at(new, at[one], low)
        np.minimum.at(new, at[two], low)
        while not np.array_equal(new, new[new]):
            new = new[new]
        if np.array_equal(new, at):
            return at
        at = new


def _body(mesh, finish: str, t: float, number: int):
    v, f = np.asarray(mesh.v, float), np.asarray(mesh.f, int)
    _u, first, same = np.unique(np.round(v * 10).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    v, f = v[first], same.reshape(-1)[f]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    if not len(f):
        return None
    normal = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    double = np.linalg.norm(normal, axis=1)
    keep = double > 1e-5
    f, normal, area = f[keep], normal[keep] / double[keep, None], double[keep] / 2
    n = len(f)
    if not n:
        return None
    # edges and the faces beside them
    ends = np.sort(np.stack([f, np.roll(f, -1, 1)], -1).reshape(-1, 2), 1)  # edge k of face i: corners k, k + 1
    keys, edge, count = np.unique(ends[:, 0] * (len(v) + 1) + ends[:, 1], return_inverse=True, return_counts=True)
    edge = edge.reshape(-1)
    order = np.argsort(edge, kind="stable")
    start = np.concatenate([[0], np.cumsum(count)[:-1]])
    a, b = order[start] // 3, order[np.minimum(start + 1, len(order) - 1)] // 3
    pair = count == 2
    cos = np.where(pair, (normal[a] * normal[b]).sum(1), -1.0)
    slot = order[np.minimum(start + 1, len(order) - 1)]
    far = f[slot // 3, (slot + 2) % 3]  # the corner of b that is not on the edge: behind the plane of a = an outer edge
    behind = ((v[far] - v[f[a, 0]]) * normal[a]).sum(1) <= 1e-6
    crease = np.where(cos > CREASE, 0, np.where(~pair | behind, 1, 2))
    long = np.linalg.norm(v[keys // (len(v) + 1)] - v[keys % (len(v) + 1)], axis=1)
    level, soft = pair & (cos > FLAT), pair & (cos > CREASE)
    plane, group = _groups(n, a[level], b[level]), _groups(n, a[soft], b[soft])
    plane_area = np.bincount(plane, area, n)[plane]
    border = np.bincount(np.repeat(group, 3), np.where(crease[edge] > 0, long[edge], 0), n)[group]
    width = np.where(border > 0, 2 * np.bincount(group, area, n)[group] / np.maximum(border, 1e-9), np.inf)
    cut = (width < (t * 1.35 + .4 if t > 0 else 5)) if finish in SHEET else np.zeros(n, bool)
    # normal of a corner: of the planes around it that go on smoothly, the big ones count more
    corner = f.reshape(-1)
    by = np.argsort(corner, kind="stable")
    many = np.bincount(corner, minlength=len(v))
    begin = np.concatenate([[0], np.cumsum(many)[:-1]])
    reps = many[corner]
    mine = np.repeat(np.arange(3 * n), reps)
    around = by[begin[corner][mine] + np.arange(len(mine)) - np.repeat(np.cumsum(reps) - reps, reps)] // 3
    ok = (normal[mine // 3] * normal[around]).sum(1) >= CREASE
    mine, around = mine[ok], around[ok]
    _k, once = np.unique(mine * n + plane[around], return_index=True)
    mine, around = mine[once], around[once]
    weight = plane_area[around] ** 2
    corners = np.stack([np.bincount(mine, normal[around, k] * weight, 3 * n) for k in range(3)], -1)
    corners = (corners / np.maximum(np.linalg.norm(corners, axis=1), 1e-12)[:, None]).reshape(n, 3, 3)
    # the axis the streaks run along: the long side; on a round face the side its normal stays the same on, on a cut across the sheet
    span = np.argsort(-(v.max(0) - v.min(0)), kind="stable")
    axis = np.where(np.abs(normal[:, span[0]]) < .75, span[0], span[1])
    p = v[f]
    side = np.roll(p, -1, 1) - p
    length = np.linalg.norm(side, axis=2)
    turn = np.linalg.norm(np.roll(corners, -1, 1) - corners, axis=2)
    score = np.where(cut[:, None], np.abs(length - np.where(np.isfinite(width), width, 0)[:, None]), turn / length + 1e-4 / length)
    best = np.abs(side[np.arange(n), score.argmin(1)]).argmax(1)
    curved = (1 - (corners * normal[:, None]).sum(2)).max(1) > 1e-4
    axis = np.where(cut | curved, best, axis)
    # distance of each corner from the three sides, only for those that are outer edges
    rim = np.full((n, 3, 3), 1e5)
    outer = crease[edge].reshape(n, 3) == 1
    high = 2 * area[:, None] / length
    for k in range(3):
        for c in range(3):
            rim[:, c, k] = np.where(outer[:, k], np.where(c == (k + 2) % 3, high[:, k], 0), 1e5)
    closed = (count == 1).sum() <= .03 * len(count)
    names = list(LOOKS)
    return (p.astype(F), corners.astype(F), normal.astype(F), cut, axis.astype(np.int32), rim.astype(F),
            np.full(n, names.index(finish)), np.full(n, number % 250), np.full(n, closed))


# ---- which triangle is seen where --------------------------------------------------------------------------------------------------------
def _raster(x, y, near, W: int, H: int, room_for: int = 2_500_000):
    """x, y (n, 3): corners in pixels; near (n, 3): bigger = nearer, straight over the picture.
    → (triangle of every pixel or -1, how near), flat arrays of W x H."""
    seen, which = np.full(W * H, -np.inf, F), np.full(W * H, -1, np.int32)
    top = np.maximum(np.ceil(y.min(1) - .5), 0).astype(np.int64)
    rows = np.maximum(np.minimum(np.floor(y.max(1) - .5), H - 1).astype(np.int64) - top + 1, 0)
    tri = np.repeat(np.arange(len(x)), rows)
    if not len(tri):
        return which, seen
    row = top[tri] + np.arange(len(tri)) - np.repeat(np.cumsum(rows) - rows, rows)
    line = row + .5
    left, right = np.full(len(tri), np.inf), np.full(len(tri), -np.inf)
    for a, b in ((0, 1), (1, 2), (2, 0)):  # where the row enters and leaves the triangle
        ya, yb, xa, xb = y[tri, a], y[tri, b], x[tri, a], x[tri, b]
        cross = (ya <= line) != (yb <= line)
        at = np.where(cross, xa + (line - ya) * (xb - xa) / np.where(cross, yb - ya, 1), np.nan)
        left, right = np.fmin(left, at), np.fmax(right, at)
    first = np.maximum(np.ceil(np.where(np.isfinite(left), left, W) - .5), 0).astype(np.int64)
    count = np.maximum(np.minimum(np.ceil(np.where(np.isfinite(right), right, 0) - .5) - 1, W - 1).astype(np.int64) - first + 1, 0)
    some = count > 0
    tri, row, line, first, count = tri[some], row[some], line[some], first[some], count[some]
    # how near, straight over each triangle
    x1, y1, x2, y2 = x[:, 1] - x[:, 0], y[:, 1] - y[:, 0], x[:, 2] - x[:, 0], y[:, 2] - y[:, 0]
    det = x1 * y2 - x2 * y1
    det = np.where(np.abs(det) < 1e-9, np.inf, det)
    n1, n2 = near[:, 1] - near[:, 0], near[:, 2] - near[:, 0]
    dx, dy = (n1 * y2 - n2 * y1) / det, (n2 * x1 - n1 * x2) / det
    low, high = near.min(1), near.max(1)
    begin = near[tri, 0] + (line - y[tri, 0]) * dy[tri] + (first + .5 - x[tri, 0]) * dx[tri]
    ends = np.cumsum(count)
    s = 0
    while s < len(tri):
        e = max(s + 1, int(np.searchsorted(ends, (ends[s - 1] if s else 0) + room_for, side="right")))
        c, span = count[s:e], np.repeat(np.arange(s, e), count[s:e])
        run = np.arange(len(span)) - np.repeat(np.cumsum(c) - c, c)
        t = tri[span]
        at = row[span] * W + first[span] + run
        z = np.clip(begin[span] + run * dx[t], low[t], high[t]).astype(F)
        np.maximum.at(seen, at, z)
        win = z == seen[at]
        which[at[win]] = t[win]
        s = e
    return which, seen


# ---- the camera ----------------------------------------------------------------------------------------------------------------------------
def _axes(yaw: float, pitch: float) -> np.ndarray:
    """right, up, forward of a camera that stands at `yaw` around the part and `pitch` above the floor."""
    cp, sp, cy, sy = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw)
    return np.array([(-sy, cy, 0), (-sp * cy, -sp * sy, cp), (-cp * cy, -cp * sy, -sp)])


def _fit(q: np.ndarray, kx: float, ky: float) -> tuple[float, float, float]:
    """The nearest place that sees every point; q: the points along right, up, forward; kx, ky: half a picture at distance 1."""
    a, b = (q[:, 0] - kx * q[:, 2]).max(), (-q[:, 0] - kx * q[:, 2]).max()
    c, d = (q[:, 1] - ky * q[:, 2]).max(), (-q[:, 1] - ky * q[:, 2]).max()
    return (a - b) / 2, (c - d) / 2, min(-(a + b) / (2 * kx), -(c + d) / (2 * ky))


def _hull_area(p: np.ndarray) -> float:
    pts = sorted(map(tuple, p.tolist()))

    def half(points):
        h: list = []
        for q in points:
            while len(h) > 1 and (h[-1][0] - h[-2][0]) * (q[1] - h[-2][1]) - (h[-1][1] - h[-2][1]) * (q[0] - h[-2][0]) <= 0:
                h.pop()
            h.append(q)
        return h[:-1]

    h = half(pts) + half(pts[::-1])
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(h, h[1:] + h[:1]))) / 2


class _Camera:
    """Frames the part as people photograph one: all of it, long thin parts across the corner of the picture."""

    def __init__(self, s: _Surface, aspect: float):
        framed = min(aspect, FRAME)
        k = np.arange(90)
        z = 1 - (2 * k + 1) / 90
        r, a = np.sqrt(1 - z * z), k * 2.399963
        spots = np.unique(s.p.reshape(-1, 3), axis=0)
        points = spots[np.unique((spots @ np.stack([r * np.cos(a), r * np.sin(a), z]).astype(F)).argmax(0))].astype(float)
        long, wide, high = s.size
        big = max(*s.size, 1)
        self.fov = 24 + 21 * min(1, max(0, math.log(big / 110) / math.log(10)))  # small parts are photographed closer
        ky = math.tan(math.radians(self.fov) / 2)
        kx = ky * framed
        tall = high / max(1, min(long, wide))  # a box or a bracket is seen from lower down than a plate
        steep = 33 if tall > .9 else 39 if tall > .35 else 46
        best = None
        for yaw in range(12, 59, 4):
            for lift in (-5, 0, 5):
                y, pitch = math.radians(-90 - yaw), math.radians(steep + lift)
                q = points @ _axes(y, pitch).T
                at = _fit(q, kx * .9, ky * .9)
                far = q[:, 2] - at[2]
                share = _hull_area(np.stack([(q[:, 0] - at[0]) / (far * kx), (q[:, 1] - at[1]) / (far * ky)], -1)) / 4
                score = math.sqrt(share) * (1 - abs(yaw - 30) * .0035 - abs(lift) * .004)
                if best is None or score > best[0]:
                    best = (score, y, pitch, share)
        _score, self.yaw, pitch, self.share = best
        margin = min(.86, max(.66, .86 * math.sqrt(.27 / max(.05, self.share))))  # some floor around a compact part
        self.axes = _axes(self.yaw, pitch)
        q = points @ self.axes.T
        x, y, back = _fit(q, kx * margin, ky * margin)
        middle = float(self.axes[2] @ s.mid)
        distance = max(middle - back, big * .15)
        self.eye = self.axes[0] * x + self.axes[1] * y + self.axes[2] * (middle - distance)
        self.eye[2] = max(self.eye[2], big * .02 + 8)
        self.kx, self.ky = ky * aspect, ky
        self.share *= framed / aspect

    def project(self, p, W: int, H: int):
        q = (p - self.eye) @ self.axes.T
        far = q[..., 2]
        return (q[..., 0] / (far * self.kx) * .5 + .5) * W, (.5 - q[..., 1] / (far * self.ky) * .5) * H, 1 / far

    def rays(self, col, row, W: int, H: int) -> np.ndarray:
        """Directions through the middle of the pixels, one unit long along the way the camera looks."""
        x, y = ((col + .5) / W * 2 - 1) * self.kx, (1 - (row + .5) / H * 2) * self.ky
        return (x[:, None] * self.axes[0] + y[:, None] * self.axes[1] + self.axes[2]).astype(F)


# ---- the light that gets to a place ----------------------------------------------------------------------------------------------------------
class _Shadows:
    def __init__(self, s: _Surface, hall: room.Hall, lights: int):
        self.dirs, self.weight = hall.directions(lights)
        self.maps, self.views = [], []
        long = int(np.argmax(s.size))
        solid = bool(s.closed.all())
        for d in self.dirs.astype(float):
            a = np.eye(3)[long]
            if abs(a @ d) > .97:
                a = np.eye(3)[0 if long == 2 else 2]
            a = a - d * (a @ d)
            a /= np.linalg.norm(a)
            rows = []
            for v in (a, np.cross(d, a)):
                low, high = np.minimum(v * s.low, v * s.high).sum(), np.maximum(v * s.low, v * s.high).sum()
                pad = (high - low) * 1.6 / TILE + .4
                low, high = low - pad, high + pad
                rows.append(np.append(v, -low) / (high - low))
            view = np.stack(rows)
            p = s.p[(s.flat @ d.astype(F)) < 0] if solid else s.p  # the far sides of a closed body throw its shadow
            q = p @ view[:, :3].T + view[:, 3]
            _w, near = _raster(q[..., 0] * TILE, q[..., 1] * TILE, p @ d, TILE, TILE)
            self.maps.append(near)
            self.views.append(view.astype(F))

    def open(self, i: int, p, slack, dice) -> np.ndarray:
        """Does light number i get to the places p? dice: random (n, 2), softens the border of the shadow by a pixel."""
        view = self.views[i]
        q = (p @ view[:, :3].T + view[:, 3]) * F(TILE) + dice
        at = np.clip(q, 0, TILE - 1).astype(np.int32)
        return self.maps[i].take(at[:, 1] * TILE + at[:, 0]) <= p @ self.dirs[i] + slack


class _Shade:
    """How much of the light of the hall gets to the floor around the part."""

    def __init__(self, s: _Surface, shadows: _Shadows):
        pad = min(1500, s.size[2] * 2.4 + 24 + min(s.size[0], s.size[1]) * .12)
        self.mid, self.half = s.mid[:2].astype(F), (s.size[:2] / 2 + pad).astype(F)
        k = math.sqrt(200 * 150 / (self.half[0] * self.half[1]))
        self.w, self.h = (int(np.clip(round(v * k), 64, 480)) for v in self.half)
        x = (np.arange(self.w, dtype=F) + F(.5)) / self.w * 2 - 1
        y = (np.arange(self.h, dtype=F) + F(.5)) / self.h * 2 - 1
        x, y = np.meshgrid(x, y)
        p = np.stack([x.ravel() * self.half[0] + self.mid[0], y.ravel() * self.half[1] + self.mid[1], np.zeros(x.size, F)], -1)
        dice = np.random.Generator(np.random.PCG64(5)).random((len(p), 2), dtype=F) - F(.5)
        got, everything = np.zeros(len(p), F), 0.0
        for i in range(len(shadows.dirs)):
            w = shadows.weight[i] * shadows.dirs[i, 2]
            got += w * shadows.open(i, p, F(.4), dice)  # .4 mm: no light under a plate
            everything += w
        self.map = _blur((got / F(everything)).reshape(self.h, self.w))

    def at(self, x, y) -> np.ndarray:
        tx, ty = (x - self.mid[0]) / self.half[0], (y - self.mid[1]) / self.half[1]
        u, v = np.clip((tx * F(.5) + F(.5)) * self.w - F(.5), 0, self.w - 1.001), np.clip((ty * F(.5) + F(.5)) * self.h - F(.5), 0, self.h - 1.001)
        i, j = u.astype(np.int32), v.astype(np.int32)
        fx, fy, flat = (u - i).astype(F), (v - j).astype(F), self.map.ravel()
        k = j * self.w + i
        s = mix(mix(flat.take(k), flat.take(k + 1), fx), mix(flat.take(k + self.w), flat.take(k + self.w + 1), fx), fy)
        return mix(1, s, smooth(1, .88, np.maximum(np.abs(tx), np.abs(ty)))).astype(F)


def _blur(a: np.ndarray) -> np.ndarray:
    for axis in (0, 1):
        b = np.pad(a, [(1, 1) if k == axis else (0, 0) for k in (0, 1)], mode="edge")
        cut = [slice(None)] * 2
        one, two, three = ([*cut] for _ in range(3))
        one[axis], two[axis], three[axis] = slice(0, -2), slice(1, -1), slice(2, None)
        a = b[tuple(one)] * F(.25) + b[tuple(two)] * F(.5) + b[tuple(three)] * F(.25)
    return a


# ---- steel in the light ------------------------------------------------------------------------------------------------------------------------
def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _unit(a):
    return a / np.sqrt(np.maximum(_dot(a, a), F(1e-12)))[:, None]


class _Steel:
    """The light that comes from the part to the camera, as PART_FRAG of the phones."""

    def __init__(self, s: _Surface, camera: _Camera, hall, shadows, shade, looks: list, millimetre: float, dice):
        self.s, self.eye, self.hall, self.shadows, self.shade = s, camera.eye.astype(F), hall, shadows, shade
        self.f0, self.kd, self.how = (np.array([look[k] for look in looks], F) for k in range(3))
        self.pixel, self.dice = millimetre, dice  # size of a pixel at a distance of 1
        wide = math.sqrt(s.size[0] * s.size[1])
        self.large = min(1, max(0, (wide - 450) / 900))
        self.metal = room.metal()

    def light(self, tri, ray, first: int = 0, step: int = 1):
        """tri: triangle of each pixel, ray: through it; first, step: which of the directions of the light are used.
        → (n, 3) light, how much of the pixel is a hole."""
        s, large = self.s, self.large
        n = len(tri)
        flat = s.flat.take(tri, axis=0)
        a = s.p[:, 0].take(tri, axis=0)
        far = _dot(flat, a - self.eye) / np.minimum(_dot(flat, ray), F(-1e-6))
        P = self.eye + ray * far[:, None]
        d = P - a
        w1 = np.clip(_dot(d, s.across[:, 0].take(tri, axis=0)), 0, 1)
        w2 = np.clip(_dot(d, s.across[:, 1].take(tri, axis=0)), 0, 1)
        weights = np.stack([1 - w1 - w2, w1, w2], -1)
        N = _unit(np.einsum("ij,ijk->ik", weights, s.n.take(tri, axis=0)))
        rim = np.einsum("ij,ijk->ik", weights, s.rim.take(tri, axis=0)).min(1)
        V = -_unit(ray)
        nv = _dot(N, V)
        low = nv < .02
        if low.any():
            N = np.where(low[:, None], _unit(N + V * (F(.02) - nv)[:, None]), N)
            nv = np.maximum(nv, F(.02))
        Ng, calm = N, smooth(0, .30, nv)
        px = far * self.pixel / np.sqrt(np.maximum(nv, F(.15)))  # millimetres in a pixel
        kind = s.finish.take(tri)
        f0, kd, how = self.f0.take(kind, axis=0), self.kd.take(kind, axis=0), self.how.take(kind, axis=0)
        cut = s.cut.take(tri)
        streaky, cloudy, specky, pattern = how[:, 0], how[:, 1], how[:, 2], how[:, 3]

        # the steel textures, laid on from the side the face looks to; the streaks run along the axis of the face
        axis, every = s.axis.take(tri), np.arange(n)
        ib, ic = (axis + 1) % 3, (axis + 2) % 3
        nb, nc = np.abs(N[every, ib]) ** 3, np.abs(N[every, ic]) ** 3
        dice = self.dice.take(every % len(self.dice), axis=0)
        other = dice[:, 0] < nb / np.maximum(nb + nc, 1e-6)
        u, v = P[every, axis], np.where(other, P[every, ic], P[every, ib])
        body = s.body.take(tri).astype(F)
        ou, ov = body * F(.37) + F(.13), body * F(.61) + F(.29)
        lift = other * F(.41)
        q = [mix(k, m, large) for k, m in ((1250, 5200), (330, 1150), (900, 1700))]
        qu, qv, qs = np.where(cut, F(1 / 90), F(1 / 260)), np.where(cut, F(1 / 46), F(1 / 120)), 0
        take = self.metal.at
        big = take(u / q[0] + ou + lift, v / q[1] + ov + lift, px / (q[0] * q[1]) ** .5, dice[:, 1])
        middle = take(v / q[2] + ov + lift, u / q[2] + ou + lift, px / q[2], dice[:, 1])
        small = take(u * qu + ou * 3 + lift, v * qv + ov * 3 + lift, px * np.sqrt(qu * qv), dice[:, 1])
        del qs
        cloud, tone = (middle[:, 0] - F(.5)) * F(1.5) + (small[:, 0] - F(.5)) * F(.5), (big[:, 0] - F(.5)) * 2
        streak = (big[:, 1] - F(.5)) * F(.9) + (small[:, 1] - F(.5)) * F(.9)
        speck = np.maximum(small[:, 2] * smooth(.35, .75, small[:, 0] + middle[:, 0] * F(.4)) * F(.9), middle[:, 2] ** 2 * F(.35))
        scratch = np.maximum(small[:, 3], big[:, 3] * F(.5))
        bent = s.bend.take(tri) * F(.7)

        rough = f0[:, 3].copy()
        F0, own = f0[:, :3].copy(), kd[:, :3].copy()
        dull = smooth(.12, .06, f0[:, 1])  # paint, primer, rubber: no bare steel
        F0 *= np.maximum(F(.2), 1 + cloud * cloudy * F(.45) + streak * streaky * F(.42))[:, None]
        for amount, tint in ((tone, (1.13, 1.0, .84)), (-tone, (.88, 1.0, 1.10))):  # straw-brown and blue areas of the scale
            F0 *= mix(F(1), np.array(tint, F), np.clip(amount * cloudy * F(.9), 0, 1)[:, None])
        own *= (1 + cloud * cloudy * F(.6) + streak * streaky * F(.4))[:, None]
        rough = np.clip(rough - cloud * cloudy * F(.10) + streak * streaky * F(.05), .06, 1)
        # the outer side of a bend is stretched and rubbed: lighter and duller; dirt stays in the inner corner
        outer, inner = smooth(.05, .14, bent) * streaky, smooth(.04, .14, -bent)
        F0 = mix(F0, np.array([.53, .53, .515], F) * (F(.7) + F(.6) * small[:, 1:2]), outer[:, None] * F(.85))
        rough = mix(rough, F(.47), outer) + inner * F(.12)
        F0 *= (1 - inner * F(.35))[:, None]
        # hands, oil and dust: areas with less gloss; grime and dust on paint
        dim = smooth(.02 - large * .25, .30 + large * .35, (middle[:, 0] - F(.5)) + (small[:, 0] - F(.5)) * F(.8) - tone * F(.12)) * cloudy
        rough = np.minimum(rough + dim * F(.11), 1)
        own += (dim * F(.008))[:, None]
        own *= 1 - (dull * np.clip(F(.18) + cloud * F(.8) + tone * F(.35), 0, .6))[:, None]
        dust = dull * smooth(.55, .95, Ng[:, 2]) * np.clip(F(.05) + (small[:, 0] - F(.5)) * F(.35) + (middle[:, 0] - F(.5)) * F(.3), 0, .22)
        own = mix(own, np.array([.20, .185, .165], F), dust[:, None])
        spots = speck * specky
        F0 = mix(F0, np.array([.055, .045, .04], F), spots[:, None] * F(.8))
        own = mix(own, np.array([.105, .062, .036], F), spots[:, None] * F(.7))
        rough = mix(rough, F(.75), spots * F(.8))
        F0 = mix(F0, np.array([.52, .51, .49], F), (scratch * streaky * F(.30))[:, None])
        # sheet is never quite flat, streaks break up the glare
        U, B, C = (np.zeros((n, 3), F) for _ in range(3))
        U[every, axis], B[every, ib], C[every, ic] = 1, 1, 1
        T = _unit(U - Ng * _dot(U, Ng)[:, None] + F(1e-4))
        S = np.cross(Ng, T)
        lean = np.stack([(big[:, 0] - F(.5)) * F(.040), (middle[:, 0] - F(.5)) * F(.045) + streak * streaky * F(.034)], -1) * F(1 - large * .82)
        t = max(self.s.size.min(), .5) if self.s.size.min() < 12 else 3.0
        wavy = .011 * min(1, math.sqrt(s.size[0] * s.size[1]) / 1200) * max(.25, min(1.6, 2.5 / t))
        wx, wy = (u + ou * 900) * F(.00628), (v + ov * 900) * F(.00628)
        waves = np.stack([np.sin(wx * F(1.1) + wy * F(.7) + F(1.4) * np.sin(wy * F(.9) + wx * F(.3))) * F(.65)
                          + np.sin(wx * F(2.3) - wy * F(1.6) + 4) * F(.35),
                          np.sin(wy * F(1.9) + wx * F(.5) + F(2.7) + F(1.2) * np.sin(wx * F(.8))) * F(.65)
                          + np.sin(wy * F(3.4) + wx * F(1.2) + F(.6)) * F(.35)], -1)
        lean += waves * F(wavy) * (kd[:, 3:4] * F(1.6) + F(.2))
        lean += (small[:, :2] - F(.5)) * F(.045) * kd[:, 3:4] * F(1 - large * .5)
        N = _unit(N + (T * lean[:, :1] + S * lean[:, 1:]) * calm[:, None])
        if cut.any():  # laser cut: fine grooves across the sheet, a thin burnt skin, brighter than the scale
            g, e = (small[cut, 1] - F(.5)) * 2, (small[cut, 0] - F(.5)) * 2
            F0[cut] = mix(np.array([.36, .35, .335], F), np.array([.23, .195, .16], F), np.clip(F(.45) + e * F(.45) + g * F(.15), 0, 1)[:, None]) \
                * (1 + g * F(.20))[:, None]
            own[cut], rough[cut] = (.030, .026, .022), np.clip(F(.40) + g * F(.06), .2, .8)
            G, b, c = Ng[cut], B[cut], C[cut]
            N[cut] = _unit(G + (b * (1 - np.abs(_dot(G, b)))[:, None] + c * (1 - np.abs(_dot(G, c)))[:, None]) * (g * F(.12) * calm[cut])[:, None])
        hole = np.zeros(n, F)
        self._patterns(pattern, P, Ng, N, F0, own, rough, px, cut, cloud, tone, speck, small, u, v, hole)
        # the outer edges are rubbed bright; paint is chipped, not rubbed
        wide = np.maximum(F(.55), px * F(.75))
        worn = smooth(1.4, 0, rim / wide) * np.minimum(1, F(.55) / wide) * (pattern < 4.5) * (F(.55) + F(.9) * small[:, 0])
        worn *= mix(smooth(.62, .80, small[:, 0]) * F(.5), F(1), smooth(.10, .16, f0[:, 1]))
        F0 = mix(F0, np.array([.46, .45, .43], F), np.clip(worn * F(.7), 0, .7)[:, None])
        rough = mix(rough, F(.36), worn * F(.6))

        # the light of the hall from every direction, with the shadow the part throws on itself
        R = N * (2 * _dot(N, V))[:, None] - V
        place = P + Ng * F(.15)
        lit, seen, total = np.zeros(n, F), np.zeros(n, F), np.full(n, 1e-4, F)
        jitter = dice[:, 2:4] - F(.5)
        for i in range(first, len(self.shadows.dirs), step):
            to = self.shadows.dirs[i]
            ng, view = Ng @ to, self.shadows.views[i]
            way = np.exp(F(14) * (R @ to - 1))
            A, D = view[0, :3], view[1, :3]
            slack = np.minimum((np.abs(Ng @ A) / (A @ A) + np.abs(Ng @ D) / (D @ D)) * F(.8) / (TILE * np.maximum(ng, F(1e-3))), 14)
            v_ = self.shadows.open(i, place, slack, jitter) & (ng > 0)
            lit += self.shadows.weight[i] * np.maximum(N @ to, 0) * v_
            seen += way * v_
            total += way
        lit *= step
        open_ = (seen / total)[:, None]
        under = self.shade.at(P[:, 0] + N[:, 0] * np.maximum(P[:, 2], 4) * F(.8), P[:, 1] + N[:, 1] * np.maximum(P[:, 2], 4) * F(.8))
        light = (lit + (F(.5) - F(.5) * N[:, 2]) * under * F(.30))[:, None]  # and what the floor throws back

        # mirror image: roof and walls where they are not hidden, else the steel beside; the floor below
        blur = rough * rough * F(1.15) + F(.012)
        metres, up = P * F(.001), _unit(np.stack([R[:, 0], R[:, 1], np.maximum(R[:, 2], F(.02))], -1))
        sky = mix(self.hall.seen(metres, up, blur), self.hall.seen(metres, up, blur * F(2.6) + F(.05)), F(.22 + .14 * large))
        self_ = (F0 * F(.80) + own) * (F(.03) + F(.80) * np.sqrt(light))
        sky = mix(self_, sky, open_)
        reach = np.minimum(P[:, 2] / np.maximum(-R[:, 2], F(.04)), 4000)
        concrete = np.array([.30, .295, .285], F)
        ground = mix(self_ * F(.85) + concrete * F(.02), concrete, self.shade.at(P[:, 0] + R[:, 0] * reach, P[:, 1] + R[:, 1] * reach)[:, None])
        edge = F(.10) + blur * F(.8)
        mirror = mix(ground, sky, smooth(0, 1, (R[:, 2] + edge) / (2 * edge))[:, None])
        # how much of the mirror image a rough surface shows (fit of the GGX integral)
        ex, ey, ez, ew = 1 - rough, F(.0425) - rough * F(.0275), F(1.04) - rough * F(.572), F(-.04) + rough * F(.022)
        a4 = np.minimum(ex * ex, np.exp2(F(-9.28) * nv)) * ex + ey
        color = own * light + mirror * (F0 * (F(-1.04) * a4 + ez)[:, None] + ((F(1.04) * a4 + ew) * np.clip(F0[:, 1] * 30, 0, 1))[:, None])
        shiny = pattern == PAINTED
        if shiny.any():  # gloss of the paint over its colour, with the skin of an orange
            G, u_ = Ng[shiny], U[shiny]
            coat = _unit(G + (u_ * (small[shiny, :1] - F(.5)) + np.cross(G, u_) * (small[shiny, 1:2] - F(.5))) * F(.012))
            view = V[shiny]
            facing = np.maximum(_dot(coat, view), 0)
            Rc = coat * (2 * _dot(coat, view))[:, None] - view
            top = self.hall.seen(metres[shiny], _unit(np.stack([Rc[:, 0], Rc[:, 1], np.maximum(Rc[:, 2], F(.02))], -1)), np.full(len(G), .03, F))
            color[shiny] += mix(ground[shiny], mix(self_[shiny], top, open_[shiny]), smooth(-.06, .06, Rc[:, 2])[:, None]) \
                * (F(.04) + F(.96) * (1 - facing) ** 5)[:, None]
        return color, hole

    def _patterns(self, pattern, P, Ng, N, F0, own, rough, px, cut, cloud, tone, speck, small, u, v, hole) -> None:
        m = pattern == CHECKER  # raised lentils, every other one turned
        if m.any():
            p, g, size = P[m], np.abs(Ng[m]), px[m]
            lies = g[:, 2] > np.maximum(g[:, 0], g[:, 1])
            faces = g[:, 1] > g[:, 0]
            first = np.where(lies | faces, 0, 1)
            second = np.where(lies, 1, 2)
            every = np.arange(len(p))
            top = smooth(.8, .95, g.max(1))
            gx, gy = p[every, first] / 30, p[every, second] / 30
            cx, cy = np.floor(gx), np.floor(gy)
            fx, fy = (gx - cx - F(.5)) * 30, (gy - cy - F(.5)) * 30
            s = np.where(np.mod(cx + cy, 2) < .5, F(1), F(-1))
            ex, ey = (fx + s * fy) * F(.7071), (fy - s * fx) * F(.7071)
            r = np.hypot(ex / 12, ey / F(3.9) * (1 + F(.35) * (np.abs(ex) / 12) ** 2))
            w = np.maximum(F(.18), size / 5)
            on = smooth(0, 1, (1 + w - r) / (2 * w)) * top
            swell = smooth(0, 1, (1 + w - r) / (w * F(1.5))) * smooth(.45, .9, r) * 5
            nx, ny = ex / 174 * swell, ey / 21 * swell
            nx, ny = (nx - s * ny) * F(.7071), (ny + s * nx) * F(.7071)
            near = top * (1 - smooth(3, 12, size))
            add = np.zeros((len(p), 3), F)
            add[every, first] = nx * near
            add[every, second] = ny * near
            N[m] = _unit(N[m] + add)
            F0[m] = mix(F0[m] * F(.84), np.maximum(F0[m] * F(1.2), np.array([.44, .437, .425], F)), on[:, None])
            rough[m] = mix(rough[m] + F(.05), rough[m] - F(.08), on)
        m = (pattern == HOLES) & ~cut  # perforated sheet: round holes in a staggered row
        if m.any():
            gx, gy = u[m] / F(5.6), v[m] / F(4.85)
            gx = gx + F(.5) * np.mod(np.floor(gy), 2)
            far = np.hypot((gx - np.floor(gx) - F(.5)) * F(5.6), (gy - np.floor(gy) - F(.5)) * F(4.85)) - F(1.75)
            size = px[m]
            hole[m] = mix(smooth(0, 1, (size * F(.7) - far) / (size * F(1.4))), F(.35), smooth(1.6, 3.4, size))
        m = pattern == RUST  # brown skin, orange bloom, the last of the dark scale
        if m.any():
            r = cloud[m] * F(1.1) + (small[m, 1] - F(.5)) * F(.7) + tone[m] * F(.35)
            skin = mix(np.array([.036, .022, .017], F), np.array([.120, .046, .021], F), smooth(-.35, .10, r)[:, None])
            own[m] = mix(skin, np.array([.235, .100, .038], F), smooth(.05, .55, r + speck[m] * F(.6))[:, None] * F(.8))
            old = smooth(-.45, -.1, r)
            F0[m] = mix(np.array([.10, .095, .09], F), np.array([.035, .030, .027], F), old[:, None])
            rough[m] = mix(F(.55), F(.85), old)
        m = pattern == ZINC  # patches of crystals
        if m.any():
            F0[m] *= (1 + (cloud[m] * F(1.6) + small[m, 2] * F(.6)) * F(.35))[:, None]
            F0[m] *= mix(F(1), np.array([1.05, 1.01, .84], F), np.clip(tone[m] * F(.7) + F(.2), 0, 1)[:, None])


# ---- the floor -----------------------------------------------------------------------------------------------------------------------------------
def _floor(s: _Surface, camera: _Camera, hall, shade: _Shade, ray, pixel: float, dice, seed: int) -> np.ndarray:
    """The light from the floor (or the hall behind it) through each pixel."""
    big = max(float(s.size.max()), 1.0)
    eye = camera.eye.astype(F)
    floor, half = room.floor(big)
    grain = room.grain()
    r = _unit(ray)
    down = np.minimum(r[:, 2], F(-.004))
    dist = -eye[2] / down
    x, y = eye[0] + r[:, 0] * dist, eye[1] + r[:, 1] * dist
    px = dist * F(pixel) / np.sqrt(np.maximum(-down, F(.05)))
    # every part lies on its own place: another piece of the same floor, turned by quarters
    fx, fy = x - F(s.mid[0]), y - F(s.mid[1])
    if seed & 1:
        fx, fy = fy, -fx
    if seed & 2:
        fx, fy = -fx, -fy
    u, v = fx / F(2 * half) + F((seed >> 3) % 997 / 997), fy / F(2 * half) + F((seed >> 13) % 991 / 991)
    folded = [1 - np.abs(np.mod(k, 2) - 1) for k in (u, v)]  # beyond its edge the piece goes on as in a mirror
    m = floor.at(np.clip(folded[0], 0, .9999), np.clip(folded[1], 0, .9999), px / F(2 * half), dice[:, 0])
    tile = F(room.GRAIN)
    g1 = grain.at(x / tile, y / tile, px / tile, dice[:, 1])
    g2 = grain.at((x * F(.7986) - y * F(.6018)) / (tile * F(.61)) + F(.3), (x * F(.6018) + y * F(.7986)) / (tile * F(.61)) + F(.3),
                  px / (tile * F(.61)), dice[:, 1])
    grit, fleck = (g1[:, 0] + g2[:, 0] - 1) * F(1.35), (g1[:, 1] + g2[:, 1] - 1) * F(1.9)
    soft, near, light_grain = F(.46) + smooth(1, 9, px) * F(.4), smooth(.55, .16, px), g2[:, 2]
    if near.max() > 0:  # close to the floor the flecks are heaps of sand and dust themselves
        k = tile * F(.19)
        g3 = grain.at((x * F(.6) + y * F(.8)) / k + F(.7), (y * F(.6) - x * F(.8)) / k + F(.7), px / k, dice[:, 0])
        grit = grit + (g3[:, 0] - F(.5)) * F(1.5) * near - grit * F(.25) * near
        fleck = mix(fleck, fleck * F(.75) + (g3[:, 1] - F(.5)) * F(1.7), near)
        soft = soft + F(.22) * near
        light_grain = np.maximum(light_grain, g3[:, 2] * near * F(.7))
    bare = smooth(0, 1, ((m[:, 1] * 2 - 1) * F(1.05) + fleck + soft) / (2 * soft))
    value = m[:, 0] * m[:, 0] * (1 + grit * F(.42))
    value = value + bare * (F(.092) + fleck * F(.09)) + (g1[:, 2] * F(.10) + light_grain * F(.07)) * (F(.3) + F(.7) * bare) \
        - (g1[:, 3] + g2[:, 3]) * value * F(.20)
    tint = mix(np.array([.965, 1.015, .935], F), np.array([1.10, .985, .945], F), m[:, 3:4])
    base = value[:, None] * mix(tint, np.array([1.13, .995, .860], F), bare[:, None] * F(.75))
    open_ = shade.at(x, y)
    # hidden light is replaced a little by light from the steel and the floor beside; the doors light one side more
    light = open_[:, None] + (1 - open_)[:, None] * np.array([.045, .042, .040], F)
    side = ((x - F(s.mid[0])) * F(hall.sin * .97 + hall.cos * .24) + (y - F(s.mid[1])) * F(hall.cos * .97 - hall.sin * .24)) / F(max(300, big * 1.55))
    light *= (F(1.02) - F(.36) * np.tanh(side * F(1.5)))[:, None]
    rough = F(.62) - F(.20) * m[:, 2] + bare * F(.08) + grit * F(.05)
    fresnel = F(.035) + (1 - rough) * (1 + r[:, 2]).clip(0, 1) ** 5 * F(.9)
    spot = np.stack([x * F(.001), y * F(.001), np.zeros_like(x)], -1)
    mirror = hall.seen(spot, np.stack([r[:, 0], r[:, 1], -down], -1), rough * rough * F(1.1)) * mix(F(.25), F(1), open_ * open_)[:, None]
    color = base * light + mirror * fresnel[:, None]
    gone = smooth(7000, 13500, dist)
    back = np.nonzero((gone > 0) | (r[:, 2] > -.004))[0]
    if len(back):
        flat = np.stack([r[back, 0], r[back, 1], np.maximum(r[back, 2], F(.001))], -1)
        behind = hall.seen(np.broadcast_to(eye * F(.001), flat.shape), flat, np.full(len(back), .05, F)) * F(.8)
        color[back] = mix(color[back], behind, np.where(r[back, 2] > -.004, 1, gone[back] ** 2)[:, None])
    return color


# ---- from light to the picture: exposure, film curve, a little lens and sensor ---------------------------------------------------------------------
def _film(x):
    toe = F(.22) * (x / F(.22)) ** F(1.36)
    shoulder = 1 - F(.44) * np.exp(-(x - F(.56)) / F(.44))
    a = 1 - smooth(0, .22, x)
    return np.where(x >= .56, shoulder, toe * a + x * (1 - a))


def _develop(c: np.ndarray, exposure: float, dice) -> np.ndarray:
    H, W = c.shape[:2]
    beside = (np.roll(c, 1, 0) + np.roll(c, -1, 0) + np.roll(c, 1, 1) + np.roll(c, -1, 1)) / 4
    beside[0], beside[-1], beside[:, 0], beside[:, -1] = c[0], c[-1], c[:, 0], c[:, -1]
    more = F(.10) * c + F(.01)
    c = np.maximum(c + np.clip((c - beside) * F(.55), -more, more), 0)  # the sharpening every phone does
    x, y = np.meshgrid(((np.arange(W, dtype=F) + F(.5)) / W - F(.5)) * F((1 + W / H) / 2), (np.arange(H, dtype=F) + F(.5)) / H - F(.5))
    c = c * np.array([1.0, .995, .985], F) * F(exposure) * (1 - F(.34) * smooth(.05, .75, (x * x + y * y) * F(1.6)))[..., None]
    grey = c @ np.array([.2126, .7152, .0722], F)
    c = _film(mix(grey[..., None], c, F(.94)))
    c = np.where(c <= .0031308, c * F(12.92), F(1.055) * np.maximum(c, F(1e-5)) ** F(1 / 2.4) - F(.055))
    c += ((dice[..., 0] + dice[..., 1] - 1) * F(.016) * (F(.6) + F(.4) * smooth(.5, .1, grey)))[..., None]
    return np.clip(c * 255 + F(.5), 0, 255).astype(np.uint8)


def picture(model, size: tuple[int, int] = SIZE) -> bytes:
    """JPEG of a model of core/part_sim.py."""
    built, _assumed, _basis = model.bodies()
    return draw(built.parts, size, t=built.t, code=model.code or model.name, text=f"{model.material or built.material} {model.name}",
                quality=88 if size == SIZE else 90)


def _samples(which, near, normals, W: int, H: int, big: bool):
    """The places of the steel to be lit, in a raster twice as big as the picture. → triangle, column and row in that raster,
    pixel of the picture, share of it. A small picture is lit in all of them, a big one only along the edges: elsewhere
    the four of a pixel lie on one face, and once in the middle does."""
    if not big:
        at = np.nonzero(which >= 0)[0]
        row, col = at // (2 * W), at % (2 * W)
        return which[at], col, row, row // 2 * W + col // 2, np.full(len(at), .25, F)
    four = which.reshape(H, 2, W, 2).transpose(0, 2, 1, 3).reshape(-1, 4)
    some = np.nonzero((four >= 0).any(1))[0]
    four, deep = four[some], near.reshape(H, 2, W, 2).transpose(0, 2, 1, 3).reshape(-1, 4)[some]
    even = (four == four[:, :1]).all(1)
    ask = np.nonzero(~even & (four >= 0).all(1))[0]  # other triangles, perhaps of the same face
    first = normals[four[ask, 0]]
    even[ask] = np.min([(first * normals[four[ask, k]]).sum(1) for k in (1, 2, 3)], 0) > .97
    even[ask] &= np.ptp(deep[ask], 1) < .006 * np.abs(deep[ask]).max(1)
    once, each = np.nonzero(even)[0], np.nonzero(~even)[0]
    sub = np.tile(np.arange(4), len(each))
    pixel = np.concatenate([some[once], np.repeat(some[each], 4)])
    tri = np.concatenate([four[once, 0], four[each].ravel()])
    col = pixel % W * 2 + np.concatenate([np.full(len(once), .5), sub % 2])
    row = pixel // W * 2 + np.concatenate([np.full(len(once), .5), sub // 2])
    share = np.concatenate([np.ones(len(once), F), np.full(len(sub), .25, F)])
    there = tri >= 0
    return tri[there], col[there], row[there], pixel[there], share[there]


def draw(parts, size: tuple[int, int] = SIZE, *, t: float = 0.0, code: str = "", text: str = "", quality: int = 88) -> bytes:
    """JPEG of the bodies [(Mesh, finish)…]. t: thickness of the sheet; code: gives the part its own place on the floor;
    text: material and name, for the metals that have no finish of their own."""
    from PIL import Image

    W, H = size
    big = W * H > 700_000
    surface = _Surface(parts, t)
    camera = _Camera(surface, W / H)
    looks = [_look(name, text) for name in LOOKS]
    if (surface.finish == list(LOOKS).index("mesh")).sum() > 400:  # its holes are really cut: none have to be drawn
        k = list(LOOKS).index("mesh")
        looks[k] = (looks[k][0], looks[k][1], (*looks[k][2][:3], 0))
    hall = room.Hall(-math.pi / 2 - camera.yaw)  # the part is seen against the bright side of the hall
    turns = 1 if big else TURNS
    shadows = _Shadows(surface, hall, LIGHTS * 3 // 4 if big else LIGHTS)
    shade = _Shade(surface, shadows)
    seed = zlib.crc32(code.encode())
    dice = np.random.Generator(np.random.PCG64(seed)).random((65_521, 4), dtype=F)
    # the part
    w, h = 2 * W, 2 * H
    front = np.nonzero(((surface.p[:, 0] - camera.eye) * surface.flat).sum(1) < 0)[0]
    x, y, near = camera.project(surface.p[front].astype(float), w, h)
    tri, col, row, into, share = _samples(*_raster(x, y, near, w, h), surface.flat[front], W, H, big)
    if not len(tri):
        raise ValueError("nothing to draw")
    steel = _Steel(surface, camera, hall, shadows, shade, looks, 2 * camera.ky / (H if big else h), dice)
    picture, cover = np.zeros((H * W, 3), F), np.zeros(H * W, F)

    def metal(job):
        turn, at = job
        return (at, *steel.light(front[tri[at]], camera.rays(col[at], row[at], w, h), turn, turns))

    def concrete(s):
        at = free[s:s + CHUNK]
        return at, _floor(surface, camera, hall, shade, camera.rays(at % W, at // W, W, H), 2 * camera.ky / H, dice.take(at % len(dice), axis=0), seed)

    # a big picture is waited for: more than one thread (the small ones are drawn several at a time by whoever wants them)
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) if big else nullcontext() as pool:
        spread = pool.map if pool else map
        mine = np.zeros(len(tri), int) if big else row % 2 * 2 + col % 2
        jobs = [(k, at[s:s + CHUNK]) for k in range(turns) for at in [np.nonzero(mine == k)[0]] for s in range(0, len(at), CHUNK)]
        for at, color, hole in spread(metal, jobs):
            there = (1 - hole) * share[at]
            cover += np.bincount(into[at], there, H * W).astype(F)
            for k in range(3):  # a glare in one small pixel is no star
                picture[:, k] += np.bincount(into[at], np.minimum(color[:, k], 6) * there, H * W).astype(F)
        free = np.nonzero(cover < .999)[0]  # where the part leaves some of the floor to be seen
        for at, light in spread(concrete, range(0, len(free), CHUNK)):
            picture[at] += light * (1 - cover[at])[:, None]
    # the phone sets the exposure by what fills the picture: bright metal makes the floor darker
    glow = max(looks[k][0][1] + looks[k][1][1] for k in np.unique(surface.finish))
    mean = .29 * (1 - camera.share) + camera.share * max(.29, glow)
    noise = dice.take(np.arange(W * H) * 31 % len(dice), axis=0)[:, 2:4].reshape(H, W, 2)
    out = Image.fromarray(_develop(picture.reshape(H, W, 3), 1.06 * (.29 / mean) ** .7, noise))
    data = io.BytesIO()
    out.save(data, "JPEG", quality=quality)
    return data.getvalue()
