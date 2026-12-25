"""A depth buffer with numpy only: which triangle is nearest to the camera at each pixel.

Sorting whole parts from far to near cannot be right for parts whose boxes run through one another - a hoist inside
its frame, a beam in the fold of the floor - and the one below then shows through the one above. Here every pixel is
decided by itself. No OpenGL: it works the same on an office PC, in a remote desktop and in a test without a screen.
Where the library of `native` is there, it does this work in a fraction of the time; the picture is the same.
"""

from __future__ import annotations

import numpy as np

from .. import native

INDEX_BITS = 24  # a key is the depth in the high bits and the number of the triangle in the low ones …
INDEX_MASK = np.uint64((1 << INDEX_BITS) - 1)
EMPTY = np.uint64(0xFFFFFFFFFFFFFFFF)  # … so the smallest key at a pixel is the nearest triangle
FAR = 2.0e6  # mm added to a depth so that it is never negative
STEPS = 64.0  # steps of depth in a mm
CHUNK = 3_000_000  # pixels filled in one go (memory)


def new_buffer(width: int, height: int) -> np.ndarray:
    return np.full(width * height, EMPTY, dtype=np.uint64)


def depth_of(buffer: np.ndarray) -> np.ndarray:
    """The depth in mm at each pixel (very far where nothing is)."""
    return (buffer >> np.uint64(INDEX_BITS)).astype(float) / STEPS - FAR


def with_pixels(tri: np.ndarray, width: int, height: int) -> np.ndarray:
    """The triangles (their numbers) that can have the middle of a pixel of the picture in them."""
    x, y = tri[:, :, 0], tri[:, :, 1]
    x0, x1 = np.minimum(np.minimum(x[:, 0], x[:, 1]), x[:, 2]), np.maximum(np.maximum(x[:, 0], x[:, 1]), x[:, 2])
    y0, y1 = np.minimum(np.minimum(y[:, 0], y[:, 1]), y[:, 2]), np.maximum(np.maximum(y[:, 0], y[:, 1]), y[:, 2])
    return np.nonzero((np.ceil(x1 - 0.5) > np.ceil(x0 - 0.5)) & (np.ceil(y1 - 0.5) > np.ceil(y0 - 0.5))
                      & (x1 > 0) & (x0 < width) & (y1 > 0) & (y0 < height))[0]


def fill(buffer: np.ndarray, width: int, height: int, tri: np.ndarray, first: int = 0, bias: np.ndarray | None = None,
         picked: bool = False) -> None:
    """Draw triangles (n, 3, 3) - x and y in pixels, z the distance from the camera in mm - into the buffer; the
    k-th is number `first` + k. A pixel belongs to the triangle its middle is in, and an edge shared by two triangles
    is worked out the same way for both: no gap and no overlap between them. `bias`: mm added to the depth of each.
    `picked`: `with_pixels` was already done."""
    if not len(tri):
        return
    if native.LIB:
        native.fill(buffer, width, height, tri, first, bias)
        return
    which = np.arange(len(tri)) if picked else with_pixels(tri, width, height)
    tri = tri[which].astype(np.float64)
    if not len(tri):
        return
    bias = bias[which] if bias is not None else None
    rows = np.arange(len(tri))
    order = np.argsort(tri[:, :, 1], axis=1, kind="stable")
    p = tri[rows[:, None], order]  # corners from the top of the picture to the bottom
    y0, y1, y2 = p[:, 0, 1], p[:, 1, 1], p[:, 2, 1]
    top = np.clip(np.ceil(y0 - 0.5), 0, height).astype(np.int64)
    end = np.clip(np.ceil(y2 - 0.5), 0, height).astype(np.int64)
    a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    det = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    inside = (p[:, :, 0].max(axis=1) > 0) & (p[:, :, 0].min(axis=1) < width)
    keep = np.nonzero((end > top) & (np.abs(det) > 1e-9) & inside)[0]
    if not len(keep):
        return
    p, a, b, det, top, end = p[keep], a[keep], b[keep], det[keep], top[keep], end[keep]
    zx = (a[:, 2] * b[:, 1] - b[:, 2] * a[:, 1]) / det  # how the depth grows with x and with y
    zy = (b[:, 2] * a[:, 0] - a[:, 2] * b[:, 0]) / det
    z0 = p[:, 0, 2] + (bias[keep] if bias is not None else 0.0) + FAR
    # one row of pixels of one triangle: from the long edge to the short one of that height
    count = end - top
    t = np.repeat(np.arange(len(keep)), count)
    y = np.arange(len(t)) - np.repeat(np.cumsum(count) - count, count) + top[t]
    yc = y + 0.5
    with np.errstate(divide="ignore", invalid="ignore"):
        slope = np.stack(((p[:, 2, 0] - p[:, 0, 0]) / (p[:, 2, 1] - p[:, 0, 1]), (p[:, 1, 0] - p[:, 0, 0]) / (p[:, 1, 1] - p[:, 0, 1]),
                          (p[:, 2, 0] - p[:, 1, 0]) / (p[:, 2, 1] - p[:, 1, 1])))
    long = p[t, 0, 0] + (yc - p[t, 0, 1]) * slope[0, t]
    low = (yc >= p[t, 1, 1]).astype(np.int64)  # below the middle corner: the second short edge
    short = p[t, low, 0] + (yc - p[t, low, 1]) * slope[1 + low, t]
    left = np.clip(np.ceil(np.minimum(long, short) - 0.5), 0, width).astype(np.int64)
    right = np.clip(np.ceil(np.maximum(long, short) - 0.5), 0, width).astype(np.int64)
    some = np.nonzero(right > left)[0]
    if not len(some):
        return
    t, y, left, n = t[some], y[some], left[some], (right - left)[some]
    start = z0[t] + (left + 0.5 - p[t, 0, 0]) * zx[t] + (y + 0.5 - p[t, 0, 1]) * zy[t]
    grow = zx[t]
    number = (which[keep[t]] + first).astype(np.uint64)
    base = y * width + left
    ends = np.cumsum(n)
    cuts = [0, *np.searchsorted(ends, np.arange(CHUNK, ends[-1], CHUNK)).tolist(), len(n)]
    for i, j in zip(cuts, cuts[1:]):
        if j <= i:
            continue
        m = n[i:j]
        step = np.arange(int(m.sum())) - np.repeat(np.cumsum(m) - m, m)
        z = np.repeat(start[i:j], m) + step * np.repeat(grow[i:j], m)
        key = (np.maximum(z * STEPS, 0.0).astype(np.uint64) << np.uint64(INDEX_BITS)) | np.repeat(number[i:j], m)
        np.minimum.at(buffer, np.repeat(base[i:j], m) + step, key)


