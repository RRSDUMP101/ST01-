"""The POs and the stock movements of Express for the whole program (core/express_po.py, core/express_moves.py), read in the
background: when the program opens, every few minutes when Express saved something, and when somebody asks. Read only -
nothing is ever written to Express.

With several PCs only the main one reads Express: a joined PC gets what it read through the link (ui/pc_link.py)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import express_moves, express_po, purchasing
from .express_bot_dialog import DATA_FOLDER_KEY
from .state import AppState
from .widgets import run_quiet

EVERY_MINUTES = 5


def _read(folder: str, seen: tuple | None, seen_moves: tuple | None = None):
    """(the POs, the movements), each None when nothing changed since it was read."""
    if not express_po.has_orders(folder):
        raise ValueError("โฟลเดอร์นี้เปิดไม่ได้ หรือไม่มีไฟล์ใบสั่งซื้อ (POPR.DBF, POPRIT.DBF)")
    data = None if seen is not None and express_po.stamp(folder) == seen else express_po.read(folder)
    moves = None
    if express_moves.has_moves(folder) and (seen_moves is None or express_moves.stamp(folder) != seen_moves):
        try:
            moves = express_moves.read(folder, express_po.units(folder))
        except (OSError, ValueError):  # only the dashboard needs them: the POs are there all the same
            moves = None
    return data, moves


class OrdersFeed(QObject):
    changed = Signal()  # reading / read / could not be read

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.error = ""
        self.busy = False
        self._again = False
        self._timer = QTimer(self)
        self._timer.setInterval(EVERY_MINUTES * 60_000)
        self._timer.timeout.connect(self.refresh)
        self._role = state.role
        state.link_changed.connect(self._link_changed)

    @property
    def folder(self) -> str:
        return self.state.settings.get(DATA_FOLDER_KEY).strip()

    @property
    def ready(self) -> bool:
        """Where the POs come from is known: there is nothing to choose on this PC."""
        return self.state.role == "joined" or bool(self.folder)

    @property
    def can_read(self) -> bool:
        return self.state.role != "joined" and bool(self.folder) and not self.busy

    def _link_changed(self) -> None:
        if self.state.role != self._role:  # joined now, or no longer: what it had was from somewhere else
            self._role = self.state.role
            if self._role != "joined" and self._timer.isActive():
                self.state.po_data = self.state.move_data = None
                self.refresh(True)
        self.changed.emit()

    def set_folder(self, folder: str) -> None:
        self.state.settings.set(DATA_FOLDER_KEY, folder.strip())
        self.state.po_data = self.state.move_data = None
        self.state.orders_changed.emit()
        self.refresh(True)

    def start(self) -> None:
        self._timer.start()
        self.refresh()

    def stop(self) -> None:
        self._timer.stop()

    def refresh(self, force: bool = False) -> None:
        if self.state.role == "joined":  # it comes by itself when the main PC read Express again
            self.busy, self.error = False, ""
            self.changed.emit()
            return
        folder = self.folder
        if not folder:
            self.error = ""
            if self.state.po_data is not None or self.state.move_data is not None:
                self.state.po_data = self.state.move_data = None
                self.state.orders_changed.emit()
            self.changed.emit()
            return
        if self.busy:
            self._again = self._again or force
            return
        self.busy = True
        data = self.state.po_data
        same = data is not None and Path(data.folder) == Path(folder) and data.read_at.date() == date.today()
        self.changed.emit()
        moves = self.state.move_data if same and not force else None
        run_quiet(_read, lambda r: self._done(folder, *r), self._failed, folder, data.stamp if same and not force else None,
                  moves.stamp if moves is not None else None)

    def _done(self, folder: str, data, moves=None) -> None:
        self.busy, self.error = False, ""
        if self.state.role == "joined":
            return  # it joined while this was read: the one of the main PC counts
        if folder != self.folder:
            self.refresh(True)
            return
        if moves is not None:
            self.state.move_data = moves
        elif self.state.move_data is not None:
            self.state.move_data.read_at = datetime.now()
        if data is not None:
            self.state.po_data = data
            found = purchasing.link_requests(self.state.requests, data)
            for req in found:
                self.state.log("pr.po", "pr", req.no, None, {"po_no": req.po_no, "how": "อ้างอิงใน Express"})
            if found:
                self.state.save_library()
                self.state.notify("จับคู่ใบขอซื้อกับ PO ใน Express แล้ว: " + ", ".join(f"{r.no} = {r.po_no}" for r in found[:3]))
            self.state.orders_changed.emit()
        elif self.state.po_data is not None:
            self.state.po_data.read_at = datetime.now()  # looked again: still the same
            if moves is not None:
                self.state.orders_changed.emit()
        self.changed.emit()
        if self._again:
            self._again = False
            self.refresh(True)

    def _failed(self, text: str) -> None:
        self.busy, self._again, self.error = False, False, text
        self.changed.emit()

    def status(self) -> str:
        """One line about where the POs come from."""
        data = self.state.po_data
        if self.state.role == "joined":
            if data is None:
                return "ใบสั่งซื้อจาก Express มาจากเครื่องหลัก – เครื่องหลักยังไม่ได้ตั้งโฟลเดอร์ หรือยังอ่านไม่เสร็จ"
            return f"✓ {data.company} · เครื่องหลักอ่านจาก Express · ข้อมูลเปลี่ยนล่าสุด {data.read_at:%d/%m %H:%M} น."
        if self.busy and data is None:
            return "กำลังอ่านใบสั่งซื้อจาก Express…"
        if not self.folder:
            return "ยังไม่ได้ตั้งโฟลเดอร์ข้อมูล Express – ตอนนี้ติดตามได้เฉพาะใบขอซื้อที่ทำในโปรแกรม"
        if self.error:
            return f"⚠ อ่าน PO จาก Express ไม่ได้: {self.error}" + (f" · ใช้ข้อมูลเมื่อ {data.read_at:%H:%M} น." if data else "")
        if data is None:
            return "ยังไม่ได้อ่าน PO จาก Express"
        return f"✓ {data.company} · อ่านจาก Express เมื่อ {data.read_at:%H:%M} น. (อ่านอย่างเดียว ไม่แก้ข้อมูลใน Express)"
