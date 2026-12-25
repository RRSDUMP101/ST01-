"""เบิก/รับ สต็อก - stock documents (PD / OU / FR / RR / AJ), movement history, raw material per part."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QInputDialog, QDateEdit, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QMessageBox, QSplitter, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ...core.movements import (DOC_TYPES, HISTORY_HEADERS, ST_CANCELLED, ST_DRAFT, ST_POSTED, DocLine,
                               StockDoc, export_doc, export_history, history_rows, lines_from_parts,
                               lines_from_requirements)
from ...core import cancelled_docs, express_out
from ...core.access import AccessDenied, Perm
from ...core.production import RAW_HEADERS, RawUse, suggest_raw_uses
from ...core.shelf import Clash, NotSaved, key_of
from ...core.smart_search import find as find_rows
from ...core.stock import find_by_code
from ..cancelled_dialog import CancelledDialog
from ..saving import denied, shown_again, without
from ..state import AppState
from ..widgets import PageHeader, button, empty_hint, fill, selected_rows, table

LINE_COLS = ["รหัส", "รายละเอียด", "คลัง", "จำนวน", "หน่วย", "ราคาต่อหน่วย", "จำนวนเงิน", "หมายเหตุ"]
HINT_KEY = "cancelled/hint_seen"  # the hint about documents cancelled earlier is shown once on this PC
BOX_NAMES = {"date": "วันที่", "job": "งาน / SO", "department": "สำหรับแผนก", "remark": "หมายเหตุ", "vendor": "ผู้จำหน่าย",
             "ref": "อ้างอิง PO"}


class MovementsPage(QWidget):
    def __init__(self, state: AppState, actions, stock_page, parent=None):
        super().__init__(parent)
        self.state, self.actions, self.stock_page = state, actions, stock_page
        self.doc: StockDoc | None = None
        self._shown: StockDoc | None = None  # whose lines are in the table
        self._rows: list[DocLine] = []  # the line of every row: edited by itself, never by its number
        self._open = False  # the lines can be edited
        self._express_seen = ""  # the Express number the box was filled with
        self._lines_seen: list[dict] = []  # the lines as the table shows them
        self._loaded: dict[str, tuple[str, str]] = {}  # field -> what the box showed first, what the document had then
        self._raw_rows: list[RawUse] = []
        self._raw_shown: list[list] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(12)
        header = PageHeader("เบิก / รับ สต็อก และประวัติการเคลื่อนไหว",
                            "ใบเบิก/รับตามประเภทเอกสาร Express (PD จ่ายวัตถุดิบเพื่อผลิต · OU จ่ายใช้ภายใน · "
                            "FR รับสินค้าสำเร็จรูปจากการผลิต · RR รับสินค้า · AJ ปรับปรุงยอด) · บันทึกแล้วยอดในโปรแกรมเปลี่ยนทันที "
                            "และได้ร่างสำหรับคีย์เข้า Express")
        new = header.add_action(button("ใบใหม่ ▾", "primary"))
        menu = QMenu(new)
        for code, (name, _sign) in DOC_TYPES.items():
            menu.addAction(f"{code} – {name}", lambda c=code: self.new_doc(c))
        new.setMenu(menu)
        auto = header.add_action(button("ร่างจาก Part List (ยังไม่เปิดงาน) ▾",
                                        tooltip="มีงานผลิตแล้ว: ใช้ปุ่ม สร้างใบเบิก/รับ ในหน้า งานผลิต "
                                                "(ตัดเลเซอร์เสร็จ ระบบร่าง PD แผ่นเหล็กให้เอง)"))
        menu = QMenu(auto)
        menu.addAction("PD เบิกวัตถุดิบ (ตามผลตรวจวัตถุดิบ)", self.from_requirements)
        menu.addAction("PD จ่ายชิ้นส่วนเพื่อประกอบ", lambda: self.from_partlist("PD"))
        menu.addAction("OU จ่ายใช้ภายใน", lambda: self.from_partlist("OU"))
        menu.addAction("FR รับชิ้นงานผลิตเสร็จเข้าสต็อก", lambda: self.from_partlist("FR"))
        auto.setMenu(menu)
        exp = header.add_action(button("ส่งออก ▾", tooltip="ส่งเอกสาร / ประวัติการเคลื่อนไหวเป็น Excel สำหรับคีย์ Express"))
        menu = QMenu(exp)
        menu.addAction("เอกสารที่เลือก (ร่างสำหรับคีย์ Express)…", self.export_doc)
        menu.addAction("ประวัติการเคลื่อนไหว (บัตรสินค้า)…", self.export_history)
        exp.setMenu(menu)
        # documents cancelled before the program gave their quantities back to the job: looked for when the page is seen
        self.found_btn = header.add_action(button("", tooltip="ใบที่ยกเลิกแล้วแต่ยอด เบิกแล้ว / รับเข้าแล้ว ในใบงานยังนับอยู่ – "
                                                              "ดูรายการก่อน แล้วเลือกแก้ได้"))
        self.found_btn.clicked.connect(self.show_cancelled)
        self.found_btn.hide()
        lay.addWidget(header)
        self.found_hint = QWidget()
        row = QHBoxLayout(self.found_hint)
        row.setContentsMargins(12, 6, 8, 6)
        self.found_hint.setObjectName("Hint")
        self.found_hint.setStyleSheet("QWidget#Hint { background:#FFF8E1; border-radius:8px; }")
        self.found_text = QLabel()
        self.found_text.setWordWrap(True)
        row.addWidget(self.found_text, 1)
        look = button("ดูรายการ", "primary")
        look.clicked.connect(self.show_cancelled)
        row.addWidget(look)
        later = button("ไว้ทีหลัง", tooltip="ปุ่ม ⚠ ด้านบนยังอยู่จนกว่าจะแก้ครบ")
        later.clicked.connect(self._hint_seen)
        row.addWidget(later)
        self.found_hint.hide()
        lay.addWidget(self.found_hint)
        self._look_again = True

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # ---- documents
        docs_tab = QWidget()
        dl = QVBoxLayout(docs_tab)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        self.filter = QComboBox()
        self.filter.addItems(["ทุกสถานะ", ST_DRAFT, ST_POSTED, ST_CANCELLED])
        self.filter.currentIndexChanged.connect(self.refresh)
        ll.addWidget(self.filter)
        self.docs = table(["เลขที่", "ประเภท", "วันที่", "งาน / SO", "สถานะ", "เลขที่ Express"], [100, 62, 80, 100, 80])
        self.docs.itemSelectionChanged.connect(self._doc_selected)
        empty_hint(self.docs, "ยังไม่มีเอกสาร – กด ใบใหม่ ▾ หรือสร้างจากหน้างานผลิต / ตัดเลเซอร์ (ระบบร่างให้)")
        ll.addWidget(self.docs, 1)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.caption = QLabel("เลือกเอกสาร หรือสร้างใบใหม่")
        self.caption.setObjectName("CardTitle")
        rl.addWidget(self.caption)
        grid = QGridLayout()
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        self.job = QLineEdit()
        self.department = QLineEdit()
        self.remark = QLineEdit()
        self.express_no = QLineEdit()
        self.express_no.setPlaceholderText("เช่น PD6900503 (หลังคีย์เข้า Express)")
        self.vendor = QLineEdit()
        self.vendor.setPlaceholderText("RR: รหัสผู้จำหน่าย เช่น อ-092")
        self.ref = QLineEdit()
        self.ref.setPlaceholderText("RR: เลขที่ PO ที่รับของ")
        for i, (label, w) in enumerate((("วันที่", self.date), ("งาน / SO", self.job), ("สำหรับแผนก", self.department),
                                        ("หมายเหตุ", self.remark), ("เลขที่ Express", self.express_no),
                                        ("ผู้จำหน่าย", self.vendor), ("อ้างอิง PO", self.ref))):
            grid.addWidget(QLabel(label), i // 3, (i % 3) * 2)
            grid.addWidget(w, i // 3, (i % 3) * 2 + 1)
        rl.addLayout(grid)
        self._boxes = {"date": self.date, "job": self.job, "department": self.department, "remark": self.remark,
                       "vendor": self.vendor, "ref": self.ref}
        for w in self._boxes.values():
            w.editingFinished.connect(self._save_header)
        # it may ask something: only when the click that left the box is through
        self.express_no.editingFinished.connect(lambda: QTimer.singleShot(0, self, self._save_header))
        self.lines = table(LINE_COLS, [160, 300, 50, 70, 60, 90, 90], editable=True)
        self.lines.itemChanged.connect(self._line_edited)
        rl.addWidget(self.lines, 1)
        row = QHBoxLayout()
        for text, slot, kind, tip in (
                ("+ บรรทัด", self.add_line, "", "เพิ่มบรรทัดในใบนี้ แล้วพิมพ์รหัส / จำนวน"),
                ("ลบบรรทัด", self.remove_lines, "", "ลบบรรทัดที่เลือก (ใบร่างเท่านั้น)"),
                ("ลบร่าง", self.delete_draft, "", "ลบใบร่างนี้ทิ้ง (ใบที่บันทึกแล้วลบไม่ได้ – ใช้ ยกเลิกเอกสาร)"),
                ("ยกเลิกเอกสาร", self.cancel_doc, "", "ยกเลิกใบนี้ – ใบที่บันทึกแล้ว ยอดที่ตัด/รับไปจะถูกคืน"),
                ("บันทึก (ตัด/รับสต็อก)", self.post_doc, "primary", "บันทึกใบนี้: ยอดในโปรแกรมเปลี่ยนทันที แล้วคีย์เข้า Express")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            if text.startswith("+"):
                row.addWidget(b)
            elif text == "ลบบรรทัด":
                row.addWidget(b)
                row.addStretch(1)
            else:
                row.addWidget(b)
        rl.addLayout(row)
        self.total = QLabel()
        self.total.setObjectName("Hint")
        rl.addWidget(self.total)
        split.addWidget(right)
        split.setSizes([460, 900])
        dl.addWidget(split)
        self.tabs.addTab(docs_tab, "เอกสาร")

        # ---- history
        hist = QWidget()
        hl = QVBoxLayout(hist)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("ค้นหา รหัส / ชื่อสินค้า / เลขที่เอกสาร / SO")
        self.search.textChanged.connect(self.show_history)
        self.type_filter = QComboBox()
        self.type_filter.addItems(["ทุกประเภท", *DOC_TYPES])
        self.type_filter.currentIndexChanged.connect(self.show_history)
        row.addWidget(self.search, 1)
        row.addWidget(self.type_filter)
        hl.addLayout(row)
        self.history = table(HISTORY_HEADERS, [80, 190, 105, 100, 100, 150, 240, 70, 70, 70, 50])
        empty_hint(self.history, "ยังไม่มีการเคลื่อนไหว – บันทึกใบเบิก / รับในแท็บ เอกสาร แล้วประวัติจะขึ้นที่นี่")
        hl.addWidget(self.history, 1)
        self.tabs.addTab(hist, "ประวัติการเคลื่อนไหว")

        # ---- raw material per part
        raw = QWidget()
        rwl = QVBoxLayout(raw)
        hint = QLabel("วัตถุดิบที่ใช้ต่อชิ้นงาน 1 ชิ้น (เช่น ฝาข้าง 1 ชิ้น ใช้เหล็กแผ่น 2.5 มม. 4x8 ฟุต 0.5 แผ่น) – "
                      "ใช้สร้างใบ PD เบิกวัตถุดิบจากงานผลิต · ปุ่ม แนะนำ อ่านจากหมายเหตุในชื่อแผ่นของ Express "
                      "(เช่น 'เหล็กแผ่นดำ 2.5 มม.4x8ฟุต(ฝาข้าง+ฝาท้าย)') แต่จำนวนต่อชิ้นต้องกรอกเอง "
                      "(หรือได้จากหน้า วางแผนตัดเหล็ก)")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        rwl.addWidget(hint)
        row = QHBoxLayout()
        for text, slot, tip in (
                ("แนะนำจากชื่อแผ่นใน Express", self.suggest_raw, "หาแผ่นเหล็กที่ชิ้นส่วนใช้จากชื่อแผ่นในสต็อก Express"),
                ("+ เพิ่ม", self.add_raw, "เพิ่มวัตถุดิบของชิ้นส่วนเอง"),
                ("ลบ", self.remove_raw, "ลบแถวที่เลือก")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        rwl.addLayout(row)
        self.raw = table(RAW_HEADERS, [170, 220, 140, 300, 80, 60], editable=True)
        self.raw.itemChanged.connect(self._raw_edited)
        rwl.addWidget(self.raw, 1)
        self.tabs.addTab(raw, "วัตถุดิบต่อชิ้น")

        state.ledger_changed.connect(self.refresh)
        state.ledger_changed.connect(self.show_history)
        state.raw_changed.connect(self.show_raw)
        self._look = QTimer(self)  # one piece of work says that several things changed: looked at once, when it is done
        self._look.setSingleShot(True)
        self._look.setInterval(100)
        self._look.timeout.connect(self._look_for_cancelled)
        for signal in (state.ledger_changed, state.jobs_changed):
            signal.connect(self._look.start)
        self.refresh()
        self.show_history()
        self.show_raw()

    # ---- cancelled documents a job still counts ----------------------------------------------
    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._look_again:
            self._look_for_cancelled()

    def _look_for_cancelled(self) -> None:
        if not self.isVisible():
            self._look_again = True
            return
        self._look_again = False
        found = cancelled_docs.find(self.state.jobs, self.state.ledger.docs)
        self.found_btn.setVisible(bool(found))
        self.found_btn.setText(f"⚠ ใบที่ยกเลิกแต่ใบงานยังนับ ({len(found)})")
        self.found_hint.setVisible(bool(found) and self.state.settings.get(HINT_KEY) != "1")
        if found:
            self.found_text.setText(f"เอกสารที่ยกเลิกไปแล้วยังถูกนับในใบงาน – {cancelled_docs.summary(found)} "
                                    "(ยังไม่มีอะไรเปลี่ยน ดูรายการก่อนแล้วเลือกแก้)")

    def _hint_seen(self) -> None:
        self.state.settings.set(HINT_KEY, "1")
        self.found_hint.hide()

    def show_cancelled(self) -> CancelledDialog:
        self._hint_seen()
        dialog = CancelledDialog(self.state, self)
        dialog.finished.connect(lambda _r: self._look_for_cancelled())
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()
        return dialog

    # ---- documents -------------------------------------------------------------------------
    def refresh(self) -> None:
        wanted = self.filter.currentText()
        docs = [d for d in reversed(self.state.ledger.docs) if wanted == "ทุกสถานะ" or d.status == wanted]
        current = self.doc
        fill(self.docs, [[d.doc_no, d.doc_type, QDate.fromString(d.date, "yyyy-MM-dd").toString("dd/MM/yy"), d.job,
                          d.status, d.express_no] for d in docs], status_col=4, data=docs)
        row = next((i for i, d in enumerate(docs) if d is current), -1)
        # selected without the signal: the row number may be the same while the document in it is another one (no signal
        # then: the lines of the old one stayed), and the signal would save the boxes of the old one into the new one
        self.docs.blockSignals(True)
        self.docs.selectRow(max(row, 0)) if docs else self.docs.clearSelection()
        self.docs.blockSignals(False)
        if row >= 0:
            self._load_header(current, keep=True)  # a number set elsewhere (Express page, bot) shows here at once
            if self._shown is not current or self._open != (current.status == ST_DRAFT) \
                    or [id(x) for x in self._rows] != [id(x) for x in current.lines]:  # also changed on another PC
                self._fill_lines()
        else:
            self._show_doc(docs[0] if docs else None)

    def open_doc(self, doc_no: str) -> None:
        """Show one document (from another page), whatever the filter was."""
        if all(self.docs.item(r, 0).text() != doc_no for r in range(self.docs.rowCount())):
            self.filter.setCurrentIndex(0)
            self.refresh()
        self.tabs.setCurrentIndex(0)
        for r in range(self.docs.rowCount()):
            if self.docs.item(r, 0).text() == doc_no:
                self.docs.selectRow(r)
                self.docs.scrollToItem(self.docs.item(r, 0))

    def _doc_selected(self) -> None:
        rows = selected_rows(self.docs)
        if rows:
            self._show_doc(self.docs.item(rows[0], 0).data(Qt.UserRole))

    def _show_doc(self, doc: StockDoc | None) -> None:
        try:
            self._save_header()
        finally:  # what was typed in the one before may not be saved: the one chosen is shown all the same
            self._show_now(doc)

    def _show_now(self, doc: StockDoc | None) -> None:
        self.doc = doc
        if doc is None:
            self._shown, self._rows = None, []
            self.caption.setText("เลือกเอกสาร หรือสร้างใบใหม่")
            self.lines.setRowCount(0)
            self.total.setText("")
            return
        self._load_header(doc)
        self._fill_lines()

    def _load_header(self, doc: StockDoc, keep: bool = False) -> None:
        """keep: the same document is shown again - what is being typed in a box stays."""
        who = " · ".join(x for x in (f"บันทึกโดย {doc.posted_by}" if doc.posted_by else "",
                                     f"ยกเลิกโดย {doc.cancelled_by}" if doc.cancelled_by else "",
                                     f"เหตุผล: {doc.cancel_reason}" if doc.cancel_reason else "",
                                     "⚠ ต้องยกเลิกใน Express ด้วย" if doc.void_in_express else "") if x)
        self.caption.setText(f"{doc.doc_no} · {doc.doc_type} {doc.type_name} · {doc.status}" + (f" · {who}" if who else ""))
        draft = doc.status == ST_DRAFT
        typed = self._typed() if keep and draft else []
        for name, w in self._boxes.items():
            w.setEnabled(draft)
            if name in typed:
                continue
            value = getattr(doc, name)
            if name == "date":
                w.setDate(QDate.fromString(value, "yyyy-MM-dd"))
            elif w.text() != value:
                w.setText(value)
            self._loaded[name] = (self._box(name), value)
        if not (keep and self.express_no.isModified() and doc.status == ST_POSTED):
            self.express_no.setText(doc.express_no)
            self.express_no.setModified(False)
            self._express_seen = doc.express_no
        self.express_no.setEnabled(doc.status == ST_POSTED and self.state.can(Perm.EXPRESS_NUMBER))

    def _box(self, name: str) -> str:
        w = self._boxes[name]
        return w.date().toString("yyyy-MM-dd") if name == "date" else w.text().strip()

    def _typed(self) -> list[str]:
        """The boxes that show something else than what they were filled with."""
        return [name for name in self._boxes if name in self._loaded and self._box(name) != self._loaded[name][0].strip()]

    def _fill_lines(self) -> None:
        doc = self._shown = self.doc
        self._lines_seen = [dict(ln.__dict__) for ln in doc.lines]
        self._rows, self._open = list(doc.lines), doc.status == ST_DRAFT
        fill(self.lines, [[ln.code, ln.name, ln.warehouse, ln.qty, ln.unit, ln.unit_cost, ln.amount, ln.remark]
                          for ln in doc.lines])
        if doc.status != ST_DRAFT:
            self.lines.blockSignals(True)
            for r in range(self.lines.rowCount()):
                for c in range(self.lines.columnCount()):
                    it = self.lines.item(r, c)
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.lines.blockSignals(False)
        sign = {1: "รับเข้า", -1: "จ่ายออก", 0: "ปรับยอด (+/-)"}[doc.sign]
        self.total.setText(f"{len(doc.lines)} บรรทัด · {sign} · รวม {sum(ln.qty for ln in doc.lines):,.2f} หน่วย"
                           f" · มูลค่า {doc.total:,.2f} บาท")

    def _save_header(self) -> None:
        doc = self.doc
        if doc is None:
            return
        if self.express_no.isModified():  # only what was typed here - never a stale field over a number set elsewhere
            self.express_no.setModified(False)
            number = self.express_no.text().strip()
            warn = express_out.check_express_no(doc, number, self.state.ledger)
            if warn and QMessageBox.question(self, "ตรวจเลขที่ Express", "\n".join(warn) + "\n\nใช้เลขที่นี้ไหม?") \
                    != QMessageBox.Yes:
                self.express_no.setText(doc.express_no)
            else:
                try:
                    if self.state.set_express_no(doc, number, source="movements", seen=self._express_seen):
                        self.state.save_library()
                    self._express_seen = doc.express_no
                except (AccessDenied, ValueError) as e:
                    self.actions.error("ใส่เลขที่ Express ไม่ได้", str(e))
                    self.express_no.setText(doc.express_no)
                except NotSaved:
                    self.express_no.setText(doc.express_no)
                    self._express_seen = doc.express_no
                    raise
        typed = self._typed()
        if doc.status != ST_DRAFT or not typed:
            return
        clashes = []
        for name in typed:  # only what was typed: another PC may have changed the other boxes of the same document
            mine, now = self._box(name), getattr(doc, name)
            if now != self._loaded[name][1] and now != mine:
                clashes.append(Clash(key_of("doc", doc.doc_no), name, mine, now, what=f"{doc.doc_no} · {BOX_NAMES[name]}"))
            else:
                setattr(doc, name, mine)
            self._loaded[name] = (self._box(name), mine)
        with shown_again(self, self.refresh):
            try:
                self.state.save_library()
            finally:
                self._load_header(doc)  # as it is saved now, also when it was refused
            if clashes:
                raise NotSaved(clashes=clashes)

    def _line_edited(self, item: QTableWidgetItem) -> None:
        doc = self.doc
        if doc is None or doc.status != ST_DRAFT or item.row() >= len(self._rows):
            return
        line = self._rows[item.row()]
        if not any(x is line for x in doc.lines):  # another PC changed the lines while the cell was open
            QTimer.singleShot(0, self, self._fill_lines)
            raise NotSaved(f"รายการใน {doc.doc_no} เพิ่งถูกแก้จากเครื่องอื่น – ตอนนี้แสดงค่าล่าสุดแล้ว ตรวจแล้วพิมพ์อีกครั้ง")
        text = item.text().strip()
        key = ["code", "name", "warehouse", "qty", "unit", "unit_cost", None, "remark"][item.column()]
        if key is None:
            return
        if key in ("qty", "unit_cost"):
            try:
                setattr(line, key, float(text.replace(",", "") or 0))
            except ValueError:
                pass
        else:
            setattr(line, key, text)
        if key == "code":
            found = find_by_code(text, self.state.stock)
            if found:
                line.code, line.name, line.unit = found.code, found.name, found.unit_name
                line.unit_cost = line.unit_cost or found.unit_cost
        self._fill_lines()
        self._save_lines()

    def _save_lines(self) -> None:
        with shown_again(self, self.refresh):
            self.state.save_library()

    def new_doc(self, doc_type: str, lines: list[DocLine] | None = None, **kw) -> StockDoc:
        self._save_header()
        doc = self.state.ledger.new_doc(doc_type, lines or [], **kw)
        self.state.save_library()
        self.doc = doc
        self.filter.setCurrentIndex(0)
        self.refresh()
        self.tabs.setCurrentIndex(0)
        return doc

    def add_line(self) -> None:
        if self.doc and self.doc.status == ST_DRAFT:
            self.doc.lines.append(DocLine("", "", 1, "", self.state.settings.get("express/warehouse", "01") or "01"))
            self._fill_lines()
            self._save_lines()

    def remove_lines(self) -> None:
        if self.doc and self.doc.status == ST_DRAFT:
            self.doc.lines = without(self.doc.lines, *(self._rows[r] for r in selected_rows(self.lines) if r < len(self._rows)))
            self._fill_lines()
            self._save_lines()

    def delete_draft(self) -> None:
        doc = self.doc
        if doc and doc.status == ST_DRAFT and not self.state.can(Perm.DOC_DELETE_DRAFT):
            self.actions.error("ลบไม่ได้", denied(self.state, Perm.DOC_DELETE_DRAFT))
            return
        if doc and doc.status == ST_DRAFT and QMessageBox.question(self, "ลบร่าง", f"ลบ {doc.doc_no}?") == QMessageBox.Yes:
            self.state.log("doc.delete_draft", "doc", doc.doc_no, before={"type": doc.doc_type, "lines": len(doc.lines)})
            self.state.ledger.docs = without(self.state.ledger.docs, doc)
            self.doc = None
            with shown_again(self, self.refresh):
                self.state.save_library()
            self.refresh()

    def _changed_elsewhere(self, doc: StockDoc) -> None:
        """Only what the person looked at is saved as a document: the lines moved since they were shown."""
        with shown_again(self, self.refresh):
            raise NotSaved(clashes=[Clash(key_of("doc", doc.doc_no), what=f"ร่าง {doc.doc_no}")])

    def post_doc(self) -> None:
        self._save_header()
        doc = self.doc
        if doc is None or doc.status != ST_DRAFT:
            return
        if not doc.lines:
            self.actions.error("ไม่มีรายการ", "เพิ่มบรรทัดก่อนบันทึก")
            return
        content = doc.to_dict()
        if self.state.role != "alone" and [dict(ln.__dict__) for ln in doc.lines] != self._lines_seen:
            self._changed_elsewhere(doc)
        if QMessageBox.question(self, "บันทึกเอกสาร",
                                f"บันทึก {doc.doc_no} {doc.type_name} {len(doc.lines)} บรรทัด?\n"
                                "ยอดคงเหลือในโปรแกรมจะเปลี่ยนทันที") != QMessageBox.Yes:
            return
        if self.state.role != "alone" and doc.status == ST_DRAFT and doc.to_dict() != content:
            self._changed_elsewhere(doc)
        try:
            with shown_again(self, self.refresh):
                warnings = self.state.post_job_doc(doc)
        except AccessDenied as e:
            self.actions.error("บันทึกไม่ได้", str(e) + ("\nใบปรับยอดให้ บัญชี / ผู้ดูแล บันทึก – เก็บเป็นร่างไว้"
                                                       if doc.doc_type == "AJ" else ""))
            return
        self.refresh()
        if warnings:
            QMessageBox.information(self, "บันทึกแล้ว", "\n".join(warnings[:30]))
        self.state.notify(f"บันทึก {doc.doc_no} แล้ว – ส่งออกร่างเพื่อคีย์เข้า Express ได้ที่ ส่งออก ▾")

    def cancel_doc(self) -> None:
        self._save_header()
        doc = self.doc
        if doc is None or doc.status == ST_CANCELLED:
            return
        in_express = doc.express_no or doc.keyed_at
        text = f"ยกเลิก {doc.doc_no}?" + ("\nยอดที่ตัด/รับไปแล้วจะถูกคืน และยอดเบิก/รับในใบงานจะถูกคืนด้วย"
                                               if doc.status == ST_POSTED else "")
        if in_express:
            text += (f"\n\n⚠ ใบนี้คีย์เข้า Express แล้ว ({doc.express_no or 'รอเลขที่'}) – ต้องยกเลิกใน Express ด้วย "
                     "(โปรแกรมไม่ยกเลิกใน Express ให้)")
        reason, ok = QInputDialog.getText(self, "ยกเลิกเอกสาร", text + "\n\nเหตุผล (จำเป็น):")
        if not ok:
            return
        if not reason.strip() and doc.status == ST_POSTED:
            self.actions.error("ยกเลิกไม่ได้", "ใส่เหตุผลการยกเลิก")
            return
        try:
            with shown_again(self, self.refresh):
                rows = self.state.cancel_doc(doc, reason.strip())
        except AccessDenied as e:
            self.actions.error("ยกเลิกไม่ได้", str(e))
            return
        self.refresh()
        self.state.notify(f"ยกเลิก {doc.doc_no} แล้ว" + (f" · คืนยอดในใบงาน {rows[0].job_no} {len(rows)} รายการ" if rows else ""))

    # ---- from the Part List ---------------------------------------------------------------------
    def _info_kw(self) -> dict:
        info = self.state.partlist.info
        return {"job": info.so_no, "remark": " ".join(x for x in (info.job_type, info.vehicle_model,
                                                                  f"{info.build_qty} คัน") if x)}

    def from_requirements(self) -> None:
        if not self.state.partlist.parts:
            self.actions.error("ยังไม่มี Part List", "สร้างหรือนำเข้า Part List ก่อน")
            return
        if not self.state.requirements and not self.stock_page.run_check(show=False):
            return
        lines = lines_from_requirements(self.state.requirements, self.state.settings.get("express/warehouse", "01") or "01")
        if not lines:
            self.actions.error("ไม่มีวัตถุดิบที่เบิกได้", "ผลตรวจวัตถุดิบไม่มีรายการที่มีรหัสใน Express")
            return
        self.new_doc("PD", lines, **self._info_kw())
        self.state.notify(f"ร่าง PD เบิกวัตถุดิบ {len(lines)} บรรทัด")

    def from_partlist(self, doc_type: str) -> None:
        pl = self.state.partlist
        if not pl.parts:
            self.actions.error("ยังไม่มี Part List", "สร้างหรือนำเข้า Part List ก่อน")
            return
        lines = lines_from_parts(pl.parts, self.state.stock, self.state.settings.get("express/warehouse", "01") or "01",
                                 max(1, pl.info.build_qty))
        kw = self._info_kw()
        if doc_type in ("PD", "OU"):
            kw["remark"] = f"จ่ายชิ้นส่วนประกอบกระบะ {kw['remark']}"
        self.new_doc(doc_type, lines, **kw)

    # ---- exports ------------------------------------------------------------------------------
    def export_doc(self) -> None:
        self._save_header()
        if self.doc is None:
            return
        path = self.actions.save_path("ร่างเอกสารสำหรับ Express", f"{self.doc.doc_no}.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            s = self.state.settings
            export_doc(self.doc, path, ledger=self.state.ledger, department=s.get("express/department", ""),
                       warehouse=s.get("express/warehouse", "01"))
            self.state.save_library()
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")

    def _movements(self):
        kind = self.type_filter.currentText()
        out = [m for m in self.state.ledger.movements if kind == "ทุกประเภท" or m.doc_type == kind]
        found = find_rows(self.search.text(), [(m.code, m.name, m.doc_no, m.job, m.express_no) for m in out])
        return [out[i] for i in sorted(i for i, _s in found)]  # in the order of time

    def show_history(self) -> None:
        fill(self.history, history_rows(list(reversed(self._movements()))))

    def export_history(self) -> None:
        path = self.actions.save_path("ประวัติการเคลื่อนไหว", "ประวัติการเคลื่อนไหวสินค้า.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            export_history(self._movements(), path)
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")

    # ---- raw material per part ---------------------------------------------------------------------
    def show_raw(self) -> None:
        names = {}
        for m in self.state.models:
            for r in m.rows:
                for c in r.codes:
                    names.setdefault(c, r.name)
        for j in self.state.jobs:
            for p in j.parts:
                names.setdefault(p.code, p.name)
        uses = self.state.raw_uses
        rows = [[u.part_code, names.get(u.part_code, ""), u.raw_code, u.raw_name, u.qty, u.unit, u.source] for u in uses]
        if rows == self._raw_shown and [id(u) for u in uses] == [id(u) for u in self._raw_rows]:
            return  # as it is shown (the change came from this table): the cell that is open stays
        self._raw_rows, self._raw_shown = list(uses), rows
        fill(self.raw, rows)

    def suggest_raw(self) -> None:
        express = self.state.express_stock() or self.state.stock
        parts = [p for j in self.state.jobs for p in j.parts] or list(self.state.partlist.parts)
        known = {(u.part_code, u.raw_code) for u in self.state.raw_uses}
        added = [u for u in suggest_raw_uses(parts, express) if (u.part_code, u.raw_code) not in known and u.part_code]
        seen = set()
        for u in added:
            if (u.part_code, u.raw_code) not in seen:
                seen.add((u.part_code, u.raw_code))
                self.state.raw_uses.append(u)
        self._save_raw()
        self.state.notify(f"แนะนำวัตถุดิบ {len(seen)} รายการ – กรอกช่อง ใช้ต่อชิ้น")

    def _save_raw(self) -> None:
        with shown_again(self, self._raw_again):
            self.state.save_library()
        self.show_raw()

    def _raw_again(self) -> None:
        self._raw_shown = []
        self.show_raw()

    def add_raw(self) -> None:
        self.state.raw_uses.append(RawUse("", ""))
        self._save_raw()

    def remove_raw(self) -> None:
        gone = [self._raw_rows[r] for r in selected_rows(self.raw) if r < len(self._raw_rows)]
        self.state.raw_uses = without(self.state.raw_uses, *gone)
        self._save_raw()

    def _raw_edited(self, item: QTableWidgetItem) -> None:
        if item.row() >= len(self._raw_rows):
            return
        u = self._raw_rows[item.row()]
        if not any(x is u for x in self.state.raw_uses):  # taken out on another PC while the cell was open
            QTimer.singleShot(0, self, self._raw_again)
            raise NotSaved("แถวนี้ถูกลบจากเครื่องอื่นแล้ว – ตอนนี้แสดงรายการล่าสุดแล้ว")
        key = ["part_code", None, "raw_code", "raw_name", "qty", "unit", "source"][item.column()]
        if key is None:
            return
        text = item.text().strip()
        if key == "qty":
            try:
                u.qty = float(text.replace(",", "") or 0)
            except ValueError:
                return
        else:
            setattr(u, key, text)
        if key == "raw_code":
            found = find_by_code(text, self.state.stock)
            if found:
                u.raw_code, u.raw_name, u.unit = found.code, found.name, found.unit_name
        u.source = u.source or "กรอกเอง"
        self._save_raw()
