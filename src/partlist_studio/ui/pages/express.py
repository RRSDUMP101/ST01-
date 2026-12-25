"""Express - files to and from the Express accounting program, code table, sync checks."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QScrollArea, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from ...core.express import (SYNC_SAME, check_part_codes, code_family, compare_stock, export_new_items, export_pd_draft,
                             new_items, read_express_file)
from ...core import code_rules
from ...core import express_out
from ...core.access import AccessDenied, Perm
from ...core.express_codes import ST_AUTO, ST_EXACT, resolve_models, resolved_to_model, summary
from ...core.item_form import build_item_form
from ...core.partlist_express import build_partlist_express
from ...core.shelf import NotSaved
from ...core.stock import StockList, export_requirements
from ...core.tabular import read_table, write_table
from ...core.xref import XREF_HEADERS, CodeXref, XrefEntry, suggest_links
from .. import theme
from ..printing import open_document
from ..saving import denied, shown_again, without
from ..state import AppState
from ..widgets import Card, PageHeader, button, empty_hint, run_async
from ..work_dialogs import NewCodeDialog

_COUNT_CODE = re.compile(r"^\d{2}-\d{4}-\d{4}$")

EXPRESS_FILTER = ("ไฟล์จาก Express (*.xlsx *.xls *.csv *.txt *.prn);;Excel (*.xlsx *.xls);;CSV (*.csv);;"
                  "รายงานข้อความ (*.txt *.prn)")


_DEFAULTS = {"express/warehouse": "01", "express/category": "21", "express/account_group": "ST01", "express/outbox_minmax": "1"}


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t


class ExpressPage(QWidget):
    def __init__(self, state: AppState, actions, stock_page, sheets_page, parent=None):
        super().__init__(parent)
        self.state = state
        self.actions = actions
        self.stock_page = stock_page
        self.sheets_page = sheets_page
        self._xref_rows: list[XrefEntry] = []  # the pair of every row: edited by itself, never by its number
        self._xref_shown: list[list] = []
        s = state.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("Content")
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self.scroll = scroll
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(14)
        lay.addWidget(PageHeader(
            "Express (โปรแกรมบัญชี)",
            "นำเข้าทะเบียนสินค้า/ยอดคงเหลือจาก Express · ส่งออกร่างเอกสารเรียงตามหน้าจอ Express ให้สโตร์คีย์ "
            "· เทียบรหัสและยอดให้ตรงกันทั้งโปรแกรมนี้ Express และ Google Sheet"))

        top = QHBoxLayout()
        top.setSpacing(14)
        imp = Card("1. นำเข้าจาก Express")
        t = QLabel("• <b>4.สินค้า → รายละเอียดสินค้า</b> (หน้ารายการ) ส่งออกเป็น Excel/CSV<br>"
                   "• <b>6.รายงาน</b> เช่น สินค้าคงเหลือ / แบบฟอร์มตรวจนับ บันทึกเป็นไฟล์ข้อความ (.txt)<br>"
                   "<span style='color:%s'>รายงานแบบข้อความตัดรหัสที่ยาวเกิน 16 ตัว – ใช้ไฟล์ Excel "
                   "เมื่อต้องการรหัสเต็ม</span>" % theme.MUTED)
        t.setWordWrap(True)
        imp.body.addWidget(t)
        b = button("นำเข้าไฟล์จาก Express", "primary")
        b.clicked.connect(self.import_express)
        imp.body.addWidget(b)
        self.import_summary = QLabel("-")
        self.import_summary.setObjectName("Hint")
        self.import_summary.setWordWrap(True)
        imp.body.addWidget(self.import_summary)
        top.addWidget(imp, 1)

        exp = Card("2. ส่งออกเพื่อคีย์เข้า Express (ร่าง)")
        form = QGridLayout()
        self.warehouse = QLineEdit(s.get("express/warehouse", "01"))
        self.department = QLineEdit(s.get("express/department", ""))
        self.category = QLineEdit(s.get("express/category", "21"))
        self.account_group = QLineEdit(s.get("express/account_group", "ST01"))
        for i, (label, edit, key) in enumerate([("คลัง", self.warehouse, "warehouse"),
                                                ("สำหรับแผนก", self.department, "department"),
                                                ("หมวด (สินค้าใหม่)", self.category, "category"),
                                                ("กลุ่มบัญชี (สินค้าใหม่)", self.account_group, "account_group")]):
            form.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            form.addWidget(edit, i // 2, (i % 2) * 2 + 1)
            edit.editingFinished.connect(lambda e=edit, k=key: self._set_shared(f"express/{k}", e.text().strip()))
        exp.body.addLayout(form)
        row = QHBoxLayout()
        for text, slot, tip in (
                ("PD จ่ายวัตถุดิบเพื่อผลิต", self.export_pd, "รายการวัตถุดิบตามผลตรวจ × จำนวนคัน เรียงตามหน้าจอ PD"),
                ("ใบขอซื้อ (1.ซื้อ)", self.export_purchase, "รายการที่ขาด/ต่ำกว่า Min พร้อมจำนวนแนะนำ"),
                ("สินค้าใหม่ (4.สินค้า)", self.export_new_items, "รหัสใน Part List ที่ยังไม่มีใน Express")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        exp.body.addLayout(row)
        note = QLabel("ไฟล์เป็นร่างสำหรับคีย์ – Express ออกเลขที่เอกสารเอง และต้องตรวจก่อนบันทึก")
        note.setObjectName("Hint")
        exp.body.addWidget(note)
        top.addWidget(exp, 1)
        lay.addLayout(top)
        lay.addWidget(self._outbox_card())

        forms = Card("3. รหัส Express ในแบบกระบะ และฟอร์ม Sheet")
        t = QLabel("ใช้รายงาน <b>รายละเอียดสินค้า (STMASR0200)</b> ที่นำเข้าแล้ว: ให้ทุกแถวของแบบกระบะใช้รหัสเต็มใน Express "
                   "(RRS-T-024 → RRS-T-024-L-84) จากชื่อชิ้นส่วน รุ่นรถ ความสูงคอก และซ้าย/ขวา "
                   "<span style='color:%s'>– ตรวจแถว ควรตรวจ ก่อนใช้</span>" % theme.MUTED)
        t.setWordWrap(True)
        forms.body.addWidget(t)
        row = QHBoxLayout()
        for text, slot, tip, kind in (
                ("Parts List All Model (รหัส Express)", self.export_partlist_express,
                 "Excel ทุกแบบกระบะในรูปแบบเดิม + รูป ใช้รหัส Express พร้อมทะเบียนสินค้า ฟอร์มเปิดรหัสใหม่ "
                 "อะไหล่กระบะ สต๊อกเหล็ก – อัปโหลดขึ้น Google Drive แล้วเปิดเป็น Google Sheet ได้", "primary"),
                ("ฟอร์มทะเบียนสินค้า", self.export_item_form, "ทะเบียนสินค้า Express + สต็อกนับ + ฟอร์มเพิ่มสินค้าใหม่", ""),
                ("ใช้รหัส Express กับแบบกระบะ", self.apply_express_codes,
                 "เปลี่ยนรหัสในหน้า แบบกระบะ เป็นรหัสเต็มใน Express (แถวที่ไม่พบคงรหัสเดิม)", "")):
            b = button(text, kind, tooltip=tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        forms.body.addLayout(row)
        lay.addWidget(forms)

        check = Card("4. ตรวจให้ข้อมูลตรงกัน")
        row = QHBoxLayout()
        for text, slot, tip in (
                ("ตรวจรหัส Part List ↔ Express", self.check_codes,
                 "ทุกรหัสใน Part List มีใน Express หรือไม่ ชื่อตรงกันไหม – ผลแสดงในตารางด้านล่าง"),
                ("เทียบสต็อก Express ↔ Google Sheet", self.compare_with_sheet,
                 "ยอดคงเหลือใน Express กับแท็บสต็อกใน Google Sheet ตรงกันหรือไม่"),
                ("ส่งสต็อก Express ขึ้น Google Sheet", self.push_to_sheet,
                 "เขียนสต็อก Express ทับแท็บสต็อกใน Google Sheet")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        check.body.addLayout(row)
        row = QHBoxLayout()
        for text, slot, tip in (
                ("ตรวจรูปแบบรหัส Express", self.audit_codes,
                 "รหัสซ้ำ, ตัวพิมพ์เล็ก, RRA, ข้าง/ขนาดในชื่อไม่ตรงรหัส, เลขชิ้นส่วนใช้กับคนละชิ้น, คู่ซ้าย/ขวาเขียนต่างกัน"),
                ("ตั้งรหัสใหม่…", self.new_code, "สร้างรหัสตามกฎเดียวกับ Express และตรวจว่าไม่ซ้ำ"),
                ("ส่งออกรายงานรหัส…", self.export_audit, "ผลตรวจรูปแบบรหัสเป็น Excel")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        check.body.addLayout(row)
        self.tabs = QTabWidget()
        self.result = _table(["รหัส", "ชื่อ", "สถานะ", "รายละเอียด"])
        empty_hint(self.result, "กดปุ่มตรวจด้านบน (ตรวจรหัส / เทียบสต็อก / ตรวจรูปแบบรหัส) – ผลจะแสดงที่นี่")
        for i, w in enumerate([160, 260, 150]):
            self.result.setColumnWidth(i, w)
        self.tabs.addTab(self.result, "ผลตรวจ")

        xref_tab = QWidget()
        xl = QVBoxLayout(xref_tab)
        row = QHBoxLayout()
        hint = QLabel("ชิ้นงานเดียวกันมีหลายรหัส เช่น Express/แบบ RRS-A-… กับไฟล์นับสต๊อค 01-0007-…: "
                      "ตารางนี้ทำให้ Part List หา ยอดคงเหลือ ได้จากทุกไฟล์")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        row.addWidget(hint, 1)
        for text, slot, tip in (
                ("สร้างจากชื่อสินค้า", self.suggest_xref, "จับคู่รหัส Express กับรหัสในไฟล์อื่นจากชื่อสินค้าที่ตรงกัน"),
                ("+ เพิ่ม", self.add_xref, "เพิ่มคู่รหัสเอง แล้วพิมพ์ในตาราง"),
                ("ลบ", self.remove_xref, "ลบคู่รหัสที่เลือก"),
                ("นำเข้า…", self.import_xref, "อ่านตารางเทียบรหัสจาก Excel/CSV (รวมกับที่มี)"),
                ("ส่งออก…", self.export_xref, "ตารางเทียบรหัสเป็น Excel")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        xl.addLayout(row)
        self.xref_table = _table(XREF_HEADERS)
        for i, w in enumerate([170, 150, 280, 120]):
            self.xref_table.setColumnWidth(i, w)
        self.xref_table.itemChanged.connect(self._xref_edited)
        xl.addWidget(self.xref_table, 1)
        self.tabs.addTab(xref_tab, "ตารางเทียบรหัส")
        self.tabs.setMinimumHeight(380)
        check.body.addWidget(self.tabs, 1)
        lay.addWidget(check, 1)

        state.stock_changed.connect(self._summary)
        state.xref_changed.connect(self._show_xref)
        state.settings_changed.connect(self._show_settings)
        self._summary()
        self._show_xref()
        self.refresh_outbox()

    # ---- settings all PCs share ------------------------------------------------
    def _set_shared(self, key: str, value: str) -> None:
        if self.state.settings.get(key, _DEFAULTS.get(key, "")) != value:
            with shown_again(self, self._show_settings):
                self.state.settings.set(key, value)

    def _show_settings(self) -> None:
        """As they are now: also when another PC changed one. A box somebody types in stays."""
        s = self.state.settings
        for name in ("warehouse", "department", "category", "account_group"):
            box, key = getattr(self, name), f"express/{name}"
            text = s.get(key, _DEFAULTS.get(key, ""))
            if box.text() != text and not (box.hasFocus() and box.isModified()):
                box.setText(text)
        self.outbox_minmax.blockSignals(True)
        self.outbox_minmax.setChecked(s.get("express/outbox_minmax", "1") == "1")
        self.outbox_minmax.blockSignals(False)
        self.refresh_outbox()

    # ---- ส่งเข้า Express ------------------------------------------------------
    OUTBOX_COLS = ["ชนิด", "สถานะ", "เลขที่ในโปรแกรม", "วันที่", "แผนก", "หมายเหตุ / ผู้จำหน่าย (ใน Express)", "รายการ", "จำนวนเงิน",
                   "เลขที่ Express (กรอกหลังคีย์)"]

    def _outbox_card(self) -> Card:
        card = Card("ส่งเข้า Express – รายการที่ยังไม่ได้คีย์")
        guide = QLabel(
            "<b>วิธีใช้ (ทีละขั้น)</b><br>"
            "<b>①</b> บันทึกใบเบิก/รับในหน้า <b>เบิก / รับ สต็อก</b> (หรือยืนยันงานจากมือถือ) → ใบนั้นขึ้นในตารางนี้ สถานะ <i>รอคีย์</i><br>"
            "<b>②</b> เลือกวิธีเข้า Express: <b>ส่งออกไฟล์ส่ง Express…</b> (Excel ชีทละใบ แล้วคีย์เอง) หรือ "
            "<b>คีย์เข้า Express อัตโนมัติ…</b> (โปรแกรมพิมพ์ลงหน้าจอ Express ให้ – หยุดก่อนบันทึกทุกใบ)<br>"
            "<b>③</b> บันทึกใน Express แล้ว ใส่ <b>เลขที่ Express</b> ในคอลัมน์สุดท้าย (หรือ นำเข้าเลขที่จากไฟล์) → ใบนั้นออกจากรายการ<br>"
            "<span style='color:%s'>ยังไม่เคยใช้? กด <b>ฝึกคีย์ (ตัวอย่าง)</b> – โปรแกรมพิมพ์ใบตัวอย่างลง Notepad ให้ดูก่อน · "
            "<b>ไฟล์ตัวอย่าง</b> – ดูหน้าตาไฟล์ส่ง Express · ตัวอย่างไม่เปลี่ยนข้อมูลใด ๆ</span>" % theme.MUTED)
        guide.setWordWrap(True)
        guide.setStyleSheet("background:#F3F7FC;border:1px solid #D5E2F2;border-radius:6px;padding:8px")
        card.body.addWidget(guide)
        row = QHBoxLayout()
        for text, slot, tip in (("ฝึกคีย์ (ตัวอย่าง)…", self.practice_bot, "เปิดหน้าคีย์อัตโนมัติกับใบตัวอย่าง 4 ใบ พิมพ์ลง Notepad"),
                                ("ไฟล์ตัวอย่าง…", self.example_file, "ไฟล์ส่ง Express ของใบตัวอย่าง (PD, OU, RR, JU)")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        card.body.addLayout(row)
        t = QLabel("ใบที่ <b>บันทึกแล้ว</b> แต่ยังไม่มี <b>เลขที่ Express</b>: PD เบิกไปผลิต (รวมแผ่นเหล็กจากแผนตัดเลเซอร์) · "
                   "OU เบิกใช้ภายใน · RR รับสินค้าที่ซื้อ (ผู้จำหน่าย, อ้างอิง PO) · FR รับชิ้นงานที่ผลิตเสร็จ · "
                   "AJ ผลตรวจนับ (มือถือ, สต็อกเหล็ก) + รหัสใหม่ที่ยังไม่มีใน Express + จุดสั่งซื้อ Min/Max "
                   "→ ไฟล์ Excel ชีทละใบ เรียงช่องตามหน้าจอ Express (แผนก, หมายเหตุ, คลัง, วันที่ พ.ศ.) · ผลตรวจนับ AJ → JU ปรับปรุงเพิ่ม/ลดสินค้า "
                   "<br><span style='color:%s'>คีย์แล้วกรอกเลขที่ Express ในตารางนี้ หรือในไฟล์แล้วกด นำเข้าเลขที่ Express "
                   "– ใบนั้นจะออกจากรายการ · ไม่ต้องส่ง: สถานะผลิตรายชิ้น ของเสีย รูป แผนเลเซอร์/DXF ตำแหน่งชั้นวาง QR "
                   "มือถือ (เก็บในโปรแกรม)</span>" % theme.MUTED)
        t.setWordWrap(True)
        card.body.addWidget(t)
        self.outbox_table = _table(self.OUTBOX_COLS)
        self.outbox_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                          | QAbstractItemView.AnyKeyPressed)
        for i, w in enumerate([150, 120, 120, 75, 65, 320, 55, 95]):
            self.outbox_table.setColumnWidth(i, w)
        self.outbox_table.setMinimumHeight(200)
        empty_hint(self.outbox_table, "ไม่มีเอกสารรอคีย์เข้า Express")
        self.outbox_table.itemChanged.connect(self._outbox_edited)
        card.body.addWidget(self.outbox_table)
        row = QHBoxLayout()
        self.outbox_info = QLabel("")
        self.outbox_info.setObjectName("Hint")
        self.outbox_info.setWordWrap(True)
        row.addWidget(self.outbox_info, 1)
        self.outbox_minmax = QCheckBox("รวมจุดสั่งซื้อ Min/Max")
        self.outbox_minmax.setChecked(self.state.settings.get("express/outbox_minmax", "1") == "1")
        self.outbox_minmax.toggled.connect(lambda on: (self._set_shared("express/outbox_minmax", "1" if on else "0"),
                                                       self.refresh_outbox()))
        row.addWidget(self.outbox_minmax)
        for text, slot, kind, tip in (
                ("คีย์เข้า Express อัตโนมัติ…", self.key_into_express, "",
                 "ให้โปรแกรมพิมพ์เอกสารลงหน้าจอ Express เอง (Windows) – หยุดก่อนบันทึกทุกใบให้ตรวจ"),
                ("ยกเลิกใน Express แล้ว", self.void_done, "",
                 "แถว ⚠ ที่เลือก: ยกเลิกใบนั้นใน Express แล้ว (ใบที่ยกเลิกในโปรแกรมหลังคีย์เข้า Express)"),
                ("นำเข้าเลขที่ Express…", self.import_express_numbers, "",
                 "อ่านไฟล์ส่ง Express ที่กรอกเลขที่ Express แล้ว (ชีท รายการส่ง Express)"),
                ("ส่งออกไฟล์ส่ง Express…", self.export_outbox, "primary",
                 "Excel: ชีทรายการ + ชีทละเอกสารตามหน้าจอ Express + สินค้าใหม่ + Min/Max")):
            b = button(text, kind, tooltip=tip) if kind else button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        card.body.addLayout(row)
        self.state.ledger_changed.connect(self.refresh_outbox)
        self.state.stock_changed.connect(self.refresh_outbox)
        return card

    def _outbox_options(self) -> express_out.Options:
        return express_out.Options(self.department.text().strip(), self.warehouse.text().strip() or "01",
                                   self.category.text().strip() or "21", self.account_group.text().strip() or "ST01")

    def outbox(self) -> express_out.Outbox:
        return express_out.outbox(self.state.ledger, self.state.stock, self.state.express_stock(), self.state.partlist,
                                  self.outbox_minmax.isChecked())

    def refresh_outbox(self) -> None:
        box = self.outbox()
        opts = self._outbox_options()
        t = self.outbox_table
        t.blockSignals(True)
        voids = [d for d in self.state.ledger.docs if d.void_in_express]
        rows = box.docs + voids
        t.setRowCount(len(rows))
        for r, d in enumerate(rows):
            status = ("⚠ ยกเลิกแล้ว – ยกเลิกใน Express ด้วย" if d.void_in_express else
                      "หยุดกลางคัน – ตรวจใน Express" if d.key_partial else "คีย์แล้ว รอเลขที่" if d.keyed_at else "รอคีย์")
            values = [express_out.type_label(d.doc_type), status, d.doc_no,
                      express_out.thai_date(d.date),
                      d.department or opts.department, express_out.screen_note(d), len(d.lines), f"{d.total:,.2f}",
                      d.express_no]
            for c, v in enumerate(values):
                item = QTableWidgetItem(str(v))
                if c < len(values) - 1 or d.void_in_express or not self.state.can(Perm.EXPRESS_NUMBER):
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if c == 1 and d.void_in_express:
                    item.setForeground(QColor(theme.STATUS_COLORS["ขาด"]))
                if c in (6, 7):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 0:
                    item.setData(Qt.UserRole, d.doc_no)
                    item.setData(Qt.UserRole + 1, d.express_no)  # what the person sees when typing over it
                t.setItem(r, c, item)
        t.blockSignals(False)
        counts = box.counts()
        parts = [f"{k} {counts[k]} ใบ" for k in express_out.SEND_TYPES if counts[k]]
        extra = []
        if self.state.express_stock() is None:
            extra.append("รหัสใหม่: นำเข้าทะเบียนสินค้า Express ก่อนจึงตรวจได้")
        elif counts["NEW"]:
            extra.append(f"รหัสใหม่ {counts['NEW']} รหัส")
        if counts["MINMAX"]:
            extra.append(f"Min/Max {counts['MINMAX']} รายการ")
        if voids:
            extra.append(f"⚠ ต้องยกเลิกใน Express {len(voids)} ใบ")
        self.outbox_info.setText(" · ".join(parts + extra) or "ไม่มีรายการรอส่งเข้า Express")

    def _outbox_edited(self, item: QTableWidgetItem) -> None:
        if item.column() != len(self.OUTBOX_COLS) - 1:
            return
        key = self.outbox_table.item(item.row(), 0)
        doc = self.state.ledger.find(key.data(Qt.UserRole)) if key is not None else None
        if doc is None:
            return
        number = item.text().strip()
        warn = express_out.check_express_no(doc, number, self.state.ledger)
        if warn and QMessageBox.question(self, "ตรวจเลขที่ Express", "\n".join(warn) + "\n\nใช้เลขที่นี้ไหม?") \
                != QMessageBox.Yes:
            QTimer.singleShot(0, self.refresh_outbox)
            return
        try:
            changed = self.state.set_express_no(doc, number, source="outbox", seen=key.data(Qt.UserRole + 1))
        except (AccessDenied, ValueError) as e:
            self.actions.error("ใส่เลขที่ Express ไม่ได้", str(e))
            QTimer.singleShot(0, self.refresh_outbox)
            return
        except NotSaved:
            QTimer.singleShot(0, self.refresh_outbox)
            raise
        if changed:
            with shown_again(self, self.refresh_outbox):
                self.state.save_library()
            self.state.notify(f"{doc.doc_no} → เลขที่ Express {doc.express_no}")
            QTimer.singleShot(0, self.state.ledger_changed.emit)

    def void_done(self) -> None:
        """The documents cancelled here are cancelled in Express too."""
        rows = sorted({i.row() for i in self.outbox_table.selectedIndexes()})
        docs = [self.state.ledger.find(self.outbox_table.item(r, 0).data(Qt.UserRole)) for r in rows]
        docs = [d for d in docs if d is not None and d.void_in_express]
        if not docs:
            self.state.notify("เลือกแถว ⚠ ยกเลิกใน Express ด้วย ก่อน")
            return
        if not self.state.can(Perm.DOC_CANCEL_KEYED):
            self.actions.error("ทำไม่ได้", denied(self.state, Perm.DOC_CANCEL_KEYED))
            return
        self.state.void_done(docs)
        self.state.ledger_changed.emit()

    def practice_bot(self) -> None:
        from ..express_bot_dialog import ExpressBotDialog

        ExpressBotDialog(self.state, express_out.example_docs(), self, practice=True).exec()

    def example_file(self) -> None:
        path = self.actions.save_path("ไฟล์ส่ง Express (ตัวอย่าง)", "ตัวอย่าง_ส่งเข้า_Express.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        docs = express_out.example_docs()
        box = express_out.Outbox(docs, [], [])
        express_out.write_outbox(box, path, self._outbox_options())
        self.state.notify(f"บันทึก {Path(path).name} แล้ว – เปิดดูชีท รายการส่ง Express และชีทละใบ (ตัวอย่าง)")
        open_document(path)

    def key_into_express(self) -> None:
        from ..express_bot_dialog import ExpressBotDialog

        if not self.state.can(Perm.EXPRESS_KEY):
            self.actions.error("คีย์เข้า Express ไม่ได้", denied(self.state, Perm.EXPRESS_KEY))
            return
        docs = self.outbox().docs
        if not docs:
            self.state.notify("ไม่มีเอกสารรอคีย์เข้า Express")
            return
        ExpressBotDialog(self.state, docs, self).exec()
        self.refresh_outbox()

    def export_outbox(self) -> None:
        if not self.state.can(Perm.EXPORT_COST):
            self.actions.error("ส่งออกไม่ได้", denied(self.state, Perm.EXPORT_COST))
            return
        box = self.outbox()
        if box.empty:
            self.state.notify("ไม่มีรายการรอส่งเข้า Express")
            return
        path = self.actions.save_path("ไฟล์ส่ง Express", self.actions.default_name(".xlsx", "ToExpress"), "Excel (*.xlsx)")
        if not path:
            return
        try:
            n = express_out.write_outbox(box, path, self._outbox_options(), self.state.ledger)
        except OSError as e:
            self.actions.error("บันทึกไฟล์ไม่ได้", str(e))
            return
        self.state.notify(f"บันทึก {Path(path).name} แล้ว – เอกสาร {n} ใบ · สินค้าใหม่ {len(box.new_items)} · "
                          f"Min/Max {len(box.min_max)}")

    def import_express_numbers(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "เลือกไฟล์ส่ง Express ที่กรอกเลขที่แล้ว",
                                              self.state.settings.get("last_dir"), "Excel (*.xlsx)")
        if not path:
            return
        try:
            numbers = express_out.read_express_numbers(path)
        except Exception as e:  # noqa: BLE001
            self.actions.error("อ่านไฟล์ไม่ได้", str(e))
            return
        if not self.state.can(Perm.EXPRESS_NUMBER):
            self.actions.error("ใส่เลขที่ Express ไม่ได้", denied(self.state, Perm.EXPRESS_NUMBER))
            return
        preview = express_out.preview_express_numbers(self.state.ledger, numbers)
        todo = [r for r in preview if r[2].startswith("ใส่เลขที่")]
        if not todo:
            self.state.notify("ไม่พบเลขที่ Express ใหม่ในไฟล์ (คอลัมน์สุดท้ายของชีท รายการส่ง Express)")
            return
        was = {no: self.state.ledger.find(no).express_no for no, _ex, _what in todo}  # the numbers that are asked about
        lines = [f"{no} → {ex}: {what}" for no, ex, what in preview][:25]
        if QMessageBox.question(self, "นำเข้าเลขที่ Express", f"จะใส่เลขที่ {len(todo)} ใบ:\n" + "\n".join(lines)
                                + "\n\nใส่เลขที่ไหม?") != QMessageBox.Yes:
            return
        source = f"import:{Path(path).name}"
        if self.state.role == "joined":  # all of them in one go
            with shown_again(self, self.refresh_outbox):
                n = len(self.state._ask("doc.express_no", source=source, numbers={
                    no: {"number": ex, "was": was[no]} for no, ex, _what in todo}).get("changed") or [])
        else:
            by_no = {d.doc_no: d for d in self.state.ledger.docs}
            with self.state.one_save():
                n = sum(self.state.set_express_no(by_no[no], ex, source=source, seen=was[no]) for no, ex, _what in todo)
                if n:
                    self.state.save_library()
        if n:
            self.state.ledger_changed.emit()
        self.state.notify(f"ใส่เลขที่ Express แล้ว {n} ใบ")

    # ---- import ----------------------------------------------------------
    def import_express(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "เลือกไฟล์จาก Express", self.state.settings.get("last_dir"),
                                              EXPRESS_FILTER)
        if not path:
            return
        self.state.settings.set("last_dir", str(Path(path).parent))
        try:
            stock, report = read_express_file(path)
        except Exception as exc:  # noqa: BLE001
            self.actions.error("อ่านไฟล์ไม่ได้", str(exc))
            return
        if not stock.items:
            self.actions.error("ไม่พบรายการสินค้า", "ไม่พบหัวตาราง รหัสสินค้า / ชื่อสินค้า หรือบรรทัดรายการในรายงาน")
            return
        name = f"Express: {Path(path).name}"
        with self.state.one_save():  # the balances and the codes found with them, or nothing
            self.state.add_stock_source(name, stock)
            added = self.state.xref.merge(self._suggestions())
            if added:
                self.state.set_xref(self.state.xref)
        title = f" ({report.title})" if report and report.title else ""
        self.state.notify(f"นำเข้า {len(stock.items)} รายการจาก Express{title}"
                          + (f" · จับคู่รหัสใหม่ {added} รายการ" if added else ""))

    def _summary(self) -> None:
        express = [(n, s) for n, s in self.state.stock_sources.items() if n.startswith("Express")]
        if not express:
            self.import_summary.setText("ยังไม่ได้นำเข้าข้อมูลจาก Express")
            return
        name, stock = express[-1]
        families: dict[str, int] = {}
        for item in stock.items:
            families[code_family(item.code)] = families.get(code_family(item.code), 0) + 1
        cut = sum(1 for i in stock.items if i.code_truncated)
        text = (f"{name}: {len(stock.items)} รายการ · กลุ่มรหัส "
                + ", ".join(f"{k} {v}" for k, v in sorted(families.items(), key=lambda kv: -kv[1])[:6]))
        if cut:
            text += f" · รหัสถูกตัดในรายงาน {cut} รายการ"
        if not stock.has_quantities:
            text += " · ไฟล์นี้ไม่มียอดคงเหลือ"
        self.import_summary.setText(text)

    def _express_stock(self) -> StockList:
        items = [i for n, s in self.state.stock_sources.items() if n.startswith("Express") for i in s.items]
        return StockList(items=items) if items else self.state.stock

    # ---- export ----------------------------------------------------------
    def _ensure_requirements(self) -> bool:
        if self.state.requirements:
            return True
        return self.stock_page.run_check(show=False)

    def export_pd(self) -> None:
        if not self._ensure_requirements():
            return
        path = self.actions.save_path("ร่าง PD จ่ายวัตถุดิบเพื่อผลิต", self.actions.default_name(".xlsx", "PD"),
                                      "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            n = export_pd_draft(self.state.partlist, self.state.requirements, path, self.warehouse.text().strip() or "01",
                                self.department.text().strip())
            self.state.notify(f"บันทึก {Path(path).name} แล้ว ({n} บรรทัด)")

    def export_purchase(self) -> None:
        if not self._ensure_requirements():
            return
        path = self.actions.save_path("ร่างใบขอซื้อ", self.actions.default_name(".xlsx", "PurchaseRequest"),
                                      "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            export_requirements(self.state.partlist, self.state.requirements, path, only_purchase=True)
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")

    def export_new_items(self) -> None:
        stock = self._express_stock()
        missing = new_items(self.state.partlist, stock)
        if not missing:
            self.state.notify("ทุกรหัสใน Part List มีใน Express แล้ว")
            return
        path = self.actions.save_path("สินค้าใหม่สำหรับเปิดใน Express", self.actions.default_name(".xlsx", "NewItems"),
                                      "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            n = export_new_items(self.state.partlist, stock, path, self.category.text().strip(),
                                 self.account_group.text().strip())
            self.state.notify(f"บันทึก {Path(path).name} แล้ว ({n} รหัส)")

    # ---- Express codes for the models, Sheet forms ---------------------------
    def _express_master(self) -> StockList | None:
        """The Express item list (STMASR0200 or 4.สินค้า export) with the most RRS codes."""
        express = self.state.express_stock()
        if express is None:
            self.actions.error("ยังไม่มีข้อมูล Express",
                               "นำเข้า รายงานรายละเอียดสินค้า (STMASR0200.txt) หรือไฟล์ 4.สินค้า จาก Express ก่อน")
        return express

    def audit_codes(self) -> None:
        express = self._express_master()
        if express is None:
            return
        self.audit = code_rules.audit_codes(express)
        self._fill_result([(i.code, i.name, i.level, i.problem + (f" → {i.suggestion}" if i.suggestion else ""))
                           for i in self.audit])
        counts = {}
        for i in self.audit:
            counts[i.level] = counts.get(i.level, 0) + 1
        self.state.notify("ตรวจรูปแบบรหัส: " + " · ".join(f"{k} {v}" for k, v in counts.items()))

    def export_audit(self) -> None:
        if not getattr(self, "audit", None):
            self.audit_codes()
        if not getattr(self, "audit", None):
            return
        path = self.actions.save_path("รายงานรหัส Express", "รายงานรหัส Express ผิดรูปแบบ.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            code_rules.export_audit(self.audit, path, self._express_master().source)
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")

    def new_code(self) -> None:
        NewCodeDialog(self.state, parent=self).exec()

    def _counted_stock(self) -> StockList:
        """The stock-count file (codes 01-0001-0001 ...)."""
        best, hits = StockList(), 0
        for stock in self.state.stock_sources.values():
            n = sum(1 for i in stock.items if _COUNT_CODE.match(i.code))
            if n > hits:
                best, hits = stock, n
        return best

    def _balances(self) -> dict[str, StockList]:
        out = {}
        for name, stock in self.state.stock_sources.items():
            if stock.items and not any(i.code for i in stock.items) and not name.startswith("Express"):
                out[name.split(" / ")[-1]] = stock
        return out

    def export_partlist_express(self) -> None:
        express = self._express_master()
        if express is None:
            return
        if not self.state.models:
            self.actions.error("ยังไม่มีแบบกระบะ", "นำเข้าไฟล์ Parts List All Model ในหน้า แบบกระบะ ก่อน")
            return
        path = self.actions.save_path("Parts List All Model (รหัส Express)",
                                      "Parts List All Model (รหัส Express).xlsx", "Excel (*.xlsx)")
        if not path:
            return
        args = (path, self.state.models, express, self._counted_stock(), self.state.xref, self._balances(),
                self.state.settings.densities)

        def done(stats):
            self._show_resolved(stats["resolved"])
            st = stats["status"]
            self.state.notify(f"บันทึก {Path(path).name} แล้ว · {len(self.state.models)} แบบ · "
                              + " · ".join(f"{k} {v}" for k, v in st.items())
                              + f" · ขอเปิดรหัสใหม่ {stats['new_items']} รายการ")

        run_async(build_partlist_express, done, lambda e: self.actions.error("สร้างไฟล์ไม่สำเร็จ", e), *args)

    def export_item_form(self) -> None:
        express = self._express_master()
        if express is None:
            return
        path = self.actions.save_path("ฟอร์มทะเบียนสินค้า", "ฟอร์มทะเบียนสินค้า_Express.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        stats = build_item_form(express, path, counted=self._counted_stock(), models=self.state.models,
                                xref=self.state.xref, densities=self.state.settings.densities)
        self.state.notify(f"บันทึก {Path(path).name} แล้ว · {stats['items']} รหัส · "
                          f"ผูกรหัสนับสต็อก {stats['linked']} รายการ")

    def _show_resolved(self, resolved: dict) -> None:
        rows = [(r.code or r.old_code, f"{model} · {r.item_no} {r.name}" + (f" ({r.side})" if r.side else ""),
                 r.status, r.express_name or " | ".join(r.alternatives[:2]) or r.remark)
                for model, items in resolved.items() for r in items]
        rows.sort(key=lambda t: t[2] in (ST_EXACT, ST_AUTO))
        self._fill_result(rows)

    def apply_express_codes(self) -> None:
        express = self._express_master()
        if express is None or not self.state.models:
            if express is not None:
                self.actions.error("ยังไม่มีแบบกระบะ", "นำเข้าไฟล์ Parts List All Model ในหน้า แบบกระบะ ก่อน")
            return
        resolved = resolve_models(self.state.models, express)
        st = summary(resolved)
        text = "\n".join(f"{k}: {v} แถว" for k, v in st.items())
        if QMessageBox.question(self, "ใช้รหัส Express กับแบบกระบะ",
                                f"{text}\n\nเปลี่ยนรหัสในแบบกระบะทั้งหมดเป็นรหัส Express?\n"
                                "แถว 1+1 จะแยกเป็นซ้าย/ขวา · แถวที่ไม่พบใน Express คงรหัสเดิม") != QMessageBox.Yes:
            self._show_resolved(resolved)
            return
        models = [resolved_to_model(m, resolved[m.name]) for m in self.state.models]
        self.state.set_models(models)
        self._show_resolved(resolved)
        self.state.notify("แบบกระบะใช้รหัส Express แล้ว · " + " · ".join(f"{k} {v}" for k, v in st.items()))

    # ---- checks ----------------------------------------------------------
    def _fill_result(self, rows: list[tuple[str, str, str, str]], tab: int = 0) -> None:
        self.result.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, text in enumerate(values):
                item = QTableWidgetItem(text)
                if c == 2 and text in theme.STATUS_COLORS:
                    item.setForeground(theme.status_color(text))
                elif c == 2:
                    ok = text in (SYNC_SAME, "ตรงกัน")
                    item.setForeground(theme.status_color("พร้อม" if ok else "ขาด" if "ไม่" in text else "รอสั่งซื้อ"))
                self.result.setItem(r, c, item)
        self.tabs.setCurrentIndex(tab)
        self._reveal()

    def _reveal(self) -> None:
        """The results are below the buttons: scroll down to them (on a small screen they are off the page)."""
        QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(self.tabs, 0, 0))

    def check_codes(self) -> None:
        checks = check_part_codes(self.state.partlist, self._express_stock())
        self._fill_result([(c.part_no, c.name, c.status, c.detail or c.express_code) for c in checks])
        bad = sum(1 for c in checks if c.status != "ตรงกัน")
        self.state.notify(f"ตรวจรหัส {len(checks)} รายการ · ต้องตรวจ {bad} รายการ")

    def compare_with_sheet(self) -> None:
        page = self.sheets_page

        def done(rows):
            sheet_stock = StockList.from_rows(rows, source="Google Sheet")
            result = compare_stock(self._express_stock(), sheet_stock)
            self._fill_result([(r.code, r.name, r.status, r.detail) for r in result])
            diff = sum(1 for r in result if r.status != SYNC_SAME)
            self.state.notify(f"เทียบ {len(result)} รายการ · ไม่ตรงกัน/มีฝั่งเดียว {diff} รายการ")

        page._call(page.client().read_rows, done, page.url.text(), page.ws_stock.text())

    def push_to_sheet(self) -> None:
        page = self.sheets_page
        page._push(page.ws_stock.text(), self._express_stock().to_rows(), "ส่งสต็อก Express แล้ว")

    # ---- code table --------------------------------------------------------
    def _suggestions(self) -> list[XrefEntry]:
        express = self._express_stock()
        others = [s for n, s in self.state.stock_sources.items() if not n.startswith("Express")]
        out = []
        for other in others:
            out += suggest_links(express, other)
        return out

    def suggest_xref(self) -> None:
        added = self.state.xref.merge(self._suggestions())
        self.state.set_xref(self.state.xref)
        self.tabs.setCurrentIndex(1)
        self._reveal()
        self.state.notify(f"เพิ่มคู่รหัสจากชื่อสินค้า {added} รายการ (ตรวจแล้วติ๊ก ยืนยันแล้ว = Y)")

    def _show_xref(self) -> None:
        rows = self.state.xref.to_rows()[1:]
        entries = self.state.xref.entries
        if self._xref_rows and rows == self._xref_shown and [id(e) for e in entries] == [id(e) for e in self._xref_rows]:
            return  # as it is shown (the change came from this table)
        self._xref_rows, self._xref_shown = list(entries), rows
        self.xref_table.blockSignals(True)
        self.xref_table.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, text in enumerate(values):
                self.xref_table.setItem(r, c, QTableWidgetItem(str(text)))
        self.xref_table.blockSignals(False)

    def _xref_edited(self, *args) -> None:
        if not args or args[0].row() >= len(self._xref_rows):
            return
        row = args[0].row()
        entry = self._xref_rows[row]
        entries = self.state.xref.entries
        if not any(e is entry for e in entries):
            if self.state.role != "alone":  # another PC took it out, or changed one of its codes, while the cell was open
                QTimer.singleShot(0, self, self._xref_again)
                raise NotSaved("แถวนี้เพิ่งถูกแก้จากเครื่องอื่น – ตอนนี้แสดงรายการล่าสุดแล้ว ตรวจแล้วพิมพ์อีกครั้ง")
            entries.append(entry)  # a row that was empty until now
        cells = [self.xref_table.item(row, c) for c in range(self.xref_table.columnCount())]
        read = CodeXref.from_rows([XREF_HEADERS, [it.text() if it else "" for it in cells]]).entries
        new = read[0] if read else XrefEntry("", "")
        entry.code_a, entry.code_b, entry.name, entry.method, entry.confirmed = (
            new.code_a, new.code_b, new.name, new.method, new.confirmed)
        self._xref_shown[row] = [it.text() if it else "" for it in cells]
        if self.state.role == "alone":  # rows without a code are not kept
            self.state.xref.entries = [e for e in entries if e.code_a or e.code_b]
        with shown_again(self, self._xref_again):
            self.state.save_library()
        self.state.stock_changed.emit()

    def _xref_again(self) -> None:
        self._xref_rows = []
        self._show_xref()

    def add_xref(self) -> None:
        self.state.xref.entries.append(XrefEntry("", ""))
        self.state.set_xref(self.state.xref)
        self.tabs.setCurrentIndex(1)

    def remove_xref(self) -> None:
        rows = {i.row() for i in self.xref_table.selectedIndexes()}
        gone = [self._xref_rows[r] for r in rows if r < len(self._xref_rows)]
        self.state.xref.entries = without(self.state.xref.entries, *gone)
        self.state.set_xref(self.state.xref)

    def import_xref(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "นำเข้าตารางเทียบรหัส", self.state.settings.get("last_dir"),
                                              "ตาราง (*.xlsx *.xls *.csv)")
        if path:
            added = self.state.xref.merge(CodeXref.from_rows(read_table(path)).entries)
            self.state.set_xref(self.state.xref)
            self.state.notify(f"นำเข้าคู่รหัส {added} รายการ")

    def export_xref(self) -> None:
        path = self.actions.save_path("ส่งออกตารางเทียบรหัส", "ตารางเทียบรหัส.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            rows = self.state.xref.to_rows()
            write_table(path, rows[0], rows[1:], sheet_title="CodeXref")
            self.state.notify(f"บันทึก {Path(path).name} แล้ว")
