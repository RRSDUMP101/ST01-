"""The menu on the left: ฝั่งงานผลิต (from the drawing to the laser) and ฝั่งงานสโตร์ (what comes in, lies there and goes out)
are two blocks, each under its own heading, with its own colour down the side.

Everything is painted here, the pictures too: as letters of a font (▦ ◔ ▣ …) they came out tiny on Windows, each from another
font and as wide as it liked, so that no two names began at the same place."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from . import theme

TEXT, HEAD = "#C9D6E6", "#8FA7C4"
KEY, SIDE = Qt.UserRole, Qt.UserRole + 1  # page of an entry; colour of the block it stands in
ICON = 18


def draw_icon(p: QPainter, key: str, box: QRectF, color: QColor, number: str = "") -> None:
    """The picture of a page in a square; `number`: a step of the work, in a ring."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.translate(box.topLeft())
    p.scale(box.width() / 18, box.height() / 18)
    p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)

    def line(*xy):
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in zip(xy[::2], xy[1::2])]))

    if number:
        p.drawEllipse(QRectF(1.5, 1.5, 15, 15))
        font = QFont(p.font())
        font.setPixelSize(10)
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRectF(0, 0, 18, 18), Qt.AlignCenter, number)
    elif key == "dashboard":
        for x in (2, 10):
            for y in (2, 10):
                p.drawRoundedRect(QRectF(x, y, 6, 6), 1.5, 1.5)
    elif key == "today":
        p.drawRoundedRect(QRectF(2, 2, 14, 14), 3, 3)
        line(5.5, 9.3, 8, 11.8, 12.7, 6.4)
    elif key == "board":
        line(2, 2, 2, 16, 16, 16)
        for x, y in ((5.8, 10), (9.8, 5), (13.8, 7.5)):
            line(x, 13, x, y)
    elif key == "models":  # a box
        line(9, 1.8, 15.6, 5.4, 15.6, 12.6, 9, 16.2, 2.4, 12.6, 2.4, 5.4, 9, 1.8)
        line(2.4, 5.4, 9, 9, 15.6, 5.4)
        line(9, 9, 9, 16.2)
    elif key == "express":  # a document
        line(11, 1.8, 3.5, 1.8, 3.5, 16.2, 14.5, 16.2, 14.5, 5.3, 11, 1.8)
        line(6.3, 8, 11.7, 8)
        line(6.3, 11.5, 11.7, 11.5)
    elif key == "sheets":  # a table
        p.drawRoundedRect(QRectF(2, 2.8, 14, 12.4), 2, 2)
        line(2, 7, 16, 7)
        line(2, 11.1, 16, 11.1)
        line(7, 7, 7, 15.2)
    elif key == "mobile":
        p.drawRoundedRect(QRectF(4.8, 1.5, 8.4, 15), 2, 2)
        line(8, 13.7, 10, 13.7)
    elif key == "settings":  # sliders
        for y, x in ((4, 11.5), (9, 6), (14, 12)):
            line(2, y, x - 2, y)
            line(x + 2, y, 16, y)
            p.drawEllipse(QPointF(x, y), 1.9, 1.9)
    p.restore()


class _Entries(QStyledItemDelegate):
    def sizeHint(self, option, index):  # noqa: N802 - Qt API
        menu = self.parent()
        return QSize(100, menu.row_height if index.data(KEY) else menu.HEAD_HEIGHT)

    def paint(self, p, option, index):  # Qt API
        key, side = index.data(KEY), index.data(SIDE)
        words = str(index.data(Qt.DisplayRole))
        r = QRect(option.rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        font = QFont(option.font)
        if not key:
            p.setPen(QPen(QColor("#29405E"), 1))
            p.drawLine(QPointF(r.left() + 12, r.top() + 5.5), QPointF(r.right() - 12, r.top() + 5.5))
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(side or HEAD))
            p.drawText(r.adjusted(16, 6, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, words)
            p.restore()
            return
        chosen, over = bool(option.state & QStyle.State_Selected), bool(option.state & QStyle.State_MouseOver)
        if side:  # the colour of the block goes down its whole side without a gap
            p.fillRect(QRect(r.left() + 8, r.top(), 3, r.height()), QColor(side))
        if chosen or over:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.NAVY if chosen else theme.NAVY_DARK))
            p.drawRoundedRect(QRectF(r).adjusted(15, 1, -10, -1), 8, 8)
        waits = index.data(Qt.ForegroundRole)
        color = QColor("white") if chosen or over else waits.color() if waits is not None else QColor(TEXT)
        glyph, _gap, words = words.partition("   ")
        number = "①②③④⑤⑥".find(glyph) + 1
        draw_icon(p, key, QRectF(r.left() + 24, r.center().y() - ICON / 2 + 0.5, ICON, ICON), color, str(number) if number else "")
        font.setBold(chosen)
        p.setFont(font)
        p.setPen(color)
        p.drawText(r.adjusted(52, 0, -14, 0), Qt.AlignLeft | Qt.AlignVCenter, words)
        p.restore()


class SideMenu(QListWidget):
    """The entries keep their key in Qt.UserRole; a heading has none and cannot be chosen."""

    HEAD_HEIGHT, LOW, HIGH = 27, 24, 33

    def __init__(self, groups, parent=None):
        """groups: [(heading, colour or "", [(key, words)])]"""
        super().__init__(parent)
        self.setObjectName("NavList")
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.row_height = 30
        self.setItemDelegate(_Entries(self))
        for title, side, entries in groups:
            if title:
                head = QListWidgetItem(title)
                head.setFlags(Qt.NoItemFlags)
                head.setData(SIDE, side)
                self.addItem(head)
            for key, words in entries:
                item = QListWidgetItem(words)
                item.setData(KEY, key)
                item.setData(SIDE, side)
                self.addItem(item)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        """All of it fits a 1366 x 768 laptop (less the taskbar) without scrolling, and is easy to hit on a bigger screen."""
        super().resizeEvent(event)
        heads = sum(1 for i in range(self.count()) if not self.item(i).data(KEY))
        room = self.viewport().height() - heads * self.HEAD_HEIGHT
        height = max(self.LOW, min(self.HIGH, room // max(1, self.count() - heads)))
        if height != self.row_height:
            self.row_height = height
            self.scheduleDelayedItemsLayout()
        if self.currentItem() is not None:
            self.scrollToItem(self.currentItem())
