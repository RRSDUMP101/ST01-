"""เบิก · รับ · นับ · ตั้งช่องเก็บ of ONE stock item, from its card (ui/stock_cards.py) - without going to another page."""

from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QVBoxLayout)

from ..core.access import AccessDenied, Perm
from ..core.catalog import MADE_TYPES, code_finder, item_type
from ..core.movements import DocLine
from ..core.production import CLOSED
from ..core.shelf import Clash, NotSaved, key_of
from ..core.stock import _key
from ..core.store_map import norm
from . import theme
from .count_dialog import save_counts
from .saving import without
from .widgets import button

OUT, IN = "out", "in"


def ask_location(state, service, codes: list[str], parent) -> str:
    """Where these items are kept; answers the place set ("" = nothing changed)."""
    known = [x["location"] for x in service.locations("", 300)]
    now = state.catalog.location_of(codes[0]) if len(codes) == 1 else ""
    what = f"{codes[0]}" if len(codes) == 1 else f"{len(codes)} รหัสที่เลือก"
    seen = {code: state.catalog.location_of(code) for code in codes}
    text, ok = QInputDialog.getItem(parent, "ตั้งตำแหน่งเก็บ", f"{what} → ช่อง (เลือก หรือพิมพ์ เช่น P-POST-04):",
                                    [now, *(k for k in known if k != now)], 0, True)
    text = norm(text)
    if not ok or not text or text == now:
        return ""
    clashes = [Clash(key_of("slot", code), "v", text, at, what=f"ตำแหน่งเก็บ {code}") for code in codes
               if (at := state.catalog.location_of(code)) not in (seen[code], text)]
    if clashes and state.role != "alone":  # another PC gave it a place while the window was open
        raise NotSaved(clashes=clashes)
    for code in codes:
        before = state.catalog.location_of(code)
        state.catalog.set_location(code, text)
        state.log("stock.location", "item", code, {"location": before}, {"location": text})
    state.save_catalog()
    state.notify(f"ตั้งตำแหน่ง {len(codes)} รหัส → {text}")
    return text


def _problem(lay) -> QLabel:
    """Why it was not saved, inside the window: what was typed stays, to try again."""
    label = QLabel()
    label.setWordWrap(True)
    label.setStyleSheet(f"color:{theme.STATUS_COLORS['ขาด']};")
    lay.addWidget(label)
    return label


def _amount(value: float, most: float = 1e6) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(0, most)
    box.setDecimals(3 if value != int(value) else 0)
    box.setValue(value)
    box.setMinimumWidth(140)
    return box


