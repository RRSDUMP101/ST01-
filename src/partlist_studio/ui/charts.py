"""The two small charts of the store dashboard, painted by hand (no chart library in the program).

    BarList      a few named amounts: horizontal bars of one colour, the number at the tip
    MonthColumns two series side by side per month, with a legend, a quiet grid and a scale of round numbers

Both answer to the mouse and to the keyboard (Tab to the chart, arrows, Enter): `picked` gives the key of the bar. The colours
are checked for colour-blind readers and against the white card; the words are always in the text colours."""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme

BLUE, ORANGE = "#2B6CB0", "#D46F16"
GRID = "#E6EAF0"
HOVER = "#F2F6FB"
CHOSEN = "#E4EDF7"


def bar_path(x: float, y: float, w: float, h: float, r: float = 4, up: bool = False) -> QPainterPath:
    """A bar with a square foot and a round end (to the right, or up)."""
    p = QPainterPath()
    if up:
        r = min(r, h, w / 2)
        p.moveTo(x, y + h)
        p.lineTo(x, y + r)
        p.quadTo(x, y, x + r, y)
        p.lineTo(x + w - r, y)
        p.quadTo(x + w, y, x + w, y + r)
        p.lineTo(x + w, y + h)
    else:
        r = min(r, w, h / 2)
        p.moveTo(x, y)
        p.lineTo(x + w - r, y)
        p.quadTo(x + w, y, x + w, y + r)
        p.lineTo(x + w, y + h - r)
        p.quadTo(x + w, y + h, x + w - r, y + h)
        p.lineTo(x, y + h)
    p.closeSubpath()
    return p


def round_scale(most: float, steps: int = 4) -> list[int]:
    """0 … at least `most` in round numbers: 414 → 0, 200, 400, 600."""
    if most <= 0:
        return [0, 1]
    raw = most / steps
    size = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    step = max(1, next(m * size for m in (1, 2, 5, 10) if m * size >= raw))
    return [int(step * i) for i in range(int(math.ceil(most / step)) + 1)]


class _Chart(QWidget):
    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys: list[str] = []
        self.hover = -1
        self.chosen = ""
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def tip(self, i: int) -> str:
        raise NotImplementedError

    def index_at(self, pos: QPointF) -> int:
        raise NotImplementedError

    def set_chosen(self, key: str) -> None:
        if key != self.chosen:
            self.chosen = key
            self.update()

    def _hover(self, i: int) -> None:
        if i != self.hover:
            self.hover = i
            self.update()

    def event(self, event):  # Qt API
        if event.type() == QEvent.ToolTip:
            i = self.index_at(QPointF(event.pos()))
            if i >= 0:
                QToolTip.showText(event.globalPos(), self.tip(i), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt API
        i = self.index_at(event.position())
        if i != self.hover and i >= 0:
            QToolTip.showText(event.globalPosition().toPoint(), self.tip(i), self)
        self._hover(i)

    def leaveEvent(self, event):  # noqa: N802
        self._hover(-1)

    def mousePressEvent(self, event):  # noqa: N802
        i = self.index_at(event.position())
        if i >= 0 and event.button() == Qt.LeftButton:
            self.picked.emit(self.keys[i])

    def keyPressEvent(self, event):  # noqa: N802
        if not self.keys:
            return super().keyPressEvent(event)
        if self.hover < 0 and event.key() in (Qt.Key_Down, Qt.Key_Right, Qt.Key_Up, Qt.Key_Left) and self.chosen in self.keys:
            self.hover = self.keys.index(self.chosen)  # goes on from the one that is open
        if event.key() in (Qt.Key_Down, Qt.Key_Right):
            self._hover(min(len(self.keys) - 1, self.hover + 1))
        elif event.key() in (Qt.Key_Up, Qt.Key_Left):
            self._hover(max(0, self.hover - 1))
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.hover >= 0:
            self.picked.emit(self.keys[self.hover])
        else:
            return super().keyPressEvent(event)
        if self.hover >= 0:
            self.setAccessibleDescription(self.tip(self.hover).replace("\n", " "))
        return None


class BarList(_Chart):
    ROW, THICK = 28, 15

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[tuple[str, str, int]] = []  # (key, words, amount)
        self.unit = "รายการ"

    def set_rows(self, rows: list[tuple[str, str, int]]) -> None:
        self.rows = rows
        self.keys = [r[0] for r in rows]
        self.hover = -1
        self.setFixedHeight(max(1, len(rows)) * self.ROW)
        self.update()

    def sizeHint(self):  # noqa: N802
        return QSize(360, max(1, len(self.rows)) * self.ROW)

    def tip(self, i: int) -> str:
        _key, words, amount = self.rows[i]
        total = sum(r[2] for r in self.rows)
        return f"{words}\n{amount:,} {self.unit}" + (f" ({amount / total:.0%})" if total else "") + "\nคลิกเพื่อดูรายการ"

    def index_at(self, pos: QPointF) -> int:
        i = int(pos.y() // self.ROW)
        return i if 0 <= i < len(self.rows) else -1

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        fm = QFontMetricsF(self.font())
        left = max((fm.horizontalAdvance(r[1]) for r in self.rows), default=0) + 14
        room = fm.horizontalAdvance("00,000") + 12
        most = max((r[2] for r in self.rows), default=0)
        wide = max(20.0, self.width() - left - room)
        for i, (key, words, amount) in enumerate(self.rows):
            top = i * self.ROW
            if key == self.chosen or i == self.hover:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(CHOSEN if key == self.chosen else HOVER))
                p.drawRoundedRect(QRectF(0, top + 1, self.width(), self.ROW - 2), 6, 6)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(6, top, left - 10, self.ROW), Qt.AlignVCenter | Qt.AlignLeft, words)
            w = wide * amount / most if most else 0
            if amount:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(BLUE))
                p.drawPath(bar_path(left, top + (self.ROW - self.THICK) / 2, max(3.0, w), self.THICK))
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(left + max(3.0 if amount else 0.0, w) + 6, top, room, self.ROW), Qt.AlignVCenter | Qt.AlignLeft,
                       f"{amount:,}")
        p.setPen(QPen(QColor(GRID), 1))
        p.drawLine(QPointF(left - 0.5, 2), QPointF(left - 0.5, self.height() - 2))
        p.end()


