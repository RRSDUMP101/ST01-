"""ภาพจำลองเสมือนจริง: a picture of parts as a photographer would take it, made from their shapes.

A camera with perspective, a studio with two soft boxes over a grey floor, paint, zinc and chrome that answer to that light.
How much light each point gets is measured, not guessed: from many directions of the studio the depth buffer tells what is in
the way, which gives the soft shadows and the dark gaps. It belongs in a worker thread: less than a second with the library of
`native` (`_with_library`), some ten seconds with numpy alone - the same picture.
"""

from __future__ import annotations

import ctypes
import math
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from .. import native
from . import surface, zbuffer

F = np.float32
GROUND = np.array((0.50, 0.51, 0.53), F)
# paint and metal: colour (linear), roughness, metal, how much the surface is uneven, zinc crystals
LOOKS = {
    "ขาว": ((0.80, 0.81, 0.82), 0.24, 0.0, 0.010, 0.0),
    "ดำ": ((0.040, 0.042, 0.047), 0.40, 0.0, 0.035, 0.0),
    "ชุบซิงค์": ((0.60, 0.63, 0.66), 0.38, 0.85, 0.016, 1.0),
    "โครเมียม": ((0.86, 0.87, 0.88), 0.07, 1.0, 0.0, 0.0),
    "ยาง": ((0.022, 0.022, 0.024), 0.75, 0.0, 0.060, 0.0),
    "เหล็ก": ((0.33, 0.35, 0.37), 0.42, 0.55, 0.020, 0.0),
    "อะลูมิเนียม": ((0.62, 0.64, 0.67), 0.36, 0.80, 0.012, 0.0),
    "แผ่นตีนไก่": ((0.50, 0.52, 0.55), 0.36, 0.75, 0.012, 0.0),
    "เงิน": ((0.62, 0.64, 0.66), 0.28, 0.25, 0.008, 0.0),
    "พลาสติกดำ": ((0.030, 0.031, 0.034), 0.48, 0.0, 0.020, 0.0),
    "เลนส์แดง": ((0.42, 0.006, 0.010), 0.12, 0.0, 0.0, 0.0),
    "เลนส์ส้ม": ((0.75, 0.20, 0.006), 0.12, 0.0, 0.0, 0.0),
    "รอยตัด": ((0.42, 0.43, 0.45), 0.55, 0.55, 0.050, 0.0),  # where a piece was sawn out of a part: bare steel
}


@dataclass
class Solid:
    """One part in the picture: its triangles and what it is made of (a key of LOOKS, or a colour '#RRGGBB')."""

    tri: np.ndarray
    look: str


@dataclass
class Shot:
    """The finished picture and the camera, to find a point of the model in it."""

    rgb: np.ndarray  # (height, width, 3) 0 … 255
    eye: np.ndarray
    right: np.ndarray
    up: np.ndarray
    ahead: np.ndarray
    focal: float

    def at(self, point) -> tuple[float, float]:
        h, w = self.rgb.shape[:2]
        q = np.asarray(point, dtype=float) - self.eye
        z = float(q @ self.ahead)
        return w / 2 + self.focal * float(q @ self.right) / z, h / 2 - self.focal * float(q @ self.up) / z

    def size(self, point, mm: float) -> float:
        """So many mm at that point, in pixels."""
        return self.focal * mm / float((np.asarray(point, dtype=float) - self.eye) @ self.ahead)


def _look(name: str) -> tuple:
    if name in LOOKS:
        return LOOKS[name]
    c = np.array([int(name[i:i + 2], 16) / 255 for i in (1, 3, 5)]) ** 2.2
    return tuple(c), 0.35, 0.0, 0.015, 0.0


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def _box(d: np.ndarray, centre, half_w: float, half_h: float, soft: float) -> np.ndarray:
    """A soft box in the sky of the studio, seen in the directions d: 1 inside, falling off over `soft`."""
    c = _unit(np.array(centre, F))
    x = _unit(np.cross(c, np.array((0, 0, 1), F)))
    y = np.cross(x, c)
    f = d @ c
    u, v = np.abs((d @ x) / np.maximum(f, 1e-3)), np.abs((d @ y) / np.maximum(f, 1e-3))
    s = np.clip((half_w + soft - u) / (2 * soft), 0, 1) * np.clip((half_h + soft - v) / (2 * soft), 0, 1)
    return np.where(f > 0.02, s * s * (3 - 2 * s), 0)


