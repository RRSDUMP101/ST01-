"""How the surface of a part looks: round where it is round, sharp where it is sharp, and made of its material.

A mesh knows flat triangles only. `corner_normals` finds the real direction of the surface at every corner (a tube of
18 flat strips then looks round) and `crease_edges` the edges a person would draw. By the library of `native` where
it is there, else by numpy.
"""

from __future__ import annotations

import math
import re

import numpy as np

from .. import native

ROUND = math.radians(42)  # triangles that meet flatter than this belong to one round surface
SHARP = math.radians(28)  # … and an edge sharper than this is drawn as a line
GRID = 50.0  # corners closer than 1/50 mm are one


def _vertices(tri: np.ndarray) -> np.ndarray:
    """(T, 3): the number of the point each corner is at."""
    q = np.round((tri.reshape(-1, 3) - tri.reshape(-1, 3).min(axis=0)) * GRID).astype(np.int64)
    span = q.max(axis=0) + 1
    return np.unique((q[:, 0] * span[1] + q[:, 1]) * span[2] + q[:, 2], return_inverse=True)[1].reshape(-1, 3)


def corner_normals(tri: np.ndarray, normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the triangles that are part of a round surface, their three corner normals). The faces round a corner count by
    their area and their angle there (however a strip was cut into triangles): a big flat face stays flat to its edge, and the bend beside it runs into it without a step."""
    none = np.zeros(0, np.int64), np.zeros((0, 3, 3), np.float32)
    if len(tri) < 3:
        return none
    if native.LIB:
        tri, normals = np.ascontiguousarray(tri, dtype=np.float64), np.ascontiguousarray(normals, dtype=np.float64)
        which, bent = np.empty(len(tri), np.int64), np.empty((len(tri), 3, 3), np.float32)
        n = native.LIB.rrs_corner_normals(native.ptr(tri), native.ptr(normals), len(tri), math.cos(ROUND), native.ptr(which), native.ptr(bent))
        if n >= 0:
            return which[:n].copy(), bent[:n].copy()
    v = _vertices(tri).ravel()
    order = np.argsort(v, kind="stable")
    face = order // 3
    n = normals[face]
    start = np.nonzero(np.diff(v[order], prepend=-1))[0]
    size = np.diff(np.append(start, len(order)))
    # corners where all faces lie in one plane need no work: most of a sheet
    first = np.repeat(start, size)
    bent = np.maximum.reduceat(1.0 - np.einsum("ij,ij->i", n, n[first]), start) > 1e-4
    keep = np.nonzero(np.repeat(bent, size))[0]
    if not len(keep):
        return none
    size, start = size[bent], start[bent]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    sides = tri[:, [1, 2, 0]] - tri
    sides /= np.maximum(np.linalg.norm(sides, axis=2), 1e-12)[:, :, None]
    angle = np.arccos(np.clip(-np.einsum("ijk,ijk->ij", sides, sides[:, [2, 0, 1]]), -1, 1)).ravel()[order]
    count = np.repeat(size, size)  # each corner is compared with all the corners at its point
    out = n.astype(np.float64)
    cos = math.cos(ROUND)
    ends = np.cumsum(count)
    cuts = [0, *np.searchsorted(ends, np.arange(2_000_000, ends[-1], 2_000_000)).tolist(), len(keep)]
    base = np.repeat(start, size)
    for i, j in zip(cuts, cuts[1:]):
        if j <= i:
            continue
        m = count[i:j]
        a = np.repeat(np.arange(i, j), m)
        step = np.arange(len(a)) - np.repeat(np.cumsum(m) - m, m)
        b = np.repeat(base[i:j], m) + step
        near = np.einsum("ij,ij->i", n[keep[a]], n[b]) > cos
        a, b = a[near] - i, b[near]
        w = area[face[b]] * angle[b] + 1e-12
        for axis in range(3):
            out[keep[i:j], axis] = np.bincount(a, weights=n[b, axis] * w, minlength=j - i)
    out /= np.maximum(np.linalg.norm(out, axis=1), 1e-12)[:, None]
    corners = np.empty_like(out)
    corners[order] = out
    corners = corners.reshape(-1, 3, 3)
    turned = np.einsum("ijk,ik->ij", corners, normals).min(axis=1) < 0.9998  # a degree or more somewhere
    which = np.nonzero(turned)[0]
    return which, corners[which].astype(np.float32)


def crease_edges(tri: np.ndarray, normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(edges (E, 2, 3), the normals of the two faces that meet there (E, 2, 3)): bends sharper than SHARP and open ends."""
    if not len(tri):
        return np.zeros((0, 2, 3)), np.zeros((0, 2, 3))
    if native.LIB:
        tri, normals = np.ascontiguousarray(tri, dtype=np.float64), np.ascontiguousarray(normals, dtype=np.float64)
        edges = np.empty((3 * len(tri), 3), np.int64)
        n = native.LIB.rrs_crease_edges(native.ptr(tri), native.ptr(normals), len(tri), math.cos(SHARP), native.ptr(edges))
        if n >= 0:
            f1, s, f2 = edges[:n].T
            return np.stack([tri[f1, s], tri[f1, (s + 1) % 3]], axis=1), np.stack([normals[f1], normals[f2]], axis=1)
    v = _vertices(tri)
    a, b = np.concatenate([v[:, 0], v[:, 1], v[:, 2]]), np.concatenate([v[:, 1], v[:, 2], v[:, 0]])
    face, side = np.tile(np.arange(len(tri)), 3), np.repeat(np.arange(3), len(tri))
    real = a != b
    a, b, face, side = a[real], b[real], face[real], side[real]
    key = np.minimum(a, b) * (int(v.max()) + 1) + np.maximum(a, b)
    order = np.argsort(key, kind="stable")
    key, face, side = key[order], face[order], side[order]
    start = np.nonzero(np.diff(key, prepend=-1))[0]
    size = np.diff(np.append(start, len(key)))
    f1, f2 = face[start], face[np.where(size > 1, start + 1, start)]
    sharp = (size == 1) | (np.einsum("ij,ij->i", normals[f1], normals[f2]) < math.cos(SHARP))
    f1, f2, s = f1[sharp], f2[sharp], side[start][sharp]
    return np.stack([tri[f1, s], tri[f1, (s + 1) % 3]], axis=1), np.stack([normals[f1], normals[f2]], axis=1)


