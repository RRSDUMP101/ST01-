"""The line on top of the pages: ของที่งานขาด · ต่ำกว่า Min · PO เลยกำหนด - there when the program opens, until it is dealt with or put
away for today. It comes back when a document takes an item below its Min."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

from .widgets import button

HIDDEN_KEY = "alerts/hidden_on"


class AlertBar(QFrame):
    open = Signal(str)  # a section of งานวันนี้: "low" / "po"

    def __init__(self, state, service, parent=None):
        super().__init__(parent)
        self.state, self.service = state, service
        self.fresh: list[str] = []  # codes that went below their Min just now
        self.setObjectName("AlertBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 6, 10, 6)
        self.label = QLabel()
        self.label.setObjectName("AlertText")
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self.low = button("ดูของที่ขาด")
        self.low.clicked.connect(lambda: self.open.emit("low"))
        self.late = button("ดู PO ที่เลยกำหนด")
        self.late.clicked.connect(lambda: self.open.emit("po"))
        self.away = button("ไม่ต้องเตือนวันนี้", "flat")
        self.away.clicked.connect(self.put_away)
        for b in (self.low, self.late, self.away):
            lay.addWidget(b)
        state.went_low.connect(self.went_low)
        self.hide()

    def went_low(self, codes: list[str]) -> None:
        self.fresh = [c for c in codes if c not in self.fresh] + self.fresh
        del self.fresh[6:]

    def put_away(self) -> None:
        self.fresh = []
        self.state.settings.set(HIDDEN_KEY, date.today().isoformat())
        self.refresh()

    def refresh(self) -> None:
        a = self.service.alerts()
        find = self.service._find()
        self.fresh = [c for c in self.fresh if (i := find(c)) is not None and i.min_qty and i.on_hand < i.min_qty]
        hidden = self.state.settings.get(HIDDEN_KEY) == date.today().isoformat()
        text = a["text"]
        if self.fresh:
            text = "เพิ่งต่ำกว่า Min: " + ", ".join(self.fresh[:3]) + (f" และอีก {len(self.fresh) - 3}" if len(self.fresh) > 3 else "") \
                + (f" · {text}" if text else "")
        self.label.setText(f"⚠  {text}")
        self.low.setVisible(bool(a["short"] or a["low"] or self.fresh))
        self.late.setVisible(bool(a["late"]))
        self.setVisible(bool(text) and (bool(self.fresh) or not hidden))
