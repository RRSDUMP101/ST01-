"""Real pictures on the screen of the PC, as sharp as the screen can show them: the clearest copy there is
(core/photo_sharp.py), made as big as it is drawn, in the pixels of the screen (125 % and 150 % of Windows, Retina of a Mac)."""

from __future__ import annotations

import base64
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QPointF
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QPixmap

from ..core import photo_sharp

_sharp: photo_sharp.PhotoSharpener | None = None
_kept: OrderedDict[tuple, QPixmap | None] = OrderedDict()


def use(sharp: photo_sharp.PhotoSharpener | None) -> None:
    global _sharp
    _sharp = sharp


def best(path: str) -> str:
    """The clearest there is of a picture now."""
    return _sharp.best(path)[0] if _sharp is not None and path else path


def to_image(im) -> QImage:
    im = im.convert("RGB")
    return QImage(im.tobytes(), im.width, im.height, 3 * im.width, QImage.Format_RGB888).copy()


def load(path: str, fit) -> QImage | None:
    """The picture as big as fit(width, height) says, in pixels; None when it cannot be opened."""
    try:
        return to_image(photo_sharp.view(path, fit))
    except Exception:  # noqa: BLE001 - missing, damaged, not a picture
        return None


def inside(wide: float, high: float, most: float = 4.0):
    """fit for load(): all of the picture in a box; a small one is not blown up more than `most` times."""
    def fit(w: int, h: int) -> tuple[int, int]:
        k = min(wide / w, high / h, most)
        return round(w * k), round(h * k)
    return fit


def pixmap(path: str, wide: float, high: float, ratio: float = 0) -> QPixmap | None:
    """A small picture for a table, kept: wide x high is the box in the units of the window."""
    if not path:
        return None
    ratio = ratio or _ratio()
    path = best(path)
    try:
        key = (path, Path(path).stat().st_mtime_ns, wide, high, ratio)
    except OSError:
        return None
    if key not in _kept:
        image = load(path, inside(wide * ratio, high * ratio))
        _kept[key] = QPixmap.fromImage(image) if image is not None else None
        if _kept[key] is not None:
            _kept[key].setDevicePixelRatio(ratio)
        while len(_kept) > 600:
            _kept.popitem(last=False)
    _kept.move_to_end(key)
    return _kept[key]


def _ratio() -> float:
    app = QGuiApplication.instance()
    return app.devicePixelRatio() if app is not None else 1.0


def tip(path: str, wide: int = 420) -> str:
    """<img> for a tooltip, `wide` units wide."""
    ratio = _ratio()
    image = load(best(path), lambda w, h: (round(wide * ratio), round(h * wide * ratio / w)))
    if image is None:
        return ""
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    return f"<img src='data:image/png;base64,{base64.b64encode(bytes(data)).decode()}' width='{wide}'>"


def draw_exact(p: QPainter, x: float, y: float, pix: QPixmap) -> None:
    """A pixmap made for the pixels of the screen (its device pixel ratio is that of the screen), on whole pixels: between two of
    them it would be blurred."""
    to_screen = p.deviceTransform()
    at = to_screen.map(QPointF(x, y))
    back, ok = to_screen.inverted()
    p.drawPixmap(back.map(QPointF(round(at.x()), round(at.y()))) if ok else QPointF(x, y), pix)
