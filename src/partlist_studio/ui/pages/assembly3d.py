"""แท็บ ประกอบ 3D: ชิ้นส่วนแยกกลุ่ม · ภาพ 3 มิติหมุน/ซูมได้ · ขั้นตอนประกอบทีละขั้นพร้อมสาธิต (ชิ้นส่วนเลื่อนเข้าตำแหน่ง)."""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path
from struct import error as struct_error

from PySide6.QtCore import QEventLoop, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QProgressDialog, QScrollArea, QSizePolicy, QSpinBox,
                               QPlainTextEdit, QSlider, QSplitter, QStyle, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import assembly3d as a3
from ...core import cad_import, catalogue, fitting, fixings, intake, sequences, shop_names, torque_log, unfold
from ...core import install_manual as im
from ...core.library import Library, ReadBefore, Whose, owner_of
from ...core import z3_model
from ..assembly_view import Assembly3DView, prepare
from ..flat_view import K_SETTING, FlatDialog
from ..manual_pdf import Manual, Photographer, write_manual
from ..part_popup import PartPopup, encode_photo
from ..state import AppState
from ..products_dialog import KEEP, NEW, ProductDialog, WhoseDialog
from ..shop_names_dialog import TIP, ShopNamesDialog
from ..studio_view import StudioDialog
from .. import theme
from ..torque import TorqueDialog
from ..widgets import FlowLayout, button, fill, run_async, table, waiting
from ..zooms import Zooms

PART_HEADERS = ["แสดง", "ชิ้นส่วน", "ชิ้นส่วนที่ช่างเรียก", "กลุ่ม", "ขั้น", "ขนาด", "Part No."]
C_SHOW, C_NAME, C_CALL, C_GROUP, C_STEP, C_SIZE, C_PN = range(7)
BOM_HEADERS = ["#", "ชิ้นส่วน", "ช่างเรียก", "จำนวน", "ขนาด", "Part No."]
FEW_PARTS = 5  # a bracket or a hinge by itself is looked at, not a product
MESH_AT_ONCE = 3_000_000  # bytes of triangles that are read while the user waits: less than a second
WORTH_KEEPING = 4.0  # s: a file that took longer to read is kept for the next time
ALL_GROUPS = "ทุกกลุ่ม"
BODY_PAINTS = (("ขาว", ""), ("ดำ", "#2B2D31"), ("เทา", "#7C8289"), ("เงิน", "#C3C7CC"), ("แดง", "#A81C22"), ("น้ำเงิน", "#1E3F7A"))
JOB_KEYS = ("product", "cab", "body_length", "body_width", "body_height", "cab_gap", "bolt_size", "bolt_grade",
            "rigid_subframe", "lamp_low", "lamp_high", "lamp_from_edge")


KEEP_EVERY = 4000  # ms between two looks at whether something of the standard model has changed


class _CadProgress(QObject):
    """Carries how far the CAD reader is from its worker thread to the window."""

    changed = Signal(str, float)  # stage, 0 … 1


class _TextRoom(QScrollArea):
    """A wrapped text that is as tall as its lines while there is room, and scrolls by itself when there is not: a step
    with many notes used to push the step buttons below the edge of the screen."""

    def __init__(self, label: QLabel):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.setWidget(label)
        self.viewport().setAutoFillBackground(False)
        label.setAutoFillBackground(False)

    def sizeHint(self) -> QSize:
        """For the width beside a scroll bar, whether there is one now or not: when its coming and going changed the height
        that is asked for, the height changed whether it came, and with some fonts that never ended (the program hung)."""
        label = self.widget()
        bar = self.style().pixelMetric(QStyle.PM_ScrollBarExtent) + 2
        return QSize(200, label.heightForWidth(max(self.width() - bar, 160)) if label.text() else 0)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, min(self.sizeHint().height(), 42))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.width() != self._wide:
            self._wide = self.width()
            self.updateGeometry()

    _wide = 0  # the width that the height was asked for


class _FullView(QWidget):
    """The 3D picture over the whole screen: the panel of the page itself, so everything works as it does there, and over it a
    bar to go through the steps."""

    closed = Signal()

    def __init__(self, tab: AssemblyTab):
        super().__init__(tab.window(), Qt.Window)
        self.setWindowTitle("โมเดล 3 มิติ – เต็มหน้าจอ")
        self.setObjectName("Content")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._tab = tab
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        row = QHBoxLayout()
        self.words = QLabel()
        self.words.setObjectName("CardTitle")
        row.addWidget(self.words, 1)
        self.play = button(tab.play_btn.text(), "accent", "เล่นการประกอบทุกขั้นต่อเนื่อง")
        self.play.clicked.connect(tab.toggle_play)
        for text, slot, tip in (("ภาพรวม", lambda: tab.go(0), "ทุกชิ้นส่วน"), ("◀ ก่อนหน้า", lambda: tab.go(tab.step - 1), "ขั้นก่อนหน้า"),
                                ("ถัดไป ▶", lambda: tab.go(tab.step + 1), "ขั้นถัดไป (ชิ้นส่วนเลื่อนเข้าตำแหน่ง)")):
            b = button(text, tooltip=tip)
            b.clicked.connect(lambda _c=False, f=slot: f())
            row.addWidget(b)
        row.addWidget(self.play)
        self.back = button("✕ ออกจากเต็มจอ (Esc)", "primary", "กลับไปหน้าเดิม (Esc หรือ F11)")
        self.back.clicked.connect(self.close)
        row.addWidget(self.back)
        lay.addLayout(row)
        lay.addWidget(tab.view_panel, 1)
        tab.view_panel.show()
        QShortcut(QKeySequence("F11"), self, activated=self.close)

    def show_step(self, number: str, title: str) -> None:
        self.words.setText(f"{number}  ·  {title}")
        self.play.setText(self._tab.play_btn.text())

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        """However it is closed (Esc, Alt+F4): the panel goes home before this window is gone."""
        super().closeEvent(event)
        if self._tab.full is self:
            self.closed.emit()
            self.deleteLater()


