"""ภาพซูมตำแหน่งติดตั้ง: where a part, or a bolt, belongs on the vehicle - seen from close by, in its place.

Beside the big picture of a part the technician needs the other half of the answer: where does it go? For that the camera
goes to the place: the part (orange) between what is there already when its step comes, from the side it is seen best from;
what stands in front of it is taken away, and said. In a corner stands the whole product with the same place marked. numpy
only, about a second each: made one after the other in a worker thread.
"""

from __future__ import annotations

import math

import numpy as np

from .. import native
from . import fitting, fixings, studio, surface, zbuffer
from .assembly3d import REF_GROUP, AssemblyModel, Part3D
from .pictures import Card, Map, Mark, Scene

HERE = "#E8751A"  # the part, or the bolts, a picture is about
THUMB = (500, 310)  # pixels of a zoomed picture in the list …
LARGE = (1500, 930)  # … and when it is opened
MAP = (330, 212)  # the whole product in its corner
NEAR, FAR, WIDE = 2.4, 3.6, 1.7  # what is taken along round the frame, in halves of its size: in front, behind, beside
SEEN = 0.62  # so much of the part must be seen, or what hides it is taken away
HARDLY = 0.20  # less than this: it is drawn through what hides it
CAB = "เก๋ง"  # the slab that stands for the back of the cab: only in the small picture
YAWS, PITCHES = tuple(range(20, 380, 30)), (22.0, 46.0, -24.0)


def there(model: AssemblyModel, step: int, keep: set[str]) -> list[Part3D]:
    """What stands there once this step is done, and always the parts of `keep`; without bolts."""
    now = model.steps[step - 1] if 0 < step <= len(model.steps) else None
    jig = now is not None and "จิ๊ก" in now.phase
    out = []
    for p in model.parts:
        if p.fix:
            continue
        if p.id not in keep:
            if p.step == 0 and jig or now is not None and p.step > step:
                continue
            if now is not None and p.step and p.step < step and now.without and now.without in (model.phase_of(p), p.group):
                continue
        out.append(p)
    return out


def toward(yaw: float, pitch: float) -> np.ndarray:
    """From what is looked at to the camera."""
    y, p = math.radians(yaw), math.radians(pitch)
    return np.array((math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)))


def _axes(yaw: float, pitch: float) -> np.ndarray:
    """right, up, away from the camera - as rows."""
    ahead = -toward(yaw, pitch)
    right = np.cross(ahead, (0.0, 0.0, 1.0))
    right /= np.linalg.norm(right)
    return np.stack([right, np.cross(right, ahead), ahead])


def _corners(lo, hi) -> np.ndarray:
    return np.array([[a, b, c] for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for c in (lo[2], hi[2])])


