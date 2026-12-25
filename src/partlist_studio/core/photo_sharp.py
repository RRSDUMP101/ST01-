"""รูปจริงให้คมชัด: a clearer copy of a real picture that is small or blurred. The picture itself is never touched: the copy lies beside
the data under the fingerprint of the picture, whoever shows it says so and can show the picture as it was taken.

Two ways, the better one first:
1. the same photo in full size, found in the workbook or the folder it once came from (add_originals): the pictures of a Part List
   are often made small on the way, the first file still has them as they were taken.
2. a network that learned what blurred and squeezed photos looked like before (Real-ESRGAN, realesr-general-x4v3, BSD licence in
   resources/photo_sharp_LICENSE.txt), worked out with numpy. A fifth of the picture as it was is mixed in, and its colours are
   kept: edges, holes and letters become clear, the part stays the part. What a photo does not show it cannot bring back.

A picture that is big and sharp enough stays as it is (look). One thread works, first on what is on a screen."""

from __future__ import annotations

import hashlib
import io
import logging
import threading
import time
import zipfile
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
F = np.float32
WEIGHTS = Path(__file__).resolve().parent.parent / "resources" / "photo_sharp.npz"
STYLE = "1"  # changes when the copies are made another way
ENOUGH = 1100  # pixels of the long side: a sharp picture of this size needs no copy
MOST = 2000  # of a copy
SOFT = .22  # below it a picture is blurred (blur)
KEPT, KEPT_BLURRED = .2, .08  # of the picture as it was, in the copy
KEEP = 2000  # copies made here
ALIKE = .38  # two pictures of the same photo (_apart)
TILE, EDGE = 384, 24  # the network looks at a piece at a time, and a little beyond its sides
PICTURES = (".jpg", ".jpeg", ".png")
MAGIC = {".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",), ".png": (b"\x89PNG\r\n\x1a\n",), ".gif": (b"GIF8",),
         ".bmp": (b"BM",), ".webp": (b"RIFF",), ".tif": (b"II*\0", b"MM\0*"), ".tiff": (b"II*\0", b"MM\0*")}
FULL, MADE, FINE, WAIT = "full", "made", "fine", "wait"  # what best() has found


# ---- how sharp a picture is ------------------------------------------------------------------------------------------------------
def _gray(im) -> np.ndarray:
    return np.asarray(im.convert("L"), F)


def _half(a: np.ndarray) -> np.ndarray:
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    a = a[:h, :w]
    return (a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) / 4


def _double(a: np.ndarray) -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.fromarray(a).resize((a.shape[1] * 2, a.shape[0] * 2), Image.BICUBIC), F)


