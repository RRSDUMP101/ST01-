"""ชื่อที่ช่างเรียก: the box to type a name into, and the window with the whole dictionary (names, spanners, Excel)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QStyledItemDelegate, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from ..core import shop_names
from ..core.shop_names import TABLES, ShopNames, key_of, spoken, tidy
from .widgets import button, table

HINT = "พิมพ์ชื่อที่ช่างใช้เรียก – หลายชื่อคั่นด้วย /"
TIP = ("ชื่อที่ช่างใช้เรียกชิ้นนี้ เก็บในพจนานุกรมชื่อช่าง: ทุกชิ้นชื่อเดียวกัน ทุกโมเดล แสดงชื่อนี้คู่กับชื่อในแบบ\n"
       "ช่างแต่ละคนเรียกไม่เหมือนกัน → ใส่ได้หลายชื่อ คั่นด้วย / · เปลี่ยนใหม่ได้ทุกเมื่อ ชื่อเดิมอยู่ในรายการให้เลือกกลับ\n"
       "น็อต โบลต์ สกรู ได้ชื่อตามเบอร์ประแจให้เอง – ลบชื่อที่พิมพ์ไว้ = กลับไปใช้ชื่ออัตโนมัติ")
N_NAME, N_GROUP, N_COUNT, N_AUTO, N_CALL, N_PAST = range(6)


class NameBox(QComboBox):
    """What the workshop calls a part: typed, or chosen from the names it had before."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)
        self.lineEdit().setPlaceholderText(HINT)
        self.setToolTip(TIP)
        self._was = ""

    def show_part(self, part, names: ShopNames | None) -> None:
        now, auto = shop_names.call_of(part), spoken(part)
        self.clear()
        for name in dict.fromkeys(x for x in (now, auto, *(names.before(key_of(part)) if names else [])) if x):
            self.addItem(name)
        self.setCurrentText(now)
        self._was = tidy(now)

    def text(self) -> str:
        return tidy(self.currentText())

    def changed(self) -> bool:
        return self.text() != self._was

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()  # scrolling the card must not change the name


class _PastDelegate(QStyledItemDelegate):
    """The cell of the name opens as a `NameBox`: the earlier names are one tap away."""

    def __init__(self, dialog: "ShopNamesDialog"):
        super().__init__(dialog)
        self.dialog = dialog

    def createEditor(self, parent, _option, index) -> QWidget:  # noqa: N802
        box, row = NameBox(parent), self.dialog.row_at(index.row())
        for name in dict.fromkeys(x for x in (row["call"], row["auto"], *self.dialog.names.before(row["key"])) if x):
            box.addItem(name)
        return box

    def setEditorData(self, editor, index) -> None:  # noqa: N802
        editor.setCurrentText(index.data(Qt.EditRole) or "")

    def setModelData(self, editor, model, index) -> None:  # noqa: N802
        model.setData(index, editor.text())


