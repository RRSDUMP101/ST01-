"""ภาพเสมือนจริง: the pictures of `core.pictures` with their numbers and names, the big window for them with the zoomed
pictures of every place beside it (`core.places`), and the form in which a person changes or confirms the bolt of a
fastening point."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from .. import native
from ..core import fixings, pictures, places, shop_names
from ..core.assembly3d import AssemblyModel
from . import theme
from .widgets import button, fit_to_screen, run_async
from .shop_names_dialog import NameBox
from .zooms import Zooms, signature

FAMILY = "Tahoma"
INK, BLUE, AMBER, HERE = QColor("#1E2A3A"), QColor("#1F5FA8"), QColor("#C46A00"), QColor(places.HERE)
QUICK = (500, 314)  # pixels of the first, rough picture; up to twice as many both ways where that takes no longer than …
SWIFT = 0.05  # … so many s: then the picture follows the mouse that turns it
MOST_LINES = 24  # more than so many lines under a saved picture nobody reads


class _Gone(Exception):
    """The window the picture was for was closed: nobody waits for it."""


class Darkroom(QObject):
    """Has one picture made at a time in a worker thread; what was asked for meanwhile waits, and only the last of it is
    made (someone who taps through the parts wants the one that is open now)."""

    ready = Signal(object, object, object)  # what it was asked for as, the scene, the shot
    going = Signal(float)
    failed = Signal(object, str)

    def __init__(self, parent=None, quiet: bool = False):
        """`quiet`: many small pictures in the background: the mouse pointer does not tell of them."""
        super().__init__(parent)
        self._busy, self._quiet = False, quiet
        self._next: tuple | None = None
        self._finish = False
        self.took = 0.0  # s: the last picture, without its scene

    def busy(self) -> bool:
        return self._busy

    def ask(self, key, make, width: int, height: int, finish: bool = False) -> None:
        """`make()` gives the scene (it runs in the worker too). `finish`: made to its end even if another one is asked for
        meanwhile; else it is given up then."""
        if self._busy:
            self._next = (key, make, width, height, finish)
            return
        self._busy, self._finish = True, finish

        def tell(done: float) -> None:
            if not isValid(self) or (self._next is not None and not self._finish):
                raise _Gone
            self.going.emit(done)

        def work():
            try:
                scene = make()
                started = time.perf_counter()
                shot = pictures.take(scene, width, height, tell)
                self.took = time.perf_counter() - started
                return scene, shot
            except _Gone:
                return None

        def over() -> bool:
            if not isValid(self):
                return False
            self._busy = False
            waiting, self._next = self._next, None
            if waiting:
                self.ask(*waiting)
            return True

        def done(result) -> None:
            if over() and result is not None:
                self.ready.emit(key, *result)

        def failed(message: str) -> None:
            if over():
                self.failed.emit(key, message)

        run_async(work, done, failed, quiet=self._quiet)


# --------------------------------------------------------------------------- the picture with its words
def picture(scene: pictures.Scene, shot, width: int = 0, words: bool = True, bare: bool = False) -> QPixmap:
    """The shot with the number or the name of each thing in it, `width` pixels wide (0: as it was taken). `bare`: small,
    in a list that says the rest."""
    rgb = np.ascontiguousarray(shot.rgb)
    h, w = rgb.shape[:2]
    image = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
    if width and width != w:
        image = image.scaledToWidth(width, Qt.SmoothTransformation)
    pixmap = QPixmap.fromImage(image)
    f = pixmap.width() / w
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    unit = max(pixmap.width() / 1000, 0.5)  # everything written grows with the picture
    for tri in scene.through:
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        for t in tri:
            a, b, c = ([v * f for v in shot.at(q)] for q in t)
            if (b[0] - a[0]) * (c[1] - a[1]) < (b[1] - a[1]) * (c[0] - a[0]):
                b, c = c, b  # all the same way round, or two halves of it would cancel out
            path.addPolygon(QPolygonF([QPointF(*a), QPointF(*b), QPointF(*c), QPointF(*a)]))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(HERE.red(), HERE.green(), HERE.blue(), 130))
        painter.drawPath(path)
    for m in scene.marks:
        if m.ring:
            at, r = QPointF(*(v * f for v in shot.at(m.at))), max(shot.size(m.at, m.ring) * f, 14 * unit)
            for colour, wide in ((QColor(255, 255, 255, 220), 6.5), (HERE, 3.2)):
                painter.setPen(QPen(colour, max(wide * unit, 1.0)))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(at, r, r)
    spots = [(m, QPointF(*(v * f for v in shot.at(m.at))), QPointF(*(v * f for v in shot.at(m.hole))) if m.hole else None) for m in scene.marks if m.text]
    line = QPen(QColor(31, 95, 168, 190), max(1.3 * unit, 1.0), Qt.DashLine)
    for _m, at, hole in spots:
        if hole is not None:
            painter.setPen(line)
            painter.drawLine(at, hole)
    if all(m.text.isdigit() for m, _a, _h in spots):
        _numbers(painter, spots, unit)
    elif words:
        _names(painter, spots, unit, pixmap.size())
    if bare:
        painter.end()
        return pixmap
    small = QFont(FAMILY)
    small.setPixelSize(max(round(15 * unit), 9))
    painter.setFont(small)
    painter.setPen(QColor("#5B6675"))
    box = QRectF(pixmap.rect()).adjusted(12 * unit, 8 * unit, -12 * unit, -8 * unit)
    note = pictures.NOTE + (f" · ซ่อน {' / '.join(scene.hidden[:3])} เพื่อให้เห็นจุดนี้" if scene.hidden else "")
    painter.drawText(box, Qt.AlignLeft | Qt.AlignBottom, note)
    if scene.waiting:
        _chip(painter, fixings.WAITING, QPointF(box.right(), box.top()), unit, AMBER, right=True)
    painter.end()
    return pixmap


def _numbers(painter: QPainter, spots: list, unit: float) -> None:
    font = QFont(FAMILY)
    font.setPixelSize(max(round(17 * unit), 10))
    font.setBold(True)
    painter.setFont(font)
    r = max(13 * unit, 8.0)
    put: list[QPointF] = []
    for m, at, hole in spots:
        way = QPointF(0.45, -1.0) if hole is None or hole.x() <= at.x() else QPointF(-0.45, -1.0)
        c = at + way * (r * 1.9)
        if any((c - q).manhattanLength() < 1.7 * r for q in put):
            continue  # one number for bolts that lie as close as this
        put.append(c)
        painter.setPen(QPen(BLUE, max(1.4 * unit, 1.0)))
        painter.drawLine(at, c)
        painter.setPen(QPen(Qt.white, max(1.6 * unit, 1.0)))
        painter.setBrush(BLUE)
        painter.drawEllipse(c, r, r)
        painter.setPen(Qt.white)
        painter.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, m.text)


def _names(painter: QPainter, spots: list, unit: float, size: QSize) -> None:
    """The names of the pieces: over the picture when they lie side by side, beside it when they stand in a pile."""
    font = QFont(FAMILY)
    font.setPixelSize(max(round(19 * unit), 10))
    font.setBold(True)
    painter.setFont(font)
    metrics = QFontMetricsF(font)
    high, pad = metrics.height() + 8 * unit, 10 * unit
    xs, ys = [at.x() for _m, at, _h in spots], [at.y() for _m, at, _h in spots]
    pile = max(xs) - min(xs) < 0.6 * (max(ys) - min(ys))
    ends: list[float] = []  # how far each row is taken
    low = 54 * unit
    for m, at, _hole in sorted(spots, key=lambda s: s[1].y() if pile else s[1].x()):
        wide = metrics.horizontalAdvance(m.text) + 2 * pad
        if pile:
            x = min(max(xs) + 0.20 * size.width(), size.width() - wide - pad)
            y = min(max(at.y() - high / 2, low), size.height() - high - pad)
            low = y + high + 6 * unit
            rect = QRectF(x, y, wide, high)
            to = QPointF(rect.left(), rect.center().y())
        else:
            x = min(max(at.x() - wide / 2, pad), size.width() - wide - pad)
            row = next((i for i, end in enumerate(ends) if x > end + 8 * unit), len(ends))
            ends[row:row + 1] = [x + wide]
            rect = QRectF(x, 50 * unit + row * (high + 8 * unit), wide, high)
            to = QPointF(min(max(at.x(), rect.left() + pad), rect.right() - pad), rect.bottom())
        painter.setPen(QPen(INK, max(1.2 * unit, 1.0)))
        painter.drawLine(to, at)
        painter.setBrush(INK)
        painter.drawEllipse(at, 3.2 * unit, 3.2 * unit)
        painter.setPen(QPen(QColor("#9FB0C6"), 1))
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawRoundedRect(rect, 5 * unit, 5 * unit)
        painter.setPen(INK)
        painter.drawText(rect, Qt.AlignCenter, m.text)


def _chip(painter: QPainter, text: str, at: QPointF, unit: float, colour: QColor, right: bool = False) -> None:
    font = QFont(FAMILY)
    font.setPixelSize(max(round(17 * unit), 10))
    font.setBold(True)
    painter.setFont(font)
    metrics = QFontMetricsF(font)
    wide, high = metrics.horizontalAdvance(text) + 20 * unit, metrics.height() + 6 * unit
    rect = QRectF(at.x() - (wide if right else 0), at.y(), wide, high)
    painter.setPen(Qt.NoPen)
    painter.setBrush(colour)
    painter.drawRoundedRect(rect, high / 2, high / 2)
    painter.setPen(Qt.white)
    painter.drawText(rect, Qt.AlignCenter, text)


def map_picture(m: pictures.Map, width: int = 0) -> QPixmap:
    """The whole product with a ring round the place, and a dot at every other place like it."""
    rgb = np.ascontiguousarray(m.rgb)
    h, w = rgb.shape[:2]
    pixmap = QPixmap.fromImage(QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy())
    if width and width != w:
        pixmap = pixmap.scaledToWidth(width, Qt.SmoothTransformation)
    f = pixmap.width() / w
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QPen(Qt.white, 1.0 * f))
    painter.setBrush(HERE)
    for x, y in m.spots if len(m.spots) > 1 else []:
        painter.drawEllipse(QPointF(x * f, y * f), 3.4 * f, 3.4 * f)
    painter.setBrush(Qt.NoBrush)
    x, y, r = (v * f for v in m.ring)
    if r < 0.3 * pixmap.height():  # round a side panel there is nothing to ring
        for colour, wide in ((Qt.white, 4.5), (QColor("#C62828"), 2.2)):
            painter.setPen(QPen(colour, wide * f))
            painter.drawEllipse(QPointF(x, y), r, r)
    painter.setPen(QPen(QColor("#C9D1DB"), 1.0))
    painter.drawRect(QRectF(pixmap.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
    painter.end()
    return pixmap


def card_words(card: pictures.Card, where: str = "") -> str:
    """'2.  โบลต์ M14×45 …', under it what the workshop calls it, and where it is."""
    first, _, rest = card.words.partition("\n")
    return "\n".join(x for x in ((f"{card.no}.  " if card.no else "") + first, f"ช่างเรียก: {card.call}" if card.call else "", rest, where) if x)


def with_list(pixmap: QPixmap, scene: pictures.Scene, zooms: dict | None = None) -> QPixmap:
    """The picture as it is saved: its title over it, and under it what stands beside it on the screen: every place from close
    by, and in words. `zooms`: number of the card → (zoomed picture, small picture, where it is)."""
    cards = [(n, c) for n, c in enumerate(scene.cards or []) if c.what != "note"]
    notes = [c.words for c in scene.cards or [] if c.what == "note"]
    if not cards and not notes and not scene.title and not scene.words:
        return pixmap
    unit = pixmap.width() / 1000
    title, text = QFont(FAMILY), QFont(FAMILY)
    title.setPixelSize(round(26 * unit))
    title.setBold(True)
    text.setPixelSize(round(15 * unit))
    metrics, head, edge = QFontMetricsF(text), round(52 * unit), 20 * unit
    zooms = zooms or {}
    alone = len(cards) == 1 and cards[0][0] in zooms  # one place: its words beside the picture, not under it
    across = 1 if not zooms and len(cards) < 2 else 2 if len(cards) <= 2 else 3
    wide = (pixmap.width() - edge * (across + 1)) / across
    cells = []  # (what is drawn, how high it is)
    for n, card in cards[:MOST_LINES]:
        zoom, small, where = zooms.get(n, (None, None, ""))
        words = card_words(card, where)
        top = wide * zoom.height() / zoom.width() + 6 * unit if zoom else 0.0
        beside = min(0.40 * wide, 190 * unit) if small else 0.0
        if alone:
            beside, top = min(0.40 * wide, 190 * unit) if small else 0.0, 0.0
        need = metrics.boundingRect(QRectF(0, 0, wide - beside - (8 * unit if small else 0), 10_000), int(Qt.TextWordWrap), words).height()
        low = max(need, beside * small.height() / small.width() if small else 0.0)
        high = wide * zoom.height() / zoom.width() if alone else top + low
        cells.append((zoom, small, words, top, beside, max(high, low) + 14 * unit))
    rows = [cells[i:i + across] for i in range(0, len(cells), across)]
    ends = notes + ([scene.words] if scene.words else []) + ([f"… อีก {len(cards) - MOST_LINES} รายการ – ดูในตารางน็อต โบลต์ (Excel)"] if len(cards) > MOST_LINES else []) \
        + ([pictures.TO_CONFIRM] if scene.waiting else [])
    line = metrics.height() + 8 * unit
    out = QPixmap(pixmap.width(), int(head + pixmap.height() + 14 * unit + sum(max(c[-1] for c in r) for r in rows) + line * len(ends) + 12 * unit))
    out.fill(Qt.white)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.setFont(title)
    painter.setPen(QColor(theme.NAVY_DEEP))
    painter.drawText(QRectF(edge, 0, pixmap.width() - 2 * edge, head), Qt.AlignVCenter | Qt.AlignLeft, scene.title)
    painter.drawPixmap(0, head, pixmap)
    painter.setFont(text)
    y = head + pixmap.height() + 14 * unit
    for row in rows:
        for k, (zoom, small, words, top, beside, _high) in enumerate(row):
            x = edge + k * (wide + edge)
            if zoom:
                painter.drawPixmap(QRectF(x, y, wide, wide * zoom.height() / zoom.width()), zoom, QRectF(zoom.rect()))
            x += wide + edge if alone else 0
            if small:
                painter.drawPixmap(QRectF(x, y + top, beside, beside * small.height() / small.width()), small, QRectF(small.rect()))
            left = beside + (8 * unit if small else 0)
            painter.setPen(INK)
            painter.drawText(QRectF(x + left, y + top, wide - left, 10_000), int(Qt.TextWordWrap), words)
        y += max(c[-1] for c in row)
    for t in ends:
        painter.setPen(AMBER if t == pictures.TO_CONFIRM or t.startswith("⚠") else INK)
        painter.drawText(QRectF(edge, y, pixmap.width() - 2 * edge, line), int(Qt.TextWordWrap), t)
        y += line
    painter.end()
    return out


# --------------------------------------------------------------------------- the big window
def _tilted(pitch: float, more: float) -> float:
    """Looked at from higher or lower, but never from straight above or below."""
    return min(max(pitch + more, min(pitch, -70.0)), max(pitch, 85.0)) if more else pitch


class _Frame(QLabel):
    """Shows a picture as big as there is room for it. The mouse turns what is in it."""

    dragged = Signal(float, float)  # so many pixels to the right, down
    dropped = Signal()

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(420, 260)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet(f"background: {theme.c('#D6D8DB')}; border-radius: 8px;")
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("ลากเมาส์ = หมุนดูรอบ")
        self._full = QPixmap()
        self._from: QPointF | None = None
        self._moved = False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._from, self._moved = event.position(), False

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._from is None:
            return
        way = event.position() - self._from
        if not self._moved and way.manhattanLength() < 4:
            return  # a click with a trembling hand
        self._from, self._moved = event.position(), True
        self.setCursor(Qt.ClosedHandCursor)
        self.dragged.emit(way.x(), way.y())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        self._from = None
        self.setCursor(Qt.OpenHandCursor)
        if self._moved:
            self._moved = False
            self.dropped.emit()

    def put(self, pixmap: QPixmap) -> None:
        self._full = pixmap
        self._fit()

    def full(self) -> QPixmap:
        return self._full

    def _fit(self) -> None:
        if not self._full.isNull():
            ratio = self.devicePixelRatioF()
            p = self._full.scaled(self.size() * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.setDevicePixelRatio(ratio)
            self.setPixmap(p)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._fit()
        super().resizeEvent(event)


class _CardView(QFrame):
    """One entry of the list: the place from close by, under it the whole product with the place marked, and the words."""

    opened = Signal(object)  # the words were clicked: the point, the part
    enlarged = Signal(object)  # the picture was clicked

    def __init__(self, card: pictures.Card, number: int):
        super().__init__()
        self.card, self.number = card, number
        self.zoom, self.small, self.where = QPixmap(), QPixmap(), ""
        self.done = card.what == "note"
        self.setObjectName("Zoom")
        self.setStyleSheet(f"#Zoom {{ background: {theme.CARD}; border: 1px solid {theme.c('#D5DBE3')}; border-radius: 8px; }} #Zoom:hover {{ border-color: {theme.c('#1F5FA8')}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.picture = QLabel("กำลังซูมไปที่จุดติดตั้ง…")
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setStyleSheet(f"background: {theme.c('#E4E6E9')}; color: {theme.c('#6B7A90')}; border-radius: 5px;")
        self.picture.setCursor(Qt.PointingHandCursor)
        self.picture.setToolTip("ภาพซูมตำแหน่งติดตั้ง (สีส้ม) – คลิก = ภาพใหญ่")
        self.picture.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.picture.setVisible(not self.done)
        lay.addWidget(self.picture)
        row = QHBoxLayout()
        self.map = QLabel()
        self.map.setAlignment(Qt.AlignTop)
        self.map.setToolTip("ตำแหน่งบนตัวถังทั้งคัน: วงแดง = จุดในภาพซูม · จุดส้ม = จุดอื่นที่เหมือนกัน")
        self.map.hide()
        row.addWidget(self.map)
        self.words = QLabel()
        self.words.setWordWrap(True)
        self.words.setTextFormat(Qt.PlainText)
        self.words.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        if card.words.startswith("⚠"):
            self.words.setStyleSheet(f"color: {theme.c("#C46A00")};")
        row.addWidget(self.words, 1)
        lay.addLayout(row)
        self._write()

    def text(self) -> str:
        return self.words.text()

    def _write(self) -> None:
        self.words.setText(card_words(self.card, self.where))

    def rewrite(self) -> None:
        self._write()
        self._fit()

    def put(self, zoom: QPixmap, small: QPixmap, where: str) -> None:
        self.zoom, self.small, self.where, self.done = zoom, small, where, True
        self.picture.setText("")
        self._write()
        self._fit()

    def fail(self, message: str) -> None:
        self.done = True
        self.picture.setText(message)

    def _fit(self) -> None:
        """The heights follow from the width: of the picture, of the small one, and of the words beside it."""
        width = max(self.width() - 18, 120)
        high = round(width * places.THUMB[1] / places.THUMB[0]) if self.card.what != "note" else 0
        self.picture.setFixedHeight(high)
        ratio, beside = self.devicePixelRatioF(), 0
        for label, pixmap, wide in ((self.picture, self.zoom, width), (self.map, self.small, min(round(0.36 * width), 150))):
            if pixmap.isNull():
                continue
            p = pixmap.scaledToWidth(round(wide * ratio), Qt.SmoothTransformation)
            p.setDevicePixelRatio(ratio)
            label.setPixmap(p)
            if label is self.map:
                beside = round(p.height() / ratio)
                label.setFixedSize(wide, beside)
                label.show()
        words = self.words.heightForWidth(width - (self.map.width() + 6 if beside else 0))
        self.setFixedHeight((high + 6 if high else 0) + max(words, beside) + 18)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != self._wide:
            self._wide = event.size().width()
            self._fit()

    _wide = 0  # the width that the heights were worked out for

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.card.what != "note" and self.rect().contains(event.position().toPoint()):
            on_picture = self.picture.isVisible() and event.position().y() < self.picture.geometry().bottom()
            (self.enlarged if on_picture or self.card.what == "place" else self.opened).emit(self)


class StudioDialog(QDialog):
    """A big picture: of a part with its bolts, of one fastening point, or of what the 3D view shows. Beside it every place
    from close by - where the part goes, each kind of fastening point; a click on the words of a point shows it pulled apart
    and opens the form to change or confirm it, a click on a zoomed picture shows that one big."""

    changed = Signal(str, dict, bool)  # a point's id, what was decided, for all points like it too

    def __init__(self, parent: QWidget | None, model: AssemblyModel, zooms: Zooms | None = None):
        super().__init__(parent)
        self.setWindowTitle("ภาพเสมือนจริง")
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        fit_to_screen(self, 1400, 800)
        self.model = model
        self.scene: pictures.Scene | None = None
        self._make = None  # how the scene on show is made, for another side of it
        self._turn = (0.0, 0.0)  # how far it was turned: round, and up or down
        self._dragging = False
        self._back: list = []  # what was looked at before
        self._kept: dict = {}  # pictures that were taken already: the way back takes no time
        self._zooms, self._sign = zooms or Zooms(None), signature(model)  # … and the zoomed ones, by what they show
        self._point = self._point_shown = ""  # the fastening point that is seen from close by
        self._scene: tuple = (None, None)  # (how, the scene that was built): every side of it is a picture of the same
        self._save_to = ""  # a picture that is saved as soon as its zoomed pictures are made
        self.cards: list[_CardView] = []
        self._scenery: places.Scenery | None = None
        self.room = Darkroom(self, quiet=native.LIB is not None)
        self.room.ready.connect(self._ready)
        self.room.going.connect(lambda done: self.bar.setValue(int(done * 100)))
        self.room.failed.connect(lambda _key, message: self._say(f"ทำภาพไม่สำเร็จ: {message}"))
        self.small_room = Darkroom(self, quiet=True)
        self.small_room.ready.connect(self._zoomed)
        self.small_room.failed.connect(self._not_zoomed)
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("CardTitle")
        self.title.setWordWrap(True)
        left.addWidget(self.title)
        self.frame = _Frame()
        self.frame.dragged.connect(self._dragged)
        self.frame.dropped.connect(self._dropped)
        left.addWidget(self.frame, 1)
        self.bar = QProgressBar()
        stays = self.bar.sizePolicy()
        stays.setRetainSizeWhenHidden(True)  # or the picture would change its size every time
        self.bar.setSizePolicy(stays)
        self.bar.setRange(0, 100)
        self.bar.setFormat("กำลังสร้างภาพ %p%")
        left.addWidget(self.bar)
        row = QHBoxLayout()
        self.back_btn = button("◀ กลับ", tooltip="กลับไปภาพก่อนหน้า")
        self.back_btn.clicked.connect(self.go_back)
        self.left_btn = button("⟲ หมุนซ้าย", tooltip="ถ่ายใหม่จากอีกมุม")
        self.left_btn.clicked.connect(lambda: self.turn(-35))
        self.right_btn = button("หมุนขวา ⟳", tooltip="ถ่ายใหม่จากอีกมุม")
        self.right_btn.clicked.connect(lambda: self.turn(35))
        self.save_btn = button("บันทึกภาพ…", "primary", "ภาพใหญ่ + ภาพซูมทุกจุดพร้อมสเปก เป็นไฟล์ PNG / JPG")
        self.save_btn.clicked.connect(lambda: self.save())
        close = button("ปิด")
        close.clicked.connect(self.close)
        for b in (self.back_btn, self.left_btn, self.right_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.save_btn)
        row.addWidget(close)
        left.addLayout(row)
        lay.addLayout(left, 3)
        side = QVBoxLayout()
        self.head = QLabel("ภาพซูมจุดติดตั้ง – คลิกภาพ = ดูภาพใหญ่ · คลิกข้อความ = แยกชิ้นดูและยืนยันสเปก")
        self.head.setObjectName("Hint")
        self.head.setWordWrap(True)
        side.addWidget(self.head)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # always there: a bar that comes and goes changes the width of the pictures, so their height, so whether it is needed
        self.area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.area.verticalScrollBar().valueChanged.connect(lambda _v: self._zoom_next())
        side.addWidget(self.area, 1)
        self.form = FixForm()
        self.form.decided.connect(self._decided)
        side.addWidget(self.form)
        box = QWidget()
        box.setLayout(side)
        box.setMinimumWidth(330)
        box.setMaximumWidth(480)
        side.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(box, 2)
        self._ask_buttons()

    # ---- what is shown
    def show_part(self, part_id: str, keep: bool = True) -> None:
        part = self.model.part(part_id)
        if part is None:
            return
        self._point = part_id if part.fix else ""
        self._show(lambda: pictures.of_part(self.model, part), keep, part.name)

    def show_view(self, parts: list, yaw: float, pitch: float, title: str, paint: str = "", step: int = 0) -> None:
        """What the 3D view shows; beside it the bolts and the parts of the `step`."""
        self._point = ""
        shown = {p.id for p, _off in parts}

        def scene() -> pictures.Scene:
            s = pictures.of_view(parts, yaw, pitch, title, paint)
            s.cards = pictures.cards_of_step(self.model, step, shown)
            return s

        self._show(scene, False, title)

    def show_place(self, card: pictures.Card) -> None:
        """A zoomed picture of the list, big. The list stays."""
        self._point = self._point_shown
        self._show(lambda: self._places().of_card(card) or pictures.Scene(cards=None), True, card.words.split("\n")[0], place=True)

    def _places(self) -> places.Scenery:
        if self._scenery is None:
            self._scenery = places.Scenery(self.model)
        return self._scenery

    def _show(self, make, keep: bool, title: str, turn: tuple = (0.0, 0.0), place: bool = False) -> None:
        if keep and self._make is not None:
            self._back.append((self._make, self._point_shown, self._turn, self.title.text(), self._place_shown, [v.card for v in self.cards]))
        self._make, self._turn, self._point_shown, self._place_shown = make, turn, self._point, place
        self.title.setText(title)
        if not place:
            self._fill([])
            point = self.model.part(self._point) if self._point else None
            self.form.show_point(self.model, point)
        self._shoot()

    _place_shown = False

    def _shoot(self) -> None:
        make, turn = self._make, self._turn
        kept = self._kept.get((make, turn))
        if kept:
            self._ready((make, turn), *kept)
            return

        self.bar.setValue(0)
        self.bar.show()
        self._ask_buttons()
        self._rough(finish=False)

    def _side(self, make, turn: tuple, lamps: int = 0) -> pictures.Scene:
        """The scene from the side it is turned to; it is built once. Runs in the worker."""
        how, base = self._scene
        if how is not make:
            base = make()
            self._scene = make, base
        return replace(base, yaw=base.yaw + turn[0], pitch=_tilted(base.pitch, turn[1]), lamps=lamps or base.lamps)

    def _rough(self, finish: bool) -> None:
        """A small picture with few lamps: something to look at while it is turned, and while the good one is made."""
        make, turn = self._make, self._turn
        width, height = (round(v * self._size) for v in QUICK)
        self.room.ask((make, turn, QUICK), lambda: self._side(make, turn, 12), width, height, finish)

    _size = 1.0  # the rough picture: so many times QUICK

    def _ready(self, key, scene, shot) -> None:
        if key[0] is not self._make:
            return  # another one was asked for meanwhile
        if key[2:] == (QUICK,):
            if not self._dragging and self.bar.isHidden():
                return  # the good one is there already
            self._size = min(max(round(4 * self._size * (SWIFT / max(self.room.took, 0.001)) ** 0.5) / 4, 1.0), 2.0)
            self.frame.put(picture(scene, shot, min(round(self.frame.width() * self.frame.devicePixelRatioF()), pictures.LARGE[0])))
            if scene.cards is not None and not self._dragging:
                self._fill(scene.cards)
            if not self._dragging and not self.room.busy():  # busy: the good one, or another side, is on its way
                self._good()
            return
        if key[1] != self._turn or self._dragging:
            return
        self._kept[key] = (scene, shot)
        while len(self._kept) > 8:
            self._kept.pop(next(iter(self._kept)))
        self.scene = scene
        self.frame.put(picture(scene, shot))
        self.bar.hide()
        if scene.cards is not None:
            self._fill(scene.cards)
        self._ask_buttons()

    def _good(self) -> None:
        make, turn = self._make, self._turn
        self.room.ask((make, turn), lambda: self._side(make, turn), *pictures.LARGE)

    # ---- turned by the mouse
    def _dragged(self, dx: float, dy: float) -> None:
        if self._make is None:
            return
        self._dragging = True
        base = self._scene[1].pitch if self._scene[0] is self._make else 0.0
        tilt = _tilted(base, self._turn[1] + dy * 0.4) - base  # no farther than it goes, or the way back would be as long
        self._turn = (self._turn[0] - dx * 0.4, tilt)
        self._rough(finish=True)

    def _dropped(self) -> None:
        if not self._dragging:
            return
        self._dragging = False
        kept = self._kept.get((self._make, self._turn))
        if kept:
            self._ready((self._make, self._turn), *kept)
            return
        self.bar.setValue(0)
        self.bar.show()
        self._ask_buttons()
        self._good()

    def _say(self, text: str) -> None:
        self.bar.hide()
        self.frame.setText(text)

    # ---- the zoomed pictures beside it
    def _fill(self, cards: list) -> None:
        if cards and [v.card for v in self.cards] == cards:
            return
        inside = QWidget()
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(8)
        self.cards = []
        for n, card in enumerate(cards):
            view = _CardView(card, n)
            view.opened.connect(self._card_opened)
            view.enlarged.connect(lambda v: self.show_place(v.card))
            self.cards.append(view)
            lay.addWidget(view)
            got = self._zooms.get(Zooms.key(self.model, self._sign, card)) if card.what != "note" else None
            if got:
                view.put(*got)
        if not any(c.what == "point" for c in cards) and cards and not any(c.what == "note" for c in cards):
            lay.addWidget(self._hint("ไม่มีจุดยึดที่อ่านได้จากรูในแบบของชิ้นในภาพนี้"))
        lay.addStretch(1)
        self.area.setWidget(inside)
        self._zoom_next()

    @staticmethod
    def _hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("Hint")
        label.setWordWrap(True)
        return label

    def _zoom_next(self) -> None:
        """Has the next zoomed picture made: of those in sight first, and only those, unless all are wanted for a file."""
        if self.small_room.busy():
            return
        left = [v for v in self.cards if not v.done]
        inside = self.area.widget()
        top = self.area.verticalScrollBar().value()
        window = (top - 60, top + self.area.viewport().height() + 60)
        view = next((v for v in left if inside is not None and v.y() < window[1] and v.y() + v.height() > window[0]), None)
        if view is None and self._save_to and left:
            view = left[0] if left[0].number < MOST_LINES else None
        if view is None:
            if self._save_to:
                self._write_file()
            return
        card = view.card
        self.small_room.ask((view, card), lambda: self._places().of_card(card) or pictures.Scene(cards=None), *places.THUMB)

    def _zoomed(self, key, scene, shot) -> None:
        view, _card = key
        if isValid(view) and view in self.cards:
            got = (picture(scene, shot, bare=True), map_picture(scene.map) if scene.map else QPixmap(), scene.words)
            self._zooms.put(Zooms.key(self.model, self._sign, view.card), *got)
            view.put(*got)
        self._zoom_next()

    def _not_zoomed(self, key, message: str) -> None:
        view, _card = key
        if isValid(view) and view in self.cards:
            view.fail("ทำภาพซูมของจุดนี้ไม่ได้")
        self._zoom_next()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._zoom_next()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._zoom_next()

    def closeEvent(self, event) -> None:  # noqa: N802
        """What the pictures were made of goes at once: some hundred MB, and the parts of this window hold one another."""
        super().closeEvent(event)
        self.room._next = self.small_room._next = None
        self._kept.clear()
        self._back.clear()
        self.cards, self.scene, self._scene, self._scenery, self._make = [], None, (None, None), None, None
        self.model = AssemblyModel("", [])

    def _ask_buttons(self) -> None:
        self.back_btn.setEnabled(bool(self._back))
        self.save_btn.setEnabled(self.scene is not None and not self.bar.isVisible() and not self._save_to)

    # ---- what a person does
    def turn(self, degrees: float) -> None:
        if self._make is not None:
            self._turn = (self._turn[0] + degrees, self._turn[1])
            self._shoot()

    def go_back(self) -> None:
        if self._back:
            make, self._point, turn, title, place, cards = self._back.pop()
            self._show(make, False, title, turn, place)
            if place:
                self._fill(cards)

    def _card_opened(self, view: _CardView) -> None:
        part_id = view.card.ids[0] if view.card.ids else ""
        if part_id and part_id != self._point:
            self.show_part(part_id)

    def _decided(self, part_id: str, values: dict, all_same: bool) -> None:
        self.changed.emit(part_id, values, all_same)
        self._kept.clear()
        self._scene = (None, None)
        self.cards = []  # their words have changed
        self._show(self._make, False, fixings.text_of(self.model.part(part_id).fix) if self.model.part(part_id) else "", self._turn)

    def renamed(self) -> None:
        """The workshop calls some parts by another name now: the words change, the pictures stay."""
        def again(card: pictures.Card) -> pictures.Card:
            part = self.model.part(card.ids[0]) if card.ids and card.what != "note" else None
            return replace(card, call=shop_names.call_of(part)) if part is not None else card

        for view in self.cards:
            view.card = again(view.card)
            view.rewrite()
        for scene in {id(s): s for s in (self.scene, self._scene[1], *(got[0] for got in self._kept.values())) if s is not None}.values():
            scene.cards = [again(c) for c in scene.cards] if scene.cards else scene.cards
        self._back = [(*b[:5], [again(c) for c in b[5]]) for b in self._back]
        part = self.model.part(self._point) if self._point else None
        if part is not None and not self.form.isHidden():
            self.form.call.show_part(part, self.form.names)

    def save(self, path: str = "") -> str:
        """The picture and its list as a file; the zoomed pictures that nobody has looked at yet are made first."""
        if self.scene is None or self.frame.full().isNull() or not self.bar.isHidden():
            return ""
        if not path:
            name = "".join(c if c not in '\\/:*?"<>|' else "-" for c in (self.scene.title or "ภาพเสมือนจริง"))
            path, _ = QFileDialog.getSaveFileName(self, "บันทึกภาพเสมือนจริง", f"{name}.png", "รูปภาพ (*.png *.jpg)")
        if path:
            path = path if Path(path).suffix else path + ".png"
            self._save_to = path
            self.save_btn.setText("กำลังทำภาพซูม…")
            self._ask_buttons()
            self._zoom_next()
        return path

    def _write_file(self) -> None:
        path, self._save_to = self._save_to, ""
        zooms = {v.number: (v.zoom, v.small, v.where) for v in self.cards if not v.zoom.isNull()} if self.scene.cards is not None else {}
        with_list(self.frame.full(), self.scene, zooms).save(path)
        self.save_btn.setText("บันทึกภาพ…")
        self._ask_buttons()


class FixForm(QWidget):
    """The bolt of a fastening point as a person decides it."""

    decided = Signal(str, dict, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 6, 0, 0)
        self.kind, self.size, self.length, self.grade = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        self.kind.addItems(list(fixings.KINDS))
        self.kind.currentTextChanged.connect(self._kind_changed)
        for box, tip in ((self.size, "M8 · Ø12"), (self.length, "มม."), (self.grade, "8.8 · 10.9 · A2-70")):
            box.setEditable(True)
            box.setInsertPolicy(QComboBox.NoInsert)
            box.lineEdit().setPlaceholderText(tip)
        self.length.addItems([str(n) for n in fixings.LENGTHS])
        self.grade.addItems(["8.8", "10.9", "12.9", "A2-70", "A4-70"])
        self.call = NameBox()
        form.addRow("ช่างเรียก", self.call)
        self.names = None  # the dictionary of the workshop
        self.confirmed = QCheckBox("ยืนยันแล้ว – ใช้ขนาดนี้จริง")
        self.all_same = QCheckBox()
        self.all_same.setChecked(True)
        self.save_btn = button("บันทึกจุดยึดนี้", "primary")
        self.save_btn.clicked.connect(self._save)
        self.wrong = QLabel()
        self.wrong.setStyleSheet(f"color: {theme.c('#B4411B')};")
        self.wrong.setWordWrap(True)
        for label, box in (("ชนิด", self.kind), ("ขนาด", self.size), ("ยาว (มม.)", self.length), ("เกรด", self.grade)):
            form.addRow(label, box)
        for box in (self.confirmed, self.all_same, self.wrong, self.save_btn):
            form.addRow(box)
        self._id = ""
        self.hide()

    def show_point(self, model: AssemblyModel, part) -> None:
        self.setVisible(part is not None and bool(part.fix))
        if self.isHidden():
            return
        fix = part.fix
        self._id = part.id
        self.kind.setCurrentText(fix["kind"])
        self._kind_changed(fix["kind"])
        self.size.setCurrentText(fix["size"])
        self.length.setCurrentText(str(fix["length"]))
        self.grade.setCurrentText(fix.get("grade", ""))
        self.call.show_part(part, self.names)
        self.confirmed.setChecked(bool(fix["confirmed"]))
        same = sum(fixings.key_of(p.fix) == fixings.key_of(fix) for p in fixings.fixings(model))
        self.all_same.setText(f"ใช้กับจุดที่เหมือนกันทั้ง {same} จุด")
        self.all_same.setVisible(same > 1)
        self.all_same.setChecked(True)
        self.wrong.hide()

    def _kind_changed(self, kind: str) -> None:
        threaded = kind in ("โบลต์", fixings.SUNK)
        text = self.size.currentText()
        self.size.clear()
        self.size.addItems([m for m in fixings.SIZES if kind != fixings.SUNK or m in fixings.HEADS] if threaded
                           else ["Ø3.2", "Ø4", "Ø4.8", "Ø6.4"] if kind == "รีเวต" else ["Ø8", "Ø10", "Ø12", "Ø16", "Ø20", "Ø25", "Ø30", "Ø45"])
        self.size.setCurrentText(text)
        self.grade.setEnabled(threaded)

    def _save(self) -> None:
        values = {"kind": self.kind.currentText(), "size": self.size.currentText().strip().upper(),
                  "length": self.length.currentText().strip(), "grade": self.grade.currentText().strip() if self.grade.isEnabled() else "",
                  "confirmed": self.confirmed.isChecked()}
        if self.call.changed():
            values["call"] = self.call.text()
        problem = fixings.wrong(values["kind"], values["size"], values["length"])
        self.wrong.setText(problem)
        self.wrong.setVisible(bool(problem))
        if not problem:
            self.decided.emit(self._id, {**values, "length": round(float(values["length"]))}, self.all_same.isVisibleTo(self) and self.all_same.isChecked())
