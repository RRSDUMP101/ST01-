"""ภาพจำลองของชิ้นงาน for the PC: a small still picture of the 3D model of a part (core/part_sim.py), drawn here without a
graphics card - every triangle with a depth for each pixel, light from above and from one side, the edges in ink.
The phone draws its own (js/sim/); both look at the part from the front left, a little from above."""

from __future__ import annotations

import io
import math

TONE = {  # as the simple painter of the phone (js/sim/painter.js)
    "mill": (104, 118, 126), "steel": (158, 160, 160), "machined": (182, 183, 182), "zinc": (172, 174, 168), "paint": (74, 80, 86),
    "primer": (124, 58, 44), "olive": (82, 84, 54), "stainless": (184, 184, 180), "alu": (198, 199, 200), "checker": (150, 149, 146),
    "mesh": (112, 122, 128), "weld": (150, 146, 138), "rubber": (48, 48, 50), "rust": (134, 84, 54)}
PAPER = ((247, 249, 252), (223, 230, 239))  # top, bottom
SIZE = (480, 320)
FINE = 2  # drawn this much bigger, then made smaller: smooth edges
STYLE = "1"  # changes when the pictures are drawn another way
TURN, TILT = 32.0, 24.0  # degrees: round the part, and down on it


def draw(parts, size: tuple[int, int] = SIZE) -> bytes:
    """JPEG of the bodies [(Mesh, finish)…]."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    W, H = size[0] * FINE, size[1] * FINE
    corners, tones = [], []
    for mesh, finish in parts:
        if mesh.f:
            corners.append(np.asarray(mesh.v, float)[np.asarray(mesh.f, int)])
            tones.append(np.repeat(np.asarray([TONE.get(finish, TONE["mill"])], float), len(mesh.f), 0))
    if not corners:
        raise ValueError("nothing to draw")
    tri, tone = np.concatenate(corners), np.concatenate(tones)
    low, high = tri.min((0, 1)), tri.max((0, 1))
    tri = tri - (low + high) / 2
    a, b = math.radians(TURN), math.radians(TILT)
    right = np.array([math.cos(a), -math.sin(a), 0.0])
    away = np.array([math.sin(a) * math.cos(b), math.cos(a) * math.cos(b), -math.sin(b)])  # from the eye into the picture
    up = np.cross(right, away)
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    length = np.linalg.norm(normal, axis=1)
    keep = length > 1e-9
    tri, tone, normal = tri[keep], tone[keep], normal[keep] / length[keep, None]
    seen = normal @ away < 1e-6  # the faces that look at the eye
    tri, tone, normal = tri[seen], tone[seen], normal[seen]
    if not len(tri):
        raise ValueError("nothing to draw")
    x, y, z = tri @ right, -(tri @ up), tri @ away
    scale = min(W * 0.84 / max(np.ptp(x), 1e-6), H * 0.76 / max(np.ptp(y), 1e-6))
    ox, oy = W / 2 - (x.max() + x.min()) / 2 * scale, H * 0.48 - (y.max() + y.min()) / 2 * scale
    x, y = x * scale + ox, y * scale + oy
    z = z / max(np.ptp(z), 1e-6)
    # light from above and from the front left; a soft window in what the steel mirrors
    mirrored = away - 2 * (normal @ away)[:, None] * normal
    gleam = np.clip(1 - np.abs(mirrored[:, 2] - 0.62) / 0.4, 0, 1)
    light = 0.56 + 0.34 * np.clip(normal[:, 2], 0, 1) + 0.20 * np.clip(-normal[:, 0] * 0.5 - normal[:, 1] * 0.8, 0, 1) \
        - 0.12 * np.clip(-normal[:, 2], 0, 1) + 0.22 * gleam ** 2
    rgb = np.clip(tone * light[:, None], 0, 255)
    depth, which = np.full((H, W), np.inf), np.full((H, W), -1, dtype=np.int32)
    for i in range(len(tri)):
        (xa, xb, xc), (ya, yb, yc), (za, zb, zc) = x[i], y[i], z[i]
        det = (xb - xa) * (yc - ya) - (xc - xa) * (yb - ya)
        if abs(det) < 1e-9:
            continue
        x0, x1 = max(0, math.ceil(min(xa, xb, xc) - 0.5)), min(W - 1, math.floor(max(xa, xb, xc) - 0.5))
        y0, y1 = max(0, math.ceil(min(ya, yb, yc) - 0.5)), min(H - 1, math.floor(max(ya, yb, yc) - 0.5))
        if x1 < x0 or y1 < y0:
            continue
        dx, dy = np.arange(x0, x1 + 1) + 0.5 - xa, (np.arange(y0, y1 + 1) + 0.5 - ya)[:, None]
        u = (dx * (yc - ya) - dy * (xc - xa)) / det
        v = (dy * (xb - xa) - dx * (yb - ya)) / det
        at = za + u * (zb - za) + v * (zc - za)
        d = depth[y0:y1 + 1, x0:x1 + 1]
        hit = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (at < d)
        d[hit] = at[hit]
        which[y0:y1 + 1, x0:x1 + 1][hit] = i
    part = which >= 0
    picture = np.linspace(PAPER[0], PAPER[1], H)[:, None, :].repeat(W, 1)
    # the shadow on the floor below it
    foot = [(px, py, low[2] - (low[2] + high[2]) / 2) for px, py in
            ((low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1]))]
    middle = np.array([(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, 0])
    ground = [((np.array(p) - middle) @ right * scale + ox, -((np.array(p) - middle) @ up) * scale + oy) for p in foot]
    dark = Image.new("L", (W, H), 0)
    ImageDraw.Draw(dark).polygon([(float(px), float(py)) for px, py in ground], fill=80)
    dark = np.asarray(dark.filter(ImageFilter.GaussianBlur(W * 0.02)), float)[..., None] / 255
    picture = picture * (1 - dark) + np.array([40, 58, 82]) * dark
    # ink where a face meets a face that looks elsewhere, or the part ends
    face, far = np.where(part[..., None], normal[which], 0.0), np.where(part, depth, 9.0)
    ink = np.zeros((H, W), bool)
    for axis in (0, 1):
        here, there = [slice(None)] * 2, [slice(None)] * 2
        here[axis], there[axis] = slice(0, -1), slice(1, None)
        here, there = tuple(here), tuple(there)
        edge = ((face[here] * face[there]).sum(-1) < 0.86) & (part[here] | part[there]) | (np.abs(far[here] - far[there]) > 0.05)
        ink[here] |= edge
        ink[there] |= edge
    colour = np.where(part[..., None], rgb[which], picture)
    colour[ink] *= 0.45
    out = Image.fromarray(np.clip(colour, 0, 255).astype("uint8")).resize(size, Image.LANCZOS)
    data = io.BytesIO()
    out.save(data, "JPEG", quality=88)
    return data.getvalue()