def line_pixels(ends: np.ndarray, width: int, height: int, thick: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Lines (n, 2, 3) as pixels: (which pixel, its depth, which line), `thick` pixels wide, cut at the picture's edge."""
    none = np.zeros(0, np.int64)
    if not len(ends):
        return none, np.zeros(0), none
    a, d = ends[:, 0], ends[:, 1] - ends[:, 0]
    # only the stretch of a line that is in the picture: zoomed in on a bolt, a long beam is a hundred thousand pixels
    t0, t1 = np.zeros(len(ends)), np.ones(len(ends))
    with np.errstate(divide="ignore", invalid="ignore"):
        for axis, size in ((0, width), (1, height)):
            u, v = (-2.0 - a[:, axis]) / d[:, axis], (size + 2.0 - a[:, axis]) / d[:, axis]
            flat = np.abs(d[:, axis]) < 1e-9
            out = flat & ((a[:, axis] < -2) | (a[:, axis] > size + 2))
            t0 = np.maximum(t0, np.where(flat, 0.0, np.minimum(u, v)))
            t1 = np.where(out, -1.0, np.minimum(t1, np.where(flat, 1.0, np.maximum(u, v))))
    ok = np.nonzero(t1 > t0)[0]
    if not len(ok):
        return none, np.zeros(0), none
    a, d, t0, t1 = a[ok], d[ok], t0[ok], t1[ok]
    n = np.ceil(np.abs(d[:, :2]).max(axis=1) * (t1 - t0)).astype(np.int64) + 2  # a little closer than a pixel: no gaps
    which = np.repeat(np.arange(len(ok)), n)
    k = np.arange(len(which)) - np.repeat(np.cumsum(n) - n, n)
    t = t0[which] + (t1 - t0)[which] * k / np.maximum(n[which] - 1, 1)
    at = a[which] + d[which] * t[:, None]
    shift = np.arange(thick) - (thick - 1) / 2
    dx, dy = (g.ravel() for g in np.meshgrid(shift, shift))
    x = np.floor(at[:, 0, None] + dx).astype(np.int64).ravel()
    y = np.floor(at[:, 1, None] + dy).astype(np.int64).ravel()
    z, line = np.repeat(at[:, 2], len(dx)), np.repeat(ok[which], len(dx))
    good = (x >= 0) & (x < width) & (y >= 0) & (y < height)
    return (y * width + x)[good], z[good], line[good]