class AssemblyTab(QWidget):
    product_wanted = Signal(str)  # the CAD file is of another product than the job, and the user wants the job changed
    torque_saved = Signal()  # a torque was written into the job: the page keeps the job
    job_named = Signal()  # its number or VIN was typed in the window of the torques
    products_changed = Signal()  # there is a new product, or one less
    progressed = Signal()  # a step was done, a bolt confirmed, another model is shown

    def __init__(self, state: AppState, get_job, parent=None, products: catalogue.Catalogue | None = None):
        super().__init__(parent)
        self.state, self.get_job = state, get_job
        self.catalogue = products or catalogue.Catalogue(state.data_dir() / "products.json")
        self.library = Library(state.data_dir() / "standard_models")  # แบบประจำผลิตภัณฑ์
        self.before = ReadBefore(state.data_dir() / "read_before")  # CAD files that were read already
        self.names = shop_names.ShopNames(state.data_dir() / "shop_names.json")  # ชื่อที่ช่างเรียก
        self.zooms = Zooms(self.library.folder / "zooms")  # the zoomed pictures that were made already
        self._standard = ""  # the product whose standard model is shown ('' = a sample, or a model that is not kept)
        self._sample_of = ""  # the product for which the user wants the sample, though there is a standard model
        self._opening = ""  # the product whose standard model a worker is reading
        self._model: a3.AssemblyModel | None = None
        self.step = 0  # 0 = the whole assembly · 1 … = that step
        self._key = None
        self._waiting = False  # the job changed while this tab was out of sight: see job_changed
        self._loading = False
        self._playing = False
        self._cad_busy = ""  # the STEP / IGES file a worker is reading ('' = none)
        self._cad_stage, self._cad_started = ("", 0.0), 0.0
        self._cad_progress = _CadProgress(self)
        self._cad_progress.changed.connect(self._cad_progressed)
        self._cad_timer = QTimer(self)  # the minutes go on in the note while one long stage is at work
        self._cad_timer.setInterval(1000)
        self._cad_timer.timeout.connect(self._show_cad_progress)

        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("CardTitle")
        row.addWidget(self.title, 1)
        for text, slot, kind, tip in (
                ("สร้างจากงานนี้", lambda: self.rebuild(force=True), "", "โมเดลตัวอย่างจากขนาดในแท็บ ข้อมูลงาน"),
                ("นำเข้าโมเดล (STEP / IGES / ZW3D / ZIP …)", lambda: self.import_files(), "accent",
                 "ลากไฟล์มาวางในหน้าต่างก็ได้ – เปิดได้ทั้ง STEP IGES ZW3D OBJ STL 3MF PLY GLB และไฟล์ ZIP ที่มีไฟล์เหล่านี้\n"
                 "โมเดลจริงจาก CAD: STEP หรือ IGES ทั้งชุดประกอบ (ต้องติดตั้ง cadquery-ocp) · ไฟล์ ZW3D .Z3 (ชิ้นเป็นกล่องตามตำแหน่ง"
                 " + คำเตือนของแบบ) · หรือ OBJ (1 object ต่อ 1 ชิ้น) · หรือ STL (1 ไฟล์ต่อ 1 ชิ้น)"),
                ("★ แบบประจำ", lambda: self._standard_menu(), "", "แบบจริงของ RRS ที่โปรแกรมจำไว้ให้ผลิตภัณฑ์นี้: เปิดเองทุกงาน และบันทึกการแก้ไข"
                 "ทุกอย่าง (ชื่อ ขั้น สี จุดยึดที่ยืนยัน) อัตโนมัติ"),
                ("เปิด…", lambda: self.open_model(), "", "เปิดไฟล์คู่มือประกอบ (.rrsasm)"),
                ("บันทึก…", lambda: self.save_model(), "", "บันทึกโมเดล + ขั้นตอน (.rrsasm)"),
                ("คู่มือประกอบ PDF", lambda: self.export_pdf(), "primary", "ภาพ 3 มิติทุกขั้น + ตารางชิ้นส่วน + จุดตรวจ")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
            if text.startswith("★"):
                self.standard_btn = b
        lay.addLayout(row)
        self.note = QLabel()
        self.note.setObjectName("Hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)

        split = self.split = QSplitter(Qt.Horizontal)
        split.addWidget(self._parts_panel())
        self.view_panel = self._view_panel()
        split.addWidget(self.view_panel)
        split.addWidget(self._step_panel())
        split.setSizes([300, 640, 360])
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)
        self._play_timer = QTimer(self)
        self._play_timer.setSingleShot(True)
        self._play_timer.timeout.connect(self._play_next)
        self._waiting = True  # the first model is built when somebody looks at it
        self._keep_timer = QTimer(self)
        self._keep_timer.setInterval(KEEP_EVERY)
        self._keep_timer.timeout.connect(self.keep_changes)
        self._keep_timer.start()

    # ---- size: the whole tab on one screen ---------------------------------
    def sizeHint(self) -> QSize:
        """No taller than it must be: the page scroll area makes a page as tall as it would like, and the tables would
        like more rows than a 1080p screen has room for – the step buttons at the bottom went below the screen. The
        tables and the view take the room there is."""
        return self.minimumSizeHint()

    def hasHeightForWidth(self) -> bool:
        return False  # else the wrapped note asks the scroll area for the height of the tables' wishes again

    # ---- panels -----------------------------------------------------------
    def _parts_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("กลุ่ม"))
        self.groups = QComboBox()
        self.groups.setToolTip("เลือกกลุ่มเพื่อดูเฉพาะชิ้นส่วนของกลุ่มนั้น")
        self.groups.currentIndexChanged.connect(self._group_changed)
        row.addWidget(self.groups, 1)
        lay.addLayout(row)
        self.parts = table(PART_HEADERS, [44, 130, 140, 90, 40, 110, 80], editable=True)
        self.parts.horizontalHeaderItem(C_CALL).setToolTip(TIP)
        self.parts.itemChanged.connect(self._part_edited)
        self.parts.itemSelectionChanged.connect(self._part_row_selected)
        self.parts.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.parts, 1)
        row = QHBoxLayout()
        self.chosen = QLabel("เลือก 0 ชิ้น")
        self.chosen.setToolTip("เลือกหลายชิ้น: Shift / Ctrl + คลิกในตาราง หรือ Ctrl + คลิกชิ้นในภาพ")
        row.addWidget(self.chosen, 1)
        for text, slot, tip in (("ย้ายมาขั้นนี้", lambda: self.move_selected_to_step(), "ชิ้นที่เลือกทั้งหมดมาอยู่ในขั้นที่กำลังแสดง"),
                                ("ตั้งกลุ่ม…", lambda: self.set_group_selected(), "ตั้งชื่อกลุ่มของชิ้นที่เลือกทั้งหมด"),
                                ("ชื่อช่าง…", lambda: self.open_names(), "ชื่อที่ช่างเรียกของทุกชิ้น เบอร์ประแจ และไฟล์ Excel ให้ช่างกรอก – แก้และบันทึกใหม่ได้ทุกเมื่อ")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("ทิศแยกชิ้น"))
        self.explode_dir = QComboBox()
        self.explode_dir.addItems(list(a3.EXPLODE_DIRECTIONS))
        self.explode_dir.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.explode_dir.setMinimumContentsLength(9)
        self.explode_dir.setToolTip("ทิศที่ชิ้นรออยู่ก่อนประกอบ = ทิศตรงข้ามกับที่ชิ้นเลื่อนเข้าตำแหน่งในการสาธิต")
        self.explode_dist = QSpinBox()
        self.explode_dist.setRange(20, 5000)
        self.explode_dist.setSingleStep(50)
        self.explode_dist.setValue(400)
        self.explode_dist.setSuffix(" มม.")
        apply = button("ตั้ง", tooltip="ตั้งทิศและระยะแยกชิ้นของชิ้นที่เลือก")
        apply.clicked.connect(lambda: self.set_explode_selected())
        for w2 in (self.explode_dir, self.explode_dist, apply):
            row.addWidget(w2)
        lay.addLayout(row)
        self.part_info = QLabel("คลิกชิ้นส่วนในภาพหรือในตารางเพื่อดูรายละเอียด · ดับเบิลคลิกในภาพเพื่อซูมเข้า")
        self.part_info.setObjectName("Hint")
        self.part_info.setWordWrap(True)
        lay.addWidget(self.part_info)
        return w

    def _view_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = Assembly3DView()
        self.view.part_clicked.connect(self._part_clicked)
        self.view.part_double_clicked.connect(lambda _id: self.popup.put_away())  # the view zooms: show it
        self.view.animation_done.connect(self._animation_done)
        self.popup = PartPopup(self.view)  # the detail card of the part that was tapped
        self.popup.names = self.names
        self.popup.called.connect(self.call_part)
        self.popup.saved.connect(self._popup_saved)
        self.popup.torque.measured.connect(self.save_torque)
        self.popup.torque.go_next.connect(self.look_at)
        self.popup.open_torque.connect(lambda part_id: self.open_torque(part_id))
        self.popup.go_step.connect(self._popup_go)
        self.popup.zoom.connect(lambda part_id: self.view.zoom_to([part_id]))
        self.popup.play.connect(self.play_part)
        self.popup.attach_photo.connect(lambda part_id: self.attach_photo(part_id))
        self.popup.remove_photo.connect(lambda part_id: self.attach_photo(part_id, remove=True))
        self.popup.open_drawing.connect(lambda part_id, change: self.open_drawing(part_id, change=change))
        self.popup.open_studio.connect(self.open_studio)
        self.popup.open_flat.connect(lambda part_id: self.open_flat(part_id))
        self.popup.drawn_flat = self.drawn_flat
        self.popup.k_factor = self.k_factor
        self.full: _FullView | None = None  # the picture over the whole screen
        self.studio: StudioDialog | None = None
        bar_box = QWidget()
        bar = FlowLayout(bar_box, h_spacing=6)  # wraps on a narrow window instead of making the page wider
        for text, name in (("ISO", "iso"), ("ISO 2", "iso2"), ("บน", "top"), ("หน้า", "front"), ("ท้าย", "rear"), ("ข้าง", "side")):
            b = button(text, tooltip=f"มุมมอง {text}")
            b.clicked.connect(lambda _c=False, n=name: self.view.set_view(n))
            bar.addWidget(b)
        for text, slot, tip in (("พอดีจอ", lambda: self.view.fit(), "แสดงทั้งหมดให้พอดีจอ (F)"),
                                ("ซูมขั้นนี้", self.zoom_step, "ซูมเข้าที่ชิ้นส่วนของขั้นปัจจุบัน"),
                                ("+", lambda: self.view.zoom_by(1.3), "ซูมเข้า"), ("−", lambda: self.view.zoom_by(1 / 1.3), "ซูมออก"),
                                ("Y↔Z", self.swap_up, "โมเดลที่นำเข้านอนตะแคง: สลับแกนตั้ง (CAD บางตัวใช้ Y เป็นแกนตั้ง)")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            bar.addWidget(b)
        self.studio_btn = button("ภาพเสมือนจริง…", "accent", "ถ่ายภาพจำลองเสมือนจริงของสิ่งที่เห็นในภาพ 3 มิติตอนนี้ (ขั้น มุม และกลุ่มที่เลือก) – บันทึกเป็นไฟล์ได้")
        self.studio_btn.clicked.connect(lambda: self.open_studio_view())
        bar.addWidget(self.studio_btn)
        self.full_btn = button("⛶ เต็มจอ", tooltip="โมเดล 3 มิติเต็มหน้าจอ พร้อมปุ่มเดินขั้น (F11) – กด Esc หรือ F11 เพื่อกลับ")
        self.full_btn.clicked.connect(lambda: self.toggle_full())
        bar.addWidget(self.full_btn)
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_full, context=Qt.WidgetWithChildrenShortcut)
        lay.addWidget(bar_box)
        lay.addWidget(self.view, 1)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("แยกชิ้น"))
        self.explode = QSlider(Qt.Horizontal)
        self.explode.setRange(0, 100)
        self.explode.setToolTip("เลื่อนเพื่อแยกชิ้นส่วนออกจากกัน (exploded view) – 0 = ประกอบแล้ว")
        self.explode.valueChanged.connect(lambda v: self.view.set_explode(v / 100))
        bar.addWidget(self.explode, 1)
        bar.addWidget(QLabel("สีตัวถัง"))
        self.paint = QComboBox()
        for text, colour in BODY_PAINTS:
            self.paint.addItem(text, colour)
        self.paint.addItem("เลือกสี…", "?")
        self.paint.setToolTip("สีของตัวกระบะ / ตัวตู้ ในภาพ 3 มิติและภาพเสมือนจริง – โครงดำและชิ้นชุบซิงค์คงเดิม · เก็บในไฟล์คู่มือประกอบ")
        self.paint.activated.connect(lambda _i: self.set_paint(self.paint.currentData()))
        bar.addWidget(self.paint)
        self.labels = QCheckBox("หมายเลข")
        self.labels.setChecked(True)
        self.labels.toggled.connect(self._options_changed)
        self.ghost = QCheckBox("ชิ้นที่ยังไม่ประกอบ (จาง)")
        self.ghost.toggled.connect(self._options_changed)
        self.vehicle = QCheckBox("รถ (อ้างอิง)")
        self.vehicle.setChecked(True)
        self.vehicle.toggled.connect(self._options_changed)
        lay.addLayout(bar)
        opt_box = QWidget()
        opts = FlowLayout(opt_box, h_spacing=12)
        self.detail_on = QCheckBox("รายละเอียดเมื่อแตะชิ้น")
        self.detail_on.setChecked(True)
        self.detail_on.setToolTip("คลิก / แตะชิ้นส่วนในภาพ → การ์ดรายละเอียด: รูป สเปก จุดตรวจ ปุ่มไปขั้นประกอบ\n"
                                  "Ctrl + คลิก = เลือกหลายชิ้นโดยไม่เปิดการ์ด")
        self.detail_on.toggled.connect(lambda on: None if on else self.popup.put_away())
        self.painted = QCheckBox("สีวัสดุจริง")
        self.painted.setChecked(True)
        self.painted.setToolTip("กระบะขาว โครงดำ บานพับและสลักชุบซิงค์ ก้านสูบโครเมียม ตามงานจริงของ RRS\nไม่ติ๊ก = สีจากไฟล์แบบ")
        self.painted.toggled.connect(self._options_changed)
        self.bolts = QCheckBox("น็อต โบลต์ (แนะนำ)")
        self.bolts.setToolTip("น็อต โบลต์ สกรู ที่แต่ละจุดต้องใช้ อ่านจากรูในแบบ – เป็นข้อเสนอ รอ RRS ยืนยัน\n"
                              "แตะที่โบลต์ในภาพ = ดูใกล้ ๆ แก้ขนาด และยืนยัน")
        self.bolts.setChecked(True)
        self.bolts.clicked.connect(self._bolts_clicked)
        for c in (self.labels, self.ghost, self.vehicle, self.painted, self.bolts, self.detail_on):
            opts.addWidget(c)
        self.fix_btn = button("ตารางน็อต โบลต์…", tooltip="ตาราง Excel ของทุกจุดยึด ให้ RRS ตรวจและยืนยัน: ขนาด จำนวน แรงขัน รูในแบบ ข้อสังเกต และสรุปจำนวนที่ต้องซื้อ")
        self.fix_btn.clicked.connect(lambda: self.export_fixings())
        opts.addWidget(self.fix_btn)
        self.torque_btn = button("บันทึกแรงขัน…", "accent", "แรงขันจริงที่วัดได้ของน็อต โบลต์ ทุกจุดของคันนี้ – กรอกในตาราง และส่งให้ฝ่ายอื่นเป็น Excel, PDF หรือ Google Sheets")
        self.torque_btn.clicked.connect(lambda: self.open_torque())
        opts.addWidget(self.torque_btn)
        lay.addWidget(opt_box)
        hint = QLabel("ลากซ้าย = หมุน · ลากขวา / Shift+ลาก = เลื่อน · ล้อเมาส์ = ซูม · ดับเบิลคลิกชิ้น = ซูมเข้า")
        hint.setObjectName("Hint")
        lay.addWidget(hint)
        return w

    # ---- over the whole screen ----------------------------------------------
    def over(self) -> QWidget:
        """The window that lies on top: what is opened belongs over it."""
        return self.full or self.window()

    def toggle_full(self) -> None:
        """The picture with its buttons fills the screen, and goes back to its place."""
        if self.full is not None:
            self.full.close()
            return
        self.popup.put_away()
        self._sizes = self.split.sizes()
        self.view_panel.setMinimumWidth(0)
        self.full = _FullView(self)
        self.full.closed.connect(self._full_closed)
        self.full.show_step(self.step_no.text(), self.step_title.text())
        self.full_btn.setText("⛶ ย่อกลับ")
        screen = self.window().screen()
        if screen is not None:
            self.full.setGeometry(screen.geometry())  # the screen the program is on, where there are two
        self.full.showFullScreen()
        self.view.setFocus(Qt.OtherFocusReason)

    def _full_closed(self) -> None:
        self.popup.put_away()
        self.popup.setParent(self.view)  # not to go with the window it floated over
        self.popup.hide()
        for dialog in self.full.findChildren(QDialog, options=Qt.FindDirectChildrenOnly):  # what was opened there stays open
            shown = dialog.isVisible()
            dialog.setParent(self.window(), dialog.windowFlags())
            dialog.setVisible(shown)
        self.split.insertWidget(1, self.view_panel)
        self.view_panel.show()
        self.split.setSizes(self._sizes)
        self.split.setStretchFactor(1, 1)
        self.full = None
        self.full_btn.setText("⛶ เต็มจอ")
        self.view.setFocus(Qt.OtherFocusReason)

    # ---- the flat pattern of a part -----------------------------------------
    def k_factor(self) -> float:
        try:
            return min(max(float(self.state.settings.get(K_SETTING, str(unfold.K))), 0.25), 0.5)
        except ValueError:
            return unfold.K

    def drawn_flat(self, part: a3.Part3D) -> unfold.Flat | None:
        """The pattern of the 2D drawing with the Part No. of this part (คลังรูปคลี่), which goes before one worked out."""
        got = self.state.flats.get(part.part_no, self.state.xref.lookup) if part.part_no else None
        return unfold.from_library(got) if got is not None and got.outline else None

    def open_flat(self, part_id: str) -> FlatDialog | None:
        part = self.model.part(part_id) if self.model else None
        if part is None:
            return None
        drawn, again = self.drawn_flat(part), None
        flat = drawn
        if drawn is None:
            tri = fitting.Shapes().tri(part.detailed())

            def again(k: float) -> unfold.Flat:
                self.state.settings.set(K_SETTING, f"{k:.2f}")
                self.popup.show_again()
                return unfold.unfold(tri, k)

            try:
                flat = unfold.unfold(tri, self.k_factor())
            except unfold.NotSheet as why:
                self.state.notify(str(why))
                return None
        window = FlatDialog(self.over(), fixings.plain_name(part.name), flat, again)
        window.show()
        return window

    def _step_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.step_no = QLabel()
        self.step_no.setObjectName("CardTitle")
        head_box = QWidget()  # the number of the step and what can be done with it on one row
        head = FlowLayout(head_box, h_spacing=8)
        head.addWidget(self.step_no)
        lay.addWidget(head_box)
        self.step_title = QLineEdit()
        self.step_title.setPlaceholderText("ชื่อขั้นตอน")
        self.step_title.editingFinished.connect(self._step_text_edited)
        lay.addWidget(self.step_title)
        self.step_detail = QPlainTextEdit()
        self.step_detail.setPlaceholderText("วิธีประกอบ / ตำแหน่ง")
        self.step_detail.setMinimumHeight(44)  # on a low screen it gives its room to the buttons below
        self.step_detail.setMaximumHeight(68)
        self.step_detail.textChanged.connect(self._step_text_edited)
        lay.addWidget(self.step_detail)
        self.step_info = QLabel()
        self.step_info.setWordWrap(True)
        self.step_info.setTextFormat(Qt.RichText)
        self.step_info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.info_box = _TextRoom(self.step_info)
        lay.addWidget(self.info_box)
        self.media_btn = button("วิดีโอ / รูป…", tooltip="วิดีโอหรือรูปถ่ายงานประกอบจริงของขั้นนี้ – แนบครั้งเดียวแล้วเปิดดูได้ทุกครั้ง\n"
                                "(ไฟล์อยู่ที่เดิม คู่มือประกอบเก็บเฉพาะที่อยู่ไฟล์ · รูปถ่ายออกในคู่มือ PDF)")
        self.media_btn.clicked.connect(self._media_menu)
        self.edit_btn = button("✎ แก้ไข", tooltip="แก้แรงขัน เครื่องมือ จุดตรวจ คำเตือน · เพิ่ม ลบ เลื่อนลำดับขั้น")
        self.edit_btn.setCheckable(True)
        self.edit_btn.toggled.connect(self._edit_toggled)
        head.addWidget(self.media_btn)
        head.addWidget(self.edit_btn)
        self.editor = QWidget()
        form = QFormLayout(self.editor)
        form.setContentsMargins(0, 0, 0, 0)
        self.step_fields: dict[str, QLineEdit] = {}
        for key, label in (("torque", "แรงขัน"), ("tools", "เครื่องมือ"), ("check", "จุดตรวจ"), ("warning", "คำเตือน"),
                           ("ref", "อ้างอิง BEMM")):
            edit = QLineEdit()
            edit.editingFinished.connect(self._step_fields_edited)
            self.step_fields[key] = edit
            form.addRow(label, edit)
        self.items_edit = QLineEdit()
        self.items_edit.setPlaceholderText("ชื่อ × จำนวน; ชื่อ × จำนวน – เช่น หัวลาก Ø50 × 1; โซ่นิรภัย × 2")
        self.items_edit.setToolTip("ชิ้นที่ซื้อสำเร็จและไม่มีแบบ CAD ของขั้นนี้ – ออกในตารางของขั้นและในคู่มือประกอบ PDF\n"
                                   "คั่นรายการด้วย ; · ไม่ใส่ × จำนวน = ยังไม่รู้จำนวน")
        self.items_edit.editingFinished.connect(self._items_edited)
        form.addRow("ชิ้นซื้อสำเร็จ", self.items_edit)
        row_box = QWidget()
        row = FlowLayout(row_box, h_spacing=6)
        for text, slot, tip in (("+ ก่อน", lambda: self.add_step(False), "เพิ่มขั้นว่างก่อนขั้นนี้"),
                                ("+ หลัง", lambda: self.add_step(True), "เพิ่มขั้นว่างหลังขั้นนี้"),
                                ("▲", lambda: self.shift_step(-1), "เลื่อนขั้นนี้ขึ้น (ทำก่อน)"),
                                ("▼", lambda: self.shift_step(1), "เลื่อนขั้นนี้ลง (ทำทีหลัง)"),
                                ("ลบขั้น", lambda: self.delete_step(), "ลบขั้นนี้ – ชิ้นส่วนย้ายไปขั้นก่อนหน้า"),
                                ("ลำดับ 13 ขั้น", lambda: self.use_tray_sequence(),
                                 "แทนขั้นทั้งหมดด้วยลำดับประกอบกระบะพื้นเรียบ 13 ขั้นของ RRS – จัดชิ้นเข้าขั้นตามชื่อชิ้นและกลุ่ม"),
                                ("ลำดับดั้มพ์ 15 ขั้น", lambda: self.use_dump_sequence(),
                                 "แทนขั้นทั้งหมดด้วยลำดับประกอบกระบะดั้มพ์ 15 ขั้น (ร่าง) – จัดชิ้นเข้าขั้นตามชื่อชิ้นและกลุ่ม"),
                                ("รับกลุ่มจากไฟล์อื่น", lambda: self.adopt_levels(),
                                 ("ชุดประกอบเดียวกันจากอีกไฟล์ (เช่น IGES ที่มีเลเยอร์ของผู้ออกแบบ): ชิ้นที่อยู่ตำแหน่งเดียวกัน"
                                  "รับกลุ่มจากไฟล์นั้น แล้วจัดเข้าลำดับ 13 ขั้น"))):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        form.addRow(row_box)
        self.editor.setVisible(False)
        lay.addWidget(self.editor)
        self.bom = table(BOM_HEADERS, [30, 122, 122, 60, 90, 70])
        self.bom.setMinimumHeight(128)  # some lines are always in sight, whatever the notes of the step ask for
        self.bom.cellClicked.connect(self._step_list_clicked)
        self.view.focus_changed.connect(self._fill_step_list)  # a crowded step: the list follows the picture
        self._list_fill = 0
        lay.addWidget(self.bom, 1)
        self.done = QCheckBox("ประกอบขั้นนี้เสร็จ และตรวจแล้ว")
        self.done.toggled.connect(self._done_toggled)
        row = QHBoxLayout()
        for text, slot, kind, tip in (("ภาพรวม", lambda: self.go(0), "", "ทุกชิ้นส่วน"),
                                      ("◀ ก่อนหน้า", lambda: self.go(self.step - 1), "", "ขั้นก่อนหน้า"),
                                      ("ถัดไป ▶", lambda: self.go(self.step + 1), "primary", "ขั้นถัดไป (ชิ้นส่วนเลื่อนเข้าตำแหน่ง)")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.play_btn = button("▶ เล่นทั้งหมด", "accent", "เล่นการประกอบทุกขั้นต่อเนื่อง")
        self.play_btn.clicked.connect(self.toggle_play)
        replay = button("↻ ขั้นนี้ซ้ำ", tooltip="ดูชิ้นส่วนของขั้นนี้เลื่อนเข้าตำแหน่งอีกครั้ง")
        replay.clicked.connect(lambda: self.go(self.step))
        row.addWidget(self.play_btn)
        row.addWidget(replay)
        self.part_btn = button("▶ ชิ้นที่เลือก", tooltip="ดูเฉพาะชิ้นที่เลือก (ในภาพหรือในตาราง) เลื่อนเข้าตำแหน่ง: เส้นประและ"
                               "ลูกศร = ทิศที่ชิ้นเข้า · วงกลม = ตำแหน่งติดตั้ง · กดอีกครั้ง = เล่นซ้ำ")
        self.part_btn.clicked.connect(lambda: self.play_part())
        row.addWidget(self.part_btn)
        lay.addLayout(row)
        self.progress = QLabel()
        self.progress.setObjectName("Hint")
        row_box = QWidget()  # the tick and the count of steps done on one row
        row = FlowLayout(row_box, h_spacing=12)
        row.addWidget(self.done)
        row.addWidget(self.progress)
        lay.insertWidget(lay.indexOf(self.bom) + 1, row_box)
        return w

    # ---- model ------------------------------------------------------------
    def job_changed(self) -> None:
        """The job was edited: a model built from the job follows it; an imported or edited one stays. Out of sight (the
        program starts, the sizes are typed digit by digit on another tab) it waits until somebody looks at the model."""
        self._waiting = True
        if self.isVisible():
            self.rebuild(force=False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._waiting:
            self.rebuild(force=False)

    @property
    def model(self) -> a3.AssemblyModel | None:
        """The model shown, up to date with the job."""
        if self._waiting:
            self.rebuild(force=False)
        return self._model

    @model.setter
    def model(self, model: a3.AssemblyModel | None) -> None:
        self._model = model

    def rebuild(self, force: bool = False) -> None:
        """The model for the job: the standard model of its product where RRS has one, else a sample in the sizes of the job.
        `force`: the sample, whatever is shown."""
        self._waiting = False
        job = self.get_job()
        self._sample_of = job.product if force else self._sample_of if self._sample_of == job.product else ""
        if self._opening == job.product and not force:
            return  # a worker is reading it
        other = self._standard not in ("", job.product)  # the standard model of another product went with that one
        if not force and self._standard != job.product and self._sample_of != job.product and self.library.has(job.product) \
                and (other or self._model is None or self._model.source == "auto" or self._opened_for != job.product):
            self._open_standard(job.product)
            return
        key = tuple(getattr(job, k) for k in JOB_KEYS)
        if not force and not other and (self.model is not None and self.model.source != "auto" or key == self._key):
            self._show_step()  # the done marks may have changed (a job opened)
            return
        self._key = key
        old, model = self._model, a3.build_for_job(job)
        same = bool(old and model) and old.name.split(" ")[0] == model.name.split(" ")[0]  # the same product
        self.set_model(model, keep_step=not force and same)

    def set_model(self, model: a3.AssemblyModel | None, keep_step: bool = False, ready: dict | None = None, standard: str = "") -> None:
        """`standard`: it is the one that is kept for this product: what is changed on it is kept by itself."""
        self.keep_changes()  # of the one that goes
        self._opening, self._standard, self._opened_for = "", standard, self.get_job().product
        self.stop_play()
        self.popup.put_away()
        self._close_studio()
        if model is not None:
            fixings.settle(model, self.get_job())
        self.names.apply(model)
        self.model = model
        self.step = min(self.step, len(model.steps)) if (model and keep_step) else 0
        self.view.hidden_groups, self.view.hidden_parts = set(), set()
        self.view.set_model(model, keep_view=keep_step and model is not None, ready=ready)
        self._show_standard()
        if model is None:
            self.title.setText("ยังไม่มีโมเดล 3 มิติสำหรับผลิตภัณฑ์นี้")
        problems = model.problems() if model else []
        self._show_note(model.note if model else a3.why_no_model(self.get_job()), problems)
        self._show_paint()
        self._fill_groups()
        self._fill_parts()
        self._options_changed()
        self.view.set_step(self.step or None, animate=False)
        self._show_step()
        self.progressed.emit()

    # ---- the standard model of a product -------------------------------------
    def _open_standard(self, product: str) -> None:
        """Read on a worker: a few seconds for a big one, instead of the minutes of the CAD file."""
        about = self.library.about(product)
        self.set_model(None)
        self._opening = product
        self.title.setText(f"★ กำลังเปิดแบบประจำ {about.get('name', '')} …")
        self.note.setText(f"แบบจริงที่นำเข้าไว้เมื่อ {about.get('at', '-')} จาก {about.get('file') or 'ไฟล์'} – ใช้เวลาไม่กี่วินาที")

        def read() -> tuple:
            model = self.library.get(product)
            return model, prepare(model)

        def done(got: tuple) -> None:
            if self._opening == product:  # nothing else was opened meanwhile
                self.set_model(got[0], ready=got[1], standard=product)
                step, self._go_to = self._go_to, 0
                if step:
                    self.go(step)

        def failed(message: str) -> None:
            if self._opening == product:
                self._opening, self._sample_of = "", product
                self.state.notify(f"เปิดแบบประจำไม่ได้ ({message}) – แสดงโมเดลตัวอย่างแทน นำเข้าไฟล์ STEP ใหม่เพื่อตั้งแบบประจำอีกครั้ง")
                self._key = None
                self.rebuild()

        run_async(read, done, failed)

    def use_as_standard(self, file: str = "") -> bool:
        """The model that is shown becomes the one the program opens for every job of this product."""
        if self._model is None or self._putting:
            return False
        self._keep_as(self.get_job().product, file)
        return True

    def keep_changes(self) -> None:
        """What was changed on the standard model since the last look is written (milliseconds; the triangles, when they are
        others now, on a worker)."""
        if not self._standard or self._model is None or self._putting or self._cad_busy:
            return
        product, model = self._standard, self._model
        try:
            what = self.library.keep_words(product, model)
        except OSError as e:
            self._standard = ""
            self.state.notify(f"บันทึกแบบประจำอัตโนมัติไม่ได้: {e} – ใช้ปุ่ม บันทึก… แทน")
            return
        if what == "shapes":
            self._putting = True

            def over(_got) -> None:
                self._putting = False

            run_async(self.library.put, over, over, product, model, self.library.about(product).get("file", ""), quiet=True)
        elif what == "kept":
            self.progressed.emit()

    _putting = False
    _opened_for = ""  # the product of the job when the model that is shown was put here

    def standard_actions(self) -> list[tuple[str, object]]:
        """What can be done about the standard model now: (words, what it does; None = only to read)."""
        product, name = self.get_job().product, self.get_job().product_spec.name
        about = self.library.about(product)
        kept = f"{about.get('name', '')} · {about.get('parts', 0):,} ชิ้น · นำเข้า {about.get('at', '-')}" if about else ""
        out: list[tuple[str, object]] = []
        if self._standard:
            out.append((f"กำลังใช้: {kept}", None))
        elif about:
            out.append((f"เปิดแบบประจำ: {kept}", self._back_to_standard))
        else:
            out.append((f"ยังไม่มีแบบประจำของ {name} – นำเข้าไฟล์ STEP แล้วโปรแกรมจำให้เอง", None))
        if not self._standard and self._model is not None and self._model.source != "auto":
            out.append((f"ใช้โมเดลที่แสดงอยู่เป็นแบบประจำของ {name}", lambda: self.use_as_standard() and self.state.notify("ตั้งเป็นแบบประจำแล้ว – เปิดเองทุกงานของผลิตภัณฑ์นี้")))
        if self._model is not None and self._model.source != "auto":
            out.append(("เก็บโมเดลที่แสดงอยู่เป็นสินค้าใหม่…", lambda: self.save_as_new()))
        old = self.library.about(f"{product}~1")
        if old:
            out.append((f"↩ กลับไปใช้แบบก่อนหน้า: {old.get('file') or old.get('name', '')} · {old.get('parts', 0):,} ชิ้น · {old.get('at', '-')}", self.bring_back))
        if about:
            out.append(("เลิกใช้แบบประจำนี้…", self.forget_standard))
        return out

    def _standard_menu(self) -> None:
        menu = QMenu(self)
        for words, does in self.standard_actions():
            action = menu.addAction(words)
            action.setEnabled(does is not None)
            if does is not None:
                action.triggered.connect(lambda _c=False, f=does: f())
        menu.exec(self.standard_btn.mapToGlobal(self.standard_btn.rect().bottomLeft()))

    def _back_to_standard(self) -> None:
        self._sample_of, self._opened_for = "", ""
        self.rebuild()

    def forget_standard(self) -> None:
        product = self.get_job().product
        if QMessageBox.question(self, "แบบประจำ", "เลิกใช้แบบประจำของผลิตภัณฑ์นี้?\n\nชื่อ ลำดับ สี และจุดยึดที่ยืนยันไว้ในแบบนี้จะหายไปด้วย – "
                                "กด บันทึก… เก็บเป็นไฟล์ .rrsasm ก่อนถ้ายังต้องใช้") != QMessageBox.Yes:
            return
        self._standard = ""
        self.library.remove(product)
        self.rebuild(force=True)
        self.state.notify("เลิกใช้แบบประจำแล้ว – แสดงโมเดลตัวอย่าง")

    def _show_note(self, note: str, problems: list[str]) -> None:
        """The note of the model in a line or two: the log of a CAD import is long and would push the picture down.
        What is wrong with the steps always shows; the whole note is the tooltip."""
        parts = [x for x in note.split(" · ") if x]
        short = " · ".join(parts[:2])
        if len(short) > 230:
            short = short[:228].rstrip() + "…"
        more = "  … (ชี้เมาส์เพื่อดูบันทึกการนำเข้าทั้งหมด)" if (len(parts) > 2 or len(short) < len(" · ".join(parts[:2]))) else ""
        self.note.setText(" · ".join(x for x in (short + more, *problems) if x))
        self.note.setToolTip("<qt>" + "<br>".join(parts) + "</qt>" if more else "")

    def _fill_groups(self) -> None:
        self.groups.blockSignals(True)
        self.groups.clear()
        self.groups.addItem(ALL_GROUPS)
        for g in (self.model.groups() if self.model else []):
            if g != a3.REF_GROUP:
                self.groups.addItem(f"{g}  ({sum(1 for p in self.model.parts if p.group == g)})", g)
        self.groups.blockSignals(False)

    def _fill_parts(self) -> None:
        parts = [p for p in (self.model.parts if self.model else []) if p.step > 0 and (self.bolts.isChecked() or not p.fix)]
        self._loading = True
        fill(self.parts, [["", p.name, shop_names.call_of(p), p.group, p.step, p.size, p.part_no] for p in parts], data=[p.id for p in parts])
        for r, p in enumerate(parts):
            show = self.parts.item(r, C_SHOW)
            show.setFlags((show.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
            show.setCheckState(Qt.Unchecked if p.id in self.view.hidden_parts else Qt.Checked)
            size = self.parts.item(r, C_SIZE)
            size.setFlags(size.flags() & ~Qt.ItemIsEditable)
        self._loading = False

    def _part_at(self, row: int) -> a3.Part3D | None:
        # by its index, not its item: Python may still hold an item of the table as it was before it was filled again
        part_id = self.parts.model().index(row, 0).data(Qt.UserRole)
        return self.model.part(part_id) if (part_id and self.model) else None

    def _part_edited(self, item: QTableWidgetItem) -> None:
        if self._loading or not self.model:
            return
        part = self._part_at(item.row())
        if part is None:
            return
        col, text = item.column(), item.text().strip()
        if col == C_SHOW:
            (self.view.hidden_parts.discard if item.checkState() == Qt.Checked else self.view.hidden_parts.add)(part.id)
            self.view.update()
            return
        self.popup.put_away()  # the card would keep the old name, step and Part No.
        if col == C_CALL:
            self.call_part(part.id, item.text())
            return
        if col == C_NAME and text:
            a3.rename_part(self.model, part, text)  # its photo goes with the name
            self.names.apply(self.model)
        elif col == C_GROUP and text:
            part.group = text
            self._fill_groups()
        elif col == C_PN:
            part.part_no = text
        elif col == C_STEP:
            try:
                part.step = max(1, int(float(text)))
            except ValueError:
                part.step = max(1, part.step)
            while len(self.model.steps) < part.step:
                self.model.steps.append(a3.Step(f"ขั้นที่ {len(self.model.steps) + 1}"))
            self._loading = True
            item.setText(str(part.step))
            self._loading = False
        self.model.source = "file"  # edited by hand: the job no longer rebuilds it
        self._show_note(self.model.note, self.model.problems())
        self._show_step()
        self.view.update()

    # ---- what the workshop calls it --------------------------------------------
    def call_part(self, part_id: str, name: str) -> int:
        """The name a technician uses for this part, typed over at any time: kept for every part like it, in this model and
        in all to come. '' = back to the name that follows from its size. Returns how many parts have it."""
        part = self.model.part(part_id) if self.model else None
        if part is None:
            return 0
        self.names.by = getattr(self.state.actor, "name", "") or ""
        try:
            count = self.names.learn(self.model, part, name)
        except OSError as e:
            count = 0
            self.state.notify(f"บันทึกชื่อที่ช่างเรียกไม่ได้: {e}")
        self._names_changed()
        if count:
            now = shop_names.call_of(part)
            self.state.notify(f"{part.name} → ช่างเรียก “{now}” ({count} ชิ้น) – จำไว้ใช้กับทุกโมเดล" if now else f"ลบชื่อที่ช่างเรียกของ {part.name} แล้ว ({count} ชิ้น)")
        return count

    def _names_changed(self) -> None:
        """The words only: the model, its steps and what is looked at stay as they are."""
        if self._model is None:
            return
        self._loading = True
        for r in range(self.parts.rowCount()):
            part = self._part_at(r)
            if part is not None and self.parts.item(r, C_CALL) is not None:
                self.parts.item(r, C_CALL).setText(shop_names.call_of(part))
        self._loading = False
        self._show_step()
        if self.studio is not None:
            self.studio.renamed()

    def open_names(self) -> ShopNamesDialog:
        self.names.by = getattr(self.state.actor, "name", "") or ""
        self.popup.put_away()
        window = ShopNamesDialog(self.over(), self.names, self._model)
        window.setAttribute(Qt.WA_DeleteOnClose, True)
        window.changed.connect(self._names_changed)
        window.open()
        return window

    def selected_parts(self) -> list[a3.Part3D]:
        rows = sorted({i.row() for i in self.parts.selectedIndexes()})
        return [p for p in (self._part_at(r) for r in rows) if p is not None]

    def _part_row_selected(self) -> None:
        chosen = self.selected_parts()
        self.chosen.setText(f"เลือก {len(chosen)} ชิ้น")
        self.view.marked = {p.id for p in chosen}
        part = chosen[0] if chosen else None
        if part and self.view.selected not in self.view.marked:
            self.view.selected = part.id
            self._describe(part)
        self.view.update()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.popup.put_away()  # the card floats over the window: it must not stay over another page
        self.keep_changes()
        super().hideEvent(event)

    def _part_clicked(self, part_id: str) -> None:
        part = self.model.part(part_id) if self.model else None
        self._describe(part)
        if part is None:
            self.popup.put_away()  # a tap beside the model puts the card away
            return
        more = bool(QApplication.keyboardModifiers() & Qt.ControlModifier)  # Ctrl + click: one more part
        for r in range(self.parts.rowCount()):
            if self.parts.item(r, 0).data(Qt.UserRole) == part_id:
                self.select_part_row(r, more)
                break
        if more or not self.detail_on.isChecked():
            self.popup.put_away()
        else:
            self.show_part_card(part)

    # ---- the torque that was measured ---------------------------------------------
    def measurer(self) -> str:
        """Who holds the wrench: the user who is signed in, else the name that was typed last."""
        return self.state.who() or self.state.settings.get("install/measured_by")

    def save_torque(self, part_id: str, value: float | None, all_like: bool = False, by: str = "") -> str:
        """What the wrench said goes into the job of this vehicle. Returns the judgement ('' = nothing was saved)."""
        part, job = self.model.part(part_id) if self.model else None, self.get_job()
        if part is None or torque_log.spec_of(self.model, part, job) is None:
            return ""
        same = torque_log.like(self.model, part)
        parts = same if all_like else [part]
        before = torque_log.value_of(job, self.model, part)
        for p in parts:
            result = torque_log.save(job, self.model, p, value, by)
        if by and by != self.state.who():
            self.state.settings.set("install/measured_by", by)
        self.state.log("torque.save", "install_job", job.job_no or job.vin or job.uid, before, value, f"{part.name} × {len(parts)}")
        self.torque_saved.emit()
        done = sum(torque_log.value_of(job, self.model, p) is not None for p in same)
        spec = torque_log.spec_of(self.model, part, job)
        self.state.notify(f"ลบค่าแรงขันของ {part.name} แล้ว ({len(parts)} จุด)" if value is None else f"บันทึกแรงขัน {value:g} Nm – {result}{f' (เกณฑ์ {spec.text})' if spec.text else ''}"
                          f" · วัดแล้ว {done}/{len(same)} จุดที่เหมือนกัน")
        if not self.popup.isHidden() and self.popup.part_id == part_id:
            self.popup.torque.show_part(self.model, part, job, by)
            self.popup.place()  # it says more now
        self._show_step()
        self.progressed.emit()
        return result

    def look_at(self, part_id: str) -> None:
        """This part chosen in the picture, with its card."""
        part = self.model.part(part_id) if self.model else None
        if part is None:
            return
        if part.step and part.step != self.step and self.step:
            self.go(part.step, animate=False)
        self.view.selected = part_id
        self.view.zoom_to([part_id, *part.fix.get("holds", [])[:1]])
        self._part_clicked(part_id)

    def open_torque(self, part_id: str = "") -> TorqueDialog | None:
        """All bolts of this vehicle, or those that hold one part."""
        if self.model is None:
            self.state.notify("ยังไม่มีโมเดล 3 มิติของงานนี้ – นำเข้าไฟล์หรือสร้างจากงานก่อน")
            return None
        if self.model.source != "auto" and not fixings.fixings(self.model):
            self.find_fixings()  # a sample has its bolts; the points of a real one are read from its holes
        part = self.model.part(part_id) if part_id else None
        self.popup.put_away()
        window = TorqueDialog(self.over(), self.get_job(), self.model, self.measurer(), self.state.settings, self.state.data_dir(), self.other_jobs,
                              fixings.plain_name(part.name) if part else "")
        window.setAttribute(Qt.WA_DeleteOnClose, True)

        def changed() -> None:
            by = window.by.text().strip()
            if by and by != self.state.who():
                self.state.settings.set("install/measured_by", by)
            self.torque_saved.emit()
            self._show_step()
            self.progressed.emit()

        window.changed.connect(changed)
        window.named.connect(self.job_named)
        window.show_part.connect(lambda i: (window.close(), self.look_at(i)))
        window.open()
        return window

    @staticmethod
    def other_jobs() -> list:
        """The other jobs whose torques can go into the same workbook: the page knows them."""
        return []

    # ---- the detail card of a part ----------------------------------------------
    def show_part_card(self, part: a3.Part3D, media: int | None = None, keep_edits: bool = False) -> None:
        self.popup.measurer = self.measurer()
        self.popup.show_part(self.model, part, self.get_job(), self.view.last_click.toPoint(), media, keep_edits)

    def _popup_saved(self, part_id: str, part_no: str, note: str, all_same: bool) -> None:
        part = self.model.part(part_id) if self.model else None
        if part is None:
            return
        new_no, new_note = self.popup.changed()  # only what was changed in the card: the other field of the
        if not (new_no or new_note):             # other parts of that name may differ on purpose
            return
        parts = [p for p in self.model.parts if p.name == part.name and p.size == part.size] if all_same else [part]
        for p in parts:
            if new_no:
                p.part_no = part_no
            if new_note:
                p.note = note
        self._edited()
        self._describe(part)
        self.state.notify(f"บันทึกรายละเอียดของ {part.name} แล้ว" + (f" ({len(parts)} ชิ้น)" if len(parts) > 1 else ""))

    def _popup_go(self, step: int) -> None:
        self.popup.put_away()
        self.go(step)

    def attach_photo(self, part_id: str, path: str = "", remove: bool = False) -> bool:
        """A photo of the real part for its card (kept in the model file, for every part of that name)."""
        part = self.model.part(part_id) if self.model else None
        if part is None:
            return False
        if remove:
            if self.model.photos.pop(part.name, None) is None:
                return False
        else:
            if not path:
                path, _ = QFileDialog.getOpenFileName(self, f"รูปจริงของ {part.name}", "", "รูปภาพ (*.jpg *.jpeg *.png *.bmp *.webp)")
            if not path:
                return False
            data = encode_photo(path)
            if not data:
                QMessageBox.warning(self, "แนบรูปจริง", f"เปิดรูป {Path(path).name} ไม่ได้ – ใช้ไฟล์ JPG หรือ PNG")
                return False
            self.model.photos[part.name] = data
        shown = not self.popup.isHidden() and self.popup.part_id == part_id
        self._edited(keep_card=shown)
        if shown:
            self.show_part_card(part, media=1, keep_edits=True)  # what was typed in the card stays
        self.state.notify(f"{'ลบ' if remove else 'แนบ'}รูปจริงของ {part.name} แล้ว – กด บันทึก… เพื่อเก็บลงไฟล์คู่มือประกอบ")
        return True

    def open_drawing(self, part_id: str, path: str = "", change: bool = False) -> bool:
        """The 2D drawing of a part: the PDF (or picture) exported from the CAD program is attached once per drawing –
        every part shown in that drawing then opens it. The file stays where it is; the model keeps its path."""
        part = self.model.part(part_id) if self.model else None
        if part is None or not part.drawing:
            return False
        name, have = part.drawing, self.model.drawing_files.get(part.drawing, "")
        if change or not have or not Path(have).is_file():
            if not path:
                path, _ = QFileDialog.getOpenFileName(self, f"ไฟล์ของแบบ {name} (ส่งออกจาก ZW3D)", "",
                                                      "แบบ 2 มิติ (*.pdf *.png *.jpg *.jpeg *.dwg *.dxf)")
            if not path:
                return False
            self.model.drawing_files[name] = str(Path(path).resolve())
            self.model.source = "file"
            if not self.popup.isHidden() and self.popup.part_id == part_id:
                self.show_part_card(part, keep_edits=True)
            self.state.notify(f"แนบไฟล์ของแบบ {name} แล้ว – ทุกชิ้นในแบบนี้เปิดไฟล์นี้ · กด บันทึก… เพื่อเก็บลงคู่มือประกอบ")
            if change:
                return True
            have = self.model.drawing_files[name]
        QDesktopServices.openUrl(QUrl.fromLocalFile(have))
        return True

    def select_part_row(self, row: int, more: bool = False) -> None:
        model = self.parts.selectionModel()
        index = self.parts.model().index(row, 0)
        model.select(index, (model.SelectionFlag.Toggle if more else model.SelectionFlag.ClearAndSelect)
                     | model.SelectionFlag.Rows)
        self.parts.scrollToItem(self.parts.item(row, 0))

    def set_paint(self, colour: str) -> None:
        """The colour of the body in all pictures ('' = white, '?' = the user picks one)."""
        if not self.model:
            return
        if colour == "?":
            picked = QColorDialog.getColor(QColor(self.model.paint or "#EDEFF1"), self, "สีตัวถัง")
            if not picked.isValid():
                self._show_paint()
                return
            colour = picked.name().upper()
        self.model.paint = colour
        self._show_paint()
        self.view.update()

    def _show_paint(self) -> None:
        paint = self.model.paint if self.model else ""
        at = self.paint.findData(paint)
        if at < 0:
            self.paint.insertItem(self.paint.count() - 1, f"สี {paint}", paint)
            at = self.paint.findData(paint)
        self.paint.setCurrentIndex(at)

    # ---- nuts, bolts, screws ------------------------------------------------
    def _bolts_clicked(self, on: bool) -> None:
        if on and self.model and not fixings.fixings(self.model):
            count = self.find_fixings()
            if not count:
                self.state.notify("อ่านจุดยึดจากแบบนี้ไม่ได้ – ต้องเป็นโมเดลจริงจาก CAD (STEP / IGES) ที่เจาะรูไว้ในแบบ")
        self.popup.put_away()
        self._fill_parts()
        self._options_changed()

    def find_fixings(self) -> int:
        """Work out again which nuts, bolts and screws each point needs. What was confirmed or changed stays."""
        if not self.model or not any(p.shape == "mesh" and p.mesh for p in self.model.parts):
            return 0
        count = fixings.find(self.model, self.get_job())
        self._edited()
        if count:
            self.state.notify(f"พบจุดยึด {count} จุด จากรูในแบบ – ข้อเสนอ รอยืนยัน (แตะที่โบลต์ในภาพเพื่อดูและแก้)")
        return count

    def change_fixing(self, part_id: str, values: dict, all_same: bool) -> int:
        part = self.model.part(part_id) if self.model else None
        if part is None or not part.fix:
            return 0
        values, call = {k: v for k, v in values.items() if k != "call"}, values.get("call")
        count = fixings.change(self.model, part, all_same=all_same, **values)
        self.names.apply(self.model)  # another size: the name that goes with that one
        if call is not None:
            self.call_part(part.id, call)
        if torque_log.refresh(self.get_job(), self.model):  # another bolt, another range
            self.torque_saved.emit()
            self.progressed.emit()
        self._edited()
        self._describe(part)
        done = sum(p.fix["confirmed"] for p in fixings.fixings(self.model))
        self.state.notify(f"{'ยืนยัน' if values['confirmed'] else 'แก้'} {part.name} แล้ว {count} จุด · ยืนยันแล้ว {done} / {len(fixings.fixings(self.model))} จุด"
                          " – กด บันทึก… เพื่อเก็บลงไฟล์คู่มือประกอบ")
        return count

    def export_fixings(self, path: str = "") -> str:
        """The list of all fastening points as a workbook for RRS to confirm."""
        if not self.model or not (fixings.fixings(self.model) or self.find_fixings()):
            self.state.notify("อ่านจุดยึดจากแบบนี้ไม่ได้ – ต้องเป็นโมเดลจริงจาก CAD (STEP / IGES) ที่เจาะรูไว้ในแบบ")
            return ""
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "ตารางน็อต โบลต์ สกรู", f"จุดยึด_{self.get_job().job_no or 'ประกอบ'}.xlsx", "Excel (*.xlsx)")
        if path:
            try:
                n = fixings.to_xlsx(self.model, path)
            except OSError as e:
                QMessageBox.warning(self, "ตารางน็อต โบลต์ สกรู", f"บันทึกไม่ได้ (ไฟล์เปิดอยู่ใน Excel?)\n\n{e}")
                return ""
            self.state.notify(f"บันทึก {Path(path).name} แล้ว ({n} รายการ) – ช่องสีเหลืองให้ใส่สเปกจริงของ RRS")
        return path

    # ---- simulated pictures -------------------------------------------------
    def _studio_window(self) -> StudioDialog:
        if self.studio is None:
            self.studio = StudioDialog(self.over(), self.model, self.zooms)
            self.studio.form.names = self.names
            self.studio.changed.connect(self.change_fixing)
            self.studio.destroyed.connect(self._studio_gone)
        return self.studio

    def _studio_gone(self) -> None:
        self.studio = None

    def _close_studio(self) -> None:
        window, self.studio = getattr(self, "studio", None), None
        if window is not None:
            window.destroyed.disconnect(self._studio_gone)
            window.close()

    def open_studio(self, part_id: str) -> None:
        if self.model and self.model.part(part_id):
            window = self._studio_window()
            window.show_part(part_id)
            window.show()
            window.raise_()

    def open_studio_view(self) -> bool:
        """What the 3D view shows now, photographed."""
        self.view.stop_part()
        parts = self.view.shown_parts()
        if not parts:
            self.state.notify("ไม่มีชิ้นส่วนในภาพ")
            return False
        self.stop_play()
        step = f"ขั้นที่ {self.step} – {self.model.steps[self.step - 1].title}" if self.step else self.model.name
        window = self._studio_window()
        window.show_view(parts, self.view.yaw, self.view.pitch, step, self.model.paint, self.step)
        window.show()
        window.raise_()
        return True

    # ---- the chosen parts ---------------------------------------------------
    def _edited(self, keep_rows: bool = True, keep_card: bool = False) -> None:
        """The model was changed by hand: it stops following the job, and the table and the picture show it.
        An open detail card would show what the part was before: it is put away."""
        if not keep_card:
            self.popup.put_away()
        ids = {p.id for p in self.selected_parts()} if keep_rows else set()
        self.model.source = "file"
        self.view.sync_parts()
        self._fill_groups()
        self._fill_parts()
        selection = self.parts.selectionModel()
        selection.clearSelection()  # the rows were written again: choose the same parts once more
        for r in range(self.parts.rowCount()):
            if self.parts.item(r, 0).data(Qt.UserRole) in ids:
                selection.select(self.parts.model().index(r, 0), selection.SelectionFlag.Select | selection.SelectionFlag.Rows)
        self._show_note(self.model.note, self.model.problems())
        self.view.set_step(self.step or None, animate=False)
        self._show_step()

    def move_selected_to_step(self, step: int | None = None) -> int:
        parts, step = self.selected_parts(), self.step if step is None else step
        if not self.model or not parts:
            self.state.notify("เลือกชิ้นส่วนในตารางก่อน (Shift / Ctrl + คลิก เพื่อเลือกหลายชิ้น)")
            return 0
        if not 1 <= step <= len(self.model.steps):
            self.state.notify("ไปที่ขั้นที่ต้องการก่อน (ถัดไป ▶) แล้วกด ย้ายมาขั้นนี้")
            return 0
        for p in parts:
            p.step = step
        self._edited()
        self.state.notify(f"ย้าย {len(parts)} ชิ้นมาขั้นที่ {step} “{self.model.steps[step - 1].title}”")
        return len(parts)

    def set_group_selected(self, name: str | None = None) -> int:
        parts = self.selected_parts()
        if not self.model or not parts:
            self.state.notify("เลือกชิ้นส่วนในตารางก่อน")
            return 0
        if name is None:
            name, ok = QInputDialog.getItem(self, "ตั้งกลุ่ม", f"กลุ่มของ {len(parts)} ชิ้นที่เลือก",
                                            [g for g in self.model.groups() if g != a3.REF_GROUP], 0, True)
            if not ok:
                return 0
        name = name.strip()
        if not name or name == a3.REF_GROUP:
            return 0
        for p in parts:
            p.group = name
        self._edited()
        self.state.notify(f"ตั้งกลุ่ม “{name}” ให้ {len(parts)} ชิ้น")
        return len(parts)

    def set_explode_selected(self) -> int:
        parts = self.selected_parts()
        if not self.model or not parts:
            self.state.notify("เลือกชิ้นส่วนในตารางก่อน")
            return 0
        a3.set_explode(parts, self.explode_dir.currentText(), float(self.explode_dist.value()))
        self.model.source = "file"
        if self.explode.value() < 50:  # show what was set
            self.explode.setValue(100)
        self.view.update()
        self.state.notify(f"ตั้งทิศแยกชิ้น {self.explode_dir.currentText()} {self.explode_dist.value()} มม. ให้ {len(parts)} ชิ้น")
        return len(parts)

    def _describe(self, part: a3.Part3D | None) -> None:
        if part is None:
            self.part_info.setText("คลิกชิ้นส่วนในภาพหรือในตารางเพื่อดูรายละเอียด · ดับเบิลคลิกในภาพเพื่อซูมเข้า")
            return
        lo, hi = part.bounds()
        where = f"ตำแหน่ง X {lo[0]:.0f}–{hi[0]:.0f} · Y {lo[1]:.0f}–{hi[1]:.0f} · Z {lo[2]:.0f}–{hi[2]:.0f} มม."
        step = f"ขั้นที่ {part.step}" if part.step else "ของรถ (อ้างอิง)"
        call = shop_names.call_of(part)
        self.part_info.setText(" · ".join(x for x in (f"<b>{part.name}</b>", f"<span style='color:{theme.c('#1F5FA8')}'>ช่างเรียก: <b>{call}</b></span>" if call else "", part.size, part.part_no, f"กลุ่ม {part.group}",
                                                      step, where, part.note) if x))

    def _group_changed(self) -> None:
        group = self.groups.currentData()
        if not self.model:
            return
        self.view.hidden_groups = {g for g in self.model.groups() if group and g not in (group, a3.REF_GROUP)}
        self._options_changed()
        self.view.fit([p for p in self.model.parts if p.group == group] if group else None)

    def _options_changed(self) -> None:
        self.view.show_labels = self.labels.isChecked()
        self.view.ghost_later = self.ghost.isChecked()
        self.view.real_colours = self.painted.isChecked()
        if self.vehicle.isChecked():
            self.view.hidden_groups.discard(a3.REF_GROUP)
        else:
            self.view.hidden_groups.add(a3.REF_GROUP)
        chosen = self.groups.currentData()  # the group that is looked at by itself
        if self.bolts.isChecked() and chosen in (None, fixings.GROUP):
            self.view.hidden_groups.discard(fixings.GROUP)
        else:
            self.view.hidden_groups.add(fixings.GROUP)
        self.view.update()

    # ---- steps ------------------------------------------------------------
    def go(self, step: int, animate: bool = True) -> None:
        if not self.model:
            return
        self.step = min(max(step, 0), len(self.model.steps))
        self.popup.put_away()  # the part of the card may not be in the picture of this step
        self.view.set_step(self.step or None, animate=animate)
        self._show_step()

    def zoom_step(self) -> None:
        if self.model and self.step:
            self.view.zoom_to([p.id for p in self.model.parts_of_step(self.step)])

    def _record_key(self, step: int) -> str:
        return f"asm:{step}"

    def shown_model(self) -> a3.AssemblyModel | None:
        """The model as it is now, without having one built or read for this question."""
        return self._model

    def made(self) -> tuple[int, int]:
        """(steps that are done, steps) of the model as it is now."""
        count, record = len(self._model.steps) if self._model else 0, self.get_job().record
        return sum(bool(record.get(self._record_key(n), {}).get("done")) for n in range(1, count + 1)), count

    def step_list(self) -> list[a3.Step]:
        """The steps of the model that is shown, or of the one that will be shown when this tab is opened."""
        if self._model is not None and not self._waiting:
            return self._model.steps
        product = self.get_job().product
        kind = im.PRODUCTS[product].kind if product in im.PRODUCTS else ""
        if kind == "tipper":
            return a3.dump_sequence()
        return z3_model.trailer_sequence() if kind == "trailer" else a3.tray_sequence() if kind == "tray" else []

    def show_step(self, step: int) -> None:
        """From another tab: this step, as soon as the model is there."""
        if self.model is not None:
            self.go(step)
        elif self._opening:
            self._go_to = step

    def go_on(self, points: bool = False) -> None:
        """To the first step that is not done yet, or to the first bolt that nobody has confirmed."""
        if self.model is None:
            return
        if points:
            wait = next((p for p in fixings.fixings(self.model) if not p.fix["confirmed"]), None)
            if wait is not None:
                self.go(wait.step, animate=False)
                self.open_studio(wait.id)
            return
        done = self.done_steps()
        self.go(next((n for n in range(1, len(self.model.steps) + 1) if n not in done), 0))

    _go_to = 0  # the step that was asked for while the model was still being read

    def done_steps(self) -> set[int]:
        job = self.get_job()
        return {n for n in range(1, len(self.model.steps) + 1) if job.record.get(self._record_key(n), {}).get("done")} \
            if self.model else set()

    def _show_step(self) -> None:
        model, n = self.model, self.step
        self._loading = True
        total = len(model.steps) if model else 0
        step = model.steps[n - 1] if (model and 0 < n <= total) else None
        self.step_no.setText(f"ขั้นที่ {n} / {total}" + (f" · {step.phase}" if step.phase else "") if step
                             else f"ภาพรวม – {total} ขั้นตอน")
        self.step_title.setEnabled(step is not None)
        self.step_detail.setEnabled(step is not None)
        self.step_title.setText(step.title if step else "ชิ้นส่วนทั้งหมด")
        self.step_detail.setPlainText(step.detail if step else "กด ถัดไป ▶ เพื่อเริ่มขั้นที่ 1 หรือ ▶ เล่นทั้งหมด · "
                                      "เลื่อนแถบ แยกชิ้น เพื่อดูชิ้นส่วนแยกออกจากกัน")
        info = []
        if step:
            info += [f"<b>แรงขัน:</b> {step.torque}"] if step.torque else []
            info += [f"<b>เครื่องมือ:</b> {step.tools}"] if step.tools else []
            spanners = shop_names.tools_text(model.parts_of_step(n))
            info += [f"<b>เบอร์ที่ใช้:</b> {spanners}"] if spanners else []
            bolts = [p for p in model.parts_of_step(n) if torque_log.has_own(p)]
            got = [v for v in (torque_log.value_of(self.get_job(), model, p) for p in bolts) if v is not None] if self.get_job().torque else []
            info += [f"<b>แรงขันจริง:</b> วัดแล้ว {len(got)}/{len(bolts)} จุด ({min(got):g}–{max(got):g} Nm)"] if got else []
            info += [f"<b>จุดตรวจ:</b> {step.check}"] if step.check else []
            info += [f"<span style='color:{theme.c('#D64545')}'><b>⚠ {step.warning}</b></span>"] if step.warning else []
            info += [f"<span style='color:{theme.c('#6B7A90')}'>BEMM {step.ref}</span>"] if step.ref else []
            info += [f"<b>ชิ้นซื้อสำเร็จ:</b> {len(step.items)} รายการ (ในตารางด้านล่าง)"] if step.items else []
            info += [f"<span style='color:{theme.c('#6B7A90')}'>ขั้นนี้เป็นงาน / การตรวจ – ไม่มีชิ้นส่วนใหม่</span>"] if step.no_parts else []
        self.step_info.setText("<br>".join(info))
        self.info_box.updateGeometry()
        self.info_box.setVisible(not self.edit_btn.isChecked())
        self.editor.setEnabled(step is not None)
        for key, edit in self.step_fields.items():
            edit.setText(getattr(step, key) if step else "")
        self.items_edit.setText(a3.items_text(step.items) if step else "")
        self.media_btn.setEnabled(step is not None)
        self.media_btn.setText(f"วิดีโอ / รูป ({len(step.media)})…" if step and step.media else "วิดีโอ / รูป…")
        self._fill_step_list()
        done = self.done_steps()
        self.done.setEnabled(step is not None)
        self.done.setChecked(n in done)
        self.progress.setText(f"ประกอบแล้ว {len(done)} / {total} ขั้น" if model else "")
        self._loading = False
        if self.full is not None:
            self.full.show_step(self.step_no.text(), self.step_title.text())

    # ---- the parts of the step ---------------------------------------------
    def _fill_step_list(self) -> None:
        """The list of the step. A crowded step: one row per group with the colour and the words of its callout in
        the picture; the group that is looked at is open and shows its lines. Any other step: its lines, as always."""
        t, view, model = self.bom, self.view, self.model
        plan = view.plan() if (model and self.step) else None
        t.blockSignals(True)
        t.clearSpans()
        t.clearSelection()
        if plan is None:
            lines = model.bom(self.step or None) if model else []
            fill(t, [[b.no, b.name, b.call, b.qty, b.size, b.part_no] for b in lines] + self._bought_rows())
            for r in range(t.rowCount()):
                t.setRowHeight(r, t.verticalHeader().defaultSectionSize())
            t.blockSignals(False)
            return
        rows = []
        for g in plan.groups:
            rows.append(("g", g))
            if g in view.focus:
                rows += [("l", b) for b in plan.of_group[g]]
        t.setRowCount(len(rows))
        top = picked = None
        for r, (kind, value) in enumerate(rows):
            if kind == "g":
                is_open = value in view.focus
                head = QTableWidgetItem(f"{'▾' if is_open else '▸'}  {value}  ×{plan.pieces[value]}   ·   "
                                        f"{len(plan.of_group[value])} รายการ  {plan.span(value)}")
                colour = QColor(plan.colour[value])
                head.setIcon(self._swatch(colour))
                head.setData(Qt.UserRole, ("g", value))
                colour.setAlpha(60 if is_open else 26)
                head.setBackground(QBrush(colour))
                font = head.font()
                font.setBold(True)
                head.setFont(font)
                head.setFlags(head.flags() & ~Qt.ItemIsEditable)
                t.setItem(r, 0, head)
                t.setSpan(r, 0, 1, t.columnCount())
                t.setRowHeight(r, 36)  # for a finger
                if is_open and top is None:
                    top = r
            else:
                for c, v in enumerate([value.no, value.name, value.call, value.qty, value.size, value.part_no]):
                    item = QTableWidgetItem(str(v))
                    if isinstance(v, int):
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == 0:
                        item.setData(Qt.UserRole, ("l", value.no))
                    t.setItem(r, c, item)
                t.setRowHeight(r, 30)
                if value.no == view.picked_line:
                    t.selectRow(r)
                    picked = r
        for values in self._bought_rows():  # bought-in items under the groups, as in a plain step
            r = t.rowCount()
            t.setRowCount(r + 1)
            for c, v in enumerate(values):
                t.setItem(r, c, QTableWidgetItem(str(v)))
        t.blockSignals(False)
        self._list_fill = fill_no = self._list_fill + 1

        def scroll() -> None:  # once the table has taken its new rows in (rows, not items: it may be filled again first)
            if self._list_fill != fill_no:
                return
            if top is not None:  # the open group at the top: its lines can be read without scrolling
                t.scrollToItem(t.item(top, 0), QAbstractItemView.PositionAtTop)
            if picked is not None:
                t.scrollToItem(t.item(picked, 0), QAbstractItemView.EnsureVisible)

        QTimer.singleShot(0, scroll)

    def _bought_rows(self) -> list[list]:
        """The rows of the step's bought-in items (no CAD shape): 'ซ' in the number column, 'ระบุ' for an unknown count."""
        if not self.model or not 0 < self.step <= len(self.model.steps):
            return []
        return [["ซ", i["name"], "", i.get("qty") or "ระบุ", "ซื้อสำเร็จ (ไม่มีแบบ CAD)", ""]
                for i in self.model.steps[self.step - 1].items]

    @staticmethod
    def _swatch(colour: QColor) -> QIcon:
        pixmap = QPixmap(14, 14)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(0, 0, 14, 14, 3, 3)
        painter.end()
        return QIcon(pixmap)

    def _step_list_clicked(self, row: int, _column: int = 0) -> None:
        """A crowded step: a tap on a group opens it (its numbers in the picture; once more: all groups again), a tap
        on a line picks it in the picture."""
        item = self.bom.item(row, 0)
        kind, value = (item.data(Qt.UserRole) or ("", None)) if item else ("", None)
        plan = self.view.plan()
        if plan is None or not kind:
            return
        if kind == "g":
            self.view.set_focus(set() if self.view.focus == {value} else {value})
        else:
            self.view.set_focus({next(b.group for b in plan.lines if b.no == value)}, value)

    def _step_text_edited(self) -> None:
        if self._loading or not self.model or not 0 < self.step <= len(self.model.steps):
            return
        step = self.model.steps[self.step - 1]
        title, detail = self.step_title.text().strip(), self.step_detail.toPlainText().strip()
        if (title, detail) != (step.title, step.detail):
            step.title, step.detail = title or step.title, detail
            self.model.source = "file"

    def _edit_toggled(self, on: bool) -> None:
        self.editor.setVisible(on)
        self.info_box.setVisible(not on)
        if on and self.model and self.step == 0 and self.model.steps:
            self.go(1, animate=False)

    def _step_fields_edited(self) -> None:
        if self._loading or not self.model or not 0 < self.step <= len(self.model.steps):
            return
        step, changed = self.model.steps[self.step - 1], False
        for key, edit in self.step_fields.items():
            if getattr(step, key) != edit.text().strip():
                setattr(step, key, edit.text().strip())
                changed = True
        if changed:
            self.model.source = "file"
            self._show_step()

    def _media_menu(self) -> None:
        """The videos and photos of the step: open one, attach more, or take them away."""
        if not self.model or not 0 < self.step <= len(self.model.steps):
            return
        step = self.model.steps[self.step - 1]
        if not step.media:
            self.attach_step_media()
            return
        menu = QMenu(self)
        for i, path in enumerate(step.media):
            gone = "" if Path(path).is_file() else "  (ไม่พบไฟล์)"
            menu.addAction(("🖼 " if a3.is_photo(path) else "▶ ") + Path(path).name + gone).triggered.connect(
                lambda _c=False, i=i: self.open_step_media(i))
        menu.addSeparator()
        menu.addAction("แนบเพิ่ม…").triggered.connect(lambda: self.attach_step_media())
        menu.addAction("เอาออกทั้งหมด").triggered.connect(lambda: self.attach_step_media(clear=True))
        menu.exec(self.media_btn.mapToGlobal(self.media_btn.rect().bottomLeft()))

    def attach_step_media(self, paths: list[str] | None = None, clear: bool = False) -> int:
        """Videos / photos of the real work for the step on show. Returns how many the step has after."""
        if not self.model or not 0 < self.step <= len(self.model.steps):
            return 0
        step = self.model.steps[self.step - 1]
        if clear:
            step.media = []
        else:
            if paths is None:
                paths, _ = QFileDialog.getOpenFileNames(self, f"วิดีโอ / รูปงานจริงของขั้นที่ {self.step}", "", a3.MEDIA_FILTER)
            if not paths:
                return len(step.media)
            for path in (str(Path(x).resolve()) for x in paths):
                if path not in step.media:
                    step.media.append(path)
        self.model.source = "file"
        self._show_step()
        self.state.notify(f"ขั้นที่ {self.step} มีวิดีโอ / รูปงานจริง {len(step.media)} ไฟล์ – กด บันทึก… เพื่อเก็บลงคู่มือประกอบ")
        return len(step.media)

    def open_step_media(self, index: int) -> bool:
        if not self.model or not 0 < self.step <= len(self.model.steps):
            return False
        media = self.model.steps[self.step - 1].media
        if not 0 <= index < len(media) or not Path(media[index]).is_file():
            QMessageBox.warning(self, "วิดีโอ / รูปงานจริง", "ไม่พบไฟล์ – ย้ายหรือลบไปแล้ว แนบใหม่ได้ที่ปุ่มเดิม")
            return False
        QDesktopServices.openUrl(QUrl.fromLocalFile(media[index]))
        return True

    def _items_edited(self) -> None:
        if self._loading or not self.model or not 0 < self.step <= len(self.model.steps):
            return
        step = self.model.steps[self.step - 1]
        items = a3.parse_items(self.items_edit.text())
        if items != step.items:
            step.items = items
            self.model.source = "file"
            self._show_step()

    def _remap_done(self, moved: dict) -> None:
        """The done marks are kept by step number: they follow their steps when the order changes."""
        record = self.get_job().record
        old = {int(k[4:]): record.pop(k) for k in [k for k in record if k.startswith("asm:") and k[4:].isdigit()]}
        for n, mark in old.items():
            new = moved.get(n, n)
            if new is not None:
                record[self._record_key(new)] = mark

    def add_step(self, after: bool) -> int:
        if not self.model:
            return 0
        at = (self.step + 1 if after else max(self.step, 1)) if self.step else len(self.model.steps) + 1
        self._remap_done(a3.insert_step(self.model, at))
        self.step = at
        self._edited(keep_rows=True)
        self.step_title.setFocus()
        self.step_title.selectAll()
        return at

    def delete_step(self, ask: bool = True) -> bool:
        if not self.model or not 0 < self.step <= len(self.model.steps):
            return False
        if len(self.model.steps) < 2:
            self.state.notify("ต้องมีอย่างน้อย 1 ขั้น")
            return False
        n, parts = self.step, len(self.model.parts_of_step(self.step))
        heir = n - 1 if n > 1 else 2
        if ask and QMessageBox.question(self, "ลบขั้น", f"ลบขั้นที่ {n} “{self.model.steps[n - 1].title}” ?\n"
                                        f"ชิ้นส่วน {parts} ชิ้นจะย้ายไปขั้นที่ {heir}") != QMessageBox.Yes:
            return False
        self._remap_done(a3.remove_step(self.model, n))
        self.step = max(1, n - 1)
        self._edited()
        return True

    def shift_step(self, delta: int) -> bool:
        if not self.model:
            return False
        moved = a3.move_step(self.model, self.step, delta)
        if not moved:
            return False
        self._remap_done(moved)
        self.step += delta
        self._edited()
        return True

    def use_tray_sequence(self, ask: bool = True, levels: dict[str, str] | None = None) -> dict[str, int]:
        """The 13 steps of a flat tray in place of the steps of the model; the parts go to them by their names, their
        groups and (`levels`, from another file of the same assembly) the designer's levels. A model from a file also
        gets the groups the technician reads and names without misspellings and '_Mirror'."""
        if not self.model:
            return {}
        if ask and QMessageBox.question(
                self, "ลำดับ 13 ขั้น", "แทนขั้นทั้งหมดของโมเดลนี้ด้วยลำดับประกอบกระบะพื้นเรียบ 13 ขั้นของ RRS?\n\n"
                "• งานบนจิ๊ก 4 ขั้น → ยกขึ้นรถ 2 ขั้น → งานบนรถ 7 ขั้น – แก้ได้หลังจากนี้\n"
                "• ชิ้นส่วนถูกจัดเข้าขั้นตามชื่อชิ้นและชื่อกลุ่ม ทิศแยกชิ้นถูกตั้งใหม่ เครื่องหมาย “ประกอบเสร็จ” ถูกล้าง\n"
                "• โมเดลที่นำเข้าจากไฟล์: ชื่อที่สะกดผิดถูกแก้ “_Mirror” เปลี่ยนเป็น ซ้าย / ขวา ตามตำแหน่งจริง "
                "(ชื่อในไฟล์เก็บไว้ในหมายเหตุของชิ้น)\n"
                f"• ชิ้นที่ชื่อไม่บอกว่าเป็นอะไรไปรวมที่ขั้น 4 ในกลุ่ม “{a3.UNSORTED_GROUP}”\n") != QMessageBox.Yes:
            return {}
        unsorted = len(a3.tray_unsorted(self.model, levels))
        imported = any(p.shape == "mesh" for p in self.model.parts)
        where = self._sorted_again(sequences.TRAY, levels) if imported else a3.apply_tray_sequence(self.model, self.get_job(), levels=levels)
        self._remap_done({n: None for n in range(1, 200)})
        self.step = 0
        self._edited(keep_rows=False)
        self.state.notify("ใช้ลำดับ 13 ขั้นแล้ว" + (f" · ยังไม่ได้จัด {unsorted} ชิ้น อยู่ที่ขั้น 4" if unsorted else ""))
        return where

    def use_dump_sequence(self, ask: bool = True) -> dict[str, int]:
        """The 15 steps of a dump body (a draft for RRS to confirm) in place of the steps of the model."""
        if not self.model:
            return {}
        if ask and QMessageBox.question(
                self, "ลำดับดั้มพ์ 15 ขั้น", "แทนขั้นทั้งหมดของโมเดลนี้ด้วยลำดับประกอบกระบะดั้มพ์ 15 ขั้น (ร่าง)?\n\n"
                "• ตัวกระบะบนจิ๊ก 4 ขั้น → โครงล่างบนจิ๊ก 1 ขั้น → ขึ้นรถ: โครงล่าง ชุดยก ตัวกระบะ 5 ขั้น → งานบนรถ 5 ขั้น\n"
                "• ชิ้นส่วนถูกจัดเข้าขั้นตามชื่อชิ้นและชื่อกลุ่ม ทิศแยกชิ้นถูกตั้งใหม่ เครื่องหมาย “ประกอบเสร็จ” ถูกล้าง\n"
                f"• ชิ้นที่ชื่อไม่บอกว่าเป็นอะไรไปรวมที่ขั้น 4 ในกลุ่ม “{a3.UNSORTED_GROUP}”\n") != QMessageBox.Yes:
            return {}
        unsorted = len(a3.dump_unsorted(self.model))
        imported = any(p.shape == "mesh" for p in self.model.parts)
        where = self._sorted_again(sequences.DUMP) if imported else a3.apply_dump_sequence(self.model, self.get_job())
        self._remap_done({n: None for n in range(1, 200)})
        self.step = 0
        self._edited(keep_rows=False)
        self.state.notify("ใช้ลำดับดั้มพ์ 15 ขั้นแล้ว" + (f" · ยังไม่ได้จัด {unsorted} ชิ้น อยู่ที่ขั้น 4" if unsorted else ""))
        return where

    def _sorted_again(self, kind: str, levels: dict[str, str] | None = None) -> dict[str, int]:
        """The steps of that kind of body on the model that is open. Returns {group: the step most of its parts went to}."""
        with waiting():
            sequences.sort_model(self.model, self.get_job(), kind, levels=levels)
        where: dict[str, dict[int, int]] = {}
        for p in (p for p in self.model.parts if p.group != a3.REF_GROUP and not p.fix):
            count = where.setdefault(p.group, {})
            count[p.step] = count.get(p.step, 0) + 1
        return {g: max(c, key=c.get) for g, c in where.items()}

    def adopt_levels(self, path: str = "") -> bool:
        """The same assembly from another file gives its groups to the parts that lie where its parts lie – the
        IGES of a tray has the designer's levels, the STEP has the names – and the 13 steps are put on again."""
        if not self.model:
            return False
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "รับกลุ่มจากไฟล์อื่น (ชุดประกอบเดียวกัน)", "",
                                                  "โมเดลชุดเดียวกัน (*.rrsasm *.json *.igs *.iges *.stp *.step)")
        if not path:
            return False
        if Path(path).suffix.lower() not in (".rrsasm", ".json"):
            return self.import_cad(path, use=lambda other: self._adopt(other, Path(path).name))
        try:
            other = a3.AssemblyModel.load(path)
        except (OSError, ValueError, TypeError) as e:
            QMessageBox.warning(self, "รับกลุ่มจากไฟล์อื่น", f"อ่านไฟล์ไม่ได้: {e}")
            return False
        return self._adopt(other, Path(path).name)

    def _adopt(self, other: a3.AssemblyModel, name: str) -> bool:
        levels = a3.adopt_groups(self.model, other)
        if not levels:
            QMessageBox.warning(self, "รับกลุ่มจากไฟล์อื่น", f"ไม่พบชิ้นของ {name} ที่อยู่ตำแหน่งเดียวกับชิ้นในโมเดลนี้\n\n"
                                "ต้องเป็นชุดประกอบเดียวกัน ส่งออกจากไฟล์เดียวกัน พิกัดและหน่วยเดียวกัน")
            return False
        total = len([p for p in self.model.parts if p.group != a3.REF_GROUP])
        unsorted = len(a3.tray_unsorted(self.model, levels))
        self.use_tray_sequence(ask=False, levels=levels)
        self.state.notify(f"รับกลุ่มจาก {name}: ตรงกัน {len(levels)} จาก {total} ชิ้น · จัดเข้าลำดับ 13 ขั้นแล้ว"
                          + (f" · ยังไม่ได้จัด {unsorted} ชิ้น (ขั้น 4)" if unsorted else ""))
        return True

    def _done_toggled(self, checked: bool) -> None:
        if self._loading or not self.step:
            return
        im.mark(self.get_job(), self._record_key(self.step), done=checked, by=getattr(self.state.actor, "name", ""))
        self.progressed.emit()
        self.progress.setText(f"ประกอบแล้ว {len(self.done_steps())} / {len(self.model.steps)} ขั้น")

    # ---- demonstration ----------------------------------------------------
    def play_part(self, part_id: str = "") -> bool:
        """Show how one part is fitted - the one given, else the one selected in the picture or in the table: it
        travels to its place in the big picture, with its way (the direction) and its place marked. Again: once more."""
        if not self.model:
            return False
        chosen = self.selected_parts()
        part = self.model.part(part_id or self.view.selected) or (chosen[0] if chosen else None)
        if part is None:
            self.state.notify("เลือกชิ้นส่วนก่อน – คลิกชิ้นในภาพหรือแถวในตาราง แล้วกด ▶ ชิ้นที่เลือก")
            return False
        if part.step == 0:
            self.state.notify(f"{part.name} เป็นชิ้นของรถ (อ้างอิง) – ไม่ต้องประกอบ")
            return False
        self.stop_play()
        if not self.view.play_part(part.id):
            return False
        self._card_out_of_the_way()
        travel = self.view.travel_of(part)
        self.state.notify(f"เล่น {part.name}: {self.view.way_in(travel)} {float((travel ** 2).sum()) ** 0.5:,.0f} มม. "
                          f"→ ตำแหน่งติดตั้ง (ขั้นที่ {part.step})")
        return True

    def _card_out_of_the_way(self) -> None:
        """The detail card must not lie over the way of the part that is played: it moves beside the way - over the
        panels next to the picture when the picture itself has no room (unless the user put the card somewhere
        himself)."""
        popup, view = self.popup, self.view
        if popup.isHidden() or popup.is_pinned() or not view._solo:
            return
        view.repaint()  # the way is drawn: where is it?
        if view.way is None:
            return
        _id, a, b, _m = view.way
        host = popup.parentWidget()
        origin = view.mapTo(host, view.rect().topLeft()) if host is not view else view.rect().topLeft()
        x0, x1 = sorted((a.x() + origin.x(), b.x() + origin.x()))
        y0, y1 = sorted((a.y() + origin.y(), b.y() + origin.y()))
        x0, y0, x1, y1 = x0 - 60, y0 - 60, x1 + 60, y1 + 60  # the part itself is wider than the line of its way
        card = popup.geometry()
        cw, ch = card.width(), card.height()
        max_x, max_y = max(8, host.width() - cw - 8), max(8, host.height() - ch - 8)

        def over(x: float, y: float) -> float:
            return max(0.0, min(x + cw, x1) - max(x, x0)) * max(0.0, min(y + ch, y1) - max(y, y0))

        if not over(card.left(), card.top()):
            return
        top = min(max(card.top(), 8), max_y)
        # at the edge of the picture when that is clear of the way, else farther out, over the panel beside it
        right = max(x1 + 8, origin.x() + view.width() - cw - 8)
        left = min(x0 - cw - 8, origin.x() + 8)
        spots = [(min(max(right, 8), max_x), top), (min(max(left, 8), max_x), top),
                 (min(max(card.left(), 8), max_x), min(max(y1 + 8, 8), max_y)),
                 (min(max(card.left(), 8), max_x), min(max(y0 - ch - 8, 8), max_y))]
        x, y = min(spots, key=lambda spot: over(*spot))  # beside the way; the first one when several are clear
        popup.move(int(x), int(y))

    def toggle_play(self) -> None:
        if self._playing:
            self.stop_play()
        elif self.model and self.model.steps:
            self._playing = True
            self._play_words("■ หยุด")
            self.go(1 if self.step >= len(self.model.steps) or self.step == 0 else self.step + 1)

    def stop_play(self) -> None:
        self._playing = False
        self._play_timer.stop()
        self._play_words("▶ เล่นทั้งหมด")

    def _play_words(self, text: str) -> None:
        self.play_btn.setText(text)
        if self.full is not None:
            self.full.play.setText(text)

    def _animation_done(self) -> None:
        if self._playing:
            self._play_timer.start(1100)

    def _play_next(self) -> None:
        if not self._playing or not self.model:
            return
        if self.step >= len(self.model.steps):
            self.stop_play()
        else:
            self.go(self.step + 1)

    # ---- files ------------------------------------------------------------
    def import_files(self, paths: list[str] | None = None) -> a3.AssemblyModel | None:
        """Whatever was chosen or dropped: CAD files, meshes, archives, folders. What cannot be opened gets an answer that
        helps. Returns the model when it was read at once (a small mesh)."""
        if paths is None:
            paths, _ = QFileDialog.getOpenFileNames(self, "เลือกโมเดล 3 มิติจาก CAD", "", intake.FILTER)
        if not paths:
            return None
        if self._cad_busy:
            self.state.notify(f"กำลังนำเข้า {self._cad_busy} อยู่ – รอให้เสร็จก่อน")
            return None
        if any(Path(p).suffix.lower() in intake.PACKED or Path(p).is_dir() for p in paths):
            self._cad_busy, note = Path(paths[0]).name, self.note.text()
            self.note.setText(f"กำลังแตกไฟล์ {self._cad_busy} …")

            def got(batch: intake.Intake) -> None:
                self._cad_busy = ""
                self.note.setText(note)
                self._import_batch(batch, Path(paths[0]).name)

            def failed(message: str) -> None:
                self._cad_busy = ""
                self.note.setText(note)
                QMessageBox.warning(self, "นำเข้าโมเดล", f"เปิด {Path(paths[0]).name} ไม่ได้\n\n{message}")

            run_async(intake.gather, got, failed, paths)
            return None
        return self._import_batch(intake.gather(paths))

    def _import_batch(self, batch: intake.Intake, packed: str = "") -> a3.AssemblyModel | None:
        """The best of what there is: a manual of this program, real CAD shapes, a ZW3D file, triangles."""
        if not batch.any():
            batch.done()
            QMessageBox.warning(self, "นำเข้าโมเดล", "\n\n".join(batch.said[:6]) or "ไม่พบไฟล์โมเดล 3 มิติ")
            return None
        if batch.said:
            self.state.notify(batch.said[0])
        if batch.own:
            self.open_model(str(batch.own[0]))
        elif batch.cad:
            left = len(batch.cad) - 1 + len(batch.z3) + len(batch.mesh)
            if self.import_cad(str(batch.cad[0]), ignored=left, over=batch.done):
                return None
        elif batch.z3:
            if self.import_z3(str(batch.z3[0]), ignored=len(batch.z3) - 1 + len(batch.mesh), over=batch.done):
                return None
        else:
            return self._import_mesh([str(p) for p in batch.mesh], batch.done, packed)
        batch.done()
        return None

    def _import_mesh(self, paths: list[str], over, packed: str = "") -> a3.AssemblyModel | None:
        """OBJ, STL, 3MF, PLY, GLB: small ones at once, large ones on a worker."""
        job, name = self.get_job(), packed or Path(paths[0]).name + (f" + {len(paths) - 1} ไฟล์" if len(paths) > 1 else "")

        def read() -> tuple:
            model = a3.model_from_files(paths)
            return model, sequences.sort_model(model, job), prepare(model)

        def done(got: tuple) -> None:
            over()
            self._cad_busy = ""
            model, made, ready = got
            self.set_model(model, ready=ready)
            self.state.notify(self._imported(model, made, name) + " · เก็บไว้ใช้ทุกงานได้ที่ ★ แบบประจำ")

        def failed(message: str) -> None:
            over()
            self._cad_busy = ""
            self.note.setText(note)
            QMessageBox.warning(self, "นำเข้าโมเดล", f"อ่านไฟล์ไม่ได้: {message}")

        note = self.note.text()
        if sum(Path(p).stat().st_size for p in paths) > MESH_AT_ONCE:
            self._cad_busy = name
            self.note.setText(f"กำลังอ่าน {name} …")
            run_async(read, done, failed)
            return None
        try:
            got = read()
        except (OSError, ValueError, IndexError, struct_error, MemoryError) as e:
            failed(str(e) or type(e).__name__)
            return None
        done(got)
        return got[0]

    @staticmethod
    def _imported(model: a3.AssemblyModel, made: sequences.Sorted, name: str, product: str = "") -> str:
        """What was read, what was made of it, and what a person can still do."""
        count = sum(p.step > 0 and not p.fix for p in model.parts)
        return (f"นำเข้า {name}: {count} ชิ้น {a3.face_count(model):,} หน้า · {len(model.steps)} {'ขั้น' if made.title or made.changes else 'กลุ่ม/ขั้น'}"
                + (f" ({made.title} จัดตามชื่อชิ้นและกลุ่ม" + (f" · ยังไม่ได้จัด {made.unsorted} ชิ้น" if made.unsorted else "") + ")" if made.title else "")
                + (f" · รับชื่อ ขั้น และสิ่งที่แก้ไว้จากแบบก่อน ({made.changes.text() or 'ชิ้นเหมือนเดิมทุกชิ้น'})" if made.changes else "")
                + (f" · ★ เก็บเป็นแบบประจำของ {im.PRODUCTS[product].name} แล้ว" if product in im.PRODUCTS else "")
                + (f" · จุดยึด {made.points} จุด (น็อต โบลต์ สกรู ที่เสนอ รอยืนยัน)" if made.points else "")
                + " – แก้ชื่อ กลุ่ม และขั้นในตารางได้")

    def import_z3(self, path: str, ignored: int = 0, over=None) -> bool:
        """A ZW3D file: its parts as boxes where the file places them, the design's faults in the note. Read on a
        worker thread (a big assembly takes a few seconds). `over`: called when the file is no longer needed."""
        if self._cad_busy:
            self.state.notify(f"กำลังนำเข้า {self._cad_busy} อยู่ – รอให้เสร็จก่อน")
            return False
        shapes = next((p for ext in (".stp", ".step", ".STP", ".STEP") if (p := Path(path).with_suffix(ext)).is_file()), None)
        if shapes and cad_import.have_ocp() and QMessageBox.question(
                self, "นำเข้าโมเดล", f"พบ {shapes.name} ชื่อเดียวกันในโฟลเดอร์นี้\n\nไฟล์ .Z3 ไม่มีรูปทรง ทุกชิ้นจะเป็นกล่อง – "
                "ไฟล์ STEP มีรูปทรงจริง ได้ภาพละเอียดสมจริงและจุดยึดครบ\n\nเปิดไฟล์ STEP แทน?") == QMessageBox.Yes:
            return self.import_cad(str(shapes), over=over)
        name, note = Path(path).name, self.note.text()
        self._cad_busy = name
        self.note.setText(f"กำลังอ่านไฟล์ ZW3D {name} …")
        if ignored:
            self.state.notify(f"นำเข้าไฟล์ CAD ได้ครั้งละ 1 ไฟล์ – ใช้ {name} (อีก {ignored} ไฟล์ไม่ได้นำเข้า)")

        def done(got) -> None:
            self._cad_busy = ""
            if over:
                over()
            model, check = got
            self.set_model(model)
            warn = len(check.lines())
            self.state.notify(f"เปิด {name}: {len(model.parts)} ชิ้น · {len(model.steps)} ขั้น – ไฟล์ .Z3 ไม่มีรูปทรง ชิ้นจึงเป็นกล่อง ถ้าต้องการภาพละเอียดสมจริงให้ส่งออก STEP จาก ZW3D แล้วนำเข้าไฟล์นั้น"
                              + (f" · คำเตือนของแบบ {warn} ข้อ – ชี้เมาส์ที่บันทึกใต้ชื่อโมเดลเพื่อดู" if warn else ""))

        def failed(message: str) -> None:
            self._cad_busy = ""
            if over:
                over()
            self.note.setText(note)
            QMessageBox.warning(self, "นำเข้าโมเดล", f"เปิด {name} ไม่ได้\n\n{message}")

        run_async(z3_model.model_from_z3, done, failed, path)
        return True

    def import_cad(self, path: str, ignored: int = 0, use=None, over=None) -> bool:
        """STEP / IGES: read by OpenCascade behind a worker thread (in a child process, see `read_cad_isolated`),
        so that a file of hundreds of MB does not freeze the window; the note shows how far it is. A file that was read
        before is there again in seconds. With `use` the model that was read goes to that function and the model on the
        page stays. `over`: called when the file is no longer needed."""
        if self._cad_busy:
            self.state.notify(f"กำลังนำเข้า {self._cad_busy} อยู่ – รอให้เสร็จก่อน")
            return False
        if not cad_import.have_ocp():
            QMessageBox.warning(self, "นำเข้าโมเดล", cad_import.INSTALL_HINT)
            return False
        self.keep_changes()  # what was typed on the model that may be the one before this drawing
        name, note = Path(path).name, self.note.text()
        self._cad_busy, self._cad_stage, self._cad_started = name, ("เริ่มอ่านไฟล์", 0.0), time.monotonic()
        self._show_cad_progress()
        self._cad_timer.start()
        if ignored:
            self.state.notify(f"นำเข้าไฟล์ CAD ได้ครั้งละ 1 ไฟล์ – ใช้ {name} (อีก {ignored} ไฟล์ไม่ได้นำเข้า)")

        def finish() -> None:
            self._cad_busy = ""
            self._cad_timer.stop()
            if over:
                over()

        job, tell = self.get_job(), self._cad_progress.changed.emit

        def read() -> tuple:
            model = self._read(path, name, tell)
            if use is not None:
                return model, None, None, None
            tell("เทียบกับแบบที่เก็บไว้", 0.95)
            kind = sequences.kind_of(model)
            whose = owner_of(self.library, kind, name, model, job.product)
            tell("จัดลำดับ ทิศประกอบ และหาจุดยึด", 0.96)
            made = sequences.sort_model(model, job, kind, decided=self.library.decided(whose.product) if whose.sure else (), before=whose.before)
            tell("เตรียมภาพ 3 มิติ", 0.98)
            return model, made, prepare(model), whose

        def done(got: tuple) -> None:
            finish()
            model, made, ready, whose = got
            if use is not None:
                self.note.setText(note)
                use(model)
                return
            self.set_model(model, ready=ready)
            product = self._settle(whose, made.kind, name)
            self.state.notify(self._imported(model, made, name, product))
            if made.changes and made.changes.any():
                self.pick_parts([p.id for p in made.changes.added] + [new.id for _old, new in made.changes.changed])

        def failed(message: str) -> None:
            finish()
            self.note.setText(note)
            QMessageBox.warning(self, "นำเข้าโมเดล", f"นำเข้า {name} ไม่ได้\n\n{message}")

        run_async(read, done, failed)
        return True

    def _read(self, path: str, name: str, tell) -> a3.AssemblyModel:
        """On the worker: the file as it is, from the store when the very same file was read before."""
        key = self.before.key(path)
        model = self.before.get(key)
        if model is not None:
            tell("เคยอ่านไฟล์นี้แล้ว – ใช้ที่เก็บไว้", 0.9)
            return model
        start = time.monotonic()
        model = cad_import.read_cad_isolated(path, progress=tell)
        if time.monotonic() - start > WORTH_KEEPING:
            tell("เก็บไว้ให้เปิดเร็วครั้งหน้า", 0.94)
            self.before.put(key, model, name)
        return model

    # ---- whose drawing it is
    def _settle(self, whose: Whose, kind: str, file: str) -> str:
        """The model that was just read becomes the standard one of its product. Where it is not clear which that is, the user
        says so. Returns the product ('' = it is only looked at)."""
        product, asked = whose.product, not whose.sure
        if asked:
            few = sum(p.step > 0 and not p.fix for p in self._model.parts) < FEW_PARTS
            product = "" if few and not kind else self.ask_whose(whose, kind, file)
            if not product:
                return ""
        if self.get_job().product != product:
            self._change_job(product, file, asked)
        # a job that stays what it is: the model is kept for its own product all the same
        self._keep_as(product, file, on_screen=self.get_job().product == product)
        return product

    def _change_job(self, product: str, file: str, asked: bool) -> None:
        """The job is made one of this product: after a question, unless the user has just said so and nothing is done yet."""
        job = self.get_job()
        wanted, now = im.PRODUCTS[product].name, job.product_spec.name
        if not (asked and not job.record) and QMessageBox.question(
                self, "นำเข้าโมเดล", f"{file} เป็น{wanted}\nแต่งานนี้เลือกผลิตภัณฑ์เป็น {now}\n\nเปลี่ยนผลิตภัณฑ์ของงานนี้ให้ตรงกับแบบ? "
                "(ผลตรวจรถและขั้นตอนติดตั้งจะเป็นของผลิตภัณฑ์นั้น)") != QMessageBox.Yes:
            return
        self._standard = product  # it is on the screen already
        self.product_wanted.emit(product)

    def ask_whose(self, whose: Whose, kind: str, file: str) -> str:
        """A question only a person can answer: is it one of the products that are there, or a new one?"""
        want, model = catalogue.OF_SEQUENCE.get(kind, ""), self._model
        kept = {k: self.library.about(k) for k in im.PRODUCTS}
        choices = [(p.key, f"แทนแบบประจำของ “{p.name}”" + (f"\nตอนนี้เป็น {kept[p.key].get('file') or kept[p.key].get('name', '')} · {kept[p.key].get('parts', 0):,} ชิ้น · {kept[p.key].get('at', '-')} (กลับไปใช้ได้)" if kept[p.key] else " (ยังไม่มีแบบ)"))
                   for p in im.PRODUCTS.values() if p.kind == want or not want and (kept[p.key] or catalogue.is_own(p.key))]
        size = catalogue.measure(model)
        count = sum(p.step > 0 and not p.fix for p in model.parts)
        what = f"{count:,} ชิ้น · ยาว {size.get('length', 0):,} × กว้าง {size.get('width', 0):,} × สูง {size.get('height', 0):,} มม." \
            + (f" · น้ำหนักประมาณ {size['mass']:,} กก." if size.get("mass") else "") \
            + (f" · รูปแบบเป็น{catalogue.KINDS[want]}" if want else " · ไม่ใช่กระบะดั้มพ์ พื้นเรียบ หรือหางลากแบบที่โปรแกรมรู้จัก")
        new = catalogue.draft(model, file, want)
        window = WhoseDialog(self.window(), file, what, choices, new, first=NEW)
        window.exec()
        answer, value = window.answer
        if answer == NEW:
            try:
                value = self.catalogue.put(value).key
            except OSError as e:
                self.state.notify(f"เพิ่มสินค้าใหม่ไม่ได้: {e}")
                return ""
            self.products_changed.emit()
            return value
        return value if answer == KEEP else ""

    def _keep_as(self, product: str, file: str, on_screen: bool = True) -> None:
        """Written on a worker while the model is looked at already. The model before it can be brought back."""
        model = self._model
        model.source = "file"
        if on_screen:
            self._standard, self._sample_of = product, ""
            self._opened_for = product
            self._show_standard()
        self._putting = True

        def put() -> None:
            self.library.put_aside(product)
            self.library.put(product, model, file)

        def over(_got) -> None:
            self._putting = False
            self.keep_changes()

        def failed(message: str) -> None:
            self._putting = False
            if self._standard == product and self._model is model:
                self._standard = ""
                self._show_standard()
            self.state.notify(f"เก็บแบบประจำไม่ได้: {message} – ใช้ปุ่ม บันทึก… เก็บเป็นไฟล์แทน")

        run_async(put, over, failed, quiet=True)

    def _show_standard(self) -> None:
        name, on = self._model.name if self._model else "", bool(self._standard)
        self.title.setText(f"★ {name}" if on else name)
        self.title.setToolTip("แบบประจำของผลิตภัณฑ์นี้ – การแก้ไขบันทึกอัตโนมัติ" if on else "")
        self.standard_btn.setText("★ แบบประจำ ✓" if on else "★ แบบประจำ")

    def save_as_new(self, product=None) -> str:
        """The model on the screen starts a product of its own. `product`: filled in already (no question)."""
        if self._model is None:
            return ""
        if product is None:
            window = ProductDialog(self.window(), self.catalogue, None, self._model)
            window.form.show_product(catalogue.draft(self._model, self._model.name))
            if window.exec() != ProductDialog.Accepted or window.saved is None:
                return ""
            product = window.saved
        else:
            product = self.catalogue.put(product)
        self.products_changed.emit()
        self._standard = product.key
        self.product_wanted.emit(product.key)
        self._keep_as(product.key, self._model.name)
        self.state.notify(f"เพิ่ม “{product.name}” และเก็บโมเดลนี้เป็นแบบประจำแล้ว")
        return product.key

    def forget(self, product: str) -> None:
        """The product is gone, and its model with it."""
        if self._standard == product:
            self._standard = ""
        self._opened_for, self._key = "", None

    def bring_back(self) -> None:
        """The standard model as it was before the last import."""
        product = self.get_job().product
        self._standard = ""
        try:
            self.library.bring_back(product)
        except OSError as e:
            self.state.notify(f"กลับไปใช้แบบก่อนหน้าไม่ได้: {e}")
            return
        self._back_to_standard()

    def pick_parts(self, ids: list[str]) -> None:
        """These rows of the table chosen, and marked in the picture."""
        wanted, model = set(ids), self.parts.selectionModel()
        self.parts.blockSignals(True)
        model.clearSelection()
        first = None
        for r in range(self.parts.rowCount()):
            if self.parts.item(r, 0).data(Qt.UserRole) in wanted:
                first = r if first is None else first
                model.select(self.parts.model().index(r, 0), model.SelectionFlag.Select | model.SelectionFlag.Rows)
        self.parts.blockSignals(False)
        if first is not None:
            self.parts.scrollToItem(self.parts.item(first, 0))
        self._part_row_selected()

    def _cad_progressed(self, stage: str, fraction: float) -> None:
        self._cad_stage = (stage, fraction)
        self._show_cad_progress()

    def _show_cad_progress(self) -> None:
        if not self._cad_busy:
            return
        stage, fraction = self._cad_stage
        spent = int(time.monotonic() - self._cad_started)
        self.note.setText(f"กำลังนำเข้า {self._cad_busy} – {stage} {fraction:.0%} · ผ่านไป {spent // 60}:{spent % 60:02d} นาที "
                          "(ไฟล์ใหญ่ใช้เวลาหลายนาที ระหว่างนี้ใช้งานหน้าต่างอื่นต่อได้)")

    def swap_up(self) -> None:
        if self.model:
            self._close_studio()
            a3.swap_up_axis(self.model)
            self.view.set_model(self.model)

    def open_model(self, path: str = "") -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "เปิดคู่มือประกอบ", "", "คู่มือประกอบ 3 มิติ (*.rrsasm *.json)")
        if not path:
            return
        try:
            with waiting():
                model = a3.AssemblyModel.load(path)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            QMessageBox.warning(self, "เปิดคู่มือประกอบ", f"อ่านไฟล์ไม่ได้: {e}")
            return
        model.source = "file"
        self.set_model(model)
        self.state.notify(f"เปิด {Path(path).name} แล้ว")

    def save_model(self, path: str = "") -> str:
        if not self.model:
            return ""
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "บันทึกคู่มือประกอบ", f"{self.get_job().job_no or 'ประกอบ'}.rrsasm",
                                                  "คู่มือประกอบ 3 มิติ (*.rrsasm)")
        if path:
            try:
                with waiting():
                    self.model.save(path)
            except OSError as e:
                QMessageBox.warning(self, "บันทึกคู่มือประกอบ", f"บันทึก {Path(path).name} ไม่ได้ – ตรวจที่ว่างและสิทธิ์เขียนของโฟลเดอร์\n\n{e}")
                return ""
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")
        return path

    _photographer: Photographer | None = None  # at work for the manual

    @staticmethod
    def _drop(images: dict) -> None:
        """The pictures of the steps are in the book, or not wanted any more."""
        for shots in images.values():
            folder = Path(shots if isinstance(shots, str) else shots[0][0]).parent
            if folder.name.startswith("rrs_asm_"):
                shutil.rmtree(folder, ignore_errors=True)
            return

    def _write_book(self, path: str, images: dict, cards: dict, zooms: dict, cover) -> None:
        job = self.get_job()
        files = {n: [(shots, [])] if isinstance(shots, str) else shots for n, shots in images.items()}
        book = Manual(self.model, job.product_spec.name, job.job_no, job.customer, job.vin, f"Ford Ranger Super Duty · {job.cab_spec.name}" if job.is_ford else job.vehicle_name, cover, files, zooms, cards,
                      self.done_steps(), {p.id: v for p in fixings.fixings(self.model) if (v := torque_log.value_of(job, self.model, p)) is not None} if job.torque else {})
        try:
            open(path, "ab").close()  # still open in a reader: Qt would write nothing and say nothing
            with waiting():
                pages = write_manual(book, path)
        except OSError as e:
            QMessageBox.warning(self, "คู่มือประกอบ PDF", f"บันทึก {Path(path).name} ไม่ได้ – ถ้าเปิดไฟล์นี้อยู่ให้ปิดก่อน\n\n{e}")
            return
        finally:
            self._drop(images)
        self.state.notify(f"บันทึก {Path(path).name} แล้ว ({len(images)} ขั้นตอน {pages} หน้า)")

    def _book_with_zooms(self, path: str, images: dict, quick: bool | None) -> None:
        """`quick`: None = the user is asked, when there is much to be made."""
        maker = Photographer(self, self.model, self.zooms)
        if maker.seconds() > 40 and quick is None:
            box = QMessageBox(QMessageBox.Question, "คู่มือประกอบ PDF", f"เล่มเต็มมีภาพซูมทุกจุดยึดและภาพหน้าปก – ต้องทำภาพอีก {len(maker.left)} ภาพ "
                              f"ประมาณ {max(1, round(maker.seconds() / 60))} นาที (ทำครั้งเดียว ครั้งต่อไปใช้ภาพเดิม)\nระหว่างนั้นใช้โปรแกรมต่อได้", parent=self)
            full = box.addButton("ทำเล่มเต็ม", QMessageBox.AcceptRole)
            fast = box.addButton("เล่มเร็ว ไม่มีภาพซูมที่ยังไม่ได้ทำ", QMessageBox.DestructiveRole)
            box.addButton("ยกเลิก", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() not in (full, fast):
                self._drop(images)
                maker.deleteLater()
                return
            quick = box.clickedButton() is fast
        if quick or not maker.left:
            self._write_book(path, images, maker.cards, maker.zooms, maker.cover)
            maker.deleteLater()
            return
        self._photographer = maker
        progress = QProgressDialog("กำลังทำภาพซูมจุดยึดสำหรับคู่มือ – ใช้โปรแกรมต่อได้", "ยกเลิก", 0, maker.count, self)
        progress.setWindowTitle("คู่มือประกอบ PDF")
        progress.setModal(False)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setMinimumDuration(0)
        progress.canceled.connect(maker.stop)

        def moved(done: int, count: int) -> None:
            progress.setValue(done)
            left = maker.seconds()
            progress.setLabelText(f"กำลังทำภาพซูมจุดยึดสำหรับคู่มือ {done} / {count} – เหลือประมาณ {f'{round(left / 60)} นาที' if left > 90 else f'{left} วินาที'}\nใช้โปรแกรมต่อได้")

        def finished(complete: bool) -> None:
            self._photographer = None
            progress.close()
            progress.deleteLater()
            if complete and self._model is maker.model:
                self._write_book(path, images, maker.cards, maker.zooms, maker.cover)
            else:
                self._drop(images)
                self.state.notify("ยกเลิกการทำคู่มือ PDF – ภาพที่ทำแล้วเก็บไว้ใช้ครั้งต่อไป")
            maker.deleteLater()

        maker.moved.connect(moved)
        maker.finished.connect(finished)
        maker.start()

    def _step_pictures(self, path: str) -> dict:
        """Step → its picture, or its pictures; the view is afterwards as it was."""
        keep = (self.step, self.view.yaw, self.view.pitch, self.view.zoom, self.view.target.copy(), self.view.explode)
        looked_at = (set(self.view.focus), self.view.picked_line)
        folder = Path(tempfile.mkdtemp(prefix="rrs_asm_")) if path.lower().endswith(".pdf") else Path(path).with_suffix("")
        folder.mkdir(parents=True, exist_ok=True)
        images = {}
        self.view.explode = 0.0
        def picture(name: str) -> str:
            file = folder / name
            self.view.render_image(1280, 800, fit=True, margin=0.7).save(str(file))
            return str(file) if path.lower().endswith(".pdf") else f"{folder.name}/{file.name}"

        for n in range(1, len(self.model.steps) + 1):
            self.view.set_step(n, animate=False)
            plan = self.view.plan()
            if plan is None:
                self.view._anim = 0.55
                images[n] = picture(f"step_{n:02d}.png")
                continue
            # a crowded step: all groups with their callouts, then its groups with their numbers - every part IN its
            # place (for forty small brackets the place is what the picture has to say)
            self.view._anim = 0.0
            pictures = [(picture(f"step_{n:02d}.png"), [])]
            for i, groups in enumerate(a3.pdf_pictures(plan), 1):
                self.view.focus = set(groups)
                pictures.append((picture(f"step_{n:02d}_{i}.png"), groups))
            self.view.focus = set()
            images[n] = pictures
        self.view._anim = 0.0
        self.step, self.view.yaw, self.view.pitch, self.view.zoom, self.view.target, self.view.explode = keep
        self.view.set_step(self.step or None, animate=False)
        self.view.set_focus(*looked_at, tell=False)
        return images

    def export_pdf(self, path: str = "", quick: bool | None = None) -> str:
        """Every step drawn with its parts a little before their place (the dashed line shows the way in). As a PDF: the book
        of `manual_pdf`, with every fastening point from close by unless `quick`; what is not made yet is made in the
        background, and the file is written when all is there."""
        if not self.model or not self.model.steps:
            return ""
        if self._photographer is not None:
            self.state.notify("กำลังทำคู่มือ PDF อยู่ – รอให้เสร็จก่อน")
            return ""
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "คู่มือประกอบ 3 มิติ", f"คู่มือประกอบ_{self.get_job().job_no or 'งานใหม่'}.pdf",
                                                  "PDF (*.pdf);;HTML (*.html)")
        if not path:
            return ""
        self.stop_play()
        self.state.notify(f"กำลังวาดภาพ {len(self.model.steps)} ขั้น …")
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        try:
            with waiting():
                images = self._step_pictures(path)
        except OSError as e:
            QMessageBox.warning(self, "คู่มือประกอบ PDF", f"เขียนภาพไม่ได้ – ตรวจที่ว่างของดิสก์\n\n{e}")
            return ""
        if path.lower().endswith(".pdf"):
            self._book_with_zooms(path, images, quick)
            return path
        Path(path).write_text(a3.render_steps_html(self.model, images, self.get_job().job_no, self.done_steps()), encoding="utf-8")
        self.state.notify(f"บันทึก {Path(path).name} แล้ว ({len(images)} ขั้นตอน)")
        return path

