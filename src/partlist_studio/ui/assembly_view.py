"""ภาพ 3 มิติของงานประกอบ: หมุน (ลากซ้าย) · เลื่อน (ลากขวา / Shift+ลาก) · ซูม (ล้อเมาส์) · ดับเบิลคลิกชิ้นเพื่อซูมเข้า.

Drawn with QPainter (no OpenGL, so it works on every office PC and in a remote desktop): the faces are turned to
the screen with numpy and a depth buffer (zbuffer.py) keeps, at every pixel, the one nearest to the camera.
"""

from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .. import native
from ..core import fixings, surface, zbuffer
from ..core.assembly3d import BRING, AssemblyModel, Part3D, StepPlan, step_plan
from . import quick_layer, step_callouts, theme

VIEWS = {"iso": (38.0, 26.0), "iso2": (142.0, 26.0), "top": (90.0, 89.9), "front": (180.0, 0.0), "rear": (0.0, 0.0),
         "side": (90.0, 0.0)}
CURRENT, SELECTED, EDGE = QColor("#5DBB63"), QColor(theme.ACCENT), QColor("#2B3440")
quick_layer.EDGE, quick_layer.CHOSEN = EDGE.rgba(), SELECTED.rgba()
QUICK_FACES = 250000  # more than so many: the picture is drawn with fewer pixels while the mouse turns it
FAST_FACES = 1200000  # more faces than this: while the mouse moves, big imported parts are drawn as boxes
SMOOTH_FACES = 900000  # up to so many faces a picture at rest is drawn at twice the size and scaled down (smooth edges)
SOLO_STEP = 0.02  # a part played by itself travels for 50 frames (1.5 s) …
SOLO_HOLD = 45  # … and its place stays marked for so many frames after (1.3 s)
NO_MODEL = "ยังไม่มีโมเดล 3 มิติ\nกด นำเข้าโมเดล หรือลากไฟล์มาวาง: STEP · IGES · ZW3D · OBJ · STL · 3MF · PLY · GLB · ZIP"
FINE = 0.045  # s: a picture with everything in it that takes no longer is drawn while the model is turned too …
FINE_FLYING = 0.028  # … and while the parts of a step fly in (a picture every 30 ms)
DETAIL_PIXELS = 8.0  # a part drawn as a box shows its real shape once its longest side is this long on the screen:
#                       smaller than that a bolt and its box look the same, bigger and the box is a strange cube


def _finish(piece) -> None:
    """What the picture needs again and again: the size of a piece, and its triangles in single precision."""
    flat = piece.tri.reshape(-1, 3)
    piece.lo, piece.hi = (flat.min(axis=0), flat.max(axis=0)) if len(flat) else (np.zeros(3), np.ones(3))
    piece.middle, piece.span = (piece.lo + piece.hi) / 2, float(np.linalg.norm(piece.hi - piece.lo))
    piece.tri32, piece.normals32 = piece.tri.astype(np.float32), piece.normals.astype(np.float32)


class _Piece:
    """A convex piece of a part, ready to draw: its faces as triangles in one array, and its outlines."""

    is_mesh = False
    other_side = fastener = False
    cull = True  # a closed skin: the faces turned away are never seen

    def __init__(self, faces: list):
        tri, normals, edges, edge_normals = [], [], [], []
        for f, e in faces:
            a = np.array(f, dtype=float)
            b = np.roll(a, -1, axis=0)
            # Newell: right for any flat face
            nx = np.array((((a[:, 1] - b[:, 1]) * (a[:, 2] + b[:, 2])).sum(), ((a[:, 2] - b[:, 2]) * (a[:, 0] + b[:, 0])).sum(),
                           ((a[:, 0] - b[:, 0]) * (a[:, 1] + b[:, 1])).sum()))
            nx = nx / (np.linalg.norm(nx) or 1.0)
            for k in range(1, len(a) - 1):
                tri.append((a[0], a[k], a[k + 1]))
                normals.append(nx)
            for j, shown in enumerate(e):
                if shown:
                    edges.append((a[j], b[j]))
                    edge_normals.append(nx)
        self.tri = np.array(tri, dtype=float).reshape(-1, 3, 3)
        self.normals = np.array(normals, dtype=float).reshape(-1, 3)
        self.edges = np.array(edges, dtype=float).reshape(-1, 2, 3)
        self.edge_normals = np.array(edge_normals, dtype=float).reshape(-1, 1, 3)
        self.bent = np.zeros((0, 3, 3), np.float32)
        self.count = len(faces)
        _finish(self)


class _MeshPiece:
    """An imported mesh: all its faces as triangles in one array (T, 3, 3). Unless it is a closed skin wound outwards
    (Part3D.cull) both sides of a face can be seen."""

    is_mesh = True
    other_side = fastener = False  # goes in against the way of its part: the nut of a bolt
    def __init__(self, mesh: list, cull: bool):
        try:
            tri = np.asarray(mesh, dtype=float)
            if tri.ndim != 3 or tri.shape[1:] != (3, 3):
                raise ValueError
        except ValueError:  # faces with more than 3 corners: as fans of triangles
            fans = [(f[0], f[k], f[k + 1]) for f in mesh for k in range(1, len(f) - 1)]
            tri = np.asarray(fans, dtype=float).reshape(-1, 3, 3)
        self.tri = tri
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]) if len(tri) else np.zeros((0, 3))
        length = np.linalg.norm(normals, axis=1)
        length[length == 0] = 1
        self.normals = normals / length[:, None]
        self.cull = cull
        self.count = len(tri)
        which, self.bent = surface.corner_normals(tri, self.normals)  # the round surfaces: their normals at the corners
        self.bent_row = np.full(len(tri), -1, np.int64)
        self.bent_row[which] = np.arange(len(which))
        self.length = np.linalg.norm(tri - tri[:, [1, 2, 0]], axis=2).max(axis=1) if len(tri) else np.zeros(0)
        self.edges, self.edge_normals = surface.crease_edges(tri, self.normals)
        self.edge_length = np.linalg.norm(self.edges[:, 1] - self.edges[:, 0], axis=1)
        _finish(self)


class _Item:
    """One piece as it is to be drawn now."""

    __slots__ = ("piece", "off", "rgb", "shine", "metal", "part_id", "lines", "chosen")

    def __init__(self, piece, off, base: QColor, part_id: str, lines: bool, chosen: bool, shine: float = 0.2, metal: float = 0.0):
        self.piece, self.off, self.rgb, self.part_id = piece, off, (base.red(), base.green(), base.blue()), part_id
        self.shine, self.metal, self.lines, self.chosen = shine, metal, lines, chosen

    def same(self, other: _Item) -> bool:
        return (self.piece is other.piece and self.rgb == other.rgb and self.chosen == other.chosen and self.lines == other.lines
                and self.shine == other.shine and self.metal == other.metal
                and self.part_id == other.part_id and (self.off is other.off or bool((self.off == other.off).all())))