class ShopNamesDialog(QDialog):
    """Every kind of part of the model that is shown, and every name that is kept: one line each, typed over at any time.
    What is typed holds at once, in this model and in all to come."""

    changed = Signal()

    def __init__(self, parent: QWidget | None, names: ShopNames, model=None):
        super().__init__(parent)
        self.names, self.model = names, model
        self.setWindowTitle("ชิ้นส่วนที่ช่างเรียก – พจนานุกรมชื่อช่าง")
        self.resize(1060, 620)
        lay = QVBoxLayout(self)
        hint = QLabel("ดับเบิลคลิกช่อง “ชิ้นส่วนที่ช่างเรียก” แล้วพิมพ์ได้เลย – บันทึกให้ทันที ใช้กับทุกโมเดลทั้งตอนนี้และที่นำเข้าในอนาคต · ช่างเรียกไม่เหมือนกัน ใส่หลายชื่อคั่นด้วย / · "
                      "ลบชื่อออก = กลับไปใช้ชื่ออัตโนมัติ · ชื่อเดิมเก็บไว้ เลือกกลับได้")
        hint.setWordWrap(True)
        hint.setObjectName("Hint")
        lay.addWidget(hint)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        page = QWidget()
        col = QVBoxLayout(page)
        self.search = QLineEdit()
        self.search.setPlaceholderText("ค้นหาชื่อในแบบ ชื่อที่ช่างเรียก หรือกลุ่ม…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        col.addWidget(self.search)
        self.list = table(["ชื่อในแบบ", "กลุ่ม", "จำนวน", "ชื่ออัตโนมัติ (เบอร์ประแจ)", "ชิ้นส่วนที่ช่างเรียก", "ชื่อเดิม"], [220, 120, 62, 210, 230, 110], editable=True)
        self.list.setItemDelegateForColumn(N_CALL, _PastDelegate(self))
        self.list.itemChanged.connect(self._typed)
        col.addWidget(self.list, 1)
        self.tabs.addTab(page, "ชื่อชิ้นส่วน")

        page = QWidget()
        col = QVBoxLayout(page)
        note = QLabel("ตารางนี้ใช้ตั้งชื่อน็อต โบลต์ สกรู ให้เอง: เกลียว → เบอร์ประแจ / เบอร์แอล · ค่าตั้งต้นตาม DIN ที่ขายทั่วไปในไทย (M14 = เบอร์ 22) – "
                      "น็อตที่ร้านส่งมาหัวไม่เท่านี้ (ISO: M10 = 16, M12 = 18, M14 = 21) แก้ตัวเลขได้เลย")
        note.setWordWrap(True)
        note.setObjectName("Hint")
        col.addWidget(note)
        self.sizes = table(["เกลียว", *TABLES], [90, 200, 160, 160], editable=True)
        self.sizes.itemChanged.connect(self._size_typed)
        col.addWidget(self.sizes, 1)
        reset = button("คืนค่าตั้งต้น DIN", tooltip="ตัวเลขในตารางนี้กลับเป็นค่าตั้งต้นทั้งหมด")
        reset.clicked.connect(lambda: self.reset_sizes())
        row = QHBoxLayout()
        row.addWidget(reset)
        row.addStretch(1)
        col.addLayout(row)
        self.tabs.addTab(page, "เบอร์ประแจ / แอล")

        row = QHBoxLayout()
        self.say = QLabel()
        self.say.setObjectName("Hint")
        row.addWidget(self.say, 1)
        for text, slot, kind, tip in (("ส่งออก Excel…", lambda: self.export(), "", "ให้ช่างกรอกชื่อในไฟล์ Excel แล้วนำเข้ากลับ – หรือย้ายไปใช้เครื่องอื่น"),
                                      ("นำเข้า Excel…", lambda: self.take(), "", "รับชื่อและเบอร์ประแจจากไฟล์ที่ส่งออกไว้"),
                                      ("ปิด", self.accept, "primary", "")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        self._loading = False
        self.fill()

    # ---- the two tables
    def fill(self) -> None:
        self._loading = True
        self._rows = self.names.rows(self.model)
        self.list.setRowCount(len(self._rows))
        for r, row in enumerate(self._rows):
            for c, value in enumerate((row["name"], row["group"] or "(ไม่อยู่ในโมเดลนี้)", row["count"] or "–", row["auto"], row["call"], " · ".join(self.names.before(row["key"])))):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if c != N_CALL:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if c == N_COUNT:
                    item.setTextAlignment(Qt.AlignCenter)
                self.list.setItem(r, c, item)
        threads = sorted({t for t in (x for one in TABLES.values() for x in one)}, key=lambda t: float(t.lstrip("M")))
        self.sizes.setRowCount(len(threads))
        for r, thread in enumerate(threads):
            for c, value in enumerate((thread, *(one.get(thread, "") for one in TABLES.values()))):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                if not c:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.sizes.setItem(r, c, item)
        self._loading = False
        self._filter()

    def row_at(self, row: int) -> dict:
        return self._rows[row]

    def _filter(self) -> None:
        words, shown = self.search.text().lower().split(), 0
        for r, row in enumerate(self._rows):
            text = " ".join(str(row[k]) for k in ("name", "group", "auto", "call")).lower()
            hide = not all(w in text for w in words)
            self.list.setRowHidden(r, hide)
            shown += not hide
        named = sum(bool(row["call"]) for row in self._rows)
        self.say.setText(f"แสดง {shown} จาก {len(self._rows)} รายการ · พิมพ์ชื่อไว้แล้ว {named} รายการ")

    def _typed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != N_CALL:
            return
        row = self._rows[item.row()]
        name = tidy(item.text())
        name = "" if name == tidy(row["auto"]) else name
        self.names.put(row["key"], name, before=row["call"])
        row["call"] = name
        self._loading = True
        item.setText(name)
        self.list.item(item.row(), N_PAST).setText(" · ".join(self.names.before(row["key"])))
        self._loading = False
        self._keep()

    def _size_typed(self, item: QTableWidgetItem) -> None:
        if self._loading or not item.column():
            return
        thread, one = self.sizes.item(item.row(), 0).text(), list(TABLES.values())[item.column() - 1]
        text = item.text().strip().replace(",", ".")
        try:
            good = not text or 1 <= float(text) <= 200
        except ValueError:
            good = False
        if good:
            one[thread] = text  # '' = no spanner for it: that size gets no name
        self._keep()
        self.fill()
        if not good:
            self.say.setText(f"{thread}: ใส่เป็นตัวเลขเบอร์ประแจ (มม.) เช่น 22")

    def reset_sizes(self) -> None:
        for name, one in TABLES.items():
            one.clear()
            one.update(shop_names.DEFAULTS[name])
        self._keep()
        self.fill()

    def _keep(self) -> None:
        try:
            self.names.save()
        except OSError as e:
            self.say.setText(f"บันทึกไม่ได้: {e}")
            return
        self.names.apply(self.model)
        self.changed.emit()
        self._filter()

    # ---- Excel
    def export(self, path: str = "") -> str:
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "ส่งออกชื่อที่ช่างเรียก", "ชื่อที่ช่างเรียก.xlsx", "Excel (*.xlsx)")
        if path:
            try:
                count = self.names.to_xlsx(self.model, path)
            except OSError as e:
                QMessageBox.warning(self, "ชื่อที่ช่างเรียก", f"บันทึกไม่ได้ (ไฟล์เปิดอยู่ใน Excel?)\n\n{e}")
                return ""
            self.say.setText(f"ส่งออก {Path(path).name} แล้ว {count} รายการ – กรอกช่องสีเหลืองแล้วกด นำเข้า Excel…")
        return path

    def take(self, path: str = "") -> int:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "นำเข้าชื่อที่ช่างเรียก", "", "Excel (*.xlsx)")
        if not path:
            return 0
        try:
            count = self.names.from_xlsx(path)
        except Exception as e:  # noqa: BLE001 - whatever is wrong with a file somebody edited: say it, change nothing
            QMessageBox.warning(self, "ชื่อที่ช่างเรียก", f"อ่านไฟล์ไม่ได้\n\n{e}")
            return 0
        self._keep()
        self.fill()
        self.say.setText(f"รับชื่อจาก {Path(path).name} แล้ว – เปลี่ยน {count} รายการ")
        return count