def _studio(d: np.ndarray, rough: float | np.ndarray, turn: np.ndarray) -> np.ndarray:
    """The light that comes from the directions d (n, 3), blurred for a rough surface. `turn`: the studio turns with
    the camera, so that every part is lit from the same side."""
    q = d @ turn.T
    soft = 0.05 + 0.9 * rough
    up = q[:, 2]
    sky = 0.34 + 0.30 * np.clip(up, -0.2, 1) + 0.10 * np.clip(q[:, 0], -1, 1)
    floor = 0.23 + 0.06 * np.clip(-up, 0, 1)
    k = np.clip((up + 0.04 + 0.35 * rough) / (0.08 + 0.7 * rough), 0, 1)
    light = floor * (1 - k) + sky * k
    light += 3.7 * _box(q, (0.45, -0.95, 1.15), 0.52, 0.36, soft)  # the main light: over the camera's left shoulder
    light += 2.3 * _box(q, (0.65, 1.15, 0.55), 0.22, 0.75, soft)  # a tall strip on the right
    light += 1.7 * _box(q, (-1.0, 0.25, 0.75), 0.9, 0.16, soft)  # from behind: a bright rim
    return light


def _hash(i: np.ndarray, j: np.ndarray, k: np.ndarray, seed: int) -> np.ndarray:
    h = (i.astype(np.int64) * 73856093) ^ (j.astype(np.int64) * 19349663) ^ (k.astype(np.int64) * 83492791) ^ seed
    h = (h ^ (h >> 13)) * 1274126177
    return ((h ^ (h >> 16)) & 0xFFFF).astype(F) / 65535


def _noise(p: np.ndarray, size: float, seed: int) -> np.ndarray:
    """Smooth random numbers −1 … 1 in space, blobs of `size` mm."""
    q = p / size
    i = np.floor(q).astype(np.int64)
    f = (q - i).astype(F)
    f = f * f * (3 - 2 * f)
    out = np.zeros(len(p), F)
    for a in (0, 1):
        for b in (0, 1):
            for c in (0, 1):
                w = (f[:, 0] if a else 1 - f[:, 0]) * (f[:, 1] if b else 1 - f[:, 1]) * (f[:, 2] if c else 1 - f[:, 2])
                out += w * _hash(i[:, 0] + a, i[:, 1] + b, i[:, 2] + c, seed)
    return out * 2 - 1


def _crystals(p: np.ndarray, size: float) -> np.ndarray:
    """The flowers of zinc: which crystal each point is in, as a number 0 … 1."""
    q = p / size + 0.35 * np.stack([_noise(p, size * 0.6, s) for s in (5, 6, 7)], axis=1)
    i = np.floor(q - 0.5).astype(np.int64)
    best, own = np.full(len(p), 9.0, F), np.zeros(len(p), F)
    for a in (0, 1):
        for b in (0, 1):
            for c in (0, 1):
                x, y, z = i[:, 0] + a, i[:, 1] + b, i[:, 2] + c
                at = np.stack([x + 0.2 + 0.6 * _hash(x, y, z, 11), y + 0.2 + 0.6 * _hash(x, y, z, 12), z + 0.2 + 0.6 * _hash(x, y, z, 13)], axis=1)
                d = ((q - at) ** 2).sum(axis=1).astype(F)
                near = d < best
                best, own = np.where(near, d, best), np.where(near, _hash(x, y, z, 14), own)
    return own


