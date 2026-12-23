"""What a part of a steel truck bed looks like when there is no drawing of it: bodies built from its name and sizes.

    Ask (code, name, spec, thickness) ─► find_shape(name) ─► the shape's function ─► Built (bodies + what was assumed)

A shape is chosen by the words of the name, the first registered one that fits: put the narrow ones first. Sizes come from
the name, then the code (209 = 209 cm, 2.50 = 2.50 m, 3นิ้ว, 5มม.); what is not written there is the usual size of such a
part and is told in Thai in `assumed`. A name that does not tell a shape gets none: a wrong picture is worse than none.
Frames are here, the parts of the body and raw material in part_shapes_body.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .solid import Mesh, circle, polygon, profile, rect, slot, weld

INCH = 25.4
_UNITS = {"มม": 1.0, "มิล": 1.0, "mm": 1.0, "ซม": 10.0, "cm": 10.0, "นิ้ว": INCH, '"': INCH, "หุน": INCH / 8,
          "ฟุต": 304.8, "เมตร": 1000.0}
_NUMBER = re.compile(r'(\d+(?:\.\d+)?)\s*(มม|มิล|mm|ซม|cm|นิ้ว|"|หุน|ฟุต|เมตร)?', re.I)
_SPELLING = (("คัตชี", "คัดซี"), ("คัตซี", "คัดซี"), ("คัสซี", "คัดซี"), ("แชสซี", "คัดซี"), ("บังโครน", "บังโคลน"),
             ("ล็อก", "ล็อค"), ("บู้ช", "บู๊ช"), ("บุช", "บู๊ช"), ("บูช", "บู๊ช"), ("ทะเปียน", "ทะเบียน"), ("น๊อต", "น็อต"), ("แป๊ป", "แป๊บ"))


def plain(name: str) -> str:
    """The name without blanks, in one spelling and small letters."""
    text = re.sub(r"\s+", "", name or "").lower()
    for a, b in _SPELLING:
        text = text.replace(a, b)
    return text


@dataclass
class Ask:
    """What is known of the part, and what its shape read or assumed on the way (`read`, `assumed`: Thai)."""

    code: str = ""
    name: str = ""
    spec: str = ""
    thickness: float = 0.0
    read: list[str] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return plain(self.name)

    @property
    def right(self) -> bool:
        """The right-hand part (ขวา); the shapes are drawn as the left one."""
        if "ขวา" in self.name or "ซ้าย" in self.name:
            return "ขวา" in self.name
        return "R" in re.split(r"[-_ ]", self.code.upper())[3:]

    @property
    def flat_bed(self) -> bool:
        return "พื้นเรียบ" in self.text

    def _numbers(self) -> list[tuple[float, float]]:
        """(number, unit in mm or 0), those of the name before those of the code."""
        out = []
        for text in (self.name, self.spec):
            for m in _NUMBER.finditer(text):
                out.append((float(m.group(1)), _UNITS.get((m.group(2) or "").lower(), 0.0)))
        variant = "-".join(re.split(r"-", self.code)[3:])
        variant = re.sub(r"(?<!\d)(\d{2,3})-5(?!\d)", r"\1.5", variant)  # 51-5 = 51.5
        variant = re.sub(r"(?<!\d)([1-4])-(\d0)(?!\d)", r"\1.\2", variant)  # 2-50 = 2.50
        return out + [(float(x), 0.0) for x in re.findall(r"\d+(?:\.\d+)?", variant)]

    def size(self, label: str, default: float, low: float, high: float) -> float:
        """The first size of the name or the code between low and high mm (a number without a unit is cm, or m below
        10), else the usual one."""
        for n, unit in self._numbers():
            mm = n * unit if unit else n * 1000 if n < 10 else n * 10
            if low <= mm <= high:
                self.read.append(f"{label} {_cm(mm)}")
                return mm
        self.guess(label, default)
        return default

    def guess(self, label: str, *mm: float) -> None:
        self.assumed.append(f"{label} {' × '.join(_cm(v) for v in mm)} (ขนาดโดยประมาณ)")

    def t(self, usual: float) -> float:
        """The thickness: of the part, else in its name, else the usual one."""
        found = re.search(r"(?:หนา|t)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:มม|มิล|mm)", self.name + " " + self.spec, re.I)
        t = self.thickness or (float(found.group(1) or found.group(2)) if found else 0.0)
        if 0.3 <= t <= 60:
            self.read.append(f"หนา {t:g} มม.")
            return t
        self.assumed.append(f"ความหนา {usual:g} มม. (ที่ใช้กับชิ้นส่วนแบบนี้)")
        return usual


def _cm(mm: float) -> str:
    return f"{mm / 10:g} ซม." if mm >= 100 else f"{mm:g} มม."


@dataclass
class Built:
    parts: list[tuple[Mesh, str]]  # (body, finish: mill steel machined zinc paint olive stainless alu checker mesh weld …)
    title: str = ""  # Thai: the shape that was used
    t: float = 0.0
    material: str = ""  # when it is not steel: AL, SUS304


@dataclass
class Shape:
    words: re.Pattern
    build: Callable[[Ask], Built]
    title: str
    sided: bool
    raw: bool  # material as it is bought


SHAPES: list[Shape] = []
_RAW = re.compile(r"^(fb|เหล็ก(แผ่น|เพลา|แบน|กล่อง(ท่อ|ดำ|ไม้ขีด|สี่|\d)|ราง(พับ|น้ำ|wf|รถไฟ\d)|ฉาก\d|แป๊บ|สี่เหลี่ยม|เส้น|ท่อ)|ท่อ|แป๊บ"
                  r"|แผ่น(อลู|สแตน|เหล็ก)|สแตนเลส(กล่อง|แผ่น|ท่อ)|ตะแกรง)")


def shape(words: str, title: str, sided: bool = False, raw: bool = False):
    """Registers the function for names in which `words` (a pattern on plain(name)) is found. sided: the right-hand part
    is the mirror image. raw: for material only, whose name often tells in brackets what it is bought for."""
    def add(build):
        SHAPES.append(Shape(re.compile(words), build, title, sided, raw))
        return build
    return add


def find_shape(name: str) -> Shape | None:
    text = plain(name)
    if not text:
        return None
    raw = bool(_RAW.search(text))
    return next((s for s in SHAPES if s.raw == raw and s.words.search(text)), None)


def build(ask: Ask) -> Built | None:
    """The bodies of the part standing on the floor round the origin, or None when its name tells no shape."""
    found = find_shape(ask.name)
    if found is None:
        return None
    out = found.build(ask)
    out.title = out.title or found.title
    if found.sided and ask.right:
        out.parts = [(m.mirrored("x"), finish) for m, finish in out.parts]
    out.parts = on_floor(out.parts)
    return out


def on_floor(parts: list[tuple[Mesh, str]]) -> list[tuple[Mesh, str]]:
    parts = [(m, f) for m, f in parts if m.f]
    if not parts:
        return parts
    boxes = [m.bbox() for m, _f in parts]
    lo = [min(b[0][i] for b in boxes) for i in range(3)]
    hi = [max(b[1][i] for b in boxes) for i in range(3)]
    dx, dy = -(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2
    return [(m.moved(dx, dy, -lo[2]), f) for m, f in parts]


# ---- pieces the shapes share ----------------------------------------------------------------------------------------

def rail(length: float, web: float, flange: float, t: float, holes=(), side_holes=(), tongue: float = 0.0,
         up: bool = False) -> Mesh:
    """A pressed channel. holes: loops in the web (x from its middle), side_holes: in both flanges; tongue: how far the
    web sticks out of the flanges at both ends, its corners cut. up: lying on its web, open side up."""
    cuts = [(1, loop) for loop in holes] + [(i, loop) for i in (0, 2) for loop in side_holes]
    ends = None
    if tongue:
        c, x, y = min(tongue, web * 0.2), length / 2, web / 2
        for sx in (-1, 1):
            for sy in (-1, 1):
                cuts.append((1, [(sx * (x + 1), sy * (y - c)), (sx * (x + 1), sy * (y + 1)), (sx * (x - c), sy * (y + 1)),
                                 (sx * (x - c), sy * (y - 0.3 * c))]))
        ends = ((tongue, 0, tongue), (tongue, 0, tongue))
    mesh = profile([flange, web, flange], 90, length, t, cuts=cuts, ends=ends)
    return mesh if up else mesh.turned("x", 180)


def both(x: float, loop_at) -> list:
    """The same loop at -x and +x."""
    return [loop_at(-x), loop_at(x)]


def row(start: float, stop: float, count: int) -> list[float]:
    return [start + (stop - start) * i / (count - 1) for i in range(count)] if count > 1 else [(start + stop) / 2]


def chain(length: float, y: float = 0.0, d: float = 16.0, long: float = 45.0, wide: float = 7.0) -> list:
    """Round holes and long slots in turn: the row along the middle of the cross members."""
    n = max(3, int(length // 75))
    n += 1 - n % 2
    return [circle(d, x, y) if i % 2 == 0 else slot(long, wide, x, y) for i, x in enumerate(row(-length / 2, length / 2, n))]


# ---- frames ---------------------------------------------------------------------------------------------------------

def _side_holes(length: float, web: float, fine: bool = True) -> list:
    """The hole pattern of a side member, repeated along it (bolt slots for every length of chassis)."""
    out = []
    n = max(3, round(length / 420))
    for x in row(-length / 2 + 190, length / 2 - 190, n):
        for y in (-web * 0.27, web * 0.27):
            out += [slot(34, 11, x, y), circle(9, x - 60, y), circle(9, x + 60, y), slot(20, 5, x + 105, y)][: 4 if fine else 1]
    return out


@shape(r"^(?!.*(ข้าง|หน้า|ท้าย|หลัง|กลาง|ราง(?!รถไฟ)|ซับ|เสริม|รอง|ยึด|แผ่น|บู๊ช|ฉาก)).*เฟรม(บน|ล่าง)", "เฟรมประกอบจากเหล็กพับรูปตัวยู")
def whole_frame(ask: Ask) -> Built:
    """The welded frame lying on its back: side members, cross members, short bones at both sides of the upper one."""
    upper = "เฟรมบน" in ask.text
    length = ask.size("ยาว", 2200, 1800, 2900)
    t = 4.0
    parts: list[tuple[Mesh, str]] = []
    if upper:
        width, web, inner = 1640.0, 100.0, 900.0
    else:
        width, web, inner = 1000.0, 120.0, 1000.0
    ask.guess("กว้าง", width)
    ask.assumed.append(f"หน้าตัดเหล็กเฟรมสูง {_cm(web)} หนา {t:g} มม. และจำนวนคานขวางตามแบบที่พบบ่อย")

    def member(size: float, holes=(), lie: str = "x") -> Mesh:
        m = rail(size, web, 48, t, holes, up=True).turned("x", 90)  # standing on its flanges' edge, web outward
        return m.turned("z", 90) if lie == "y" else m

    for side in (-1, 1):
        m = member(length, _side_holes(length, web, fine=False))
        parts.append((m.turned("z", 180 if side < 0 else 0).moved(dy=side * inner / 2), "mill"))
    name_holes = [slot(26, 8, x, 0) for x in row(-150, 150, 8)]
    for side in (-1, 1):
        across = rail(width if upper else inner, web, 48, t, name_holes, up=True)
        parts.append((across.turned("x", 90).turned("z", 90 if side < 0 else -90).moved(dx=side * (length / 2 + t)), "mill"))
    crossings = row(-length * 0.22, length * 0.34, 3) if upper else [length * 0.16]
    for x in crossings:
        for face in (-1, 1):
            m = rail(inner - 2 * t, web - 4, 40, t, chain(inner * 0.5), up=True).turned("x", 90)
            parts.append((m.turned("z", 90 * face).moved(dx=x + face * 24), "mill"))
    stops = [-length / 2, *sorted(crossings), length / 2]
    for y in row(-inner * 0.25, inner * 0.25, 3 if upper else 2):
        for a, b in zip(stops, stops[1:]):
            size = b - a - (30 if a == stops[0] else 60) - (0 if b != stops[-1] else -26)
            if size > 80:
                parts.append((rail(size, 60, 40, t).moved(dx=(a + b) / 2, dy=y, dz=web / 2 - 2), "mill"))
    if upper:
        size = (width - inner) / 2 - t
        for x in row(-length * 0.32, length * 0.34, 4):
            for side in (-1, 1):
                m = rail(size, web * 0.75, 40, t, [circle(24, size * k, 0) for k in (-0.25, 0.2)], up=True)
                m = m.turned("x", 90).turned("z", 90)
                parts.append((m.moved(dx=x, dy=side * (inner / 2 + t + size / 2), dz=8), "mill"))
    beads = []
    for x in (-length / 2, length / 2):
        for side in (-1, 1):
            s = -1 if x > 0 else 1
            beads.append(weld((x + s * 3, side * (inner / 2 - 6), web / 2 - 1), (x + s * 3, side * (inner / 2 - 46), web / 2 - 1), 6))
    parts += [(b, "weld") for b in beads]
    return Built(parts, t=t)


@shape(r"ข้างเฟรม", "คานข้างเฟรม เหล็กพับรูปตัวยู")
def side_member(ask: Ask) -> Built:
    lower = "ล่าง" in ask.text
    length = ask.size("ยาว", 2200, 1800, 2900)
    t = ask.t(4)
    web = 130.0 if ask.flat_bed else 125.0
    ask.guess("หน้าตัดตัวยู", web, 45)
    if ask.flat_bed:  # plain, its underside rising toward the front
        cut = [(length / 2 - 420, web / 2 + 1), (length / 2 + 1, web / 2 + 1), (length / 2 + 1, web / 2 - 45)]
        return Built([(profile([45, web], 90, length, t, cuts=[(1, cut), (1, slot(40, 12, -length * 0.2, 10)),
                                                                (1, circle(14, length * 0.12, 0))]).turned("x", 180), "mill")],
                     "คานข้างเฟรมพื้นเรียบ", t)
    holes = _side_holes(length - (240 if lower else 0), web)
    if lower:  # its rear end is cut slanted and carries the hole of the hinge
        x, y = length / 2, web / 2
        holes.append([(x - web * 0.8, -y - 1), (x + 1, -y - 1), (x + 1, y * 0.4)])
        holes.append(circle(44, x - 62, y * 0.3))
        mesh = profile([45, web, 45], 90, length, t, cuts=[(1, h) for h in holes], ends=(None, (web * 0.8, 0, 6)))
        return Built([(mesh.turned("x", 180), "mill")], t=t)
    return Built([(rail(length, web, 45, t, holes, tongue=26), "mill")], t=t)


@shape(r"กระดูกข้าง", "กระดูกข้าง เหล็กพับรูปตัวยูเจาะรูเบาน้ำหนัก", sided=True)
def side_bone(ask: Ask) -> Built:
    t = ask.t(4)
    length, web, flange = 500.0, 100.0, 50.0
    ask.guess("ยาว × กว้าง × สูง", length, web, flange)
    x, y = length / 2, web / 2
    holes = [circle(34, -160), circle(34, 8), circle(34, 172), slot(74, 7, -78), slot(74, 7, 88), circle(9, 226, 14)]
    for a, b in ((-0.55, -0.12), (0.12, 0.55)):  # the tooth at the end that meets the side member
        holes.append([(-x - 1, y * a), (-x + 9, y * a + 4), (-x + 9, y * b - 4), (-x - 1, y * b)])
    side = [slot(18, 8, -120, 0), slot(18, 8, 130, 0)]
    return Built([(rail(length, web, flange, t, holes, side), "mill")], t=t)


@shape(r"กระดูกฝาท้าย", "กระดูกฝาท้าย เหล็กพับรางตื้น ปลายสอบ")
def gate_bone(ask: Ask) -> Built:
    t = ask.t(2.5)
    ask.guess("ยาว × กว้าง", 340, 95)
    return Built([(profile([24, 95, 24], [80, 80], 340, t, ends=((26, 0, 26), (26, 0, 26))), "steel")], t=t)


@shape(r"กระดูกกลาง|รางกลาง(?=พื้น)", "กระดูกกลาง เหล็กพับรูปตัวยู")
def centre_bone(ask: Ask) -> Built:
    t = ask.t(3 if not ask.flat_bed else 2.5)
    number = re.search(r"เบอร์(\d)", ask.text)
    if ask.flat_bed:
        length, web, flange = 1000.0 + 60 * (int(number.group(1)) if number else 0), 60.0, 45.0
        if "ราง" in ask.text:
            length = 1200.0 + 60 * (int(number.group(1)) if number else 0)
    else:
        length, web, flange = 1000.0, 62.0, 25.0 if "สั้น" in ask.text else 45.0
    ask.guess("ยาว × กว้าง × ขาพับ", length, web, flange)
    holes = [circle(9, x, 0) for x in row(-length * 0.42, length * 0.42, 5)] if "ราง" in ask.text else []
    return Built([(rail(length, web, flange, t, holes), "steel")], t=t)


@shape(r"^(?=.*(คานเฟรม|หน้าเฟรม|ท้ายเฟรม|หลังเฟรม|กลางเฟรม|คู่หน้า))(?!.*(แผ่น|ฉาก|บู๊ช))", "คานขวางเฟรม เหล็กพับรูปตัวยู")
def cross_member(ask: Ask) -> Built:
    text = ask.text
    upper = "บน" in text or "4คู่" in text
    t = ask.t(4)
    if ask.flat_bed:
        if "ท้าย" in text:
            length, web = 1900.0, 100.0
            ask.guess("ยาว × หน้าตัด", length, web)
            x, y = length / 2, web / 2
            cuts = [(1, circle(14, -length * 0.28)), (1, slot(40, 9, length * 0.2, 8)),
                    (1, [(x - 420, -y - 1), (x + 1, -y - 1), (x + 1, -y + 38)]), (1, [(-x - 1, -y - 1), (-x + 420, -y - 1), (-x - 1, -y + 38)])]
            return Built([(profile([web, 45], 90, length, t, cuts=[(0, c) for _i, c in cuts]).turned("x", 180), "mill")],
                         "คานท้ายเฟรมพื้นเรียบ", t)
        length = 1640.0 if "หน้า" in text else 1400.0
        ask.guess("ยาว × หน้าตัด", length, 100)
        return Built([(rail(length, 100, 45, t), "mill")], "คานเฟรมพื้นเรียบ เหล็กพับรูปตัวยู", t)
    if upper and "รอง" not in text and ("หน้า" in text or "ท้าย" in text) and "คู่" not in text:  # over the full width
        length, web = 1640.0, 100.0
        ask.guess("ยาว × หน้าตัด", length, web)
        if "ท้าย" in text:  # windows for the hinges of the bed
            holes = [rect(62, 34, 3, -length * 0.33, 0), rect(82, 34, 3, length * 0.12, 0), slot(22, 8, length * 0.2, 12),
                     *(circle(10, x, 0) for x in (-60.0, 0.0, 60.0))]
            return Built([(rail(length, web * 0.8, 45, t, holes), "mill")], "คานท้ายเฟรมบน มีช่องบานพับ", t)
        holes = [slot(30, 7, x, 0) for x in (-length * 0.36, -length * 0.22, length * 0.24, length * 0.38)]
        for i, x in enumerate(row(-210, 210, 9)):  # the cut-out name of the maker, as plain slots
            holes.append(rect(30, 40, 3, x, 0) if i % 2 else slot(40, 14, x, 0, 90))
        x, y = length / 2, web / 2
        holes += [[(s * (x + 1), -y - 1), (s * (x + 1), -y + 26), (s * (x - 200), -y - 1)] for s in (-1, 1)]
        ends = ((200, 0, 0), (200, 0, 0))
        mesh = profile([45, web, 45], 90, length, t, cuts=[(1, h) for h in holes], ends=ends)
        ask.assumed.append("ช่องตัดตัวอักษรชื่อโรงงานแสดงเป็นช่องธรรมดา")
        return Built([(mesh.turned("x", 180), "mill")], "คานหน้าเฟรมบน", t)
    length = ask.size("ยาว", 900, 800, 900) if "เสริม" in text else 900.0
    web = 100.0
    if "เสริม" not in text:
        ask.guess("ยาว", length)
    ask.guess("หน้าตัดตัวยู", web, 45)
    x = length / 2
    if "คู่" in text:
        holes: list = []
    elif "เสริม" in text:
        holes = [loop for i, px in enumerate(row(-x + 90, x - 90, 15))
                 for loop in ([circle(20, px)] if i % 2 == 0 else [slot(30, 7, px)])]
    elif "รองท้าย" in text:
        holes = [*both(x * 0.8, lambda p: slot(44, 22, p)), *both(x * 0.3, lambda p: slot(90, 9, p)),
                 *(circle(8, p, q) for p in (-x * 0.55, x * 0.05, x * 0.6) for q in (-26.0, 26.0)), slot(26, 7, x * 0.62, 0)]
    elif "กลาง" in text and upper:
        holes = [*chain(length * 0.62, 0, 18), *(circle(10, p, q) for p in (-x * 0.86, x * 0.86) for q in (-20.0, 20.0)),
                 *(slot(20, 6, p, 34) for p in row(-x * 0.6, x * 0.6, 5))]
    elif "กลาง" in text:  # the 5 mm one in the middle of the lower frame
        t = 5.0 if not ask.thickness and "5มิล" in text else t
        holes = [*chain(length * 0.34, 0, 20, 32), *both(x * 0.55, lambda p: slot(64, 6, p, 0, 90)),
                 *both(x * 0.44, lambda p: slot(30, 7, p, 0, 90)), *(circle(9, p, q) for p in (-x * 0.84, x * 0.84) for q in (-24, 24))]
    elif "ท้าย" in text or "หลัง" in text:
        holes = [*both(x * 0.27, lambda p: slot(110, 9, p)), *both(x * 0.75, lambda p: slot(150, 9, p)), circle(18, 0),
                 *both(x * 0.5, lambda p: slot(36, 9, p, 0, 90))]
    else:
        holes = [*both(x * 0.5, lambda p: slot(36, 9, p, 0, 90)), circle(9, x * 0.8, 24)]
    ask.assumed.append("ตำแหน่งรูตามแบบที่พบบ่อยของชิ้นส่วนนี้")
    return Built([(rail(length, web, 45, t, holes, tongue=24), "mill")], t=t)


@shape(r"ฉากยึดเฟรม", "ฉากยึดเฟรม เหล็กพับ", sided=True)
def frame_angle(ask: Ask) -> Built:
    t = ask.t(4)
    ask.guess("ยาว × กว้าง × ขาพับ", 260, 80, 50)
    cuts = [(1, [(131, 41), (131, -12), (60, 41)]), (0, [(-131, -1), (-131, -26), (-90, -26), (-90, -1)])]
    return Built([(profile([50, 80], 90, 260, t, cuts=cuts), "steel")], t=t)


@shape(r"(ซัพ|ซับ)ท้ายเฟรม|ปิดโครงคัดซี", "แผ่นปิดท้ายโครงคัดซี พับมุมเฉียง", sided=True)
def chassis_cover(ask: Ask) -> Built:
    from .solid import fold, outline

    t = ask.t(4)
    ask.guess("ยาว × กว้าง", 360, 118)
    ask.assumed.append("รูกลมและมุมเฉียงตามแบบที่พบบ่อย")
    # an upright plate whose slanted top carries a flange
    a, b = (-59.0, 90.0), (59.0, 205.0)
    n = (a[1] - b[1], b[0] - a[0])
    k = 34 / math.hypot(*n)
    out = (n[0] * k, n[1] * k)
    loops = outline([[(-59, -160), (59, -160), b, (b[0] + out[0], b[1] + out[1]), (a[0] + out[0], a[1] + out[1]), a]],
                    [circle(74, 2, 40)])
    return Built([(fold(loops, [(a, b)], t, 80).turned("z", 90), "mill")], t=t)


@shape(r"(ซับ|ซัพ)คัดซี", "แผ่นรองคัดซี ดัดสองรอย")
def chassis_pad(ask: Ask) -> Built:
    t = ask.t(4)
    ask.guess("ยาว × กว้าง", 380, 150)
    return Built([(profile([120, 140, 120], [16, 16], 150, t, radius=20).turned("z", 90), "mill")], t=t)


from . import part_shapes_body  # noqa: E402, F401  (registers the other shapes after the frames)

__all__ = ["Ask", "Built", "Mesh", "SHAPES", "build", "find_shape", "on_floor", "plain", "polygon", "rail", "shape"]
