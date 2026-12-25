"""ใบขอซื้อ: what to buy, how much, from whom - filled from the list of low / missing items, or typed."""

from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QCheckBox, QDateEdit, QDialog, QHBoxLayout, QLabel, QLineEdit, QTableWidgetItem, QVBoxLayout, QWidget

from ..core import purchasing
from ..core.catalog import code_finder
from ..core.purchasing import RequestLine
from ..core.smart_search import find as find_rows
from ..core.stock import _key
from .state import AppState
from .widgets import FlowLayout, button, fit_to_screen, labeled, selected_rows, table

HEADS = ["รหัสสินค้า", "รายการ", "จำนวนขอซื้อ", "หน่วย", "ราคาล่าสุด", "ร้านที่ซื้อล่าสุด", "สั่งไว้แล้ว"]
CODE, NAME, QTY, UNIT, PRICE, VENDOR, ORDERED = range(7)


class RequestDialog(QDialog):
    def __init__(self, state: AppState, lines: list[RequestLine], on_order: dict | None = None, parent=None):
        super().__init__(parent)
        self.state, self.on_order = state, on_order or {}
        self.made: list[purchasing.Request] = []
        self.setWindowTitle("ใบขอซื้อ")
        lay = QVBoxLayout(self)
        top = QWidget()
        flow = FlowLayout(top, 12, 6)
        self.vendor = QLineEdit()
        self.vendor.setPlaceholderText("ว่าง = ใช้ร้านที่ซื้อล่าสุด")
        self.vendor.setMinimumWidth(220)
        self.job = QLineEdit()
        self.job.setPlaceholderText("เช่น SO6912-001 หรือ STOCK")
        self.due = QDateEdit(QDate.currentDate().addDays(7))
        self.due.setCalendarPopup(True)
        self.due.setDisplayFormat("dd/MM/yyyy")
        self.remark = QLineEdit()
        self.remark.setMinimumWidth(240)
        for text, w in (("ผู้จำหน่าย", self.vendor), ("งาน / SO", self.job), ("ต้องการภายใน", self.due), ("หมายเหตุ", self.remark)):
            flow.addWidget(labeled(text, w))
        lay.addWidget(top)
        row = QHBoxLayout()
        self.find = QLineEdit()
        self.find.setPlaceholderText("ค้นหารหัส / ชื่อ แล้วกด Enter เพื่อเพิ่มรายการ")
        self.find.returnPressed.connect(self.add_typed)
        row.addWidget(self.find, 1)
        out = button("เอาแถวที่เลือกออก")
        out.clicked.connect(self.remove)
        row.addWidget(out)
        lay.addLayout(row)
        self.table = table(HEADS, [150, 260, 100, 70, 90, 200], editable=True)
        self.table.itemChanged.connect(lambda _i: self._count())
        lay.addWidget(self.table, 1)
        self.split = QCheckBox("แยกใบตามร้านที่ซื้อล่าสุด (ร้านละ 1 ใบ)")
        self.split.setChecked(True)
        self.split.toggled.connect(lambda _on: self._count())
        self.vendor.textChanged.connect(lambda t: (self.split.setEnabled(not t.strip()), self._count()))
        lay.addWidget(self.split)
        self.note = QLabel()
        self.note.setObjectName("Hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = button("ยกเลิก")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.ok = button("บันทึกใบขอซื้อ", "primary")
        self.ok.clicked.connect(self.save)
        row.addWidget(self.ok)
        lay.addLayout(row)
        for x in lines:
            self.add(x)
        self._count()
        fit_to_screen(self, 1020, 620)

    # ---- rows ------------------------------------------------------------------------------------------------
    def add(self, x: RequestLine) -> None:
        for r in range(self.table.rowCount()):
            if _key(self.table.item(r, CODE).text()) == _key(x.code):
                self.table.selectRow(r)
                return
        data = self.state.po_data
        last = data.last.get(_key(x.code)) if data is not None else None
        come = self.on_order.get(_key(x.code))
        cells = [x.code, x.name, f"{x.qty:g}", x.unit, f"{(x.price or (last.price if last else 0)):g}" if x.price or (last and last.price) else "",
                 last.vendor if last else "", f"{come.total:g} · {come.orders[0]}" if come else ""]
        r = self.table.rowCount()
        self.table.blockSignals(True)
        self.table.insertRow(r)
        for c, text in enumerate(cells):
            item = QTableWidgetItem(str(text))
            if c in (VENDOR, ORDERED):
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if c in (QTY, PRICE):
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, c, item)
        self.table.blockSignals(False)

    def add_typed(self) -> None:
        text = self.find.text().strip()
        if not text:
            return
        item = code_finder(self.state.stock)(text)
        if item is None:
            items = [i for i in self.state.stock.items if i.code]
            hits = find_rows(text, [(i.code, i.name) for i in items])
            item = items[hits[0][0]] if hits else None
        if item is not None:
            self.add(RequestLine(item.code, item.name, 1, item.unit_name))
        else:
            self.add(RequestLine(text, "", 1))  # something new: not in the stock yet
        self.find.clear()
        self.table.selectRow(self.table.rowCount() - 1)
        self._count()

    def remove(self) -> None:
        for r in reversed(selected_rows(self.table)):
            self.table.removeRow(r)
        self._count()

    def lines(self) -> list[RequestLine]:
        def number(r, c):
            try:
                return float((self.table.item(r, c).text() or "0").replace(",", ""))
            except ValueError:
                return 0.0

        out = []
        for r in range(self.table.rowCount()):
            text = [self.table.item(r, c).text().strip() for c in range(self.table.columnCount())]
            if (text[CODE] or text[NAME]) and number(r, QTY) > 0:
                out.append(RequestLine(text[CODE], text[NAME], number(r, QTY), text[UNIT], number(r, PRICE)))
        return out

    def groups(self) -> list[tuple[str, str, list[RequestLine]]]:
        lines, vendor = self.lines(), self.vendor.text().strip()
        by_shop = purchasing.split_by_vendor(lines, self.state.po_data)
        if vendor or not self.split.isChecked():
            code, name = ("", vendor) if vendor or len(by_shop) != 1 else by_shop[0][:2]
            return [(code, name, lines)] if lines else []
        return by_shop

    def _count(self) -> None:
        groups = self.groups()
        n = sum(len(g[2]) for g in groups)
        total = sum(x.qty * x.price for g in groups for x in g[2])
        self.ok.setEnabled(bool(n))
        self.ok.setText(f"บันทึกใบขอซื้อ {len(groups)} ใบ" if len(groups) > 1 else "บันทึกใบขอซื้อ")
        self.note.setText(f"{n} รายการ" + (f" · ประมาณ {total:,.2f} บาท (ราคาซื้อล่าสุดใน Express)" if total else "")
                          + " · ตอนคีย์ PO ใน Express ใส่เลขที่ใบขอซื้อในช่อง อ้างอิง โปรแกรมจะจับคู่ให้เอง")

    def save(self) -> None:
        kw = {"job": self.job.text().strip(), "due": self.due.date().toString("yyyy-MM-dd"), "remark": self.remark.text().strip(),
              "created_by": self.state.who()}
        made = []
        with self.state.one_save():  # one request per shop: all of them, or none (what is typed stays then)
            for code, name, lines in self.groups():
                req = self.state.requests.new(lines, vendor_code=code, vendor=name, **kw)
                self.state.log("pr.new", "pr", req.no, None, {"vendor": name, "lines": [{"code": x.code, "qty": x.qty} for x in lines]})
                made.append(req)
            if made:
                self.state.save_orders()
        self.made += made
        if self.made:
            self.accept()
