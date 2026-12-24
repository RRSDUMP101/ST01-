"""มุมมองการ์ด of the stock list: a picture of every item with what is free, where it lies and how it stands - and beside the
cards the item chosen, big, with เบิก / รับ / นับ / ขอซื้อ. No prices.

The pictures are those of the phones (MobileService.photo): taken on the shop floor, else of the standard Part Lists; when
there is none, the simulated picture (core/still.py), marked as such. Nothing of it is looked up while painting: what the
screen asks for is fetched a few at a time between two events, the simulated pictures in a thread."""

from __future__ import annotations

import logging
from collections import OrderedDict

from PySide6.QtCore import QObject, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QTextOption
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QLabel, QListView, QScrollArea, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from ..core.stock import _key
from ..core.still import PAPER
from . import theme
from .table_models import StockTableModel
from .widgets import FlowLayout, button, run_quiet

log = logging.getLogger(__name__)
SIM = "sim"  # kind of a simulated picture, beside those of MobileService.photo: taken, standard
SIM_TEXT = "ภาพจำลอง"
KEEP_FILES = 4000
BATCH = 6


def _draw_stills(jobs: list) -> list[str]:
    """In a thread: [(key, file, model)…] → the keys that have no picture after all."""
    from ..core.still import draw

    failed = []
    for key, path, model in jobs:
        try:
            data = draw(model.bodies()[0].parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        except Exception as exc:  # noqa: BLE001 - a drawing that cannot be bent, a full disk: the card goes without
            log.warning("picture of %s: %s", key, exc)
            failed.append(key)
    return failed


class Pictures(QObject):
    ready = Signal()

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self._known: dict[str, dict] = {}  # key → {path, kind, note}
        self._pix: OrderedDict[tuple, QPixmap | None] = OrderedDict()
        self._want: OrderedDict[tuple, object] = OrderedDict()  # (key, w, h) → item, the last asked for first
        self._to_draw: OrderedDict[str, tuple] = OrderedDict()
        self._drawing = False
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._work)

    @property
    def busy(self) -> bool:
        """Something is still being drawn or read."""
        return self._drawing or self._timer.isActive()

    @staticmethod
    def key(item) -> str:
        return _key(item.code) or "#" + item.name

    def forget(self) -> None:
        """A photo, a Part List, the stock or a drawing changed: look again (pictures of the same file stay)."""
        self._known.clear()
        self._to_draw.clear()

    def info(self, item) -> dict:
        """{path, kind: taken / standard / sim / '', note, waiting: being drawn}"""
        key = self.key(item)
        if key not in self._known:
            found = self.service.photo(item.code, item.name) if item.code else {"path": "", "kind": "", "source": "", "note": ""}
            known = {"path": found["path"], "kind": found["kind"], "note": found["source"] or found["note"], "waiting": False}
            if not known["path"]:
                still = self.service.still(item)
                if still is not None:
                    path, model = still
                    known.update(path=str(path), kind=SIM, note=f"{SIM_TEXT} – ไม่ใช่รูปถ่าย", waiting=not path.is_file())
                    if known["waiting"]:
                        self._to_draw[key] = (path, model)
            self._known[key] = known
        return self._known[key]

    def get(self, item, size: QSize) -> tuple[QPixmap | None, dict | None]:
        """(picture, info); (None, None) = asked for just now, `ready` tells when to paint again."""
        key = self.key(item)
        known = self._known.get(key)
        if known is not None and not known["waiting"]:
            at = (known["path"], size.width(), size.height())
            if not known["path"]:
                return None, known
            if at in self._pix:
                self._pix.move_to_end(at)
                return self._pix[at], known
        self._want[(key, size.width(), size.height())] = item
        self._want.move_to_end((key, size.width(), size.height()))
        while len(self._want) > 120:  # scrolled past long ago
            self._want.popitem(last=False)
        self._timer.start()
        return None, None

    def _work(self) -> None:
        """One picture per turn of the event loop."""
        waiting = []
        done = False
        while self._want and not done:
            (key, w, h), item = self._want.popitem()
            known = self.info(item)
            if known["waiting"]:
                waiting.append(((key, w, h), item))
                continue
            done = True
            if known["path"]:
                self._load(known, QSize(w, h))
        for at, item in waiting:
            self._want[at] = item
        if done:
            self.ready.emit()
        if self._to_draw and not self._drawing:
            self._draw()
        if not self._want or (waiting and not done):
            self._timer.stop()  # goes on when a picture is drawn, or something is asked for

    def _load(self, known: dict, size: QSize) -> None:
        reader = QImageReader(known["path"])
        reader.setAutoTransform(True)
        full = reader.size()
        if full.isValid():
            reader.setScaledSize(full.scaled(size, Qt.KeepAspectRatio))
        image = reader.read()
        self._pix[(known["path"], size.width(), size.height())] = None if image.isNull() else QPixmap.fromImage(image)
        while len(self._pix) > 400:
            self._pix.popitem(last=False)

    def _draw(self) -> None:
        jobs = []
        while self._to_draw and len(jobs) < BATCH:
            key, (path, model) = self._to_draw.popitem()  # what is on the screen now before what was
            jobs.append((key, path, model))
        self._drawing = True
        run_quiet(_draw_stills, lambda failed: self._drawn([j[0] for j in jobs], failed), lambda _e: self._drawn([j[0] for j in jobs], [j[0] for j in jobs]),
                  jobs)

    def _drawn(self, keys: list[str], failed: list[str]) -> None:
        self._drawing = False
        for key in keys:
            known = self._known.get(key)
            if known is not None:
                known["waiting"] = False
                if key in failed:
                    known.update(path="", kind="", note="")
        self.ready.emit()
        self._timer.start()

    def tidy(self) -> None:
        """The pictures of drawings that were changed since are left over: the oldest go."""
        try:
            files = sorted((self.service.data_dir / "stills").glob("*.jpg"), key=lambda f: f.stat().st_mtime)
            for f in files[:-KEEP_FILES]:
                f.unlink(missing_ok=True)
        except OSError:
            pass


