"""ตัวคำนวณภาพความเร็วสูง: the inner loops of the pictures in C (render.c), shared out over the processors.

`LIB` is the library, or None where it is not there (the program run from its source without a C compiler): then the
numpy code that the C code was made from does the same work, slower. `python -m partlist_studio.native.build` makes it.
Nothing here needs a graphics card. RRS_NATIVE=0 switches it off.
"""

from __future__ import annotations

import ctypes
import itertools
import os
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from ctypes import c_double, c_float, c_int32, c_int64, c_uint32, c_void_p
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "render.c"
SUFFIX = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
HANDS = max(1, min(os.cpu_count() or 1, 16))


class Item(ctypes.Structure):
    """One piece of a part in the 3D view (see render.c)."""

    _fields_ = [(n, c_void_p) for n in ("tri", "normals", "bent", "bent_row", "length", "edges", "edge_normals", "edge_length")] + \
        [(n, c_int64) for n in ("count", "n_edges", "first")] + [("off", c_double * 3), ("bias", c_double), ("rgb", c_float * 3)] + \
        [(n, c_float) for n in ("shine", "metal")] + [(n, c_int32) for n in ("cull", "mesh", "lines", "chosen", "skip")]


class Camera(ctypes.Structure):
    _fields_ = [(n, c_double * 3) for n in ("r", "u", "d", "light", "target")] + [(n, c_double) for n in ("zoom", "cx", "cy")] + \
        [(n, c_int32) for n in ("width", "height", "busy")]


class Shot(ctypes.Structure):
    """A simulated photograph while it is made."""

    _fields_ = [(n, c_void_p) for n in ("tri", "flat", "row", "bent", "whose", "looks", "plates", "buffer", "spot", "normal", "turned", "depth",
                                        "light", "other", "known", "known_too", "owner", "ground", "ground_kind")] + \
        [(n, c_double * 3) for n in ("eye", "right", "up", "ahead", "whole", "mid")] + \
        [(n, c_double) for n in ("focal", "away", "size", "floor")] + [("turn", c_float * 9)] + [(n, c_int32) for n in ("w", "h", "plain")]


class Light(ctypes.Structure):
    _fields_ = [("way", c_float * 3), ("u", c_float * 3), ("v", c_float * 3), ("glow", c_float)]


SEEN = np.dtype([("xyz", np.float32, 9), ("number", np.int32)])  # a triangle on the screen
RUN = np.dtype([*((n, np.int64) for n in ("item", "from", "to", "at", "n")), ("low", np.float32), ("high", np.float32)])  # some triangles of one item
_A = c_void_p  # an array: its address, from `ptr`
_I, _L, _D = c_int32, c_int64, c_double
_CALLS = {
    "rrs_fill": (None, _A, _I, _I, _I, _A, _L, _L, _A),
    "rrs_view_gather": (None, _A, _A, _A, _L, _L, _A),
    "rrs_view_draw": (None, _A, _A, _I, _I, _I, _A, _A, _L, _A),
    "rrs_view_shade": (None, _A, _L, _A, _A, _A, _A, _A, _I, _I),
    "rrs_hollow_depth": (None, _A, _I, _I, _A, _I, _I, _I, _I, _I),
    "rrs_hollow_sum": (None, _A, _A, _I, _I, _A, _I, _I, _I),
    "rrs_hollow_dim": (None, _A, _I, _I, _I, _I, _A, _I, _I, _I),
    "rrs_view_lines": (None, _A, _A, _A, _A, _A, _A, _I, _I, _A, _L, _L, _D),
    "rrs_view_ink": (None, _A, _A, _I, c_uint32, _I, _I),
    "rrs_view_half": (None, _A, _I, _I, _A, _I, _I, _I),
    "rrs_shot_surface": (None, _A, _I, _I),
    "rrs_shot_edges": (None, _A, _I, _I, _I),
    "rrs_shadow": (None, _A, _I, _A, _L, _A, _D),
    "rrs_shot_light": (None, _A, _A, _A, _I, _I, _D, _I, _I),
    "rrs_shot_ground": (None, _A, _A, _A, _I, _I, _D, _I, _I),
    "rrs_shot_floor": (_L, _A, _I, _I),
    "rrs_shot_shade": (None, _A, _D, _I, _I),
    "rrs_floor_smooth": (None, _A, _A, _A, _I, _I, _I, _I),
    "rrs_floor_grow": (None, _A, _A, _A, _A, _I, _I, _I, _I),
    "rrs_shot_sum": (None, _A, _I, _I, _I),
    "rrs_shot_calm": (None, _A, _I, _D, _I, _I),
    "rrs_shot_slivers": (None, _A),
    "rrs_shot_develop": (None, _A, _A, _A, _I, _I),
    "rrs_shot_screen": (None, _A, _A, _L, _L),
    "rrs_corner_normals": (_L, _A, _A, _L, _D, _A, _A),
    "rrs_crease_edges": (_L, _A, _A, _L, _D, _A),
    "rrs_through": (None, _A, _L, _A, _A, _L, _L, _A, _A),
    "rrs_turn": (_L, _A, _L, _A, _I, _I, _A, _A),
}


