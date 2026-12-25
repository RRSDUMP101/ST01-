"""เพิ่มและแก้ไขผลิตภัณฑ์ และหน้าต่างถามว่าไฟล์ที่เพิ่งนำเข้าเป็นของผลิตภัณฑ์ตัวไหน."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from ..core import catalogue
from ..core import install_manual as im
from . import theme
from .widgets import button

SIZES = (("length", "ยาว (มม.)", 20_000), ("width", "กว้าง (มม.)", 6_000), ("height", "สูงเหนือหลังแชสซี (มม.)", 6_000))
MORE = (("outer_width", "กว้างรวมชิ้นที่ยื่นออก (มม.)", 6_000), ("mass", "น้ำหนักตัวถัง (กก.)", 20_000), ("payload", "น้ำหนักบรรทุก (กก.)", 30_000),
        ("cg_x", "CG หลังศูนย์เพลาหน้า (มม.)", 10_000), ("cg_z", "CG สูงเหนือแชสซี (มม.)", 5_000))


class ProductForm(QWidget):
    """Name, kind, sizes and weights of one product."""

    def __init__(self, more: bool = True):
        super().__init__()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit()
        self.name.setPlaceholderText("เช่น กระบะคอกผลไม้ 1.96 × 2.60 ม.")
        self.kind = QComboBox()
        for key, words in catalogue.KINDS.items():
            self.kind.addItem(words, key)
        form.addRow("ชื่อผลิตภัณฑ์", self.name)
        form.addRow("ชนิด", self.kind)
        self.cab, self.vehicle = QComboBox(), QLineEdit()
        self.cab.addItem("ใช้ได้หลายรุ่น – เลือกรถในแต่ละงาน", "")
        for key, c in im.CABS.items():
            self.cab.addItem(f"Ford Ranger Super Duty – {c.name}" if key in im.FORD_CABS else "รถยี่ห้อ / รุ่นอื่น", key)
        self.vehicle.setPlaceholderText("เช่น Isuzu NLR 130, Hino 300, Toyota Hilux Revo")
        self.cab.currentIndexChanged.connect(lambda _i: form.setRowVisible(self.vehicle, self.cab.currentData() == im.OTHER))
        form.addRow("ใช้กับรถ", self.cab)
        form.addRow("ยี่ห้อ / รุ่นรถ", self.vehicle)
        form.setRowVisible(self.vehicle, False)
        self.numbers: dict[str, QSpinBox | QDoubleSpinBox] = {}
        for key, label, most in SIZES + (MORE if more else ()):
            box = QSpinBox()
            box.setRange(0, most)
            box.setGroupSeparatorShown(True)
            box.setSpecialValueText("ยังไม่ระบุ")
            self.numbers[key] = box
            form.addRow(label, box)
        self.note = QLineEdit()
        form.addRow("หมายเหตุ", self.note)
        self._product = im.Product("", "", "tray", 0, 0, 0)

    def show_product(self, product: im.Product) -> None:
        self._product = product
        self.name.setText(product.name)
        self.kind.setCurrentIndex(max(0, self.kind.findData(product.kind)))
        for key, box in self.numbers.items():
            box.setValue(round(getattr(product, key)))
        self.note.setText(product.note)
        self.note.setCursorPosition(0)
        self.cab.setCurrentIndex(max(0, self.cab.findData(product.cab)))
        self.vehicle.setText(product.vehicle)

    def product(self) -> im.Product:
        typed = {k: b.value() for k, b in self.numbers.items() if b.value() != round(getattr(self._product, k))}
        return replace(self._product, name=" ".join(self.name.text().split()), kind=self.kind.currentData(), note=self.note.text().strip(),
                       cab=self.cab.currentData(), vehicle=" ".join(self.vehicle.text().split()) if self.cab.currentData() == im.OTHER else "", **typed)

    def wrong(self) -> str:
        name = " ".join(self.name.text().split()).lower()
        if not name:
            return "ใส่ชื่อผลิตภัณฑ์ก่อน"
        if any(p.name.lower() == name and p.key != self._product.key for p in im.PRODUCTS.values()):
            return "มีผลิตภัณฑ์ชื่อนี้แล้ว – ตั้งชื่อให้ต่างกัน เช่นเติมขนาดหรือรุ่น"
        return ""


class ProductDialog(QDialog):
    """A new product, or one that is there already."""

    def __init__(self, parent: QWidget | None, known: catalogue.Catalogue, product: im.Product | None = None, model=None):
        super().__init__(parent)
        self.known, self.model, self.saved, self.gone = known, model, None, False
        self.setWindowTitle("แก้ไขผลิตภัณฑ์" if product else "สินค้าใหม่")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        hint = QLabel("ผลิตภัณฑ์ที่เพิ่มเองใช้ได้เหมือนผลิตภัณฑ์เดิมทุกอย่าง: เลือกในงาน มีผลตรวจ ขั้นตอนติดตั้ง และมีโมเดล 3 มิติแบบประจำของตัวเอง"
                      + (" – นำเข้าไฟล์ CAD ได้หลังบันทึก" if not product else ""))
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.form = ProductForm()
        self.form.show_product(product or im.Product("", "", "tray", 0, 0, 0))
        lay.addWidget(self.form)
        self.measure_btn = button("วัดขนาดจากโมเดล 3 มิติที่เปิดอยู่", tooltip="ยาว กว้าง สูง จากกรอบของโมเดล และน้ำหนักจากปริมาตรชิ้น (เฉพาะโมเดลจริงจาก CAD) – ตรวจก่อนบันทึก")
        self.measure_btn.clicked.connect(self.measure)
        self.measure_btn.setVisible(bool(model and any(p.step > 0 for p in model.parts)))
        lay.addWidget(self.measure_btn, 0, Qt.AlignLeft)
        self.say = QLabel()
        self.say.setStyleSheet(f"color: {theme.c('#B4411B')};")
        self.say.setWordWrap(True)
        lay.addWidget(self.say)
        row = QHBoxLayout()
        own = product is not None and product.key in known.own
        self.remove_btn = button("ลบผลิตภัณฑ์นี้…" if product and catalogue.is_own(product.key) else "คืนค่าเดิมของโปรแกรม", tooltip="โมเดลแบบประจำของผลิตภัณฑ์ที่ลบจะถูกลบด้วย" if product and catalogue.is_own(product.key) else "")
        self.remove_btn.setVisible(own)
        self.remove_btn.clicked.connect(lambda: self.remove())
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        cancel, save = button("ยกเลิก"), button("บันทึก", "primary")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.save)
        save.setDefault(True)
        row.addWidget(cancel)
        row.addWidget(save)
        lay.addLayout(row)

    def measure(self) -> None:
        size = catalogue.measure(self.model)
        for key in ("length", "width", "height", "mass"):
            if size.get(key):
                self.form.numbers[key].setValue(size[key])
        self.say.setText("" if size.get("mass") else "โมเดลนี้บอกน้ำหนักไม่ได้ – ใส่ค่าที่ชั่งจริง")

    def save(self) -> None:
        wrong = self.form.wrong()
        if not wrong:
            try:
                self.saved = self.known.put(self.form.product())
            except OSError as e:
                wrong = f"บันทึกไม่ได้: {e}"
        self.say.setText(wrong)
        if not wrong:
            self.accept()

    def remove(self, ask: bool = True) -> None:
        product = self.form.product()
        own = catalogue.is_own(product.key)
        if ask and own and QMessageBox.question(self, "ลบผลิตภัณฑ์", f"ลบ “{product.name}” และโมเดลแบบประจำของผลิตภัณฑ์นี้?\n\nงานที่บันทึกไว้แล้วเปิดได้ตามเดิม (ไฟล์งานมีข้อมูลผลิตภัณฑ์อยู่ในตัว)") != QMessageBox.Yes:
            return
        try:
            self.known.remove(product.key)
        except OSError as e:
            self.say.setText(f"ลบไม่ได้: {e}")
            return
        self.gone = own
        self.saved = None if own else im.PRODUCTS[product.key]
        self.accept()


# --------------------------------------------------------------------------- whose drawing is this?
KEEP, NEW, LOOK = "keep", "new", "look"


class WhoseDialog(QDialog):
    """A CAD file was read, and it is not clear which product it belongs to: one that is there (its standard model is
    replaced), a new one, or none (only looked at)."""

    def __init__(self, parent: QWidget | None, file: str, what: str, choices: list[tuple[str, str]], new: im.Product, first: str = NEW):
        """`choices`: (key of the product, words). `first`: the choice that is made already: a key, NEW or LOOK."""
        super().__init__(parent)
        self.answer: tuple[str, object] = (LOOK, None)
        self.setWindowTitle("ไฟล์นี้เป็นของผลิตภัณฑ์ไหน?")
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{file}</b><br>{what}")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.group = QButtonGroup(self)
        self.radios: dict[str, QRadioButton] = {}
        for key, words in choices:
            self._radio(key, words, lay)
        self._radio(NEW, "เป็นสินค้าใหม่\nเพิ่มในรายการผลิตภัณฑ์ และเก็บโมเดลนี้เป็นแบบประจำของสินค้านั้น", lay)
        box = QFrame()
        box.setObjectName("Card")
        inside = QVBoxLayout(box)
        inside.setContentsMargins(28, 4, 8, 8)
        self.form = ProductForm(more=False)
        self.form.show_product(new)
        inside.addWidget(self.form)
        lay.addWidget(box)
        self._radio(LOOK, "แค่เปิดดู\nไม่เก็บเป็นแบบประจำ – เก็บเองทีหลังได้ที่ปุ่ม ★ แบบประจำ", lay)
        self.radios[NEW].toggled.connect(box.setEnabled)
        self.radios.get(first, self.radios[NEW]).setChecked(True)
        box.setEnabled(self.radios[NEW].isChecked())
        self.say = QLabel()
        self.say.setStyleSheet(f"color: {theme.c('#B4411B')};")
        lay.addWidget(self.say)
        row = QHBoxLayout()
        row.addStretch(1)
        go = button("ตกลง", "primary")
        go.setDefault(True)
        go.clicked.connect(self._go)
        row.addWidget(go)
        lay.addLayout(row)

    def _radio(self, key: str, words: str, lay: QVBoxLayout) -> None:
        radio = QRadioButton(words)
        self.group.addButton(radio)
        self.radios[key] = radio
        lay.addWidget(radio)

    def _go(self) -> None:
        key = next(k for k, r in self.radios.items() if r.isChecked())
        if key == NEW:
            wrong = self.form.wrong()
            self.say.setText(wrong)
            if wrong:
                return
            self.answer = (NEW, self.form.product())
        else:
            self.answer = (LOOK, None) if key == LOOK else (KEEP, key)
        self.accept()
