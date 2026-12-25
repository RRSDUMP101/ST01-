"""มุมมองการ์ด of the stock list: a picture of every item with what is free, where it lies and how it stands - and beside the
cards the item chosen, big, with เบิก / รับ / นับ / ขอซื้อ. No prices.

The pictures are those of the phones (MobileService.photo): taken on the shop floor, else of the standard Part Lists; when
there is none, the simulated picture (core/still.py), marked as such. A real picture that is small or blurred is shown in its
clearer copy (core/photo_sharp.py), the picture as it was taken until that is made. Everything is made as big as it is drawn, in
the pixels of the screen (photos.py). Nothing of it is looked up while painting: what the
screen asks for is fetched a few at a time between two events, the simulated pictures are drawn in threads - first those on the
screen, then those that come next. A click on the big one opens it as big as the window (picture_viewer.py)."""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict, deque
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QGridLayout, QLabel, QListView, QScrollArea, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from ..core import still, still_room
from ..core.photo_sharp import FULL, MADE, WAIT
from ..core.stock import _key
from . import photos, theme
from .picture_viewer import PictureDialog
from .table_models import StockTableModel
from .widgets import FlowLayout, button, run_quiet

log = logging.getLogger(__name__)
SIM = "sim"  # kind of a simulated picture, beside those of MobileService.photo: taken, standard
SIM_TEXT = "ภาพเสมือนจริง"
SIM_NOTE = "ภาพจำลองเสมือนจริง – ไม่ใช่รูปถ่าย"
KEEP_FILES, KEEP_BIG = 4000, 240
CLEARED = {MADE: "ปรับให้คมชัดโดยโปรแกรม", FULL: "รูปขนาดเต็มจากไฟล์ต้นฉบับ"}
STAY = 700  # ms an item is looked at before its simulated picture is drawn finer for the panel
PREPARE = 15_000  # ms after the start: the steel and the floor of the simulated pictures, when this computer has not made them yet
NARROW, WIDE = 1.34, 2.4  # a simulated picture fills boxes of these shapes (width / height): the part is in the middle of it


