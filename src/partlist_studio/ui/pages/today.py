"""งานวันนี้ของสโตร์ - all that waits for the store on one page (core/store_today.py), each kind with the button that
does it: confirm what the phones sent, pick for a job, receive finished pieces, save the drafts, order, set locations."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QInputDialog, QLabel, QPushButton, QVBoxLayout, QWidget

from ...core.movements import ST_DRAFT
from ...core.production import job_documents
from ...core.purchasing import RequestLine
from ...core.store_map import norm
from ...core.store_today import EMPTY, TITLES
from ..count_dialog import CountDialog, print_sheet
from ..state import AppState
from ..widgets import FlowLayout, PageHeader, button, empty_hint, fill, selected_rows, table

COLUMNS = {
    "confirm": (["ส่งเมื่อ", "จาก", "รายการ", "ยืนยันที่"], [130, 150, 420]),
    "pick": (["งาน", "รายการ", "ลูกค้า", "กำหนดส่ง", "หยิบได้", "จาก (รายการ)"], [120, 280, 200, 100, 90]),
    "receive": (["งาน", "รายการ", "รหัส", "ชิ้น", "สถานะ"], [120, 260, 360, 70]),
    "draft": (["เลขที่", "ชนิด", "วันที่", "งาน", "บรรทัด", "หมายเหตุ"], [130, 220, 100, 120, 70]),
    "count": (["ช่องเก็บ", "รหัส", "รายการ", "ในระบบ", "หน่วย", "เหตุที่เลือก", "นับครั้งก่อน"], [110, 160, 300, 80, 70, 150]),
    "low": (["รหัส", "รายการ", "คงเหลือ", "ใช้ได้", "Min", "ต้องเพิ่ม", "เหตุผล", "สั่งไว้แล้ว", "งาน"], [150, 230, 70, 70, 60, 75, 95, 170]),
    "po": (["เลขที่", "ผู้จำหน่าย", "สถานะ", "มาแล้ว", "กำหนด", "รายการที่ค้าง"], [130, 220, 130, 70, 230]),
    "place": (["รหัส", "รายการ", "คงเหลือ", "หน่วย"], [160, 340, 90]),
    "express": (["เลขที่", "ชนิด", "วันที่", "งาน", "บรรทัด", "หมายเหตุ"], [130, 220, 100, 120, 70]),
}
HINTS = {
    "confirm": "ใบเบิก / รับ / หยิบ / ผลนับที่มือถือส่งมา – ตรวจแล้วยืนยัน ยอดสต็อกจึงเปลี่ยน",
    "pick": "งานที่มีชิ้นส่วนในสโตร์พร้อมหยิบ เรียงตามกำหนดส่ง",
    "receive": "ผลิตเสร็จแล้วแต่ยังไม่ได้รับเข้าสต็อก – ทำใบรับ (FR) แล้วกดบันทึก",
    "count": "โปรแกรมเลือกให้วันละไม่กี่รายการ เรียงตามช่องเก็บ เดินรอบเดียว – นับด้วยมือถือ หรือพิมพ์ใบนับแล้วคีย์ที่นี่",
    "draft": "ใบที่ร่างไว้ ยอดยังไม่เปลี่ยนจนกว่าจะกดบันทึก",
    "low": "ของที่งานต้องใช้แต่ขาด และของที่ต่ำกว่าจุดสั่งซื้อ – เลือกหลายแถวแล้วทำใบขอซื้อได้เลย",
    "po": "ใบขอซื้อที่ยังไม่ออก PO และ PO ที่ของยังมาไม่ครบ ใบที่เลยกำหนดขึ้นก่อน",
    "place": "ของที่มียอดแต่ยังไม่ได้ตั้งช่อง – ตั้งที่นี่ หรือสแกนป้ายช่องด้วยมือถือ",
    "express": "บันทึกในโปรแกรมแล้ว รอคีย์เข้า Express",
}
MAIN = {"confirm": "เปิดเพื่อตรวจและยืนยัน", "pick": "เปิดงาน", "receive": "ทำใบรับเข้า (FR)", "draft": "เปิดเอกสาร",
        "count": "บันทึกยอดนับ…", "low": "ทำใบขอซื้อ…", "po": "ทำใบรับของ (RR)", "place": "ตั้งตำแหน่งเก็บ…",
        "express": "ไปหน้า Express"}
MORE = {"pick": ("พิมพ์ใบจัดชุด…", "พิมพ์ใบจัดชุดของงานที่เลือก"), "count": ("พิมพ์ใบนับ…", "ตารางเรียงตามช่องเก็บ ให้ถือไปนับ"),
        "low": ("ดู Min / Max", "จุดสั่งซื้อที่คำนวณจากยอดใช้จริง"), "po": ("ดูใบสั่งซื้อทั้งหมด", "ค้นหา ดูรายการในใบ ใส่เลขที่ PO ปิดใบ")}


def _day(iso: str) -> str:
    return "/".join(reversed(iso[:10].split("-"))) if iso else "-"


class TodayPage(QWidget):
    refreshed = Signal()

    def __init__(self, state: AppState, actions, hub, pages: dict, parent=None):
        super().__init__(parent)
        self.state, self.actions, self.hub, self.pages = state, actions, hub, pages
        self.key = ""  # the section shown ("" = the first with something in it)
        self.data: dict[str, dict] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(12)
        lay.addWidget(PageHeader("งานวันนี้ของสโตร์", "ของที่รอสโตร์ทำทั้งหมดอยู่หน้าเดียว – แตะช่อง แล้วกดปุ่มเพื่อทำต่อ"))
        tiles = QWidget()
        flow = FlowLayout(tiles, 10, 10)
        self.tiles: dict[str, QPushButton] = {}
        for key, title in TITLES.items():
            b = QPushButton()
            b.setObjectName("TodayTile")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(HINTS[key])
            b.setAccessibleName(title)
            b.clicked.connect(lambda _c=False, k=key: self.show_section(k))
            self.tiles[key] = b
            flow.addWidget(b)
        lay.addWidget(tiles)
        row = QHBoxLayout()
        self.caption = QLabel()
        self.caption.setObjectName("CardTitle")
        self.caption.setWordWrap(True)
        row.addWidget(self.caption, 1)
        self.more = button("")
        self.more.clicked.connect(self.run_more)
        row.addWidget(self.more)
        self.main = button("", "primary")
        self.main.clicked.connect(self.run)
        row.addWidget(self.main)
        lay.addLayout(row)
        self.hint = QLabel()
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.table = table(["", ""])
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        empty_hint(self.table, lambda: EMPTY.get(self.key, ""))
        self.table.itemSelectionChanged.connect(self._buttons)
        self.table.doubleClicked.connect(lambda _i: self.run())
        lay.addWidget(self.table, 1)
        self._due = QTimer(self)  # many signals in a row: one refresh
        self._due.setSingleShot(True)
        self._due.setInterval(150)
        self._due.timeout.connect(self.refresh)
        for signal in (state.jobs_changed, state.stock_changed, state.ledger_changed, state.catalog_changed, state.orders_changed,
                       hub.changed):
            signal.connect(self._later)
        self.refresh()

    def _later(self, *_args) -> None:
        self._due.start()

    def refresh(self) -> None:
        today = self.hub.service.today(all_rows=True)
        self.data = {s["key"]: s for s in today["sections"]}
        for key, b in self.tiles.items():
            s = self.data[key]
            b.setText(f"{s['count']:,}\n{s['title']}")
            tone = s["tone"] if s["count"] else "none"
            if b.property("tone") != tone:
                b.setProperty("tone", tone)
                b.style().unpolish(b)
                b.style().polish(b)
        window = self.window()
        if hasattr(window, "set_nav_badge"):
            window.set_nav_badge("today", today["to_do"])
        self.show_section(self.key or next((k for k, s in self.data.items() if s["count"]), "confirm"), keep=True)
        self.refreshed.emit()

    # ---- one kind of work ------------------------------------------------------------------------------------
    def show_section(self, key: str, keep: bool = False) -> None:
        same = key == self.key
        marked = {self._ident(r) for r in self.selected()} if keep and same else set()
        self.key = key
        for k, b in self.tiles.items():
            b.setChecked(k == key)
        s = self.data[key]
        self.caption.setText(f"{s['title']} ({s['count']:,})")
        self.hint.setText(HINTS[key] if key != "count" else f"{self._progress()}{HINTS[key]}")
        self.main.setText(MAIN[key])
        self.more.setVisible(key in MORE)
        if key in MORE:
            self.more.setText(MORE[key][0])
            self.more.setToolTip(MORE[key][1])
        heads, widths = COLUMNS[key]
        if not same or self.table.columnCount() != len(heads):
            self.table.setRowCount(0)
            self.table.setColumnCount(len(heads))
            self.table.setHorizontalHeaderLabels(heads)
            for i, w in enumerate(widths):
                self.table.setColumnWidth(i, w)
        rows = s["rows"]
        fill(self.table, [self._cells(key, r) for r in rows], data=rows)
        self.table._empty_hint.update()
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        for i, r in enumerate(rows):
            if self._ident(r) in marked or (not marked and i == 0):
                self.table.selectRow(i)
        self.table.setSelectionMode(mode)
        self._buttons()

    @staticmethod
    def _ident(row: dict) -> str:
        return str(row.get("id") or row.get("no") or row.get("doc_no") or row.get("job_no") or row.get("code"))

    @staticmethod
    def _cells(key: str, r: dict) -> list:
        if key == "confirm":
            return [f"{_day(r['created'])} {r['created'][11:16]}", r["by"], r["summary"],
                    "คอม หรือมือถือที่มีสิทธิ์" if r["phone_ok"] else "คอม (บัญชี)"]
        if key == "pick":
            return [r["job_no"], r["title"], r["sub"], _day(r["due"]) + (" เลยกำหนด" if r["overdue"] else ""), r["pieces"],
                    f"{r['ready']}/{r['lines']}"]
        if key == "receive":
            return [r["job_no"], r["title"], ", ".join(c["code"] for c in r["codes"]), r["pieces"],
                    "มีใบรับรออยู่แล้ว" if r["waiting"] else ""]
        if key == "low":
            return [r["code"], r["name"], r["on_hand"], r["free"], r["min"] or "", r["need"], r["why"], r["ordered"], ", ".join(r["jobs"])]
        if key == "count":
            return [r["location"], r["code"], r["name"], r["on_hand"], r["unit"],
                    "มือถือส่งแล้ว รอยืนยัน" if r["waiting"] else r["why"], r["last"]]
        if key == "po":
            when = f"เลยกำหนด · ค้างมา {r['days']} วัน" if r["late"] else (f"ภายใน {r['expected']}" if r["expected"] else "")
            return [r["no"], r["vendor"], r["status"], f"{r['came']:.0%}" if r["is_open"] else "", when,
                    ", ".join(r["codes"]) + (f" และอีก {r['left'] - 3}" if r["left"] > 3 else "")]
        if key == "place":
            return [r["code"], r["name"], r["on_hand"], r["unit"]]
        return [r["doc_no"], r["type_name"], _day(r["date"]), r["job"], r["lines"], r["remark"]]

    def selected(self) -> list[dict]:
        return [self.table.item(i, 0).data(Qt.UserRole) for i in selected_rows(self.table)]

    def _buttons(self) -> None:
        rows = self.selected()
        self.main.setEnabled(bool(rows))
        self.more.setEnabled(bool(rows) or self.key in ("low", "po"))
        if self.key == "po":
            self.main.setText("เปิดใบขอซื้อ" if rows and not rows[0]["is_open"] else MAIN["po"])

    def run(self) -> None:
        """The button of the section, for the row(s) chosen."""
        rows = self.selected()
        if not rows:
            return
        first = rows[0]
        if self.key == "confirm":
            self.actions.go("mobile")
            self.pages["mobile"].open_submission(first["id"])
        elif self.key == "pick":
            self._open_job(first["job_no"])
        elif self.key == "receive":
            self.receive(first["job_no"])
        elif self.key == "draft":
            self.actions.go("movements")
            self.pages["movements"].open_doc(first["doc_no"])
        elif self.key == "count":
            self.count()
        elif self.key == "low":
            self.request(rows)
        elif self.key == "po":
            self.open_order(first["no"], receive=first["is_open"])
        elif self.key == "place":
            self.set_location([r["code"] for r in rows])
        else:
            self.actions.go("express")

    def run_more(self) -> None:
        if self.key == "pick":
            self.print_kitting()
        elif self.key == "count":
            print_sheet(self.state, self.hub.service, self.actions)
        elif self.key == "low":
            self.actions.go("stock")
            self.pages["stock"].tabs.setCurrentIndex(2)
        elif self.key == "po":
            rows = self.selected()
            self.open_order(rows[0]["no"] if rows else "")

    # ---- นับ · ขอซื้อ · รับตาม PO ----------------------------------------------------------------------------------
    def _progress(self) -> str:
        c = self.hub.service.count_today()
        if not c["total"]:
            return ""
        return f"วันนี้ {c['done']}/{c['today']} · ทั้งสโตร์นับแล้ว {c['counted']:,}/{c['total']:,} ({c['counted'] / c['total']:.0%}) – "

    def count(self):
        dlg = CountDialog(self.state, self.hub.service, self.actions, self)
        dlg.finished.connect(lambda _r: self.refresh())
        dlg.open()
        return dlg

    def request(self, rows: list[dict]) -> None:
        """A ใบขอซื้อ of the rows chosen; what is ordered already is left out unless only such rows were chosen."""
        rows = [r for r in rows if not r["ordered"]] or rows
        self.pages["stock"].orders.new_request([RequestLine(r["code"], r["name"], r["need"] or 1, r["unit"]) for r in rows])

    def open_order(self, no: str, receive: bool = False) -> None:
        tab = self.pages["stock"].orders
        self.actions.go("stock")
        self.pages["stock"].tabs.setCurrentWidget(tab)
        tab.show_order(no)
        if receive:
            tab.receive()

    def _open_job(self, job_no: str) -> None:
        self.actions.go("production")
        self.pages["production"]._select_job(job_no)

    def print_kitting(self) -> None:
        rows = self.selected()
        if rows and self.key == "pick":
            self._open_job(rows[0]["job_no"])
            self.pages["production"].export_kitting()

    def receive(self, job_no: str) -> None:
        """A draft FR of the finished pieces - the one that waits already, when there is one."""
        job = next((j for j in self.state.jobs if j.job_no == job_no), None)
        if job is None:
            return
        sub = next((s for s in self.hub.service.pending() if s.kind == "doc" and s.step == "FR" and s.job_no == job_no), None)
        if sub is not None:  # a phone asked for it: confirm that one, not a second document
            self.actions.go("mobile")
            self.pages["mobile"].open_submission(sub.id)
            return
        doc = next((d for d in self.state.ledger.docs if d.doc_type == "FR" and d.job == job_no and d.status == ST_DRAFT), None)
        if doc is None:
            doc = next((d for d in job_documents(job, self.state.stock, self.state.ledger) if d.doc_type == "FR"), None)
            if doc is None:
                return
            doc.doc_no = self.state.ledger.next_no(doc.doc_type, doc.date)
            self.state.ledger.docs.append(doc)
            job.docs.append(doc.doc_no)
            self.state.save_jobs()
            self.state.ledger_changed.emit()
        self.actions.go("movements")
        self.pages["movements"].open_doc(doc.doc_no)
        self.state.notify(f"ร่าง {doc.doc_no} แล้ว – ตรวจจำนวนแล้วกด บันทึก")

    def set_location(self, codes: list[str]) -> None:
        known = [x["location"] for x in self.hub.service.locations("", 300)]
        text, ok = QInputDialog.getItem(self, "ตั้งตำแหน่งเก็บ", f"{len(codes)} รหัสที่เลือก → ช่อง (เลือก หรือพิมพ์ เช่น P-POST-04):",
                                        ["", *known], 0, True)
        text = norm(text)
        if not ok or not text:
            return
        for code in codes:
            before = self.state.catalog.location_of(code)
            self.state.catalog.set_location(code, text)
            self.state.log("stock.location", "item", code, {"location": before}, {"location": text})
        self.state.save_catalog()
        self.state.notify(f"ตั้งตำแหน่ง {len(codes)} รหัส → {text}")