# --------------------------------------------------------------------------- materials
# what RRS builds (brochure, photo of the hoist): the body painted white, the frames and the hoist black, hinges, latches
# and bolts zinc-plated, the rod of the ram chromed. (colour, how much it shines, 0 = paint … 1 = polished metal)
MATERIALS = {
    "ขาว": ("#EDEFF1", 0.22, 0.0),
    "ดำ": ("#555B64", 0.34, 0.0),  # lighter than the paint, or nothing could be told apart in it
    "ชุบซิงค์": ("#C3C8CD", 0.45, 0.35),
    "โครเมียม": ("#D9DEE3", 0.8, 0.9),
    "ยาง": ("#3A3C40", 0.05, 0.0),
    "เหล็ก": ("#A3A8AE", 0.35, 0.3),  # bare or not yet painted
    "อะลูมิเนียม": ("#C2C6CB", 0.35, 0.4),
    "แผ่นตีนไก่": ("#B4B9BF", 0.35, 0.35),  # chequered plate
    "เงิน": ("#D3D7DB", 0.4, 0.1),  # silver paint: rims
    "พลาสติกดำ": ("#34373C", 0.2, 0.0),
    "เลนส์แดง": ("#C8141C", 0.8, 0.0),
    "เลนส์ส้ม": ("#F08A12", 0.8, 0.0),
}
BODY = "ขาว"  # the paint of the body: what AssemblyModel.paint changes


def material(part, group: str = "", paint: str = "") -> tuple[str, float, float]:
    """(colour, shine, metal) of a part as RRS paints it; where nothing tells, its own colour. `paint`: the colour of the body."""
    kind = material_name(part, group, paint)
    return MATERIALS.get(kind, (kind, 0.22, 0.0))


def material_name(part, group: str = "", paint: str = "") -> str:
    """What a part is made of (a key of MATERIALS), told by the kind of body it belongs to; else its colour."""
    kind = _material_name(part, group)
    return paint if paint and kind == BODY else kind


def _material_name(part, group: str) -> str:
    name, group = part.name, group or part.group
    if part.look:
        return part.look
    if part.fix:
        kind = "ชุบซิงค์"
    elif not name:
        return part.color
    elif _CHROME.search(name):
        kind = "โครเมียม"
    elif _ZINC.search(name) or group in ("บานพับหัวอัดจารบี", "คันกลอน", "ตะขอผ้าใบ") or group.startswith("สลัก"):
        kind = "ชุบซิงค์"
    elif "ลูกยาง" in name:
        kind = "ยาง"
    elif group in BLACK or (group == "พื้น กระดูกพื้น" and "กระดูก" in name):
        kind = "ดำ"
    elif group in WHITE:
        kind = "ขาว"
    else:
        return part.color
    return kind