class MoveDialog(QDialog):
    """way: OUT = ใบเบิก (PD for a job, OU without one), IN = ใบรับ (RR bought, FR made for a job)."""

    def __init__(self, state, service, item, way: str, open_order=None, parent=None):
        super().__init__(parent)
        self.state, self.service, self.item, self.way = state, service, item, way
        self.message = ""
        self.setWindowTitle("เบิกออก" if way == OUT else "รับเข้า")
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{item.code}</b><br>{item.name}")
        head.setWordWrap(True)
        lay.addWidget(head)
        order = service.on_order().get(_key(item.code)) if way == IN else None
        if order is not None and order.qty and open_order is not None:  # a receipt that names its PO keeps the order right
            row = QHBoxLayout()
            text = QLabel(f"มีของค้างรับตามใบ {order.orders[0]} ({order.qty:g} {item.unit_name})")
            text.setWordWrap(True)
            row.addWidget(text, 1)
            go = button("รับตามใบนี้ ›", "primary", "เปิดใบสั่งซื้อ แล้วร่างใบรับจากรายการที่ค้าง")
            go.clicked.connect(lambda: (self.reject(), open_order(order.orders[0])))
            row.addWidget(go)
            lay.addLayout(row)
        form = QFormLayout()
        self.qty = _amount(1)
        self.qty.setDecimals(3 if item.unit_name in ("กก.", "กิโลกรัม", "เมตร", "ลิตร") else 0)
        self.qty.setSuffix(f" {item.unit_name}" if item.unit_name else "")
        self.qty.valueChanged.connect(lambda _v: self._check())
        form.addRow("จำนวน", self.qty)
        self.job = QComboBox()
        made = item_type(item.code, item.name, item.unit_name) in MADE_TYPES
        self.job.addItem("ใช้ภายใน (ไม่ระบุงาน)" if way == OUT else "ซื้อเข้า (RR)", "")
        for j in state.jobs:
            if j.status in CLOSED:
                continue
            mine = any(_key(p.code) == _key(item.code) for p in j.parts)
            if way == OUT or mine:
                self.job.addItem(f"{'งาน' if way == OUT else 'ผลิตเสร็จของงาน'} {j.job_no} · {j.title or j.model}" + (" ★" if mine and way == OUT else ""),
                                 j.job_no)
        needs = [i for i in range(self.job.count()) if self.job.itemText(i).endswith("★")]
        if way == OUT and needs:  # the job that needs this item first
            self.job.setCurrentIndex(needs[0])
        elif way == IN and made and self.job.count() > 1:
            self.job.setCurrentIndex(1)
        self.job.currentIndexChanged.connect(lambda _i: self._check())
        form.addRow("เบิกให้" if way == OUT else "มาจาก", self.job)
        self.ref = QLineEdit()
        self.ref.setPlaceholderText("เลขที่ PO / ใบส่งของ (ถ้ามี)")
        form.addRow("อ้างอิง", self.ref)
        form.setRowVisible(self.ref, way == IN)
        self.note = QLineEdit()
        self.note.setPlaceholderText("ใครเบิก ใช้ทำอะไร" if way == OUT else "หมายเหตุ")
        form.addRow("หมายเหตุ", self.note)
        lay.addLayout(form)
        self.after = QLabel()
        self.after.setWordWrap(True)
        lay.addWidget(self.after)
        self.problem = _problem(lay)
        row = QHBoxLayout()
        self.draft_btn = button("เก็บเป็นใบร่าง", tooltip="ยอดยังไม่เปลี่ยน – ตรวจและบันทึกได้ที่หน้า เบิก / รับ สต็อก")
        self.draft_btn.clicked.connect(lambda: self.save(False))
        row.addWidget(self.draft_btn)
        row.addStretch(1)
        no = button("ยกเลิก")
        no.clicked.connect(self.reject)
        row.addWidget(no)
        self.ok = button("บันทึก ตัดยอดเลย" if way == OUT else "บันทึก รับเข้าเลย", "primary", "ยอดในโปรแกรมเปลี่ยนทันที")
        self.ok.setDefault(True)
        self.ok.clicked.connect(lambda: self.save(True))
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.setMinimumWidth(460)
        self._check()
        self.qty.setFocus()
        self.qty.selectAll()

    def _check(self) -> None:
        q, now, unit = self.qty.value(), self.item.on_hand, self.item.unit_name
        left = round(now - q if self.way == OUT else now + q, 6)
        short = self.way == OUT and left < 0
        self.after.setText(f"คงเหลือ {now:g} → <b>{left:g}</b> {unit}" + (
            "<br>ยอดในระบบไม่พอ – นับของจริงก่อน หรือเก็บเป็นใบร่างไว้" if short else ""))
        self.after.setStyleSheet("color:#C23030;" if short else "")
        self.ok.setEnabled(q > 0 and not short and self.state.can(Perm.DOC_POST))
        self.draft_btn.setEnabled(q > 0 and self.state.can(Perm.DOC_DRAFT))

    def save(self, post: bool) -> None:
        state, item = self.state, code_finder(self.state.stock)(self.item.code)
        if item is None:
            self.reject()
            return
        if post and self.way == OUT and item.on_hand < self.qty.value():  # a phone took some meanwhile
            self.item = item
            self._check()
            return
        job = next((j for j in state.jobs if j.job_no == self.job.currentData()), None)
        part = job is not None and any(_key(p.code) == _key(item.code) for p in job.parts)
        note = self.note.text().strip()
        kind = ("PD" if job else "OU") if self.way == OUT else ("FR" if job else "RR")
        remark = ("จ่ายชิ้นส่วนประกอบกระบะ" if part else "จ่ายวัตถุดิบ") if kind == "PD" else ""  # as the documents of a job
        words = f"{'เบิก' if self.way == OUT else 'รับ'} {item.code} {self.qty.value():g} {item.unit_name}"
        doc = None
        try:
            doc = state.ledger.new_doc(
                kind, [DocLine(item.code, item.name, self.qty.value(), item.unit_name, self.service._warehouse(), item.unit_cost)],
                job=job.job_no if job else "", ref=self.ref.text().strip() if kind == "RR" else "",
                remark=" – ".join(x for x in (remark, note) if x), created_by=state.who())
            if not post:
                state.save_library()
                state.ledger_changed.emit()
                self.message = f"{words} – เก็บเป็นใบร่าง {doc.doc_no}"
            else:
                now = code_finder(state.stock)(self.item.code)
                if self.way == OUT and now is not None and now.on_hand < self.qty.value():  # the news came with the number
                    raise NotSaved(f"ยอด {now.code} เพิ่งเปลี่ยนเป็น {now.on_hand:g} – ตรวจแล้วบันทึกอีกครั้ง")
                try:
                    state.post_job_doc(doc)
                except AccessDenied as e:
                    self.message = f"{e} – เก็บเป็นใบร่าง {doc.doc_no}"
                    state.save_library()
                else:
                    self.message = f"{words} แล้ว ({doc.doc_no}) – รอคีย์เข้า Express"
        except NotSaved as e:  # the main PC is away, or somebody took from the same shelf a moment ago
            if doc is not None:
                state.ledger.docs = without(state.ledger.docs, doc)
            self.item = code_finder(state.stock)(self.item.code) or self.item
            self._check()
            self.problem.setText(e.text)
            return
        state.notify(self.message)
        self.accept()