class Scenery:
    """Takes one model to pieces once, and then finds any place in it."""

    def __init__(self, model: AssemblyModel):
        self.model = model
        self.shapes = fitting.Shapes()
        self._maps: dict[tuple, tuple] = {}
        real = [p for p in model.parts if p.step > 0 and not p.fix] or [p for p in model.parts if not p.fix]
        self.lo, self.hi = (np.array(v, dtype=float) for v in model.bounds(real or None))

    # ---- what the pictures are about
    def of_card(self, card: Card) -> Scene | None:
        parts = [p for p in (self.model.part(i) for i in card.ids) if p is not None]
        if not parts:
            return None
        return self.of_points(parts) if parts[0].fix else self.of_part(parts[0], parts)

    def of_part(self, part: Part3D, like: list[Part3D] | None = None) -> Scene:
        """The place of a part. `like`: the parts of its kind, itself among them, that are marked in the small picture too."""
        if part.fix:
            return self.of_points([part])
        real = part.detailed()
        tri = self.shapes.tri(real)
        lo, hi = tri.reshape(-1, 3).min(axis=0), tri.reshape(-1, 3).max(axis=0)
        size = float(np.linalg.norm(hi - lo))
        round_it = float(np.clip(0.30 * size, 45.0, 260.0))
        stand = there(self.model, part.step, {part.id})
        out = np.clip(((lo + hi) - (self.lo + self.hi)) / np.maximum(self.hi - self.lo, 1.0), -1, 1)
        flat = (hi - lo + 1.0)
        broad = np.array([flat[1] * flat[2], flat[0] * flat[2], flat[0] * flat[1]])
        broad = broad / np.linalg.norm(broad)

        def wish(t: np.ndarray) -> float:
            return 0.45 + 0.30 * float(np.abs(t) @ broad) + 0.25 * float(np.clip(out @ t, -0.6, 1.0)) - (0.20 if t[2] < 0 else 0.0)

        yaw, pitch, hidden, seen = self._look(tri, lo - round_it, hi + round_it, stand, {part.id}, part.id, wish)
        place = self._place(stand, {part.id}, part.id, hidden, lo - round_it, hi + round_it, yaw, pitch)
        place.solids.append(studio.Solid(self._cut(tri, place), HERE))
        place.through = [tri] if seen < HARDLY else []
        place.title, place.words = part.name, where_words(like or [part], self.lo, self.hi)
        for no, (fix, points) in enumerate(fixings.lines(self.model, part=part), 1):  # its bolts, tightened
            place.waiting |= not fix["confirmed"]
            for p in points:
                pieces = [t for t in fixings.pieces(p) if len(t)]
                place.solids += [studio.Solid(c, "ชุบซิงค์") for t in pieces if len(c := self._cut(t, place))]
                place.marks.append(Mark(str(no), tuple(_head(p.fix))))
        place.map = self._map(part.step, yaw, like or [part], part)
        return self._lit(place)

    def of_points(self, points: list[Part3D]) -> Scene:
        """The place of a kind of fastening point: the first of them from close by (with those beside it), all of them in
        the small picture."""
        first = points[0]
        fix = first.fix
        d = float(fix["size"].lstrip("MØ"))
        near = [p for p in points if np.linalg.norm(np.array(p.fix["at"]) - fix["at"]) < 260.0]
        ends = np.array([e for p in near for e in (_head(p.fix), 2 * np.array(p.fix["at"]) - _head(p.fix))])
        round_it = float(np.clip(9.0 * d, 70.0, 170.0))
        lo, hi = ends.min(axis=0) - round_it, ends.max(axis=0) + round_it
        way = np.array(fix["axis"]) * fix["side"]
        holds = set(fix["holds"])
        stand = there(self.model, fix["step"], holds)
        bolts = [np.concatenate([t for t in fixings.pieces(p) if len(t)]) for p in near]

        def wish(t: np.ndarray) -> float:
            face = float(way @ t)
            return 0.40 + 0.60 * float(np.clip(face, -0.2, 0.72)) - 0.35 * max(face - 0.86, 0.0) - (0.08 if t[2] < 0 else 0.0)

        # its head is what one looks for
        heads = [b[(b @ way).mean(axis=1) > _head(p.fix) @ way - 0.25 * d] for b, p in zip(bolts, near)]
        yaw, pitch, hidden, seen = self._look(np.concatenate([h if len(h) else b for h, b in zip(heads, bolts)]), lo, hi, stand, holds, "", wish)
        place = self._place(stand, holds, "", hidden, lo, hi, yaw, pitch)
        place.solids += [studio.Solid(b, HERE) for b in bolts]
        place.through = bolts if seen < HARDLY else []
        place.title, place.waiting = fixings.text_of(fix), not fix["confirmed"]
        place.words = where_words(points, self.lo, self.hi)
        wide = max(float(np.ptp(b.reshape(-1, 3), axis=0).max()) for b in bolts)
        place.marks = [Mark("", tuple(np.array(p.fix["at"], dtype=float)), ring=max(0.75 * wide, 14.0)) for p in near]
        place.map = self._map(fix["step"], yaw, points, first)
        return self._lit(place)

    @staticmethod
    def _lit(place: Scene) -> Scene:
        """A few lamps are enough for a small picture, and fewer still where half the vehicle is in it."""
        place.lamps = 24 if sum(len(s.tri) for s in place.solids) < 60_000 else 14
        return place

    # ---- the camera
    def _look(self, aim: np.ndarray, lo, hi, stand: list[Part3D], own: set[str], itself: str,
              wish) -> tuple[float, float, list[Part3D], float]:
        """From where the target is seen best, what has to be taken away for it, and how much of it is seen then. `own`: what must stay in the picture;
        `itself`: the part the picture is about."""
        mid, half = (np.asarray(lo) + hi) / 2, float(np.linalg.norm(np.asarray(hi) - lo)) / 2
        views = sorted(((wish(toward(y, p)), float(y), p) for y in YAWS for p in PITCHES), reverse=True)
        best = (-1.0, views[0][1], views[0][2], 0.0)
        for good, yaw, pitch in views:
            if good <= best[0]:
                break  # not even with everything in sight
            seen = self._seen(aim, mid, half, stand, own, itself, yaw, pitch)[0]
            if good * (0.15 + 0.85 * seen) > best[0]:
                best = (good * (0.15 + 0.85 * seen), yaw, pitch, seen)
        _score, yaw, pitch, seen = best
        # what it sits in stays (a pin without its hinge tells nothing): such a part is drawn through it
        centre = (aim.reshape(-1, 3).min(axis=0) + aim.reshape(-1, 3).max(axis=0)) / 2
        own = own | {p.id for p in stand if (self.shapes.box(p)[0] < centre).all() and (self.shapes.box(p)[1] > centre).all()
                     and float(np.linalg.norm(self.shapes.box(p)[1] - self.shapes.box(p)[0])) < 3.0 * half}
        hidden: list[Part3D] = []
        for _ in range(3):
            if seen >= SEEN:
                break
            left = [p for p in stand if p not in hidden]
            seen, before = self._seen(aim, mid, half, left, own, itself, yaw, pitch)
            if seen >= SEEN or not before:
                break
            hidden += [left[n] for n in before]
        return yaw, pitch, hidden, seen

    def _seen(self, aim: np.ndarray, mid: np.ndarray, half: float, stand: list[Part3D], own: set[str], itself: str, yaw: float,
              pitch: float) -> tuple[float, list[int]]:
        """(the share of the target that is seen, the numbers of the parts that stand in front of it)."""
        axes = _axes(yaw, pitch)
        n = 130
        local = (aim - mid) @ axes.T
        a, b = local.reshape(-1, 3).min(axis=0), local.reshape(-1, 3).max(axis=0)
        grid = max(float((b - a)[:2].max()) / (n - 4), 0.2)
        shift = (a[:2] + b[:2]) / 2

        def screen(t: np.ndarray) -> np.ndarray:
            return np.stack(((t[..., 0] - shift[0]) / grid + n / 2, (t[..., 1] - shift[1]) / grid + n / 2, t[..., 2]), axis=-1)

        mine = zbuffer.new_buffer(n, n)
        zbuffer.fill(mine, n, n, screen(local))
        on = np.nonzero(mine != zbuffer.EMPTY)[0]
        if not len(on):
            return 0.0, []
        deep = zbuffer.depth_of(mine[on])
        tris, whose = [], []
        for k, p in enumerate(stand):
            if p.id == itself or p.step == 0 and CAB in p.name:
                continue
            c = (_corners(*self.shapes.box(p)) - mid) @ axes.T
            if (c[:, :2].min(axis=0) > b[:2]).any() or (c[:, :2].max(axis=0) < a[:2]).any() or c[:, 2].min() > b[2] or c[:, 2].max() < -NEAR * half:
                continue
            if native.LIB:
                move = -(axes @ mid)
                t = native.turn(self.shapes.tri(p.detailed()), axes * [[1 / grid], [1 / grid], [1]],
                                ((move[0] - shift[0]) / grid + n / 2, (move[1] - shift[1]) / grid + n / 2, move[2]), n, n)[0]
            else:
                t = screen((self.shapes.tri(p.detailed()) - mid) @ axes.T)
                t = t[zbuffer.with_pixels(t, n, n)]
            cut = t[:, :, 2].min(axis=1) < -NEAR * half  # a big sheet that reaches past the front of the picture
            if cut.any():
                t = np.concatenate([t[~cut], studio.saw(t[cut], (-1e9, -1e9, -NEAR * half), (1e9, 1e9, 1e9), faces=False)[0]])
            tris.append(t)
            whose.append(np.full(len(t), k))
        if not sum(len(t) for t in tris):
            return 1.0, []
        other = zbuffer.new_buffer(n, n)
        zbuffer.fill(other, n, n, np.concatenate(tris))
        front = other[on]
        hides = (front != zbuffer.EMPTY) & (zbuffer.depth_of(front) < deep - 0.8)
        owner = np.concatenate(whose)[(front[hides] & zbuffer.INDEX_MASK).astype(np.int64)]
        count = np.bincount(owner, minlength=len(stand))
        before = [k for k in np.argsort(-count) if count[k] > 0.06 * len(on) and stand[k].id not in own]
        return 1.0 - float(hides.sum()) / len(on), [int(k) for k in before]

    # ---- the scene
    def _place(self, stand: list[Part3D], own: set[str], itself: str, hidden: list[Part3D], lo, hi, yaw: float, pitch: float) -> Scene:
        """The parts round the place, cut off where the picture ends, without the part itself."""
        place = Scene("", [], yaw, pitch, (tuple(lo), tuple(hi)), floor=False, cards=None, fill=0.98, hidden=list(dict.fromkeys(fixings.plain_name(p.name) for p in hidden)))
        gone = {id(p) for p in hidden}
        least = 0.004 * float(np.linalg.norm(np.asarray(hi) - lo))  # what is smaller than a pixel or two only takes time
        for p in stand:
            if id(p) in gone or p.id == itself or p.step == 0 and CAB in p.name and p.id not in own:
                continue
            if float(np.linalg.norm(self.shapes.box(p)[1] - self.shapes.box(p)[0])) < least:
                continue
            t = self._cut(self.shapes.tri(p.detailed()), place, self.shapes.box(p))
            if len(t):
                place.solids.append(studio.Solid(t, surface.material_name(p, paint=self.model.paint)))
        return place

    @staticmethod
    def _cut(tri: np.ndarray, place: Scene, box: tuple | None = None) -> np.ndarray:
        lo, hi = (np.asarray(v) for v in place.frame)
        mid, half = (lo + hi) / 2, float(np.linalg.norm(hi - lo)) / 2
        axes = _axes(place.yaw, place.pitch)
        a, b = np.array((-WIDE, -WIDE, -NEAR)) * half, np.array((WIDE, WIDE, FAR)) * half
        if box is not None:
            c = (_corners(*box) - mid) @ axes.T
            if (c.min(axis=0) > b).any() or (c.max(axis=0) < a).any():
                return np.zeros((0, 3, 3))
            if (c.min(axis=0) > a).all() and (c.max(axis=0) < b).all():
                return tri
        t = (tri - mid) @ axes.T
        low, high = t.min(axis=1), t.max(axis=1)
        t = t[((high > a) & (low < b)).all(axis=1)]
        inside = ((t > a) & (t < b)).all(axis=(1, 2))
        whole = t[inside]
        rest = studio.saw(t[~inside], a, b, faces=False)[0] if not inside.all() else whole[:0]
        return np.concatenate([whole, rest]) @ axes + mid

    # ---- the whole product in the corner
    def _map(self, step: int, yaw: float, marked: list[Part3D], first: Part3D) -> Map:
        """Seen from the same side, from above. What is marked shows through whatever hides it."""
        w, h = MAP[0] * 2, MAP[1] * 2
        side = round((yaw % 360 - 38) / 90) % 4 * 90 + 38.0  # one of four corners: a picture serves many places
        stand = there(self.model, step, set(first.fix["holds"]) if first.fix else {first.id})
        key = (step, side, len(stand))
        if key not in self._maps:
            axes = _axes(side, 24.0)
            tris = [self.shapes.tri(p) for p in stand]
            all_, whose = np.concatenate(tris), np.repeat(np.arange(len(stand)), [len(t) for t in tris])
            local = all_ @ axes.T
            a, b = local.reshape(-1, 3).min(axis=0), local.reshape(-1, 3).max(axis=0)
            scale = 0.92 * min(w / max(b[0] - a[0], 1.0), h / max(b[1] - a[1], 1.0))
            mid = (a + b) / 2
            screen = _screen(local, mid, scale, w, h)
            some = zbuffer.with_pixels(screen, w, h)
            buffer = zbuffer.new_buffer(w, h)
            zbuffer.fill(buffer, w, h, screen[some], picked=True)
            on = np.nonzero(buffer != zbuffer.EMPTY)[0]
            seen = some[(buffer[on] & zbuffer.INDEX_MASK).astype(np.int64)]
            t = all_[seen]
            n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
            n = np.where((n @ axes[2] > 0)[:, None], -n, n)
            looks = [surface.material(p, paint=self.model.paint) for p in stand]
            table = np.array([[*(int(c[i:i + 2], 16) for i in (1, 3, 5)), shine, metal] for c, shine, metal in looks], dtype=float)[whose[seen]]
            light = axes[2] - 0.55 * axes[1] + 0.35 * axes[0]
            rgb = np.full((w * h, 3), 244.0)
            rgb[on] = surface.shade(n, table[:, :3], table[:, 3], table[:, 4], light / np.linalg.norm(light), axes[2])
            if len(self._maps) >= 6:
                self._maps.pop(next(iter(self._maps)))
            self._maps[key] = (rgb, zbuffer.depth_of(buffer), axes, mid, scale)
        base, depth, axes, mid, scale = self._maps[key]
        rgb = base.copy()
        spots = []
        for p in marked:
            tri = np.concatenate([t for t in fixings.pieces(p) if len(t)]) if p.fix else self.shapes.tri(p)
            screen = _screen(tri @ axes.T, mid, scale, w, h)
            buffer = zbuffer.new_buffer(w, h)
            zbuffer.fill(buffer, w, h, screen)
            on = np.nonzero(buffer != zbuffer.EMPTY)[0]
            free = zbuffer.depth_of(buffer[on]) < depth[on] + 3.0
            strong = np.where(free, 0.95, 0.55)[:, None] * (1.0 if p is first or p.fix else 0.75)
            rgb[on] = rgb[on] * (1 - strong) + np.array((232, 117, 26)) * strong
            c = screen.reshape(-1, 3)
            spots.append((float(c[:, 0].min() + c[:, 0].max()) / 4, float(c[:, 1].min() + c[:, 1].max()) / 4, float(np.ptp(c[:, :2], axis=0).max()) / 4))
        small = rgb.reshape(MAP[1], 2, MAP[0], 2, 3).mean(axis=(1, 3))
        here = spots[next(i for i, p in enumerate(marked) if p is first)]
        return Map((np.clip(small, 0, 255) + 0.5).astype(np.uint8), [s[:2] for s in spots], (here[0], here[1], max(here[2] + 5.0, 9.0)))