_CHROME = re.compile("ก้านลูกสูบ|^แกน$")
_ZINC = re.compile(r"(?i)สกรู|โบลต์|น็อต|แหวนรอง|สลัก|เพลา|บู๊ช|bolt|screw|\bpin\b|washer|\bnut\b")
BLACK = {"โครงบน (คานกระบะ)", "โครงล่าง (ซับเฟรม)", "ขายึดแชสซี", "ฐานเครน", "ชุดยกไฮดรอลิก", "จุดหมุนท้าย"}
WHITE = {"พื้น กระดูกพื้น", "เสาหัว–ท้าย", "แก๊ปหน้า", "กรอบไฟท้าย", "กรอบฝาถังน้ำมัน", "คอเติมน้ำมัน", "จุดหมุนบานสวิง", "บานสวิง",
         "ฝาข้าง ฝาท้าย", "ราวบน (ตะแกรงคอกสูง)", "ราวล่าง", "บังโคลน"}


def shade(normals: np.ndarray, base: np.ndarray, shine: np.ndarray, metal: np.ndarray, light: np.ndarray, view: np.ndarray) -> np.ndarray:
    """Colours (n, 3, 0 … 255) of surfaces with these normals. `light` and `view`: the way the light and the camera look."""
    to_light, to_eye = -light, -view
    up = normals[:, 2]
    key = np.clip(normals @ to_light, 0, 1)
    fill = np.clip(normals @ (to_eye * 0.8 - to_light * 0.6), 0, 1)  # a weak light from the other side: no black faces
    level = 0.50 + 0.11 * up + 0.46 * key + 0.12 * fill
    half = to_light + to_eye
    half = half / np.linalg.norm(half)
    glint = shine * np.clip(normals @ half, 0, 1) ** 28 * 0.75
    if np.any(metal > 0):  # bright metal mirrors the sky, the horizon and the ground
        mirror = 2 * (normals @ to_eye)[:, None] * normals - to_eye
        z = mirror[:, 2]
        sky = np.where(z > 0, 0.72 + 0.42 * z, 0.62 + 0.35 * z) - 0.40 * np.exp(-(z / 0.13) ** 2)
        level = level * (1 - metal) + sky * metal
    return np.clip(base * level[:, None] + 255.0 * glint[:, None], 0, 255)


def hollows(depth: np.ndarray, width: int, height: int, reach: float) -> np.ndarray:
    """How dark each pixel is because it lies in a corner or a gap (0 … 1), from the depth picture (mm) alone: a pixel
    that is farther than the middle of two opposite neighbours is in a hollow. `reach`: pixels."""
    d = depth.reshape(height, width).astype(np.float32)
    total = np.zeros_like(d)
    rounds = ((1.0, 0.0), (0.7, 0.7), (0.0, 1.0), (-0.7, 0.7), (0.9, 0.4), (0.4, 0.9), (-0.4, 0.9), (-0.9, 0.4))
    for n, (cx, cy) in enumerate(rounds):
        for part in ((1.0,) if n % 2 else (0.45,)):
            dx, dy = round(cx * reach * part), round(cy * reach * part)
            pad_x, pad_y = abs(dx) + 1, abs(dy) + 1
            big = np.pad(d, ((pad_y, pad_y), (pad_x, pad_x)), mode="edge")
            one = big[pad_y + dy:pad_y + dy + height, pad_x + dx:pad_x + dx + width]
            two = big[pad_y - dy:pad_y - dy + height, pad_x - dx:pad_x - dx + width]
            yield_mm = 90.0  # a wall this much nearer is as dark as it gets; what is far in front casts nothing
            c = np.clip(d - one, -yield_mm, yield_mm) + np.clip(d - two, -yield_mm, yield_mm)
            total += np.clip(c / yield_mm, 0, 1)
    dark = total / len(rounds)
    dark = np.pad(dark, 1, mode="edge")
    dark = (dark[:-2, 1:-1] + dark[2:, 1:-1] + dark[1:-1, :-2] + dark[1:-1, 2:] + 2 * dark[1:-1, 1:-1]) / 6
    return np.clip((dark - 0.04) * 0.75, 0, 0.36)
