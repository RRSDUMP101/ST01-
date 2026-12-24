"""The workshop the simulated pictures of the PC are taken in (core/still.py): its light, its concrete floor and what rolling,
storing and handling leave on steel. The same room as on the phones (resources/mobile/js/sim/glsl.js and light.js), worked out
with numpy: no graphics card is needed. Lengths are millimetres, those of the light metres; Z is up.

The steel and the concrete are the same every time and take long to work out (20 s on an older Mac), so each computer does it
once and keeps them as files (keep_in); without a folder they are worked out again in every start of the program."""

from __future__ import annotations

import logging
import math
import os
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
F = np.float32
STYLE = "1"  # changes when the steel or the concrete is made another way
_home: Path | None = None  # where the files are
_LOCKS: dict = defaultdict(threading.Lock)  # each texture is made once, not once for each thread
CELLS = 512


@lru_cache(maxsize=None)
def _table(k: int) -> np.ndarray:
    """Two random numbers 0..1 for every cell of a grid; k: another set."""
    return np.random.Generator(np.random.PCG64(7919 + k)).random((CELLS * CELLS, 2), dtype=F)


def _cells(ix, iy, k: int, n: int = CELLS):
    return _table(k).take(np.mod(iy, n) * CELLS + np.mod(ix, n), axis=0)


def noise(x, y, n: int = CELLS):
    """Gradient noise, about -1..1; repeats after n cells."""
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = (x - x0).astype(F), (y - y0).astype(F)
    ix, iy = np.mod(x0.astype(np.int32), n), np.mod(y0.astype(np.int32), n)
    jx, jy = np.mod(ix + 1, n), np.mod(iy + 1, n) * CELLS
    iy = iy * CELLS
    table = _table(0)
    ux, uy = (fx * fx * fx * (fx * (fx * 6 - 15) + 10)), (fy * fy * fy * (fy * (fy * 6 - 15) + 10))

    def at(cx, cy, dx, dy):
        g = table.take(cy + cx, axis=0)
        return (g[..., 0] * 2 - 1) * dx + (g[..., 1] * 2 - 1) * dy

    top = at(ix, iy, fx, fy)
    top += (at(jx, iy, fx - 1, fy) - top) * ux
    low = at(ix, jy, fx, fy - 1)
    low += (at(jx, jy, fx - 1, fy - 1) - low) * ux
    return (top + (low - top) * uy) * F(1.55)


