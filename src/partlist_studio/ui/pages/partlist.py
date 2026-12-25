"""Part List - the editable part table."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QTableView, QVBoxLayout, QWidget)

from ...core.models import COLUMN_KEYS, STATUSES, Part
from ..saving import beside
from ..state import AppState
from ..table_models import ChoiceDelegate, PartFilterProxy, PartTableModel
from ..widgets import PageHeader, button, empty_hint

COLUMN_WIDTHS = {"item_no": 50, "part_no": 120, "drawing_no": 110, "name": 200, "material": 90, "spec": 130,
                 "thickness": 70,
                 "qty": 60, "unit": 60, "weight": 95, "stock_code": 130, "process": 100, "bend_tools": 260,
                 "status": 90}


class PartListPage(QWidget):
    def __init__(self, state: AppState, actions, parent=None):
        super().__init__(parent)
        self.state = state
        self.actions = actions
        self._editing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(12)

        header = PageHeader("Part List", "รายการชิ้นส่วน วัสดุ จำนวน หน่วย กระบวนการ และสถานะความพร้อม "
                                         "– แก้ไขในตารางได้โดยตรง (ดับเบิลคลิก)")
        check = header.add_action(button("ตรวจวัตถุดิบเทียบสต็อก", "accent",
                                         "ต้องใช้ × จำนวนคัน เทียบยอดคงเหลือของสโตร์ (ผลอยู่ในหน้า สโตร์)"))
        check.clicked.connect(self._check_stock)
        imp = header.add_action(button("เพิ่มรายการ ▾", tooltip="แบบ DWG ใช้ปุ่ม นำเข้าแบบ ในหน้า แบบ 2D"))
        imp_menu = QMenu(imp)
        imp_menu.addAction("ตาราง BOM จาก ZWCAD / Excel / CSV…", actions.import_table)
        imp_menu.addAction("จากแบบกระบะมาตรฐาน (หน้า แบบกระบะ)…", lambda: self.window().go("models"))
        imp.setMenu(imp_menu)
        exp = header.add_action(button("ส่งออก ▾", tooltip="ส่ง Part List ออกเป็นตารางใน ZWCAD (DXF/DWG), Excel หรือ CSV"))
        exp_menu = QMenu(exp)
        exp_menu.addAction("ตาราง Part List สำหรับ ZWCAD (DXF)…", actions.export_cad_dxf)
        exp_menu.addAction("ตาราง Part List สำหรับ ZWCAD (DWG)…", actions.export_cad_dwg)
        exp_menu.addAction("BOM สำหรับ ZWCAD Data Link (CSV/Excel)…", actions.export_cad_table)
        exp_menu.addSeparator()
        exp_menu.addAction("Part List ภาษาไทย สำหรับสโตร์/ฝ่ายผลิต (Excel)…", actions.export_excel_report)
        exp_menu.addAction("Part List รูปแบบบริษัท (Parts List All Model พร้อมรูป)…", actions.export_company_bom)
        exp.setMenu(exp_menu)
        lay.addWidget(header)

        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("ค้นหา รหัส / ชื่อ / วัสดุ / เลขที่แบบ …")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(340)
        tools.addWidget(self.search)
        self.status_filter = QComboBox()
        self.status_filter.addItems(["ทุกสถานะ"] + STATUSES)
        tools.addWidget(self.status_filter)
        tools.addStretch(1)
        b = button("ปรับความหนา…", tooltip="กำหนดความหนาให้แถวที่เลือก/ทุกชิ้นที่เป็นแผ่น หรือคืนค่าตามแบบ DWG "
                                           "– ขนาดและน้ำหนักคำนวณใหม่")
        b.clicked.connect(self.adjust_thickness)
        tools.addWidget(b)
        b = button("เปลี่ยนวัสดุ…", tooltip="เลือกวัสดุให้แถวที่เลือก/ทุกรายการ หรือคืนค่าตามแบบ (M=Steel) "
                                          "– น้ำหนักคำนวณใหม่")
        b.clicked.connect(self.change_material)
        tools.addWidget(b)
        for text, slot, tip in (("+ เพิ่มแถว", self.add_row, "เพิ่มแถวว่างท้ายตาราง แล้วดับเบิลคลิกเพื่อพิมพ์"),
                                ("ลบแถวที่เลือก", self.remove_rows, "ลบแถวที่เลือก (คลิก/Shift/Ctrl เลือกหลายแถว)"),
                                ("เรียงลำดับใหม่", self.renumber, "ตั้งเลขลำดับ 1, 2, 3 … ตามแถวในตารางใหม่")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            tools.addWidget(b)
        lay.addLayout(tools)

        self.model = PartTableModel(state.partlist, self)
        self.model.densities = state.settings.densities
        self.proxy = PartFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        empty_hint(self.view, lambda: "ไม่พบรายการที่ตรงกับการค้นหา / ตัวกรอง – ล้างช่องค้นหาเพื่อดูทั้งหมด" if self.state.partlist.parts else
                   "ยังไม่มีรายการ – นำเข้าแบบ DWG/DXF ที่หน้า ① แบบ 2D (ลากไฟล์มาวางก็ได้) "
                   "หรือกด เพิ่มรายการ ▾ (ตาราง BOM Excel/CSV, แบบกระบะมาตรฐาน)")
        self.view.setItemDelegate(ChoiceDelegate(self.view))
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(-1, Qt.AscendingOrder)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed |
                                  QAbstractItemView.AnyKeyPressed)
        self.view.verticalHeader().setDefaultSectionSize(30)
        self.view.verticalHeader().setVisible(False)
        hh = self.view.horizontalHeader()
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(QHeaderView.Interactive)
        for i, key in enumerate(COLUMN_KEYS):
            if key in COLUMN_WIDTHS:
                self.view.setColumnWidth(i, COLUMN_WIDTHS[key])
        lay.addWidget(self.view, 1)

        self.footer = QLabel()
        self.footer.setObjectName("Hint")
        lay.addWidget(self.footer)

        self.search.textChanged.connect(self.proxy.set_query)
        self.status_filter.currentTextChanged.connect(
            lambda s: self.proxy.set_status("" if s == "ทุกสถานะ" else s))
        self.model.dataChanged.connect(self._edited)
        state.partlist_changed.connect(self._external_change)
        state.partlist_replaced.connect(lambda: self.model.set_partlist(self.state.partlist))
        self._update_footer()

    # ---------------------------------------------------------------------
    def _edited(self, top_left=None, *args) -> None:
        self._editing = True
        try:
            self._sync_flat_material(top_left.row() if top_left is not None and top_left.isValid() else -1)
            self.state.mark_dirty()
        finally:
            self._editing = False

    def _sync_flat_material(self, row: int) -> None:
        """A material typed in the table also goes to the flat pattern of that code (used by the laser plan)."""
        parts = self.state.partlist.parts
        if not 0 <= row < len(parts) or not parts[row].part_no:
            return
        part = parts[row]
        flat = self.state.flats.get(part.part_no)
        if flat is not None and part.material and flat.material != part.material:
            flat.material = part.material
            beside(self.state, self.state.save_laser)  # the Part List is a file of this PC: it is changed all the same

    def _external_change(self) -> None:
        if not self._editing:
            self.model.refresh()
        self._update_footer()

    def _update_footer(self) -> None:
        pl = self.state.partlist
        issues = self.model.issues()
        errors = sum(1 for _r, level, _m in issues if level == "error")
        warns = len(issues) - errors
        text = (f"{len(pl.parts)} รายการ · จำนวนรวม {pl.total_qty:,.0f} ชิ้น/คัน · "
                f"น้ำหนักรวม {pl.total_weight:,.2f} kg/คัน")
        if errors or warns:
            text += f"   ·   ⚠ ต้องแก้ {errors} · ควรตรวจ {warns} (แถวสีแดง/เหลือง – ชี้เมาส์เพื่อดูสาเหตุ)"
        self.footer.setText(text)

    def _selected_rows(self) -> list[int]:
        return sorted({self.proxy.mapToSource(i).row() for i in self.view.selectionModel().selectedRows()})

    def add_row(self) -> None:
        rows = self._selected_rows()
        row = rows[-1] + 1 if rows else len(self.state.partlist.parts)
        self.model.insert_parts(row, [Part(item_no=str(len(self.state.partlist.parts) + 1))])
        self.state.mark_dirty()
        index = self.proxy.mapFromSource(self.model.index(row, COLUMN_KEYS.index("part_no")))
        self.view.scrollTo(index)
        self.view.setCurrentIndex(index)
        self.view.edit(index)

    def remove_rows(self) -> None:
        rows = self._selected_rows()
        if rows:
            self.model.remove_rows(rows)
            self.state.mark_dirty()

    def adjust_thickness(self) -> None:
        from ..work_dialogs import ThicknessDialog

        dialog = ThicknessDialog(self.state.partlist.parts, self._selected_rows(),
                                 self.state.settings.default_thickness, self)
        accepted = dialog.exec()
        dialog.deleteLater()
        if not accepted:
            return
        self.model.densities = self.state.settings.densities
        changed = dialog.apply(self.model.densities)
        if changed:
            self.state.mark_dirty()
        self.state.notify(f"ปรับความหนา {changed} รายการ")

    def change_material(self) -> None:
        from ..work_dialogs import MaterialDialog

        dialog = MaterialDialog(self.state.partlist.parts, self._selected_rows(), self)
        accepted = dialog.exec()
        if not accepted:
            dialog.deleteLater()
            return
        self.model.densities = self.state.settings.densities
        changed = dialog.apply(self.model.densities)
        dialog.deleteLater()
        self.materials_changed(changed)

    def materials_changed(self, changed) -> None:
        """Parts got a new material: the Part List and the flat patterns of their codes (laser plans use them)."""
        if not changed:
            self.state.notify("วัสดุเหมือนเดิม ไม่มีรายการเปลี่ยน")
            return
        flats = 0
        for part in changed:
            flat = self.state.flats.get(part.part_no) if part.part_no else None
            if flat is not None and flat.material != part.material:
                flat.material = part.material
                flats += 1
        saved = not flats or beside(self.state, self.state.save_laser)
        self.model.refresh()
        self.state.mark_dirty()
        self.state.notify(f"เปลี่ยนวัสดุ {len(changed)} รายการ" + (
            "" if not flats else f" · อัปเดตคลังรูปคลี่ {flats} รหัส" if saved else " · ⚠ คลังรูปคลี่ยังไม่ได้อัปเดต (ติดต่อเครื่องหลักไม่ได้)"))

    def renumber(self) -> None:
        self.state.partlist.renumber()
        self.state.mark_dirty()

    def _check_stock(self) -> None:
        """Material check of this Part List × beds: the result is on the store page."""
        stock = self.window().pages["stock"]
        if stock.run_check(show=False):
            self.window().go("stock")
            stock.tabs.setCurrentIndex(1)