class _Camera:
    """The camera of one picture, in pixels of the image that is drawn."""

    def __init__(self, r, u, d, light, target, zoom: float, width: int, height: int, scale: float, busy: bool = False):
        self.r, self.u, self.d, self.light, self.target = r, u, d, light, target
        self.zoom, self.scale, self.width, self.height = zoom * scale, scale, width, height
        self.busy = busy
        self.key = (*r, *u, *target, self.zoom, width, height, busy)
        self.cx = self.cy = 0.0
        self.d32, self.light32 = d.astype(np.float32), light.astype(np.float32)

    def on_screen(self, tri: np.ndarray, off: np.ndarray) -> np.ndarray:
        """`at` for a mesh in single precision, moved by `off`: half the time, and good to a thousandth of a mm."""
        turn = np.stack((self.r * self.zoom, -self.u * self.zoom, self.d), axis=1)
        move = (off - self.target) @ turn + (self.cx, self.cy, 0.0)
        return (tri.reshape(-1, 3) @ turn.astype(np.float32) + move.astype(np.float32)).reshape(-1, 3, 3)

    def at(self, points: np.ndarray) -> np.ndarray:
        """Points of the model → x and y in the image, and the distance along the view."""
        q = points - self.target
        return np.stack(((q @ self.r) * self.zoom + self.cx, self.cy - (q @ self.u) * self.zoom, q @ self.d), axis=-1)


