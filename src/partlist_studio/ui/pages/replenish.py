"""Tab of สโตร์ / คลังสินค้า: Min / Max from real usage and the reorder warning."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QWidget

from ...core.production import reserved_by_jobs
from ...core.shelf import NotSaved
from ...core.purchasing import RequestLine, of_state, on_order
from ...core.replenish import (REPLENISH_HEADERS, RS_NEAR, RS_ORDER, RS_ORDER_STATES, ReplenishParams, apply_min_max,
                               compute, export_replenish, replenish_row)
from ..saving import SharedBoxes
from ..state import AppState
from ..widgets import FlowLayout, StatusChipRow, button, empty_hint, fill, labeled, selected_rows, table


class ReplenishTab(QWidget):
    def __init__(self, state: AppState, actions, parent=None):
        super().__init__(parent)
        self.state, self.actions = state, actions
        self.lines = []
        self.on_request = None  # given by the page: opens a ใบขอซื้อ with these lines
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        p = state.settings.replenish
        bar = QWidget()  # wraps on a laptop screen instead of making the page wider than it
        row = FlowLayout(bar)
        self.lead = self._spin(p.lead_days, " วัน")
        self.review = self._spin(p.review_days, " วัน")
        self.service = QComboBox()
        for v in (0.90, 0.95, 0.98, 0.99):
            self.service.addItem(f"{v:.0%}", v)
        self.service.setCurrentIndex([0.90, 0.95, 0.98, 0.99].index(p.service) if p.service in (0.9, 0.95, 0.98, 0.99) else 1)
        self.history = QSpinBox()
        self.history.setRange(7, 730)
        self.history.setValue(p.history_days)
        self.history.setSuffix(" วัน")
        self.beds = self._spin(p.default_beds, " คัน")
        self.batch = self._spin(p.batch_beds, " คัน")
        for label, w in (("ระยะเวลาสั่งของ", self.lead), ("รอบสั่ง", self.review), ("ระดับบริการ", self.service),
                         ("ข้อมูลย้อนหลัง", self.history), ("ไม่มีประวัติ: Min สำรอง", self.beds),
                         ("+ สั่งเพิ่ม", self.batch)):
            row.addWidget(labeled(label, w))
        self._shared = SharedBoxes(state, [(w.value, w.setValue) for w in (self.lead, self.review, self.history, self.beds, self.batch)]
                                   + [(self.service.currentData, lambda v: self.service.setCurrentIndex(max(0, self.service.findData(v))))])
        state.settings_changed.connect(self._show_params)
        lay.addWidget(bar)
        row = QHBoxLayout()
        run = button("คำนวณ Min / Max", "accent", "คำนวณ Min/Max ที่แนะนำจากยอดใช้จริงและระยะเวลาสั่งของ")
        run.clicked.connect(self.run)
        row.addWidget(run)
        self.chips = StatusChipRow(list(RS_ORDER_STATES), hide_zero=True)
        row.addLayout(self.chips)
        lay.addLayout(row)
        self.hint = QLabel("ยอดใช้จริง = ใบเบิก PD/OU ในโปรแกรม + ช่อง จ่ายออก รายวันของแท็บ สต๊อกเหล็ก · "
                           "ไม่มีประวัติ = ค่าเริ่มต้นจากแบบกระบะ (จำนวนต่อคัน × คันสำรอง) · จองให้งาน = ชิ้นส่วนจากสต็อกที่งานผลิตเปิดอยู่จองไว้ · "
                           "สั่งแล้ว รอรับ = PO / ใบขอซื้อที่ของยังไม่มา (ไม่ถูกเตือนให้สั่งซ้ำ)")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.table = table(REPLENISH_HEADERS, [130, 230, 50, 75, 80, 60, 105, 95, 90, 75, 75, 85, 85, 140, 140])
        empty_hint(self.table, lambda: "กด คำนวณ Min / Max" if self.state.stock.items else
                   "ยังไม่มีสต็อก – นำเข้าไฟล์สต็อกที่แท็บ สต็อกสโตร์ ก่อน")
        lay.addWidget(self.table, 1)
        bar = QWidget()
        row = FlowLayout(bar, 8, 8)
        for text, slot, kind, tip in (
                ("ใช้ Min / Max ที่แนะนำ", self.apply, "", "ตั้ง Min/Max ของทุกรายการตามค่าที่แนะนำ (เก็บในโปรแกรม)"),
                ("ส่งออก Min/Max (Excel)", lambda: self.export(False), "", "ตาราง Min/Max ทุกรายการเป็น Excel"),
                ("ส่งออกรายการต้องสั่ง (Excel)", lambda: self.export(True), "", "เฉพาะรายการที่ต่ำกว่า Min พร้อมจำนวนที่ควรสั่ง"),
                ("ทำใบขอซื้อ…", self.request, "primary",
                 "ใบขอซื้อของแถวที่เลือก หรือทุกรายการที่ต่ำกว่า Min – ติดตามได้จนของมาครบที่แท็บ ใบสั่งซื้อ (PO)")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addWidget(bar)

    @staticmethod
    def _spin(value: float, suffix: str) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(0, 999)
        s.setDecimals(0)
        s.setValue(value)
        s.setSuffix(suffix)
        return s

    def params(self) -> ReplenishParams:
        p = ReplenishParams(self.lead.value(), self.review.value(), self.service.currentData(), self.history.value(),
                            self.beds.value(), self.batch.value())
        self._shared.save(lambda: setattr(self.state.settings, "replenish", p))
        return p

    def _show_params(self) -> None:
        p = self.state.settings.replenish
        self._shared.load([p.lead_days, p.review_days, p.history_days, p.default_beds, p.batch_beds, p.service])

    def run(self) -> None:
        params = self.params()
        data = self.state.po_data
        coming = {k: v.total for k, v in on_order(of_state(self.state)).items()}
        self.lines = compute(self.state.stock, params, self.state.ledger.daily_out(), reserved_by_jobs(self.state.jobs),
                             self.state.models, coming=coming, bought=data.bought if data is not None else None)
        fill(self.table, [replenish_row(x) for x in self.lines], status_col=14)
        counts = {}
        for x in self.lines:
            counts[x.status] = counts.get(x.status, 0) + 1
        self.chips.set_counts(counts)
        n = counts.get(RS_ORDER, 0)
        self.state.notify(f"Min/Max {len(self.lines)} รายการ · ต้องสั่งซื้อ {n} · ใกล้ Min {counts.get(RS_NEAR, 0)}")

    def showEvent(self, event):  # noqa: N802 - the first time the tab is opened: the numbers at once
        super().showEvent(event)
        if not self.lines and self.state.stock.items:
            QTimer.singleShot(0, self.run)

    def apply(self) -> None:
        if not self.lines:
            self.run()
        here = {id(i) for i in self.state.stock.items}
        if self.state.role != "alone" and any(x.item is not None and (id(x.item) not in here or x.item.min_qty != x.min_now
                                                                      or x.item.max_qty != x.max_now) for x in self.lines):
            self.run()  # the stock was read again, or somebody set a Min / Max meanwhile
            raise NotSaved("สต็อกหรือ Min/Max เพิ่งเปลี่ยนจากเครื่องอื่น – คำนวณใหม่ให้แล้ว ตรวจแล้วกดอีกครั้ง")
        n = apply_min_max(self.lines)
        self.state.rebuild_stock()
        self.run()
        self.state.notify(f"ใช้ Min/Max ที่แนะนำ {n} รายการ (เก็บในแหล่งสต็อกของโปรแกรม)")

    def request(self) -> None:
        if not self.lines:
            self.run()
        chosen = [self.lines[r] for r in selected_rows(self.table)]
        rows = [x for x in chosen if x.code] if len(chosen) > 1 or (chosen and chosen[0].order_qty) else \
            [x for x in self.lines if x.order_qty > 0]
        if not rows:
            self.state.notify("ไม่มีรายการที่ต่ำกว่า Min – เลือกแถวที่ต้องการขอซื้อก่อน")
        elif self.on_request is not None:
            self.on_request([RequestLine(x.code, x.name, x.order_qty or 1, x.unit) for x in rows])

    def export(self, only_orders: bool) -> None:
        if not self.lines:
            self.run()
        path = self.actions.save_path("ใบขอซื้อ (ร่าง)" if only_orders else "Min / Max",
                                      "ใบขอซื้อตามจุดสั่งซื้อ.xlsx" if only_orders else "MinMax.xlsx",
                                      "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            export_replenish(self.lines, path, self.params(), only_orders)
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")
