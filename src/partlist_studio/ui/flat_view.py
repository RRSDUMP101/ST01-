"""รูปคลี่ 2D ของชิ้นส่วน: the flat pattern of a sheet-metal part (core.unfold, or the 2D drawing in the library), drawn with its
sizes and bends: small in the card of the part, and big in a window of its own with everything that is known about it."""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core import unfold
from . import theme
from .widgets import button, fit_to_screen, table

K_SETTING = "unfold/k"
STEEL = 7.85e-6  # kg/mm³


def short(flat: unfold.Flat) -> str:
    """'1,120 × 185.1 × 4 มม. · พับ 2 รอย · รู 22'"""
    w, h = flat.size
    holes = len(flat.outline) - 1
    return f"{w:,.1f} × {h:,.1f}" + (f" × {flat.thickness:g}" if flat.thickness else "") + " มม. · " + \
        (f"พับ {len(flat.bends)} รอย" if flat.bends else "แผ่นเรียบ ไม่มีรอยพับ") + (f" · รู {holes}" if holes else "")


def bend_words(b: unfold.Bend) -> str:
    if not b.angle:
        return "รอยพับ"
    return f"{'พับขึ้น' if b.up else 'พับลง'} {b.angle:.0f}°" + (f" R{b.radius:.1f}" if b.radius > 0.05 else " มุมคม")