def _rounded(rect: QRectF, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path


def draw_picture(p: QPainter, rect: QRect, pix: QPixmap | None, info: dict | None, radius: float = 8) -> None:
    p.save()
    p.setClipPath(_rounded(QRectF(rect), radius))
    if info is not None and info["kind"] == SIM:  # the paper of the simulated pictures goes on to the edges of the box
        paper = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        paper.setColorAt(0, QColor(*PAPER[0]))
        paper.setColorAt(1, QColor(*PAPER[1]))
        p.fillRect(rect, paper)
    else:
        p.fillRect(rect, QColor("#EEF2F7"))
    if pix is not None:
        size = pix.deviceIndependentSize().toSize() if pix.devicePixelRatio() != 1 else pix.size()
        size = size.scaled(rect.size(), Qt.KeepAspectRatio)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(QRect(rect.x() + (rect.width() - size.width()) // 2, rect.y() + (rect.height() - size.height()) // 2,
                           size.width(), size.height()), pix)
    else:
        p.setPen(QColor(theme.MUTED))
        p.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap, "กำลังเปิดรูป…" if info is None else "ยังไม่มีรูป")
    p.restore()
    if pix is not None and info is not None and info["kind"] == SIM:
        p.save()
        font = QFont(p.font())
        font.setPointSizeF(max(6.5, font.pointSizeF() - 1.5))
        p.setFont(font)
        w = QFontMetrics(font).horizontalAdvance(SIM_TEXT) + 12
        tag = QRectF(rect.x() + 6, rect.bottom() - 21, w, 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 215))
        p.drawRoundedRect(tag, 5, 5)
        p.setPen(QColor(theme.TEXT))
        p.drawText(tag, Qt.AlignCenter, SIM_TEXT)
        p.restore()


