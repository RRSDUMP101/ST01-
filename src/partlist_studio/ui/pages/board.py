"""แดชบอร์ดสโตร์ (core/store_board.py): the numbers of the store, what lies still, what goes in and out, what is used often - and
behind every number the list of its items. No prices and no value of the stock."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from ...core.store_board import BOARD_HEADERS, LISTS, STILL_TITLES, board_row, board_title, export_board, last_months, month_name
from ..charts import BarList, MonthColumns
from ..state import AppState
from ..widgets import Card, FlowLayout, PageHeader, button, empty_hint, fill, selected_rows, table

WIDTHS = {"stock": [170, 330, 90, 70, 170, 130], "minus": [170, 330, 90, 70, 170, 130], "used": [170, 330, 90, 70, 170, 140, 130],
          "month": [170, 330, 90, 70, 170, 90]}
WIDTHS["still"] = WIDTHS["stock"]
HINTS = {
    "stock": "ทุกรายการที่มียอดมากกว่า 0",
    "still": "มีของอยู่แต่ไม่มีการรับ เบิก หรือขาย – ดูว่ายังใช้อยู่ไหม หรือวางผิดช่อง เรียงจากค้างนานที่สุด",
    "minus": "ยอดที่ต่ำกว่า 0 แปลว่ามีใบเบิกหรือใบขายที่ยังไม่มีใบรับคู่กัน – นับของจริงแล้วปรับยอด",
    "used": "เรียงจากของที่ถูกเบิกหรือขายบ่อยที่สุดใน 12 เดือน (นับจากยอดที่ลดในแต่ละเดือน) – วางไว้ใกล้มือ และตั้ง Min ให้พอ",
    "month": "ยอดของเดือนคือ รับ ลบ เบิก ของแต่ละรายการ – รายการที่รับและเบิกเท่ากันในเดือนเดียวจะไม่ขึ้น",
}
NOTHING = {  # why a list is empty, and what fills it
    "used": "ยังไม่มีการเบิกให้นับ – ตั้งโฟลเดอร์ข้อมูล Express หรือบันทึกใบเบิกในโปรแกรม แล้วรายการนี้จะขึ้นเอง",
    "still": "ยังไม่มีรายการที่รู้ว่าไม่เคลื่อนไหว – ตั้งโฟลเดอร์ข้อมูล Express เพื่อเห็นวันที่เคลื่อนไหวย้อนหลัง",
    "month": "เดือนนี้ไม่มีรายการที่ยอดเปลี่ยน",
    "minus": "ไม่มียอดติดลบ",
    "stock": "ยังไม่มีสต็อก – นำเข้าไฟล์สต็อกที่หน้า สโตร์ / พร้อมประกอบ",
}
NEVER = "ไม่เคยมีใบรับเข้าเลย เช่น สินค้าสำเร็จรูปที่ผลิตแล้วขาย – การนับไม่ช่วยให้ยอดถูก ต้องทำใบรับเข้าก่อนขาย"


class BoardPage(QWidget):
    def __init__(self, state: AppState, actions, hub, feed, pages: dict, parent=None):
        super().__init__(parent)
        self.state, self.actions, self.hub, self.feed, self.pages = state, actions, hub, feed, pages
        self.rows: list[dict] = []
        self.data: dict = {}
        self._stale = True
        self._asked = False  # somebody chose a list: it stays, also when it is empty
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(12)
        header = PageHeader("แดชบอร์ดสโตร์", "ภาพรวมของในสโตร์ – แตะตัวเลขหรือแท่งกราฟ เพื่อดูรายการที่อยู่เบื้องหลังด้านล่าง")
        self.cards_btn = header.add_action(button("▦  ดูสต็อกเป็นการ์ด ›", "primary", "ทุกรายการพร้อมรูปชิ้นงาน ยอดใช้ได้ ช่องเก็บ และปุ่มเบิก / รับ / นับ"))
        self.cards_btn.clicked.connect(lambda: self.open_cards())
        again = header.add_action(button("อ่านใหม่", tooltip="อ่านข้อมูลจาก Express อีกครั้งเดี๋ยวนี้ (ปกติโปรแกรมอ่านเองทุก 5 นาที)"))
        again.clicked.connect(lambda: self.feed.refresh(True))
        self.folder_btn = header.add_action(button("ตั้งโฟลเดอร์ข้อมูล Express…", tooltip="โฟลเดอร์ข้อมูลบริษัทใน Express (มี ISINFO.DBF)"))
        self.folder_btn.clicked.connect(lambda: self.pages["stock"].orders.pick_folder())
        lay.addWidget(header)
        self.source = QLabel()
        self.source.setObjectName("Hint")
        self.source.setWordWrap(True)
        lay.addWidget(self.source)
        box = QWidget()
        flow = FlowLayout(box, 10, 10)
        self.tiles: dict[str, QPushButton] = {}
        for key in ("stock", "still", "minus", "low", "count", "po"):
            b = QPushButton()
            b.setObjectName("TodayTile")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self.open_tile(k))
            self.tiles[key] = b
            flow.addWidget(b)
        lay.addWidget(box)
        # the two charts beside each other; one above the other in a narrow window
        self.charts = QBoxLayout(QBoxLayout.LeftToRight)
        self.charts.setSpacing(12)
        still = Card("ของที่มีอยู่ เคลื่อนไหวครั้งสุดท้ายเมื่อไร (จำนวนรายการ)")
        self.still_chart = BarList()
        self.still_chart.setAccessibleName("ของที่มีอยู่ แยกตามวันที่เคลื่อนไหวครั้งสุดท้าย")
        self.still_chart.picked.connect(lambda k: self.show_list("still", k))
        still.body.addWidget(self.still_chart)
        self.no_dates = QLabel("ยังไม่มีวันที่เคลื่อนไหว – ตั้งโฟลเดอร์ข้อมูล Express หรือบันทึกใบเบิก / ใบรับในโปรแกรม แล้วกราฟนี้จะขึ้นเอง")
        self.no_dates.setObjectName("Hint")
        self.no_dates.setWordWrap(True)
        still.body.addWidget(self.no_dates)
        still.body.addStretch(1)
        months = Card("ของเข้า / ออก แต่ละเดือน (จำนวนรายการ)")
        self.month_chart = MonthColumns(("ยอดเพิ่ม", "ยอดลด"))
        self.month_chart.setAccessibleName("จำนวนรายการที่ยอดเพิ่มและยอดลด แต่ละเดือน")
        self.month_chart.picked.connect(lambda k: self.show_list("month", k))
        months.body.addWidget(self.month_chart)
        self.no_moves = QLabel("ยังไม่มีการรับหรือเบิกใน 12 เดือนนี้")
        self.no_moves.setObjectName("Hint")
        months.body.addWidget(self.no_moves)
        months.body.addStretch(1)
        for card, stretch in ((still, 5), (months, 6)):
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.charts.addWidget(card, stretch)
        lay.addLayout(self.charts)
        # the list behind the number chosen
        bar = QWidget()
        row = FlowLayout(bar, 10, 6)
        self.kind = QComboBox()
        for key, text in LISTS.items():
            self.kind.addItem("ยอดเปลี่ยนรายเดือน" if key == "month" else text, key)
        self.kind.currentIndexChanged.connect(lambda _i: self._kind_chosen())
        row.addWidget(self.kind)
        self.which = QComboBox()
        self.which.currentIndexChanged.connect(lambda _i: self._fill())
        row.addWidget(self.which)
        self.find = QLineEdit()
        self.find.setPlaceholderText("ค้นหา รหัส / ชื่อ / ช่องเก็บ")
        self.find.setMinimumWidth(220)
        self.find.setClearButtonEnabled(True)
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(200)
        self._typing.timeout.connect(self._fill)
        self.find.textChanged.connect(lambda _t: self._typing.start())
        row.addWidget(self.find)
        self.count = QLabel()
        self.count.setObjectName("CardTitle")
        row.addWidget(self.count)
        lay.addWidget(bar)
        self.hint = QLabel()
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.table = table(BOARD_HEADERS["stock"], WIDTHS["stock"])
        self.table.setMinimumHeight(220)
        empty_hint(self.table, lambda: "ไม่พบรายการที่ตรงกับการค้นหา" if self.find.text().strip() else NOTHING[self.kind.currentData()])
        self.table.itemSelectionChanged.connect(self._buttons)
        self.table.doubleClicked.connect(lambda _i: self.open_item())
        lay.addWidget(self.table, 1)
        foot = QHBoxLayout()
        self.open_btn = button("ดูในสต็อก ›", "primary", "เปิดรายการนี้ที่หน้าสโตร์ เห็นรูป ยอด และปุ่มเบิก / รับ / นับ")
        self.open_btn.clicked.connect(self.open_item)
        foot.addWidget(self.open_btn)
        self.not_here = QLabel("รายการนี้มีใน Express แต่ยังไม่อยู่ในสต็อกของโปรแกรม – นำเข้าไฟล์สต็อกเพื่อใช้งาน")
        self.not_here.setObjectName("Hint")
        self.not_here.setWordWrap(True)
        foot.addWidget(self.not_here, 1)
        foot.addStretch(1)
        out = button("ส่งออกรายการ (Excel)…", tooltip="รายการที่เห็นในตารางตอนนี้ทั้งหมด")
        out.clicked.connect(self.export)
        foot.addWidget(out)
        lay.addLayout(foot)
        self._due = QTimer(self)  # many signals in a row: one refresh, and only when somebody looks
        self._due.setSingleShot(True)
        self._due.setInterval(150)
        self._due.timeout.connect(self._refresh_if_seen)
        for signal in (state.jobs_changed, state.stock_changed, state.ledger_changed, state.catalog_changed, state.orders_changed,
                       hub.changed):
            signal.connect(lambda *_a: self._due.start())
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData("used"))
        self.kind.blockSignals(False)
        self._set_which()
        self._buttons()

    # ---- the numbers -------------------------------------------------------------------------------------------------
    def _refresh_if_seen(self) -> None:
        self._stale = True
        if self.isVisible():
            self.refresh()

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._stale:
            self.refresh()

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        way = QBoxLayout.TopToBottom if self.width() < 900 else QBoxLayout.LeftToRight
        if self.charts.direction() != way:
            self.charts.setDirection(way)

    def refresh(self) -> None:
        self._stale = False
        self.data = self.hub.service.board()
        self.source.setText(self.data["source"])
        self.folder_btn.setVisible(not self.feed.folder)
        for t in self.data["tiles"]:
            b, value = self.tiles[t["key"]], t["value"]
            b.setText(f"{value:,}\n{t['title']}\n{t['sub']}" if isinstance(value, int) else f"{value}\n{t['title']}\n{t['sub']}")
            b.setAccessibleName(f"{t['title']} {value} {t['sub']}")
            if b.property("tone") != t["tone"]:
                b.setProperty("tone", t["tone"])
                b.style().unpolish(b)
                b.style().polish(b)
        self.still_chart.set_rows([(s["key"], s["title"], s["count"]) for s in self.data["still"]])
        self.still_chart.setVisible(self.data["dated"])
        self.no_dates.setVisible(not self.data["dated"])
        self.month_chart.set_rows([(m["month"], m["label"], m["title"], m["plus"], m["less"]) for m in self.data["months"]])
        self.month_chart.setVisible(self.data["moved"])
        self.no_moves.setVisible(not self.data["moved"])
        if not self._asked:  # a store without a single issue yet starts with what it has, not with an empty list
            self._set_kind("used" if self.data["used"] else "stock")
        self._fill()

    def open_tile(self, key: str) -> None:
        if key in LISTS:
            self.show_list(key)
            return
        self.tiles[key].setChecked(False)
        if key == "po":
            self.pages["today"].open_order("")
        else:
            self.actions.go("today")
            self.pages["today"].show_section(key)

    # ---- the list ----------------------------------------------------------------------------------------------------
    def show_list(self, kind: str, which: str = "") -> None:
        self._asked = True
        self.find.clear()
        self._set_kind(kind, which)
        self._fill()
        area = self.parent()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parent()
        if area is not None:  # a small screen: the list is below the edge
            QTimer.singleShot(60, lambda: area.ensureWidgetVisible(self.table, 0, 60))

    def _set_kind(self, kind: str, which: str = "") -> None:
        if not which and self.kind.currentData() == kind and not self._asked:
            return
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self.kind.blockSignals(False)
        self._set_which(which)

    def _kind_chosen(self) -> None:
        self._asked = True
        self._set_which()
        self._fill()

    def _set_which(self, which: str = "") -> None:
        kind = self.kind.currentData()
        choices: list[tuple[str, str]] = []
        if kind == "still":
            choices = [("", "เกิน 6 เดือน (ทั้งหมด)"), *((k, t) for k, t in STILL_TITLES.items())]
        elif kind == "minus":
            choices = [("real", "เคยรับเข้า – ควรนับ"), ("never", "ไม่เคยรับเข้า")]
        elif kind == "month":
            choices = [(m, month_name(m)) for m in reversed(last_months())]
        self.which.blockSignals(True)
        self.which.clear()
        for key, text in choices:
            self.which.addItem(text, key)
        if choices:
            self.which.setCurrentIndex(max(0, self.which.findData(which)))
        self.which.blockSignals(False)
        self.which.setVisible(bool(choices))

    def _fill(self) -> None:
        kind, which = self.kind.currentData(), self.which.currentData() or ""
        self.rows = self.hub.service.board_list(kind, which, self.find.text())
        for key, b in self.tiles.items():
            b.setChecked(key == kind and (kind != "still" or not which))
        self.still_chart.set_chosen(which if kind == "still" else "")
        self.month_chart.set_chosen(which if kind == "month" else "")
        self.count.setText(f"{board_title(kind, which)} ({len(self.rows):,})")
        self.hint.setText((NEVER if (kind, which) == ("minus", "never") else HINTS[kind])
                          + (" · ดับเบิลคลิกแถวเพื่อเปิดเป็นการ์ดพร้อมรูป" if self.rows else ""))
        heads = BOARD_HEADERS[kind]
        if [self.table.horizontalHeaderItem(i).text() for i in range(self.table.columnCount())] != heads:
            self.table.setRowCount(0)
            self.table.setColumnCount(len(heads))
            self.table.setHorizontalHeaderLabels(heads)
            for i, w in enumerate(WIDTHS[kind]):
                self.table.setColumnWidth(i, w)
        fill(self.table, [board_row(kind, r) for r in self.rows], data=[r["key"] for r in self.rows])
        self.table._empty_hint.update()
        self.table.clearSelection()
        if self.rows:
            self.table.selectRow(0)
            self.table.scrollToTop()
        self._buttons()

    def selected(self) -> dict | None:
        rows = selected_rows(self.table)
        return self.rows[rows[0]] if rows and rows[0] < len(self.rows) else None

    def _buttons(self) -> None:
        r = self.selected()
        self.open_btn.setText("ดูในสต็อก ›" if r is not None else "ดูสต็อกทั้งหมด ›")
        self.open_btn.setEnabled(r is None or r["known"])
        self.not_here.setVisible(r is not None and not r["known"])

    def open_item(self) -> None:
        r = self.selected()
        if r is None:
            self.open_cards()
        elif r["known"]:
            self.actions.go("stock")
            self.pages["stock"].show_item(r["code"] or r["name"])

    def open_cards(self) -> None:
        """The whole stock with its pictures, whatever is chosen here."""
        self.actions.go("stock")
        self.pages["stock"].show_cards()

    def export(self) -> None:
        kind, which = self.kind.currentData(), self.which.currentData() or ""
        path = self.actions.save_path("ส่งออกรายการ", f"Store_{kind}{'_' + which if which else ''}.xlsx", "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            export_board(kind, which, self.rows, path)
            self.state.notify(f"บันทึก {Path(path).name} แล้ว ({len(self.rows)} รายการ)")