def file() -> Path | None:
    """Where the library is. Its name tells which render.c it was made from (however the lines of that end): one that was
    made from another is not taken. The built program has no source, only its library."""
    if SOURCE.is_file():
        return HERE / f"rrs_render_{zlib.crc32(SOURCE.read_bytes().replace(chr(13).encode(), b'')):08x}{SUFFIX}"
    return next(iter(sorted(HERE.glob(f"rrs_render_*{SUFFIX}"))), None)


def load():
    """The library, or None: not there, or for another processor."""
    name = file()
    if os.environ.get("RRS_NATIVE") == "0" or name is None or not name.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(name))
        lib.rrs_size.restype, lib.rrs_size.argtypes = _L, [_I]
        if [lib.rrs_size(n) for n in range(6)] != [*(ctypes.sizeof(c) for c in (Item, Camera, Shot, Light)), SEEN.itemsize, RUN.itemsize]:
            return None
        for name, (result, *arguments) in _CALLS.items():
            f = getattr(lib, name)
            f.restype, f.argtypes = result, arguments
        return lib
    except (OSError, AttributeError):
        return None


LIB = load()
_pool: ThreadPoolExecutor | None = None


def ptr(array: np.ndarray | None) -> int | None:
    """The address of an array. The array must live as long as it is used."""
    return None if array is None else array.__array_interface__["data"][0]  # .ctypes imports something every time: slow under PySide6


def spread(work, count: int, hands: int = HANDS) -> None:
    """work(0) … work(count - 1), shared out over the processors: ctypes lets go of Python while the C code runs. Whoever
    asks works along, so it goes on even when all the others are busy with another picture."""
    global _pool
    hands = min(hands, count)
    if hands <= 1:
        for k in range(count):
            work(k)
        return
    if _pool is None:
        _pool = ThreadPoolExecutor(max(HANDS - 1, 1), thread_name_prefix="picture")
    turns, going = itertools.count(), [True]

    def some() -> None:
        while going[0] and (k := next(turns)) < count:
            work(k)

    others = [_pool.submit(some) for _ in range(hands - 1)]
    try:
        some()
    except BaseException:
        going[0] = False
        raise
    finally:
        failed = [o.exception() for o in others if not o.cancel()]  # waits: they still write into our arrays
    for wrong in failed:
        if wrong:
            raise wrong


def rows(height: int, work, least: int = 24, share: int = 3) -> None:
    """work(top, end) for bands of rows that together are the picture. A few more bands than processors: they do not all
    take the same time."""
    count = max(1, min(HANDS * share, height // least))
    cuts = [height * k // count for k in range(count + 1)]
    spread(lambda k: work(cuts[k], cuts[k + 1]), count)


def through(tri: np.ndarray, at: np.ndarray, way: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """unfold._through."""
    tri, at, way = (np.ascontiguousarray(a, dtype=np.float64) for a in (tri, at, way))
    far, which = np.empty(len(at)), np.empty(len(at), np.int64)
    count = max(1, min(HANDS * 3, len(at) // 50))
    cuts = [len(at) * k // count for k in range(count + 1)]
    spread(lambda k: LIB.rrs_through(ptr(tri), len(tri), ptr(at), ptr(way), cuts[k], cuts[k + 1], ptr(far), ptr(which)), count)
    return far, which


def turn(tri: np.ndarray, matrix: np.ndarray, shift, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """tri @ matrix.T + shift, but only the triangles that `zbuffer.with_pixels` keeps for a picture of that size: (they,
    their numbers)."""
    tri = np.ascontiguousarray(tri, dtype=np.float64)
    m = np.concatenate([np.asarray(matrix, dtype=np.float64).T.ravel(), np.asarray(shift, dtype=np.float64)])
    out, which = np.empty((len(tri) + 1, 3, 3)), np.empty(len(tri), np.int64)
    n = LIB.rrs_turn(ptr(tri), len(tri), ptr(m), width, height, ptr(out), ptr(which))
    return out[:n], which[:n]


def fill(buffer: np.ndarray, width: int, height: int, tri: np.ndarray, first: int, bias: np.ndarray | None) -> None:
    """zbuffer.fill."""
    tri = np.ascontiguousarray(tri, dtype=np.float64)
    bias = None if bias is None else np.ascontiguousarray(np.broadcast_to(bias, len(tri)), dtype=np.float64)
    if len(tri) < 400 and width * height < 300_000:
        LIB.rrs_fill(ptr(buffer), width, 0, height, ptr(tri), len(tri), first, ptr(bias))
    else:
        rows(height, lambda top, end: LIB.rrs_fill(ptr(buffer), width, top, end, ptr(tri), len(tri), first, ptr(bias)), least=64, share=2)