def smooth(a: float, b: float, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def mix(a, b, k):
    return a + (b - a) * k


class Texture:
    """A square picture that repeats, with smaller copies for what is far away."""

    def __init__(self, data: np.ndarray):
        data = data.astype(F)
        self.n, c = data.shape[0], data.shape[2]
        levels = [data]
        while levels[-1].shape[0] > 1:
            d = levels[-1]
            levels.append((d[::2, ::2] + d[1::2, ::2] + d[::2, 1::2] + d[1::2, 1::2]) / 4)
        self.levels = len(levels)
        self.start = np.cumsum([0] + [lv.shape[0] ** 2 for lv in levels[:-1]]).astype(np.int32)
        self.data = np.concatenate([lv.reshape(-1, c) for lv in levels])

    def at(self, u, v, wide, dice) -> np.ndarray:
        """(points, channels) at u, v (1 = the whole picture); wide: how much of it a pixel covers; dice: a random number for
        each point, chooses between two of the copies so that no border is seen."""
        level = np.clip((np.log2(np.maximum(wide * self.n, 1e-6)) + dice).astype(np.int32), 0, self.levels - 1)
        n = np.right_shift(self.n, level)
        x, y = u * n - F(0.5), v * n - F(0.5)
        x0, y0 = np.floor(x), np.floor(y)
        fx, fy = (x - x0).astype(F)[:, None], (y - y0).astype(F)[:, None]
        ix, iy = x0.astype(np.int32) & (n - 1), y0.astype(np.int32) & (n - 1)
        jx, jy = (ix + 1) & (n - 1), ((iy + 1) & (n - 1)) * n
        start = self.start[level]
        iy = iy * n + start
        jy = jy + start
        top = self.data.take(iy + ix, axis=0)
        top += (self.data.take(iy + jx, axis=0) - top) * fx
        low = self.data.take(jy + ix, axis=0)
        low += (self.data.take(jy + jx, axis=0) - low) * fx
        top += (low - top) * fy
        return top


def keep_in(folder) -> None:
    global _home
    _home = Path(folder)


def _file(name: str) -> Path | None:
    return _home / f"{name}-{STYLE}.npy" if _home is not None else None


def _kept(name: str, make) -> Texture:
    """What make() works out, from its file when there is one."""
    file = _file(name)
    if file is not None and file.is_file():
        try:
            data = np.load(file, allow_pickle=False)
            if data.dtype == np.float16 and data.ndim == 3 and data.shape[0] == data.shape[1] and data.shape[2] == 4:
                return Texture(data)
        except (OSError, ValueError, EOFError) as exc:
            log.warning("%s: %s", file, exc)  # cut off or damaged: made again
    data = make().astype(np.float16)  # half as big, and still finer than the 256 steps of a picture
    if file is not None:
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_suffix(f".{threading.get_ident()}.tmp")
            with open(tmp, "wb") as f:
                np.save(f, data)
            tmp.replace(file)
            for old in file.parent.glob(f"{name}-*.npy"):
                if old != file:
                    old.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("%s: %s", file, exc)  # a full disk: made again next time
    return Texture(data)


def prepare(stopped=lambda: False) -> None:
    """Works out and keeps what has no file yet, so that the first picture does not have to wait for it."""
    for name, get in (("metal", metal), ("grain", grain), *((f"floor{half:.0f}", lambda h=half: floor(h / 1.2)) for half in FLOORS)):
        file = _file(name)
        if file is None or stopped():
            return
        if not file.is_file():
            try:
                get()
            except RuntimeError as exc:  # the program ended meanwhile: made at the next start
                log.info("%s: %s", name, exc)
                return


def _unit_grid(n: int):
    a = (np.arange(n, dtype=F) + F(0.5)) / n
    return np.meshgrid(a, a)


# ---- steel ----------------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _metal() -> Texture:
    return _kept("metal", _make_metal)


def _make_metal() -> np.ndarray:
    """Clouds of the scale, streaks along the rolling direction (u), specks, scratches."""
    n = 512
    x, y = _unit_grid(n)

    def per(px, py, nx, ny=None):
        ny = ny or nx
        # as many cells across as down: the noise repeats after the same number in both directions
        return _per(px * nx, py * ny, nx, ny)

    c = per(x, y, 3) * .5 + per(x + .37, y + .37, 7) * .30 + per(x + .11, y + .11, 15) * .22 + per(x + .71, y + .71, 31) * .16 \
        + per(x + .53, y + .53, 67) * .12
    bend = y + per(x + .2, y + .2, 2, 3) * F(.012)
    s = per(x, bend, 2, 23) * .34 + per(x + .43, bend + .43, 3, 61) * .36 + per(x + .17, bend + .17, 5, 139) * .34 \
        + per(x + .83, bend + .83, 9, 251) * .30
    gx, gy = x * 44, y * 44
    kx, ky = np.floor(gx).astype(np.int32), np.floor(gy).astype(np.int32)
    ragged = per(x + .4, y + .4, 97) * F(.10)
    spot = np.zeros((n, n), F)
    for j in (-1, 0, 1):
        for i in (-1, 0, 1):
            r, w = _cells(kx + i, ky + j, 3, 44), _cells(kx + i, ky + j, 4, 44)
            d = np.hypot(gx - kx - i - r[..., 0], gy - ky - j - r[..., 1]) + ragged
            z = .05 + .20 * w[..., 1] ** 3
            spot = np.maximum(spot, np.where(w[..., 0] < .22, smooth(0, 1, (z * 1.5 - d) / (z * 1.1)) * (.4 + .6 * r[..., 1]), 0))
    scratch = np.zeros((n, n), F)
    for k in range(46):
        r, w, e = (_table(5 + q)[k] for q in range(3))
        dx, dy = x - r[0], y - r[1]
        dx, dy = dx - np.floor(dx + F(.5)), dy - np.floor(dy + F(.5))
        a = (w[0] - .5) * .5 if k < 34 else w[0] * math.pi
        dx, dy = dx * F(math.cos(a)) + dy * F(math.sin(a)), dy * F(math.cos(a)) - dx * F(math.sin(a))
        long, wide = .04 + .20 * w[1] ** 2, max(.0011 + .0012 * e[1], .7 / n)
        off = np.abs(dy + dx * dx * (e[0] - .5) * .5)
        scratch = np.maximum(scratch, smooth(0, 1, (wide * 1.5 - off) / (wide * 1.2)) * smooth(0, 1, (long - np.abs(dx)) / (long * .7)) * (.25 + .75 * e[0]))
    return np.stack([np.clip(.5 + .55 * c, 0, 1), np.clip(.5 + .52 * s, 0, 1), spot, scratch], -1)


def _per(x, y, nx: int, ny: int):
    """noise() that repeats after nx cells across and ny down."""
    if nx == ny:
        return noise(x, y, nx)
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = x - x0, y - y0
    ix, iy = np.mod(x0.astype(np.int32), nx), np.mod(y0.astype(np.int32), ny)
    jx, jy = np.mod(ix + 1, nx), np.mod(iy + 1, ny)
    ux, uy = fx * fx * fx * (fx * (fx * 6 - 15) + 10), fy * fy * fy * (fy * (fy * 6 - 15) + 10)
    table = _table(1)

    def at(cx, cy, dx, dy):
        g = table.take(cy * CELLS + cx, axis=0)
        return (g[..., 0] * 2 - 1) * dx + (g[..., 1] * 2 - 1) * dy

    top = mix(at(ix, iy, fx, fy), at(jx, iy, fx - 1, fy), ux)
    low = mix(at(ix, jy, fx, fy - 1), at(jx, jy, fx - 1, fy - 1), ux)
    return mix(top, low, uy) * F(1.55)


# ---- concrete -------------------------------------------------------------------------------------------------------------------
GRAIN = 280.0  # mm, the tile of the fine grain


@lru_cache(maxsize=1)
def _grain() -> Texture:
    return _kept("grain", _make_grain)


def _make_grain() -> np.ndarray:
    """Grit, the order in which the dark skin wears off, light grains, pores."""
    n = 1024
    x, y = _unit_grid(n)
    qx = x + noise((x + .6) * 11, (y + .6) * 11, 11) * F(.006)
    qy = y + noise((x + .2) * 13, (y + .2) * 13, 13) * F(.006)
    n1, n2, n3, n4 = (noise((qx + a) * k, (qy + a) * k, k) for a, k in ((0, 43), (.31, 97), (.77, 199), (.13, 379)))
    g = n1 * .12 + n2 * .34 + n3 * .46 + n4 * .46
    fleck = n1 * .16 + n2 * .34 + np.abs(n2 - n1) * .3 - .1 + n3 * .60 + n4 * .52
    cx, cy = x * 110, y * 110
    kx, ky = np.floor(cx).astype(np.int32), np.floor(cy).astype(np.int32)
    bright, pit = np.zeros((n, n), F), np.zeros((n, n), F)
    for j in (-1, 0, 1):
        for i in (-1, 0, 1):
            r, e = _cells(kx + i, ky + j, 8, 110), _cells(kx + i, ky + j, 9, 110)
            s = .09 + .26 * e[..., 1] ** 2
            on = smooth(0, 1, (s * 1.4 - np.hypot(cx - kx - i - r[..., 0], cy - ky - j - r[..., 1])) / (s * .8))
            bright = np.maximum(bright, np.where(e[..., 0] < .10, on, 0))
            pit = np.maximum(pit, np.where(e[..., 0] > .90, on, 0))
    return np.stack([.5 + .5 * g, .5 + .42 * fleck, bright, pit], -1)


FLOORS = (300.0, 1000.0, 3200.0, 7000.0)  # mm, half the side of the pieces of floor that are kept
_FLOOR_N = 1024


@lru_cache(maxsize=len(FLOORS))
def _floor(half: float) -> Texture:
    return _kept(f"floor{half:.0f}", lambda: _make_floor(half))


def _make_floor(half: float) -> np.ndarray:
    """A piece of worn workshop concrete: brightness (square root), dark skin worn off, gloss, greenish .. reddish grey."""
    from PIL import Image, ImageDraw

    n, texel = _FLOOR_N, 2 * half / _FLOOR_N
    full = (np.arange(n, dtype=F) + F(.5)) * F(texel) - F(half)
    grids = {}
    for step in (1, 2, 4, 8):  # what changes slowly is worked out for fewer places
        a = full.reshape(-1, step).mean(1)
        grids[step] = np.meshgrid(a, a)

    def big(a):
        return a if a.shape[0] == n else np.asarray(Image.fromarray(a.astype(F), "F").resize((n, n), Image.BICUBIC), F)

    def cloud(place, wave: float, octaves: int, gain: float, squeeze: float = 1.0):
        """place(x, y) → where to look; squeeze: how much closer the waves stand in the closest direction."""
        total, weight, out = 0.0, 1.0, np.zeros((n, n), F)
        turned, shift = np.eye(2), np.zeros(2)
        for _k in range(octaves):
            fade = float(smooth(1.1, 2.6, wave / texel))
            if fade > 0:
                step = next(s for s in (8, 4, 2, 1) if s == 1 or wave / squeeze / texel >= 7 * s)
                x, y = place(*grids[step])
                px = turned[0, 0] * x + turned[0, 1] * y + shift[0]
                py = turned[1, 0] * x + turned[1, 1] * y + shift[1]
                out += big(noise((px / wave).astype(F), (py / wave).astype(F))) * F(weight * fade)
            total += weight
            turn = np.array([[.8, -.6], [.6, .8]])
            turned, shift = turn @ turned, turn @ shift + 137.3
            wave, weight = wave * .5, weight * gain
        return out / F(total)

    def moved(d):
        return lambda x, y: (x + d, y + d)

    def swirls(d, scale, cell, k):
        """Marks of the power trowel: short arcs of fine lines."""
        x, y = grids[1][0] * F(scale) + F(d), grids[1][1] * F(scale) + F(d)
        cx, cy = np.floor(x / cell).astype(np.int32), np.floor(y / cell).astype(np.int32)
        s = np.zeros((n, n), F)
        w = max(5.0, texel * 2.2)
        for j in (-1, 0, 1):
            for i in (-1, 0, 1):
                r, q = _cells(cx + i, cy + j, k), _cells(cx + i, cy + j, k + 1)
                dx, dy = x - (cx + i + r[..., 0]) * F(cell), y - (cy + j + r[..., 1]) * F(cell)
                R, far = cell * (.25 + .65 * q[..., 0]), np.hypot(dx, dy)
                off = np.abs(far - R) / (cell * .2)
                at = np.nonzero(off < 1)
                if not len(at[0]):
                    continue
                off, far, r, q = off[at], far[at], r[at], q[at]
                turn = np.arctan2(dy[at], dx[at]) - q[..., 1] * F(2 * math.pi)
                turn = np.abs(turn - F(2 * math.pi) * np.floor(turn / F(2 * math.pi) + F(.5)))
                on = (1 - off * off) * smooth(1.25, .35, turn)
                s[at] += on * (noise(far / w, turn * 2 + r[..., 0] * 9) + F(.6) * noise(far / (w * 2.7), turn * F(1.3) + 40))
        return s

    def lines(seed: int, cell: float, width: float) -> np.ndarray:
        """Single scratches, one to a square of this side: drawn twice as big, then made smaller."""
        many = int((2 * half / cell) ** 2)
        r = np.random.Generator(np.random.PCG64(seed)).random((many, 6))
        r[:, :2] = r[:, :2] * 1.1 - .05
        thick = width * (.4 + r[:, 5]) / texel  # pixels
        shown = np.minimum(1, thick / .7) * (.3 + .7 * r[:, 4])
        picture = Image.new("L", (2 * n, 2 * n), 0)
        pen = ImageDraw.Draw(picture)
        for (x, y, turn, long, bow, _w), wide, bright in sorted(zip(r.tolist(), thick.tolist(), shown.tolist()), key=lambda k: k[2]):
            if bright < .06:
                continue
            reach, a = cell * (.15 + .75 * long) / texel * 2, turn * math.pi
            ca, sa = math.cos(a), math.sin(a)
            at = [(q * reach, -(q * reach) ** 2 * (bow - .5) * .3 * texel / cell) for q in (-1, -.7, -.35, 0, .35, .7, 1)]
            at = [(x * 2 * n + u * ca - v * sa, y * 2 * n + u * sa + v * ca) for u, v in at]
            for k, part in enumerate((.35, .8, 1, 1, .8, .35)):  # they start and end softly
                pen.line([at[k], at[k + 1]], fill=round(255 * bright * part), width=max(1, round(wide * 2)))
        return np.asarray(picture.resize((n, n), Image.BOX), F) / 255

    def stains() -> np.ndarray:
        """Drops of oil and dirt with ragged borders."""
        cell = 680.0
        ragged = 1 + cloud(moved(0), cell * .09, 3, .6) * F(1.6)
        many = int((2 * half / cell) ** 2 * .3) + 1
        s = np.zeros((n, n), F)
        for x, y, big_, dark_, squeeze in np.random.Generator(np.random.PCG64(41)).random((many, 5)):
            R = cell * (.015 + .05 * big_ ** 2) / texel
            i, j, far = int(x * n), int(y * n), int(R * 3.5) + 2
            rows, cols = slice(max(0, j - far), j + far), slice(max(0, i - far), i + far)
            v, u = np.mgrid[rows.start:min(n, rows.stop), cols.start:min(n, cols.stop)].astype(F)
            edge = R * ragged[rows, cols]
            d = np.hypot((u - F(x * n)) * F(1 + squeeze), v - F(y * n))
            s[rows, cols] = np.maximum(s[rows, cols], smooth(0, 1, (edge * F(1.35) - d) / np.maximum(edge * F(.8), F(1e-3))) * F(.5 + .5 * dark_))
        return s

    with ThreadPoolExecutor(min(4, max(2, (os.cpu_count() or 2) // 2))) as pool:  # none of these needs another one
        def ask(fn, *args):
            return pool.submit(fn, *args)

        large, middle, hue = ask(cloud, moved(0), 1700, 3, .55), ask(cloud, moved(311), 420, 6, .56), ask(cloud, moved(2300), 980, 5, .62)
        bend = ask(cloud, moved(40), 520, 3, .5), ask(cloud, moved(90), 610, 3, .5)
        arc1, arc2 = ask(swirls, 0, 1, 430, 10), ask(swirls, 700, 1.03, 260, 12)
        field, dust, turned_to = ask(cloud, moved(5000), 620, 6, .70), ask(cloud, moved(77), 30, 5, .75), ask(cloud, moved(7000), 900, 2, .5)
        thin1, thin2, dark, drops = ask(lines, 21, 340, 1.1), ask(lines, 27, 130, .5), ask(lines, 33, 900, 5.), ask(stains)
        bx, by = (60 * b.result() for b in bend)

        def bent(m, sx, d):
            def place(x, y):
                step = n // x.shape[0]
                at = slice(step // 2, None, step)
                x, y = x + bx[at, at], y + by[at, at]
                return (m[0][0] * x + m[0][1] * y) * sx + d, m[1][0] * x + m[1][1] * y + d
            return place

        wisp1, wisp2 = ask(cloud, bent(((.94, -.34), (.34, .94)), .16, 0), 42, 5, .72), ask(cloud, bent(((.45, .89), (-.89, .45)), .20, 55), 34, 5, .72)
    large, middle, hue, dust, dark, drops = (k.result() for k in (large, middle, hue, dust, dark, drops))
    hue = hue * F(1.3)
    wisp = mix(wisp1.result(), wisp2.result(), smooth(-.25, .25, turned_to.result()))
    arcs, thin = arc1.result() + F(.7) * arc2.result(), thin1.result() + F(.8) * thin2.result()
    field = field.result() * F(1.9) + large * F(.5) + wisp * F(.50) + arcs * F(.14)
    wear = (field - F(.16 + .24 * min(1.0, half / 2300))) * F(.95)
    v = F(.243) + large * F(.075) + middle * F(.165) + wisp * F(.052) + dust * F(.050) + arcs * F(.019) + thin * F(.060)
    v = v * (1 - dark * F(.16))
    h = dust * F(.6) + wisp * F(.5) + arcs * F(.35) - thin * F(.3)  # its relief in the light of the windows
    v = v + np.clip((np.diff(h, axis=1, append=h[:, -1:]) * F(.7) + np.diff(h, axis=0, append=h[-1:]) * F(.6)) * F(.085), -.045, .045)
    gloss = np.clip(F(.55) + large * F(.3) + middle * F(.3), 0, 1)
    v = mix(v, v * F(.40) + F(.015), drops)
    gloss = mix(gloss, F(.8), drops)
    wear = wear - drops * F(1.2)
    return np.stack([np.sqrt(np.clip(v, .01, 1)), np.clip(.5 + wear * .5, 0, 1), gloss, np.clip(.5 + hue * .62, 0, 1)], -1)


def metal() -> Texture:
    with _LOCKS["metal"]:
        return _metal()


def grain() -> Texture:
    with _LOCKS["grain"]:
        return _grain()


def floor(big: float) -> tuple[Texture, float]:
    """(a piece of floor, half its side) for a part of this length."""
    half = next((h for h in FLOORS if h >= big * 1.1), FLOORS[-1])
    with _LOCKS[half]:
        return _floor(half), half


# ---- the light: a workshop hall with roof windows, open doors and louvres ------------------------------------------------------------
def _inside(x, c, h, b):
    return np.clip((np.minimum(x + b, c + h) - np.maximum(x - b, c - h)) / (2 * b), 0, 1)


def _window(x, c, h, b):
    return F(.5) * (_inside(x, c, h, b) + _inside(x, c, h, b * F(.5)))


ROOF = np.array([(.355, .347, .335), (4.88, 5.2, 5.4)], F)


class Hall:
    """turn: the hall is turned by this angle against the axes of the part."""

    ROWS, COLS = 14, 44

    def __init__(self, turn: float):
        self.cos, self.sin, self.gain = math.cos(turn), math.sin(turn), 1.0
        z = (np.arange(self.ROWS) + .5) / self.ROWS
        a = (np.arange(self.COLS) + .5) / self.COLS * 2 * math.pi
        z, a = np.repeat(z, self.COLS), np.tile(a, self.ROWS)
        c = np.sqrt(1 - z * z)
        rays = np.stack([c * np.cos(a), c * np.sin(a), z], -1).astype(F)
        cos, sin = self.cos, self.sin
        self.cos, self.sin = 1.0, 0.0  # in the axes of the hall
        light = self.seen(np.broadcast_to(np.array([0, 0, .05], F), rays.shape), rays, np.full(len(rays), .09, F))[:, 1].astype(float)
        self.cos, self.sin = cos, sin
        down, omega = float((light * z).sum()), 2 * math.pi / len(light)
        self.gain = math.pi / (down * omega)  # a white floor has a brightness of 1
        self.share = .74 * light / light.sum() + .26 / len(light)
        self.weight = light / (self.share * down)

    def seen(self, p, r, s) -> np.ndarray:
        """The mirror image of the hall at the places p (metres) in the directions r, blurred by s: (n, 3) of light."""
        cos, sin = F(self.cos), F(self.sin)
        px, py, pz = cos * p[:, 0] - sin * p[:, 1], sin * p[:, 0] + cos * p[:, 1], p[:, 2]
        dx, dy, dz = cos * r[:, 0] - sin * r[:, 1], sin * r[:, 0] + cos * r[:, 1], r[:, 2]
        up = np.maximum(dz, F(.02))
        t = (F(6.4) - pz) / up
        cx, cy, w = px + dx * t, py + dy * t, F(.015) + t * s
        lx, ly = dx / up, dy / up
        cr, al = cy * F(.956) + cx * F(.292), cx * F(.956) - cy * F(.292)
        la, lb = ly * F(.956) + lx * F(.292), lx * F(.956) - ly * F(.292)
        bc, ba = w * np.sqrt(1 + la * la), w * np.sqrt(1 + lb * lb)
        sky = _window(cr, 7.6, .95, bc) * F(1.25) + _window(cr, 1.9, .80, bc) * F(.95) + _window(cr, -3.8, .80, bc) * F(.80) \
            + _window(cr, 13.3, .80, bc) * F(.9)
        rib = al / F(1.35)
        rib = np.abs(rib - np.floor(rib + F(.5))) * F(1.35)
        sky *= 1 - F(.8) * mix(_window(rib, 0, .06, np.maximum(ba, F(.02))), F(.09), smooth(.3, .7, ba))
        roof = ROOF[0] + sky[:, None] * ROOF[1]
        is_roof = _window(cx, 0, 12, w * np.sqrt(1 + lx * lx)) * _window(cy, 3, 14, w * np.sqrt(1 + ly * ly)) * (dz > 0)
        # walls: a round hall of 13 m
        ox, oy = px, py - 3
        A = np.maximum(dx * dx + dy * dy, F(1e-4))
        B = ox * dx + oy * dy
        tw = (np.sqrt(np.maximum(B * B - A * (ox * ox + oy * oy - 169), 0)) - B) / A
        z, az = pz + dz * tw, np.arctan2(ox + dx * tw, oy + dy * tw)
        bz, by = F(.03) + tw * s, F(.004) + tw * s / 13
        door1, door2 = _window(az, .80, .20, by) * _window(z, 1.9, 2.1, bz), _window(az, -1.42, .26, by) * _window(z, 1.8, 2.0, bz)
        louvre = _window(z, 5.0, .7, bz) * (F(.35) + F(.65) * _window(az, .1, 1.3, by))
        gear = _window(z, .4, 1.1, bz) * (F(.6) + F(.4) * _window(az, -.35, .3, by))
        wall = (1 - F(.55) * gear)[:, None] * np.array([.30, .293, .28], F) \
            + (door1 * F(5.4) + door2 * F(5.8))[:, None] * np.array([1., 1.02, 1.03], F) + louvre[:, None] * np.array([1.25, 1.32, 1.36], F)
        wall = mix(wall, np.array([.26, .255, .24], F), _window(z, -6, 6, bz)[:, None])
        return mix(wall, roof, is_roof[:, None]) * F(self.gain)

    def directions(self, n: int) -> tuple[np.ndarray, np.ndarray]:
        """n directions the light comes from (n, 3) in the axes of the part and what each counts: the brighter areas of the hall
        more often, spread evenly."""
        k = np.arange(1, n + 1)
        v, u = np.mod(.5 + k * .5698402909980532, 1), np.mod(.5 + k * .7548776662466927, 1)
        rows = self.share.reshape(self.ROWS, self.COLS)
        ends = np.cumsum(rows.sum(1))
        r = np.minimum(np.searchsorted(ends, v, side="right"), self.ROWS - 1)
        v = np.clip((v - (ends[r] - rows.sum(1)[r])) / rows.sum(1)[r], 0, .999)
        out, weight = np.zeros((n, 3)), np.zeros(n)
        for i in range(n):
            row = rows[r[i]]
            end = np.cumsum(row)
            at = u[i] * end[-1]
            q = min(int(np.searchsorted(end, at, side="right")), self.COLS - 1)
            z = max(.03, (r[i] + v[i]) / self.ROWS)
            c, a = math.sqrt(1 - z * z), (q + min(.999, (at - (end[q] - row[q])) / row[q])) / self.COLS * 2 * math.pi
            x, y = c * math.cos(a), c * math.sin(a)
            out[i] = self.cos * x + self.sin * y, self.cos * y - self.sin * x, z
            weight[i] = self.weight[r[i] * self.COLS + q]
        return out.astype(F), (weight / n).astype(F)
