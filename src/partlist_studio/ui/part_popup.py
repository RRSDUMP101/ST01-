"""การ์ดรายละเอียดชิ้นส่วน: แตะชิ้นในภาพ 3 มิติ → หัวข้อ · รูป (โมเดล 3 มิติหมุนได้ / ภาพเสมือนจริง / รูปคลี่ 2D / รูปจริง) · สเปก · ปุ่มดำเนินการ · ปิด."""

from __future__ import annotations

import base64
from dataclasses import replace

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shiboken6 import isValid

from ..core import assembly3d as a3
from ..core import fitting, fixings, pictures, torque_log, unfold
from . import theme
from .assembly_view import Assembly3DView
from .flat_view import FlatView
from .shop_names_dialog import NameBox
from .studio_view import Darkroom, picture
from .torque import TorqueBox
from .widgets import FlowLayout, button, run_async

TAB_3D, TAB_PHOTO, TAB_STUDIO, TAB_FLAT = range(4)
KEPT_SHOTS = 40  # pictures kept for parts that are opened again
PHOTO_SIDE = 900  # px: the longer side of a photo kept in the model
MEDIA_HEIGHT = 190
def _style() -> str:
    return f"""
#PartPopup {{ background: {theme.CARD}; border: 1px solid {theme.c('#8FA3BD')}; border-radius: 12px; }}
#PopupTitle {{ font-size: 15px; font-weight: 700; color: {theme.TITLE_DEEP}; }}
#PopupSub {{ color: {theme.MUTED}; }}
#PopupGrip {{ color: {theme.c('#9FB0C6')}; font-size: 15px; font-weight: 700; padding: 2px 2px 0 0; }}
#PopupKey {{ color: {theme.MUTED}; }}
#PopupMedia {{ background: {theme.c('#EEF2F7')}; border: 1px solid {theme.BORDER}; border-radius: 8px; }}
#PopupWarn {{ color: {theme.c('#B4411B')}; font-weight: 600; }}
#PopupHeld {{ background: {theme.c('#FFF6DE')}; border: 1px solid {theme.c('#F0D9A0')}; border-radius: 6px; padding: 5px 7px; }}
QPushButton#PopupClose {{ border: none; font-size: 18px; color: {theme.MUTED}; padding: 0; }}
QPushButton#PopupClose:hover {{ color: {theme.TITLE_DEEP}; background: {theme.c('#E6EBF2')}; border-radius: 16px; }}
QPushButton#PopupTab {{ padding: 3px 8px; border-radius: 6px; }}
QPushButton#PopupTab:checked {{ background: {theme.NAVY}; color: white; border-color: {theme.NAVY}; }}
"""



