"""คู่มือประกอบ PDF: the printed manual a technician takes to the vehicle.

Cover, contents, what to fetch first (tools, bolts, bought parts), then every step: the picture with its numbers, the parts,
what to check, and every fastening point from close by with a box to tick when it is tightened. Drawn page by page: a text
document cannot keep a picture and its words together.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QMarginsF, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen, QPixmap

from ..core import assembly3d as a3
from ..core import fixings, pictures, places, shop_names
from . import theme
from .studio_view import Darkroom, map_picture, picture
from .zooms import Zooms, signature

WIDTH, HEIGHT = 2100.0, 2970.0  # A4 in tenths of a millimetre: the unit of everything below
LEFT, RIGHT, TOP, BOTTOM = 130.0, 1970.0, 210.0, 2810.0
NAVY, INK, GREY, LINE = QColor("#16324F"), QColor("#1E2A3A"), QColor("#5B6675"), QColor("#C9D1DB")
PALE, AMBER, RED, GREEN = QColor("#EEF2F7"), QColor("#A85B00"), QColor("#B4231B"), QColor("#1E7B34")


@dataclass
class Manual:
    """What goes into the book."""

    model: a3.AssemblyModel
    product: str
    job_no: str = ""
    customer: str = ""
    vin: str = ""
    vehicle: str = ""
    cover: QPixmap | None = None  # the finished product
    pictures: dict = field(default_factory=dict)  # step → [(file, the groups numbered in it)], the first of the whole step
    zooms: dict = field(default_factory=dict)  # (step, number of the card) → (zoomed picture, small picture, where)
    cards: dict = field(default_factory=dict)  # step → its fastening points as cards
    done: set = field(default_factory=set)
    torque: dict = field(default_factory=dict)  # fastening point → the torque that was measured, Nm


class _Book:
    """Pages as lists of drawing orders: the contents can then name the page of every step."""

    def __init__(self, title: str):
        self.title = title
        self.pages: list[list] = []
        self.marks: dict = {}  # what → its page
        self.y = 0.0
        self.head = ""
        self._metrics: dict = {}

    # ---- pages
    def page(self, head: str = "") -> None:
        self.head = head
        self.pages.append([])
        self.y = TOP
        if head:
            number = len(self.pages)
            self.order(lambda p: _running(p, self.title, head, number, len(self.pages)))

    def order(self, does) -> None:
        self.pages[-1].append(does)

    def room(self, high: float, more: str = " (ต่อ)") -> bool:
        """A new page when so much does not fit under what is there."""
        if self.y + high <= BOTTOM:
            return False
        self.page(self.head if self.head.endswith(more) else self.head + more)
        return True

    # ---- text
    def font(self, size: float, bold: bool = False) -> QFont:
        f = QFont(theme.app_font())
        f.setPixelSize(round(size))
        f.setBold(bold)
        return f

    def high(self, text: str, width: float, size: float, bold: bool = False) -> float:
        key = (size, bold)
        if key not in self._metrics:
            self._metrics[key] = QFontMetricsF(self.font(size, bold))
        return self._metrics[key].boundingRect(QRectF(0, 0, width, 1e6), int(Qt.TextWordWrap), text).height()

    def write(self, text: str, x: float, y: float, width: float, size: float = 34, bold: bool = False, colour: QColor = INK, flags=Qt.AlignLeft) -> float:
        """Text at a place; returns how high it is."""
        high, font = self.high(text, width, size, bold), self.font(size, bold)

        def draw(p: QPainter) -> None:
            p.setFont(font)
            p.setPen(colour)
            words = str(self.marks.get(text.step, "")) if isinstance(text, _PageOf) else text
            p.drawText(QRectF(x, y, width, high + size), int(Qt.TextWordWrap | flags | Qt.AlignTop), words)

        self.order(draw)
        return high

    def paragraph(self, text: str, size: float = 34, bold: bool = False, colour: QColor = INK, after: float = 14) -> None:
        self.room(self.high(text, RIGHT - LEFT, size, bold))
        self.y += self.write(text, LEFT, self.y, RIGHT - LEFT, size, bold, colour) + after

    def heading(self, text: str, keep: float = 260) -> None:
        """A heading never stands alone at the foot of a page."""
        self.room(70 + keep)
        y = self.y
        self.order(lambda p: p.fillRect(QRectF(LEFT, y + 8, 12, 46), NAVY))
        self.write(text, LEFT + 30, y, RIGHT - LEFT - 30, 42, True, NAVY)
        self.y += 74

    def box(self, x: float, y: float, w: float, h: float, fill: QColor | None = None, edge: QColor | None = LINE, r: float = 14) -> None:
        def draw(p: QPainter) -> None:
            p.setPen(QPen(edge, 2.5) if edge else Qt.NoPen)
            p.setBrush(fill if fill else Qt.NoBrush)
            p.drawRoundedRect(QRectF(x, y, w, h), r, r)

        self.order(draw)

    def tick(self, x: float, y: float, size: float = 38, on: bool = False) -> None:
        def draw(p: QPainter) -> None:
            p.setPen(QPen(INK, 3.5))
            p.setBrush(Qt.white)
            p.drawRect(QRectF(x, y, size, size))
            if on:
                p.setPen(QPen(GREEN, 6))
                p.drawLine(x + size * 0.18, y + size * 0.55, x + size * 0.42, y + size * 0.80)
                p.drawLine(x + size * 0.42, y + size * 0.80, x + size * 0.85, y + size * 0.18)

        self.order(draw)

    def picture(self, pixmap: QPixmap | str, x: float, y: float, w: float, h: float) -> None:
        """As big as fits, in the middle of its place."""
        def draw(p: QPainter) -> None:
            pm = QPixmap(pixmap) if isinstance(pixmap, str) else pixmap
            if pm.isNull():
                return
            f = min(w / pm.width(), h / pm.height())
            p.drawPixmap(QRectF(x + (w - pm.width() * f) / 2, y + (h - pm.height() * f) / 2, pm.width() * f, pm.height() * f), pm, QRectF(pm.rect()))

        self.order(draw)

    def table(self, columns: list[tuple], rows: list[list], size: float = 31, x: float = LEFT, width: float = RIGHT - LEFT) -> None:
        """`columns`: (heading, share of the width, 'l' or 'c'). A cell: text, True / False (a box to tick), or (text, colour);
        a row of one cell goes over the whole width. The heading comes again on every page."""
        whole = sum(c[1] for c in columns)
        wide = [width * c[1] / whole for c in columns]
        pad = 11.0

        def line(cells: list, heading: bool = False) -> float:
            if len(cells) == 1 and len(columns) > 1:
                text, colour = cells[0] if isinstance(cells[0], tuple) else (cells[0], INK)
                return self.high(text, width - 2 * pad, size) + 2 * pad
            return max([self.high(c[0] if isinstance(c, tuple) else c, w - 2 * pad, size, heading) for c, w in zip(cells, wide) if not isinstance(c, bool)] + [size + 6]) + 2 * pad

        def draw_row(cells: list, high: float, fill: QColor | None, heading: bool = False) -> None:
            y, left = self.y, x
            if fill:
                self.order(lambda p: p.fillRect(QRectF(x, y, width, high), fill))
            if len(cells) == 1 and len(columns) > 1:
                text, colour = cells[0] if isinstance(cells[0], tuple) else (cells[0], INK)
                self.write(text, x + pad, y + pad, width - 2 * pad, size, False, colour)
            else:
                for c, w, column in zip(cells, wide, columns):
                    if isinstance(c, bool):
                        self.tick(left + (w - 34) / 2, y + (high - 34) / 2, 34, c)
                    else:
                        text, colour = c if isinstance(c, tuple) else (c, QColor(Qt.white) if heading else INK)
                        self.write(text, left + pad, y + pad, w - 2 * pad, size, heading, colour, Qt.AlignHCenter if heading or column[2] == "c" else Qt.AlignLeft)
                    left += w
            self.order(lambda p: _rule(p, x, y + high, x + width))
            self.y += high

        head = [c[0] for c in columns]
        top = line(head, True)
        first = line(rows[0]) if rows else 0
        self.room(top + first)
        draw_row(head, top, NAVY, True)
        for n, cells in enumerate(rows):
            high = line(cells)
            if self.room(high):
                draw_row(head, top, NAVY, True)
            draw_row(cells, high, PALE if n % 2 else None)
        self.y += 24

    def write_file(self, path: str | Path) -> int:
        writer = QPdfWriter(str(path))
        writer.setPageSize(QPageSize(QPageSize.A4))
        writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)
        writer.setResolution(200)
        writer.setCreator("RRS Part List Studio")
        writer.setTitle(self.title)
        painter = QPainter(writer)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        scale = writer.width() / WIDTH
        for n, page in enumerate(self.pages):
            if n:
                writer.newPage()
            painter.save()
            painter.scale(scale, scale)
            for does in page:
                painter.save()
                does(painter)
                painter.restore()
            painter.restore()
        painter.end()
        return len(self.pages)


def _rule(p: QPainter, x0: float, y: float, x1: float) -> None:
    p.setPen(QPen(LINE, 2))
    p.drawLine(x0, y, x1, y)


def _running(p: QPainter, title: str, head: str, number: int, count: int) -> None:
    """The head and the foot of a page."""
    font = QFont(theme.app_font())
    p.fillRect(QRectF(0, 0, WIDTH, 150), NAVY)
    font.setPixelSize(46)
    font.setBold(True)
    p.setFont(font)
    p.setPen(Qt.white)
    p.drawText(QRectF(LEFT, 0, RIGHT - LEFT - 330, 150), int(Qt.AlignVCenter | Qt.AlignLeft | Qt.TextWordWrap), head)
    font.setPixelSize(30)
    font.setBold(False)
    p.setFont(font)
    p.drawText(QRectF(RIGHT - 320, 0, 320, 150), int(Qt.AlignVCenter | Qt.AlignRight), f"หน้า {number} / {count}")
    _rule(p, LEFT, 2850, RIGHT)
    p.setPen(GREY)
    p.drawText(QRectF(LEFT, 2858, RIGHT - LEFT, 60), int(Qt.AlignVCenter | Qt.AlignLeft), title)
    p.drawText(QRectF(LEFT, 2858, RIGHT - LEFT, 60), int(Qt.AlignVCenter | Qt.AlignRight), "RRS Part List Studio")


# --------------------------------------------------------------------------- its photographs
COVER = pictures.Card("cover")
COVER_SIZE = (1500, 940)


def cards_of(model: a3.AssemblyModel) -> dict[int, list[pictures.Card]]:
    """step → its fastening points."""
    shown = {p.id for p in model.parts}
    out = {n: [c for c in pictures.cards_of_step(model, n, shown) if c.what == "point"] for n in range(1, len(model.steps) + 1)}
    return {n: cards for n, cards in out.items() if cards}


class Photographer(QObject):
    """Has the zoomed pictures of all fastening points made, and the one for the cover, one after the other in the
    background. What was made once is there at once the next time."""

    moved = Signal(int, int)  # so many are done, of so many
    finished = Signal(bool)  # all are there (False: stopped)

    def __init__(self, parent, model: a3.AssemblyModel, kept: Zooms):
        super().__init__(parent)
        self.model, self.kept, self.sign = model, kept, signature(model)
        self.cards = cards_of(model)
        self.zooms: dict = {}  # (step, number) → (zoomed, small, where)
        self.cover: QPixmap | None = None
        self.left: list[tuple] = []
        for n, cards in self.cards.items():
            if "จิ๊ก" in model.steps[n - 1].phase:
                continue  # holes of the welding jig: named, but nobody needs them from close by
            for k, card in enumerate(cards):
                got = kept.get(Zooms.key(model, self.sign, card))
                if got:
                    self.zooms[n, k] = got
                else:
                    self.left.append((n, k, card))
        got = kept.get(Zooms.key(model, self.sign, COVER))
        if got:
            self.cover = got[0]
        else:
            self.left.append((0, 0, COVER))
        self.count = len(self.left)
        self._scenery: places.Scenery | None = None
        self._room = Darkroom(self, quiet=True)
        self._room.ready.connect(self._made)
        self._room.failed.connect(lambda _key, _message: self._next())

    def seconds(self) -> int:
        """About how long it will take."""
        return sum(25 if c is COVER else 3 for _n, _k, c in self.left)

    def start(self) -> None:
        self._next()

    def stop(self) -> None:
        self.left = []
        self.count = -1

    def _next(self) -> None:
        if self.count < 0:
            self.finished.emit(False)
            return
        self.moved.emit(self.count - len(self.left), self.count)
        if not self.left:
            self.finished.emit(True)
            return
        n, k, card = self.left.pop(0)
        size = COVER_SIZE if card is COVER else places.THUMB
        self._room.ask((n, k, card), lambda: self._scene(card), *size)

    def _scene(self, card: pictures.Card) -> pictures.Scene:
        if card is COVER:
            parts = [(p, 0.0) for p in self.model.parts if not (p.step == 0 and places.CAB in p.name)]
            return pictures.of_view(parts, 38.0, 20.0, "", self.model.paint)
        if self._scenery is None:
            self._scenery = places.Scenery(self.model)
        return self._scenery.of_card(card) or pictures.Scene(cards=None)

    def _made(self, key, scene, shot) -> None:
        n, k, card = key
        small = map_picture(scene.map) if scene.map else QPixmap()
        got = (picture(scene, shot, bare=True), small, scene.words)
        self.kept.put(Zooms.key(self.model, self.sign, card), *got)
        if card is COVER:
            self.cover = got[0]
        else:
            self.zooms[n, k] = got
        self._next()


# --------------------------------------------------------------------------- the book
def write_manual(m: Manual, path: str | Path) -> int:
    """Returns the number of pages."""
    book = _Book(f"คู่มือการประกอบและติดตั้ง – {m.product}" + (f" · งาน {m.job_no}" if m.job_no else ""))
    _cover(book, m)
    _contents(book, m)
    _to_fetch(book, m)
    for n in range(1, len(m.model.steps) + 1):
        _step(book, m, n)
    _sign_off(book, m)
    return book.write_file(path)


def _cover(b: _Book, m: Manual) -> None:
    b.page()
    points = fixings.fixings(m.model)
    sure = sum(bool(p.fix["confirmed"]) for p in points)
    b.order(lambda p: p.fillRect(QRectF(0, 0, WIDTH, 560), NAVY))
    b.write("RRS", LEFT, 90, 900, 64, True, QColor("#F28C28"))
    b.write("คู่มือการประกอบและติดตั้ง", LEFT, 185, RIGHT - LEFT, 96, True, QColor(Qt.white))
    b.write(m.product, LEFT, 330, RIGHT - LEFT, 52, True, QColor(Qt.white))
    b.write(f"บน {m.vehicle or 'Ford Ranger Super Duty'}", LEFT, 415, RIGHT - LEFT, 38, False, QColor("#C7D6E8"))
    if m.cover is not None and not m.cover.isNull():
        b.picture(m.cover, 0, 560, WIDTH, WIDTH * m.cover.height() / m.cover.width())
        b.y = 560 + WIDTH * m.cover.height() / m.cover.width() + 60
    else:
        b.y = 640
    y, wide = b.y, (RIGHT - LEFT - 60) / 4
    real = sum(p.step > 0 and not p.fix for p in m.model.parts)
    for k, (number, what) in enumerate(((f"{len(m.model.steps)}", "ขั้นประกอบ"), (f"{real:,}", "ชิ้นส่วน"), (f"{len(points):,}", "จุดยึด น็อต โบลต์ สกรู"), (f"{sure:,}", "จุดที่ยืนยันสเปกแล้ว"))):
        x = LEFT + k * (wide + 20)
        b.box(x, y, wide, 170, PALE, None)
        b.write(number, x, y + 22, wide, 68, True, NAVY, Qt.AlignHCenter)
        b.write(what, x, y + 112, wide, 30, False, GREY, Qt.AlignHCenter)
    b.y = y + 210
    b.table([("งาน / SO", 2, "l"), ("ลูกค้า", 3, "l"), ("VIN", 3, "l"), ("พิมพ์เมื่อ", 2, "l")],
            [[m.job_no or " ", m.customer or " ", m.vin or " ", time.strftime("%d/%m/%Y")]], 34)
    if len(points) > sure:
        b.y += 6
        b.y += b.write(f"⚠ น็อต โบลต์ สกรู {len(points) - sure:,} จุดเป็นข้อเสนอจากรูในแบบ ยังรอ RRS ยืนยัน – จุดเหล่านั้นมีคำว่า “รอยืนยัน” กำกับในเล่ม", LEFT, b.y, RIGHT - LEFT, 33, True, AMBER)


def _contents(b: _Book, m: Manual) -> None:
    b.page("สารบัญขั้นตอน")
    rows, phase = [], None
    for n, s in enumerate(m.model.steps, 1):
        if s.phase != phase:
            phase = s.phase
            if phase:
                rows.append([(phase, NAVY)])
        parts = [p for p in m.model.parts_of_step(n) if not p.fix]
        points = [p for p in m.model.parts_of_step(n) if p.fix]
        rows.append([n in m.done, str(n), s.title, f"{len(parts):,}" if parts else "–", f"{len(points):,}" if points else "–", _PageOf(n)])
    b.table([("เสร็จ", 1, "c"), ("ขั้น", 1, "c"), ("งาน", 9, "l"), ("ชิ้น", 1.2, "c"), ("จุดยึด", 1.3, "c"), ("หน้า", 1.1, "c")], rows, 33)


class _PageOf(str):
    """The page of a step, known only when the whole book is laid out: put in when the page is drawn."""

    def __new__(cls, step: int):
        self = super().__new__(cls, "00")
        self.step = step
        return self


def _to_fetch(b: _Book, m: Manual) -> None:
    b.page("เตรียมก่อนเริ่มงาน")
    tools: dict[str, list[int]] = {}
    for n, s in enumerate(m.model.steps, 1):
        for t in re.split(r"\s*[·,/]\s*|\s{2,}|(?<=[ก-๙\)])\s(?=[ก-๙])", s.tools):
            if t.strip():
                tools.setdefault(t.strip(), []).append(n)
    if tools:
        b.heading("เครื่องมือทั้งคัน")
        names = list(tools)
        half = -(-len(names) // 2)
        rows = [[False, names[i], _steps(tools[names[i]]), *( [False, names[i + half], _steps(tools[names[i + half]])] if i + half < len(names) else ["", "", ""])] for i in range(half)]
        b.table([("", 0.6, "c"), ("เครื่องมือ", 4, "l"), ("ใช้ในขั้น", 2.4, "l")] * 2, rows)
    spanners = shop_names.tools_text(m.model.parts)
    if spanners:
        b.paragraph(f"ประแจและแอลที่น็อตในเล่มนี้ใช้: {spanners}", 34, True, NAVY)
    bolts: dict[tuple, list[int]] = {}
    called: dict[tuple, str] = {}
    for fix, ps in fixings.lines(m.model):
        key = (fix["kind"], fix["size"], fix["length"], fix.get("grade", ""))
        got = bolts.setdefault(key, [0, 0])
        called[key] = shop_names.call_of(ps[0])
        got[0] += len(ps)
        got[1] += len(ps) if fix["confirmed"] else 0
    if bolts:
        b.heading("น็อต โบลต์ สกรู ที่ต้องเบิกทั้งคัน")
        order = sorted(bolts, key=lambda k: (fixings.KINDS.index(k[0]) if k[0] in fixings.KINDS else 9, float(k[1].strip("MØ") or 0), k[2]))
        washers = {"โบลต์": "แหวน 2 + น็อตล็อก 1 ต่อจุด", fixings.SUNK: "แหวน 1 + น็อตล็อก 1 ต่อจุด"}
        b.table([("เบิกแล้ว", 1.1, "c"), ("รายการ", 2.7, "l"), ("ช่างเรียก", 4.4, "l"), ("เกรด", 0.9, "c"), ("จำนวน", 1.1, "c"), ("ใช้คู่กับ", 3.4, "l"), ("สถานะ", 1.5, "c")],
                [[False, f"{k[0]} {k[1]}×{k[2]}", called[k] or "–", k[3] or "–", f"{bolts[k][0]:,}", washers.get(k[0], "–"),
                  (fixings.CONFIRMED, GREEN) if bolts[k][1] == bolts[k][0] else (fixings.WAITING if not bolts[k][1] else f"ยืนยัน {bolts[k][1]}/{bolts[k][0]}", AMBER)] for k in order])
    items = [(n, i) for n, s in enumerate(m.model.steps, 1) for i in s.items]
    if items:
        b.heading("ชิ้นซื้อสำเร็จ (ไม่มีในแบบ CAD)")
        b.table([("พร้อม", 1, "c"), ("รายการ", 7, "l"), ("จำนวน", 1.4, "c"), ("ขั้น", 1, "c")], [[False, i["name"], str(i.get("qty", "") or "ระบุ"), str(n)] for n, i in items])


def _steps(numbers: list[int]) -> str:
    return ", ".join(map(str, numbers)) if len(numbers) < 7 else f"{len(numbers)} ขั้น"


def _step(b: _Book, m: Manual, n: int) -> None:
    s, model = m.model.steps[n - 1], m.model
    b.page(f"ขั้นที่ {n} / {len(model.steps)} – {s.title}")
    b.marks[n] = len(b.pages)
    if s.phase:
        b.y += b.write(s.phase, LEFT, b.y - 34, RIGHT - LEFT, 32, True, GREY) - 34 + 8
    shots = m.pictures.get(n, [])
    if shots:
        high = (RIGHT - LEFT) * 0.60
        b.box(LEFT, b.y, RIGHT - LEFT, high, None)
        b.picture(shots[0][0], LEFT + 3, b.y + 3, RIGHT - LEFT - 6, high - 6)
        b.y += high + 24
    if s.detail:
        b.paragraph(s.detail, 36)
    facts = [(what, text, colour) for what, text, colour in (("แรงขัน", s.torque, NAVY), ("เครื่องมือ", s.tools, INK), ("เบอร์ประแจ", shop_names.tools_text(model.parts_of_step(n)), INK), ("จุดตรวจ", s.check, INK),
                                                             ("ระวัง", s.warning, RED), ("อ้างอิง", f"Ford BEMM {s.ref}" if s.ref else "", GREY)) if text]
    if facts:
        highs = [b.high(text, RIGHT - LEFT - 260, 33, what in ("แรงขัน", "ระวัง")) + 12 for what, text, _c in facts]
        b.room(sum(highs) + 28)
        b.box(LEFT, b.y, RIGHT - LEFT, sum(highs) + 24, PALE, None)
        y = b.y + 14
        for (what, text, colour), high in zip(facts, highs):
            b.write(what, LEFT + 24, y, 190, 33, True, colour if what == "ระวัง" else NAVY)
            b.write(text, LEFT + 230, y, RIGHT - LEFT - 260, 33, what in ("แรงขัน", "ระวัง"), colour)
            y += high
        b.y = y + 34
    plan = a3.step_plan(model, n)
    if plan is None:
        lines = [x for x in model.bom(n) if x.group != fixings.GROUP]  # those have pictures of their own below
        if lines or s.items:
            b.heading("ชิ้นส่วนของขั้นนี้")
            _parts(b, lines, s)
    else:
        b.heading(f"ชิ้นส่วนของขั้นนี้ – {len(plan.groups)} กลุ่ม")
        for file, groups in shots[1:] or [("", list(plan.groups))]:
            groups = [g for g in groups if g != fixings.GROUP]
            if not groups:
                continue
            high = 0.0
            if file:
                high = (RIGHT - LEFT) * 0.46
                b.room(high + 220)
                b.box(LEFT, b.y, RIGHT - LEFT, high, None)
                b.picture(file, LEFT + 3, b.y + 3, RIGHT - LEFT - 6, high - 6)
                b.y += high + 18
            rows = []
            for g in groups:
                rows.append([(f"■ {g} – {plan.pieces[g]} ชิ้น", QColor(plan.colour[g]).darker(125))])
                rows += [_row(x) for x in plan.of_group[g]]
            b.table(PART_COLUMNS, rows)
        if s.items:
            _parts(b, [], s)
    _points(b, m, n)
    b.room(150)
    y = b.y + 6
    b.tick(LEFT, y, 46, n in m.done)
    b.write("ทำขั้นนี้เสร็จ และตรวจแล้ว", LEFT + 66, y, 700, 36, True)
    b.write("ผู้ทำ _________________  ผู้ตรวจ _________________  วันที่ ___ /___ /_____", LEFT + 560, y + 4, RIGHT - LEFT - 560, 30, False, GREY, Qt.AlignRight)
    b.y = y + 80


PART_COLUMNS = [("#", 0.8, "c"), ("ชิ้นส่วน", 6, "l"), ("ขนาด (มม.)", 3.4, "l"), ("Part No.", 1.8, "l"), ("จำนวน", 1.1, "c")]


def _row(x) -> list:
    return [str(x.no), x.name + (f"\nช่างเรียก: {x.call}" if x.call else ""), x.size, x.part_no, str(x.qty)]


def _parts(b: _Book, lines: list, s: a3.Step) -> None:
    rows = [_row(x) for x in lines]
    if s.items:
        rows.append([("ชิ้นซื้อสำเร็จ (ไม่มีแบบ CAD)", AMBER)])
        rows += [["ซ", i["name"], "", "", str(i.get("qty", "") or "ระบุ")] for i in s.items]
    b.table(PART_COLUMNS, rows)


def _points(b: _Book, m: Manual, n: int) -> None:
    """Every kind of fastening point from close by, three beside one another, each with its box to tick."""
    cards = m.cards.get(n) or []
    if not cards:
        return
    plan = a3.step_plan(m.model, n)
    gap, across = 26.0, 3
    wide = (RIGHT - LEFT - gap * (across - 1)) / across
    cells = []
    for k, card in enumerate(cards):
        zoom, small, where = m.zooms.get((n, k), (None, None, ""))
        first, _, rest = card.words.partition("\n")
        point = m.model.part(card.ids[0])
        fix, no = point.fix, plan.no_of.get(point.id) if plan else m.model.bom_no(point)
        first = f"{no}.  {first}" if no else first  # the number it has in the picture of the step
        rest = "\n".join(x for x in (f"ช่างเรียก: {card.call}" if card.call else "", rest) if x)
        top = wide * 0.62 if zoom is not None and not zoom.isNull() else 0.0
        beside = 0.36 * wide if top and small is not None and not small.isNull() else 0.0
        words = wide - 32 - (beside + 14 if beside else 0)
        high = max(b.high(first, words, 31, True) + b.high(where, words, 26) if where else b.high(first, words, 31, True), beside * 0.65 if beside else 0)
        low = b.high(rest, wide - 32, 26)
        warn = b.high("⚠ " + fix["warn"], wide - 32, 25) if fix["warn"] and not fix["confirmed"] else 0
        cells.append((card, zoom, small, where, first, rest, fix, top, beside, high, low, warn, top + high + low + warn + 150))
    b.heading(f"จุดยึดของขั้นนี้ – {len(cards)} แบบ", max(c[-1] for c in cells[:across]) + 10)
    for i in range(0, len(cells), across):
        row = cells[i:i + across]
        tall = max(c[-1] for c in row)
        b.room(tall + 10)
        y0 = b.y
        for k, (card, zoom, small, where, first, rest, fix, top, beside, high, low, warn, _tall) in enumerate(row):
            x, y = LEFT + k * (wide + gap), y0
            b.box(x, y, wide, tall, None)
            if top:
                b.picture(zoom, x + 4, y + 4, wide - 8, top - 4)
            y += top + 12
            if beside:
                b.picture(small, x + 14, y, beside, beside * 0.65)
            left = x + 16 + (beside + 14 if beside else 0)
            words = wide - 32 - (beside + 14 if beside else 0)
            at = y + b.write(first, left, y, words, 31, True)
            if where:
                b.write(where, left, at, words, 26, False, GREY)
            y += high + 8
            y += b.write(rest, x + 16, y, wide - 32, 26, False, INK if fix["confirmed"] else AMBER) + 6
            if warn:
                y += b.write("⚠ " + fix["warn"], x + 16, y, wide - 32, 25, False, RED) + 4
            foot = y0 + tall - 62
            b.tick(x + 16, foot, 36)
            torque = fixings.torque_text(fix)
            got = [m.torque[i] for i in card.ids if i in m.torque]
            read = f"   วัดได้ {min(got):g}" + (f"–{max(got):g}" if max(got) > min(got) else "") + f" Nm ({len(got)}/{len(card.ids)})" if got else "   วัดได้ ______ Nm" if torque else ""
            b.write(f"ครบ {len(card.ids)} จุด" + read, x + 64, foot - 1, wide - 80, 29, True)
        b.y = y0 + tall + gap


def _sign_off(b: _Book, m: Manual) -> None:
    b.page("ตรวจรับงาน")
    b.paragraph("ผู้ตรวจไล่ตามรายการนี้ก่อนส่งมอบ – ค่าที่วัดและผลตรวจตามคู่มือ Ford อยู่ใน “ใบขั้นตอน PDF” ของงานเดียวกัน", 34)
    b.table([("ผ่าน", 1, "c"), ("รายการตรวจ", 9, "l"), ("หมายเหตุ", 4, "l")],
            [[False, text, " "] for text in (
                "ชิ้นส่วนครบทุกขั้น ไม่มีชิ้นเหลือ", "จุดยึดขันครบทุกจุด มีรอยปากกาทำเครื่องหมาย", "จุดที่ “รอยืนยัน” ได้รับการยืนยันสเปกจาก RRS แล้ว",
                "ผิวสี รอยเชื่อม ขอบคม ซีล เรียบร้อย", "ฝา ประตู กลอน บานพับ เปิด–ปิด ล็อกได้ทุกบาน", "ไฟทุกดวง ป้ายทะเบียน กล้องถอย ทำงาน", "ถ่ายรูปงานเสร็จครบ 4 มุม")], 35)
    b.y += 40
    wide = (RIGHT - LEFT - 60) / 3
    for k, who in enumerate(("ผู้ประกอบ", "ผู้ตรวจสอบ", "ผู้รับมอบ")):
        x = LEFT + k * (wide + 30)
        b.box(x, b.y, wide, 330, None)
        b.write(who, x, b.y + 20, wide, 36, True, NAVY, Qt.AlignHCenter)
        b.write("ลงชื่อ ____________________", x + 30, b.y + 170, wide - 60, 32, False, GREY)
        b.write("วันที่ ____ /____ /________", x + 30, b.y + 245, wide - 60, 32, False, GREY)
