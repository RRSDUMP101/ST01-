"""คู่มือการประกอบและติดตั้ง: ข้อมูลงาน → ผลตรวจกับคู่มือรถ (Ford: BEMM) → ขั้นตอนติดตั้ง (เช็กลิสต์) → ใบขั้นตอนพิมพ์ได้."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QFrame, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from ...core import fixings, torque_log
from ...core import install_manual as im
from ...core.catalogue import Catalogue, is_own
from ...core.job_shelf import JobShelf, new_id, worth_keeping
from ...core.shop_names import WRENCH
from .. import theme
from ..products_dialog import ProductDialog
from ..state import AppState
from ..widgets import PageHeader, StatusChipRow, button, fill, table
from .assembly3d import AssemblyTab
from .z3_files import Z3Tab

# field of InstallJob → (label, kind, (min, max), suffix) – kind: int · float · bool · text · combo name
FORM = {
    "งาน & รถ": [
        ("job_no", "เลขที่งาน / SO", "text"), ("customer", "ลูกค้า", "text"), ("vin", "VIN", "text"),
        ("cab", "รถ", "cab"), ("vehicle", "ยี่ห้อ / รุ่นรถ", "text"), ("product", "ผลิตภัณฑ์ RRS", "product"),
        ("tub_removed", "ถอดกระบะ/ไฟท้ายเดิม (Cab-Chassis)", "bool"),
        ("parking_sensors", "มีเซนเซอร์ถอย", "bool"), ("aux_battery", "ติดแบตเตอรี่สำรอง", "bool"),
    ],
    "ขนาดตัวถัง (มม.)": [
        ("body_length", "ยาว", "int", (0, 7000)), ("body_width", "กว้าง", "int", (0, 3000)),
        ("body_height", "สูงเหนือหลังแชสซี", "int", (0, 4000)), ("cab_gap", "ช่องห่างหลังเก๋ง", "int", (0, 500)),
        ("cab_top_gap", "ช่องห่างเหนือหลังคาเก๋ง", "int", (0, 500)),
    ],
    "น้ำหนัก & จุด CG": [
        ("body_mass", "น้ำหนักตัวถัง (กก.)", "float", (0, 5000)), ("payload", "น้ำหนักบรรทุก (กก.)", "float", (0, 5000)),
        ("cg_x", "CG หลังศูนย์เพลาหน้า (มม.)", "int", (0, 7000)), ("cg_z", "CG สูงเหนือแชสซี (มม.)", "int", (0, 3000)),
        ("cg_y", "CG เยื้องข้าง (มม.)", "int", (-1000, 1000)),
        ("kerb_front", "ชั่งรถเปล่า เพลาหน้า (กก.)", "float", (0, 5000)),
        ("kerb_rear", "ชั่งรถเปล่า เพลาหลัง (กก.)", "float", (0, 5000)), ("passengers", "ผู้โดยสาร (คน)", "int", (0, 5)),
    ],
    "การยึด": [
        ("bolt_size", "ขนาดสลักยึดแท่น", "bolt_size"), ("bolt_grade", "เกรดสลัก", "bolt_grade"),
        ("all_mounts_used", "ใช้จุดยึดแชสซีครบทุกจุด", "bool"), ("rigid_subframe", "ซับเฟรมแข็งมาก (ตู้/ถัง)", "bool"),
        ("frame_holes", "รูเจาะเพิ่มบนแชสซี (รู)", "int", (0, 50)),
        ("frame_hole_dia", "ขนาดรูใหญ่สุด (มม.)", "float", (0, 40)),
        ("holes_in_vertical_line", "รูในแนวดิ่งเดียวกัน", "int", (0, 10)), ("welded_frame", "มีงานเชื่อมแชสซี", "bool"),
    ],
    "กระบะดั้มพ์": [
        ("frame_extended", "แชสซีหลังยาวพิเศษ / ต่อแชสซี", "bool"),
        ("tip_master_in_cab", "สวิตช์หลักชุดยกอยู่ในเก๋ง", "bool"),
        ("tip_engine_running", "ชุดยกทำงานเฉพาะเมื่อเครื่องติด", "bool"),
        ("pump_kw", "มอเตอร์ปั๊มไฮดรอลิก (kW)", "float", (0, 10)),
    ],
    "ไฟ & เซนเซอร์ (มม.)": [
        ("lamp_low", "ไฟท้าย: พื้น → ขอบล่าง", "int", (0, 3000)), ("lamp_high", "ไฟท้าย: พื้น → ขอบบน", "int", (0, 3000)),
        ("lamp_from_edge", "ขอบนอกรถ → โคม", "int", (0, 1500)), ("plate_height", "ป้ายทะเบียนหลัง สูงสุด", "int", (0, 3000)),
        ("sensor_x", "เซนเซอร์ถอย X", "int", (0, 2000)), ("sensor_y", "เซนเซอร์ถอย Y", "int", (0, 2000)),
        ("sensor_z", "เซนเซอร์ถอย Z", "int", (0, 2000)),
    ],
    "ลากจูง": [
        ("tow_hitch", "ชุดลาก", "hitch"), ("trailer_tare", "หางลากเปล่า (กก.)", "float", (0, 10000)),
        ("trailer_load", "บรรทุกบนหาง (กก.)", "float", (0, 10000)),
        ("towball_load", "น้ำหนักกดลูกบอล (กก.)", "float", (0, 2000)),
        ("towball_limit", "พิกัดกดลูกบอล ตาม Owner Guide (กก.)", "float", (0, 2000)),
        ("trailer_led_ma", "ไฟ LED หาง กระแสต่ำสุด (mA)", "int", (0, 20000)),
    ],
}
ONLY_FOR = {"น้ำหนัก & จุด CG": ("tray", "box", "tipper"), "การยึด": ("tray", "box", "tipper"), "กระบะดั้มพ์": ("tipper",),
            "ไฟ & เซนเซอร์ (มม.)": ("tray", "box", "tipper")}  # the kinds of product a part of the form is for; not named: all
COMBOS = {
    "cab": [((f"Ford Ranger Super Duty – {c.name}" if k in im.FORD_CABS else "รถยี่ห้อ / รุ่นอื่น"), k) for k, c in im.CABS.items()],
    "product": [],  # filled by the page: products are added while the program runs (core.catalogue)
    "bolt_size": [(s, s) for s in im.BOLT_SIZES],
    "bolt_grade": [(g, g) for g in im.BOLT_GRADES],
    "hitch": [("ไม่มี", ""), ("3.5T – ลูกบอล Ø50", "3.5T"), ("4.5T – ลูกบอล Ø70", "4.5T")],
}
FINDING_HEADERS = ["หัวข้อ", "ข้อกำหนด", "ค่าจริง", "เกณฑ์", "ผล", "BEMM"]
STEP_HEADERS = ["#", "ขั้นตอน", "รายละเอียด / คำเตือน", "แรงขัน", "ค่าที่ต้องวัด", "ค่าที่วัดได้", "เสร็จ", "ผล", "BEMM", "ภาพ 3 มิติ"]
COL_VALUE, COL_DONE, COL_STATE, COL_3D = 5, 6, 7, 9


class InstallPage(QWidget):
    def __init__(self, state: AppState, actions, parent=None):
        super().__init__(parent)
        self.state, self.actions = state, actions
        self.catalogue = Catalogue(state.data_dir() / "products.json")
        self.shelf = JobShelf(state.data_dir() / "install_jobs")  # every job, kept without anybody pressing 'save'
        self.job = im.InstallJob(uid=new_id())
        self.job.apply_product()
        self.path = ""
        self._keep_timer = QTimer(self)
        self._keep_timer.setSingleShot(True)
        self._keep_timer.setInterval(700)
        self._keep_timer.timeout.connect(self.keep_job)
        self.findings: list[im.Finding] = []
        self.steps: list[im.Step] = []
        self.inputs: dict[str, QWidget] = {}
        self._loading = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        head = PageHeader("Assembly & Installation Manual",
                          "กระบะดั้มพ์ / พื้นเรียบ / ตู้ทึบ / หางลาก / สินค้าใหม่ บนรถทุกยี่ห้อ: ประกอบทีละขั้นด้วยภาพ 3 มิติ ตรวจกับคู่มือรถ และบันทึกค่าที่วัด")
        for text, slot, kind, tip in (
                ("งานใหม่", self.new_job, "", "เริ่มงานติดตั้งคันใหม่"),
                ("เปิด…", self._open_menu, "", "งานล่าสุดที่โปรแกรมเก็บไว้ให้ หรือเปิดไฟล์งานติดตั้ง (.rrsinst)"),
                ("บันทึก…", self.save_job, "", "บันทึกงานพร้อมเช็กลิสต์ (.rrsinst)"),
                ("ใบขั้นตอน PDF", lambda: self.export("pdf"), "primary", "ใบขั้นตอนติดตั้ง + ผลตรวจ + ช่องเซ็น")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            head.add_action(b)
            if text.startswith("เปิด"):
                self.open_btn = b
        lay.addWidget(head)
        self.verdict = QLabel()
        self.verdict.setObjectName("Hint")
        self.verdict.setWordWrap(True)
        lay.addWidget(self.verdict)

        self.tabs = QTabWidget()
        # the long form scrolls inside its tab: a tab widget is as tall as its tallest tab, and the form would make
        # every tab (the 3D view with its step buttons at the bottom) taller than a 1080p screen
        form = QScrollArea()
        form.setWidgetResizable(True)
        form.setFrameShape(QFrame.NoFrame)
        form.setWidget(self._form_tab())
        self.form_scroll = form
        self.tabs.addTab(form, "ข้อมูลงาน")
        self.tabs.addTab(self._findings_tab(), "ผลตรวจรถ")
        self.tabs.addTab(self._steps_tab(), "ขั้นตอนติดตั้ง")
        self.assembly = AssemblyTab(state, lambda: self.job, products=self.catalogue)
        self.tabs.addTab(self.assembly, "ประกอบ 3D")
        self.z3 = Z3Tab(state)
        self.tabs.addTab(self.z3, "ไฟล์ ZW3D")
        self.tabs.addTab(self._reference_tab(), "ข้อมูลอ้างอิง")
        lay.addWidget(self.tabs, 1)
        self.tabs.setCornerWidget(self._status_strip(), Qt.TopRightCorner)
        self.assembly.product_wanted.connect(self._set_product)
        self.assembly.products_changed.connect(self._fill_products)
        self.assembly.progressed.connect(self._show_status)
        self.assembly.torque_saved.connect(lambda: self.keep_job(tell=True))
        self.assembly.job_named.connect(lambda: self.load_job(self.job))
        self.assembly.other_jobs = self._other_torques
        if not self._open_kept(self.shelf.current()):
            self.load_job(self.job)

    def _status_strip(self) -> QWidget:
        """How far the job is, beside the tabs: each part of it leads to its tab."""
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 4)
        row.setSpacing(6)
        self.status: dict[str, QPushButton] = {}
        for key, tip in (("bemm", "ผลตรวจตามคู่มือผู้ผลิตรถ – คลิกเพื่อดูทุกข้อ"), ("steps", "ขั้นตอนติดตั้งบนรถที่ติ๊กเสร็จแล้ว – คลิกเพื่อทำต่อ"),
                         ("asm", "ขั้นประกอบ 3 มิติที่ติ๊กเสร็จแล้ว – คลิกเพื่อทำขั้นถัดไป"),
                         ("torque", "แรงขันจริงที่บันทึกแล้ว – คลิกเพื่อดูตาราง กรอกต่อ และส่งให้ฝ่ายอื่น"),
                         ("points", "จุดยึดที่ RRS ยืนยันขนาดน็อต โบลต์ สกรูแล้ว – คลิกเพื่อไปที่จุดแรกที่ยังรอยืนยัน")):
            b = QPushButton()
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _c=False, k=key: self.go_on(k))
            row.addWidget(b)
            self.status[key] = b
        return w

    def _show_status(self) -> None:
        """green = done, amber = something to do, red = against the BEMM."""
        if [s.title for s in self.assembly.step_list()] != self._titles:
            self._fill_steps()  # another model: its pictures are at other steps
        counts, (done, total) = im.summary(self.findings), im.progress(self.job)
        model = self.assembly.shown_model()
        made, steps = self.assembly.made()
        points = fixings.fixings(model) if model else []
        sure = sum(bool(p.fix["confirmed"]) for p in points)
        fail, warn = counts[im.FAIL], counts[im.WARN]
        green, amber, red, grey = ((theme.c(back), theme.c(ink)) for back, ink in (("#E2F3E5", "#1E7B34"), ("#FFF1DC", "#A85B00"), ("#FBE3E1", "#B4231B"), ("#E9EDF2", "#4B5A6B")))
        for key, text, (back, ink) in (
                ("bemm", f"คู่มือผู้ผลิตรถ · ตรวจ {warn}" if not self.job.is_ford else f"BEMM ✖ ไม่ผ่าน {fail}" if fail else f"BEMM ✔ · ตรวจเพิ่ม {warn}" if warn else "BEMM ✔ ผ่านครบ", red if fail else amber if warn else green),
                ("steps", f"ติดตั้ง {done}/{total}", green if done == total else amber if done else grey),
                ("asm", f"ประกอบ 3D {made}/{steps}" if steps else "ประกอบ 3D", green if steps and made == steps else amber if made else grey),
                ("points", f"จุดยึดยืนยัน {sure:,}/{len(points):,}", green if points and sure == len(points) else amber)):
            b = self.status[key]
            b.setText(text)
            b.setStyleSheet(f"QPushButton {{ background: {back}; color: {ink}; border: none; border-radius: 11px; padding: 3px 11px; font-weight: bold; }}"
                            f"QPushButton:hover {{ border: 1px solid {ink}; padding: 2px 10px; }}")
        self.status["points"].setVisible(bool(points))
        read = [e for e in self.job.torque.values() if e.get("value") is not None]
        bad = sum(torque_log.judge(e["value"], e.get("lo"), e.get("hi")) == im.FAIL for e in read)
        chip, (back, ink) = self.status["torque"], red if bad else green
        chip.setText(f"แรงขัน {len(read)} จุด" + (f" · ไม่ผ่าน {bad}" if bad else ""))
        chip.setStyleSheet(f"QPushButton {{ background: {back}; color: {ink}; border: none; border-radius: 11px; padding: 3px 11px; font-weight: bold; }}")
        chip.setVisible(bool(read))
        self._keep_timer.start()

    def go_on(self, what: str) -> None:
        """To the next thing to do of one part of the job."""
        if what == "bemm":
            self.tabs.setCurrentIndex(1)
            row = next((r for r, f in enumerate(self.findings) if f.status in (im.FAIL, im.WARN)), None)
            if row is not None:
                self.ftable.selectRow(row)
                self.ftable.scrollToItem(self.ftable.item(row, 0))
        elif what == "steps":
            self.tabs.setCurrentIndex(2)
            row = next((r for r, s in enumerate(self.steps) if not self.job.record.get(s.id, {}).get("done")), None)
            if row is not None:
                self.stable.selectRow(row)
                self.stable.scrollToItem(self.stable.item(row, 0))
        elif what == "torque":
            self.tabs.setCurrentWidget(self.assembly)
            self.assembly.open_torque()
        else:
            self.tabs.setCurrentWidget(self.assembly)
            self.assembly.go_on(points=what == "points")

    def take_files(self, paths: list[str]) -> None:
        """3D files that were dropped on the window."""
        self.window().go("install") if hasattr(self.window(), "go") else None
        self.tabs.setCurrentWidget(self.assembly)
        self.assembly.import_files(paths)

    # ---- products
    def _fill_products(self) -> None:
        """The list of products as it is now; the one that is chosen stays."""
        box = self.inputs["product"]
        box.blockSignals(True)
        box.clear()
        for key, p in im.PRODUCTS.items():
            box.addItem(("＊ " if is_own(key) else "") + p.name, key)
        box.setCurrentIndex(max(0, box.findData(self.job.product)))
        box.blockSignals(False)

    def edit_product(self, new: bool = False) -> bool:
        """A product is added, changed or taken away."""
        now = self.job.product
        window = ProductDialog(self.window(), self.catalogue, None if new else self.job.product_spec, None if new else self.assembly.shown_model())
        if window.exec() != ProductDialog.Accepted:
            return False
        if window.gone:
            for key in (now, f"{now}~1"):
                self.assembly.library.remove(key)
            self.assembly.forget(now)
            self.job.product = next(iter(im.PRODUCTS))
        elif window.saved is not None:
            self.job.product = window.saved.key
        self._fill_products()
        self._set_product(self.job.product)
        self.state.notify("ลบผลิตภัณฑ์แล้ว" if window.gone else f"บันทึก “{self.job.product_spec.name}” แล้ว"
                          + (" – นำเข้าไฟล์ CAD ในแท็บ ประกอบ 3D เพื่อเก็บเป็นแบบประจำ" if new else ""))
        return True

    def _set_product(self, product: str) -> None:
        self.inputs["product"].setCurrentIndex(self.inputs["product"].findData(product))
        self.apply_product()

    def _show_form(self) -> None:
        """Only what this product asks for: a trailer has no hoist and no mounts on the chassis."""
        kind = self.job.product_spec.kind
        shown = [box for title, box in self.boxes.items() if kind in ONLY_FOR.get(title, (kind,))]
        if (shown, self.job.is_ford) == self._boxes_shown:
            return
        self._boxes_shown = shown, self.job.is_ford
        for box in self.boxes.values():
            self.form_grid.removeWidget(box)
            box.setVisible(box in shown)
        for n, box in enumerate(shown):
            self.form_grid.addWidget(box, n // 2, n % 2)
        for name in ("cab_gap", "cab_top_gap", "tub_removed"):
            widget = self.inputs[name]
            form = widget.parentWidget().layout()
            form.setRowVisible(widget, kind != "trailer" and (self.job.is_ford or name != "tub_removed"))
        for name, on in (("vehicle", not self.job.is_ford), ("parking_sensors", self.job.is_ford)):
            self.inputs[name].parentWidget().layout().setRowVisible(self.inputs[name], on)

    _boxes_shown: tuple | None = None
    _titles: list = []

    # ---- tabs -------------------------------------------------------------
    def _form_tab(self) -> QWidget:
        w = QWidget()
        self.form_grid = grid = QGridLayout(w)
        grid.setContentsMargins(4, 10, 4, 4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(len(FORM), 1)
        self.boxes: dict[str, QGroupBox] = {}
        for n, (title, entries) in enumerate(FORM.items()):
            box = QGroupBox(title.replace("&", "&&"))
            form = QFormLayout(box)
            for entry in entries:
                name, label, kind = entry[:3]
                widget = self._input(kind, entry[3] if len(entry) > 3 else None)
                self.inputs[name] = widget
                form.addRow(label, self._with_buttons(widget) if name == "product" else widget)
            if title == "งาน & รถ":
                std = button("ใช้ขนาดมาตรฐานของผลิตภัณฑ์", tooltip="ใส่ ยาว/กว้าง/สูง ตามแบบ RRS ของผลิตภัณฑ์ที่เลือก")
                std.clicked.connect(self.apply_product)
                form.addRow("", std)
            grid.addWidget(box, n // 2, n % 2)
            self.boxes[title] = box
        return w

    def _with_buttons(self, box: QComboBox) -> QWidget:
        """The list of products, and beside it what adds one and what changes one."""
        self._fill_products()
        box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(18)
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(box, 1)
        for text, new, tip in (("＋ สินค้าใหม่", True, "เพิ่มผลิตภัณฑ์แบบใหม่ของ RRS: ชื่อ ชนิด ขนาด – แล้วนำเข้าไฟล์ CAD เป็นแบบประจำของสินค้านั้น"),
                               ("แก้ไข…", False, "แก้ชื่อ ขนาด น้ำหนัก ของผลิตภัณฑ์ที่เลือก หรือลบสินค้าที่เพิ่มเอง")):
            b = button(text, tooltip=tip)
            b.clicked.connect(lambda _c=False, n=new: self.edit_product(n))
            row.addWidget(b)
        return w

    def _input(self, kind: str, rng) -> QWidget:
        if kind == "text":
            w = QLineEdit()
            w.textChanged.connect(self._changed)
        elif kind == "bool":
            w = QCheckBox()
            w.toggled.connect(self._changed)
        elif kind in COMBOS:
            w = QComboBox()
            for text, value in COMBOS[kind]:
                w.addItem(text, value)
            w.currentIndexChanged.connect(self._changed)
        else:
            w = QSpinBox() if kind == "int" else QDoubleSpinBox()
            if kind == "float":
                w.setDecimals(1)
            w.setRange(*(rng or (0, 99999)))
            w.setGroupSeparatorShown(True)
            w.valueChanged.connect(self._changed)
        return w

    def _findings_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.chips = StatusChipRow(im.FINDING_STATES)
        lay.addLayout(self.chips)
        self.ftable = table(FINDING_HEADERS, [130, 470, 110, 120, 80, 90])
        self.ftable.setWordWrap(True)
        lay.addWidget(self.ftable, 1)
        return w

    def _steps_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.progress = QLabel()
        row.addWidget(self.progress, 1)
        self.by = QLineEdit()
        self.by.setPlaceholderText("ชื่อช่างที่บันทึก")
        self.by.setMaximumWidth(200)
        row.addWidget(QLabel("ผู้บันทึก"))
        row.addWidget(self.by)
        lay.addLayout(row)
        self.stable = table(STEP_HEADERS, [36, 250, 440, 150, 160, 90, 50, 80, 110, 110], editable=True)
        self.stable.setWordWrap(True)
        self.stable.itemChanged.connect(self._step_edited)
        self.stable.cellClicked.connect(self._step_clicked)
        lay.addWidget(self.stable, 1)
        hint = QLabel("ติ๊กช่อง เสร็จ เมื่อทำขั้นตอนนั้นแล้ว · พิมพ์ค่าที่วัดได้ในช่อง ค่าที่วัดได้ – ค่านอกเกณฑ์จะขึ้น ไม่ผ่าน")
        hint.setObjectName("Hint")
        lay.addWidget(hint)
        return w

    def _reference_tab(self) -> QWidget:
        w = QWidget()
        lay = QGridLayout(w)
        v = im.VEHICLE
        spec = [("ฐานล้อ", f"{v.wheelbase} มม."), ("ความกว้างตัวรถ / รวมกระจก", f"{v.width_no_mirrors} / {v.width_mirrors} มม."),
                ("GVM / เพลาหน้า / เพลาหลัง", f"{v.gvm:,} / {v.fgawr:,} / {v.rgawr:,} กก."), ("GCM", f"{v.gcm:,} กก."),
                ("ยื่นหลังสูงสุด (50 % ฐานล้อ)", f"{int(v.wheelbase * v.max_overhang_ratio)} มม."),
                ("ความสูงตัวถังเหนือแชสซี", f"≤ {v.max_body_height} มม."), ("ช่องห่างหลังเก๋ง", f"≥ {v.cab_gap_min} มม."),
                ("รูเจาะแชสซีสูงสุด", f"Ø {v.max_frame_hole} มม."), ("น็อตล้อ", f"{v.wheel_nut_torque} Nm (ขันแบบดาว)"),
                ("เครื่องยนต์", v.engine)]
        spec += [(f"{c.name}: แชสซีหลังเก๋ง / ยาวพื้นสูงสุด / กว้างสูงสุด",
                  f"{c.frame_behind_cab} / {c.max_load_length} / {c.max_body_width} มม.") for k, c in im.CABS.items() if k in im.FORD_CABS]
        t1 = table(["รายการ", "ค่า (BEMM)"], [380, 260])
        fill(t1, [list(x) for x in spec])
        t2 = table(["ขนาด", "ช่างเรียก", "เกรด 8.8 (Nm)", "เกรด 10.9 (Nm)"], [56, 86, 110, 110])
        fill(t2, [[s, f"เบอร์ {WRENCH[s]}" if WRENCH.get(s) else "–", f"{g['8.8'][1]:g}–{g['8.8'][0]:g}", f"{g['10.9'][1]:g}–{g['10.9'][0]:g}"] for s, g in im.TORQUE.items()])
        t3 = table(["สัญญาณ", "สาย", "สูงสุด", "ตำแหน่ง", "BEMM"], [260, 230, 120, 230, 100])
        fill(t3, [list(x) for x in im.WIRES])
        for title, t, pos in (("ข้อมูลรถ Ford Ranger Super Duty", t1, (0, 0, 1, 1)), ("แรงขันแนะนำ (1.12)", t2, (0, 1, 1, 1)),
                              ("สายสัญญาณสำหรับผู้ติดตั้ง (4.x)", t3, (1, 0, 1, 2))):
            box = QGroupBox(title)
            QVBoxLayout(box).addWidget(t)
            lay.addWidget(box, *pos)
        lay.setColumnStretch(0, 2)
        lay.setColumnStretch(1, 1)
        return w

    # ---- job <-> form -----------------------------------------------------
    def load_job(self, job: im.InstallJob) -> None:
        self.job = job
        self._loading = True
        for name, w in self.inputs.items():
            value = getattr(job, name)
            if isinstance(w, QLineEdit):
                if w.text() != str(value):  # the cursor stays where somebody types
                    w.setText(str(value))
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(value))
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(value)))
            else:
                w.setValue(value)
        self._loading = False
        self.refresh()

    def read_form(self) -> None:
        for name, w in self.inputs.items():
            if isinstance(w, QLineEdit):
                value = w.text().strip()
            elif isinstance(w, QCheckBox):
                value = w.isChecked()
            elif isinstance(w, QComboBox):
                value = w.currentData()
            else:
                value = w.value()
            setattr(self.job, name, value)

    def _changed(self, *_args) -> None:
        if not self._loading:
            self.read_form()
            self.refresh()

    def apply_product(self) -> None:
        self.read_form()
        self.job.apply_product()
        self.load_job(self.job)

    # ---- results ----------------------------------------------------------
    def refresh(self) -> None:
        self.findings = im.check(self.job)
        counts = im.summary(self.findings)
        fill(self.ftable, [[f.topic, f.text, f.value, f.limit, f.status, f.ref] for f in self.findings], status_col=4)
        self.ftable.resizeRowsToContents()
        self.chips.set_counts(counts)
        fails = [f for f in self.findings if f.status == im.FAIL]
        if not self.job.is_ford:
            self.verdict.setText(f"ℹ  {self.job.vehicle_name}: ยังไม่มีเกณฑ์ของรถรุ่นนี้ในโปรแกรม จึงไม่ตัดสินผ่าน/ไม่ผ่าน – ตรวจ {counts[im.WARN]} ข้อกับคู่มือผู้ผลิตรถ · "
                                 f"{self.job.product_spec.name}")
            self.verdict.setStyleSheet(f"color:{theme.status_color(im.WARN).name()}; font-weight:bold;")
        elif fails:
            self.verdict.setText("❌  ไม่ผ่านตาม BEMM: " + " · ".join(f"{f.text.split(' – ')[0]} ({f.value} / {f.limit})"
                                                                for f in fails[:4]))
            self.verdict.setStyleSheet(f"color:{theme.status_color(im.FAIL).name()}; font-weight:bold;")
        else:
            self.verdict.setText(f"✔  ไม่มีข้อที่ไม่ผ่าน · ต้องตรวจเพิ่ม {counts[im.WARN]} ข้อ – "
                                 f"{self.job.cab_spec.name} + {self.job.product_spec.name}")
            self.verdict.setStyleSheet(f"color:{theme.status_color(im.PASS).name()}; font-weight:bold;")
        self._show_form()
        if hasattr(self, "assembly"):
            self.assembly.job_changed()
        self._fill_steps()
        if hasattr(self, "assembly"):
            self._show_status()

    def _fill_steps(self) -> None:
        self.steps = im.procedure(self.job)
        titles = self._titles = [s.title for s in self.assembly.step_list()] if hasattr(self, "assembly") else []
        pictured = {s.id: im.shown_in_3d(s.id, titles) for s in self.steps}
        t = self.stable
        t.blockSignals(True)
        t.setRowCount(len(self.steps))
        for r, s in enumerate(self.steps):
            rec = self.job.record.get(s.id, {})
            detail = s.detail + (f"\n⚠ {s.warning}" if s.warning else "")
            measure = ""
            if s.measure:
                lim = " ".join(x for x in (f"≥ {s.measure.lo:g}" if s.measure.lo is not None else "",
                                           f"≤ {s.measure.hi:g}" if s.measure.hi is not None else "") if x)
                measure = f"{s.measure.label} {lim} {s.measure.unit}"
            cells = [str(r + 1), f"{s.phase.split(' ', 1)[0]} {s.title}", detail, s.torque, measure,
                     rec.get("value", ""), "", "", s.ref, f"▶ ขั้น {pictured[s.id]}" if pictured[s.id] else ""]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c != COL_VALUE:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if c == COL_VALUE and not s.measure:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if c == COL_DONE:
                    item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                    item.setCheckState(Qt.Checked if rec.get("done") else Qt.Unchecked)
                if c == 0:
                    item.setData(Qt.UserRole, s.id)
                if c == COL_3D and text:
                    item.setForeground(QBrush(QColor(theme.c("#1F5FA8"))))
                    item.setToolTip("เปิดภาพ 3 มิติของขั้นที่เกี่ยวข้อง")
                    item.setData(Qt.UserRole, pictured[s.id])
                t.setItem(r, c, item)
            self._paint_state(r, s)
        t.blockSignals(False)
        t.resizeRowsToContents()
        done, total = im.progress(self.job)
        self.progress.setText(f"ทำแล้ว {done} / {total} ขั้นตอน · {self.job.product_spec.name} บน {self.job.vehicle_name}")

    def _step_clicked(self, row: int, column: int) -> None:
        """'▶ ขั้น 7': the picture of this step of the installation."""
        item = self.stable.item(row, column)
        if column == COL_3D and item is not None and item.data(Qt.UserRole):
            self.tabs.setCurrentWidget(self.assembly)
            self.assembly.show_step(int(item.data(Qt.UserRole)))

    def _paint_state(self, row: int, step: im.Step) -> None:
        st = im.step_state(self.job, step)
        item = self.stable.item(row, COL_STATE)
        if item is None:
            item = QTableWidgetItem()
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.stable.setItem(row, COL_STATE, item)
        item.setText(st)
        item.setForeground(QBrush(theme.status_color(st) if st else theme.status_color(im.INFO)))

    def _step_edited(self, item: QTableWidgetItem) -> None:
        r = item.row()
        if not 0 <= r < len(self.steps) or item.column() not in (COL_VALUE, COL_DONE):
            return
        s = self.steps[r]
        by = self.by.text().strip() or getattr(self.state.actor, "name", "")
        if item.column() == COL_DONE:
            im.mark(self.job, s.id, done=item.checkState() == Qt.Checked, by=by)
        else:
            im.mark(self.job, s.id, value=item.text().strip(), by=by)
        self.stable.blockSignals(True)
        self._paint_state(r, s)
        self.stable.blockSignals(False)
        done, total = im.progress(self.job)
        self.progress.setText(f"ทำแล้ว {done} / {total} ขั้นตอน · {self.job.product_spec.name} บน {self.job.vehicle_name}")
        self._show_status()

    # ---- files ------------------------------------------------------------
    def keep_job(self, tell: bool = False) -> bool:
        """The job as it is, into the folder of the program. `tell`: a person has just saved a value: a full disk is said."""
        self._keep_timer.stop()
        try:
            self.shelf.put(self.job, self.path)
        except OSError as e:
            if tell:
                QMessageBox.warning(self, "บันทึกแรงขัน", f"เก็บค่าลงเครื่องไม่ได้ – กด บันทึก… เก็บเป็นไฟล์ไว้ที่อื่นก่อนปิดโปรแกรม\n\n{e}")
            return False
        return True

    def _open_kept(self, uid: str) -> bool:
        """A job the program kept."""
        got = self.shelf.get(uid) if uid else None
        if got is None:
            return False
        job, self.path, product = got
        if product and self.catalogue.take(product):
            self._fill_products()
        self.load_job(job)
        return True

    def _other_torques(self) -> list:
        """[(job, its readings)] of all other vehicles that are kept."""
        out = []
        for uid in self.shelf.ids():
            got = self.shelf.get(uid) if uid != self.job.uid else None
            if got and got[0].torque:
                out.append((got[0], torque_log.rows(got[0])))
        return out

    def _open_menu(self) -> None:
        self.keep_job()
        menu = QMenu(self)
        for uid, words in self.shelf.recent():
            action = menu.addAction(("● " if uid == self.job.uid else "") + words)
            action.triggered.connect(lambda _c=False, i=uid: self._leave() and self._open_kept(i) and self.state.notify("เปิดงานที่โปรแกรมเก็บไว้แล้ว"))
        if menu.isEmpty():
            self.open_job()
            return
        menu.addSeparator()
        menu.addAction("เปิดจากไฟล์ .rrsinst …").triggered.connect(lambda: self.open_job())
        menu.exec(self.open_btn.mapToGlobal(self.open_btn.rect().bottomLeft()))

    def _leave(self) -> bool:
        """Before another job comes: this one is kept. False = it cannot be, and the user would rather stay."""
        return self.keep_job() or not worth_keeping(self.job) or QMessageBox.question(
            self, "งานติดตั้ง", "เก็บงานนี้ลงเครื่องไม่ได้ (ดิสก์เต็ม?) – ถ้าเปิดงานอื่น ค่าที่ยังไม่ได้บันทึกเป็นไฟล์จะหาย\n\nเปิดงานอื่นต่อไหม?") == QMessageBox.Yes

    def new_job(self) -> None:
        if not self._leave():
            return
        kept = worth_keeping(self.job)
        job = im.InstallJob(uid=new_id(), cab=self.job.cab, vehicle=self.job.vehicle, product=self.job.product)
        job.apply_product()
        self.path = ""
        self.shelf.forget_current()
        self.load_job(job)
        self.state.notify("เริ่มงานติดตั้งใหม่" + (" – งานเดิมเก็บไว้ให้แล้ว เปิดได้ที่ปุ่ม เปิด…" if kept else ""))

    def open_job(self, path: str = "") -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "เปิดงานติดตั้ง", "", "งานติดตั้ง (*.rrsinst *.json)")
        if path and self._leave():
            try:
                job, product = im.InstallJob.load(path), im.product_in(path)
                if product and self.catalogue.take(product):  # made on another computer
                    self._fill_products()
            except (OSError, ValueError, TypeError, AttributeError) as e:
                QMessageBox.warning(self, "เปิดงานติดตั้ง", f"อ่าน {Path(path).name} ไม่ได้ – ไฟล์เสียหรือไม่ใช่งานติดตั้งของโปรแกรมนี้\n\n{e}")
                return
            job.uid = job.uid or "f" + hashlib.sha1(json.dumps(job.to_dict(), sort_keys=True).encode()).hexdigest()[:15]
            kept = self.shelf.get(job.uid)  # the same job, with what was typed since and never saved to the file
            more = torque_log.absorb(job, kept[0]) if kept else 0
            self.path = path
            self.load_job(job)
            self.state.notify(f"เปิด {Path(path).name} แล้ว" + (f" · เติมค่าที่บันทึกไว้หลังจากไฟล์นี้ {more} รายการ (กด บันทึก… เพื่ออัปเดตไฟล์)" if more else ""))

    def save_job(self, path: str = "") -> None:
        self.read_form()
        name = f"{self.job.job_no or 'งานติดตั้ง'}.rrsinst"
        path = path or self.actions.save_path("บันทึกงานติดตั้ง", name, "งานติดตั้ง (*.rrsinst)")
        if path:
            try:
                self.job.save(path)
            except OSError as e:
                QMessageBox.warning(self, "บันทึกงานติดตั้ง", f"บันทึก {Path(path).name} ไม่ได้ – ตรวจที่ว่างและสิทธิ์เขียนของโฟลเดอร์\n\n{e}")
                return
            self.path = path
            self.keep_job()
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")

    def export(self, fmt: str = "pdf", path: str = "") -> str:
        self.read_form()
        doc_html = im.render_html(self.job, self.findings)
        if not path:
            stem = f"ใบขั้นตอนติดตั้ง_{self.job.job_no or 'งานใหม่'}"
            path = self.actions.save_path("ใบขั้นตอนติดตั้ง", f"{stem}.{fmt}",
                                          "PDF (*.pdf);;HTML (*.html)" if fmt == "pdf" else "HTML (*.html)")
        if not path:
            return ""
        try:
            if path.lower().endswith(".html"):
                Path(path).write_text(doc_html, encoding="utf-8")
            else:
                open(path, "ab").close()  # still open in a reader: Qt would write nothing and say nothing
                write_pdf(path, doc_html)
        except OSError as e:
            QMessageBox.warning(self, "ใบขั้นตอนติดตั้ง", f"บันทึก {Path(path).name} ไม่ได้ – ถ้าเปิดไฟล์นี้อยู่ให้ปิดก่อน\n\n{e}")
            return ""
        self.state.notify(f"บันทึก {Path(path).name} แล้ว")
        return path


def write_pdf(path: str | Path, doc_html: str) -> None:
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setResolution(150)
    writer.setCreator("RRS Part List Studio")
    doc = QTextDocument()
    doc.setDefaultFont(theme.app_font())
    doc.setHtml(doc_html)
    doc.print_(writer)