def _screen(local: np.ndarray, mid: np.ndarray, scale: float, w: int, h: int) -> np.ndarray:
    return np.stack((w / 2 + (local[..., 0] - mid[0]) * scale, h / 2 - (local[..., 1] - mid[1]) * scale, local[..., 2] - mid[2]), axis=-1)


def _head(fix: dict) -> np.ndarray:
    """Where the head of a bolt sits when it is tightened."""
    return np.array(fix["at"], dtype=float) + np.array(fix["axis"]) * fix["side"] * fix["grip"] / 2


# --------------------------------------------------------------------------- in words
def where_words(parts: list[Part3D], lo: np.ndarray, hi: np.ndarray) -> str:
    """'ด้านซ้าย–ขวา · ช่วงท้าย · ห่างจากหน้าตัวถัง 85 / 640 มม.': the side, the stretch, and the distances to measure."""
    at = np.array([p.fix["at"] if p.fix else p.centre() for p in parts], dtype=float)
    middle, half = (lo[1] + hi[1]) / 2, max((hi[1] - lo[1]) / 2, 1.0)
    out = []
    left, right = (at[:, 1] < middle - 0.12 * half).any(), (at[:, 1] > middle + 0.12 * half).any()
    out.append("ซ้ายและขวา" if left and right else "ด้านซ้าย" if left else "ด้านขวา" if right else "แนวกลาง")
    long = max(hi[0] - lo[0], 1.0)
    share = (at[:, 0] - lo[0]) / long
    where = [w for w, a, b in (("ช่วงหน้า", -9, 1 / 3), ("ช่วงกลาง", 1 / 3, 2 / 3), ("ช่วงท้าย", 2 / 3, 9)) if ((share >= a) & (share < b)).any()]
    out.append("ตลอดความยาว" if len(where) == 3 else "–".join(where))
    if all(p.step > 0 or p.fix for p in parts) and not any(p.group == REF_GROUP for p in parts):
        steps = sorted({round((x - lo[0]) / 5) * 5 for x in at[:, 0]})
        if len(steps) <= 6:
            out.append(f"จากหน้าสุด {' / '.join(f'{x:,}' for x in steps)} มม.")
        else:
            out.append(f"จากหน้าสุด {steps[0]:,} – {steps[-1]:,} มม.")
        off = sorted({round(abs(y - middle) / 5) * 5 for y in at[:, 1]})
        if len(off) <= 3 and off[-1] > 0:
            out.append(f"จากแนวกลาง {' / '.join(f'{y:,}' for y in off)} มม.")
    return " · ".join(out)
