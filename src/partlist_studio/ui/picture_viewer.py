"""รูปขยาย: the picture of a part as big as the window, to look at closely - wheel, buttons, keys, two fingers or a double click make it
bigger where they point, dragging moves it. A better picture of the same thing can take the place of the first one without the
view moving."""

from __future__ import annotations

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QSizePolicy,
                               QVBoxLayout)

from . import photos
from .widgets import button, fit_to_screen

WIDTH = 1000.0  # every picture is this wide in the scene: a finer one lies exactly over the one before
STEP = 1.25
CLOSER = 3.0  # what a double click does
MOST = 12.0
HINT = "หมุนล้อเมาส์หรือกด + / − เพื่อซูม · ลากเพื่อเลื่อนดู · ดับเบิลคลิกขยายตรงจุดนั้น · Esc ปิด"


class _Item(QGraphicsItem):
    """The picture, WIDTH wide. Made smaller by the painter it would lose every second line or shimmer, so it is there in halves,
    quarters …; when the view stands still it is made once more in exactly the pixels of the screen."""

    def __init__(self):
        super().__init__()
        self.levels: list[QPixmap] = []  # the first is the picture itself
        self.exact: QPixmap | None = None
        self.image = QImage()

    def pixmap(self) -> QPixmap:
        return self.levels[0] if self.levels else QPixmap()

    def set_image(self, image: QImage) -> None:
        self.prepareGeometryChange()
        self.image, self.exact, self.levels = image, None, []
        while not image.isNull():
            self.levels.append(QPixmap.fromImage(image))
            if min(image.width(), image.height()) < 300:
                break
            image = image.scaled(image.width() // 2, image.height() // 2, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt API
        return QRectF(0, 0, WIDTH, self._high())

    def _high(self) -> float:
        return WIDTH * self.image.height() / self.image.width() if self.image.width() else 0

    def paint(self, p, _option, _widget=None):
        if not self.levels:
            return
        scale = p.deviceTransform().m11()
        wide = WIDTH * scale
        if self.exact is not None and abs(self.exact.width() - wide) < 1:
            at = p.deviceTransform().map(QPointF(0, 0))
            p.save()
            p.resetTransform()
            ratio = p.deviceTransform().m11()
            self.exact.setDevicePixelRatio(ratio)
            p.drawPixmap(QPointF(round(at.x()) / ratio, round(at.y()) / ratio), self.exact)
            p.restore()
            return
        best = next((x for x in reversed(self.levels) if x.width() >= wide), self.levels[0])
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(self.boundingRect(), best, QRectF(best.rect()))

    def sharpen(self, wide: int) -> None:
        """In exactly `wide` pixels of the screen."""
        if self.image.isNull() or wide >= self.image.width() or (self.exact is not None and self.exact.width() == wide):
            return
        im = self.image.convertToFormat(QImage.Format_RGB888)
        whole = Image.frombuffer("RGB", (im.width(), im.height()), im.constBits(), "raw", "RGB", im.bytesPerLine(), 1)
        self.exact = QPixmap.fromImage(photos.to_image(whole.resize((wide, max(1, round(wide * im.height() / im.width()))), Image.LANCZOS)))
        self.update()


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
        self.item = _Item()
        self.scene().addItem(self.item)
        self.message = "กำลังเปิดรูป…"
        self.zoom = 1.0
        self._still = QTimer(self)
        self._still.setSingleShot(True)
        self._still.setInterval(120)
        self._still.timeout.connect(lambda: self.item.sharpen(round(WIDTH * self.transform().m11() * self.devicePixelRatioF())))

    def set_picture(self, pix: QPixmap | QImage) -> None:
        """Another picture of the same thing: what is looked at stays where it is."""
        first = self.item.pixmap().isNull()
        old = self.sceneRect()
        self.item.set_image(pix.toImage() if isinstance(pix, QPixmap) else pix)
        if pix.isNull():
            return
        now = self.item.boundingRect()
        self.setSceneRect(now)
        if first or abs(now.height() - old.height()) > 8:
            self.fit()
        self._still.start()
        self.viewport().update()

    def set_file(self, path: str) -> None:
        image = photos.load(path, lambda w, h: (w, h))
        if image is not None:
            self.set_picture(image)
        else:
            self.message = "เปิดไฟล์รูปนี้ไม่ได้"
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
        self._still.start()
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
        self.first_btn = button("ดูรูปเดิม", "", "สลับดูรูปที่ถ่ายมา กับรูปที่ปรับให้คมชัด")
        self.first_btn.setCheckable(True)
        self.first_btn.setAutoDefault(False)
        self.first_btn.hide()
        self.first_btn.toggled.connect(lambda _on: self._show_real())
        self._real = ("", "")
        bar.addWidget(self.first_btn)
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

    def set_real(self, first: str, clear: str) -> None:
        """A real picture: as it was taken, and the clearest there is of it."""
        self._real = (first, clear)
        self.first_btn.setVisible(first != clear)
        self._show_real()

    def _show_real(self) -> None:
        self.view.set_file(self._real[0 if self.first_btn.isChecked() else 1])

    def set_note(self, text: str, busy: str = "") -> None:
        """text: what the picture is; busy: what is still being done to it."""
        self.note.setText("<br>".join(x for x in (" · ".join(y for y in (text, busy) if y), HINT) if x))

    def _zoomed(self, zoom: float) -> None:
        self.much.setText(f"{zoom * 100:.0f}%")
        self.less.setEnabled(zoom > 1.0)
        self.whole.setEnabled(zoom > 1.0)
        self.more.setEnabled(zoom < MOST)
