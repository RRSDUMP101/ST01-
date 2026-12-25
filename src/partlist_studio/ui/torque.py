"""แรงขันจริง: the box in the card of a part, and the window with all bolts of the vehicle, from where the record is given on."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..core import torque_log
from ..core.install_manual import _CSS, FAIL, PASS
from . import theme
from .widgets import button, run_async, table

MARK = {PASS: "✔", FAIL: "✖", torque_log.NOTED: "•"}
TIP = ("ค่าที่อ่านได้จากประแจวัดแรงบิดของจุดนี้ เป็น Nm – เก็บกับงานคันนี้ ส่งให้ฝ่ายอื่นได้ที่ปุ่ม “บันทึกแรงขัน…”\n"
       "พิมพ์ค่าใหม่ทับได้ทุกเมื่อ ค่าเดิมเก็บไว้เป็นประวัติ · ลบค่าออกแล้วบันทึก = ยังไม่ได้วัด")


def coloured(result: str, text: str) -> str:
    return f"<span style='color:{theme.status_color(result).name()}'><b>{text}</b></span>"


class TorqueBox(QFrame):
    """In the card: what the bolt should get, and the field for what it got. It changes nothing by itself."""

    measured = Signal(str, object, bool, str)  # part id, Nm or None, for all bolts like it too, who
    go_next = Signal(str)  # the next bolt like this one that is not measured yet

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TorqueBox")
        self.setStyleSheet(f"#TorqueBox {{ background: {theme.c('#F1F6FC')}; border: 1px solid {theme.c('#C5D6EA')}; border-radius: 8px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 6, 9, 7)
        lay.setSpacing(4)
        self.asked = QLabel()
        self.asked.setWordWrap(True)
        self.asked.setTextFormat(Qt.RichText)
        lay.addWidget(self.asked)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.name = QLabel("<b>แรงขันจริง</b>")
        row.addWidget(self.name)
        self.value = QLineEdit()
        self.value.setPlaceholderText("เช่น 110")
        self.value.setToolTip(TIP)
        self.value.setMinimumWidth(56)
        self.value.setAlignment(Qt.AlignRight)
        self.value.returnPressed.connect(self.save)
        row.addWidget(self.value, 1)
        row.addWidget(QLabel("Nm"))
        self.save_btn = button("บันทึกแรงขัน", "primary", TIP)
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.save_btn)
        self.next_btn = button("▶", tooltip="ไปจุดถัดไปที่เหมือนกันและยังไม่ได้วัด")
        self.next_btn.clicked.connect(lambda: self.go_next.emit(self._next))
        row.addWidget(self.next_btn)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(5)
        row.addWidget(QLabel("ผู้วัด"))
        self.by = QLineEdit()
        self.by.setPlaceholderText("ชื่อช่างที่ขัน / วัด")
        self.by.returnPressed.connect(self.save)
        row.addWidget(self.by, 1)
        self.all_like = QCheckBox()
        row.addWidget(self.all_like)
        lay.addLayout(row)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setTextFormat(Qt.RichText)
        lay.addWidget(self.state)
        self._id = self._next = self._was = ""
        self.hide()

    def show_part(self, model, part, job, by: str = "", keep: bool = False) -> None:
        """`keep`: the same part again: what was typed and not saved stays."""
        spec = torque_log.spec_of(model, part, job) if job is not None else None
        self.setVisible(spec is not None)
        if spec is None:
            self._id = ""
            return
        typed = (self.value.text(), self.all_like.isChecked()) if keep and self._id == part.id and self.unsaved() else None
        entry, same = torque_log.find(job, spec) or {}, torque_log.like(model, part)
        got = {p.id: torque_log.value_of(job, model, p) for p in same}
        self._id = part.id
        rest = same[next((n for n, p in enumerate(same) if p is part), 0) + 1:] + same
        self._next = next((p.id for p in rest if got[p.id] is None and p is not part), "")
        self.next_btn.setVisible(bool(self._next))
        self.name.setText("<b>แรงขันจริงของขั้นนี้</b>" if spec.of_step else "<b>แรงขันจริง</b>")
        self.asked.setText(f"เกณฑ์ <b>{spec.text}</b> <span style='color:{theme.MUTED}'>({spec.source})</span>" if spec.text
                           else f"<span style='color:{theme.MUTED}'>ไม่มีเกณฑ์ของขนาดนี้ในคู่มือ – บันทึกค่าที่ขันจริงไว้ได้</span>")
        value = entry.get("value")
        self._was = "" if value is None else f"{value:g}"
        self.value.setText(self._was)
        if not self.by.text().strip():
            self.by.setText(by)
        self.all_like.setText(f"ทั้ง {len(same)} จุดที่เหมือนกัน")
        self.all_like.setToolTip(f"บันทึกค่าเดียวกันให้ทั้ง {len(same)} จุด ({part.name}) – ใช้เมื่อขันทุกจุดด้วยค่าเดียวกันแล้วเท่านั้น")
        self.all_like.setVisible(len(same) > 1)
        self.all_like.setChecked(False)
        done = sum(v is not None for v in got.values())
        words = []
        if value is not None:
            result = torque_log.judge(value, spec.lo, spec.hi)
            words.append(coloured(result, f"{MARK[result]} {value:g} Nm {result}") + f" · {html.escape(entry.get('by') or 'ไม่ระบุผู้วัด')} · {entry.get('time', '')}")
            if entry.get("before"):
                words.append(f"<span style='color:{theme.MUTED}'>ค่าก่อนหน้า: " + ", ".join(f"{b['value']:g}" for b in entry["before"][:4]) + "</span>")
        if len(same) > 1:
            words.append(f"{torque_log.place_words(model, part)} · วัดแล้ว {done}/{len(same)} จุด")
        self.state.setText("<br>".join(words))
        self.state.setVisible(bool(words))
        if typed:
            self.value.setText(typed[0])
            self.all_like.setChecked(typed[1])

    def unsaved(self) -> bool:
        return bool(self._id) and self.value.text().strip() != self._was

    def save(self) -> bool:
        """False: what was typed is no torque; the box says why."""
        try:
            value = torque_log.read_number(self.value.text())
        except ValueError as e:
            self.state.setText(f"<span style='color:{theme.c('#B4231B')}'><b>{e}</b></span>")
            self.state.show()
            self.value.setFocus()
            self.value.selectAll()
            return False
        self.measured.emit(self._id, value, self.all_like.isVisibleTo(self) and self.all_like.isChecked(), self.by.text().strip())
        return True


T_STEP, T_WHERE, T_WHAT, T_CALL, T_SIZE, T_SPEC, T_VALUE, T_RESULT, T_BY, T_TIME, T_NOTE = range(11)
SHOWN = (("จุดที่มีเกณฑ์ และจุดที่วัดแล้ว", lambda r: r["lo"] is not None or r["value"] is not None), ("ทุกจุด", lambda r: True), ("ยังไม่ได้วัด", lambda r: r["value"] is None and r["lo"] is not None),
         ("ไม่ผ่านเกณฑ์", lambda r: r["result"] == FAIL), ("วัดแล้ว", lambda r: r["value"] is not None))


class TorqueDialog(QDialog):
    """All bolts of this vehicle in one table: typed one under the other, and given on to the other departments."""

    changed = Signal()  # a reading was written into the job: whoever owns the job keeps it
    named = Signal()  # the number of the job, or the VIN
    show_part = Signal(str)

    def __init__(self, parent: QWidget | None, job, model=None, by: str = "", settings=None, data_dir: Path | None = None, others=None, only: str = ""):
        """`others()`: the other jobs that the program keeps, for the rows of all vehicles. `only`: words to begin the search with."""
        super().__init__(parent)
        self.job, self.model, self.settings, self.data_dir, self.others = job, model, settings, data_dir, others
        self.setWindowTitle("บันทึกแรงขันจริง")
        self.resize(1220, 660)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.job_no, self.vin, self.by = QLineEdit(job.job_no), QLineEdit(job.vin), QLineEdit(by)
        self.by.setPlaceholderText("ชื่อช่างที่ขัน / วัด")
        for words, box in (("เลขที่งาน / SO", self.job_no), ("VIN", self.vin), ("ผู้วัด", self.by)):
            row.addWidget(QLabel(words))
            row.addWidget(box, 1)
        for box in (self.job_no, self.vin):
            box.setPlaceholderText("ให้ฝ่ายอื่นรู้ว่าเป็นรถคันไหน")
            box.editingFinished.connect(self._name)
        lay.addLayout(row)
        self.total = QLabel()
        self.total.setTextFormat(Qt.RichText)
        self.total.setWordWrap(True)
        lay.addWidget(self.total)
        row = QHBoxLayout()
        self.shown = QComboBox()
        self.shown.addItems([words for words, _f in SHOWN])
        self.shown.currentIndexChanged.connect(lambda _i: self._filter())
        self.search = QLineEdit(only)
        self.search.setPlaceholderText("ค้นหา ขั้น ชิ้นส่วน ชื่อที่ช่างเรียก ขนาด…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._filter())
        row.addWidget(self.shown)
        row.addWidget(self.search, 1)
        lay.addLayout(row)
        self.list = table(["ขั้น", "จุด", "ชิ้นส่วน / ยึดอะไร", "ช่างเรียก", "ขนาด", "เกณฑ์ (Nm)", "แรงขันจริง (Nm)", "ผล", "ผู้วัด", "วันเวลา", "หมายเหตุ"],
                          [38, 82, 222, 166, 74, 92, 108, 78, 92, 124, 100], editable=True)
        self.list.itemChanged.connect(self._typed)
        lay.addWidget(self.list, 1)
        hint = QLabel("พิมพ์ในช่อง “แรงขันจริง” แล้วกด Enter – บันทึกให้ทันที เก็บกับงานคันนี้ · เลือกหลายแถว (Shift / Ctrl) แล้วพิมพ์ = ใส่ค่าเดียวกันทุกแถวที่เลือก · ดับเบิลคลิกช่อง “ขั้น” = ดูจุดนั้นในภาพ 3 มิติ")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout()
        self.say = QLabel()
        self.say.setObjectName("Hint")
        self.say.setWordWrap(True)
        row.addWidget(self.say, 1)
        for text, slot, kind, tip in (
                ("คัดลอกสรุป", lambda: self.copy(), "", "ข้อความสั้น ๆ สำหรับวางใน LINE หรืออีเมล: งาน VIN จำนวนที่วัด และจุดที่ไม่ผ่าน"),
                ("Google Sheets", lambda: self.push(), "", "ส่งค่าที่วัดของคันนี้ไปแท็บของงานนี้ใน Google Sheet ที่ตั้งไว้ในหน้า Google Sheets"),
                ("PDF…", lambda: self.export("pdf"), "", "ใบบันทึกแรงขันสำหรับพิมพ์และเซ็น"),
                ("ส่งออก Excel…", lambda: self.export("xlsx"), "accent", "แผ่น “บันทึกแรงขัน” สำหรับเซ็น และแผ่น “ข้อมูล” 1 แถวต่อ 1 จุด ให้ฝ่ายอื่นนำไปบันทึกต่อ"),
                ("ปิด", self.accept, "primary", "")):
            b = button(text, kind, tip) if kind else button(text, tooltip=tip)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        self.list.cellDoubleClicked.connect(lambda r, c: self.show_part.emit(self._rows[r]["id"]) if c == T_STEP and self._rows[r]["id"] else None)
        self._loading = False
        self.fill()

    # ---- the table
    def fill(self) -> None:
        self._rows = torque_log.rows(self.job, self.model)
        self._loading = True
        self.list.setRowCount(len(self._rows))
        for r in range(len(self._rows)):
            self._paint(r)
        self._loading = False
        self._filter()

    def _paint(self, r: int) -> None:
        row = self._rows[r]
        cells = (row["step"] or "", row["where"], row["what"], row["call"], f"{row['size']} {row['grade']}".strip(), row["spec"], "" if row["value"] is None else f"{row['value']:g}",
                 row["result"], row["by"], row["time"], " · ".join(x for x in (row["note"], f"⚠ {row['warn']}" if row["warn"] else "") if x))
        for c, value in enumerate(cells):
            item = self.list.item(r, c)  # the same one again: it may be the cell somebody is just typing in
            if item is None:
                item = QTableWidgetItem()
                self.list.setItem(r, c, item)
            item.setText(str(value))
            item.setToolTip("\n".join(f"{b['value']:g} Nm · {b.get('by') or '-'} · {b.get('time', '')}" for b in [{"value": row["value"], "by": row["by"], "time": row["time"]}, *row["before"]])
                            if c == T_VALUE and row["before"] and row["value"] is not None else str(value))
            if c not in (T_VALUE, T_NOTE) or not row["id"]:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if c in (T_STEP, T_SIZE, T_SPEC, T_VALUE, T_RESULT):
                item.setTextAlignment(Qt.AlignCenter)
            if c == T_RESULT:
                item.setForeground(QBrush(theme.status_color(row["result"])))
            if c == T_VALUE:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                item.setBackground(QBrush(theme.OK_BG if row["result"] == PASS else theme.ERROR_BG if row["result"] == FAIL else theme.WARN_BG))

    def _filter(self) -> None:
        wanted, words = SHOWN[self.shown.currentIndex()][1], self.search.text().lower().split()
        for r, row in enumerate(self._rows):
            text = f"ขั้น {row['step']} {row['where']} {row['what']} {row['call']} {row['size']} {row['note']} {row['by']}".lower()
            self.list.setRowHidden(r, not (wanted(row) and all(w in text for w in words)))
        s = torque_log.summary(self._rows)
        parts = [f"<b>วัดแล้ว {s['done']} จุด</b>", coloured(PASS, f"ผ่าน {s['ok']}"), coloured(FAIL if s["bad"] else "", f"ไม่ผ่าน {s['bad']}"),
                 f"ยังไม่ได้วัด {s['left']} จาก {s['need']} จุดที่มีเกณฑ์ – {html.escape(self.job.product_spec.name)}", html.escape(self.job.vehicle_name)]
        self.total.setText(" · ".join(parts + ([] if self.job.job_no or self.job.vin else [coloured(FAIL, "ยังไม่ได้ใส่เลขงานหรือ VIN")])))

    def _typed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() not in (T_VALUE, T_NOTE):
            return
        r, text, is_value = item.row(), item.text(), item.column() == T_VALUE  # the item itself is gone once its row is painted
        value = None
        if is_value:
            try:
                value = torque_log.read_number(text)
            except ValueError as e:
                self.say.setText(f"✖ {text}: {e}")
                self._loading = True
                self._paint(r)
                self._loading = False
                return
        chosen = {i.row() for i in self.list.selectedIndexes() if not self.list.isRowHidden(i.row())}
        many = [k for k in sorted(chosen if r in chosen else {r}) if self._rows[k]["id"]]
        self.by.setText(" ".join(self.by.text().split()))
        self._loading = True
        for k in many if is_value else [r]:
            row = self._rows[k]
            part = self.model.part(row["id"])
            if is_value:
                torque_log.save(self.job, self.model, part, value, self.by.text())
            else:
                torque_log.save(self.job, self.model, part, row["value"], row["by"] or self.by.text(), note=text)
            spec = torque_log.spec_of(self.model, part, self.job)
            self._rows[k] = torque_log.row_of(spec, self.job, row)
            self._paint(k)
        self._loading = False
        self._filter()
        self.say.setText(f"บันทึกแล้ว {len(many)} จุด" if is_value else "บันทึกหมายเหตุแล้ว")
        self.changed.emit()

    def _name(self) -> None:
        number, vin = self.job_no.text().strip(), self.vin.text().strip()
        if (number, vin) == (self.job.job_no, self.job.vin):
            return
        self.job.job_no, self.job.vin = number, vin
        self.named.emit()
        self.fill()

    # ---- given on
    def _ready(self) -> bool:
        if any(r["value"] is not None for r in self._rows):
            return True
        self.say.setText("ยังไม่มีค่าแรงขันที่บันทึกไว้ในงานนี้ – พิมพ์ในช่อง “แรงขันจริง” ก่อน")
        return False

    def copy(self) -> str:
        text = torque_log.summary_text(self.job, self._rows)
        QGuiApplication.clipboard().setText(text)
        self.say.setText("คัดลอกสรุปแล้ว – วางใน LINE หรืออีเมลได้เลย")
        return text

    def export(self, kind: str, path: str = "", everybody: bool | None = None) -> str:
        """`everybody`: the rows of the other jobs too (None = asked for, when there are any)."""
        if not self._ready():
            return ""
        others = [(j, t) for j, t in (self.others() if kind == "xlsx" and self.others and everybody is not False else []) if any(r["value"] is not None for r in t)]
        if others and everybody is None:
            everybody = QMessageBox.question(self, "ส่งออก Excel", f"โปรแกรมเก็บค่าแรงขันของงานอื่นไว้อีก {len(others)} คัน\n\nใส่ในแผ่น “ข้อมูล” ด้วยไหม? (แผ่นสำหรับเซ็นมีเฉพาะคันนี้)") == QMessageBox.Yes
        if not path:
            stem = "".join(c if c not in '\\/:*?"<>|' else "-" for c in f"บันทึกแรงขัน_{self.job.job_no or self.job.vin or 'งานใหม่'}")
            path, _ = QFileDialog.getSaveFileName(self, "บันทึกแรงขัน", f"{stem}.{kind}", "Excel (*.xlsx)" if kind == "xlsx" else "PDF (*.pdf)")
        if not path:
            return ""
        try:
            if kind == "xlsx":
                form = [r for r in self._rows if r["lo"] is not None or r["value"] is not None]  # not the small screws nobody measures
                count = torque_log.to_xlsx(self.job, form, path, others if everybody else ())
                self.say.setText(f"บันทึก {Path(path).name} แล้ว – {count} จุด ส่งไฟล์นี้ให้ฝ่ายอื่นได้เลย")
            else:
                from .pages.install import write_pdf

                open(path, "ab").close()  # still open in a reader: Qt would write nothing and say nothing
                write_pdf(path, torque_log.render_html(self.job, self._rows, _CSS))
                self.say.setText(f"บันทึก {Path(path).name} แล้ว")
        except OSError as e:
            QMessageBox.warning(self, "บันทึกแรงขัน", f"บันทึก {Path(path).name} ไม่ได้ – ถ้าเปิดไฟล์นี้อยู่ให้ปิดก่อน\n\n{e}")
            return ""
        return path

    def push(self, client=None) -> bool:
        """This vehicle's readings into a tab of its own in the company's Google Sheet: nobody else's rows are touched."""
        if not self._ready():
            return False
        url = self.settings.get("google/sheet_url") if self.settings else ""
        credentials = self.settings.get("google/credentials") if self.settings else ""
        if client is None and not (url and credentials):
            QMessageBox.information(self, "Google Sheets", "ยังไม่ได้ตั้งค่า Google Sheets – เลือกไฟล์ credentials และวางลิงก์ชีตที่หน้า “Google Sheets” ก่อน\n\nระหว่างนี้ใช้ ส่งออก Excel… แทนได้")
            return False
        if not (self.job.job_no or self.job.vin):
            self.say.setText("ใส่เลขงานหรือ VIN ก่อน – ใช้เป็นชื่อแท็บใน Google Sheet")
            return False
        from ..core.gsheets import SheetsClient

        client = client or SheetsClient(credentials, token_path=str((self.data_dir or Path.home()) / "google_token.json"))
        tab = "แรงขัน " + "".join("-" if c in "[]*?:/\\'" else c for c in self.job.job_no or self.job.vin)[:80]
        data = torque_log.for_sheet([list(torque_log.FLAT_COLUMNS), *torque_log.flat(self.job, self._rows)])
        self.say.setText("กำลังส่งไป Google Sheets …")

        def done(_url) -> None:
            self.say.setText(f"ส่ง {len(data) - 1} จุดไปแท็บ “{tab}” แล้ว")

        def failed(message: str) -> None:
            self.say.setText("ส่งไป Google Sheets ไม่ได้")
            QMessageBox.warning(self, "Google Sheets", message)

        run_async(client.write_rows, done, failed, url, tab, data)
        return True