class MonthColumns(_Chart):
    LEGEND, FOOT = 24, 22

    def __init__(self, names: tuple[str, str], parent=None):
        super().__init__(parent)
        self.names = names
        self.rows: list[tuple[str, str, str, int, int]] = []  # (key, short name, long name, first, second)
        self.setFixedHeight(168)

    def sizeHint(self):  # noqa: N802
        return QSize(420, 168)

    def set_rows(self, rows: list[tuple[str, str, str, int, int]]) -> None:
        self.rows = rows
        self.keys = [r[0] for r in rows]
        self.hover = -1
        self.update()

    def tip(self, i: int) -> str:
        _key, _short, long, a, b = self.rows[i]
        now = "\n(เดือนนี้ยังไม่จบ)" if i == len(self.rows) - 1 else ""
        return f"{long}\n{self.names[0]} {a:,} รายการ\n{self.names[1]} {b:,} รายการ{now}\nคลิกเพื่อดูรายการ"

    def _axis(self) -> float:
        most = max((max(r[3], r[4]) for r in self.rows), default=0)
        return QFontMetricsF(self.font()).horizontalAdvance(f"{round_scale(most)[-1]:,}") + 10

    def index_at(self, pos: QPointF) -> int:
        if not self.rows or pos.y() < self.LEGEND:
            return -1
        left = self._axis()
        i = int((pos.x() - left) // ((self.width() - left) / len(self.rows)))
        return i if pos.x() >= left and 0 <= i < len(self.rows) else -1

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        fm = QFontMetricsF(self.font())
        x = 2.0
        for name, colour in zip(self.names, (BLUE, ORANGE)):  # the legend: a mark of the colour, the word in ink
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(colour))
            p.drawRoundedRect(QRectF(x, 5, 12, 12), 3, 3)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x + 18, 0, 200, 22), Qt.AlignVCenter | Qt.AlignLeft, name)
            x += 18 + fm.horizontalAdvance(name) + 20
        if not self.rows:
            p.end()
            return
        scale = round_scale(max(max(r[3], r[4]) for r in self.rows))
        left, top, foot = self._axis(), float(self.LEGEND + 8), float(self.height() - self.FOOT)
        slot = (self.width() - left) / len(self.rows)
        for i, (key, *_r) in enumerate(self.rows):
            if key == self.chosen or i == self.hover:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(CHOSEN if key == self.chosen else HOVER))
                p.drawRoundedRect(QRectF(left + i * slot + 1, top - 6, slot - 2, self.height() - top + 6), 6, 6)
        for value in scale:
            y = foot - (foot - top) * value / scale[-1]
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(left, round(y) + 0.5), QPointF(self.width(), round(y) + 0.5))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(0, y - 9, left - 6, 18), Qt.AlignVCenter | Qt.AlignRight, f"{value:,}")
        w = min(12.0, max(3.0, (slot - 8) / 2))
        for i, (_key, short, _long, a, b) in enumerate(self.rows):
            middle = left + (i + 0.5) * slot
            for amount, colour, at in ((a, BLUE, middle - w - 1), (b, ORANGE, middle + 1)):
                if amount:
                    h = max(2.0, (foot - top) * amount / scale[-1])
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(colour))
                    p.drawPath(bar_path(at, foot - h, w, h, up=True))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(middle - slot / 2, foot + 2, slot, self.FOOT - 2), Qt.AlignCenter, short)
        p.end()