def _write(path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _big_of(path):
    return path.parent / "big" / path.name


def _draw_big(path, model):
    big = _big_of(path)
    if not big.is_file():
        _write(big, still.picture(model, still.BIG))
    return big


def _when(path: str) -> int:
    """When a picture was written: another one may take its place under the same name."""
    try:
        return Path(path).stat().st_mtime_ns if path else 0
    except OSError:
        return 0


def _low(fn, *args):
    """fn in this thread, after everything else the computer has to do."""
    thread = QThread.currentThread()
    before = thread.priority()
    thread.setPriority(QThread.LowPriority)
    try:
        return fn(*args)
    finally:
        thread.setPriority(before if before != QThread.InheritPriority else QThread.NormalPriority)


class Pictures(QObject):
    ready = Signal()
    cleared = Signal(str)  # this real picture was looked at: its clearer copy is there, or it needs none
    _made = Signal(str, str, bool)  # from the threads: this one is drawn (or cannot be)
    _sharp = Signal(str)

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self._known: dict[str, dict] = {}  # key → {path, kind, note}
        self._shown: OrderedDict[str, tuple] = OrderedDict()  # key → (first path, picture): until the one of another size is there
        self._pix: OrderedDict[tuple, QPixmap | None] = OrderedDict()
        self._want: OrderedDict[tuple, object] = OrderedDict()  # (key, w, h) → item, the last asked for first
        self._to_draw: OrderedDict[str, tuple] = OrderedDict()  # key → (path, model), the last asked for first
        self._later: deque = deque()  # what will be on the screen next
        self._lock = threading.Lock()
        self._threads = 0
        self._now: set[str] = set()  # being drawn
        self._made.connect(self._drawn)
        self._sharp.connect(self._clearer)
        service.sharp.listeners.append(self._sharp.emit)
        self._finer: tuple | None = None  # (key, item) to be drawn finer
        self._stay = QTimer(self)
        self._stay.setSingleShot(True)
        self._stay.setInterval(STAY)
        self._stay.timeout.connect(self._draw_finer)
        self._closing = False
        still_room.keep_in(service.data_dir / "stills" / "room")
        QTimer.singleShot(PREPARE, self, self.prepare)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._work)

    @property
    def busy(self) -> bool:
        """Something is still being drawn or read."""
        return bool(self._threads) or self._timer.isActive()

    def stop(self) -> None:
        """The program closes: the threads end with the picture they are at."""
        self._closing = True
        self._timer.stop()
        self._later.clear()
        with self._lock:
            self._to_draw.clear()

    @staticmethod
    def key(item) -> str:
        return _key(item.code) or "#" + item.name

    def forget(self) -> None:
        """A photo, a Part List, the stock or a drawing changed: look again (pictures of the same file stay)."""
        self._known.clear()
        with self._lock:
            self._to_draw.clear()

    def info(self, item, soon: bool = True) -> dict:
        """{path, kind: taken / standard / sim / '', note, waiting: being drawn; first: a real picture as it was taken, clear: what
        `path` is (photo_sharp)}; soon: somebody looks at it now."""
        key = self.key(item)
        if key not in self._known:
            found = self.service.photo(item.code, item.name) if item.code else {"path": "", "kind": "", "source": "", "note": ""}
            known = {"path": found["path"], "kind": found["kind"], "note": found["source"] or found["note"], "waiting": False,
                     "first": found["path"], "clear": "", "asked": soon}
            if known["path"]:
                known["path"], known["clear"] = self.service.sharp.best(known["first"])
                if known["clear"] == WAIT:
                    self.service.sharp.ask(known["first"], soon)
            else:
                found = self.service.still(item)
                if found is not None:
                    path, model = found
                    known.update(path=str(path), kind=SIM, note=SIM_NOTE, waiting=not path.is_file())
                    if known["waiting"]:
                        with self._lock:
                            self._to_draw[key] = found
            known["when"] = _when(known["first"])
            self._known[key] = known
        return self._known[key]

    def get(self, item, size: QSize, fine: bool = False) -> tuple[QPixmap | None, dict | None]:
        """(picture, info), size in pixels of the screen; (None, None) = asked for just now, (None, info) with `waiting` = being
        drawn: `ready` tells when to paint again. fine: a simulated picture may be drawn once more for it."""
        key = self.key(item)
        known = self._known.get(key)
        if known is not None and not known["waiting"]:
            if not known["path"]:
                return None, known
            if known["clear"] == WAIT and not known["asked"]:  # was only to come next, now it is on the screen
                known["asked"] = True
                self.service.sharp.ask(known["first"])
            at = (self._source(known, item, size, fine), known["when"], size.width(), size.height())
            if at in self._pix:
                self._pix.move_to_end(at)
                return self._pix[at], known
        self._want[(key, size.width(), size.height())] = item
        self._want.move_to_end((key, size.width(), size.height()))
        while len(self._want) > 120:  # scrolled past long ago
            self._want.popitem(last=False)
        if known is None or not known["waiting"]:
            self._timer.start()
        else:
            with self._lock:  # on the screen: before those that are not any more
                if key in self._to_draw:
                    self._to_draw.move_to_end(key)
        before = self._shown.get(key) if known is not None and not known["waiting"] else None
        return (before[1] if before is not None and before[0] == (known["kind"], known["first"]) else None), known

    def _source(self, known: dict, item, size: QSize, fine: bool) -> str:
        """The file for this size: a simulated picture has a fine one as well, for the big window."""
        if known["kind"] != SIM or size.height() <= still.SIZE[1]:
            return known["path"]
        big = _big_of(Path(known["path"]))
        if "big" not in known:
            known["big"] = big.is_file()
        if known["big"]:
            return str(big)
        if fine and size.height() > 1.25 * still.SIZE[1] and (self._finer is None or self._finer[0] != self.key(item)):
            self._finer = (self.key(item), item)
            self._stay.start()
        return known["path"]

    def _draw_finer(self) -> None:
        key, item = self._finer
        found = self.service.still(item)

        def done(_path) -> None:
            if (known := self._known.get(key)) is not None and known["path"] == str(found[0]):
                known["big"] = True
                self.ready.emit()

        if found is not None and not self._closing:
            run_quiet(_low, done, lambda _why: None, _draw_big, *found)

    def _clearer(self, first: str) -> None:
        for known in self._known.values():
            if known["first"] == first and first:
                known["path"], known["clear"] = self.service.sharp.best(first)
        self.cleared.emit(first)
        self.ready.emit()

    def prepare(self) -> None:
        """Once on each computer: what every simulated picture needs, before somebody opens the cards."""
        if self.service.state.stock.items and not self._closing:
            run_quiet(_low, lambda _r: None, lambda _e: None, still_room.prepare, lambda: self._closing)

    def ahead(self, items: list) -> None:
        """What the screen shows next: drawn when nothing else is left to do."""
        self._later = deque(items)
        self._timer.start()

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
                self._load(key, known, item, QSize(w, h))
        for at, item in waiting:
            self._want[at] = item
        if done:
            self.ready.emit()
        elif self._later and len(self._to_draw) < 2:
            self.info(self._later.popleft(), soon=False)
            done = True
        self._draw()
        if not done or (not self._want and not self._later):
            self._timer.stop()  # goes on when a picture is drawn, or something is asked for

    def _load(self, key: str, known: dict, item, size: QSize) -> None:
        def filled(w: int, h: int) -> tuple[int, int]:
            box = cover(QSize(w, h), size)
            return box.width(), box.height()

        path = self._source(known, item, size, False)
        image = photos.load(path, filled if known["kind"] == SIM else photos.inside(size.width(), size.height(), 99))
        pix = self._pix[(path, known["when"], size.width(), size.height())] = None if image is None else QPixmap.fromImage(image)
        self._shown[key] = ((known["kind"], known["first"]), pix)
        self._shown.move_to_end(key)
        while len(self._shown) > 60:
            self._shown.popitem(last=False)
        while len(self._pix) > 400:
            self._pix.popitem(last=False)

    # ---- drawing in threads: half of the processor at most, and the rest of the PC goes first
    def _draw(self) -> None:
        most = max(1, min(3, QThread.idealThreadCount() // 2))
        while self._threads < min(most, len(self._to_draw) + len(self._now)):
            self._threads += 1
            run_quiet(_low, lambda _r: self._ended(), lambda _e: self._ended(), self._draw_all)

    def _draw_all(self) -> None:
        """In a thread: one picture after the other until none is asked for."""
        while True:
            with self._lock:
                if not self._to_draw:
                    return
                key, (path, model) = self._to_draw.popitem()  # what is on the screen now before what was
                self._now.add(key)
            good = True
            try:
                _write(path, still.picture(model))
            except Exception as exc:  # noqa: BLE001 - a drawing that cannot be bent, a full disk: the card goes without
                log.warning("picture of %s: %s", key, exc)
                good = False
            with self._lock:
                self._now.discard(key)
            try:
                self._made.emit(key, str(path), good)
            except RuntimeError:  # the program was closed meanwhile
                return

    def _ended(self) -> None:
        self._threads -= 1
        if self._to_draw or self._want or self._later:
            self._timer.start()

    def _drawn(self, key: str, path: str, good: bool) -> None:
        known = self._known.get(key)
        if known is not None and known["path"] == path:  # else its drawing was changed meanwhile: another one comes
            known["waiting"] = False
            if not good:
                known.update(path="", kind="", note="")
        self.ready.emit()
        self._timer.start()

    def open_big(self, item, parent) -> PictureDialog | None:
        """รูปขยาย of an item. A simulated picture is drawn again, finer; until then the small one is shown."""
        known = self.info(item)
        if not known["path"]:
            return None
        dlg = PictureDialog("  ·  ".join(x for x in (item.code, item.name) if x), known["note"], parent)
        if known["kind"] != SIM:
            self._open_real(dlg, known["first"], known["note"])
            dlg.open()
            return dlg
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        there = {"open": True}
        dlg.destroyed.connect(lambda *_: there.update(open=False))

        def show(path) -> None:
            if there["open"]:
                dlg.view.set_file(str(path))

        def finer(path) -> None:
            show(path)
            if there["open"]:
                dlg.set_note(known["note"])

        def failed(_why) -> None:
            if there["open"]:
                dlg.set_note(known["note"])

        found = self.service.still(item)
        if found is None:
            show(known["path"])
        elif _big_of(found[0]).is_file():
            show(_big_of(found[0]))
        else:
            if found[0].is_file():
                show(found[0])
            dlg.set_note(known["note"], "กำลังสร้างภาพละเอียด…")
            run_quiet(_draw_big, finer, failed, *found)
        dlg.open()
        return dlg

    def _open_real(self, dlg: PictureDialog, first: str, note: str) -> None:
        """A real picture in the big window: the clearest there is, the clearer copy as soon as it is made; the picture as it was
        taken is one button away."""
        sharp = self.service.sharp
        dlg.setAttribute(Qt.WA_DeleteOnClose)

        def show(path: str) -> None:
            if path != first:
                return
            shown, state = sharp.best(first)
            dlg.set_real(first, shown)
            dlg.set_note(" · ".join(x for x in (note, CLEARED.get(state, "")) if x), "กำลังปรับรูปให้คมชัด…" if state == WAIT else "")

        self.cleared.connect(show)
        dlg.finished.connect(lambda _r: self.cleared.disconnect(show))
        show(first)
        sharp.ask(first)

    def tidy(self) -> None:
        """The pictures of drawings that were changed since, and those drawn another way, are left over: the oldest go."""
        try:
            folder = self.service.data_dir / "stills"
            for where, keep in ((folder, KEEP_FILES), (folder / "big", KEEP_BIG)):
                files = sorted(where.glob("*.jpg"), key=lambda f: (f.stem.endswith(f"-{still.STYLE}"), f.stat().st_mtime))
                old = sum(not f.stem.endswith(f"-{still.STYLE}") for f in files)
                for f in files[:max(old, len(files) - keep)]:
                    f.unlink(missing_ok=True)
        except OSError:
            pass


def cover(full: QSize, box: QSize) -> QSize:
    """How big a simulated picture is drawn to fill a box: the floor at its sides is cut off, never the part."""
    shape = min(WIDE, max(NARROW, box.width() / max(1, box.height())))
    high = min(box.height(), box.width() / shape)
    k = max(high / full.height(), high * shape / full.width())
    return QSize(max(1, round(full.width() * k)), max(1, round(full.height() * k)))


def _rounded(rect: QRectF, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path


def draw_picture(p: QPainter, rect: QRect, pix: QPixmap | None, info: dict | None, radius: float = 8) -> None:
    sim = info is not None and info["kind"] == SIM
    p.save()
    p.setClipPath(_rounded(QRectF(rect), radius))
    p.fillRect(rect, QColor(*still.FLOOR_TONE) if sim and pix is not None else QColor("#EEF2F7"))
    if pix is not None:
        size = cover(pix.size(), rect.size()) if sim else pix.size().scaled(rect.size(), Qt.KeepAspectRatio)
        ratio = p.deviceTransform().m11()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if abs(pix.width() - size.width() * ratio) < 3 and abs(pix.height() - size.height() * ratio) < 3:  # made for this box
            pix.setDevicePixelRatio(ratio)
            photos.draw_exact(p, rect.x() + (rect.width() - pix.width() / ratio) / 2,
                              rect.y() + (rect.height() - pix.height() / ratio) / 2, pix)
        else:  # for another one: until the right one is there
            p.drawPixmap(QRect(rect.x() + (rect.width() - size.width()) // 2, rect.y() + (rect.height() - size.height()) // 2,
                               size.width(), size.height()), pix)
    else:
        p.setPen(QColor(theme.MUTED))
        p.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap, "กำลังเปิดรูป…" if info is None else "กำลังสร้างภาพ…" if info["waiting"] else "ยังไม่มีรูป")
    p.restore()
    if pix is not None and sim:
        _tag(p, rect, SIM_TEXT)


def _tag(p: QPainter, rect: QRect, text: str) -> None:
    p.save()
    font = QFont(p.font())
    font.setPointSizeF(max(6.5, font.pointSizeF() - 1.5))
    p.setFont(font)
    tag = QRectF(rect.x() + 6, rect.bottom() - 21, QFontMetrics(font).horizontalAdvance(text) + 12, 16)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 225))
    p.drawRoundedRect(tag, 5, 5)
    p.setPen(QColor(theme.TEXT))
    p.drawText(tag, Qt.AlignCenter, text)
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
        # the last line: what is free (big), and where it lies
        big = QFont(base)
        big.setPointSizeF(base.pointSizeF() + 5)
        big.setBold(True)
        foot = QRect(inner.x(), inner.bottom() - QFontMetrics(big).height() + 2, inner.width(), QFontMetrics(big).height())
        self._name(p, item.name, base, QRectF(inner.x(), y, inner.width(), foot.top() - y))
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
    def _name(p, text: str, font: QFont, room: QRectF) -> None:
        """The name in two lines. Thai letters often come from another font than the one that is set, with higher lines than it says:
        the lines are as high as they are, or as the room lets them - never cut."""
        layout = QTextLayout(text, font)
        option = QTextOption(Qt.AlignLeft)
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        first = layout.createLine()
        if not first.isValid():
            return
        first.setLineWidth(room.width())
        layout.endLayout()
        layout.draw(p, room.topLeft())
        rest = text[first.textStart() + first.textLength():].strip()
        if rest:
            down = min(first.height(), room.height() / 2)
            second = QTextLayout(QFontMetrics(font).elidedText(rest, Qt.ElideRight, int(room.width())), font)
            second.beginLayout()
            second.createLine().setLineWidth(room.width() + 50)
            second.endLayout()
            second.draw(p, room.topLeft() + QPointF(0, down))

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
        self.pictures = pictures
        pictures.ready.connect(self.viewport().update)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(250)
        self._soon.timeout.connect(self._ahead)
        for changed in (self.verticalScrollBar().valueChanged, self.verticalScrollBar().rangeChanged):
            changed.connect(lambda *_: self._soon.start())

    def _ahead(self) -> None:
        """The pictures of the next two screens, so that they are there when they are scrolled to."""
        if not self.isVisible():
            return
        area, grid = self.viewport().rect(), self.gridSize()
        across = max(1, area.width() // max(1, grid.width()))
        first = self.verticalScrollBar().value() // max(1, grid.height()) * across
        shown = (area.height() // max(1, grid.height()) + 2) * across
        rows = range(first + shown, min(self.model().rowCount(), first + 3 * shown))
        self.pictures.ahead([i for i in (self.model().index(r, 0).data(StockTableModel.ITEM) for r in rows) if i is not None])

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
    """The big picture of the panel: a click makes it as big as the window."""

    clicked = Signal()

    def __init__(self, pictures: Pictures, parent=None):
        super().__init__(parent)
        self.pictures = pictures
        self.item = None
        self.setMinimumHeight(196)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setAccessibleName("รูปชิ้นงาน – กดเพื่อขยาย")
        self.there = False
        pictures.ready.connect(self.update)

    def _set_there(self, there: bool) -> None:
        if there != self.there:
            self.there = there
            self.setCursor(Qt.PointingHandCursor if there else Qt.ArrowCursor)
            self.setToolTip("กดเพื่อขยายรูปเต็มหน้าต่าง แล้วซูมดูได้" if there else "")

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pix = None
        if self.item is not None:
            ratio = self.devicePixelRatioF()
            pix, info = self.pictures.get(self.item, QSize(round(self.width() * ratio), round(self.height() * ratio)), fine=True)
            draw_picture(p, self.rect(), pix, info, 10)
        self._set_there(pix is not None)
        if pix is not None:
            self._chip(p)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(theme.ACCENT), 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        p.end()

    def _chip(self, p: QPainter) -> None:
        """ขยาย, with a magnifying glass: that the picture can be pressed has to be seen."""
        font = QFont(self.font())
        font.setBold(True)
        p.setFont(font)
        metrics = QFontMetrics(font)
        high = max(26, metrics.height() + 6)
        wide = metrics.horizontalAdvance("ขยาย") + 40
        box = QRectF(self.width() - wide - 8, self.height() - high - 8, wide, high)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.NAVY) if self.underMouse() else QColor(15, 27, 43, 205))
        p.drawRoundedRect(box, high / 2, high / 2)
        p.setPen(QPen(QColor("white"), 1.8, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        x, y = box.x() + 17, box.center().y() - 1
        p.drawEllipse(QRectF(x - 5.5, y - 5.5, 11, 11))
        for x1, y1, x2, y2 in ((4.2, 4.2, 8, 8), (-2.5, 0, 2.5, 0), (0, -2.5, 0, 2.5)):
            p.drawLine(QRectF(x + x1, y + y1, 0, 0).topLeft(), QRectF(x + x2, y + y2, 0, 0).topLeft())
        p.drawText(box.adjusted(30, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, "ขยาย")

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and self.there and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):  # noqa: N802
        if self.there and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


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
        self.picture.clicked.connect(self.enlarge)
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
        self.empty = QLabel("แตะการ์ดเพื่อดูรูปใหญ่ (กดรูปเพื่อขยายและซูม) และเบิก / รับ / นับ / ขอซื้อ")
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

    def enlarge(self) -> PictureDialog | None:
        return self.pictures.open_big(self.item, self.window()) if self.item is not None else None

    def _photo_note(self) -> None:
        if self.item is None:
            return
        known = self.pictures._known.get(self.pictures.key(self.item))
        if known is None:
            self.note.setText("")
        else:
            doing = "กำลังปรับรูปให้คมชัด…" if known["clear"] == WAIT else CLEARED.get(known["clear"], "")
            self.note.setText(" · ".join(x for x in (known["note"], doing) if x) or
                              ("" if known["path"] else "ยังไม่มีรูป – ถ่ายรูปจริงได้จากมือถือ"))