class FlatView(QWidget):
    """The pattern as big as there is room for it. `small`: in the card - a click opens the big one; else the wheel zooms and
    the mouse moves it."""

    clicked = Signal()

    def __init__(self, small: bool = False, parent=None):
        super().__init__(parent)
        self.small = small
        self.flat: unfold.Flat | None = None
        self.text = ""  # what stands there instead of a pattern
        self.zoom, self.move_by = 1.0, QPointF(0, 0)
        self._grab: QPointF | None = None
        self.labels: list[QRectF] = []  # where the words at the bends stand
        self.setMinimumSize(120, 90)
        self.setCursor(Qt.PointingHandCursor if small else Qt.OpenHandCursor)

    def show_flat(self, flat: unfold.Flat | None, text: str = "") -> None:
        self.flat, self.text = flat, text
        self.zoom, self.move_by = 1.0, QPointF(0, 0)
        self.update()

    # ---- drawing
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        self.draw(painter, QRectF(self.rect()), theme.c, self.zoom, self.move_by)
        painter.end()

    def image(self, width: int = 2400, height: int = 1500) -> QImage:
        """For a file: always on white."""
        image = QImage(width, height, QImage.Format_RGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        self.draw(painter, QRectF(0, 0, width, height), str, 1.0, QPointF(0, 0), width / 900)
        painter.end()
        return image

    def draw(self, painter: QPainter, room: QRectF, colour, zoom: float, move_by: QPointF, unit: float = 1.0) -> None:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(room, QColor(colour("#F9FBFD")))
        font = QFont(theme.app_font())
        ink, muted = QColor(colour("#1E2A3A")), QColor(colour("#6B7A90"))
        if self.flat is None:
            painter.setPen(muted)
            painter.setFont(font)
            painter.drawText(room.adjusted(14, 8, -14, -8), int(Qt.AlignCenter | Qt.TextWordWrap), self.text)
            return
        font.setPointSizeF((8.0 if self.small else 9.5) * unit)
        painter.setFont(font)
        flat = self.flat
        w, h = flat.size
        line = painter.fontMetrics().height()
        edge = QRectF(room.left() + line * 1.9, room.top() + 8 * unit, room.width() - line * 2.6, room.height() - line * (2.9 if self.small else 2.6) - 8 * unit)
        s = min(edge.width() / max(w, 1e-6), edge.height() / max(h, 1e-6)) * zoom
        x0 = edge.center().x() - w * s / 2 + move_by.x()
        y0 = edge.center().y() + h * s / 2 + move_by.y()

        def at(p) -> QPointF:
            return QPointF(x0 + p[0] * s, y0 - p[1] * s)

        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)
        for loop in flat.outline:
            path.moveTo(at(loop[0]))
            for p in loop[1:]:
                path.lineTo(at(p))
            path.closeSubpath()
        painter.setPen(QPen(QColor(colour("#1F4E7A")), (1.3 if self.small else 1.8) * unit))
        painter.setBrush(QColor(colour("#D6E4F5")))
        painter.drawPath(path)
        # ---- the bends, only where there is steel
        painter.save()
        painter.setClipPath(path, Qt.IntersectClip)
        for b in flat.bends:
            pen = QPen(QColor(colour("#2E9D5B" if b.up else "#D64545")), (1.0 if self.small else 1.5) * unit, Qt.DashLine)
            painter.setPen(pen)
            painter.drawLine(at(b.a), at(b.b))
        painter.restore()
        if not self.small:
            self._bend_labels(painter, at, colour, unit, room)
        # ---- how long and how high
        painter.setPen(QPen(muted, 1.0 * unit))
        low, left = at((0, 0)), at((0, 0)).x() - line * 0.75
        y = low.y() + line * 0.55
        self._arrow(painter, QPointF(low.x(), y), QPointF(at((w, 0)).x(), y), unit)
        self._arrow(painter, QPointF(left, low.y()), QPointF(left, at((0, h)).y()), unit)
        painter.setPen(ink)
        painter.drawText(QRectF(low.x() - 200 * unit, y + 1, at((w, 0)).x() - low.x() + 400 * unit, line), int(Qt.AlignHCenter | Qt.AlignTop), f"{w:,.1f}")
        painter.save()
        painter.translate(left - line * 0.62, (low.y() + at((0, h)).y()) / 2)
        painter.rotate(-90)
        painter.drawText(QRectF(-200 * unit, -line / 2, 400 * unit, line), int(Qt.AlignCenter), f"{h:,.1f}")
        painter.restore()
        if self.small:
            strip = QRectF(room.left(), room.bottom() - line * 1.25, room.width(), line * 1.25)
            painter.fillRect(strip, QColor(colour("#EEF2F7")))
            painter.setPen(QColor(colour("#B4610F")) if flat.warn else ink)
            painter.drawText(strip, int(Qt.AlignCenter), painter.fontMetrics().elidedText(short(flat), Qt.ElideRight, int(strip.width() - 8)))

    def _bend_labels(self, painter: QPainter, at, colour, unit: float, room: QRectF) -> None:
        """The angle and the radius at each bend, as far as they do not lie on one another; at the end of a long part
        a label moves in from the edge of the picture."""
        taken = self.labels = []
        metrics = painter.fontMetrics()
        inside = room.adjusted(metrics.height() * 1.9, 3 * unit, -3 * unit, -3 * unit)  # on the left stands how high it is
        for b in sorted(self.flat.bends, key=lambda b: -math.dist(b.a, b.b)):
            text = bend_words(b)
            p, q = at(b.a), at(b.b)
            size = metrics.boundingRect(text).size()
            for share in (0.5, 0.25, 0.75, 0.12, 0.88):
                box = QRectF(p.x() + (q.x() - p.x()) * share - size.width() / 2 - 5 * unit, p.y() + (q.y() - p.y()) * share - size.height() / 2,
                             size.width() + 10 * unit, size.height())
                if not room.contains(box.center()):
                    continue  # zoomed in: this place of the bend is out of sight
                box.moveLeft(max(min(box.left(), inside.right() - box.width()), inside.left()))
                box.moveTop(max(min(box.top(), inside.bottom() - box.height()), inside.top()))
                if not any(box.intersects(o) for o in taken):
                    taken.append(box)
                    ink = QColor(colour("#2E9D5B" if b.up else "#D64545"))
                    painter.setPen(QPen(ink, 0.8 * unit))
                    painter.setBrush(QColor(colour("#F9FBFD")))
                    painter.drawRoundedRect(box, 5 * unit, 5 * unit)
                    painter.drawText(box, int(Qt.AlignCenter), text)
                    break

    @staticmethod
    def _arrow(painter: QPainter, a: QPointF, b: QPointF, unit: float) -> None:
        painter.drawLine(a, b)
        long = math.hypot(b.x() - a.x(), b.y() - a.y())
        if long < 14 * unit:
            return
        dx, dy = (b.x() - a.x()) / long * 6 * unit, (b.y() - a.y()) / long * 6 * unit
        for p, sign in ((a, 1), (b, -1)):
            for turn in (0.45, -0.45):
                painter.drawLine(p, QPointF(p.x() + sign * dx - turn * dy, p.y() + sign * dy + turn * dx))

    # ---- mouse
    def mousePressEvent(self, event) -> None:  # noqa: N802
        event.accept()  # not the start of a drag of the card
        self._grab = event.position()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._grab is not None and not self.small:
            self.move_by += event.position() - self._grab
            self._grab = event.position()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if self.small and event.button() == Qt.LeftButton and self._grab is not None and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        self._grab = None

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if not self.small:
            self.zoom, self.move_by = 1.0, QPointF(0, 0)
            self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self.small:
            super().wheelEvent(event)
            return
        by = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        new = min(max(self.zoom * by, 0.5), 60.0)
        at = event.position() - QPointF(self.rect().center())
        self.move_by = at - (at - self.move_by) * (new / self.zoom)  # what is under the mouse stays there
        self.zoom = new
        self.update()
        event.accept()


