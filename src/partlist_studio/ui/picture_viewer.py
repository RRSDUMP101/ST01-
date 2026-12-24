"""รูปขยาย: the picture of a part as big as the window, to look at closely - wheel, buttons, keys, two fingers or a double click make it
bigger where they point, dragging moves it. A better picture of the same thing can take the place of the first one without the
view moving."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QSizePolicy,
                               QVBoxLayout)

from .widgets import button, fit_to_screen

WIDTH = 1000.0  # every picture is this wide in the scene: a finer one lies exactly over the one before
STEP = 1.25
CLOSER = 3.0  # what a double click does
MOST = 12.0
HINT = "หมุนล้อเมาส์หรือกด + / − เพื่อซูม · ลากเพื่อเลื่อนดู · ดับเบิลคลิกขยายตรงจุดนั้น · Esc ปิด"


class PictureView(QGraphicsView):
    zoomed = Signal(float)  # 1 = the whole picture

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        self.setBackgroundBrush(QColor("#161B22"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setMinimumSize(320, 240)
        self.setAccessibleName("รูปขยายของชิ้นงาน")
        self.viewport().grabGesture(Qt.PinchGesture)
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.SmoothTransformation)
        self.scene().addItem(self.item)
        self.message = "กำลังเปิดรูป…"
        self.zoom = 1.0

    def set_picture(self, pix: QPixmap) -> None:
        """Another picture of the same thing: what is looked at stays where it is."""
        first = self.item.pixmap().isNull()
        old = self.sceneRect()
        self.item.setPixmap(pix)
        if pix.isNull():
            return
        self.item.setScale(WIDTH / pix.width())
        now = QRectF(0, 0, WIDTH, WIDTH * pix.height() / pix.width())
        self.setSceneRect(now)
        if first or abs(now.height() - old.height()) > 1:
            self.fit()
        self.viewport().update()

    def _whole(self) -> float:
        """The scale that shows the whole picture."""
        r = self.sceneRect()
        return min(self.viewport().width() / max(r.width(), 1), self.viewport().height() / max(r.height(), 1))

    def fit(self) -> None:
        self.zoom_to(1.0)

    def zoom_to(self, zoom: float, at: QPoint | None = None) -> None:
        """at: the place of the window that stays where it is, else the middle."""
        if self.item.pixmap().isNull():
            return
        zoom = min(MOST, max(1.0, zoom))
        at = at if at is not None else self.viewport().rect().center()
        there = self.mapToScene(at)
        self.resetTransform()
        scale = self._whole() * zoom
        self.scale(scale, scale)
        self.zoom = zoom
        if zoom <= 1.0:
            self.centerOn(self.sceneRect().center())
        else:
            moved = QPointF(self.mapFromScene(there) - at)
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + round(moved.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + round(moved.y()))
        self.setDragMode(QGraphicsView.ScrollHandDrag if zoom > 1.0 else QGraphicsView.NoDrag)
        self.zoomed.emit(zoom)

    def closer(self) -> None:
        self.zoom_to(self.zoom * STEP)

    def farther(self) -> None:
        self.zoom_to(self.zoom / STEP)

    def wheelEvent(self, event):  # noqa: N802 - Qt API
        turned = event.angleDelta().y() or event.pixelDelta().y()
        if turned:
            self.zoom_to(self.zoom * STEP ** (turned / 120), event.position().toPoint())
        event.accept()

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        self.zoom_to(1.0 if self.zoom > 1.01 else CLOSER, event.position().toPoint())

    def viewportEvent(self, event):  # noqa: N802
        if event.type() == QEvent.Gesture and (pinch := event.gesture(Qt.PinchGesture)) is not None:
            self.zoom_to(self.zoom * pinch.scaleFactor(), self.viewport().mapFromGlobal(pinch.centerPoint().toPoint()))
            event.accept(pinch)
            return True
        if event.type() == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:  # the trackpad of a Mac
            self.zoom_to(self.zoom * (1 + event.value()), event.position().toPoint())
            return True
        return super().viewportEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.zoom_to(self.zoom)

    def drawForeground(self, painter, rect):  # noqa: N802
        if self.item.pixmap().isNull():
            painter.save()
            painter.resetTransform()
            painter.setPen(QColor("#C9D3DF"))
            painter.drawText(self.viewport().rect(), Qt.AlignCenter, self.message)
            painter.restore()


class PictureDialog(QDialog):
    def __init__(self, title: str, note: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"รูปชิ้นงาน – {title}")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 10)
        lay.setSpacing(8)
        bar = QHBoxLayout()
        bar.setContentsMargins(14, 10, 14, 2)
        bar.setSpacing(6)
        self.title = QLabel(title)
        self.title.setObjectName("CardTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setToolTip(title)
        bar.addWidget(self.title, 1)
        self.view = PictureView(self)
        self.less = button("−", "", "ซูมออก (ปุ่ม −)")
        self.much = QLabel()
        self.much.setAlignment(Qt.AlignCenter)
        self.much.setMinimumWidth(66)
        self.more = button("+", "", "ซูมเข้า (ปุ่ม +)")
        self.whole = button("พอดีจอ", "", "ดูทั้งรูป (ปุ่ม 0)")
        self.close_btn = button("ปิด", "primary", "ปิดรูป (Esc)")
        for b, name in ((self.less, "ซูมออก"), (self.more, "ซูมเข้า")):
            b.setAccessibleName(name)
            b.setMinimumWidth(44)
        for w in (self.less, self.much, self.more, self.whole, self.close_btn):
            bar.addWidget(w)
        for b, do in ((self.less, self.view.farther), (self.more, self.view.closer), (self.whole, self.view.fit), (self.close_btn, self.accept)):
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, do=do: do())
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)
        self.note = QLabel()
        self.note.setObjectName("Hint")
        self.note.setWordWrap(True)
        self.note.setContentsMargins(14, 0, 14, 0)
        lay.addWidget(self.note)
        self.set_note(note)
        for keys, do in (("+", self.view.closer), ("=", self.view.closer), ("-", self.view.farther), ("0", self.view.fit)):
            QShortcut(QKeySequence(keys), self, do)
        self.view.zoomed.connect(self._zoomed)
        self._zoomed(1.0)
        self.view.setFocus()
        fit_to_screen(self, 1240, 860)

    def set_note(self, text: str, busy: str = "") -> None:
        """text: what the picture is; busy: what is still being done to it."""
        self.note.setText("<br>".join(x for x in (" · ".join(y for y in (text, busy) if y), HINT) if x))

    def _zoomed(self, zoom: float) -> None:
        self.much.setText(f"{zoom * 100:.0f}%")
        self.less.setEnabled(zoom > 1.0)
        self.whole.setEnabled(zoom > 1.0)
        self.more.setEnabled(zoom < MOST)