class CardDelegate(QStyledItemDelegate):
    HEIGHT, PICTURE = 244, 128

    def __init__(self, view, pictures: Pictures, numbers):
        super().__init__(view)
        self.view, self.pictures, self.numbers = view, pictures, numbers

    def sizeHint(self, option, index):  # noqa: N802 - Qt API
        return self.view.gridSize()

    def createEditor(self, *_args):  # noqa: N802 - a card is not typed into
        return None

    def paint(self, p, option, index):  # Qt API
        item = index.data(StockTableModel.ITEM)
        if item is None:
            return
        n = self.numbers(item)
        chosen = bool(option.state & QStyle.State_Selected)
        over = bool(option.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        card = QRectF(option.rect).adjusted(5, 5, -5, -5)
        p.setPen(QPen(QColor(theme.NAVY if chosen else "#B9C6D6" if over else theme.BORDER), 2 if chosen else 1))
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(card, 10, 10)
        inner = card.adjusted(9, 9, -9, -8).toRect()
        box = QRect(inner.x(), inner.y(), inner.width(), self.PICTURE)
        ratio = self.view.devicePixelRatioF()
        pix, info = self.pictures.get(item, QSize(round(box.width() * ratio), round(box.height() * ratio)))
        draw_picture(p, box, pix, info)
        self._badge(p, box, n["status"])
        base = QFont(option.font)
        bold = QFont(base)
        bold.setBold(True)
        small = QFont(base)
        small.setPointSizeF(max(7.0, base.pointSizeF() - 1))
        y = box.bottom() + 6
        line = QFontMetrics(bold).height()
        p.setFont(bold)
        p.setPen(QColor(theme.NAVY))
        p.drawText(QRect(inner.x(), y, inner.width(), line), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(bold).elidedText(item.code or "(ไม่มีรหัส)", Qt.ElideMiddle, inner.width()))
        y += line + 1
        p.setFont(base)
        p.setPen(QColor(theme.TEXT))
        two = QTextOption(Qt.AlignLeft | Qt.AlignTop)  # two lines of the name
        two.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        p.drawText(QRectF(inner.x(), y, inner.width(), 2 * QFontMetrics(base).height() + 2),
                   QFontMetrics(base).elidedText(item.name, Qt.ElideRight, round(inner.width() * 1.8)), two)
        # the last line: what is free (big), and where it lies
        big = QFont(base)
        big.setPointSizeF(base.pointSizeF() + 5)
        big.setBold(True)
        foot = QRect(inner.x(), inner.bottom() - QFontMetrics(big).height() + 2, inner.width(), QFontMetrics(big).height())
        text = f"{n['free']:,g}" if abs(n["free"]) < 1e6 else f"{n['free']:.0f}"
        p.setFont(big)
        p.setPen(QColor("#C23030" if n["free"] < 0 else theme.TEXT))
        p.drawText(foot, Qt.AlignLeft | Qt.AlignBottom, text)
        x = QFontMetrics(big).horizontalAdvance(text) + 5
        p.setFont(small)
        p.setPen(QColor(theme.MUTED))
        unit = f"{item.unit_name} ใช้ได้".strip()
        p.drawText(foot.adjusted(x, 0, 0, -2), Qt.AlignLeft | Qt.AlignBottom, unit)
        x += QFontMetrics(small).horizontalAdvance(unit) + 10
        if n["place"]:
            p.setPen(QColor(theme.TEXT))
            p.drawText(foot.adjusted(x, 0, 0, -2), Qt.AlignRight | Qt.AlignBottom,
                       QFontMetrics(small).elidedText(n["place"], Qt.ElideMiddle, foot.width() - x))
        p.restore()

    @staticmethod
    def _badge(p, box: QRect, status: str) -> None:
        if not status:
            return
        font = QFont(p.font())
        font.setPointSizeF(max(6.5, font.pointSizeF() - 1))
        font.setBold(True)
        w = QFontMetrics(font).horizontalAdvance(status) + 16
        at = QRectF(box.right() - w - 5, box.y() + 6, w, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.status_color(status).darker(118))  # white words have to be read on it
        p.drawRoundedRect(at, 10, 10)
        p.setFont(font)
        p.setPen(QColor("white"))
        p.drawText(at, Qt.AlignCenter, status)


class CardView(QListView):
    """The rows of the stock list as cards, as many beside each other as fit."""

    WIDTH = 208

    def __init__(self, model, pictures: Pictures, numbers, parent=None):
        super().__init__(parent)
        self.setObjectName("Cards")
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.Batched)
        self.setBatchSize(300)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(40)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setMouseTracking(True)
        self.setMinimumWidth(self.WIDTH + 24)
        self.setModel(model)
        self.setItemDelegate(CardDelegate(self, pictures, numbers))
        self._fit()
        pictures.ready.connect(self.viewport().update)

    def _fit(self) -> None:
        room = max(self.WIDTH, self.viewport().width() - 2)
        across = max(1, room // self.WIDTH)
        size = QSize(room // across, CardDelegate.HEIGHT)
        if self.gridSize() != size:
            self.setGridSize(size)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        self._fit()
        super().resizeEvent(event)


class _Picture(QWidget):
    def __init__(self, pictures: Pictures, parent=None):
        super().__init__(parent)
        self.pictures = pictures
        self.item = None
        self.setMinimumHeight(196)
        pictures.ready.connect(self.update)

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self.item is not None:
            ratio = self.devicePixelRatioF()
            pix, info = self.pictures.get(self.item, QSize(round(self.width() * ratio), round(self.height() * ratio)))
            draw_picture(p, self.rect(), pix, info, 10)
        p.end()


class ItemPanel(QScrollArea):
    """The item chosen: its picture, the numbers, what to do with it. `act` names the button pressed."""

    act = Signal(str)
    BUTTONS = (("out", "เบิก…", "primary", "เบิกให้งาน หรือใช้ภายใน"), ("in", "รับ…", "", "ซื้อเข้า หรือผลิตเสร็จ"),
               ("count", "นับ…", "", "นับของจริงของรายการนี้"), ("buy", "ขอซื้อ…", "accent", "ทำใบขอซื้อรายการนี้"),
               ("place", "ตั้งช่องเก็บ…", "", "ที่เก็บของรายการนี้"))

    def __init__(self, service, pictures: Pictures, parent=None):
        super().__init__(parent)
        self.service, self.pictures = service, pictures
        self.item = None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumWidth(292)
        body = QFrame()
        body.setObjectName("Card")
        self.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)
        self.picture = _Picture(pictures)
        lay.addWidget(self.picture)
        self.note = QLabel()
        self.note.setObjectName("Hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.title = QLabel()
        self.title.setObjectName("CardTitle")
        self.title.setWordWrap(True)
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.title)
        self.name = QLabel()
        self.name.setWordWrap(True)
        lay.addWidget(self.name)
        box = QWidget()
        flow = FlowLayout(box, 6, 6)
        self.buttons = {}
        for key, text, kind, tip in self.BUTTONS:
            b = button(text, kind, tip)
            b.clicked.connect(lambda _c=False, k=key: self.act.emit(k))
            self.buttons[key] = b
            flow.addWidget(b)
        lay.addWidget(box)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        self.values: dict[str, QLabel] = {}
        self.heads: dict[str, QLabel] = {}
        for i, (key, text) in enumerate((("status", "สถานะ"), ("on_hand", "คงเหลือ"), ("free", "ใช้ได้"), ("reserved", "จองให้งาน"),
                                         ("short", "งานขาด"), ("minmax", "Min / Max"), ("place", "ช่องเก็บ"), ("ordered", "สั่งไว้"),
                                         ("count", "นับครั้งก่อน"), ("jobs", "งานที่ใช้"), ("moves", "ล่าสุด"))):
            head = QLabel(text)
            head.setObjectName("Hint")
            value = QLabel()
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(head, i, 0, Qt.AlignTop)
            grid.addWidget(value, i, 1)
            self.heads[key], self.values[key] = head, value
        lay.addLayout(grid)
        lay.addStretch(1)
        self.empty = QLabel("แตะการ์ดเพื่อดูรูปใหญ่ และเบิก / รับ / นับ / ขอซื้อ")
        self.empty.setObjectName("EmptyHint")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty, 1)
        pictures.ready.connect(self._photo_note)
        self.show_item(None)

    def show_item(self, item) -> None:
        self.item = self.picture.item = item
        there = item is not None
        for w in (self.picture, self.note, self.title, self.name, *self.buttons.values()):
            w.setVisible(there)
        self.empty.setVisible(not there)
        text: dict[str, str] = {}
        if there:
            unit = item.unit_name
            self.title.setText(item.code or "(ไม่มีรหัส)")
            self.name.setText(item.name)
            for b in self.buttons.values():
                b.setEnabled(bool(item.code))
            n = self.service.stock_numbers(item)
            text = {"status": f"<b style='color:{theme.status_color(n['status']).darker(118).name()}'>{n['status']}</b>",
                    "on_hand": f"{item.on_hand:,g} {unit}", "free": f"<b>{n['free']:,g}</b> {unit}",
                    "short": f"<b style='color:#C23030'>{n['short']:,g}</b> {unit}" if n["short"] else "",
                    "minmax": f"{item.min_qty:g} / {item.max_qty:g}" if item.min_qty or item.max_qty else "",
                    "place": self.service._location(item.code, item) or "ยังไม่ได้ตั้ง"}
            if item.code:
                more = self.service.item(item.code)
                last = more["last_count"]
                text.update({
                    "reserved": f"{more['reserved']:g} {unit}" if more["reserved"] else "", "ordered": more["ordered"],
                    "count": f"{last['counted']:g} เมื่อ {last['when']}" + (f" โดย {last['by']}" if last["by"] else "") if last else "",
                    "jobs": "<br>".join(f"{j['job_no']} ต้องใช้ {j['need']:g}" for j in more["job_lines"][:4] if j["need"] > 0),
                    "moves": "<br>".join(f"{'/'.join(reversed(m['when'][5:10].split('-')))} {m['doc']} <b>{m['qty']:+g}</b>" for m in more["movements"][:4])})
        for key, value in self.values.items():
            value.setText(text.get(key, ""))
            value.setVisible(bool(text.get(key)))
            self.heads[key].setVisible(bool(text.get(key)))
        self._photo_note()
        self.picture.update()

    def _photo_note(self) -> None:
        if self.item is None:
            return
        known = self.pictures._known.get(self.pictures.key(self.item))
        self.note.setText("" if known is None else known["note"] or ("" if known["path"] else "ยังไม่มีรูป – ถ่ายรูปจริงได้จากมือถือ"))
