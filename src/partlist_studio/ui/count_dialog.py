"""ทยอยนับสต็อก on the PC: type what was counted (from the paper ใบนับ, or said over the phone) for the items of today."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QSpinBox, QTableWidgetItem, QVBoxLayout

from ..core import cycle_count
from ..core.access import Perm
from ..core.catalog import code_finder
from ..core.shelf import NotSaved, kind_of, split_key
from ..core.stock import _key
from . import theme
from .widgets import button, fit_to_screen, table

HEADS = ["ช่องเก็บ", "รหัสสินค้า", "รายการ", "ในระบบ", "นับได้จริง", "ต่าง", "หน่วย", "สถานะ"]
SYSTEM, COUNTED, DIFF, UNIT, STATE = 3, 4, 5, 6, 7


def _num(text: str) -> float | None:
    try:
        v = float(text.replace(",", "").strip())
    except ValueError:
        return None
    return v if 0 <= v <= 1e6 else None


def print_sheet(state, service, actions) -> None:
    path = actions.save_path("ใบนับสต็อก", "ใบนับสต็อก.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
    if path:
        cycle_count.export_sheet(service.count_items(), service._where, path)
        state.notify("บันทึกใบนับแล้ว – พิมพ์แล้วนำไปนับ")


def save_counts(state, service, good: list[tuple]) -> str:
    """good: (stock item, counted, the balance it was compared with). An AJ for what differs - saved, or a draft for
    accounting when this person may not adjust; every count is remembered. Answers what was done, in words. NotSaved when one
    of the balances moved meanwhile: nothing of it is saved."""
    done = state.save_counts([(item.code, v, before) for item, v, before in good], state.who())
    message = f"บันทึกยอดนับ {len(good)} รายการ – ตรงกับระบบทั้งหมด"
    if done.get("doc_no"):
        n = done["lines"]
        message = f"บันทึกยอดนับ {len(good)} รายการ · " + (
            f"ปรับยอด {n} รายการแล้ว ({done['doc_no']})" if done["posted"] else
            f"ไม่ตรง {n} – ทำใบร่าง {done['doc_no']} ให้บัญชีบันทึก")
    service.bump("counted")
    state.notify(message)
    return message


class CountDialog(QDialog):
    def __init__(self, state, service, actions, parent=None):
        super().__init__(parent)
        self.state, self.service, self.actions = state, service, actions
        self.setWindowTitle("นับสต็อกวันนี้")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.how = QLabel()
        self.how.setWordWrap(True)
        row.addWidget(self.how, 1)
        row.addWidget(QLabel("นับวันละ"))
        self.per_day = QSpinBox()
        self.per_day.setRange(*cycle_count.PER_DAY_RANGE)
        self.per_day.setSuffix(" รายการ")
        self.per_day.setValue(service.counts.per_day)
        self.per_day.editingFinished.connect(self._per_day)
        row.addWidget(self.per_day)
        lay.addLayout(row)
        hint = QLabel("พิมพ์เฉพาะช่อง นับได้จริง ของรายการที่นับแล้ว – ช่องที่เว้นไว้ยังไม่นับ และจะยกไปวันถัดไป")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.table = table(HEADS, [110, 160, 260, 80, 100, 80, 70], editable=True)
        self.table.itemChanged.connect(self._typed)
        lay.addWidget(self.table, 1)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet(f"color:{theme.STATUS_COLORS['ขาด']};")
        lay.addWidget(self.problem)
        row = QHBoxLayout()
        paper = button("พิมพ์ใบนับ…", tooltip="ตารางเปล่าเรียงตามช่องเก็บ ไม่มียอดในระบบ ให้นับจริงแล้วเขียน")
        paper.clicked.connect(lambda: print_sheet(state, service, actions))
        row.addWidget(paper)
        row.addStretch(1)
        close = button("ปิด")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.ok = button("บันทึกยอดนับ", "primary")
        self.ok.clicked.connect(self.save)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.message = ""
        self.load()
        fit_to_screen(self, 1000, 620)
        self.table.setFocus()

    def load(self, typed: dict[str, str] | None = None, changed: set | None = None) -> None:
        """typed: numbers of rows that were not saved, kept."""
        today = self.service.count_today()
        self.rows = [r for r in today["rows"] if not r["done"]]
        done = today["done"] + today["extra"]
        parts = [f"<b>วันนี้นับแล้ว {today['done']}/{today['today']}</b>" + (f" (+{today['extra']} นอกรายการ)" if today["extra"] else ""),
                 f"ทั้งสโตร์นับแล้ว {today['counted']:,}/{today['total']:,} รายการ"]
        if today["never"]:
            parts.append(f"ครบทุกรายการในอีก ~{today['days_left']:,} วันทำงาน")
        if today["checked"]:
            parts.append(f"ยอดตรง {today['right'] / today['checked']:.0%}")
        self.how.setText(" · ".join(parts) if self.rows or done else "ไม่มีรายการให้นับวันนี้ – นับครบและยังไม่ถึงรอบใหม่")
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            state = "ยอดเพิ่งเปลี่ยน ตรวจอีกครั้ง" if changed and r["key"] in changed else "มือถือส่งแล้ว รอยืนยัน" if r["waiting"] else r["why"]
            cells = [r["location"], r["code"], r["name"], f"{r['on_hand']:g}", (typed or {}).get(r["key"], ""), "", r["unit"], state]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c != COUNTED:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if c in (SYSTEM, COUNTED, DIFF):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, c, item)
        self.table.blockSignals(False)
        for i in range(len(self.rows)):
            self._diff(i)
        self._buttons()
        if self.rows:
            self.table.setCurrentCell(0, COUNTED)

    def _diff(self, i: int) -> None:
        v = _num(self.table.item(i, COUNTED).text())
        diff = None if v is None else round(v - self.rows[i]["on_hand"], 6)
        self.table.blockSignals(True)
        self.table.item(i, DIFF).setText("" if diff is None else "ตรง" if not diff else f"{diff:+g}")
        self.table.blockSignals(False)

    def _typed(self, item) -> None:
        if item.column() == COUNTED:
            self._diff(item.row())
            self._buttons()

    def _buttons(self) -> None:
        n = sum(1 for i in range(len(self.rows)) if _num(self.table.item(i, COUNTED).text()) is not None)
        self.ok.setEnabled(bool(n) and self.state.can(Perm.DOC_DRAFT))
        self.ok.setText(f"บันทึกยอดนับ {n} รายการ" if n else "บันทึกยอดนับ")

    def _per_day(self) -> None:
        if self.per_day.value() != self.service.counts.per_day:
            typed = {r["key"]: self.table.item(i, COUNTED).text() for i, r in enumerate(self.rows)}
            try:
                self.service.set_per_day(self.per_day.value())  # the main PC makes the list of the day again
            except NotSaved as e:
                self.per_day.setValue(self.service.counts.per_day)
                self.problem.setText(e.text)
                return
            self.load(typed)

    def save(self) -> None:
        """An AJ for what differs (saved, or a draft for accounting when this person may not adjust); every count is remembered."""
        find = code_finder(self.state.stock)
        good, left, changed = [], {}, set()
        for i, r in enumerate(self.rows):
            text = self.table.item(i, COUNTED).text()
            v, item = _num(text), find(r["code"])
            if v is None:
                continue
            if item is None or abs(item.on_hand - r["on_hand"]) > 1e-3:  # a phone or a document moved it meanwhile
                left[r["key"]] = text
                changed.add(r["key"])
                continue
            good.append((item, v, item.on_hand))
        self.problem.setText("")
        if good:
            try:
                self.message = save_counts(self.state, self.service, good)
            except NotSaved as e:  # nothing of it was saved: what was typed stays, the balances are read again
                left = {r["key"]: self.table.item(i, COUNTED).text() for i, r in enumerate(self.rows)}
                changed |= {_key(split_key(c.key)[1]) for c in e.clashes if kind_of(c.key) == "item"}
                self.load(left, changed)
                self.problem.setText(e.text)
                return
        self.load(left, changed)
        if not changed and not self.rows:
            self.accept()