def saw(tri: np.ndarray, lo, hi, faces: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """The piece of a part inside a box: (what is left of its skin, the faces of the cuts - unless nobody will see them)."""
    cut = np.zeros(len(tri), bool)
    for axis in range(3):
        for way, at in ((1.0, float(lo[axis])), (-1.0, float(hi[axis]))):
            if not len(tri):
                break
            d = way * (tri[:, :, axis] - at)
            inside = d >= 0
            n = inside.sum(axis=1)
            out, flags, edges = [tri[n == 3]], [cut[n == 3]], []
            for count in (1, 2):  # one corner in: a smaller triangle; two: what is left has four corners
                some = np.nonzero(n == count)[0]
                if not len(some):
                    continue
                odd = np.argmax(inside[some] == (count == 1), axis=1)  # the corner that is by itself, first in its order
                order = (odd[:, None] + np.arange(3)) % 3
                t, e = tri[some[:, None], order], d[some[:, None], order]
                f1, f2 = (e[:, 0] / (e[:, 0] - e[:, 1]))[:, None], (e[:, 0] / (e[:, 0] - e[:, 2]))[:, None]
                p, q = t[:, 0] + (t[:, 1] - t[:, 0]) * f1, t[:, 0] + (t[:, 2] - t[:, 0]) * f2
                edges.append(np.stack([p, q], axis=1))
                out += [np.stack([t[:, 0], p, q], axis=1)] if count == 1 else \
                    [np.stack([p, t[:, 1], t[:, 2]], axis=1), np.stack([p, t[:, 2], q], axis=1)]
                flags += [cut[some]] * count
            if edges and faces:
                face = _cut_face(np.concatenate(edges), axis)
                out.append(face)
                flags.append(np.ones(len(face), bool))
            tri, cut = np.concatenate(out), np.concatenate(flags)
    return tri[~cut], tri[cut]


def _cut_face(edges: np.ndarray, axis: int) -> np.ndarray:
    """The outline of a cut (n, 2, 3) → its triangles: strip by strip between the corners; along each strip the outline
    is crossed into the steel and out of it by turns."""
    u, v = (axis + 1) % 3, (axis + 2) % 3
    a, b = edges[:, 0], edges[:, 1]
    turn = a[:, u] > b[:, u]
    a, b = np.where(turn[:, None], b, a), np.where(turn[:, None], a, b)
    a, b = a[b[:, u] - a[:, u] > 1e-6], b[b[:, u] - a[:, u] > 1e-6]
    out = []
    stops = np.unique(np.round(np.concatenate([a[:, u], b[:, u]]), 5))
    for u0, u1 in zip(stops, stops[1:]):
        if u1 - u0 < 1e-4:
            continue
        mid = (u0 + u1) / 2
        k = np.nonzero((a[:, u] < mid) & (b[:, u] > mid))[0]
        f = (b[k, v] - a[k, v]) / (b[k, u] - a[k, u])
        v0, v1 = a[k, v] + f * (u0 - a[k, u]), a[k, v] + f * (u1 - a[k, u])
        order = np.argsort(v0 + v1)
        for i, j in zip(order[0::2], order[1::2]):
            corners = np.empty((4, 3))
            corners[:, axis] = edges[0, 0, axis]
            corners[:, u], corners[:, v] = (u0, u1, u1, u0), (v0[i], v1[i], v1[j], v0[j])
            out += [corners[[0, 1, 2]], corners[[0, 2, 3]]]
    return np.array(out).reshape(-1, 3, 3)


def _chequers(p: np.ndarray, n: np.ndarray) -> np.ndarray:
    """The raised lozenges of a chequered plate, by turns this way and that, on its two broad sides."""
    k = np.abs(n).argmax(axis=1)
    a, b = p[np.arange(len(p)), (k + 1) % 3], p[np.arange(len(p)), (k + 2) % 3]
    step = 26.0
    i, j = np.floor(a / step), np.floor(b / step)
    u, v = a - (i + 0.5) * step, b - (j + 0.5) * step
    way = np.where((i + j) % 2 == 0, 1.0, -1.0)
    c = math.sqrt(0.5)
    along, across = (u + way * v) * c, (v - way * u) * c
    r2 = (along / 13.0) ** 2 + (across / 3.6) ** 2
    edge = np.clip(1.0 - np.abs(r2 - 0.8) / 0.45, 0, 1) * 0.55  # the flank of a lozenge
    da, db = edge * across / 3.6, edge * along / 13.0
    out = n.copy()
    rows = np.arange(len(p))
    out[rows, (k + 1) % 3] += db * c - way * da * c
    out[rows, (k + 2) % 3] += way * db * c + da * c
    return _unit(out)


def _directions(n: int) -> np.ndarray:
    """n directions over the upper half of the room, evenly."""
    k = np.arange(n) + 0.5
    z = 1 - k / n * 0.98
    a = k * math.pi * (3 - math.sqrt(5))
    r = np.sqrt(1 - z * z)
    return np.stack([r * np.cos(a), r * np.sin(a), z], axis=1).astype(F)


NOTHING = "ชิ้นนี้ไม่มีรูปทรงในแบบให้ถ่ายภาพ"


class Shapes:
    """The parts of a picture ready to be photographed: their triangles in one array, how each lies, which are round. The
    work is the same from wherever they are looked at, so it is kept with the scene."""

    def __init__(self, solids: list[Solid]):
        tris, normals, whose, rows, corners = [], [], [], [], []
        count = 0
        for n, s in enumerate(solids):
            t = np.asarray(s.tri, dtype=float).reshape(-1, 3, 3)
            nn = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            nn = nn / np.maximum(np.linalg.norm(nn, axis=1), 1e-12)[:, None]
            which, bent = surface.corner_normals(t, nn)
            row = np.full(len(t), -1, np.int64)
            row[which] = np.arange(count, count + len(which))
            count += len(which)
            tris.append(t), normals.append(nn), rows.append(row), corners.append(bent)
            whose.append(np.full(len(t), n, np.int32))
        if not sum(len(t) for t in tris):
            raise ValueError(NOTHING)
        self.tri, self.flat, self.row, self.bent, self.owner = (np.concatenate(x) for x in (tris, normals, rows, corners, whose))
        self.points = self.tri.reshape(-1, 3)
        self.lo, self.hi = self.points.min(axis=0), self.points.max(axis=0)
        if not np.isfinite(self.hi - self.lo).all() or np.linalg.norm(self.hi - self.lo) < 1e-6:
            raise ValueError(NOTHING)
        self.whole, self.span = (self.lo + self.hi) / 2, float(np.linalg.norm(self.hi - self.lo))
        self.around = (self.tri - self.whole).astype(F)


def shoot(solids: list[Solid], yaw: float, pitch: float, width: int = 1000, height: int = 640, lights: int = 56, margin: float = 0.80,
          on_floor: bool = True, progress=None, frame: tuple | None = None, plain: bool = False, shapes: Shapes | None = None) -> Shot:
    """Take the picture. `yaw`, `pitch`: where the camera stands, in degrees, as in the 3D view. `frame`: the box
    (lowest, highest corner) that fills the picture; without it all the parts do. `plain`: a small picture, without the
    grain of paint and zinc that nobody can see in it: half the time. `shapes`: of the same solids, from another picture."""
    tell = progress or (lambda _done: None)
    ss = 2
    w, h = width * ss, height * ss
    y, p = math.radians(yaw), math.radians(pitch)
    ahead = np.array([-math.cos(p) * math.cos(y), -math.cos(p) * math.sin(y), -math.sin(p)])
    right = _unit(np.cross(ahead, (0.0, 0.0, 1.0)))
    up = np.cross(right, ahead)
    # ---- the triangles: their normals, the round surfaces, the material of each
    shapes = shapes or Shapes(solids)
    tri, flat, row, bent, owner, lo, hi, whole, span = (getattr(shapes, k) for k in ("tri", "flat", "row", "bent", "owner", "lo", "hi", "whole", "span"))
    tell(0.05)
    if frame is not None:
        lo, hi = (np.asarray(c, dtype=float) for c in frame)
    mid, size = (lo + hi) / 2, float(np.linalg.norm(hi - lo))
    floor = lo[2] - 0.002 * size
    # ---- the camera: far enough for a calm perspective, the parts filling the frame
    away = 3.4 * size
    eye = mid - ahead * away
    box = np.array([[a, b, c] for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for c in (lo[2], hi[2])]) if frame is not None else shapes.points
    q = box - eye
    x, v, z = (q @ right) / (q @ ahead), (q @ up) / (q @ ahead), q @ ahead
    focal = margin * min(w / (x.max() - x.min()), h / (v.max() - v.min()))
    aim = right * (x.max() + x.min()) / 2 + up * (v.max() + v.min()) / 2
    eye = eye + aim * away

    def screen(points: np.ndarray) -> np.ndarray:
        q = points - eye
        z = q @ ahead
        # −1/z runs evenly over the picture as x and y do: that is what the depth buffer can interpolate
        return np.stack((w / 2 + focal * (q @ right) / z, h / 2 - focal * (q @ up) / z, -away * away / z), axis=-1)

    turn = np.stack([_unit(np.array([-ahead[0], -ahead[1], 0.0])), _unit(np.array([right[0], right[1], 0.0])), np.array([0.0, 0.0, 1.0])]).astype(F)
    side = 760 if plain else 900
    g = side / (1.04 * span)
    if native.LIB:
        rgb = _with_library(solids, shapes, w, h, eye, right, up, ahead, mid, focal, away, size, floor, turn, lights, side, g, on_floor, plain, tell)
        return Shot(rgb, eye, right, up, ahead, focal / ss)
    buffer = zbuffer.new_buffer(w, h)
    zbuffer.fill(buffer, w, h, screen(tri))
    hit = np.nonzero(buffer != zbuffer.EMPTY)[0]
    if not len(hit):
        raise ValueError(NOTHING)
    number = (buffer[hit] & zbuffer.INDEX_MASK).astype(np.int64)
    # ---- the place and the normal of the surface at every pixel; and of the floor round it
    px, py = (np.arange(w * h) % w + 0.5 - w / 2) / focal, (h / 2 - np.arange(w * h) // w - 0.5) / focal
    ray = ahead + px[:, None] * right + py[:, None] * up
    depth = -away * away / zbuffer.depth_of(buffer[hit])
    place = eye + ray[hit] * depth[:, None]
    a, b, c = tri[number, 0], tri[number, 1], tri[number, 2]
    n0 = flat[number]
    # on the plane of the triangle exactly, whatever the steps of the depth
    place += n0 * np.einsum("ij,ij->i", a - place, n0)[:, None]
    normal = n0.copy()
    r = row[number]
    on = np.nonzero(r >= 0)[0]
    if len(on):
        e1, e2, d = (b - a)[on], (c - a)[on], (place - a)[on]
        d11, d12, d22 = (e1 * e1).sum(1), (e1 * e2).sum(1), (e2 * e2).sum(1)
        g1, g2 = (d * e1).sum(1), (d * e2).sum(1)
        det = np.maximum(d11 * d22 - d12 * d12, 1e-12)
        s, t = np.clip((d22 * g1 - d12 * g2) / det, 0, 1), np.clip((d11 * g2 - d12 * g1) / det, 0, 1)
        k = bent[r[on]]
        normal[on] = _unit(k[:, 0] * (1 - s - t)[:, None] + k[:, 1] * s[:, None] + k[:, 2] * t[:, None])
    toward = -_unit(ray[hit])
    away_side = np.einsum("ij,ij->i", n0, toward) < 0
    normal[away_side], n0[away_side] = -normal[away_side], -n0[away_side]
    normal = _round_edges(normal.astype(F), depth, hit, owner[number], w, h, size, focal)
    below = np.nonzero((buffer == zbuffer.EMPTY) & (ray[:, 2] < -1e-4))[0] if on_floor else np.zeros(0, np.int64)
    # the floor is smooth: every second pixel in both ways is enough
    below = below[(below % w % 2 == 0) & (below // w % 2 == 0)]
    t = (floor - eye[2]) / ray[below, 2]
    ground = eye + ray[below] * t[:, None]
    near = np.linalg.norm(ground - (mid[0], mid[1], floor), axis=1) < 1.6 * size
    # ---- the light at each point: from every direction, unless something stands in the way
    ways = _directions(lights) @ turn  # turned with the camera
    glow = _studio(ways, 0.05, turn)
    m = len(place)
    # in a small picture the light is measured at every second pixel in both ways, and shared with those between
    asked = np.nonzero((hit % w % 2 == 0) & (hit // w % 2 == 0))[0] if plain else np.arange(m)
    k = len(asked)
    points = np.concatenate([place[asked] + n0[asked] * (0.0012 * size + 0.15), ground[near] + (0, 0, 0.001 * size)]).astype(F)
    facing = np.concatenate([normal[asked], np.tile(np.array((0, 0, 1), F), (int(near.sum()), 1))])
    around = shapes.around
    points -= whole.astype(F)
    ready = [0]

    def some_lights(which: range) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        got, open_, total = (np.zeros(len(points), F) for _ in range(3))
        for i in which:
            way = ways[i]
            u = _unit(np.cross(way, np.array((0, 0, 1) if abs(way[2]) < 0.95 else (1, 0, 0), F))).astype(F)
            v = np.cross(u, way)
            view = np.stack(((around @ u) * g + side / 2, (around @ v) * g + side / 2, -(around @ way)), axis=-1).astype(float)
            shadow = zbuffer.new_buffer(side, side)
            zbuffer.fill(shadow, side, side, view)
            cos = np.clip(facing @ way, 0, 1)
            lit = np.nonzero(cos > 0)[0]
            c, d = cos[lit], points[lit]
            ix, iy = ((d @ u) * g + side / 2).astype(np.int64), ((d @ v) * g + side / 2).astype(np.int64)
            inside = (ix >= 0) & (ix < side) & (iy >= 0) & (iy < side)
            free = np.ones(len(lit), F)
            slack = 0.6 + 1.6 / g / np.maximum(c[inside], 0.25)
            free[inside] = -(d[inside] @ way) <= zbuffer.depth_of(shadow[iy[inside] * side + ix[inside]]) + slack
            got[lit] += glow[i] * c * free
            open_[lit] += c * free
            total[lit] += c
            ready[0] += 1
            tell(0.10 + 0.75 * ready[0] / lights)
        return got, open_, total

    # numpy lets go of Python while it counts: the lamps are shared out over the processors
    hands = max(1, min(4, os.cpu_count() or 1))
    with ThreadPoolExecutor(hands) as pool:
        got, open_, total = (sum(x) for x in zip(*pool.map(some_lights, [range(k, lights, hands) for k in range(hands)])))
    got *= 2.0 / lights  # the half room is 2π, a white surface gives back 1/π of what it gets
    seen = open_ / np.maximum(total, 1e-6)
    value, known = np.zeros((m, 2), F), np.zeros(m, F)
    value[asked], known[asked] = np.stack([got[:k], seen[:k]], axis=1), 1
    value = _calm(value, known, hit, owner[number], normal, depth, w, h, 0.004 * size, (1, 1, 3) if plain else (1, 2, 4, 8))
    got, seen = np.concatenate([value[:, 0], got[k:]]), np.concatenate([value[:, 1], seen[k:]])
    # ---- the parts
    looks = [_look(s.look) for s in solids]
    table = np.array([(*lk[0], *lk[1:]) for lk in looks], F)[owner[number]]
    base, rough, metal, uneven, zinc = table[:, :3].copy(), *(table[:, i].copy() for i in range(3, 7))
    spot = place.astype(F)
    plates = np.nonzero(np.array([s.look == "แผ่นตีนไก่" for s in solids])[owner[number]])[0]
    if len(plates):
        normal[plates] = _chequers(spot[plates], normal[plates])
    if (uneven > 0).any() and not plain:  # orange peel of the paint, the grain of a casting
        wave = np.stack([_noise(spot, 7.0, s) + 0.6 * _noise(spot, 2.6, s + 3) for s in (1, 2, 3)], axis=1)
        normal = _unit(normal + wave * uneven[:, None])
    z = np.nonzero(zinc > 0)[0]
    if len(z) and not plain:
        crystal, grain = _crystals(spot[z], 5.0), _noise(spot[z], 1.3, 21)
        base[z] *= (0.965 + 0.05 * crystal + 0.025 * grain)[:, None]
        rough[z] = np.clip(rough[z] + 0.08 * (crystal - 0.5) + 0.03 * grain, 0.12, 0.8)
    cos = np.clip(np.einsum("ij,ij->i", normal, toward.astype(F)), 0.02, 1)
    mirror = 2 * cos[:, None] * normal - toward
    f0 = 0.045 * (1 - metal)[:, None] + base * metal[:, None]
    fresnel = f0 + (np.maximum(1 - rough, 0.1)[:, None] - f0).clip(0) * ((1 - cos) ** 5)[:, None]
    gloss = np.zeros(m, F)
    for k in np.array_split(np.arange(m), max(m // 200_000, 1)):
        gloss[k] = _studio(mirror[k].astype(F), rough[k], turn)
    hidden = np.clip(seen[:m] * 1.15, 0, 1) ** (0.6 + 1.2 * (1 - rough))  # a gap mirrors the dark, not the lamp
    bounce = 0.13 * np.clip(0.55 - 0.45 * normal[:, 2], 0, 1) * (0.35 + 0.65 * seen[:m])  # light thrown back by the floor
    colour = base * (1 - metal)[:, None] * (got[:m] * (1 - fresnel.mean(axis=1)) + bounce + 0.03)[:, None]
    colour += fresnel * (gloss * hidden + 0.02)[:, None]
    # ---- the floor and the wall behind it, one sweep of grey
    picture = np.empty((h * w, 3), F)
    fall = np.clip((np.arange(h * w) // w) / h, 0, 1).astype(F)
    picture[:] = GROUND * (1.18 - 0.42 * np.abs(fall - 0.52) ** 1.4)[:, None]
    if len(below):
        dark = np.ones(len(below), F)
        full = float(np.percentile(got[m:], 98)) if near.any() else 1.0
        r2 = np.linalg.norm(ground[near] - (mid[0], mid[1], floor), axis=1) / (1.6 * size)
        edge = np.clip(1 - r2, 0, 1) * 3
        dark[near] = 1 - (1 - np.clip(got[m:] / max(full, 1e-6), 0, 1)) * np.clip(edge, 0, 1)
        layer = np.ones(w * h, F)
        layer[below] = dark
        g = layer.reshape(h, w)[::2, ::2]
        mask = np.zeros(w * h, F)
        mask[below] = 1
        known = mask.reshape(h, w)[::2, ::2]
        for _ in range(9):  # the grain of the few lamps is smoothed away, without the parts bleeding in
            total_g = sum(np.roll(g * known, s, axis=a) for s in (-2, -1, 0, 1, 2) for a in (0, 1))
            weight = sum(np.roll(known, s, axis=a) for s in (-2, -1, 0, 1, 2) for a in (0, 1))
            g = np.where(known > 0, total_g / np.maximum(weight, 1e-6), g)
        # under the edge of a part the floor takes the shade of its neighbours
        fillin = np.where(known > 0, g, 0)
        weight = known.copy()
        for _ in range(3):
            fillin = fillin + sum(np.roll(fillin, s, axis=a) for s in (-1, 1) for a in (0, 1)) * (weight == 0)
            grown = weight + sum(np.roll(weight, s, axis=a) for s in (-1, 1) for a in (0, 1)) * (weight == 0)
            fillin, weight = np.where((weight == 0) & (grown > 0), fillin / np.maximum(grown, 1), fillin), (grown > 0).astype(F)
        g = np.where(weight > 0, np.where(known > 0, g, fillin), 1)
        picture *= np.repeat(np.repeat(g, 2, axis=0), 2, axis=1).ravel()[:, None]
    picture[hit] = colour
    rgb = _develop(picture.reshape(h, w, 3), ss)
    tell(1.0)
    return Shot(rgb, eye, right, up, ahead, focal / ss)


def _with_library(solids, shapes, w, h, eye, right, up, ahead, mid, focal, away, size, floor, turn, lights, side, g, on_floor, plain, tell) -> np.ndarray:
    """What `shoot` does once the camera stands, step by step the same, by native/render.c."""
    lib, ptr = native.LIB, native.ptr
    looks = np.array([(*lk[0], *lk[1:]) for lk in (_look(s.look) for s in solids)], F)
    plates = np.array([s.look == "แผ่นตีนไก่" for s in solids], np.uint8)
    n = w * h
    buffer = zbuffer.new_buffer(w, h)
    spot, normal, turned, depth, who = np.empty((n, 3), F), np.empty((n, 3), F), np.empty((n, 3), F), np.empty(n, F), np.empty(n, np.int32)
    job = native.Shot(*(ptr(a) for a in (shapes.tri, shapes.flat, shapes.row, shapes.bent, shapes.owner, looks, plates, buffer, spot, normal, turned,
                                             depth)), eye=tuple(eye), right=tuple(right),
                      up=tuple(up), ahead=tuple(ahead), whole=tuple(shapes.whole), mid=tuple(mid), focal=focal, away=away, size=size, floor=floor,
                      turn=tuple(turn.ravel().tolist()), w=w, h=h, plain=int(plain))
    job.owner = ptr(who)
    at = ctypes.byref(job)
    screen = np.empty_like(shapes.tri)
    cuts = [*range(0, len(screen), 20_000), len(screen)]
    native.spread(lambda k: lib.rrs_shot_screen(at, ptr(screen), cuts[k], cuts[k + 1]), len(cuts) - 1)
    zbuffer.fill(buffer, w, h, screen)
    del screen
    native.rows(h, lambda a, b: lib.rrs_shot_surface(at, a, b))
    if not (who >= 0).any():
        raise ValueError(NOTHING)
    native.rows(h, lambda a, b: lib.rrs_shot_edges(at, int(np.clip(round(1.1 * focal / (3.4 * size)), 1, 3)), a, b))
    job.normal, normal = job.turned, turned
    # ---- the floor, and the light: a few lamps at a time, each with its shadows
    half = (w // 2) * (h // 2)
    ground, kind, near = np.zeros(half, F), np.zeros(half, np.uint8), [0]
    job.ground, job.ground_kind = ptr(ground), ptr(kind)
    if on_floor:
        native.rows(h // 2, lambda a, b: near.append(lib.rrs_shot_floor(at, a, b)))
    light, other = np.zeros((n, 2), F), np.zeros((n, 2), F)
    job.light, job.other = ptr(light), ptr(other)
    ways = _directions(lights) @ turn  # turned with the camera
    glow = _studio(ways, 0.05, turn)
    lamps = (native.Light * lights)()
    for lamp, way, power in zip(lamps, ways, glow):
        u = _unit(np.cross(way, np.array((0, 0, 1) if abs(way[2]) < 0.95 else (1, 0, 0), F))).astype(F)
        lamp.way, lamp.u, lamp.v, lamp.glow = tuple(way.tolist()), tuple(u.tolist()), tuple(np.cross(u, way).tolist()), float(power)
    around = shapes.around
    few = min(max(native.HANDS, 4), lights)
    maps = np.empty((few, side * side), F)
    for first in range(0, lights, few):
        some = min(few, lights - first)
        these = ctypes.byref(lamps, first * ctypes.sizeof(native.Light))
        native.spread(lambda k: lib.rrs_shadow(ptr(maps[k]), side, ptr(around), len(around),
                                               ctypes.byref(lamps, (first + k) * ctypes.sizeof(native.Light)), g), some)  # noqa: B023
        native.rows(h, lambda a, b: lib.rrs_shot_light(at, these, ptr(maps), some, side, g, a, b))  # noqa: B023
        if sum(near):
            native.rows(h // 2, lambda a, b: lib.rrs_shot_ground(at, these, ptr(maps), some, side, g, a, b))  # noqa: B023
        tell(0.10 + 0.75 * (first + some) / lights)
    del maps
    known, known_too = (np.zeros(n, F), np.zeros(n, F)) if plain else (None, None)
    job.known, job.known_too = ptr(known), ptr(known_too)
    native.rows(h, lambda a, b: lib.rrs_shot_sum(at, lights, a, b))
    for r in (1, 1, 3) if plain else (1, 2, 4, 8):
        native.rows(h, lambda a, b: lib.rrs_shot_calm(at, r, 0.004 * size, a, b))  # noqa: B023
        job.light, job.other, job.known, job.known_too = job.other, job.light, job.known_too, job.known
    if plain:
        lib.rrs_shot_slivers(at)
    tell(0.90)
    shade = None
    if on_floor and kind.any():
        close = kind == 2
        ground *= 2.0 / lights
        full = max(float(np.percentile(ground[close], 98)), 1e-6) if close.any() else 1.0
        native.rows(h // 2, lambda a, b: lib.rrs_shot_shade(at, full, a, b))
        shade = _floor(ground, (kind > 0).astype(F), w // 2, h // 2)
    rgb = np.empty((h // 2, w // 2, 3), np.uint8)
    native.rows(h // 2, lambda a, b: lib.rrs_shot_develop(at, ptr(shade), ptr(rgb), a, b))
    tell(1.0)
    return rgb


def _floor(shade: np.ndarray, known: np.ndarray, w: int, h: int) -> np.ndarray:
    """The shade on the floor without the grain of the few lamps, and under the edges of the parts like beside them."""
    lib, ptr = native.LIB, native.ptr
    other, known_too = np.empty_like(shade), np.empty_like(known)
    for _ in range(9):
        native.rows(h, lambda a, b: lib.rrs_floor_smooth(ptr(shade), ptr(known), ptr(other), w, h, a, b))  # noqa: B023
        shade, other = other, shade
    for _ in range(3):
        native.rows(h, lambda a, b: lib.rrs_floor_grow(ptr(shade), ptr(known), ptr(other), ptr(known_too), w, h, a, b))  # noqa: B023
        shade, other, known, known_too = other, shade, known_too, known
    return np.where(known > 0, shade, 1).astype(F)


def _calm(values: np.ndarray, known: np.ndarray, hit, owner, normal, depth, w: int, h: int, slack: float, steps: tuple = (1, 2, 4, 8)) -> np.ndarray:
    """The studio has a few dozen lamps, not a glowing sky: the steps of their shadows are smoothed into one another, on
    one surface only (a neighbour of another part, another direction or another depth does not count). `known`: 0 where
    nothing was measured – what the neighbours have is taken there."""
    index = np.full(w * h, -1, np.int64)
    index[hit] = np.arange(len(hit))
    for r in steps:
        total, weight = values * known[:, None], known.copy()
        for dx, dy in ((r, 0), (-r, 0), (0, r), (0, -r)):
            j = index[np.clip(hit + dx + dy * w, 0, w * h - 1)]
            some = np.nonzero(j >= 0)[0]
            j = j[some]
            same = (owner[j] == owner[some]) & (np.abs(depth[j] - depth[some]) < slack * (r + 1))
            some, j = some[same], j[same]
            same = np.einsum("ij,ij->i", normal[j], normal[some]) > 0.94
            some, j = some[same], j[same]
            total[some] += values[j] * known[j, None]
            weight[some] += known[j]
        some = weight > 0
        values[some] = total[some] / weight[some, None]
        known = some.astype(F)
    if not known.all():  # a sliver with nobody beside it: like the last pixel that was measured
        last = np.maximum.accumulate(np.where(known > 0, np.arange(len(hit)), 0))
        values = values[last]
    return values


def _round_edges(normal, depth, hit, owner, w, h, size, focal) -> np.ndarray:
    """No real edge is a knife: across about a millimetre the surface turns, and that line catches the light."""
    r = int(np.clip(round(1.1 * focal / (3.4 * size)), 1, 3))
    full = np.zeros((h * w, 3), F)
    full[hit] = normal
    z = np.full(h * w, 1e9, F)
    z[hit] = depth
    who = np.full(h * w, -1, np.int32)
    who[hit] = owner
    total = normal.copy()
    for dx, dy in ((r, 0), (-r, 0), (0, r), (0, -r)):
        at = np.clip(hit + dx + dy * w, 0, w * h - 1)
        same = (who[at] == owner) & (np.abs(z[at] - depth) < 0.012 * size + 2.0)
        total += full[at] * (0.55 * same)[:, None]
    return _unit(total)


def _develop(light: np.ndarray, ss: int) -> np.ndarray:
    """Light → the picture: exposure, a film curve, a little darker in the corners, scaled down."""
    h, w, _c = light.shape
    x = light * 1.12
    x = np.clip(x * (2.51 * x + 0.03) / (x * (2.43 * x + 0.59) + 0.14), 0, 1)  # ACES, as fitted by Narkowicz
    x = x.reshape(h // ss, ss, w // ss, ss, 3).mean(axis=(1, 3))
    yy, xx = np.mgrid[0:h // ss, 0:w // ss]
    d = ((xx / (w / ss) - 0.5) ** 2 + (yy / (h / ss) - 0.5) ** 2) * 2
    x = x * (1 - 0.20 * d ** 1.3)[..., None]
    return (np.clip(x, 0, 1) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)