class CountOne(QDialog):
    """นับรายการเดียว: type what is on the shelf, see the difference, save."""

    def __init__(self, state, service, item, parent=None):
        super().__init__(parent)
        self.state, self.service, self.item = state, service, item
        self.item_before = item.on_hand  # the item itself changes when a phone or a document moves it
        self.message = ""
        self.setWindowTitle("นับสต็อก")
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{item.code}</b><br>{item.name}")
        head.setWordWrap(True)
        lay.addWidget(head)
        form = QFormLayout()
        form.addRow("ในระบบ", QLabel(f"{item.on_hand:g} {item.unit_name}"))
        self.qty = _amount(max(0.0, item.on_hand))
        self.qty.setDecimals(3 if item.unit_name in ("กก.", "กิโลกรัม", "เมตร", "ลิตร") else 0)
        self.qty.setSuffix(f" {item.unit_name}" if item.unit_name else "")
        self.qty.valueChanged.connect(lambda _v: self._check())
        form.addRow("นับได้จริง", self.qty)
        lay.addLayout(form)
        self.diff = QLabel()
        self.diff.setWordWrap(True)
        lay.addWidget(self.diff)
        self.problem = _problem(lay)
        row = QHBoxLayout()
        row.addStretch(1)
        no = button("ยกเลิก")
        no.clicked.connect(self.reject)
        row.addWidget(no)
        self.ok = button("บันทึกยอดนับ", "primary")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.save)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.setMinimumWidth(400)
        self._check()
        self.qty.setFocus()
        self.qty.selectAll()

    def _check(self) -> None:
        d = round(self.qty.value() - self.item_before, 6)
        after = "" if not d else " – บันทึกแล้วปรับยอดทันที" if self.state.can(Perm.DOC_POST_AJ) else " – ส่งใบปรับยอดให้บัญชีบันทึก"
        self.diff.setText("ตรงกับระบบ" if not d else f"ต่าง <b>{d:+g}</b> {self.item.unit_name}{after}")
        self.ok.setEnabled(self.state.can(Perm.DOC_DRAFT))

    def save(self) -> None:
        item = code_finder(self.state.stock)(self.item.code)
        if item is None:
            self.reject()
            return
        if abs(item.on_hand - self.item_before) > 1e-3:
            self.item, self.item_before = item, item.on_hand
            self.diff.setText(f"ยอดในระบบเพิ่งเปลี่ยนเป็น {item.on_hand:g} – ตรวจอีกครั้งแล้วกดบันทึก")
            return
        try:
            self.message = save_counts(self.state, self.service, [(item, self.qty.value(), item.on_hand)])
        except NotSaved as e:
            self.item = code_finder(self.state.stock)(self.item.code) or self.item
            self.item_before = self.item.on_hand
            self._check()
            self.problem.setText(e.text)
            return
        self.accept()
