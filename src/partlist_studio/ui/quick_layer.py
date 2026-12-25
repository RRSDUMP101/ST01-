"""The layers of the 3D view made by the C library (`native`): the same as `assembly_view._Layer`, many times faster.

What does not change while the model is turned - the list of the pieces, the memory for the picture - is taken over from the
layer before.
"""

from __future__ import annotations

import ctypes

import numpy as np
from PySide6.QtGui import QImage

from .. import native
from ..core import zbuffer

RUN = 6000  # so many triangles are one piece of work


def _record(piece) -> native.Item:
    """What is the same for a piece in every picture."""
    record = getattr(piece, "record", None)
    if record is None:
        arrays = {"tri": (piece.tri32, np.float32), "normals": (piece.normals32, np.float32), "bent": (piece.bent, np.float32),
                  "bent_row": (getattr(piece, "bent_row", None), np.int64), "length": (getattr(piece, "length", None), np.float64),
                  "edges": (piece.edges, np.float64), "edge_normals": (piece.edge_normals, np.float64),
                  "edge_length": (getattr(piece, "edge_length", None), np.float64)}
        piece.held = {k: None if a is None else np.ascontiguousarray(a, dtype=t) for k, (a, t) in arrays.items()}  # must live as long as the record
        record = piece.record = native.Item(**{k: native.ptr(a) for k, a in piece.held.items()}, count=len(piece.tri32), n_edges=len(piece.edges),
                                            cull=int(piece.cull), mesh=int(piece.is_mesh))
    return record


