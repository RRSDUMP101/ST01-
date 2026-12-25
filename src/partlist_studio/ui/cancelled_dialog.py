"""เอกสารที่ยกเลิกแล้ว แต่ใบงานยังนับ: the list (core/cancelled_docs.py). It only shows - a number of a job changes after rows
were ticked and the question answered with yes."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout

from ..core import cancelled_docs
from ..core.access import AccessDenied, Perm
from ..core.express import thai_date
from ..core.shelf import NotSaved
from . import theme
from .state import AppState
from .widgets import button, empty_hint, fill, fit_to_screen, table

HEADS = ["เลือก", "งาน / SO", "รหัสชิ้นส่วน", "ชิ้นส่วน", "เอกสารที่ยกเลิก", "ยอดในใบงาน", "ตอนนี้", "เอาออก", "หลังแก้", "หมายเหตุ"]
TICK, NOW, OFF, AFTER, NOTE = 0, 6, 7, 8, 9


class CancelledDialog(QDialog):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.rows: list[cancelled_docs.Row] = []
        self.done_rows = 0
        self.setWindowTitle("เอกสารที่ยกเลิกแล้ว แต่ใบงานยังนับ")
        lay = QVBoxLayout(self)
        hint = QLabel("เดิมการยกเลิกเอกสารคืนยอดสต็อก แต่ไม่ได้คืนยอด <b>เบิกแล้ว / รับเข้าแล้ว</b> ในใบงาน (ตอนนี้คืนให้เองแล้ว) – "
                      "ตารางนี้คือใบเก่าที่ยังนับอยู่ ติ๊กแถวที่ถูกต้องแล้วกดปุ่มแก้ยอด "
                      f"<b>ยังไม่มีอะไรเปลี่ยนจนกว่าจะยืนยัน</b> · แถว {cancelled_docs.LOOK} = ตัวเลขไม่ชัดเจน โปรแกรมไม่เสนอจำนวนและไม่แก้ให้")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.table = table(HEADS, [48, 100, 125, 165, 120, 98, 60, 68, 62])
        empty_hint(self.table, "ไม่พบเอกสารที่ยกเลิกแล้วแต่ใบงานยังนับอยู่")
        self.table.itemChanged.connect(self._ticked)
        self.table.itemSelectionChanged.connect(self._explain)
        lay.addWidget(self.table, 1)
        self.detail = QLabel()  # the whole note of the chosen row: the column is too narrow for it
        self.detail.setObjectName("Hint")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet(f"color:{theme.STATUS_COLORS['ขาด']};")
        lay.addWidget(self.problem)
        row = QHBoxLayout()
        self.all_btn = button("เลือกทั้งหมดที่แก้ได้")
        self.all_btn.clicked.connect(lambda: self._tick_all(len(self.ticked()) < sum(x.sure for x in self.rows)))
        row.addWidget(self.all_btn)
        self.info = QLabel()
        self.info.setObjectName("Hint")
        self.info.setWordWrap(True)
        row.addWidget(self.info, 1)
        close = button("ปิด")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.ok = button("แก้ยอดในใบงาน…", "primary")
        self.ok.setAutoDefault(False)
        self.ok.clicked.connect(self.save)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.load()
        fit_to_screen(self, 1180, 560)

    def load(self) -> None:
        self.rows = cancelled_docs.find(self.state.jobs, self.state.ledger.docs)
        cells = []
        for x in self.rows:
            r = x.row
            how = "รับชิ้นงาน" if r.field == "received" else "จ่ายชิ้นส่วน"
            note = x.why or " · ".join(t for t in (f"{how} {thai_date(x.doc.date)}", f"ยกเลิกโดย {x.doc.cancelled_by}" if x.doc.cancelled_by else "",
                                                   x.doc.cancel_reason) if t)
            cells.append(["", r.job_no, r.code, r.name, r.doc_no, r.field_name, r.now, r.qty if x.sure else cancelled_docs.LOOK, "", note])
        first: dict[tuple, float] = {}
        for x, c in zip(self.rows, cells):  # several documents in one number: every row says what the job has now
            c[NOW] = first.setdefault(x.number, max(y.row.now for y in self.rows if y.number == x.number))
        fill(self.table, cells)
        self.table.blockSignals(True)
        for i, x in enumerate(self.rows):
            for c in range(len(HEADS)):
                self.table.item(i, c).setToolTip(x.why or self.table.item(i, c).text())
            tick = self.table.item(i, TICK)
            tick.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable if x.sure else Qt.NoItemFlags)
            if x.sure:
                tick.setCheckState(Qt.Unchecked)
            else:
                self.table.item(i, OFF).setForeground(theme.status_color("รอสั่งซื้อ"))
        self.table.blockSignals(False)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self._explain()
        self._ticked()

    def _explain(self) -> None:
        row = self.table.currentRow()
        if not 0 <= row < len(self.rows):
            self.detail.setText("เลือกแถวเพื่ออ่านหมายเหตุเต็ม")
            return
        x = self.rows[row]
        self.detail.setText(f"{x.row.job_no} · {x.row.code or x.row.name} · {x.row.doc_no}: "
                            + (f"{cancelled_docs.LOOK} – " if not x.sure else "") + self.table.item(row, NOTE).text())

    def ticked(self) -> set[int]:
        return {i for i, x in enumerate(self.rows) if x.sure and self.table.item(i, TICK).checkState() == Qt.Checked}

    def _tick_all(self, on: bool) -> None:
        self.table.blockSignals(True)
        for i, x in enumerate(self.rows):
            if x.sure:
                self.table.item(i, TICK).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._ticked()

    def _ticked(self, item=None) -> None:
        if item is not None and item.column() != TICK:
            return
        chosen = self.ticked()
        after = cancelled_docs.after_ticks(self.rows, chosen)
        self.table.blockSignals(True)
        for i, x in enumerate(self.rows):
            cell = self.table.item(i, AFTER)
            cell.setText(f"{after[i]:g}" if i in after else "–" if x.sure else "")
            cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.blockSignals(False)
        may = self.state.can(Perm.DOC_CANCEL)
        self.ok.setEnabled(bool(chosen) and may)
        self.ok.setText(f"แก้ยอดในใบงาน {len(chosen)} รายการ…" if chosen else "แก้ยอดในใบงาน…")
        sure = sum(x.sure for x in self.rows)
        self.all_btn.setEnabled(bool(sure))
        self.all_btn.setText("ไม่เลือกเลย" if sure and len(chosen) == sure else "เลือกทั้งหมดที่แก้ได้")
        self.info.setText((cancelled_docs.summary(self.rows) if self.rows else "ยอดในใบงานถูกต้องแล้ว")
                          + ("" if may or not self.rows else " · บทบาทนี้ดูได้อย่างเดียว (ต้องมีสิทธิ์ยกเลิกเอกสาร)"))

    def save(self) -> None:
        chosen = sorted(self.ticked())
        if not chosen:
            return
        after = cancelled_docs.after_ticks(self.rows, set(chosen))
        lines = [f"{self.rows[i].row.job_no} · {self.rows[i].row.code or self.rows[i].row.name} · {self.rows[i].row.field_name}: "
                 f"{after[i] + self.rows[i].row.qty:g} → {after[i]:g} ({self.rows[i].row.doc_no})" for i in chosen]
        more = f"\n… และอีก {len(lines) - 12} รายการ" if len(lines) > 12 else ""
        if QMessageBox.question(self, "แก้ยอดในใบงาน", f"แก้ยอดในใบงาน {len(lines)} รายการนี้?\n\n" + "\n".join(lines[:12]) + more
                                + "\n\nยอดสต็อกไม่เปลี่ยน (คืนไปแล้วตอนยกเลิกเอกสาร)", QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            n = self.state.undo_cancelled([self.rows[i].row for i in chosen])
        except (NotSaved, AccessDenied) as e:
            self.load()  # the list as it is now: somebody may have changed one of the numbers
            self.problem.setText(str(e))
            return
        self.done_rows += n
        self.problem.setText("")
        self.load()
        self.state.notify(f"แก้ยอดในใบงานแล้ว {n} รายการ (ดูได้ในบันทึกการใช้งาน)")
        if not self.rows:
            self.accept()