class FlatDialog(QDialog):
    """The pattern big, its holes and bends as lists, and as a file. `again(k)`: works it out with another K factor."""

    def __init__(self, parent: QWidget | None, name: str, flat: unfold.Flat, again=None):
        super().__init__(parent)
        self.setWindowTitle(f"รูปคลี่ 2D – {name}")
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        fit_to_screen(self, 1240, 740)
        self.name, self.flat, self._again = name, flat, again
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.view = FlatView()
        left.addWidget(self.view, 1)
        hint = QLabel("ล้อเมาส์ = ซูม · ลาก = เลื่อน · ดับเบิลคลิก = พอดีกรอบ · เส้นประเขียว = พับขึ้น (หาผู้มอง) · เส้นประแดง = พับลง")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        left.addWidget(hint)
        lay.addLayout(left, 1)
        side_box = QWidget()
        side_box.setFixedWidth(330)
        side = QVBoxLayout(side_box)
        side.setContentsMargins(0, 0, 0, 0)
        title = QLabel(name)
        title.setObjectName("CardTitle")
        title.setWordWrap(True)
        side.addWidget(title)
        self.words = QLabel()
        self.words.setWordWrap(True)
        self.words.setTextInteractionFlags(Qt.TextSelectableByMouse)
        side.addWidget(self.words)
        self.bends = table(["รอยพับ", "มุม", "R ใน", "ยาว"], [100, 60, 60, 80])
        self.holes = table(["รู / ช่อง (มม.)", "จำนวน"], [190, 90])
        for t in (self.bends, self.holes):
            side.addWidget(t, 1)
        row = QHBoxLayout()
        self.k_box = QWidget()
        inner = QHBoxLayout(self.k_box)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(QLabel("ค่า K ของเครื่องพับ"))
        self.k = QDoubleSpinBox()
        self.k.setRange(0.25, 0.50)
        self.k.setSingleStep(0.01)
        self.k.setDecimals(2)
        self.k.setKeyboardTracking(False)
        self.k.setValue(flat.k or unfold.K)
        self.k.setToolTip("ตำแหน่งแนวที่ความยาวไม่เปลี่ยนตอนพับ วัดจากผิวด้านในเป็นสัดส่วนของความหนา\nใช้ค่าของเครื่องพับที่โรงงาน – โปรแกรมจำไว้ใช้กับทุกชิ้น")
        self.k.valueChanged.connect(self._k_changed)
        inner.addWidget(self.k)
        self.k_box.setVisible(again is not None and bool(flat.k))
        row.addWidget(self.k_box)
        row.addStretch(1)
        side.addLayout(row)
        row = QHBoxLayout()
        for text, kind, slot, tip in (("บันทึก DXF…", "primary", lambda: self.save("dxf"), "เส้นตัดเลเยอร์ CUT เส้นพับเลเยอร์ BEND หน่วยมิลลิเมตร – ตรวจกับแบบก่อนตัดจริง"),
                                      ("บันทึกภาพ…", "", lambda: self.save("png"), "ภาพรูปคลี่พร้อมขนาด พื้นขาว"), ("ปิด", "", self.close, "")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(lambda _c=False, f=slot: f())
            row.addWidget(b)
        side.addLayout(row)
        lay.addWidget(side_box)
        self._show(flat)

    def _show(self, flat: unfold.Flat) -> None:
        self.flat = flat
        self.view.show_flat(flat)
        w, h = flat.size
        lines = [f"<b>{short(flat)}</b>", f"พื้นที่สุทธิ {flat.area / 1e6:.3f} ตร.ม." + (f" · หนัก {flat.area * flat.thickness * STEEL:.2f} กก. (เหล็ก)" if flat.thickness else ""),
                 f"ระยะตัดรวม {flat.cut / 1000:,.2f} ม.",
                 f"<span style='color:{theme.MUTED}'>ที่มา: {flat.source}" + (f" (K {flat.k:.2f})" if flat.k else "") + "</span>"]
        if flat.warn:
            lines.append(f"<span style='color:{theme.c('#B4610F')}'>⚠ {flat.warn}</span>")
        self.words.setText("<br>".join(lines))
        bends = [[("ขึ้น" if b.up else "ลง") if b.angle else "–", f"{b.angle:.0f}°" if b.angle else "–", f"{b.radius:.1f}" if b.radius > 0.05 else "–", f"{math.dist(b.a, b.b):,.0f}"]
                 for b in flat.bends]
        self._fill(self.bends, bends)
        self._fill(self.holes, [[name, str(n)] for name, n in flat.holes()])

    @staticmethod
    def _fill(t, rows: list[list[str]]) -> None:
        from .widgets import fill

        fill(t, rows)
        t.setVisible(bool(rows))

    def _k_changed(self, k: float) -> None:
        if self._again is not None:
            self._show(self._again(k))

    def save(self, kind: str, path: str = "") -> str:
        if not path:
            name = "".join(c if c not in '\\/:*?"<>|' else "-" for c in f"{self.name} t{self.flat.thickness:g}")
            path, _ = QFileDialog.getSaveFileName(self, "บันทึกรูปคลี่", f"{name}.{kind}", "DXF (*.dxf)" if kind == "dxf" else "รูปภาพ (*.png *.jpg)")
        if path:
            path = path if Path(path).suffix else f"{path}.{kind}"
            if kind == "dxf":
                unfold.to_dxf(self.flat, path, self.name)
            else:
                self.view.image().save(path)
        return path