class Desk:
    """Room to work on one picture, for all the pictures of a view: the colours, the items and the marks of its pixels."""

    def __init__(self):
        self._room: tuple = (np.zeros(0),)

    def of(self, pixels: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if len(self._room[0]) != pixels:
            self._room = (np.empty(pixels, np.uint32), np.empty(pixels, np.int32), np.zeros(pixels, np.uint8))
        return self._room


class _List:
    """The items of a layer (and of the one under it) as the library reads them."""

    def __init__(self, items: list, under: _List | None):
        self.items = items  # keeps the pieces, so their arrays, alive
        before = under.items_all if under else []
        self.items_all = before + items
        n0, n = len(before), len(self.items_all)
        self.table = (native.Item * max(n, 1))()
        if under:
            ctypes.memmove(self.table, under.table, n0 * ctypes.sizeof(native.Item))
        first = under.total if under else 0
        self.first = np.zeros(n, np.int64)
        if under:
            self.first[:n0] = under.first
        runs = []
        room = 0
        for k, item in enumerate(items, n0):
            self.table[k] = _record(item.piece)
            to = self.table[k]
            to.first, to.off, to.rgb, to.shine, to.metal = first, tuple(item.off), item.rgb, item.shine, item.metal
            to.lines, to.chosen = int(item.lines), int(item.chosen)
            # two parts in exactly the same place (a plate drawn twice) must not flicker into one another: one wins
            to.bias = -0.5 if item.chosen else (k % 8) * 0.05
            self.first[k] = first
            count = to.count
            for a in range(0, count, RUN):
                b = min(a + RUN, count)
                runs.append((k, a, b, room + a, 0, 0, 0))
            first, room = first + count, room + count
        self.total = first
        self.runs = np.array(runs, dtype=native.RUN)
        self.seen = np.empty(room, native.SEEN)
        # the runs of small pieces together, till they are worth the way to another processor
        ends = np.cumsum(self.runs["to"] - self.runs["from"])
        cuts = np.unique(np.searchsorted(ends, np.arange(RUN, room + RUN, RUN)) + 1) if len(runs) else np.zeros(0, int)
        self.work = [0, *np.minimum(cuts, len(runs)).tolist()]
        pieces = [i.piece for i in self.items_all]
        self.middle = np.array([p.middle + i.off for p, i in zip(pieces, self.items_all)], dtype=float).reshape(-1, 3)
        self.span = np.array([p.span for p in pieces], dtype=float)
        self.longest = np.array([(p.hi - p.lo).max() for p in pieces], dtype=float)
        self.mesh = np.array([p.is_mesh for p in pieces], bool)
        self.tiny = np.array([24.0 if p.fastener else 4.0 for p in pieces], dtype=float)
        self.lined = np.array([bool(i.lines) and len(i.piece.edges) > 0 for i in self.items_all], bool)
        self.chosen = np.array([bool(i.chosen) for i in self.items_all], bool)

    def same(self, items: list) -> bool:
        return len(items) == len(self.items) and all(a is b or a.same(b) for a, b in zip(items, self.items))


class QuickLayer:
    """Some items in a depth buffer, over those of the layer `under` it. `old`: the layer that stood here in the last
    picture; its memory is used again."""

    def __init__(self, items: list, camera, under: QuickLayer | None = None, old: QuickLayer | None = None):
        lib, ptr = native.LIB, native.ptr
        self.key = camera.key
        w, h = camera.width, camera.height
        self.known = old is not None and old.under_list is (under.list if under else None) and old.list.same(items)  # nothing new in it
        self.list = old.list if self.known else _List(items, under.list if under else None)
        self.under_list = under.list if under else None
        self.items, self.items_all = self.list.items, self.list.items_all
        self.buffer = np.empty(w * h, np.uint64) if old is None or old.buffer is None or len(old.buffer) != w * h else old.buffer
        if old is not None:
            old.buffer = None
        c = self.camera = native.Camera(*(tuple(v) for v in (camera.r, camera.u, camera.d, camera.light, camera.target)), camera.zoom, camera.cx, camera.cy,
                                        w, h, int(camera.busy))
        what = self.list
        n0 = len(self.items_all) - len(self.items)
        # beside the picture; and while it is turned: hundreds of screws of a few pixels each
        out = np.zeros(len(what.span), bool)
        if len(out):
            at = camera.at(what.middle)
            span = what.span * camera.zoom
            out = np.hypot(at[:, 0] - w / 2, at[:, 1] - h / 2) > float(np.hypot(w, h)) / 2 + span
            if camera.busy:
                out |= what.mesh & (span < what.tiny * camera.scale)
        for k in range(n0, len(out)):
            what.table[k].skip = int(out[k])
        view = ctypes.byref(c)
        native.spread(lambda k: lib.rrs_view_gather(what.table, view, ptr(what.runs), what.work[k], what.work[k + 1], ptr(what.seen)), len(what.work) - 1)
        native.rows(h, lambda top, end: lib.rrs_view_draw(ptr(self.buffer), ptr(under.buffer) if under else None, w, top, end, what.table, ptr(what.runs),
                                                          len(what.runs), ptr(what.seen)))

    def fits(self, items: list, camera) -> bool:
        return self.key == camera.key and self.buffer is not None and self.list.same(items)

    @property
    def faces(self) -> list[tuple]:
        """(the triangles on the screen, the id of their part) of each item: read by hand in the tests only."""
        runs, out = self.list.runs, []
        for k in np.unique(runs["item"]).tolist():
            mine = [self.list.seen[r["at"]:r["at"] + r["n"]]["xyz"] for r in runs[runs["item"] == k]]
            xyz = np.concatenate(mine).reshape(-1, 3, 3)
            if len(xyz):
                out.append((xyz, self.items_all[k].part_id))
        return out

    def owner_at(self, pixels) -> np.ndarray:
        """The item seen at each pixel (−1: none)."""
        found = self.buffer[pixels]
        if not len(self.list.first):
            return np.full(np.shape(found), -1)
        number = (found & zbuffer.INDEX_MASK).astype(np.int64)
        return np.where(found == zbuffer.EMPTY, -1, np.searchsorted(self.list.first, number, side="right") - 1)

    def picture(self, camera, thick: float, behind: QuickLayer | None = None, rest: bool = True, half: bool = False) -> QImage:
        """The layer as an image; what is `behind` another layer is left out. `rest`: with everything that takes time.
        `half`: half as big in both ways, every pixel the mean of four."""
        lib, ptr, what, c = native.LIB, native.ptr, self.list, ctypes.byref(self.camera)
        w, h = camera.width, camera.height
        desk = camera.desk.of(w * h)
        buffer, argb, who, mark = (ptr(a) for a in (self.buffer, *desk))
        back = ptr(behind.buffer) if behind is not None else None
        native.rows(h, lambda top, end: lib.rrs_view_shade(what.table, len(self.items_all), c, buffer, back, argb, who, top, end))
        if rest and behind is None and len(self.items_all):
            self._darken(camera, desk[0])

        def lines(which: np.ndarray, wide: float, crease: bool, least: float, colour: int) -> None:
            if not len(which):
                return
            thickness = max(1, round(wide * thick))
            count = np.array([what.table[k].n_edges for k in which.tolist()])
            cuts = [0, *(np.searchsorted(np.cumsum(count), np.linspace(0, count.sum(), 4 * native.HANDS + 1)[1:-1]) + 1).tolist(), len(which)]
            cuts = sorted(set(min(k, len(which)) for k in cuts))
            native.spread(lambda k: lib.rrs_view_lines(what.table, c, buffer, back, who, mark, thickness, int(crease), ptr(which), cuts[k], cuts[k + 1], least),
                          len(cuts) - 1)
            native.rows(h, lambda top, end: lib.rrs_view_ink(argb, mark, w, colour, top, end))

        # the sharp edges of the imported parts, as a draughtsman would draw them; a bolt of a few pixels would be a black dot
        big = what.longest * camera.zoom / camera.scale >= (14 if rest else 60)
        lines(np.nonzero(what.lined & what.mesh & big)[0], 0.6, True, (3.0 if rest else 14.0) * camera.scale, 0)
        for chosen in (False, True):  # the outlines of boxes and sections, those of the selected part last and thicker
            lines(np.nonzero(what.lined & ~what.mesh & (what.chosen == chosen))[0], 2.4 if chosen else 1.0, False, 0.0, CHOSEN if chosen else EDGE)
        pixels = desk[0]
        if half:
            big_w, big_h, w, h = w, h, (w + 1) // 2, (h + 1) // 2
            pixels = np.empty(w * h, np.uint32)
            native.rows(h, lambda top, end: lib.rrs_view_half(argb, big_w, big_h, ptr(pixels), w, top, end))
        return QImage(pixels.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()  # its own memory: ours is used again

    def _darken(self, camera, picture: np.ndarray) -> None:
        """Corners and gaps are darker: `assembly_view._Layer._darken`, `surface.hollows`."""
        lib, ptr = native.LIB, native.ptr
        k = 2 if camera.scale >= 2 else 1
        w, h = camera.width // k, camera.height // k
        reach = min(max(38.0 * camera.zoom / k, 2.5), 20.0)  # 38 mm on the part
        rounds = ((1.0, 0.0), (0.7, 0.7), (0.0, 1.0), (-0.7, 0.7), (0.9, 0.4), (0.4, 0.9), (-0.4, 0.9), (-0.9, 0.4))
        steps = np.array([[round(v * reach * (1.0 if n % 2 else 0.45)) for v in r] for n, r in enumerate(rounds)], np.int32)
        pad = int(np.abs(steps).max()) + 1
        deep, total = np.empty((h + 2 * pad) * (w + 2 * pad), np.float32), np.empty(h * w, np.float32)
        buffer, argb = ptr(self.buffer), ptr(picture)
        native.rows(h, lambda top, end: lib.rrs_hollow_depth(buffer, camera.width, k, ptr(deep), w, h, pad, top, end))
        native.rows(h, lambda top, end: lib.rrs_hollow_sum(ptr(deep), ptr(total), w, pad, ptr(steps), len(steps), top, end))
        native.rows(camera.height, lambda top, end: lib.rrs_hollow_dim(ptr(total), w, h, len(steps), k, argb, camera.width, top, end))


EDGE, CHOSEN = 0xFF2B3440, 0xFFE8751A  # set by assembly_view: its colours