def encode_photo(path: str) -> str:
    """A picture file → JPEG no bigger than PHOTO_SIDE, as base64 text for the model file. '' when it cannot be read."""
    image = QImage(path)
    if image.isNull():
        return ""
    if max(image.width(), image.height()) > PHOTO_SIDE:
        image = image.scaled(PHOTO_SIDE, PHOTO_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.convertToFormat(QImage.Format_RGB888).save(buffer, "JPG", 82)
    return base64.b64encode(bytes(data)).decode("ascii")


def decode_photo(text: str) -> QPixmap:
    pixmap = QPixmap()
    if text:
        try:
            pixmap.loadFromData(base64.b64decode(text))
        except ValueError:  # not base64: a model file edited by hand
            return QPixmap()
    return pixmap


class _Picture(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        event.accept()  # not the start of a drag of the card

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        event.accept()


class PartPopup(QFrame):
    """A card over the 3D picture for the part that was tapped. It changes nothing by itself: the page listens."""

    saved = Signal(str, str, str, bool)  # part id, Part No., note, also for every part of the same name
    called = Signal(str, str)  # part id, what the workshop calls it now
    go_step = Signal(int)
    zoom = Signal(str)  # part id
    play = Signal(str)  # part id: show how this part is fitted (it travels to its place)
    attach_photo = Signal(str)  # part id
    remove_photo = Signal(str)
    open_drawing = Signal(str, bool)  # part id, choose another file
    open_torque = Signal(str)  # part id: the window with the torque of all bolts that hold it
    open_flat = Signal(str)  # part id: its flat pattern big
    open_studio = Signal(str)  # part id: the big picture with the list of its bolts
    closed = Signal()

    WIDTH = 380
    MAX_HEIGHT = 780

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("PartPopup")
        self.setStyleSheet(_style())
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.part_id = ""
        self._step = 0
        self._view = parent  # the 3D picture the card belongs to; the card itself floats over the whole window
        self._at = QPoint(0, 0)
        self._pinned: QPoint | None = None  # where the user dragged the card to: it stays there for the next parts
        self._grab: QPoint | None = None  # while it is dragged: the point of the card under the finger
        self.measurer = ""  # who measures, from the page: filled in where the card asks
        self.names = None  # the dictionary of the workshop, from the page
        self._opened = ("", "")  # Part No. and note as the card got them: only what was changed is saved
        # The card may lie over the point that was tapped. For the length of a double click it lets the mouse
        # through, so that the second click still reaches the picture (double click = zoom to the part).
        self._solid = QTimer(self)
        self._solid.setSingleShot(True)
        self._solid.timeout.connect(lambda: self.setAttribute(Qt.WA_TransparentForMouseEvents, False))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)

        # ---- title + close
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title = QLabel()
        self.title.setObjectName("PopupTitle")
        self.title.setWordWrap(True)
        self.subtitle = QLabel()
        self.subtitle.setObjectName("PopupSub")
        self.subtitle.setWordWrap(True)
        self.grip = QLabel("⋮⋮")  # the card is moved by its head (and by any empty part of it)
        self.grip.setObjectName("PopupGrip")
        for handle in (self.grip, self.title, self.subtitle):
            handle.setCursor(Qt.OpenHandCursor)
            handle.setToolTip("ลากเพื่อย้ายการ์ดไปไว้ตรงไหนก็ได้ในหน้าต่าง – การ์ดจะเปิดที่เดิมกับชิ้นถัดไป\n"
                              "ดับเบิลคลิกที่หัวการ์ด = กลับไปเปิดข้างชิ้นที่แตะ")
        head.addWidget(self.grip, 0, Qt.AlignTop)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("PopupClose")
        self.close_btn.setFixedSize(QSize(32, 32))  # big enough for a finger
        self.close_btn.setToolTip("ปิด (Esc)")
        self.close_btn.clicked.connect(self.dismiss)
        head.addWidget(self.close_btn, 0, Qt.AlignTop)
        lay.addLayout(head)

        # ---- media: the part alone in 3D (turns and zooms) / a photo of the real part
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.media_tabs = QButtonGroup(self)
        self.tab_3d = self._tab("โมเดล 3 มิติ", TAB_3D)
        self.tab_photo = self._tab("รูปจริง", TAB_PHOTO)
        self.tab_studio = self._tab("ภาพเสมือนจริง", TAB_STUDIO)
        self.tab_studio.setToolTip("ภาพจำลองจากแบบ CAD พร้อมน็อต โบลต์ สกรู ที่ใช้ยึดชิ้นนี้แต่ละจุด – คลิกที่ภาพ = ภาพใหญ่")
        self.tab_flat = self._tab("รูปคลี่ 2D", TAB_FLAT)
        self.tab_flat.setToolTip("แผ่นเหล็กก่อนพับ: ขนาดคลี่ รู และเส้นพับ – จากแบบ 2 มิติในคลังรูปคลี่ ถ้าไม่มีก็คำนวณจากโมเดล 3 มิติ\nคลิกที่รูป = ภาพใหญ่ และบันทึกเป็น DXF")
        for tab in (self.tab_3d, self.tab_studio, self.tab_flat, self.tab_photo):
            tabs.addWidget(tab)
        tabs.addStretch(1)
        lay.addLayout(tabs)
        self.media = QStackedWidget()
        self.media.setObjectName("PopupMedia")
        self.media.setFixedHeight(MEDIA_HEIGHT)
        self.mini = Assembly3DView()
        self.mini.setMinimumSize(QSize(120, 100))
        self.mini.show_labels = False
        self.mini.setToolTip("ลาก = หมุน · ล้อเมาส์ = ซูม · ดับเบิลคลิก = พอดีกรอบ")
        self.photo = QLabel()
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setWordWrap(True)
        self.studio = _Picture()
        self.studio.setAlignment(Qt.AlignCenter)
        self.studio.setWordWrap(True)
        self.studio.setCursor(Qt.PointingHandCursor)
        self.studio.setToolTip("คลิก = ภาพใหญ่ พร้อมรายการน็อต โบลต์ สกรู แต่ละจุด")
        self.studio.clicked.connect(lambda: self.open_studio.emit(self.part_id))
        self.room = Darkroom(self)
        self.room.ready.connect(self._developed)
        self.room.going.connect(self._developing)
        self.room.failed.connect(lambda key, message: self.studio.setText(f"ทำภาพไม่สำเร็จ: {message}") if key == self._shot_key else None)
        self._shots: dict = {}  # what a picture was made of → the picture
        self._shot_key = None
        self._prefer = TAB_3D  # the tab that was chosen last: the next part opens with it
        self.flat = FlatView(small=True)
        self.flat.setToolTip("คลิก = ภาพใหญ่ พร้อมรายการรู รอยพับ และบันทึกเป็น DXF")
        self.flat.clicked.connect(lambda: self.open_flat.emit(self.part_id) if self.flat.flat else None)
        self.drawn_flat = lambda _part: None  # from the page: the pattern of the 2D drawing, where there is one
        self.k_factor = lambda: unfold.K  # … and that of the press brake of the workshop
        self._flats: dict = {}  # (part, K) → its pattern, or why there is none
        self._flat_key = None
        self._model: a3.AssemblyModel | None = None
        self.media.addWidget(self.mini)
        self.media.addWidget(self.photo)
        self.media.addWidget(self.studio)
        self.media.addWidget(self.flat)
        lay.addWidget(self.media)

        # ---- what the workshop calls it: always in sight, typed over at any time
        called = QHBoxLayout()
        self.call = NameBox()
        called.addWidget(self._key("ช่างเรียก"))
        called.addWidget(self.call, 1)
        lay.addLayout(called)

        # ---- the torque it got: beside the one it should get, for the people who come after the technician
        self.torque = TorqueBox()
        lay.addWidget(self.torque)

        # ---- content: what to do with it, and its data
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 4, 0)
        body.setSpacing(6)
        self.held = QLabel()  # first of all: what holds this part
        self.held.setObjectName("PopupHeld")
        self.held.setWordWrap(True)
        self.held.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.held)
        self.description = QLabel()
        self.description.setWordWrap(True)
        body.addWidget(self.description)
        self.form = QFormLayout()
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setVerticalSpacing(3)
        self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        body.addLayout(self.form)
        edit = QFormLayout()
        edit.setContentsMargins(0, 4, 0, 0)
        self.part_no = QLineEdit()
        self.part_no.setPlaceholderText("เช่น RRS-T-027-L")
        self.note = QLineEdit()
        self.note.setPlaceholderText("สิ่งที่ช่างต้องรู้เกี่ยวกับชิ้นนี้")
        edit.addRow(self._key("Part No."), self.part_no)
        edit.addRow(self._key("หมายเหตุ"), self.note)
        body.addLayout(edit)
        self.all_same = QCheckBox()
        self.all_same.setChecked(True)
        body.addWidget(self.all_same)
        body.addStretch(1)
        self.scroll.setWidget(self.body)
        lay.addWidget(self.scroll, 1)

        # ---- actions
        row_box = QWidget()
        row = FlowLayout(row_box, h_spacing=6)
        self.save_btn = button("บันทึก", "primary", "บันทึกชื่อที่ช่างเรียก Part No. และหมายเหตุของชิ้นนี้")
        self.save_btn.clicked.connect(self._save)
        self.step_btn = button("ไปขั้นประกอบ", tooltip="แสดงขั้นที่ประกอบชิ้นนี้ พร้อมสาธิต")
        self.step_btn.clicked.connect(lambda: self.go_step.emit(self._step))
        self.play_btn = button("▶ เล่นชิ้นนี้", "accent", "ดูชิ้นนี้เลื่อนเข้าตำแหน่งในภาพใหญ่: เส้นประและลูกศร = ทิศที่ชิ้นเข้า · วงกลม = ตำแหน่งติดตั้ง\n"
                                                         "กดอีกครั้ง = เล่นซ้ำ")
        self.play_btn.clicked.connect(self._play)
        self.zoom_btn = button("ซูมที่ชิ้น", tooltip="ซูมภาพใหญ่เข้าที่ชิ้นนี้")
        self.zoom_btn.clicked.connect(lambda: self.zoom.emit(self.part_id))
        self.studio_btn = button("ภาพใหญ่ + น็อต โบลต์…", tooltip="ภาพเสมือนจริงขนาดใหญ่ พร้อมรายการน็อต โบลต์ สกรู แต่ละจุด – "
                                                                  "ดูใกล้ ๆ ทีละจุด แก้สเปก และยืนยันได้")
        self.studio_btn.clicked.connect(lambda: self.open_studio.emit(self.part_id))
        self.photo_btn = button("แนบรูปจริง…", tooltip="รูปถ่ายชิ้นส่วน / วัสดุจริง – เก็บไว้ในไฟล์คู่มือประกอบ (.rrsasm)")
        self.photo_btn.clicked.connect(lambda: self.attach_photo.emit(self.part_id))
        self.remove_btn = button("ลบรูป", tooltip="เอารูปจริงของชิ้นนี้ออก")
        self.remove_btn.clicked.connect(lambda: self.remove_photo.emit(self.part_id))
        self.drawing_btn = button("แบบ 2 มิติ…", tooltip="เปิดไฟล์แบบ 2 มิติของชิ้นนี้ (PDF / รูป ที่ส่งออกจาก ZW3D) – "
                                                       "ครั้งแรกให้เลือกไฟล์ แล้วทุกชิ้นในแบบเดียวกันเปิดไฟล์นี้")
        self.drawing_btn.clicked.connect(lambda: self.open_drawing.emit(self.part_id, False))
        self.redraw_btn = button("เปลี่ยนไฟล์แบบ…", tooltip="เลือกไฟล์แบบ 2 มิติอื่นแทนไฟล์ที่แนบไว้")
        self.redraw_btn.clicked.connect(lambda: self.open_drawing.emit(self.part_id, True))
        self.cancel_btn = button("ยกเลิก", tooltip="ปิดโดยไม่บันทึก")
        self.cancel_btn.clicked.connect(self.dismiss)
        self.tighten_btn = button("แรงขัน…", tooltip="บันทึกแรงขันจริงของน็อต โบลต์ ทุกจุดที่ยึดชิ้นนี้")
        self.tighten_btn.clicked.connect(lambda: self.open_torque.emit(self.part_id))
        for b in (self.save_btn, self.play_btn, self.studio_btn, self.tighten_btn, self.step_btn, self.zoom_btn, self.photo_btn, self.remove_btn,
                  self.drawing_btn, self.redraw_btn, self.cancel_btn):
            row.addWidget(b)
        lay.addWidget(row_box)
        self.hide()

    # ---- parts of the card ----------------------------------------------------
    def _tab(self, text: str, index: int) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("PopupTab")
        b.setCheckable(True)
        b.clicked.connect(lambda: self._choose(index))
        self.media_tabs.addButton(b, index)
        return b

    def _choose(self, index: int) -> None:
        """A tab was tapped."""
        self._prefer = index if index in (TAB_STUDIO, TAB_FLAT) else TAB_3D
        self._open_tab(index)

    def _open_tab(self, index: int) -> None:
        self.media.setCurrentIndex(index)
        if index == TAB_STUDIO:
            self._develop()
        elif index == TAB_FLAT:
            self._unfold()

    # ---- the flat pattern ---------------------------------------------------------
    def _unfold(self) -> None:
        """The flat pattern of the part: that of its 2D drawing, else worked out from its shape in the background."""
        part = self._model.part(self.part_id) if self._model else None
        if part is None:
            return
        drawn = self.drawn_flat(part)
        if drawn is not None:
            self._flat_key = None
            self.flat.show_flat(drawn)
            return
        k = self.k_factor()
        key = self._flat_key = (id(self._model), part.id, len(part.mesh), len(part.detail), k)
        if key in self._flats:
            self._show_flat(key)
            return
        self.flat.show_flat(None, "กำลังคลี่…")

        def work():
            try:
                return unfold.unfold(fitting.Shapes().tri(part.detailed()), k)
            except unfold.NotSheet as why:
                return str(why)

        def done(result) -> None:
            if not isValid(self):
                return
            self._flats[key] = result
            while len(self._flats) > 200:
                self._flats.pop(next(iter(self._flats)))
            self._show_flat(key)

        run_async(work, done, lambda message: isValid(self) and key == self._flat_key and self.flat.show_flat(None, f"คลี่ไม่สำเร็จ: {message}"), quiet=True)

    def show_again(self) -> None:
        """Another K factor: the pattern in the open card follows it."""
        if not self.isHidden() and self.media.currentIndex() == TAB_FLAT:
            self._unfold()

    def _show_flat(self, key) -> None:
        if key != self._flat_key:
            return  # another part is open meanwhile
        got = self._flats[key]
        self.flat.show_flat(None, got) if isinstance(got, str) else self.flat.show_flat(got)

    # ---- the simulated picture ----------------------------------------------------
    def _develop(self) -> None:
        """The simulated picture of the part and its bolts: made in the background the first time it is looked at."""
        model, part = self._model, self._model.part(self.part_id) if self._model else None
        if part is None:
            return
        points = [part] if part.fix else [p for p in fixings.fixings(model) if part.id in p.fix["holds"]]
        key = (id(model), part.id, part.name, part.group, part.color, part.look, model.paint, tuple((p.id, *fixings.key_of(p.fix)) for p in points))
        self._shot_key = key
        if key in self._shots:
            self.studio.setText("")
            self.studio.setPixmap(self._shots[key])
            return
        self.studio.setPixmap(QPixmap())
        self.studio.setText("กำลังสร้างภาพเสมือนจริง…")
        self.room.ask(key, lambda: pictures.of_part(model, part), *pictures.SMALL)

    def _developing(self, done: float) -> None:
        if self._shot_key is not None and self._shot_key not in self._shots:
            self.studio.setText(f"กำลังสร้างภาพเสมือนจริง… {done:.0%}")

    def _developed(self, key, scene, shot) -> None:
        ratio = 2.0  # sharp on any screen
        pixmap = picture(scene, shot, round((self.WIDTH - 32) * ratio), words=False)
        pixmap.setDevicePixelRatio(ratio)
        self._shots[key] = pixmap
        while len(self._shots) > KEPT_SHOTS:
            self._shots.pop(next(iter(self._shots)))
        if key == self._shot_key:
            self.studio.setText("")
            self.studio.setPixmap(pixmap)

    @staticmethod
    def _key(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("PopupKey")
        return label

    # ---- show -------------------------------------------------------------------
    def show_part(self, model: a3.AssemblyModel, part: a3.Part3D, job=None, at: QPoint | None = None,
                  media: int | None = None, keep_edits: bool = False) -> None:
        """Fill the card for `part` and put it beside the point `at` of the picture (kept inside the picture).
        With `keep_edits` (the same part shown again, e.g. after its photo changed) what was typed stays."""
        typed = (self.part_no.text(), self.note.text(), self.all_same.isChecked(), self.call.text()) if keep_edits else None
        info = a3.part_details(model, part, job)
        self.part_id, self._step = part.id, info["step"]
        self.title.setText(info["title"])
        self.subtitle.setText(info["subtitle"])
        self.held.setText("น็อต โบลต์ สกรู ของชิ้นนี้\n" + info["fixings"] if info["fixings"] else "")
        self.held.setVisible(bool(info["fixings"]))
        self.description.setText(info["description"])
        self.description.setVisible(bool(info["description"]))
        while self.form.rowCount():
            self.form.removeRow(0)
        for key, value in info["rows"]:
            text = QLabel(value)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if key in ("คำเตือน", "ข้อสังเกต"):
                text.setObjectName("PopupWarn")
            self.form.addRow(self._key(key), text)
        self._opened = (part.part_no, part.note)
        self.call.show_part(part, self.names)
        self.part_no.setText(part.part_no)
        self.note.setText(part.note)
        self.all_same.setText(f"ใช้ที่แก้กับชิ้นชื่อเดียวกันทั้ง {info['count']} ชิ้น")
        self.all_same.setToolTip("ช่องที่แก้ในการ์ดนี้ถูกบันทึกให้ทุกชิ้นที่ชื่อและขนาดเดียวกัน – ช่องที่ไม่ได้แก้ของชิ้นอื่นคงเดิม")
        self.all_same.setVisible(info["count"] > 1)
        self.all_same.setChecked(True)
        if typed:
            self.part_no.setText(typed[0])
            self.note.setText(typed[1])
            self.all_same.setChecked(typed[2])
            self.call.setCurrentText(typed[3])
        self.torque.show_part(model, part, job, self.measurer, keep_edits)
        held = [p for p in fixings.fixings(model) if part.id in p.fix["holds"] and torque_log.has_own(p)] if job is not None and not part.fix else []
        self.tighten_btn.setText(f"แรงขัน {len(held)} จุด…")
        self.tighten_btn.setVisible(bool(held))
        self.step_btn.setText(f"ไปขั้นที่ {self._step}" if self._step else "ไปขั้นประกอบ")
        self.step_btn.setEnabled(bool(self._step))
        self.play_btn.setText("▶ เล่นชิ้นนี้")
        self.play_btn.setEnabled(bool(self._step))  # a part of the vehicle is not fitted
        self.drawing_btn.setVisible(bool(info.get("drawing")))
        self.drawing_btn.setText("เปิดแบบ 2 มิติ" if info.get("drawing_file") else "แนบแบบ 2 มิติ (PDF)…")
        self.redraw_btn.setVisible(bool(info.get("drawing_file")))

        alone = replace(part.detailed(), explode=[0.0, 0.0, 0.0], step=0)  # its real shape, not the box that saves faces
        self.mini.set_model(a3.AssemblyModel(part.name, [alone], source="file"))
        self.mini.set_step(None, animate=False)
        pixmap = decode_photo(info["photo"])
        if pixmap.isNull():
            self.photo.setPixmap(QPixmap())
            self.photo.setText("ยังไม่มีรูปจริงของชิ้นนี้\nกด “แนบรูปจริง…” เพื่อใส่รูปถ่ายชิ้นส่วนหรือวัสดุ\n"
                               "ระหว่างนี้ดูแท็บ “ภาพเสมือนจริง” ได้")
        else:
            self.photo.setText("")
            self.photo.setPixmap(pixmap.scaled(self.WIDTH - 40, MEDIA_HEIGHT - 8, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.remove_btn.setVisible(not pixmap.isNull())
        self.photo_btn.setText("เปลี่ยนรูปจริง…" if not pixmap.isNull() else "แนบรูปจริง…")
        self._model = model
        self._shot_key = self._flat_key = None
        # a real photo first when there is one; else the tab that was looked at last
        index = media if media is not None else TAB_PHOTO if not pixmap.isNull() else self._prefer
        self.tab_flat.setVisible(not part.fix)  # a bolt is not folded
        if part.fix and index == TAB_FLAT:
            index = TAB_3D
        self.studio_btn.setText("แก้ / ยืนยันสเปก…" if part.fix else "ภาพใหญ่ + น็อต โบลต์…")
        self.media_tabs.button(index).setChecked(True)
        self._open_tab(index)
        if at is not None:
            self._at = QPoint(at)
        self.place()
        if self.isHidden():  # newly opened by a tap: see _solid
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self._solid.start(QApplication.doubleClickInterval())
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)  # Esc closes the card; other keys still go on to the picture
        self.mini.fit(None, 0.78)

    def _host(self) -> QWidget:
        """The card floats over the whole window of the program, not only over the picture: it can be dragged out
        of the way of the part, over the tables. (A picture that is its own window keeps the card.)"""
        host = self._view.window()
        if host is self._view or host is None:
            return self._view
        if self.parentWidget() is not host:
            hidden = self.isHidden()
            self.setParent(host)  # this hides the card
            if not hidden:
                self.show()
        return host

    def _in_host(self, point: QPoint) -> QPoint:
        host = self.parentWidget()
        return point if host is self._view else self._view.mapTo(host, point)

    def place(self) -> None:
        """Where the user dragged it to; else beside the tapped point, on the side that has room, inside the part
        of the picture that is on the screen (the page may be scrolled) - where there is no room beside the point,
        at the edge farther from it."""
        host = self._host()
        box = self._view.visibleRegion().boundingRect()
        if box.width() < 200 or box.height() < 200:  # not shown yet
            box = self._view.rect()
        box.moveTopLeft(self._in_host(box.topLeft()))
        at = self._in_host(self._at)
        room = host.rect() if self._pinned is not None else box
        width = min(self.WIDTH, room.width() - 16)
        self.setFixedWidth(width)
        self.body.adjustSize()
        rest = sum(w.sizeHint().height() for w in (self.title, self.subtitle, self.tab_3d)) + 150 + self.call.sizeHint().height()
        if self.torque.isVisibleTo(self):
            rest += max(self.torque.sizeHint().height(), self.torque.heightForWidth(width - 28)) + 8
        # on a low screen the picture is lower than the card wants to be: the card may go over what is above and below it
        tall = host.rect().adjusted(0, 4, 0, -4) if room.height() < self.MAX_HEIGHT else room
        most = tall.height() - 16
        # the picture gives its room to the fields when there is not enough for both
        media = max(96, min(MEDIA_HEIGHT, most - rest - 120))
        self.media.setFixedHeight(media)
        height = max(260, min(rest + media + self.body.sizeHint().height(), most, self.MAX_HEIGHT))
        self.resize(width, height)
        if self._pinned is not None:
            self.move(self._kept_inside(self._pinned))
            return
        x = at.x() + 22
        if x + width > box.right() - 8:
            x = at.x() - 22 - width
        if x < box.left() + 8:
            x = box.left() + 8 if at.x() > box.center().x() else box.right() - width - 8
        y = min(max(box.top() + 8, at.y() - 70), max(tall.top() + 8, box.bottom() - height - 8)) if height + 16 <= box.height() \
            else max(tall.top() + 8, min(box.top() + 8, tall.bottom() - height - 8))
        self.move(x, y)

    def _kept_inside(self, pos: QPoint) -> QPoint:
        """A place for the card's corner at which its head, and so its close button, stays in the window."""
        host = self.parentWidget().rect()
        x = min(max(pos.x(), host.left() - self.width() + 120), host.right() - 120)
        y = min(max(pos.y(), host.top()), host.bottom() - 48)
        return QPoint(x, y)

    def move_card(self, pos: QPoint) -> None:
        """Put the card there (its top left corner, in the window) and keep it there for the next parts."""
        self._pinned = self._kept_inside(pos)
        self.move(self._pinned)

    def unpin(self) -> None:
        """Back to opening beside the part that is tapped."""
        self._pinned = None
        if not self.isHidden():
            self.place()

    def is_pinned(self) -> bool:
        return self._pinned is not None

    def has_photo(self) -> bool:
        return self.remove_btn.isVisibleTo(self)

    # ---- actions ------------------------------------------------------------------
    def _play(self) -> None:
        self.play.emit(self.part_id)
        self.play_btn.setText("↻ เล่นซ้ำ")

    def changed(self) -> tuple[bool, bool]:
        """Was the Part No. / the note changed in the card?"""
        return self.part_no.text().strip() != self._opened[0].strip(), self.note.text().strip() != self._opened[1].strip()

    def _save(self) -> None:
        if self.torque.unsaved() and not self.torque.save():
            return  # what was typed is no torque: the card stays open and says so
        if self.call.changed():
            self.called.emit(self.part_id, self.call.text())
        self.saved.emit(self.part_id, self.part_no.text().strip(), self.note.text().strip(),
                        self.all_same.isVisibleTo(self) and self.all_same.isChecked())
        self.put_away()

    def put_away(self) -> None:
        """Hide the card; the keys go to the picture again."""
        had_focus = self.hasFocus() or self.isAncestorOf(QApplication.focusWidget() or self.parentWidget())
        self._solid.stop()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.hide()
        if had_focus:
            self._view.setFocus(Qt.OtherFocusReason)

    def dismiss(self) -> None:
        if not self.isHidden():
            self.put_away()
            self.closed.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.dismiss()
        else:
            QApplication.sendEvent(self._view, event)  # + − F … still work on the picture

    # A press on the card is not a press on what lies under it. A drag by the head of the card, or by any part of
    # it that is not a field, a button or the small 3D picture, moves the card.
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._grab = self.parentWidget().mapFromGlobal(event.globalPosition().toPoint()) - self.pos()
            self.setCursor(Qt.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._grab is not None and event.buttons() & Qt.LeftButton:
            self.move_card(self.parentWidget().mapFromGlobal(event.globalPosition().toPoint()) - self._grab)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._grab = None
        self.unsetCursor()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.position().y() < self.media.y():  # on the head: forget the place it was dragged to
            self.unpin()
        event.accept()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.accept()
