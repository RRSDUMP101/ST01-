"""ตั้งค่า - one set of data on several PCs, DWG converter, cutting layer, plate thickness rule and material densities."""

from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QRadioButton,
                               QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import access, joining
from ...core.access import Perm
from ...core.dwg_io import DEFAULT_DENSITIES, THICKNESS_MODES, find_converter
from ...core.models import to_number
from ...core.users import UserStore
from ..saving import denied
from ..state import AppState
from ..widgets import Card, FlowLayout, PageHeader, button, selected_rows, table

ODA_URL = "https://www.opendesign.com/guestfiles/oda_file_converter"


SHARING = (
    ("alone", "ใช้เครื่องเดียว", "ข้อมูลอยู่ในเครื่องนี้เครื่องเดียว เหมือนที่ผ่านมา"),
    ("main", "เครื่องนี้เป็นเครื่องหลัก", "เก็บข้อมูลจริงไว้ที่เครื่องนี้ ต้องเปิดเครื่องและเปิดโปรแกรมไว้ตลอดเวลางาน"),
    ("joined", "ใช้ข้อมูลร่วมกับเครื่องหลัก", "ทำงานกับข้อมูลของเครื่องหลักผ่านเครือข่ายโรงงาน ถ้าติดต่อไม่ได้จะดูได้อย่างเดียว"),
)
PC_ROLES = ("store", "accounting", "purchasing", "planner", "production", "viewer", "admin")


