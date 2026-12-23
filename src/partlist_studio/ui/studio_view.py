"""ภาพเสมือนจริง: the pictures of `core.pictures` with their numbers and names, the big window for them, and the form in
which a person changes or confirms the bolt of a fastening point."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from ..core import fixings, pictures
from ..core.assembly3d import AssemblyModel
from . import theme
from .widgets import button, run_async

FAMILY = "Tahoma"
INK, BLUE, AMBER = QColor("#1E2A3A"), QColor("#1F5FA8"), QColor("#C46A00")


MOST_LINES = 24  # more than so many lines under a saved picture nobody reads


class Darkroom(QObject):
    """Has one picture made at a time in a worker thread; what was asked for meanwhile waits, and only the last of it is
    made (someone who taps through the parts wants the one that is open now)."""

    ready = Signal(object, object, object)  # what it was asked for as, the scene, the shot
    going = Signal(float)
    failed = Signal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        self._next: tuple | None = None

    def busy(self) -> bool:
        return self._busy

    def ask(self, key, make, width: int, height: int) -> None:
        """`make()` gives the scene (it runs in the worker too)."""
        if self._busy:
            self._next = (key, make, width, height)
            return
        self._busy = True

        def tell(done: float) -> None:
            if isValid(self):
                self.going.emit(done)

        def work():
            scene = make()
            return scene, pictures.take(scene, width, height, tell)

        def over() -> bool:
            if not isValid(self):
                return False
            self._busy = False
            waiting, self._next = self._next, None
            if waiting:
                self.ask(*waiting)
            return True

        def done(result) -> None:
            if over():
                self.ready.emit(key, *result)

        def failed(message: str) -> None:
            if over():
                self.failed.emit(key, message)

        run_async(work, done, failed)


# --------------------------------------------------------------------------- the picture with its words
def picture(scene: pictures.Scene, shot, width: int = 0, words: bool = True) -> QPixmap:
    """The shot with the number or the name of each thing in it, `width` pixels wide (0: as it was taken)."""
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
    spots = [(m, QPointF(*(v * f for v in shot.at(m.at))), QPointF(*(v * f for v in shot.at(m.hole))) if m.hole else None) for m in scene.marks]
    line = QPen(QColor(31, 95, 168, 190), max(1.3 * unit, 1.0), Qt.DashLine)
    for _m, at, hole in spots:
        if hole is not None:
            painter.setPen(line)
            painter.drawLine(at, hole)
    if all(m.text.isdigit() for m, _a, _h in spots):
        _numbers(painter, spots, unit)
    elif words:
        _names(painter, spots, unit, pixmap.size())
    small = QFont(FAMILY)
    small.setPixelSize(max(round(15 * unit), 9))
    painter.setFont(small)
    painter.setPen(QColor("#5B6675"))
    box = QRectF(pixmap.rect()).adjusted(12 * unit, 8 * unit, -12 * unit, -8 * unit)
    painter.drawText(box, Qt.AlignLeft | Qt.AlignBottom, pictures.NOTE)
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


def with_list(pixmap: QPixmap, scene: pictures.Scene) -> QPixmap:
    """The picture as it is saved: its title over it and the list of its fastening points under it."""
    if not scene.lines and not scene.title:
        return pixmap
    unit = pixmap.width() / 1000
    title, text = QFont(FAMILY), QFont(FAMILY)
    title.setPixelSize(round(26 * unit))
    title.setBold(True)
    text.setPixelSize(round(17 * unit))
    width = pixmap.width() - 40 * unit
    lines = [(f"{no}   " if no else "") + words.replace("\n", "\n      " if no else "\n") for no, words, _id in scene.lines[:MOST_LINES]]
    if len(scene.lines) > MOST_LINES:
        lines.append(f"… อีก {len(scene.lines) - MOST_LINES} รายการ – ดูในตารางน็อต โบลต์ (Excel)")
    if scene.waiting:
        lines.append(pictures.TO_CONFIRM)
    metrics = QFontMetricsF(text)
    rects = [metrics.boundingRect(QRectF(0, 0, width, 10_000), int(Qt.TextWordWrap), t) for t in lines]
    head = round(52 * unit)
    out = QPixmap(pixmap.width(), int(head + pixmap.height() + sum(r.height() + 8 * unit for r in rects) + 20 * unit))
    out.fill(Qt.white)
    painter = QPainter(out)
    painter.setFont(title)
    painter.setPen(QColor(theme.NAVY_DEEP))
    painter.drawText(QRectF(20 * unit, 0, width, head), Qt.AlignVCenter | Qt.AlignLeft, scene.title)
    painter.drawPixmap(0, head, pixmap)
    painter.setFont(text)
    y = head + pixmap.height() + 12 * unit
    for t, r in zip(lines, rects):
        painter.setPen(AMBER if t.startswith("⚠") or t == pictures.TO_CONFIRM else INK)
        painter.drawText(QRectF(20 * unit, y, width, r.height() + 2), int(Qt.TextWordWrap), t)
        y += r.height() + 8 * unit
    painter.end()
    return out


# --------------------------------------------------------------------------- the big window
class _Frame(QLabel):
    """Shows a picture as big as there is room for it."""

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(420, 260)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background: #D6D8DB; border-radius: 8px;")
        self._full = QPixmap()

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


class StudioDialog(QDialog):
    """A big picture: of a part with its bolts, of one fastening point, or of what the 3D view shows. The list beside it
    names every fastening point; a click on one shows it from close by and opens the form to change or confirm it."""

    changed = Signal(str, dict, bool)  # a point's id, what was decided, for all points like it too

    def __init__(self, parent: QWidget | None, model: AssemblyModel):
        super().__init__(parent)
        self.setWindowTitle("ภาพเสมือนจริง")
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(1240, 720)
        self.model = model
        self.scene: pictures.Scene | None = None
        self._make = None  # how the scene on show is made, for another side of it
        self._turn = 0.0
        self._back: list = []  # what was looked at before
        self._point = self._point_shown = ""  # the fastening point that is seen from close by
        self.room = Darkroom(self)
        self.room.ready.connect(self._ready)
        self.room.going.connect(lambda done: self.bar.setValue(int(done * 100)))
        self.room.failed.connect(lambda _key, message: self._say(f"ทำภาพไม่สำเร็จ: {message}"))
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("CardTitle")
        self.title.setWordWrap(True)
        left.addWidget(self.title)
        self.frame = _Frame()
        left.addWidget(self.frame, 1)
        self.bar = QProgressBar()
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
        self.save_btn = button("บันทึกภาพ…", "primary", "ภาพพร้อมรายการจุดยึด เป็นไฟล์ PNG / JPG")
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
        self.head = QLabel("น็อต โบลต์ สกรู ในภาพ – คลิกเพื่อดูใกล้ ๆ และยืนยัน")
        self.head.setObjectName("Hint")
        self.head.setWordWrap(True)
        side.addWidget(self.head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setSpacing(3)
        self.list.itemClicked.connect(self._line_clicked)
        side.addWidget(self.list, 1)
        self.form = FixForm()
        self.form.decided.connect(self._decided)
        side.addWidget(self.form)
        box = QWidget()
        box.setLayout(side)
        box.setMinimumWidth(320)
        box.setMaximumWidth(400)
        side.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(box, 1)
        self._ask_buttons()

    # ---- what is shown
    def show_part(self, part_id: str, keep: bool = True) -> None:
        part = self.model.part(part_id)
        if part is None:
            return
        self._point = part_id if part.fix else ""
        self._show(lambda: pictures.of_part(self.model, part), keep, part.name)

    def show_view(self, parts: list, yaw: float, pitch: float, title: str, paint: str = "", step: int = 0) -> None:
        """What the 3D view shows; beside it the bolts of the `step`."""
        self._point = ""
        shown = {p.id for p, _off in parts}

        def scene() -> pictures.Scene:
            s = pictures.of_view(parts, yaw, pitch, title, paint)
            s.lines = pictures.lines_of_step(self.model, step, shown)
            return s

        self._show(scene, False, title)

    def _show(self, make, keep: bool, title: str, turn: float = 0.0) -> None:
        if keep and self._make is not None:
            self._back.append((self._make, self._point_shown, self._turn, self.title.text()))
        self._make, self._turn, self._point_shown = make, turn, self._point
        self.title.setText(title)
        self._fill([])
        point = self.model.part(self._point) if self._point else None
        self.form.show_point(self.model, point)
        self._shoot()

    def _shoot(self) -> None:
        make, turn = self._make, self._turn

        def scene():
            s = make()
            s.yaw += turn
            return s

        self.bar.setValue(0)
        self.bar.show()
        self._ask_buttons()
        self.room.ask((make, turn), scene, *pictures.LARGE)

    def _ready(self, key, scene, shot) -> None:
        if key != (self._make, self._turn):
            return  # another one was asked for meanwhile
        self.scene = scene
        self.frame.put(picture(scene, shot))
        self._fill(scene.lines)
        self.bar.hide()
        self._ask_buttons()

    def _say(self, text: str) -> None:
        self.bar.hide()
        self.frame.setText(text)

    def _fill(self, lines: list) -> None:
        self.list.clear()
        for no, words, part_id in lines:
            item = QListWidgetItem((f"{no}.  " if no else "") + words)
            item.setData(Qt.UserRole, part_id or "")
            if words.startswith("⚠"):
                item.setForeground(AMBER)
            self.list.addItem(item)
        if not lines and self.scene is not None and not self.bar.isVisible():
            self.list.addItem("ไม่มีจุดยึดที่อ่านได้จากรูในแบบของชิ้นในภาพนี้")

    def _ask_buttons(self) -> None:
        self.back_btn.setEnabled(bool(self._back))
        self.save_btn.setEnabled(not self.frame.full().isNull())

    # ---- what a person does
    def turn(self, degrees: float) -> None:
        if self._make is not None:
            self._turn += degrees
            self._shoot()

    def go_back(self) -> None:
        if self._back:
            make, self._point, turn, title = self._back.pop()
            self._show(make, False, title, turn)

    def _line_clicked(self, item: QListWidgetItem) -> None:
        part_id = item.data(Qt.UserRole)
        if part_id and part_id != self._point:
            self.show_part(part_id)

    def _decided(self, part_id: str, values: dict, all_same: bool) -> None:
        self.changed.emit(part_id, values, all_same)
        self._show(self._make, False, fixings.text_of(self.model.part(part_id).fix) if self.model.part(part_id) else "", self._turn)

    def save(self, path: str = "") -> str:
        if self.scene is None or self.frame.full().isNull():
            return ""
        if not path:
            name = "".join(c if c not in '\\/:*?"<>|' else "-" for c in (self.scene.title or "ภาพเสมือนจริง"))
            path, _ = QFileDialog.getSaveFileName(self, "บันทึกภาพเสมือนจริง", f"{name}.png", "รูปภาพ (*.png *.jpg)")
        if path:
            path = path if Path(path).suffix else path + ".png"
            with_list(self.frame.full(), self.scene).save(path)
        return path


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
        self.confirmed = QCheckBox("ยืนยันแล้ว – ใช้ขนาดนี้จริง")
        self.all_same = QCheckBox()
        self.all_same.setChecked(True)
        self.save_btn = button("บันทึกจุดยึดนี้", "primary")
        self.save_btn.clicked.connect(self._save)
        self.wrong = QLabel()
        self.wrong.setStyleSheet("color: #B4411B;")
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
        problem = fixings.wrong(values["kind"], values["size"], values["length"])
        self.wrong.setText(problem)
        self.wrong.setVisible(bool(problem))
        if not problem:
            self.decided.emit(self._id, {**values, "length": round(float(values["length"]))}, self.all_same.isVisibleTo(self) and self.all_same.isChecked())