def blur(im) -> float | None:
    """How much of the finest detail is there, beside the next coarser: 0.4 and more = sharp, below SOFT = blurred, None = nothing to
    tell it by. Looked at where the picture has most detail; the grain of the camera, measured where it has least, does not count."""
    a = _gray(im)
    if min(a.shape) < 72:
        return 1.0  # nothing smaller is worth looking at
    b = _half(a)
    c = _half(b)
    b = b[:c.shape[0] * 2, :c.shape[1] * 2]
    a = a[:b.shape[0] * 2, :b.shape[1] * 2]
    fine, next_ = (a - _double(b)) ** 2, (b - _double(c)) ** 2
    n, m, k = b.shape[0] // 16, b.shape[1] // 16, 16
    fine = fine[:n * 2 * k, :m * 2 * k].reshape(n, 2 * k, m, 2 * k).mean((1, 3)).ravel()
    next_ = next_[:n * k, :m * k].reshape(n, k, m, k).mean((1, 3)).ravel()
    order = np.argsort(next_)
    most, least = order[-max(4, len(order) // 12):], order[:max(4, len(order) // 4)]
    f = fine[most].mean() - 1.2 * float(np.median(fine[least]))
    s = next_[most].mean() - 1.2 * float(np.median(next_[least]))
    return float(np.sqrt(max(0.0, f) / s)) if s > 2 else None


def look(im) -> tuple[int, int] | None:
    """The size at which the network should see the picture: its own, or a smaller one when it is so blurred that nothing is lost
    by it. None: big and sharp enough as it is."""
    long = max(im.size)
    sharp = blur(im)
    if sharp is not None and sharp >= SOFT:
        return None if long >= ENOUGH else im.size
    from PIL import Image

    bare = sharp is None  # a plate without anything on it, or so blurred that nothing of it is left at this size
    for k in (2, 3, 4, 6, 8):
        if long / k < 200:
            break
        size = (max(1, round(im.width / k)), max(1, round(im.height / k)))
        now = blur(im.resize(size, Image.LANCZOS))
        if now is not None and now >= SOFT:
            return size
        bare = bare and now is None
    if bare:
        return None if long >= ENOUGH else im.size
    k = max(1.0, long / 320)
    return max(1, round(im.width / k)), max(1, round(im.height / k))


# ---- the network -----------------------------------------------------------------------------------------------------------------
class _Net:
    """33 layers of 3 x 3 weights, each followed by a bend of its own per channel; the last one gives the 4 x 4 pixels of every pixel."""

    def __init__(self):
        with np.load(WEIGHTS) as d:
            self.layers = []
            for i in range(sum(k.startswith("w") for k in d.files)):
                w = d[f"w{i}"].astype(F)
                self.layers.append((w.transpose(2, 3, 1, 0).reshape(-1, w.shape[0]), d[f"b{i}"].astype(F),
                                    d[f"p{i}"].astype(F) if f"p{i}" in d.files else None))

    def run(self, x: np.ndarray, stopped: Callable[[], bool]) -> np.ndarray:
        """x: height, width, 3 of 0..1 → four times as big"""
        h, w, _three = x.shape
        y = x
        for weights, bias, bend in self.layers:
            deep = y.shape[2]
            wide = np.pad(y, ((1, 1), (1, 1), (0, 0)))
            out = np.empty((h, w, weights.shape[1]), F)
            step = max(1, 2_000_000 // (w * deep * 9))
            row, col, chan = wide.strides
            for top in range(0, h, step):
                if stopped():
                    raise InterruptedError
                end = min(h, top + step)
                near = np.lib.stride_tricks.as_strided(wide[top:], (end - top, w, 3, 3, deep), (row, col, row, col, chan))
                o = near.reshape((end - top) * w, -1) @ weights
                o += bias
                if bend is not None:
                    o = np.where(o < 0, o * bend, o)
                out[top:end] = o.reshape(end - top, w, -1)
            y = out
        y = y.reshape(h, w, 3, 4, 4).transpose(0, 3, 1, 4, 2).reshape(h * 4, w * 4, 3)
        return y + x.repeat(4, 0).repeat(4, 1)


_net: _Net | None = None
_net_lock = threading.Lock()


def _enlarged(x: np.ndarray, stopped) -> np.ndarray:
    global _net
    with _net_lock:
        if _net is None:
            _net = _Net()
    h, w, _three = x.shape
    out = np.empty((h * 4, w * 4, 3), F)
    for top in range(0, h, TILE):
        for left in range(0, w, TILE):
            t, le, b, r = max(0, top - EDGE), max(0, left - EDGE), min(h, top + TILE + EDGE), min(w, left + TILE + EDGE)
            piece = _net.run(x[t:b, le:r], stopped)
            bottom, right = min(h, top + TILE), min(w, left + TILE)
            out[top * 4:bottom * 4, left * 4:right * 4] = piece[(top - t) * 4:(bottom - t) * 4, (left - le) * 4:(right - le) * 4]
    return out


def upright(data: bytes):
    """The picture the way it is looked at (phones only write down how they were held)."""
    from PIL import Image, ImageOps

    im = Image.open(io.BytesIO(data))
    im = ImageOps.exif_transpose(im) or im
    if im.mode in ("RGBA", "LA", "P"):  # see-through is white, not black
        im = im.convert("RGBA")
        back = Image.new("RGBA", im.size, "white")
        back.alpha_composite(im)
        im = back
    return im.convert("RGB")


def _jpeg(im) -> bytes:
    file = io.BytesIO()
    im.save(file, "JPEG", quality=90)
    return file.getvalue()


def _fitted(im, most: int = MOST):
    from PIL import Image

    k = most / max(im.size)
    return im if k >= 1 else im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)


def clearer(data: bytes, stopped: Callable[[], bool] = lambda: False) -> bytes | None:
    """A clearer copy of a picture as a JPEG; None when it is big and sharp enough as it is."""
    from PIL import Image

    im = upright(data)
    size = look(im)
    if size is None:
        return None
    seen = im if size == im.size else im.resize(size, Image.LANCZOS)
    x = np.asarray(seen, F) / 255
    y = Image.fromarray((_enlarged(x, stopped).clip(0, 1) * 255 + .5).astype(np.uint8))
    y = _fitted(y)
    before = im.resize(y.size, Image.LANCZOS)
    kept = KEPT if size == im.size else KEPT_BLURRED
    out = np.asarray(y, F) * (1 - kept) + np.asarray(before, F) * kept
    # the colours and the light of the picture as it was
    small = (max(1, y.width // 24), max(1, y.height // 24))
    tint = np.asarray(before.resize(small, Image.BOX), F) - np.asarray(Image.fromarray(out.clip(0, 255).astype(np.uint8)).resize(small, Image.BOX), F)
    for c in range(3):
        out[..., c] += np.asarray(Image.fromarray(tint[..., c]).resize(y.size, Image.BICUBIC), F)
    return _jpeg(Image.fromarray((out.clip(0, 255) + .5).astype(np.uint8)))


def view(path: str | Path, fit: Callable[[int, int], tuple[int, int]]):
    """The picture as big as fit(width, height) says, for a screen: every pixel counts there, so it is made small with the best
    filter there is, and what a smaller picture loses in crispness is given back."""
    from PIL import Image, ImageFilter

    with Image.open(path) as im:
        turned = im.getexif().get(274, 1) in (5, 6, 7, 8)
        w, h = fit(*(im.size[::-1] if turned else im.size))
        w, h = max(1, w), max(1, h)
        im.draft("RGB", (2 * max(w, h),) * 2 if turned else (2 * w, 2 * h))
        im = _turned_as_held(im)
    if im.size == (w, h):
        return im
    k = w / im.width
    im = im.resize((w, h), Image.LANCZOS, reducing_gap=3)
    return im.filter(ImageFilter.UnsharpMask(.6, 60, 2)) if k < .8 else im


def is_picture(path: str | Path) -> bool:
    """A picture by its name and by what is in it: nothing else of this PC is ever sent as one."""
    if Path(path).suffix.lower() not in MAGIC:
        return False
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return False
    return any(head.startswith(m) for kind in MAGIC.values() for m in kind)  # a .jpg that is a PNG inside is a picture too


def smaller(path: str | Path, side: int) -> bytes | None:
    """A picture made smaller for a phone (its long side in pixels), as a JPEG; None = it is not bigger than that."""
    from PIL import Image

    with Image.open(path) as im:
        k = side / max(im.size)
    return _jpeg(view(path, lambda w, h: (round(w * k), round(h * k)))) if k < .87 else None


# ---- the same photo in full size -------------------------------------------------------------------------------------------------
def _pictures_in(path: Path) -> Iterator[tuple[str, Callable[[], bytes]]]:
    """(name, read) of every picture of a workbook, a folder, or the picture itself."""
    if path.is_dir():
        for f in sorted(path.rglob("*")):
            if f.suffix.lower() in PICTURES and f.is_file():
                yield str(f), f.read_bytes
    elif path.suffix.lower() in PICTURES:
        yield str(path), path.read_bytes
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if "/media/" in name and name.lower().endswith(PICTURES):
                    yield name, lambda name=name: z.read(name)


def _coarse(im) -> np.ndarray:
    from PIL import Image

    a = np.asarray(im.convert("L").resize((32, 32), Image.BOX), F).ravel()
    a = a - a.mean()
    return a / max(float(np.linalg.norm(a)), 1e-6)


def _apart(small, big) -> float:
    """How far two pictures are from each other in the worst of 12 x 12 fields, beside what there is to see in it: the same photo
    stays below ALIKE, another caption on it does not. Lighter or darker as a whole does not count."""
    from PIL import Image

    k = min(1.0, 160 / max(small.size))
    size = (max(16, round(small.width * k)), max(16, round(small.height * k)))
    a, b = (np.asarray(x.convert("L").resize(size, Image.LANCZOS), F) for x in (small, big))
    a, b = a - a.mean(), b - b.mean()
    d = np.abs(a - b * (a.std() / max(float(b.std()), 1e-3)))
    if d.mean() > 6:
        return 9.0
    return max(float(f.mean() / (6 + g.std())) for r, s in zip(np.array_split(d, 12, 0), np.array_split(a, 12, 0))
               for f, g in zip(np.array_split(r, 12, 1), np.array_split(s, 12, 1)))


class PhotoSharpener:
    """The clearer copies of the pictures of one program: <fingerprint>-full.jpg is the same photo in full size, -<STYLE>.jpg what
    was worked out, -<STYLE>.ok an empty file: looked at, fine as it is."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self.listeners: list[Callable[[str], None]] = []  # told from the thread: this path was looked at
        self._lock = threading.Condition()
        self._prints: dict[str, tuple[int, int, str]] = {}  # path → when, size, fingerprint
        self._there: set[str] | None = None  # names in the folder
        self._now: OrderedDict[str, None] = OrderedDict()  # on a screen: the last asked for first
        self._later: OrderedDict[str, None] = OrderedDict()
        self._busy = ""
        self._thread: threading.Thread | None = None
        self._stopped = False

    # ---- what there is
    def _names(self) -> set[str]:
        if self._there is None:
            try:
                self._there = {f.name for f in self.folder.iterdir()}
            except OSError:
                self._there = set()
        return self._there

    def _print(self, path: str) -> str:
        """The fingerprint of a picture; '' when it cannot be read."""
        try:
            stat = Path(path).stat()
            known = self._prints.get(path)
            if known is None or known[:2] != (stat.st_mtime_ns, stat.st_size):
                known = (stat.st_mtime_ns, stat.st_size, hashlib.blake2b(Path(path).read_bytes(), digest_size=10).hexdigest())
                self._prints[path] = known
            return known[2]
        except OSError:
            return ""

    def best(self, path: str) -> tuple[str, str]:
        """(the clearest there is of this picture, what it is): FULL - the same photo in full size, MADE - worked out here, FINE - the
        picture itself is clear enough, WAIT - not looked at yet (ask)."""
        mark = self._print(path) if path else ""
        if not mark:
            return path, FINE
        with self._lock:
            names = self._names()
            full = f"{mark}-full.jpg" in names
            stem = f"{mark}-full" if full else mark
            if f"{stem}-{STYLE}.jpg" in names:
                return str(self.folder / f"{stem}-{STYLE}.jpg"), MADE
            shown = str(self.folder / f"{mark}-full.jpg") if full else path
            return shown, (FULL if full else FINE) if f"{stem}-{STYLE}.ok" in names else WAIT

    def _keep(self, name: str, data: bytes) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / f"{name}.{threading.get_ident()}.tmp"
        part.write_bytes(data)
        part.replace(self.folder / name)
        with self._lock:
            self._names().add(name)

    # ---- making them
    def ask(self, path: str, soon: bool = True) -> None:
        """Make the clearer copy of a picture, before those that nobody looks at now (soon=False)."""
        if path and self.best(path)[1] == WAIT:
            self._put([path], soon)

    def ask_all(self, paths: Iterable[str]) -> None:
        """Pictures nobody looks at now, one after the other with pauses between them."""
        self._put(paths, False)

    def _put(self, paths: Iterable[str], soon: bool) -> None:
        with self._lock:
            if self._stopped:
                return
            for path in paths:
                if soon:
                    self._later.pop(path, None)
                    self._now[path] = None
                    self._now.move_to_end(path)
                elif path and path not in self._now:
                    self._later.setdefault(path)
            self._lock.notify_all()
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="photo-sharp", daemon=True)
                self._thread.start()

    def wait(self, path: str, seconds: float) -> tuple[str, str]:
        """best(), after waiting for it if it has to be made."""
        self.ask(path)
        end = time.monotonic() + seconds
        with self._lock:
            while not self._stopped and (path in self._now or path in self._later or self._busy == path) and time.monotonic() < end:
                self._lock.wait(min(1.0, max(.01, end - time.monotonic())))
        return self.best(path)

    @property
    def busy(self) -> bool:
        return self._thread is not None

    def stop(self, seconds: float = 2.0) -> None:
        """The program closes: the picture being made is given up."""
        with self._lock:
            self._stopped = True
            self._now.clear()
            self._later.clear()
            self._lock.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(seconds)

    def _work(self) -> None:
        while True:
            with self._lock:
                if self._stopped or not (self._now or self._later):
                    self._thread = None
                    self._lock.notify_all()
                    return
                soon = bool(self._now)
                path = self._now.popitem()[0] if soon else self._later.popitem(last=False)[0]
                self._busy = path
            start = time.monotonic()
            try:
                self._make(path)
            except InterruptedError:
                pass
            except Exception as exc:  # noqa: BLE001 - damaged, a full disk: shown as it is until the program starts again
                log.warning("clearer copy of %s: %s", path, exc)
                mark = self._print(path)
                with self._lock:
                    self._names().update({f"{mark}-{STYLE}.ok", f"{mark}-full-{STYLE}.ok"})
            with self._lock:
                self._busy = ""
                self._lock.notify_all()
            if not self._stopped:
                self._tell(path)
            if not soon:  # nobody waits for it: the computer has other things to do as well
                with self._lock:
                    self._lock.wait_for(lambda: self._stopped or self._now, min(10.0, time.monotonic() - start))

    def _tell(self, path: str) -> None:
        for tell in list(self.listeners):
            try:
                tell(path)
            except RuntimeError:  # whoever wanted to know is gone
                self.listeners.remove(tell)

    def _make(self, path: str) -> None:
        source, state = self.best(path)
        if state != WAIT:
            return
        mark = self._print(path)
        stem = f"{mark}-full" if source != path else mark
        data = clearer(Path(source).read_bytes(), lambda: self._stopped)
        self._keep(f"{stem}-{STYLE}.jpg" if data else f"{stem}-{STYLE}.ok", data or b"")

    # ---- the same photo in full size
    def add_originals(self, sources: Iterable[str | Path], known: Iterable[str], told: Callable[[int], None] = lambda _n: None) -> dict:
        """Look in workbooks, folders or pictures for the photos the small pictures `known` were made of, and keep them in full size:
        {pictures: different small ones, looked: pictures in the sources, found, already}."""
        from PIL import Image

        small: dict[str, tuple[str, object, np.ndarray]] = {}  # fingerprint → path, picture, coarse
        already = 0
        for path in known:
            mark = self._print(path) if path else ""
            if not mark or mark in small:
                continue
            if f"{mark}-full.jpg" in self._names():
                already += 1
            try:
                im = upright(Path(path).read_bytes())
            except Exception:  # noqa: BLE001 - not a picture
                continue
            small[mark] = (path, im, _coarse(im))
        marks = list(small)
        table = np.stack([small[m][2] for m in marks]) if marks else np.zeros((0, 1024), F)
        best: dict[str, tuple[float, bytes, int, int]] = {}  # fingerprint → how far apart, photo, turned by, long side
        looked = 0
        for source in sources:
            for _name, read in _pictures_in(Path(source)):
                looked += 1
                told(looked)
                if not marks:
                    continue
                try:
                    data = read()
                    with Image.open(io.BytesIO(data)) as im:
                        long = max(im.size)
                        im.draft("RGB", (400, 400))
                        im.load()
                        view = _fitted(_turned_as_held(im), 400)
                except Exception:  # noqa: BLE001 - a drawing, a damaged picture
                    continue
                for turn in range(0, 360, 90):
                    seen = view.rotate(turn, expand=True) if turn else view
                    alike = table @ _coarse(seen)
                    for i in np.nonzero(alike > .93)[0]:
                        path, mine, _c = small[marks[i]]
                        shape = (mine.width / mine.height) / (seen.width / seen.height)
                        if long < 1.3 * max(mine.size) or not .96 < shape < 1.04:
                            continue
                        far = _apart(mine, seen)
                        if far > ALIKE:
                            continue
                        old = best.get(marks[i])
                        if old is None or long > 1.2 * old[3] or (far < old[0] and long * 1.2 > old[3]):
                            best[marks[i]] = (far, data, turn, long)
        found = 0
        for mark, (_far, data, turn, _long) in best.items():
            im = upright(data)
            if turn:
                im = im.rotate(turn, expand=True)
            im = _fitted(im)
            there = self.folder / f"{mark}-full.jpg"
            if there.is_file():
                with Image.open(there) as old:
                    if max(old.size) >= max(im.size):
                        continue
            found += 1
            for name in (f"{mark}-full-{STYLE}.jpg", f"{mark}-full-{STYLE}.ok"):  # made from the one before
                (self.folder / name).unlink(missing_ok=True)
                with self._lock:
                    self._names().discard(name)
            self._keep(f"{mark}-full.jpg", _jpeg(im))
            self._tell(small[mark][0])
        return {"pictures": len(small), "looked": looked, "found": found, "already": already}

    def tidy(self) -> None:
        """What was made another way before, what a program that was cut off left behind, and the oldest of very many copies."""
        try:
            files = [f for f in self.folder.iterdir() if f.is_file()]
            made = sorted((f for f in files if f.stem.endswith(f"-{STYLE}")), key=lambda f: f.stat().st_mtime, reverse=True)
            for f in {f for f in files if f not in made and not f.stem.endswith("-full")} | set(made[KEEP:]):
                f.unlink(missing_ok=True)
                with self._lock:
                    self._names().discard(f.name)
        except OSError:
            pass


def _turned_as_held(im):
    from PIL import ImageOps

    return (ImageOps.exif_transpose(im) or im).convert("RGB")