class _Layer:
    """Some items in a depth buffer: the number of the triangle seen at each pixel, with its colour and its part."""

    def __init__(self, items: list[_Item], camera: _Camera, under: _Layer | None = None):
        self.items, self.key = items, camera.key
        w, h = camera.width, camera.height
        self.buffer = under.buffer.copy() if under else zbuffer.new_buffer(w, h)
        self.items_all = (under.items_all if under else []) + items
        first, n_first = (len(under.colours), len(under.items_all)) if under else (0, 0)
        tris, colours, owners, bias, self.faces = [], [], [], [], []
        # the triangles of round surfaces are shaded pixel by pixel: (their corners on the screen, the normals there)
        self.round_no = [under.round_no] if under else []  # number of the triangle → row in the two lists, or -1
        self.round_xyz, self.round_n = ([*under.round_xyz], [*under.round_n]) if under else ([], [])
        rows = sum(len(x) for x in self.round_xyz)
        far = float(np.hypot(w, h)) / 2
        for n, item in enumerate(items, n_first):
            piece = item.piece
            span = piece.span * camera.zoom
            if camera.busy and piece.is_mesh and span < (24.0 if piece.fastener else 4.0) * camera.scale:
                continue  # turning: hundreds of screws of a few pixels each take longer than everything else
            middle = camera.at(piece.middle + item.off)
            if np.hypot(middle[0] - w / 2, middle[1] - h / 2) > far + span:
                continue  # beside the picture
            facing = piece.normals32 @ camera.d32
            seen = np.nonzero(facing < -1e-6)[0] if piece.cull else np.arange(len(facing))
            if camera.busy and len(seen) > 2000 and item.piece.is_mesh:  # turning: nothing smaller than a pixel
                seen = seen[piece.length[seen] * camera.zoom > 1.0]
            xyz = camera.on_screen(piece.tri32[seen] if len(seen) < len(piece.tri32) else piece.tri32, item.off)
            # seen as a whole a fine mesh is mostly triangles with no middle of a pixel in them: gone before the real work
            some = zbuffer.with_pixels(xyz, w, h)
            if not len(some):
                continue
            seen, xyz = seen[some], xyz[some]
            normals = piece.normals32[seen]
            away = facing[seen] > 0  # the inside of an open skin
            if not piece.cull:
                normals = np.where(away[:, None], -normals, normals)
            tris.append(xyz)
            size = len(seen)
            colours.append(surface.shade(normals, np.array(item.rgb, dtype=np.float32), np.float32(item.shine), np.float32(item.metal),
                                         camera.light32, camera.d32).astype(np.uint32))
            owners.append(np.full(size, n, dtype=np.int32))
            # two parts in exactly the same place (a plate drawn twice) must not flicker into one another: one wins
            bias.append(np.full(size, -0.5 if item.chosen else (n % 8) * 0.05))
            self.faces.append((xyz, item.part_id))
            row = np.full(size, -1, dtype=np.int32)
            if len(piece.bent):
                mine = piece.bent_row[seen]
                on = np.nonzero(mine >= 0)[0]
                if len(on):
                    row[on] = np.arange(rows, rows + len(on))
                    rows += len(on)
                    self.round_xyz.append(xyz[on])
                    bent = piece.bent[mine[on]]
                    self.round_n.append(bent if piece.cull else np.where(away[on][:, None, None], -bent, bent))
            self.round_no.append(row)
        self.round_no = np.concatenate(self.round_no) if self.round_no else np.zeros(0, np.int32)
        rgb = np.concatenate(colours) if colours else np.zeros((0, 3), np.uint32)
        mine = np.uint32(0xFF000000) | (rgb[:, 0] << np.uint32(16)) | (rgb[:, 1] << np.uint32(8)) | rgb[:, 2]
        own = np.concatenate(owners) if owners else np.zeros(0, np.int32)
        self.colours = np.concatenate([under.colours, mine]) if under else mine
        self.owners = np.concatenate([under.owners, own]) if under else own
        if tris:
            zbuffer.fill(self.buffer, w, h, np.concatenate(tris), first, np.concatenate(bias), picked=True)

    def fits(self, items: list[_Item], camera: _Camera) -> bool:
        return self.key == camera.key and len(items) == len(self.items) and all(a.same(b) for a, b in zip(items, self.items))

    def owner_at(self, pixels) -> np.ndarray:
        """The item seen at each pixel (−1: none)."""
        found = self.buffer[pixels]
        number = (found & zbuffer.INDEX_MASK).astype(np.int64)
        if not len(self.owners):
            return np.full(np.shape(number), -1)
        return np.where(found == zbuffer.EMPTY, -1, self.owners[np.minimum(number, len(self.owners) - 1)])

    def _smooth(self, argb: np.ndarray, pixels: np.ndarray, number: np.ndarray, camera: _Camera) -> None:
        """The pixels of round surfaces: the direction of the surface between the corners of their triangle."""
        row = self.round_no[number]
        on = np.nonzero(row >= 0)[0]
        if not len(on):
            return
        xyz, normals = np.concatenate(self.round_xyz), np.concatenate(self.round_n)
        pixels, row, owner = pixels[on], row[on], self.owners[number[on]]
        p = xyz[row]
        x, y = (pixels % camera.width + 0.5).astype(np.float32), (pixels // camera.width + 0.5).astype(np.float32)
        ax, ay, bx, by = p[:, 1, 0] - p[:, 0, 0], p[:, 1, 1] - p[:, 0, 1], p[:, 2, 0] - p[:, 0, 0], p[:, 2, 1] - p[:, 0, 1]
        det = ax * by - ay * bx
        det = np.where(np.abs(det) < 1e-6, 1e-6, det)
        qx, qy = x - p[:, 0, 0], y - p[:, 0, 1]
        s, t = np.clip((qx * by - qy * bx) / det, 0, 1), np.clip((qy * ax - qx * ay) / det, 0, 1)
        n = normals[row]
        m = n[:, 0] * (1 - s - t)[:, None] + n[:, 1] * s[:, None] + n[:, 2] * t[:, None]
        m /= np.maximum(np.linalg.norm(m, axis=1), 1e-9)[:, None]
        look = np.array([(*i.rgb, i.shine, i.metal) for i in self.items_all], dtype=np.float32)[owner]
        rgb = surface.shade(m, look[:, :3], look[:, 3], look[:, 4], camera.light.astype(np.float32), camera.d.astype(np.float32)).astype(np.uint32)
        argb[pixels] = np.uint32(0xFF000000) | (rgb[:, 0] << np.uint32(16)) | (rgb[:, 1] << np.uint32(8)) | rgb[:, 2]

    def picture(self, camera: _Camera, thick: float, behind: _Layer | None = None, rest: bool = True) -> QImage:
        """The layer as an image; what is `behind` another layer is left out. `rest`: with everything that takes time."""
        shown = self.buffer != zbuffer.EMPTY
        if behind is not None:
            shown &= self.buffer < behind.buffer
        argb = np.zeros(len(self.buffer), dtype=np.uint32)
        pixels = np.nonzero(shown)[0]
        number = (self.buffer[pixels] & zbuffer.INDEX_MASK).astype(np.int64)
        argb[pixels] = self.colours[number]
        self._smooth(argb, pixels, number, camera)
        if rest and behind is None and len(pixels):
            self._darken(argb, shown, camera)
        self._creases(argb, camera, thick, behind, rest)
        for chosen in (False, True):  # the outlines of boxes and sections, those of the selected part last and thicker
            ends, whose = [], []
            for n, item in enumerate(self.items_all):
                if item.lines and item.chosen == chosen and not item.piece.is_mesh and len(item.piece.edges):
                    e = item.piece.edges[(item.piece.edge_normals[:, 0] @ camera.d) < -1e-6]
                    ends.append(e + item.off)
                    whose.append(np.full(len(e), n))
            if not ends:
                continue
            whose = np.concatenate(whose)
            at, z, line = zbuffer.line_pixels(camera.at(np.concatenate(ends)), camera.width, camera.height,
                                              max(1, round((2.4 if chosen else 1.0) * thick)))
            # seen where its own piece is seen (its edge lies in that face), or where nothing nearer is
            seen = (self.owner_at(at) == whose[line]) | (z < zbuffer.depth_of(self.buffer[at]))
            if behind is not None:
                seen &= z < zbuffer.depth_of(behind.buffer[at])
            argb[at[seen]] = 0xFF000000 | ((SELECTED if chosen else EDGE).rgb() & 0xFFFFFF)
        image = QImage(argb.tobytes(), camera.width, camera.height, camera.width * 4, QImage.Format_ARGB32_Premultiplied)
        return image.copy()  # its own memory: the bytes above are gone after this line

    def _darken(self, argb: np.ndarray, shown: np.ndarray, camera: _Camera) -> None:
        """Corners and gaps are darker, as they are in a real workshop: it tells where one part ends on another."""
        k = 2 if camera.scale >= 2 else 1  # worked out for every second pixel, that is enough
        w, h = camera.width // k, camera.height // k
        small = self.buffer.reshape(camera.height, camera.width)[: h * k: k, : w * k: k].ravel()
        depth = np.where(small == zbuffer.EMPTY, 1e6, zbuffer.depth_of(small))
        reach = min(max(38.0 * camera.zoom / k, 2.5), 20.0)  # 38 mm on the part
        light = 1.0 - surface.hollows(depth, w, h, reach)
        light = np.repeat(np.repeat(light, k, axis=0), k, axis=1)
        light = np.pad(light, ((0, camera.height - h * k), (0, camera.width - w * k)), mode="edge").ravel()
        at = np.nonzero(shown & (light < 0.985))[0]
        _scale(argb, at, light[at])

    def _creases(self, argb: np.ndarray, camera: _Camera, thick: float, behind: _Layer | None, rest: bool) -> None:
        """The sharp edges of the imported parts, as a draughtsman would draw them."""
        ends, whose = [], []
        for n, item in enumerate(self.items_all):
            piece = item.piece
            if not piece.is_mesh or not item.lines or not len(piece.edges):
                continue
            size = float((piece.hi - piece.lo).max()) * camera.zoom / camera.scale
            if size < (14 if rest else 60):  # a bolt of a few pixels would be a black dot
                continue
            e = piece.edges
            long = piece.edge_length * camera.zoom > (3.0 if rest else 14.0) * camera.scale
            if piece.cull:
                long &= ((piece.edge_normals @ camera.d) < -1e-6).any(axis=1)
            ends.append(e[long] + item.off)
            whose.append(np.full(len(ends[-1]), n))
        if not ends:
            return
        w = camera.width
        at, z, line = zbuffer.line_pixels(camera.at(np.concatenate(ends)), w, camera.height, max(1, round(0.6 * thick)))
        # an edge lies on the brink of a face: it is seen when nothing at the pixel or right beside it is nearer, and
        # its own part shows there - or the beams right under a thin floor would be drawn on top of it
        whose = np.concatenate(whose)[line]
        most, mine = zbuffer.depth_of(self.buffer[at]), self.owner_at(at) == whose
        last = len(self.buffer) - 1
        for step in (1, -1, w, -w):
            beside = np.clip(at + step, 0, last)
            most = np.maximum(most, zbuffer.depth_of(self.buffer[beside]))
            mine |= self.owner_at(beside) == whose
        seen = mine & (z < most + 0.6) & (self.buffer[at] != zbuffer.EMPTY)
        if behind is not None:
            seen &= z < zbuffer.depth_of(behind.buffer[at])
        at = np.unique(at[seen])
        old = argb[at]
        dark = ((old >> np.uint32(16) & 255) + (old >> np.uint32(8) & 255) + (old & 255)) < 300
        _scale(argb, at[~dark], np.full(int((~dark).sum()), 0.42))
        _scale(argb, at[dark], np.full(int(dark.sum()), 0.45))


def _scale(argb: np.ndarray, at: np.ndarray, f: np.ndarray) -> None:
    """Pixels made darker (f < 1)."""
    old = argb[at]
    r, g, b = (((old >> np.uint32(s) & np.uint32(255)) * f).astype(np.uint32) for s in (16, 8, 0))
    argb[at] = np.uint32(0xFF000000) | (r << np.uint32(16)) | (g << np.uint32(8)) | b


class _Mesh:
    def __init__(self, part: Part3D):
        self.source = part.mesh  # what it was made from: another list, another shape
        if part.fix:  # a bolt, and its nut that is put on from the other side
            self.pieces = [_MeshPiece(t, False) for t in fixings.pieces(part) if len(t)]
            for n, piece in enumerate(self.pieces):
                piece.fastener, piece.other_side = True, n > 0
        elif part.shape == "mesh":
            self.pieces = [_MeshPiece(part.mesh, bool(getattr(part, "cull", False)))]
        else:
            self.pieces = [_Piece(faces) for faces in part.chunks()]
        self.lo = np.min([c.lo for c in self.pieces], axis=0)
        self.hi = np.max([c.hi for c in self.pieces], axis=0)
        self.centre = (self.lo + self.hi) / 2
        self.faces = int(sum(c.count for c in self.pieces))


def prepare(model: AssemblyModel) -> dict[str, _Mesh]:
    """The shapes of a model ready to be drawn. For a worker thread: a big model takes seconds."""
    return {p.id: _Mesh(p) for p in model.parts}


class Assembly3DView(QWidget):
    part_clicked = Signal(str)  # id of the part under the mouse ('' = none)
    part_double_clicked = Signal(str)  # … of the part that was double-clicked (the view zooms to it)
    focus_changed = Signal()  # a crowded step: another group is looked at / another line is picked (see step_callouts)
    animation_done = Signal()
    part_played = Signal(str)  # the demonstration of one part (play_part) is through

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(QSize(420, 200))  # a laptop at 125 %: the slider and the ticks below must fit as well
        self.setMouseTracking(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.model: AssemblyModel | None = None
        self.yaw, self.pitch = VIEWS["iso"]
        self.zoom = 0.2  # pixels per mm
        self.target = np.zeros(3)  # the point of the model in the middle of the picture
        self._fitted: tuple | None = None  # what was made to fit last: (its box, margin, the zoom and the target that gave)
        self.explode = 0.0  # 0 = assembled … 1 = every part at its waiting position
        self.step: int | None = None  # None = the whole assembly · n = parts up to step n, those of n highlighted
        self.show_labels = True
        self.ghost_later = False  # parts of later steps drawn faintly
        self.real_colours = True  # painted as RRS builds it; else the colours of the drawing
        self.hidden_groups: set[str] = set()
        self.hidden_parts: set[str] = set()
        self.selected = ""
        self.marked: set[str] = set()  # more parts chosen in the table: tinted like the selected one
        self._anim = 0.0  # 1 → 0 while the parts of the step fly in
        self._meshes: dict[str, _Mesh] = {}
        # a crowded step is shown group by group (step_callouts): the groups whose numbers are shown (none: the
        # callouts of all groups) and the list line that is picked (orange, a ring round each of its parts)
        self.focus: set[str] = set()
        self.picked_line = 0
        self.callout_notes: list[str] = []  # what the last picture said under its labels (parts hidden, no room)
        self._static = False  # a picture for the printed manual: nothing in it can be tapped
        self._hits: list[tuple] = []  # (rect, kind, value): what a tap on a label does
        self._kept: dict = {}  # label → (the part it points at, where it stands from it): kept while the model is turned
        self._sig = None  # what the labels were last laid out for (camera, size, step, focus …)
        self._hidden: dict = {}  # part id → it is behind another part (found when the picture stands still)
        self._details: dict[str, _Mesh] = {}  # the real shape of a part drawn as a box, made when it is first shown
        self.detailed: set[str] = set()  # the parts the last picture drew with that shape
        self.way = None  # (part id, where it waits, its place, where it is) of the part played by itself, on the screen
        self._drawn: tuple = ([], 1.0)  # the layers of the last picture, the pixels of the picture for one of the widget
        self._layers: dict[str, _Layer] = {}  # the last picture: only what has changed since is drawn again
        self._picture_kept: tuple | None = None
        self._desk = quick_layer.Desk()
        self._fine: dict[bool, float] = {}  # how long the last pictures with everything in them took: (parts fly in?) → s
        self._picture: tuple | None = None  # … (the camera, the layers with their opacity, the images)
        self._turns_now: list[int] = []
        self._settling = QTimer(self)  # after a turn or a zoom: the quick picture first, the fine one once it is still
        self._settling.setSingleShot(True)
        self._settling.setInterval(220)
        self._settling.timeout.connect(self.update)
        self._drag = None
        self._double = False
        self._moving = False
        self.last_click = QPointF(0, 0)  # where the picture was last clicked: a card about the part opens beside it
        self._text_scale = 1.0  # bigger numbers and axis names in a picture rendered larger than the widget
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)
        # one part played by itself (play_part): it travels from where it waits to its place, with its way drawn
        self._solo = ""
        self._solo_anim = 0.0  # 1 → 0 while it travels
        self._solo_hold = 0  # frames its place stays marked after it has arrived
        self._solo_timer = QTimer(self)
        self._solo_timer.setInterval(30)
        self._solo_timer.timeout.connect(self._solo_tick)

    # ---- model ------------------------------------------------------------
    def set_model(self, model: AssemblyModel | None, keep_view: bool = False, ready: dict[str, _Mesh] | None = None) -> None:
        """`ready`: from `prepare`."""
        self.model = model
        ready = ready or {}
        self._meshes = {p.id: ready[p.id] if p.id in ready and ready[p.id].source is p.mesh else _Mesh(p) for p in model.parts} if model else {}
        self._details = {}
        self._layers, self._picture, self._picture_kept, self._fine = {}, None, None, {}
        self.focus, self.picked_line, self._kept, self._sig, self._hidden = set(), 0, {}, None, {}
        self.stop_part()
        self.selected = ""
        if not keep_view or self._untouched():  # the sizes of the job may have changed
            self.fit()
        self.update()

    def sync_parts(self) -> None:
        """Parts were added to the model, taken from it, or given another shape (the vehicle under a dump body, the
        bolts read from the holes): the view takes them over and keeps looking at what it looks at."""
        parts = self.model.parts if self.model else []
        new = [p for p in parts if p.id not in self._meshes or self._meshes[p.id].source is not p.mesh]
        gone = set(self._meshes) - {p.id for p in parts}
        if not new and not gone:
            return
        for part_id in gone:
            del self._meshes[part_id]
        for p in new:
            self._meshes[p.id] = _Mesh(p)
        for part_id in gone | {p.id for p in new}:
            self._details.pop(part_id, None)
        self._layers, self._picture, self._picture_kept, self._kept, self._sig = {}, None, None, {}, None
        if self.selected in gone:
            self.selected = ""
        self.update()

    def refresh_part(self, part: Part3D) -> None:
        self._meshes[part.id] = _Mesh(part)
        self._details.pop(part.id, None)
        self.update()

    def face_total(self) -> int:
        return int(sum(m.faces for m in self._meshes.values()))

    # ---- camera -----------------------------------------------------------
    def _basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """right, up, and the direction the camera looks."""
        y, p = math.radians(self.yaw), math.radians(self.pitch)
        d = np.array([-math.cos(p) * math.cos(y), -math.cos(p) * math.sin(y), -math.sin(p)])
        r = np.cross(d, (0.0, 0.0, 1.0))
        n = np.linalg.norm(r)
        r = r / n if n > 1e-9 else np.array([-math.sin(y), math.cos(y), 0.0])
        return r, np.cross(r, d), d

    def set_view(self, name: str) -> None:
        self.yaw, self.pitch = VIEWS.get(name, VIEWS["iso"])
        self.fit()

    def fit(self, parts: list[Part3D] | None = None, margin: float = 0.86, size: tuple[int, int] | None = None) -> None:
        if not self.model:
            return
        parts = [p for p in (parts or [p for p in self._visible_parts() if p.step] or self._visible_parts())
                 if p.id in self._meshes] or list(self.model.parts)
        if not parts:
            return
        lo = np.min([self._meshes[p.id].lo for p in parts], axis=0)
        hi = np.max([self._meshes[p.id].hi for p in parts], axis=0)
        self._fit_box(lo, hi, margin, size or (max(self.width(), 200), max(self.height(), 150)))
        if size is None:
            self._fitted = (lo, hi, margin, self.zoom, self.target)
        self.update()

    def _fit_box(self, lo: np.ndarray, hi: np.ndarray, margin: float, size: tuple[int, int]) -> None:
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        r, u, _d = self._basis()
        sx, sy = corners @ r, corners @ u
        span_x, span_y = max(sx.max() - sx.min(), 1.0), max(sy.max() - sy.min(), 1.0)
        self.zoom = margin * min(size[0] / span_x, size[1] / span_y)
        self.target = (lo + hi) / 2

    def _untouched(self) -> bool:
        """Still as `fit` left it: the user has not zoomed or moved the picture since."""
        return bool(self._fitted) and self.zoom == self._fitted[3] and self.target is self._fitted[4]

    def resizeEvent(self, event) -> None:  # noqa: N802
        """What was made to fit still fits when the picture gets another size (the window, a step with more to say) – unless
        the user has zoomed or moved it since."""
        super().resizeEvent(event)
        if self._untouched():
            lo, hi, margin = self._fitted[:3]
            self._fit_box(lo, hi, margin, (max(self.width(), 200), max(self.height(), 150)))
            self._fitted = (lo, hi, margin, self.zoom, self.target)

    def zoom_to(self, part_ids: list[str]) -> None:
        parts = [p for p in (self.model.parts if self.model else []) if p.id in part_ids]
        if parts:
            self.fit(parts, margin=0.55)

    def zoom_by(self, factor: float, at: QPointF | None = None) -> None:
        old = self.zoom
        self.zoom = min(max(self.zoom * factor, 0.005), 60.0)
        if at is not None:  # the point under the mouse stays under the mouse
            r, u, _d = self._basis()
            dx, dy = at.x() - self.width() / 2, at.y() - self.height() / 2
            self.target = self.target + (r * dx - u * dy) * (1 / old - 1 / self.zoom)
        self.update()

    # ---- steps ------------------------------------------------------------
    def plan(self) -> StepPlan | None:
        """The groups of the step that is shown, when it is a crowded one (else None: numbers as always)."""
        return step_plan(self.model, self.step)

    def set_focus(self, groups, line: int = 0, tell: bool = True) -> None:
        """A crowded step: the groups whose numbers are shown (empty: all groups, a callout each) and the list line
        that is picked."""
        groups = set(groups)
        if (groups, line) == (self.focus, self.picked_line):
            return
        self.focus, self.picked_line = groups, line
        self._kept, self._sig = {}, None
        self.update()
        if tell:
            self.focus_changed.emit()

    # ---- one part by itself -------------------------------------------------
    def travel_of(self, part: Part3D) -> np.ndarray:
        """From its place to where the part waits before it is fitted. A part without such a place (an imported
        model that was never given one) waits 350 mm out from the middle of the model."""
        v = np.array(part.explode, dtype=float)
        if float(np.abs(v).max(initial=0.0)) > 1e-6:
            return v
        real = [m for pid, m in self._meshes.items() if self.model.part(pid) is not None and self.model.part(pid).step > 0]
        mid = (np.min([m.lo for m in real], axis=0) + np.max([m.hi for m in real], axis=0)) / 2 if real else np.zeros(3)
        out = self._meshes[part.id].centre - mid
        n = float(np.linalg.norm(out))
        return out / n * 350.0 if n > 1.0 else np.array([0.0, 0.0, 350.0])

    @staticmethod
    def way_in(travel: np.ndarray) -> str:
        """In words, the side a part comes from (X towards the rear, +Y the right, Z up)."""
        i = int(np.argmax(np.abs(travel)))
        return (("เข้าจากหน้ารถ", "เข้าจากท้ายรถ"), ("เข้าจากด้านซ้าย", "เข้าจากด้านขวา"),
                ("ยกขึ้นจากด้านล่าง", "วางลงจากด้านบน"))[i][int(travel[i] > 0)]

    def play_part(self, part_id: str) -> bool:
        """Show how one part is fitted: it travels from where it waits to its place; its way (the direction) and
        its place are drawn, and stay for a moment when it has arrived. Again: from the start."""
        part = self.model.part(part_id) if self.model else None
        if part is None or part.step == 0 or part_id not in self._meshes:
            return False
        self._timer.stop()  # a step that is still flying in comes to rest: only this part moves
        self._anim = 0.0
        self._solo, self._solo_anim, self._solo_hold = part_id, 1.0, SOLO_HOLD
        self.selected = part_id
        # both ends of its way must be in the picture
        mesh, travel = self._meshes[part_id], self.travel_of(part)
        r, u, _d = self._basis()
        ends = [mesh.centre - self.target, mesh.centre + travel - self.target]
        w, h = max(self.width(), 200), max(self.height(), 150)
        seen = all(30 <= float(c @ r) * self.zoom + w / 2 <= w - 30 and 30 <= h / 2 - float(c @ u) * self.zoom <= h - 30
                   for c in ends)
        if not seen:
            lo, hi = np.minimum(mesh.lo, mesh.lo + travel), np.maximum(mesh.hi, mesh.hi + travel)
            corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
            sx, sy = corners @ r, corners @ u
            fitted = 0.45 * min(w / max(sx.max() - sx.min(), 1.0), h / max(sy.max() - sy.min(), 1.0))
            self.zoom = min(max(fitted, self.zoom * 0.25), self.zoom * 4)  # near enough to see it, not a jump into a bolt
            self.target = (lo + hi) / 2
        self._solo_timer.start()
        self.update()
        return True

    def stop_part(self) -> None:
        self._solo_timer.stop()
        self._solo, self._solo_anim, self._solo_hold = "", 0.0, 0
        self.update()

    def _solo_tick(self) -> None:
        if not self._solo:  # a tick that was already on its way when the play ended
            self._solo_timer.stop()
            return
        if self._solo_anim > 0:
            self._solo_anim = max(0.0, self._solo_anim - SOLO_STEP)
        else:
            self._solo_hold -= 1
            if self._solo_hold <= 0:
                done = self._solo
                self.stop_part()
                self.part_played.emit(done)
                return
        self.update()

    def set_step(self, step: int | None, animate: bool = True) -> None:
        if step != self.step:
            self.focus, self.picked_line, self._kept, self._sig = set(), 0, {}, None
        self.stop_part()
        self.step = step
        self._anim = 1.0 if (animate and step) else 0.0
        self._turns_now = self._turns()
        if self._anim:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def set_explode(self, value: float) -> None:
        self.explode = min(max(value, 0.0), 1.0)
        self.update()

    def finish_animation(self) -> None:
        self._timer.stop()
        self._anim = 0.0
        self.update()

    def _tick(self) -> None:
        self._anim = max(0.0, self._anim - 0.03 / (0.7 + 0.3 * max(len(self._turns_now), 1)))
        if self._anim <= 0:
            self._timer.stop()
            self.animation_done.emit()
        self.update()

    def shown_parts(self) -> list[tuple[Part3D, np.ndarray]]:
        """What is in the picture now, without the faint parts of later steps: (part, how far it is from its place)."""
        out = []
        moving, self._anim = self._anim, 0.0  # as it stands when all have arrived
        for p in self.model.parts if self.model else []:
            state = self._state(p)
            if state and state != "ghost":
                out.append((p, np.array(self._offset(p, state), dtype=float)))
        self._anim = moving
        return out

    def _state(self, p: Part3D) -> str:
        """'' hidden · ref · done · brought · current · ghost · normal"""
        if p.id == self._solo:
            return "solo"  # played by itself: shown whatever the step and the filters say
        if p.group in self.hidden_groups or p.id in self.hidden_parts:
            return ""
        if p.step == 0:
            now = self._now()
            return "" if now is not None and "จิ๊ก" in now.phase else "ref"  # work on the jig: no vehicle there
        if self.step is None:
            return "normal"
        if p.step < self.step:
            now = self._now()
            if now is not None and now.without and now.without in (self.model.phase_of(p), p.group):
                return "ghost" if self.ghost_later else ""  # not here yet: the body is still on its jig
            if now is not None and now.brings and self._anim and now.brings in (self.model.phase_of(p), p.group):
                return "brought"
            return "done"
        if p.step == self.step:
            return "current"
        return "ghost" if self.ghost_later else ""

    def _now(self):
        """The step that is shown."""
        steps = self.model.steps if self.model else []
        return steps[self.step - 1] if self.step and self.step <= len(steps) else None

    def _turns(self) -> list[int]:
        """The turns the parts of this step are fitted in, one after the other."""
        return sorted({p.turn for p in self.model.parts_of_step(self.step)}) if self.model and self.step else []

    def _turn(self, p: Part3D) -> float:
        """1 → 0 for this part: it waits until those before it are in place."""
        turns = self._turns_now
        if self._static or self._anim in (0.0, 1.0) or len(turns) < 2 or p.turn not in turns:
            return self._anim
        done = (1.0 - self._anim) * len(turns) - turns.index(p.turn)
        return 1.0 - min(max(done, 0.0), 1.0)

    def _visible_parts(self) -> list[Part3D]:
        return [p for p in (self.model.parts if self.model else []) if self._state(p)]

    def _offset(self, p: Part3D, state: str) -> np.ndarray:
        if state == "ref":
            return np.zeros(3)
        if state == "solo":
            t = self._solo_anim
            return self.travel_of(p) * max(self.explode, t * t * (3 - 2 * t))
        f = self.explode
        if state == "brought":  # it comes down in one piece, at the pace of the parts of the step
            t = self._anim
            if self._now() is not None and self._now().brings == p.group:
                return np.array(p.explode, dtype=float) * max(f, t * t * (3 - 2 * t))
            return np.array(p.explode, dtype=float) * f + np.array([0.0, 0.0, BRING]) * (t * t * (3 - 2 * t))
        if state == "current":
            t = self._turn(p)
            f = max(f, t * t * (3 - 2 * t))  # ease in and out
        return np.array(p.explode, dtype=float) * f

    # ---- drawing ----------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        self._paint(painter, self.width(), self.height())
        painter.end()

    def render_image(self, width: int = 1100, height: int = 700, fit: bool = False, margin: float = 0.8) -> QImage:
        """The picture as it is now at a given size (for the printed manual); `fit`: what is shown fills it."""
        image = QImage(width, height, QImage.Format_ARGB32)
        zoom, target = self.zoom, self.target
        self._static, kept, sig = True, self._kept, self._sig  # nothing to tap in it; the labels on the screen stay
        if fit:
            self.fit(margin=margin, size=(width, height))
        else:
            self.zoom = zoom * min(width / max(self.width(), 1), height / max(self.height(), 1))
        self._text_scale = min(2.2, max(1.0, width / 760))
        painter = QPainter(image)
        self._paint(painter, width, height)
        painter.end()
        self._text_scale = 1.0
        self.zoom, self.target = zoom, target
        self._static, self._kept, self._sig, self._hits = False, kept, sig, []
        return image

    def _paint(self, painter: QPainter, w: int, h: int) -> None:
        grad = QLinearGradient(0, 0, 0, h)
        back = (str if self._static else theme.c)  # what is printed stays light
        grad.setColorAt(0, QColor(back("#F6F8FB")))
        grad.setColorAt(1, QColor(back("#C9D1DB")))
        painter.fillRect(QRectF(0, 0, w, h), grad)
        self._drawn = ([], 1.0)
        self._picture = None
        self._hits = []
        self.detailed = set()
        if not self.model or not self.model.parts:
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(QRectF(12, 0, w - 24, h), int(Qt.AlignCenter | Qt.TextWordWrap), NO_MODEL)
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        r, u, d = self._basis()
        light = d - 0.55 * u + 0.35 * r
        light = light / np.linalg.norm(light)
        cx, cy, zoom = w / 2, h / 2, self.zoom
        fast = self._moving and not native.LIB and self.face_total() > FAST_FACES
        still: list[_Item] = []  # in place …
        flying: list[_Item] = []  # … on their way to it (drawn over the others, which need not be done again)
        faint: dict[str, list[_Item]] = {"ref": [], "ghost": []}  # see-through
        boxes: list[tuple] = []
        labels: list[tuple[float, float, Part3D, np.ndarray, np.ndarray]] = []
        plan = self.plan()  # a crowded step: its groups in colour and a callout each (step_callouts)
        marks: list[dict] = []
        for p in self.model.parts:
            state = self._state(p)
            if not state:
                continue
            mesh = self._meshes.get(p.id) or self._meshes.setdefault(p.id, _Mesh(p))  # put on the model since
            off = self._offset(p, state)
            if p.detail and (p.id == self.selected or self._close_up(mesh, off, r, u, cx, cy, zoom, w, h)):
                # a small part drawn as a box shows its real shape when it is picked, and when the picture is zoomed
                # in on it: a row of bolts seen from near must not be a row of boxes
                mesh = self._details.get(p.id) or self._details.setdefault(p.id, _Mesh(p.detailed()))
                self.detailed.add(p.id)
            colour, shine, metal = surface.material(p, paint=self.model.paint) if self.real_colours else (p.color, 0.2, 0.0)
            base = QColor(colour)
            if state == "current":
                base, metal = QColor(CURRENT), 0.0
            if plan is not None and state == "current":
                base = step_callouts.part_colour(self, p, plan)
            if state == "solo":
                metal = 0.0
                base = QColor(SELECTED)  # the part that is played stands out from all the others
            if (p.id == self.selected or p.id in self.marked) and mesh.pieces[0].is_mesh:  # a mesh has no outline to make thicker
                base = QColor((base.red() + 2 * SELECTED.red()) // 3, (base.green() + 2 * SELECTED.green()) // 3,
                              (base.blue() + 2 * SELECTED.blue()) // 3)
            into = faint[state] if state in faint else flying if state in ("solo", "brought") or (state == "current" and self._anim) else still
            for piece in mesh.pieces:
                if fast and mesh.faces > 400 and piece.is_mesh:
                    boxes.append((piece, off, base))
                else:
                    into.append(_Item(piece, off * -0.6 if piece.other_side else off, base, p.id, state != "ghost", p.id == self.selected or p.id in self.marked,
                                      shine, metal))
            if plan is not None:
                if state == "current" or p.id == self.selected:
                    c = step_callouts.surface_point(mesh) - self.target
                    half = (mesh.hi - mesh.lo) / 2
                    marks.append({"part": p, "x": float((c + off) @ r) * zoom + cx, "y": cy - float((c + off) @ u) * zoom,
                                  "hx": float(c @ r) * zoom + cx, "hy": cy - float(c @ u) * zoom,
                                  "depth": float((c + off) @ d), "current": state == "current",
                                  "size": 2 * zoom * min(float(np.abs(r) @ half), float(np.abs(u) @ half))})
            elif state == "current" or p.id == self.selected:
                c = mesh.centre - self.target
                labels.append((float((c + off) @ r) * zoom + cx, cy - float((c + off) @ u) * zoom, p, c, off))
        self._paint_parts(painter, still, flying, faint, r, u, d, light, w, h)
        for piece, off, base in boxes:
            self._paint_box(painter, piece.lo + off - self.target, piece.hi + off - self.target, r, u, cx, cy, zoom, base)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self._solo:  # one part is played: only its way and its place are marked, no numbers over them
            self._paint_way(painter, r, u, cx, cy, zoom, w)
        elif plan is not None:
            step_callouts.paint(self, painter, plan, marks, w, h)
        else:
            self._paint_labels(painter, labels, r, u, cx, cy, zoom)
        self._paint_triad(painter, r, u, h)

    def _hurry(self, flying: bool = False) -> bool:
        """The picture is wanted at once, and one with everything in it (smooth edges, dark corners, every line) would
        take too long on this computer: a plain one first, the good one when all is still."""
        if self._static or not (self._moving or flying or self._settling.isActive()):
            return False
        took = self._fine.get(flying, self._fine.get(False, 0.0))
        return not native.LIB or took > (FINE_FLYING if flying else FINE)

    def _close_up(self, mesh: _Mesh, off, r, u, cx: float, cy: float, zoom: float, w: int, h: int) -> bool:
        """Is this part big enough in the picture, and in it, for its box to look wrong? The size on the screen
        depends on the zoom only, not on how the model is turned: a part does not flicker while it is rotated."""
        # while the model is being turned only what is big enough to be seen as a shape: the frame stays quick
        if float((mesh.hi - mesh.lo).max()) * zoom < (DETAIL_PIXELS * 3 if self._moving and self._hurry() else DETAIL_PIXELS):
            return False
        c = mesh.centre - self.target + off
        x, y = float(c @ r) * zoom + cx, cy - float(c @ u) * zoom
        return -DETAIL_PIXELS <= x <= w + DETAIL_PIXELS and -DETAIL_PIXELS <= y <= h + DETAIL_PIXELS

    def _paint_parts(self, painter, still, flying, faint, r, u, d, light, w: int, h: int) -> None:
        """All parts through the depth buffer, as one image (and one more for each kind of see-through part)."""
        dpr = painter.device().devicePixelRatioF() if painter.device() else 1.0  # a screen at 125 %: its real pixels
        started = time.perf_counter()
        busy = self._hurry(bool(flying))
        smooth = 2 if not busy and dpr < 2 and (native.LIB or self.face_total() <= SMOOTH_FACES) else 1
        # … and a big one that is being turned a little coarser: the hand needs a quick picture, the eye a sharp one at rest
        scale = dpr * (0.65 if busy and self._moving and not native.LIB and self.face_total() > QUICK_FACES else smooth)
        width, height = math.ceil(w * scale), math.ceil(h * scale)
        camera = _Camera(r, u, d, light, self.target.copy(), self.zoom, width, height, scale, busy)
        camera.cx, camera.cy, camera.desk = w * scale / 2, h * scale / 2, self._desk

        def layer(name: str, items: list[_Item], under: _Layer | None = None) -> _Layer:
            old = self._layers.get(name)
            if native.LIB:
                if under is not None or old is None or not old.fits(items, camera):
                    old = self._layers[name] = quick_layer.QuickLayer(items, camera, under, old)
            elif under is not None or old is None or not old.fits(items, camera):
                old = self._layers[name] = _Layer(items, camera, under)
            return old

        solid = layer("still", still)
        if flying:
            solid = layer("flying", flying, solid)
        else:
            self._layers.pop("flying", None)
        shown = [(solid, 1.0)] + [(layer(name, items), alpha) for (name, items), alpha in zip(faint.items(), (0.47, 0.30)) if items]
        old, fresh = self._picture_kept if not flying else None, True
        if old and old[0] == camera.key and len(old[1]) == len(shown) and all(a[0] is b[0] for a, b in zip(old[1], shown)):
            images, fresh = old[2], False  # nothing but a label has changed
        else:
            half = {"half": True} if native.LIB and smooth == 2 else {}  # scaled down there: quicker than by the painter
            images = [one.picture(camera, scale, None if one is solid else solid, not busy, **half) for one, _alpha in shown]
        self._picture_kept = (camera.key, shown, images)
        self._picture = (scale, width, height, shown)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        area = QRectF(0, 0, images[0].width() * smooth / scale, images[0].height() * smooth / scale) if native.LIB and smooth == 2 else \
            QRectF(0, 0, width / scale, height / scale)
        for image, (one, alpha) in zip(images, shown):
            painter.setOpacity(alpha)
            painter.drawImage(area, image)
        painter.setOpacity(1.0)
        if native.LIB and not busy and not self._static and fresh and (flying or solid.known):  # the first one takes longer
            took = time.perf_counter() - started
            self._fine[bool(flying)] = (took + self._fine.get(bool(flying), took)) / 2
        self._drawn = ([self._layers["still"], *([solid] if flying else []), *(one for one, _a in shown[1:])], scale)

    def _paint_box(self, painter, lo, hi, r, u, cx, cy, zoom, base) -> None:
        """A part as its box, see-through: what a very big model shows while the mouse turns it."""
        c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        sx, sy = ((c @ r) * zoom + cx).tolist(), (cy - (c @ u) * zoom).tolist()
        painter.setPen(QPen(EDGE, 1.0))
        painter.setBrush(QColor(base.red(), base.green(), base.blue(), 60))
        for quad in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
            corners = [(sx[i], sy[i]) for i in quad]
            painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in corners]))

    def _paint_labels(self, painter: QPainter, labels, r, u, cx, cy, zoom) -> None:
        if not labels:
            return
        font = QFont(theme.app_font())
        k = self._text_scale
        font.setPointSizeF(9.5 * k)
        font.setBold(True)
        painter.setFont(font)
        for x, y, part, centre, off in labels:
            if np.any(off):  # the way the part travels to its place
                hx, hy = float(centre @ r) * zoom + cx, cy - float(centre @ u) * zoom
                painter.setPen(QPen(QColor("#2E9D5B"), 1.6, Qt.DashLine))
                painter.drawLine(QPointF(x, y), QPointF(hx, hy))
                painter.setBrush(QColor("#2E9D5B"))
                painter.setPen(Qt.NoPen)
                painter.drawEllipse(QPointF(hx, hy), 3.5, 3.5)
            if not self.show_labels:
                continue
            no = self.model.bom_no(part) if part.step else 0
            text = str(no) if no and part.id != self.selected else part.name
            width = max(22.0 * k, painter.fontMetrics().horizontalAdvance(text) + 12.0 * k)
            box = QRectF(x - width / 2, y - 11 * k, width, 22 * k)
            painter.setPen(QPen(QColor("#1E2A3A"), 1.2 * k))
            painter.setBrush(QColor(255, 255, 255, 235) if part.id != self.selected else QColor("#FFE7C7"))
            painter.drawRoundedRect(box, 11 * k, 11 * k)
            painter.drawText(box, Qt.AlignCenter, text)

    def _paint_way(self, painter: QPainter, r, u, cx: float, cy: float, zoom: float, w: int) -> None:
        """The part that is played by itself: its way as a dashed line with an arrow towards its place (the
        direction), its place as a ring with a cross (the position), and in words where it comes from."""
        part = self.model.part(self._solo) if self.model else None
        if part is None or self._solo not in self._meshes:
            return
        k = self._text_scale
        mesh, travel = self._meshes[self._solo], self.travel_of(part)
        home = mesh.centre - self.target
        t = self._solo_anim
        now = home + travel * max(self.explode, t * t * (3 - 2 * t))
        start = home + travel

        def at(c) -> QPointF:
            return QPointF(float(c @ r) * zoom + cx, cy - float(c @ u) * zoom)

        a, b, m = at(start), at(home), at(now)
        orange = QColor(SELECTED)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 4.2 * k, Qt.SolidLine, Qt.RoundCap))  # reads on any colour
        painter.drawLine(a, b)
        painter.setPen(QPen(orange, 2.0 * k, Qt.DashLine, Qt.RoundCap))
        painter.drawLine(a, b)
        length = math.hypot(b.x() - a.x(), b.y() - a.y())
        if length > 18 * k:  # arrow heads along the way, pointing at the place
            ux, uy = (b.x() - a.x()) / length, (b.y() - a.y()) / length
            painter.setPen(Qt.NoPen)
            painter.setBrush(orange)
            for f in ((0.5,) if length < 120 * k else (0.3, 0.62)):
                px, py = a.x() + ux * length * f, a.y() + uy * length * f
                s = 7.5 * k
                painter.drawPolygon(QPolygonF([QPointF(px + ux * s, py + uy * s),
                                               QPointF(px - ux * s * 0.7 - uy * s * 0.75, py - uy * s * 0.7 + ux * s * 0.75),
                                               QPointF(px - ux * s * 0.7 + uy * s * 0.75, py - uy * s * 0.7 - ux * s * 0.75)]))
        painter.setBrush(Qt.NoBrush)  # where it waits
        painter.setPen(QPen(orange, 1.4 * k, Qt.DotLine))
        painter.drawEllipse(a, 6 * k, 6 * k)
        ring = (11 + (4 * (self._solo_hold % 12) / 12 if t <= 0 else 0)) * k  # its place: beats once it has arrived
        painter.setPen(QPen(QColor(255, 255, 255, 230), 5.0 * k))
        painter.drawEllipse(b, ring, ring)
        painter.setPen(QPen(orange, 2.4 * k))
        painter.drawEllipse(b, ring, ring)
        painter.drawLine(QPointF(b.x() - 5 * k, b.y()), QPointF(b.x() + 5 * k, b.y()))
        painter.drawLine(QPointF(b.x(), b.y() - 5 * k), QPointF(b.x(), b.y() + 5 * k))
        font = QFont(theme.app_font())
        font.setPointSizeF(9.0 * k)
        font.setBold(True)
        painter.setFont(font)
        fm = painter.fontMetrics()

        def pill(point: QPointF, text: str, below: bool) -> None:
            width = fm.horizontalAdvance(text) + 14 * k
            x = min(max(point.x() - width / 2, 4), max(4.0, w - width - 4))
            box = QRectF(x, point.y() + (16 * k if below else -38 * k), width, 22 * k)
            painter.setPen(QPen(orange.darker(115), 1.3 * k))
            painter.setBrush(QColor(255, 247, 235, 245))
            painter.drawRoundedRect(box, 11 * k, 11 * k)
            painter.setPen(QColor("#1E2A3A"))
            painter.drawText(box, Qt.AlignCenter, text)

        lower = b.y() >= a.y()  # the label of the lower end under it, of the upper end above it
        pill(b, "ตำแหน่งติดตั้ง", below=lower)
        pill(a, f"{self.way_in(travel)} · {float(np.linalg.norm(travel)):,.0f} มม.", below=not lower)
        self.way = (self._solo, a, b, m)  # for tests: where the way was drawn

    def _paint_triad(self, painter: QPainter, r, u, h: int) -> None:
        k = self._text_scale
        ox, oy = 46.0 * k, h - 46.0 * k
        font = QFont(theme.app_font())
        font.setPointSizeF(8.5 * k)
        painter.setFont(font)
        for axis, color, name in (((1, 0, 0), "#D64545", "X ท้ายรถ"), ((0, 1, 0), "#2E9D5B", "Y ขวา"), ((0, 0, 1), "#1F5FA8", "Z")):
            a = np.array(axis, dtype=float)
            ex, ey = ox + float(a @ r) * 30 * k, oy - float(a @ u) * 30 * k
            painter.setPen(QPen(QColor(color if self._static else theme.c(color)), 2 * k))
            painter.drawLine(QPointF(ox, oy), QPointF(ex, ey))
            painter.drawText(QPointF(ex + 3, ey + 3), name)

    # ---- mouse ------------------------------------------------------------
    def drawn_faces(self) -> list[tuple[list, str]]:
        """Every triangle of the last picture that faces the camera as (corners on the screen, part id)."""
        layers, scale = self._drawn
        return [([(x / scale, y / scale) for x, y, _z in tri], part_id) for one in layers for xyz, part_id in one.faces for tri in xyz.tolist()]

    def pick(self, x: float, y: float) -> str:
        """The part seen at a point of the last picture."""
        if not self._picture:
            return ""
        scale, width, height, layers = self._picture
        px, py = math.floor(x * scale), math.floor(y * scale)
        if not (0 <= px < width and 0 <= py < height):
            return ""
        at = py * width + px
        best, found = zbuffer.EMPTY, ""
        for layer, _alpha in layers:
            if layer.buffer[at] < best:
                best, found = layer.buffer[at], layer.items_all[int(layer.owner_at(at))].part_id
        return found

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._drag = (event.position(), event.button(), bool(event.modifiers() & Qt.ShiftModifier), False)
        self.setFocus()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._drag:
            return
        last, button, shift, _moved = self._drag
        pos = event.position()
        dx, dy = pos.x() - last.x(), pos.y() - last.y()
        if abs(dx) + abs(dy) < 1:
            return
        if button == Qt.LeftButton and not shift:
            self.yaw = (self.yaw - dx * 0.4) % 360
            self.pitch = min(89.9, max(-89.9, self.pitch + dy * 0.4))
        else:
            r, u, _d = self._basis()
            self.target = self.target - (r * dx - u * dy) / self.zoom
        self._drag = (pos, button, shift, True)
        self._moving = True
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        moved = bool(self._drag and self._drag[3])
        second, self._double = self._double, False  # the release that ends a double click is not a click
        self._drag = None
        if self._moving:
            self._moving = False
            self._settling.start()
            self.update()
        if not moved and not second and event.button() == Qt.LeftButton:
            if step_callouts.tapped(self, event.position().x(), event.position().y()):
                return  # a label or a button of a crowded step: the group / the line, not the part under it
            self.last_click = event.position()
            self.selected = self.pick(event.position().x(), event.position().y())
            plan, part = self.plan(), (self.model.part(self.selected) if self.model else None)
            if plan is not None and part is not None and part.step == plan.step:  # … a part of it: its group, its line
                self.set_focus({part.group}, plan.no_of.get(part.id, 0))
            self.part_clicked.emit(self.selected)
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        part_id = self.pick(event.position().x(), event.position().y())
        self._double = True
        self.part_double_clicked.emit(part_id)
        if part_id:
            self.zoom_to([part_id])
        else:
            self.fit()

    def wheelEvent(self, event) -> None:  # noqa: N802
        self._settling.start()
        self.zoom_by(1.2 if event.angleDelta().y() > 0 else 1 / 1.2, event.position())

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_by(1.25)
        elif event.key() == Qt.Key_Minus:
            self.zoom_by(0.8)
        elif event.key() == Qt.Key_F:
            self.fit()
        else:
            super().keyPressEvent(event)
