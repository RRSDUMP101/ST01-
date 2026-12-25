"""ใบสั่งซื้อ (PO): ใบขอซื้อ → PO → รับบางส่วน → ค้างรับ, of Express and of this program on one list (core/purchasing.py)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...core import purchasing
from ...core.access import Perm
from ...core.movements import ST_DRAFT, be_date
from ...core.purchasing import OLD_DAYS, PO_CANCEL, PO_CLOSED, PR_WAIT, Order
from ...core.smart_search import find as find_rows
from ..state import AppState
from ..widgets import FlowLayout, button, empty_hint, fill, selected_rows, table

SHOW = {"open": "ค้างรับ (รวมใบขอซื้อ)", "late": "เลยกำหนด", "asked": "ขอซื้อ รอออก PO", "old": f"ค้างนานเกิน {OLD_DAYS} วัน",
        "done": "รับครบ / ปิดแล้ว", "all": "ทั้งหมด"}
HEADS = ["เลขที่", "ใบขอซื้อ", "วันที่สั่ง", "ผู้จำหน่าย", "อ้างอิง", "สถานะ", "มาแล้ว", "กำหนด", "หมายเหตุ"]
LINE_HEADS = ["รหัสสินค้า", "รายการ", "สั่ง", "รับแล้ว", "ค้างรับ", "หน่วย", "คงเหลือในสต็อก"]


class OrdersTab(QWidget):
    def __init__(self, state: AppState, actions, parent=None):
        super().__init__(parent)
        self.state, self.actions = state, actions
        self.hub = self.feed = None  # given by the window once they exist (connect_to)
        self.rows: list[Order] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        row = QHBoxLayout()
        self.source = QLabel()
        self.source.setObjectName("Hint")
        self.source.setWordWrap(True)
        row.addWidget(self.source, 1)
        self.again = button("อ่านใหม่", tooltip="อ่านใบสั่งซื้อจาก Express อีกครั้งเดี๋ยวนี้ (ปกติโปรแกรมอ่านเองทุก 5 นาที)")
        self.again.clicked.connect(lambda: self.feed and self.feed.refresh(True))
        row.addWidget(self.again)
        folder = self.folder_btn = button("ตั้งโฟลเดอร์ข้อมูล Express…", tooltip="โฟลเดอร์ข้อมูลบริษัทใน Express (มี ISINFO.DBF) – ใช้ร่วมกับ Auto-key")
        folder.clicked.connect(self.pick_folder)
        row.addWidget(folder)
        lay.addLayout(row)
        bar = QWidget()
        flow = FlowLayout(bar, 10, 6)
        self.show_what = QComboBox()
        for key, text in SHOW.items():
            self.show_what.addItem(text, key)
        self.show_what.currentIndexChanged.connect(lambda _i: self.refresh())
        flow.addWidget(self.show_what)
        self.find = QLineEdit()
        self.find.setPlaceholderText("ค้นหา เลขที่ / ร้าน / รหัส / ชื่อสินค้า")
        self.find.setMinimumWidth(240)
        self.find.setClearButtonEnabled(True)
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(200)
        self._typing.timeout.connect(self.refresh)
        self.find.textChanged.connect(lambda _t: self._typing.start())
        flow.addWidget(self.find)
        self.count = QLabel()
        flow.addWidget(self.count)
        lay.addWidget(bar)
        buttons = QWidget()
        actions_row = FlowLayout(buttons, 8, 8)
        lay.addWidget(buttons)
        split = QSplitter(Qt.Vertical)
        self.table = table(HEADS, [110, 110, 85, 200, 120, 120, 60, 200])
        empty_hint(self.table, self._empty)
        self.table.itemSelectionChanged.connect(self._show_lines)
        self.table.doubleClicked.connect(lambda _i: self.receive())
        split.addWidget(self.table)
        self.lines = table(LINE_HEADS, [160, 320, 80, 80, 80, 70])
        split.addWidget(self.lines)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        self.receive_btn = button("ทำใบรับของ (RR)", "primary", "ร่างใบรับจากรายการที่ค้าง แก้จำนวนตามที่นับได้จริงแล้วกดบันทึก")
        self.receive_btn.clicked.connect(self.receive)
        self.new_btn = button("ใบขอซื้อใหม่…", "accent", "ขอซื้อสินค้า – เลือกจากสต็อก หรือพิมพ์เอง")
        self.new_btn.clicked.connect(lambda: self.new_request())
        self.po_btn = button("ใส่เลขที่ PO…", tooltip="ใบขอซื้อนี้ออก PO แล้ว: เลือก PO ของ Express หรือพิมพ์เลขที่")
        self.po_btn.clicked.connect(self.set_po)
        self.close_btn = button("ปิด / ยกเลิกใบขอซื้อ…", tooltip="ของไม่มาแล้ว หรือไม่ซื้อแล้ว – เฉพาะใบที่ทำในโปรแกรม (PO ใน Express ปิดที่ Express)")
        self.close_btn.clicked.connect(self.close_request)
        self.print_btn = button("พิมพ์ใบขอซื้อ (Excel)…", tooltip="ใบขอซื้อของแถวที่เลือก เพื่อเซ็น หรือใช้คีย์ PO")
        self.print_btn.clicked.connect(self.print_request)
        out = button("ส่งออกรายการค้างรับ (Excel)…", tooltip="ทุกบรรทัดที่ยังไม่มา ตามตัวกรองด้านบน – ใช้โทรตามร้าน")
        out.clicked.connect(self.export)
        for b in (self.receive_btn, self.new_btn, self.po_btn, self.close_btn, self.print_btn, out):
            actions_row.addWidget(b)
        self._buttons()

    def connect_to(self, hub, feed) -> None:
        self.hub, self.feed = hub, feed
        feed.changed.connect(self._source)
        self._due = QTimer(self)
        self._due.setSingleShot(True)
        self._due.setInterval(150)
        self._due.timeout.connect(lambda: self.refresh() if self.isVisible() else None)
        for signal in (self.state.orders_changed, self.state.ledger_changed, self.state.stock_changed, hub.changed):
            signal.connect(lambda *_a: self._due.start())
        self._source()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self.feed is not None:
            self.feed.refresh()
            self.refresh()

    def _source(self) -> None:
        self.source.setText(self.feed.status())
        self.again.setEnabled(self.feed.can_read)
        self.folder_btn.setVisible(self.state.role != "joined")  # the main PC reads Express for all

    def _empty(self) -> str:
        if self.find.text().strip():
            return "ไม่พบใบที่ค้นหา"
        if self.state.po_data is None and not self.state.requests.requests:
            return "ยังไม่มีใบสั่งซื้อ – ตั้งโฟลเดอร์ข้อมูล Express เพื่อดึง PO มาให้เอง หรือกด ใบขอซื้อใหม่"
        return {"late": "ไม่มีใบที่เลยกำหนด", "open": "ไม่มีของค้างรับ", "asked": "ไม่มีใบขอซื้อที่รอออก PO"}.get(self.show_what.currentData(), "ไม่มีรายการ")

    # ---- the list ------------------------------------------------------------------------------------------------
    def show_kind(self, key: str) -> None:
        self.show_what.setCurrentIndex(self.show_what.findData(key))

    def show_order(self, no: str) -> None:
        """Choose this order in the list ("" = just the open ones)."""
        self.find.blockSignals(True)
        self.find.clear()
        self.find.blockSignals(False)
        o = self.hub.service.order(no) if no else None
        self.show_kind("open" if o is None or (o.is_open and not o.old) or o.status == PR_WAIT else "old" if o.old else "all")
        self.refresh()
        row = next((i for i, x in enumerate(self.rows) if o is not None and x.no == o.no), -1)
        if row >= 0:
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))

    def _wanted(self) -> list[Order]:
        orders = self.hub.service.orders()
        kind = self.show_what.currentData()
        rows = {"open": lambda o: (o.is_open and not o.old) or o.status == PR_WAIT, "late": lambda o: o.late,
                "asked": lambda o: o.status == PR_WAIT, "old": lambda o: o.old,
                "done": lambda o: not o.is_open and o.status != PR_WAIT, "all": lambda o: True}[kind]
        found = [o for o in orders if rows(o)]
        if kind not in ("done", "all"):
            found = purchasing.sort_for_work(found)
        text = self.find.text().strip()
        if text:
            hits = find_rows(text, [(o.no, o.pr_no, o.vendor, o.ref, *(f"{x.code} {x.name}" for x in o.lines)) for o in found])
            found = [found[i] for i, _s in hits]
        return found

    def refresh(self) -> None:
        if self.hub is None:
            return
        keep = self.order()
        self.rows = self._wanted()
        fill(self.table, [self._cells(o) for o in self.rows], status_col=5)
        self.table._empty_hint.update()
        orders = self.hub.service.orders()
        n = {k: sum(1 for o in orders if f(o)) for k, f in (("open", lambda o: o.is_open and not o.old), ("late", lambda o: o.late),
                                                           ("asked", lambda o: o.status == PR_WAIT), ("old", lambda o: o.old))}
        self.count.setText(f"ค้างรับ {n['open']:,} ใบ · เลยกำหนด {n['late']:,} · รอออก PO {n['asked']:,} · ค้างนาน {n['old']:,}")
        row = next((i for i, o in enumerate(self.rows) if keep is not None and o.no == keep.no), 0)
        if self.rows:
            self.table.selectRow(row)
        self._show_lines()

    @staticmethod
    def _cells(o: Order) -> list:
        when = ""
        if o.is_open and o.old:
            when = f"ค้างมา {o.days:,} วัน"
        elif o.is_open:
            when = f"เลยกำหนด · ค้างมา {o.days} วัน" if o.late else f"ภายใน {be_date(o.expected)}"
        elif o.status == PR_WAIT and o.expected:
            when = f"ต้องการ {be_date(o.expected)}"
        notes = []
        if o.is_open and not o.old and o.usual and not o.due:
            notes.append(f"ร้านนี้ปกติ {o.usual:g} วัน")
        if o.old:
            notes.append("น่าจะรับหรือยกเลิกไปแล้วแต่ยังไม่ปิดใน Express")
        if o.waiting:
            notes.append("มีใบรับรออยู่: " + ", ".join(o.waiting[:2]))
        return ["" if o.status == PR_WAIT else o.no, o.pr_no, be_date(o.date), o.vendor, o.ref, o.status,
                f"{o.came:.0%}" if o.status != PR_WAIT else "", when, " · ".join(notes)]

    def order(self) -> Order | None:
        rows = selected_rows(self.table)
        return self.rows[rows[0]] if rows and rows[0] < len(self.rows) else None

    def _show_lines(self) -> None:
        o = self.order()
        cells = []
        if o is not None:
            find = self.hub.service._find()
            for x in o.lines:
                item = find(x.code)
                cells.append([x.code, x.name, x.ordered, x.received, x.left or "ครบ", x.unit,
                              item.on_hand if item is not None else "ยังไม่มีในสต็อก"])
        fill(self.lines, cells)
        self._buttons()

    def _request(self, o: Order | None):
        return self.state.requests.find(o.pr_no) if o is not None and o.pr_no else None

    def _buttons(self) -> None:
        o = self.order() if self.hub is not None else None
        req = self._request(o)
        self.receive_btn.setEnabled(o is not None and o.is_open)
        self.po_btn.setEnabled(req is not None and not req.closed and (o.status == PR_WAIT or not o.express))
        self.close_btn.setEnabled(req is not None and not o.express and (o.is_open or o.status == PR_WAIT))
        self.print_btn.setEnabled(req is not None)

    # ---- doing -----------------------------------------------------------------------------------------------------
    def pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "โฟลเดอร์ข้อมูลบริษัทใน Express (มี ISINFO.DBF)", self.feed.folder or str(Path.home()))
        if path:
            self.feed.set_folder(path)

    def new_request(self, lines=None) -> list:
        """lines: what to start with (the low items chosen on another page). Answers the requests made."""
        from ..request_dialog import RequestDialog

        if not self.state.can(Perm.DOC_DRAFT):
            self.actions.error("ทำใบขอซื้อไม่ได้", "บทบาทนี้ดูได้อย่างเดียว")
            return []
        dlg = RequestDialog(self.state, list(lines or []), self.hub.service.on_order(), self)
        dlg.exec()
        if dlg.made:
            self.state.notify("บันทึกใบขอซื้อแล้ว: " + ", ".join(r.no for r in dlg.made))
            self.find.clear()
            self.show_kind("asked")
            self.refresh()
        return dlg.made

    def set_po(self) -> None:
        o = self.order()
        req = self._request(o)
        if req is None:
            return
        taken = [r.po_no for r in self.state.requests.requests if r.po_no and r is not req]
        choices = purchasing.po_choices(req, self.state.po_data, self.hub.service._find(), taken)
        text, ok = QInputDialog.getItem(self, "เลขที่ PO", f"{req.no} ออกเป็น PO เลขที่ (เลือก หรือพิมพ์):",
                                        [f"{no}  ·  {why}" for no, why in choices] or [req.po_no], 0, True)
        no = text.split("·")[0].strip().upper()
        if not ok or not no:
            return
        before, req.po_no = req.po_no, no
        found = next((p for p in self.state.po_data.orders if purchasing.ref_key(p.no) == purchasing.ref_key(no)), None) \
            if self.state.po_data is not None else None
        req.po_at = found.date.isoformat() if found else purchasing.now()[:10]
        self.state.log("pr.po", "pr", req.no, {"po_no": before}, {"po_no": no})
        self.state.save_orders()
        self.state.notify(f"{req.no} = {no}")
        self.show_order(no)

    def close_request(self) -> None:
        o = self.order()
        req = self._request(o)
        if req is None:
            return
        how = PO_CLOSED if o.came > 0 or req.po_no else PO_CANCEL
        reason, ok = QInputDialog.getItem(self, f"{how} {o.no}", "เหตุผล:", ["ได้ของครบแล้ว", "ร้านไม่มีของ", "ไม่ซื้อแล้ว", "สั่งซ้ำ"], 0, True)
        if not ok:
            return
        req.closed, req.closed_at, req.closed_by, req.reason = how, purchasing.now(), self.state.who(), reason.strip()
        self.state.log("pr.close", "pr", req.no, None, {"status": how}, reason=req.reason)
        self.state.save_orders()

    def receive(self) -> None:
        """A draft RR of what has not come - the one that waits already, when there is one."""
        o = self.order()
        if o is None or not o.is_open:
            return
        if o.waiting:
            doc = next((d for d in self.state.ledger.docs if d.doc_no in o.waiting and d.status == ST_DRAFT), None)
            sub = next((s for s in self.hub.service.pending() if s.ref and purchasing.ref_key(s.ref) == purchasing.ref_key(o.no)), None)
            if doc is not None:
                self._open(doc.doc_no)
                return
            if sub is not None:
                self.actions.go("mobile")
                self.actions.window.pages["mobile"].open_submission(sub.id)
                return
        if o.old and QMessageBox.question(self, "ใบเก่า", f"{o.no} ค้างมา {o.days} วันแล้ว รับของตามใบนี้จริงหรือ") != QMessageBox.Yes:
            return
        doc = purchasing.receipt(o, {i: x.left for i, x in enumerate(o.lines)}, self.hub.service._warehouse())
        page = self.actions.window.pages["movements"]
        made = page.new_doc("RR", doc.lines, vendor=doc.vendor, ref=doc.ref, remark=doc.remark, created_by=self.state.who())
        self.state.ledger_changed.emit()
        self._open(made.doc_no)
        self.state.notify(f"ร่าง {made.doc_no} แล้ว – แก้จำนวนให้ตรงกับที่นับได้จริง แล้วกด บันทึก")

    def _open(self, doc_no: str) -> None:
        self.actions.go("movements")
        self.actions.window.pages["movements"].open_doc(doc_no)

    def print_request(self) -> None:
        req = self._request(self.order())
        if req is None:
            return
        path = self.actions.save_path("ใบขอซื้อ", f"{req.no}.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            purchasing.export_request(req, path)
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")

    def export(self) -> None:
        path = self.actions.save_path("รายการค้างรับ", "PO ค้างรับ.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            purchasing.export_orders(self.rows, path, self.show_what.currentText())
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")