class SharingCard(Card):
    """คอมหลายเครื่อง: what this PC is. Nothing is chosen until a person does; then the program works as with one PC.
    What changes the data in use is only asked for here - the window does it (MainWindow.change_data) and is made again."""

    join_wanted = Signal(str)  # address, "" = not known yet
    leave_wanted = Signal()
    take_over_wanted = Signal()

    def __init__(self, state: AppState, hub=None, parent=None):
        super().__init__("คอมหลายเครื่อง – ใช้ข้อมูลชุดเดียวกัน", parent)
        self.state, self.hub = state, hub
        self.not_yet = QLabel("ยังไม่ได้เลือก – ตอนนี้ทำงานแบบเครื่องเดียว · เลือกเครื่องที่เปิดทั้งวันและเปิดโฟลเดอร์ Express ได้ เป็นเครื่องหลัก 1 เครื่อง")
        self.not_yet.setObjectName("Hint")
        self.not_yet.setWordWrap(True)
        self.body.addWidget(self.not_yet)
        self.group = QButtonGroup(self)
        self.choices: dict[str, QRadioButton] = {}
        for role, text, tip in SHARING:
            row = QHBoxLayout()
            box = self.choices[role] = QRadioButton(text)
            box.setMinimumWidth(210)
            box.clicked.connect(lambda _on=False, r=role: self.choose(r))
            self.group.addButton(box)
            row.addWidget(box)
            hint = QLabel(tip)
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            row.addWidget(hint, 1)
            self.body.addLayout(row)
        self.main_part, self.joined_part = self._main_part(), self._joined_part()
        self.body.addWidget(self.main_part)
        self.body.addWidget(self.joined_part)
        for signal in (state.link_changed, state.mobile_changed, state.actor_changed):
            signal.connect(self.refresh)
        if hub is not None:
            hub.changed.connect(self.refresh)
        self._clock = QTimer(self)  # the code runs out
        self._clock.setInterval(5000)
        self._clock.timeout.connect(self._show_code)
        self.refresh()

    # ---- เครื่องหลัก ----
    def _main_part(self) -> QWidget:
        part = QWidget()
        lay = QVBoxLayout(part)
        lay.setContentsMargins(0, 4, 0, 0)
        self.where = QLabel()
        self.where.setWordWrap(True)
        lay.addWidget(self.where)
        row = QHBoxLayout()
        self.add_btn = button("+ เพิ่มคอม", "primary", "สร้างรหัสเชื่อมสำหรับคอม 1 เครื่อง")
        self.add_btn.clicked.connect(self.add_pc)
        row.addWidget(self.add_btn)
        row.addWidget(QLabel("คอมเครื่องนั้นทำอะไรได้:"))
        self.role = QComboBox()
        for key in PC_ROLES:
            self.role.addItem(access.ROLES[key][0], key)
        self.role.setToolTip("เมื่อเปิดการเข้าสู่ระบบ แต่ละคนทำได้ตามบทบาทของตัวเอง และไม่เกินที่ให้คอมเครื่องนั้น\n"
                             "คอมที่เชื่อมตรวจสิทธิ์เข้มกว่าเครื่องหลัก: คอมที่ต้องเปิดหรือแก้งานผลิต ให้เลือก วางแผนผลิต (สโตร์เปิดงานจากคอมที่เชื่อมไม่ได้)")
        row.addWidget(self.role)
        row.addStretch(1)
        lay.addLayout(row)
        self.code = QLabel()
        self.code.setWordWrap(True)
        lay.addWidget(self.code)
        self.pcs = table(["คอม", "ทำอะไรได้", "ใช้ล่าสุด", "สถานะ"], [200, 170, 150, 120])
        self.pcs.setSelectionMode(QAbstractItemView.SingleSelection)
        self.pcs.setFixedHeight(130)
        self.pcs.itemSelectionChanged.connect(self._picked)
        lay.addWidget(self.pcs)
        row = QHBoxLayout()
        self.role_btn = button("ให้สิทธิ์ตามที่เลือกด้านบน", tooltip="เปลี่ยนว่าคอมที่เลือกทำอะไรได้")
        self.role_btn.clicked.connect(self.change_role)
        self.stop_btn = button("หยุดใช้", tooltip="คอมที่เลือกจะดูได้อย่างเดียว จนกว่าจะให้ใช้ต่อ")
        self.stop_btn.clicked.connect(self.stop_pc)
        self.remove_btn = button("ลบ…", tooltip="คอมที่เลือกต้องเชื่อมใหม่ด้วยรหัสใหม่")
        self.remove_btn.clicked.connect(self.remove_pc)
        for b in (self.role_btn, self.stop_btn, self.remove_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.no_users = QLabel("แนะนำ: ตั้งชื่อผู้ใช้ก่อน (เมนู ผู้ใช้ › ผู้ใช้และสิทธิ์) จะได้รู้ว่าใครทำอะไร – ถ้าไม่ตั้ง บันทึกจะมีแต่ชื่อคอม")
        self.no_users.setObjectName("Hint")
        self.no_users.setWordWrap(True)
        lay.addWidget(self.no_users)
        return part

    @property
    def service(self):
        return self.hub.service if self.hub is not None else None

    def _allowed(self, perm: Perm) -> bool:
        if self.state.can(perm):
            return True
        QMessageBox.warning(self, "ไม่มีสิทธิ์", denied(self.state, perm))
        return False

    def add_pc(self) -> None:
        if self._allowed(Perm.DEVICE_ADMIN):
            if not self.hub.running and not self.hub.start():
                QMessageBox.warning(self, "เพิ่มคอม", f"เปิดการเชื่อมต่อไม่ได้: {self.hub.error}")
                return
            self.service.new_pc_invite(self.role.currentData())
            self._show_code()

    def _show_code(self) -> None:
        invite = self.service.pc_invite if self.service is not None and self.state.role == "main" and self.service.pc_code() else None
        self.code.setVisible(invite is not None)
        self._clock.start() if invite is not None else self._clock.stop()
        if invite is not None:
            code = invite["code"]
            self.code.setText(f"รหัสเชื่อม <span style='font-size:20pt; font-weight:700; letter-spacing:2px'>{code[:4]} {code[4:]}</span>"
                              f"<br>ใช้ได้ 1 เครื่อง ถึง {invite['expires']:%H:%M} น. · ที่คอมอีกเครื่อง: ตั้งค่า › คอมหลายเครื่อง › "
                              f"ใช้ข้อมูลร่วมกับเครื่องหลัก · ที่อยู่ <b>{html.escape(self._address())}</b>")

    def _address(self) -> str:
        found, port = self.hub.addresses(), self.hub.server.port if self.hub.server is not None else 8443
        return " / ".join(a if port == 8443 else f"{a}:{port}" for a in found[:3]) or "ยังไม่ได้ต่อเครือข่าย"

    def _device(self):
        rows = selected_rows(self.pcs)
        pcs = self.service.pcs() if self.service is not None else []
        return pcs[rows[0]] if rows and rows[0] < len(pcs) else None

    def _picked(self) -> None:
        d = self._device()
        for b in (self.role_btn, self.stop_btn, self.remove_btn):
            b.setEnabled(d is not None)
        self.stop_btn.setText("ให้ใช้ต่อ" if d is not None and d.revoked else "หยุดใช้")

    def change_role(self) -> None:
        d = self._device()
        if d is not None and self._allowed(Perm.DEVICE_ADMIN):
            self.service.set_device(d.id, pc_role=self.role.currentData())
            self.refresh()

    def stop_pc(self) -> None:
        d = self._device()
        if d is not None and self._allowed(Perm.DEVICE_ADMIN):
            self.service.set_device(d.id, revoked=not d.revoked)
            self.refresh()

    def remove_pc(self) -> None:
        d = self._device()
        if d is None or not self._allowed(Perm.DEVICE_ADMIN):
            return
        if QMessageBox.question(self, "ลบคอม", f"ลบ {d.name}?\n\nเครื่องนั้นจะดูได้อย่างเดียว จนกว่าจะเชื่อมใหม่ด้วยรหัสใหม่") == QMessageBox.Yes:
            self.service.remove_device(d.id)
            self.refresh()

    # ---- ใช้ข้อมูลร่วมกับเครื่องหลัก ----
    def _joined_part(self) -> QWidget:
        part = QWidget()
        lay = QVBoxLayout(part)
        lay.setContentsMargins(0, 4, 0, 0)
        self.how = QLabel()
        self.how.setWordWrap(True)
        lay.addWidget(self.how)
        flow = FlowLayout(h_spacing=8)
        self.try_btn = button("ลองเชื่อมตอนนี้", tooltip="ปกติโปรแกรมลองใหม่เองทุก 15 วินาที")
        self.try_btn.clicked.connect(lambda: self.state.link.try_now() if self.state.link is not None else None)
        self.where_btn = button("เปลี่ยนที่อยู่…", tooltip="ใช้เมื่อเครื่องหลักเปลี่ยนที่อยู่หรือพอร์ต – ไม่ต้องใช้รหัสใหม่")
        self.where_btn.clicked.connect(self.change_address)
        self.again_btn = button("เชื่อมใหม่…", tooltip="ใช้เมื่อเครื่องหลักเปลี่ยนไป หรือยกเลิกการเชื่อมของเครื่องนี้ (ต้องมีรหัสใหม่)")
        self.again_btn.clicked.connect(lambda: self.join_wanted.emit(""))
        self.bring_btn = button("นำข้อมูลเดิมไปไว้ที่เครื่องหลัก…", tooltip="รูปคลี่ แบบกระบะ คู่รหัส ตำแหน่งเก็บ เฉพาะที่เครื่องหลักยังไม่มี")
        self.bring_btn.clicked.connect(self.bring)
        self.list_btn = button("รายการเดิมเป็น Excel…", tooltip="เอกสาร งาน และยอดสต็อกที่เครื่องนี้มีก่อนใช้ร่วมกัน")
        self.list_btn.clicked.connect(self.save_list)
        self.over_btn = button("เครื่องหลักเสีย – ใช้เครื่องนี้แทน…", tooltip="ให้สำเนาข้อมูลในเครื่องนี้เป็นข้อมูลหลัก ใช้เมื่อเครื่องหลักใช้ไม่ได้อีกแล้วเท่านั้น")
        self.over_btn.clicked.connect(self.take_over)
        self.leave_btn = button("เลิกใช้ร่วมกัน…", tooltip="กลับไปใช้ข้อมูลเดิมของเครื่องนี้")
        self.leave_btn.clicked.connect(self.leave)
        for b in (self.try_btn, self.where_btn, self.again_btn, self.bring_btn, self.list_btn, self.over_btn, self.leave_btn):
            flow.addWidget(b)
        lay.addLayout(flow)
        return part

    def _may_leave(self) -> bool:
        """With the main PC there: who may change settings. Without it nobody can be asked, and the PC must go on."""
        link = self.state.link
        if link is None or not link.online or access.can(self.state.actor, Perm.SETTINGS_ADMIN):
            return True
        QMessageBox.warning(self, "ไม่มีสิทธิ์", denied(self.state, Perm.SETTINGS_ADMIN))
        return False

    def change_address(self) -> None:
        from ..join_dialog import AddressDialog

        link = self.state.link
        if link is None:
            return
        dlg = AddressDialog(link.info, self)
        if dlg.exec() == QDialog.Accepted:
            link.use_address(dlg.address, dlg.port)

    def _still_open(self, there: str) -> str:
        """The request whose answer was lost: it must not go without a word."""
        text = self.state.link.open_request() if self.state.link is not None else ""
        return f"\n\n⚠ มีรายการที่ยังไม่รู้ว่าบันทึกแล้วหรือยัง – {there}\n{text}" if text else ""

    def leave(self) -> None:
        if self._may_leave() and QMessageBox.question(
                self, "เลิกใช้ร่วมกัน", "เลิกใช้ข้อมูลร่วมกับเครื่องหลัก?\n\nเครื่องนี้จะกลับไปใช้ข้อมูลเดิมที่มีก่อนใช้ร่วมกัน "
                "ข้อมูลที่ทำระหว่างใช้ร่วมกันอยู่ที่เครื่องหลัก"
                + self._still_open("ต้องไปตรวจที่เครื่องหลักว่ามีแล้วหรือยัง ก่อนทำใหม่"), QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.leave_wanted.emit()

    def take_over(self) -> None:
        link = self.state.link
        if link is not None and link.mode == "online":
            QMessageBox.information(self, "เครื่องหลักเสีย", "ตอนนี้ยังติดต่อเครื่องหลักได้ – ใช้ปุ่มนี้เฉพาะเมื่อเครื่องหลักใช้ไม่ได้อีกแล้ว")
            return
        if link is not None and link.mode in ("not_main", "version", "certificate"):
            QMessageBox.information(self, "เครื่องหลักเสีย", f"เครื่องหลักยังเปิดอยู่ ไม่ได้เสีย\n{link.why_not}")
            return
        box = QMessageBox(QMessageBox.Warning, "ให้เครื่องนี้เป็นเครื่องหลักแทน",
                          f"สำเนาข้อมูลในเครื่องนี้ ({self._fresh()}) จะเป็นข้อมูลหลักของทุกเครื่อง\n\n"
                          "• งานที่บันทึกที่เครื่องหลักหลังเวลานั้นจะไม่อยู่ในข้อมูลนี้\n"
                          "• คอมเครื่องอื่นและมือถือต้องเชื่อมใหม่\n"
                          + self._old_users() +
                          "• อย่าเปิดเครื่องหลักเดิมใช้กับข้อมูลชุดนี้อีก"
                          + self._still_open("ไม่อยู่ในสำเนาของเครื่องนี้ ต้องทำใหม่หลังเปลี่ยน"), QMessageBox.Yes | QMessageBox.No, self)
        box.button(QMessageBox.Yes).setText("ใช้เครื่องนี้แทน")
        box.button(QMessageBox.No).setText("ยกเลิก")
        box.setDefaultButton(QMessageBox.No)
        sure = QCheckBox("เครื่องหลักเดิมเสีย และจะไม่ใช้อีก")
        box.setCheckBox(sure)
        box.button(QMessageBox.Yes).setEnabled(False)
        sure.toggled.connect(box.button(QMessageBox.Yes).setEnabled)
        if box.exec() == QMessageBox.Yes and sure.isChecked():
            self.take_over_wanted.emit()

    def _old_users(self) -> str:
        """Who can sign in afterwards: the users this PC had before it was joined count again."""
        try:
            old = UserStore.load(self.state.base_dir() / "users.json")
        except (OSError, ValueError, TypeError, AttributeError):
            return "• รายชื่อผู้ใช้เดิมของเครื่องนี้อ่านไม่ได้ หลังเปลี่ยนจะดูได้อย่างเดียวจนกว่าจะแก้ไฟล์ users.json\n"
        if not old.active:
            return "• ผู้ใช้และ PIN ต้องตั้งใหม่ ถ้าเคยตั้งไว้ที่เครื่องหลักเดิม\n"
        names = [u.name for u in old.users if not u.disabled]
        return ("• หลังเปลี่ยน ต้องเข้าสู่ระบบด้วยชื่อและ PIN เดิมของเครื่องนี้ "
                f"({', '.join(names[:6])}{' …' if len(names) > 6 else ''}) ไม่ใช่ของเครื่องหลักเดิม\n"
                "  ถ้าจำ PIN ไม่ได้ ต้องใช้รหัสกู้คืนของเครื่องนี้ ไม่อย่างนั้นจะดูได้อย่างเดียว\n")

    def _fresh(self) -> str:
        from ..pc_link import clock

        link = self.state.link
        return f"ถึง {clock(link.fresh)} น." if link is not None else "ล่าสุดที่มี"

    def bring(self) -> None:
        link = self.state.link
        if link is None or not self._allowed(Perm.PLAN):
            return
        old = joining.old_library(self.state.base_dir())
        found = {k: len(v) for k, v in joining.missing(old, self.state).items() if v}
        if not found:
            QMessageBox.information(self, "นำข้อมูลเดิมไปไว้ที่เครื่องหลัก", "เครื่องหลักมีรูปคลี่ แบบกระบะ คู่รหัส และตำแหน่งเก็บของเครื่องนี้ครบแล้ว")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("นำข้อมูลเดิมไปไว้ที่เครื่องหลัก")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("เลือกข้อมูลเดิมของเครื่องนี้ที่เครื่องหลักยังไม่มี"))
        boxes = {}
        for k, n in found.items():
            boxes[k] = QCheckBox(f"{joining.BRING[k]} {n:,} รายการ")
            boxes[k].setChecked(True)
            lay.addWidget(boxes[k])
        ok = button("นำไปไว้ที่เครื่องหลัก", "primary")
        ok.clicked.connect(dlg.accept)
        lay.addWidget(ok)
        if dlg.exec() == QDialog.Accepted:
            link.info.bring = [k for k, b in boxes.items() if b.isChecked()]
            link.bring_over()

    def save_list(self) -> None:
        from ..join_dialog import save_old_list

        old = joining.old_library(self.state.base_dir())
        path, _ = QFileDialog.getSaveFileName(self, "บันทึกรายการเดิมของเครื่องนี้", f"ข้อมูลเดิม {datetime.now():%Y-%m-%d}.xlsx", "Excel (*.xlsx)")
        if path and save_old_list(self, old, path):
            self.state.notify(f"บันทึกรายการเดิมแล้ว: {path}")

    # ---- the choice ----
    @property
    def chosen(self) -> str:
        """What a person chose ('' = nothing yet)."""
        return self.state.role if self.state.role != "alone" or (self.state.base_dir() / "sharing.json").is_file() else ""

    def choose(self, role: str) -> None:
        now = self.state.role
        try:
            if role == now:
                if not self.chosen:
                    self.state._write_role()  # asked and answered: one PC
            elif now == "joined":
                if role == "alone":
                    self.leave()
                else:
                    QMessageBox.information(self, "เครื่องหลัก", "เครื่องนี้ใช้ข้อมูลร่วมกับเครื่องหลักอยู่\n\n"
                                            "• ถ้าเครื่องหลักเสีย กด “เครื่องหลักเสีย – ใช้เครื่องนี้แทน”\n"
                                            "• ถ้าจะใช้ข้อมูลเดิมของเครื่องนี้เป็นข้อมูลหลัก กด “เลิกใช้ร่วมกัน” ก่อน")
            elif not self._allowed(Perm.SETTINGS_ADMIN):
                pass
            elif role == "joined":
                if self._others_go_without():
                    self.join_wanted.emit("")
            elif role == "main":
                self.state.start_sharing()
                self.state.log("sharing.main", "program", "", None, {"role": "main"})
            elif self._others_go_without():
                self.state.stop_sharing()
                self.state.log("sharing.alone", "program", "", None, {"role": "alone"})
        finally:
            self.refresh()

    def _others_go_without(self) -> bool:
        """This PC stops being the main one: the other PCs can only look then."""
        n = len([d for d in self.service.pcs() if not d.revoked]) if self.service is not None and self.state.role == "main" else 0
        return not n or QMessageBox.question(
            self, "คอมหลายเครื่อง", f"มีคอม {n} เครื่องใช้ข้อมูลของเครื่องนี้อยู่ – เครื่องเหล่านั้นจะดูได้อย่างเดียว\nทำต่อหรือไม่?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def refresh(self) -> None:
        role = self.state.role
        self.group.setExclusive(False)
        for key, box in self.choices.items():
            box.setChecked(key == self.chosen)
        self.group.setExclusive(True)
        self.not_yet.setVisible(not self.chosen)
        self.main_part.setVisible(role == "main")
        self.joined_part.setVisible(role == "joined")
        self._show_code()
        if role == "main" and self.service is not None:
            self._show_main()
        elif role == "joined":
            self._show_joined()

    def _show_main(self) -> None:
        if self.hub.running:
            self.where.setText(f"● พร้อมให้คอมเครื่องอื่นใช้ · ที่อยู่ <b>{html.escape(self._address())}</b>")
        else:
            self.where.setText("<span style='color:#B42318'>ยังไม่ได้เปิดการเชื่อมต่อ – คอมเครื่องอื่นใช้ไม่ได้</span>"
                               + (f" · {html.escape(self.hub.error)}" if self.hub.error else ""))
        at = self._device()
        pcs = self.service.pcs()
        self.pcs.blockSignals(True)
        self.pcs.setRowCount(len(pcs))
        for r, d in enumerate(pcs):
            seen = d.last_seen[:16].replace("T", " ")
            for c, text in enumerate((d.name, access.ROLES.get(d.pc_role, (d.pc_role,))[0], seen, "หยุดใช้" if d.revoked else "ใช้ได้")):
                self.pcs.setItem(r, c, QTableWidgetItem(text))
        self.pcs.clearSelection()
        for r, d in enumerate(pcs):
            if at is not None and d.id == at.id:
                self.pcs.selectRow(r)
        self.pcs.blockSignals(False)
        self.pcs.setVisible(bool(pcs))
        for b in (self.role_btn, self.stop_btn, self.remove_btn):
            b.setVisible(bool(pcs))
        self._picked()
        self.no_users.setVisible(not self.state.signin_on)

    def _show_joined(self) -> None:
        link = self.state.link
        if link is None:
            self.how.setText("<span style='color:#B42318'>ไม่พบข้อมูลการเชื่อมกับเครื่องหลักในเครื่องนี้ – กด เชื่อมใหม่</span>")
        else:
            info = link.info
            text = html.escape(link.status) if link.online else f"<span style='color:#B42318'>{html.escape(link.status)}</span>"
            self.how.setText(f"{text}<br>เครื่องหลัก <b>{html.escape(info.host or '–')}</b> · ที่อยู่ {html.escape(info.addresses[0])}"
                             f" · เครื่องนี้ชื่อ {html.escape(info.name)}"
                             + ("<br>ข้อมูลเดิมที่เลือกไว้จะไปที่เครื่องหลักเมื่อผู้ที่มีสิทธิ์วางแผนใช้งานเครื่องนี้" if info.bring else ""))
        self.try_btn.setVisible(link is not None and not link.online)
        self.over_btn.setVisible(link is None or link.mode not in ("online", "not_main", "version", "certificate"))
        self.where_btn.setVisible(link is not None and link.mode in ("offline", "connecting", "other"))
        self.again_btn.setVisible(link is None or link.mode != "online")
        self.bring_btn.setVisible(link is not None and link.online)


class SettingsPage(QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        s = state.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()  # the cards are taller than a small screen
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("Content")
        scroll.setWidget(body)
        outer.addWidget(scroll)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(14)
        lay.addWidget(PageHeader("ตั้งค่า", "การอ่านแบบ DWG และค่าที่ใช้คำนวณน้ำหนักชิ้นงานจากรูปคลี่"))

        conv = Card("โปรแกรมแปลง DWG → DXF")
        text = QLabel("ไฟล์ DWG เป็นรูปแบบปิด จึงต้องใช้ <b>ODA File Converter</b> (ฟรี มีทั้ง Windows และ macOS) "
                      "แปลงเป็น DXF ก่อนอ่าน · ถ้าไม่ติดตั้ง ให้ใช้ ZWCAD สั่ง <i>Save As → DXF</i> แทน "
                      "· ใช้ LibreDWG <i>dwg2dxf</i> ได้เช่นกัน")
        text.setWordWrap(True)
        conv.body.addWidget(text)
        row = QHBoxLayout()
        self.conv_path = QLineEdit(s.get("dwg/converter_path"))
        self.conv_path.setPlaceholderText("ว่างไว้ = ค้นหาอัตโนมัติในตำแหน่งติดตั้งมาตรฐาน")
        self.conv_path.editingFinished.connect(self._save_conv)
        row.addWidget(self.conv_path, 1)
        b = button("เลือก…", tooltip="เลือกไฟล์ ODAFileConverter หรือ dwg2dxf ที่ติดตั้งไว้")
        b.clicked.connect(self._browse)
        row.addWidget(b)
        b = button("ค้นหาอัตโนมัติ", tooltip="หาโปรแกรมแปลง DWG ในตำแหน่งติดตั้งมาตรฐาน")
        b.clicked.connect(self._auto)
        row.addWidget(b)
        b = button("ดาวน์โหลด ODA File Converter", tooltip="เปิดหน้าดาวน์โหลด (ฟรี) ในเบราว์เซอร์")
        b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(ODA_URL)))
        row.addWidget(b)
        conv.body.addLayout(row)
        self.conv_status = QLabel()
        conv.body.addWidget(self.conv_status)
        lay.addWidget(conv)

        cut = Card("การอ่านรูปคลี่ชิ้นงาน")
        form = QFormLayout()
        self.cut_layer = QLineEdit(s.get("dwg/cut_layer"))
        self.cut_layer.setPlaceholderText("ว่างไว้ = อัตโนมัติ (ข้ามเลเยอร์ DIM, TEXT, FRAME, TITLE, CENTER …)")
        self.cut_layer.editingFinished.connect(lambda: s.set("dwg/cut_layer", self.cut_layer.text().strip()))
        form.addRow("เลเยอร์เส้นตัด (Layer)", self.cut_layer)
        self.thk_mode = QComboBox()
        for key, label in THICKNESS_MODES.items():
            self.thk_mode.addItem(label, key)
        self.thk_mode.setCurrentIndex(max(0, self.thk_mode.findData(s.thickness_mode)))
        self.thk_mode.currentIndexChanged.connect(
            lambda _i: setattr(self.state.settings, "thickness_mode", self.thk_mode.currentData()))
        form.addRow("การกำหนดความหนา", self.thk_mode)
        self.thk_default = QDoubleSpinBox()
        self.thk_default.setRange(0, 100)
        self.thk_default.setDecimals(2)
        self.thk_default.setSingleStep(0.1)
        self.thk_default.setSuffix(" mm")
        self.thk_default.setSpecialValueText("ไม่กำหนด")
        self.thk_default.setValue(s.default_thickness)
        self.thk_default.setMaximumWidth(160)
        self.thk_default.valueChanged.connect(lambda v: setattr(self.state.settings, "default_thickness", v))
        form.addRow("ความหนาเริ่มต้น / ที่กำหนด", self.thk_default)
        fix_row = QHBoxLayout()
        self.auto_fix = QCheckBox("แก้เส้นตัดอัตโนมัติตอนนำเข้า")
        self.auto_fix.setToolTip("ต่อมุมที่ต่อไม่สนิท ตัดเส้นเกินมุม ลบเส้นซ้ำ/เส้นเกิน แยกเส้นพับ (ไม่ตัด) "
                                 "และลบตัวเลข/ตัวอักษรที่เป็นเส้นในชิ้นงาน – ทุกจุดแสดงในแท็บ ตรวจแบบก่อนตัด")
        self.auto_fix.setChecked(s.auto_fix)
        self.auto_fix.toggled.connect(lambda on: setattr(self.state.settings, "auto_fix", on))
        fix_row.addWidget(self.auto_fix)
        fix_row.addWidget(QLabel("ต่อปลายเส้นที่ห่างไม่เกิน"))
        self.gap_tol = QDoubleSpinBox()
        self.gap_tol.setRange(0.05, 5.0)
        self.gap_tol.setDecimals(2)
        self.gap_tol.setSingleStep(0.1)
        self.gap_tol.setSuffix(" mm")
        self.gap_tol.setValue(s.gap_tol)
        self.gap_tol.setMaximumWidth(120)
        self.gap_tol.valueChanged.connect(lambda v: setattr(self.state.settings, "gap_tol", v))
        fix_row.addWidget(self.gap_tol)
        fix_row.addStretch(1)
        form.addRow("ตรวจแบบก่อนตัด", fix_row)
        cut.body.addLayout(form)
        hint = QLabel("แนะนำให้ฝ่ายเขียนแบบวาดรูปคลี่บนเลเยอร์เดียวกันเสมอ เช่น <b>CUT</b> และใช้ Title Block ที่มี "
                      "Attribute: DWG_NO, TITLE, MATERIAL, THK, QTY, REV · ถ้าแบบเดียวมีหลายชิ้น ให้เขียนป้ายไว้ใน"
                      "หรือติดกับรูปคลี่แต่ละชิ้น เช่น <b>RRS-T-001</b> / <b>เฟรมบน</b> / <b>t3</b> (หรือ Thickness=3.00, "
                      "หนา 3 มิล) หรือใช้บล็อก Attribute PART_NO, NAME, THK – โปรแกรมจะอ่านรหัส ชื่อ "
                      "และความหนาแยกรายชิ้น")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        cut.body.addWidget(hint)
        lay.addWidget(cut)

        dens = Card("ความหนาแน่นวัสดุ (kg/dm³) สำหรับคำนวณน้ำหนัก = พื้นที่สุทธิ × ความหนา × ความหนาแน่น")
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["วัสดุ (ขึ้นต้นด้วย)", "kg/dm³"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(220)
        self.table.itemChanged.connect(self._save_densities)
        dens.body.addWidget(self.table)
        row = QHBoxLayout()
        for text, slot, tip in (("+ เพิ่มวัสดุ", self._add_density, "เพิ่มวัสดุ แล้วพิมพ์ชื่อ (ขึ้นต้นด้วย) และ kg/dm³"),
                                ("ลบที่เลือก", self._remove_density, "ลบวัสดุที่เลือก"),
                                ("คืนค่าเริ่มต้น", self._reset_densities, "กลับไปใช้ค่าความหนาแน่นมาตรฐานทุกวัสดุ")):
            b = button(text, tooltip=tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        dens.body.addLayout(row)
        lay.addWidget(dens, 1)

        self._lay = lay
        self._load_densities(s.densities)
        state.settings_changed.connect(self._shared_now)
        self._update_status()

    def add_first(self, card: Card) -> None:
        """A card of the window above the others (อัปเดตโปรแกรม)."""
        self._lay.insertWidget(1, card)

    def add_after_first(self, card: Card) -> None:
        self._lay.insertWidget(2, card)

    def _shared_now(self) -> None:
        """The densities or the default thickness were changed on another PC."""
        s = self.state.settings
        self.thk_default.blockSignals(True)
        self.thk_default.setValue(s.default_thickness)
        self.thk_default.blockSignals(False)
        if self._densities_shown() != s.densities:
            self._load_densities(s.densities)

    # ---- converter --------------------------------------------------------
    def _save_conv(self) -> None:
        self.state.settings.set("dwg/converter_path", self.conv_path.text().strip())
        self._update_status()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "เลือก ODAFileConverter หรือ dwg2dxf")
        if path:
            self.conv_path.setText(path)
            self._save_conv()

    def _auto(self) -> None:
        conv = find_converter("")
        self.conv_path.setText(conv.exe if conv else "")
        self._save_conv()

    def _update_status(self) -> None:
        conv = self.state.settings.converter()
        if conv:
            self.conv_status.setText(f"✔ พร้อมใช้: {conv.label}")
            self.conv_status.setStyleSheet("color:#2E9D5B;")
        else:
            self.conv_status.setText("✖ ยังไม่พบโปรแกรมแปลง – นำเข้าได้เฉพาะไฟล์ DXF")
            self.conv_status.setStyleSheet("color:#D64545;")

    # ---- densities --------------------------------------------------------
    def _load_densities(self, densities: dict[str, float]) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for name, value in densities.items():
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(name))
            self.table.setItem(r, 1, QTableWidgetItem(f"{value:g}"))
        self.table.blockSignals(False)

    def _save_densities(self, *args) -> None:
        self.state.settings.densities = self._densities_shown()

    def _densities_shown(self) -> dict[str, float]:
        out = {}
        for r in range(self.table.rowCount()):
            name, value = self.table.item(r, 0), self.table.item(r, 1)
            if name and name.text().strip() and value:
                number = to_number(value.text())
                if number:
                    out[name.text().strip().upper()] = float(number)
        return out

    def _add_density(self) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem("NEW"))
        self.table.setItem(r, 1, QTableWidgetItem("7.85"))

    def _remove_density(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)
        self._save_densities()

    def _reset_densities(self) -> None:
        self._load_densities(dict(DEFAULT_DENSITIES))
        self._save_densities()
