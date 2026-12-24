"""คู่มือประกอบ 3 มิติ: ชิ้นส่วน (แยกกลุ่ม) → ขั้นตอนประกอบ → ตำแหน่งที่แยกชิ้น (explode) สำหรับสาธิตการประกอบ.

ไม่ใช้ Qt. หน่วย มม. แกน: X = ตามยาวรถ (0 = หน้าตัวถังด้านหลังเก๋ง → ท้ายรถ), Y = ขวาง (0 = กึ่งกลางรถ, +Y = ฝั่งขวา
ของรถเมื่อมองจากท้ายรถไปหน้ารถ, −Y = ฝั่งซ้าย), Z = ขึ้น (0 = หน้าแท่นยึดบนแชสซี).

* `Part3D` – ชิ้นส่วน 1 ชิ้น: รูปทรงพื้นฐาน (กล่อง, เหล็กราง C, เหล็กฉาก, แท่ง/น็อตหลายเหลี่ยม) หรือ mesh ที่นำเข้า
* `Step` – ขั้นตอนประกอบ 1 ขั้น (ชื่อ วิธีทำ คำเตือน แรงขัน เครื่องมือ จุดตรวจ อ้างอิง BEMM)
* `AssemblyModel` – ชิ้นส่วน + ขั้นตอน, บันทึก/เปิดเป็น JSON (.rrsasm)
* `build_for_job(job)` – โมเดลตัวอย่างจากขนาดในงานติดตั้ง (กระบะพื้นเรียบ / ตู้ทึบ)
* `load_obj` / `load_stl` – โมเดลจริงที่ส่งออกจาก CAD (ZW3D / ZWCAD: Export → OBJ หรือ STL)
"""

from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

Vec = tuple[float, float, float]
Face = tuple[list[Vec], list[bool]]  # the corners, and which of its sides are real edges of the part (drawn as lines)

STEEL, PLATE, VEHICLE, BOLT, LAMP = "#8FA3B5", "#B9C4CE", "#C9CED6", "#E0A63A", "#D64545"
REF_GROUP = "รถ (อ้างอิง)"


# --------------------------------------------------------------------------- shapes
def _ngon(r: float, n: int) -> list[tuple[float, float]]:
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _rect(h0: float, v0: float, h1: float, v1: float) -> list[tuple[float, float]]:
    return [(h0, v0), (h1, v0), (h1, v1), (h0, v1)]


def extrude(profile: list[tuple[float, float]], axis: str, length: float, smooth: bool = False) -> list[Face]:
    """A convex profile (horizontal, vertical; counter-clockwise) pushed along x, y or z. Faces wind outwards.
    `smooth`: a round bar - no lines between its side faces."""
    prof = [(v, h) for h, v in reversed(profile)] if axis == "y" else list(profile)

    def at(p, w) -> Vec:
        u, v = p
        return (w, u, v) if axis == "x" else (v, w, u) if axis == "y" else (u, v, w)

    faces: list[Face] = []
    for i, p in enumerate(prof):
        q = prof[(i + 1) % len(prof)]
        faces.append(([at(p, 0.0), at(q, 0.0), at(q, length), at(p, length)], [True, not smooth, True, not smooth]))
    faces.append(([at(p, 0.0) for p in reversed(prof)], [True] * len(prof)))
    faces.append(([at(p, length) for p in prof], [True] * len(prof)))
    return faces


def box_faces(lx: float, ly: float, lz: float) -> list[Face]:
    """A box from (0, 0, 0) to (lx, ly, lz)."""
    return extrude(_rect(0, 0, ly, lz), "x", lx)


def _section(shape: str, b: float, h: float, t: float, flip: bool) -> list[list[tuple[float, float]]]:
    """A channel (web + 2 flanges) or an angle (2 legs) as rectangles: each is a convex piece, which the 3D view
    needs to draw near and far pieces in the right order."""
    rects = [_rect(0, 0, t, h), _rect(t, 0, b, t)] + ([_rect(t, h - t, b, h)] if shape == "channel" else [])
    return [[(-x, v) for x, v in reversed(r)] for r in rects] if flip else rects


# --------------------------------------------------------------------------- model
@dataclass
class Part3D:
    id: str
    name: str
    group: str
    shape: str = "box"  # box · channel · angle · rod · mesh
    dims: list = field(default_factory=list)  # box: lx, ly, lz · channel/angle: length, flange, height, t · rod: length, r, sides
    axis: str = "x"  # channel / angle / rod: the direction of its length
    pos: list = field(default_factory=lambda: [0.0, 0.0, 0.0])
    flip: bool = False  # channel / angle: the open side to the other direction
    color: str = STEEL
    explode: list = field(default_factory=lambda: [0.0, 0.0, 0.0])  # where it waits before it is fitted
    step: int = 0  # the step that fits it (1 …) · 0 = there from the start (the vehicle)
    part_no: str = ""
    size: str = ""  # 'C100×50×5 L=2600'
    note: str = ""
    mesh: list = field(default_factory=list)  # shape 'mesh': [[(x, y, z), …], …] faces
    cull: bool = False  # shape 'mesh': a closed skin whose faces all wind outwards – the view hides its back faces
    detail: list = field(default_factory=list)  # a small part drawn as a box to save faces: its real shape (a mesh),
    #                                             shown when the part is looked at by itself or is the selected one
    fix: dict = field(default_factory=dict)  # a fastening point read from the holes (core.fixings), not a part of the file
    look: str = ""  # what it is made of (a key of surface.MATERIALS), told by the kind of body it belongs to
    turn: int = 0  # inside its step: 0 is fitted first; the bolts come when all the rest is there
    level: str = ""  # the designer's level, taken from another file of the same assembly (adopt_groups)
    file_group: str = ""  # the group before the 13 steps gave the part the group the technician reads …
    auto_group: str = ""  # … and that group: while `group` still is this one, sorting again starts from file_group
    drawing: str = ""  # the 2D drawing of the CAD file that shows the part ('ประตูตู้ 1_2D') …
    call: str = ""  # what the workshop calls it, when a person has said so (see shop_names)
    drawing_how: str = ""  # … and why that one: its own, its mirrored twin's, its assembly's, the general drawing

    def detailed(self) -> Part3D:
        """The part with its real shape where it has one besides the box it is drawn as; else the part itself."""
        if not self.detail or self.shape == "mesh":
            return self
        return replace(self, shape="mesh", mesh=self.detail, detail=[], pos=[0.0, 0.0, 0.0], cull=False)

    def chunks(self) -> list[list[Face]]:
        """The faces in convex pieces (a box: one; a channel: three; an imported mesh: one, of any form)."""
        if self.shape == "mesh":
            return [[([tuple(p) for p in f], [False] * len(f)) for f in self.mesh]]
        if self.shape == "box":
            local = [box_faces(*self.dims[:3])]
        elif self.shape == "rod":
            sides = int(self.dims[2]) if len(self.dims) > 2 else 12
            local = [extrude(_ngon(self.dims[1], sides), self.axis, self.dims[0], smooth=sides > 8)]
        else:
            local = [extrude(r, self.axis, self.dims[0]) for r in _section(self.shape, *self.dims[1:4], self.flip)]
        x, y, z = self.pos
        return [[([(p[0] + x, p[1] + y, p[2] + z) for p in pts], edges) for pts, edges in piece] for piece in local]

    def faces(self) -> list[Face]:
        return [f for piece in self.chunks() for f in piece]

    def bounds(self) -> tuple[Vec, Vec]:
        if self.shape == "mesh" and self.mesh:  # asked for again and again: worked out once for each mesh
            mesh, count, box = getattr(self, "_box", (None, 0, None))
            if mesh is not self.mesh or count != len(self.mesh):
                xs, ys, zs = zip(*(p for f in self.mesh for p in f))
                box = ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))
                self._box = (self.mesh, len(self.mesh), box)
            return box
        pts = [p for f, _e in self.faces() for p in f] or [tuple(self.pos)]
        return (tuple(min(p[i] for p in pts) for i in range(3)), tuple(max(p[i] for p in pts) for i in range(3)))

    def centre(self) -> Vec:
        lo, hi = self.bounds()
        return tuple((lo[i] + hi[i]) / 2 for i in range(3))

    @classmethod
    def from_dict(cls, d: dict) -> Part3D:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class Step:
    title: str
    detail: str = ""
    warning: str = ""
    torque: str = ""
    tools: str = ""
    check: str = ""  # what to look at / measure before the next step
    ref: str = ""  # BEMM section
    no_parts: bool = False  # a step of work or checking that fits no new part (it is not a mistake that it is empty)
    phase: str = ""  # the part of the work the step belongs to: 'งานบนจิ๊ก' · 'ยกขึ้นรถ' · 'งานบนรถ'
    items: list = field(default_factory=list)  # bought-in items with no CAD shape: [{'name': …, 'qty': 2 or ''}]
    without: str = ""  # a phase, or a group, whose parts are somewhere else during this step (the body still on its jig)
    brings: str = ""  # a phase whose parts come with this step in one piece (the body lowered onto the sub-frame), or a
    #                   group whose parts do, each the way it goes in (the leaves of the doors)
    media: list = field(default_factory=list)  # videos / photos of the real work of this step: paths, kept where they are

    @classmethod
    def from_dict(cls, d: dict) -> Step:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class BomLine:
    no: int
    name: str
    part_no: str
    size: str
    qty: int
    group: str
    call: str = ""  # what the workshop calls it


@dataclass
class AssemblyModel:
    name: str = ""
    parts: list[Part3D] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    source: str = "auto"  # 'auto' = built from the job (rebuilt when the job changes) · 'file' = imported / edited
    note: str = ""
    photos: dict = field(default_factory=dict)  # part name → a photo of the real part (JPEG, base64) for its detail card
    drawing_files: dict = field(default_factory=dict)  # 2D drawing name → a PDF / picture of it exported from the CAD
    paint: str = ""  # the colour the body is painted in, '#RRGGBB' ('' = white, as RRS paints)

    def groups(self) -> list[str]:
        out: list[str] = []
        for p in self.parts:
            if p.group not in out:
                out.append(p.group)
        return out

    def part(self, part_id: str) -> Part3D | None:
        return next((p for p in self.parts if p.id == part_id), None)

    def phase_of(self, part: Part3D) -> str:
        return self.steps[part.step - 1].phase if 0 < part.step <= len(self.steps) else ""

    def parts_of_step(self, n: int) -> list[Part3D]:
        return [p for p in self.parts if p.step == n]

    def bom(self, step: int | None = None, group: str | None = None) -> list[BomLine]:
        """Same parts on one line (name + part number + size), numbered in the order they are met."""
        from .shop_names import call_of

        if step is not None and self.crowded(step):
            return self._bom_by_group(step, group)
        lines: dict[tuple, BomLine] = {}
        for p in self.parts:
            if (step is not None and p.step != step) or (group is not None and p.group != group):
                continue
            if step is None and p.step == 0:
                continue
            key = (p.name, p.part_no, p.size)
            if key not in lines:
                lines[key] = BomLine(len(lines) + 1, p.name, p.part_no, p.size, 0, p.group, call_of(p))
            lines[key].qty += 1
        return list(lines.values())

    def crowded(self, step: int | None) -> bool:
        """A step with so many parts that a number on each cannot be read: it is shown group by group."""
        if not step:
            return False
        parts = [p for p in self.parts if p.step == step]
        return len(parts) > CROWDED_PARTS and len({p.group for p in parts}) >= 2

    def _bom_by_group(self, step: int, group: str | None = None) -> list[BomLine]:
        """The list of a crowded step: the lines of one group follow one another, so the numbers of a group are one
        run ('บานพับ № 48–54'), and a line never holds parts of two groups."""
        from .shop_names import call_of

        lines: dict[tuple, BomLine] = {}
        for p in self.parts:
            if p.step != step:
                continue
            key = (p.group, p.name, p.part_no, p.size)
            if key not in lines:
                lines[key] = BomLine(0, p.name, p.part_no, p.size, 0, p.group, call_of(p))
            lines[key].qty += 1
        order: list[str] = []
        for b in lines.values():
            if b.group not in order:
                order.append(b.group)
        out = sorted(lines.values(), key=lambda b: order.index(b.group))  # stable: inside a group, as they are met
        for n, b in enumerate(out, 1):
            b.no = n
        return [b for b in out if group is None or b.group == group]

    def bom_no(self, part: Part3D) -> int:
        if self.crowded(part.step):
            return next((b.no for b in self._bom_by_group(part.step)
                         if (b.group, b.name, b.part_no, b.size) == (part.group, part.name, part.part_no, part.size)), 0)
        return next((b.no for b in self.bom(part.step) if (b.name, b.part_no, b.size) == (part.name, part.part_no, part.size)), 0)

    def bounds(self, parts: list[Part3D] | None = None) -> tuple[Vec, Vec]:
        boxes = [p.bounds() for p in (self.parts if parts is None else parts)] or [((0, 0, 0), (1, 1, 1))]
        return (tuple(min(b[0][i] for b in boxes) for i in range(3)), tuple(max(b[1][i] for b in boxes) for i in range(3)))

    def problems(self) -> list[str]:
        out = []
        for n, s in enumerate(self.steps, 1):
            if not s.no_parts and not self.parts_of_step(n):
                out.append(f"ขั้นที่ {n} “{s.title}” ไม่มีชิ้นส่วน")
        late = sorted({p.step for p in self.parts if p.step > len(self.steps)})
        if late:
            out.append(f"มีชิ้นส่วนอยู่ในขั้นที่ {', '.join(map(str, late))} ซึ่งยังไม่มีคำอธิบายขั้นตอน")
        ids = [p.id for p in self.parts]
        if len(ids) != len(set(ids)):
            out.append("รหัสชิ้นส่วน (id) ซ้ำกัน")
        return out

    # ---- file
    def to_dict(self) -> dict:
        return {"format": "rrs-assembly/1", "name": self.name, "source": self.source, "note": self.note,
                "steps": [asdict(s) for s in self.steps],
                # the triangles go in as they are: asdict would copy every corner of half a million of them
                "parts": [{**asdict(replace(p, mesh=[], detail=[])), "mesh": [] if p.fix else p.mesh, "detail": p.detail} for p in self.parts],
                **({"paint": self.paint} if self.paint else {}),
                **({"photos": self.photos} if self.photos else {}),
                **({"drawing_files": self.drawing_files} if self.drawing_files else {})}

    @classmethod
    def from_dict(cls, d: dict) -> AssemblyModel:
        if not isinstance(d.get("parts"), list):
            raise ValueError("ไม่ใช่ไฟล์โมเดลประกอบ (ไม่มี parts)")
        parts = [Part3D.from_dict(p) for p in d["parts"]]
        if any(p.fix for p in parts):  # their shape is not in the file: it follows from the bolt
            from .fixings import refresh

            for p in parts:
                if p.fix:
                    refresh(p)
        return cls(str(d.get("name", "")), parts,
                   [Step.from_dict(s) for s in d.get("steps", [])], str(d.get("source", "file")), str(d.get("note", "")),
                   {str(k): str(v) for k, v in (d.get("photos") or {}).items()},
                   {str(k): str(v) for k, v in (d.get("drawing_files") or {}).items()}, str(d.get("paint", "")))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> AssemblyModel:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- bought-in items
PHOTO_SUFFIXES = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
MEDIA_FILTER = "วิดีโอ / รูปงานจริง (*.mp4 *.mov *.m4v *.avi *.mkv *.jpg *.jpeg *.png *.webp)"


def is_photo(path: str) -> bool:
    return Path(path).suffix.lower() in PHOTO_SUFFIXES


_ITEM = re.compile(r"^(.*?)\s*[×xX]\s*(\d+)\s*$")


def items_text(items: list) -> str:
    """The bought-in items of a step as one line to edit: 'หัวลาก Ø50 × 1; โซ่นิรภัย × 2; ไฟส่องป้าย'."""
    return "; ".join(f"{i['name']} × {i['qty']}" if i.get("qty") not in ("", None) else i["name"] for i in items)


def parse_items(text: str) -> list[dict]:
    """The line back: '; ' between items, ' × n' (or ' x n') at the end of one gives how many; none = not known yet."""
    out = []
    for piece in re.split(r"[;\n]", text):
        piece = piece.strip()
        if not piece:
            continue
        m = _ITEM.match(piece)
        out.append({"name": m.group(1).strip(), "qty": int(m.group(2))} if m and m.group(1).strip() else
                   {"name": piece, "qty": ""})
    return out


# --------------------------------------------------------------------------- imported models
def auto_steps(model: AssemblyModel) -> None:
    """One step per group, in the order of the groups (a start for an imported model; then edited)."""
    groups = [g for g in model.groups() if g != REF_GROUP]
    model.steps = [Step(f"ประกอบกลุ่ม {g}", "ตรวจชิ้นส่วนให้ครบตามตาราง แล้วประกอบตามตำแหน่งในภาพ 3 มิติ") for g in groups]
    for p in model.parts:
        p.step = groups.index(p.group) + 1 if p.group in groups else 0


def auto_explode(model: AssemblyModel, factor: float = 0.6, least: float = 150.0) -> None:
    """Every part moves away from the middle of the assembly, mostly along the direction it is already off-centre
    (like the exploded view of the CAD program)."""
    parts = [p for p in model.parts if p.step > 0]
    if not parts:
        return
    lo, hi = model.bounds(parts)
    mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
    for p in parts:
        c = p.centre()
        v = [c[i] - mid[i] for i in range(3)]
        length = math.sqrt(sum(x * x for x in v))
        if length < 1e-6:
            p.explode = [0.0, 0.0, least]
            continue
        scale = max(factor, least / length)
        p.explode = [round(x * scale, 1) for x in v]


# --------------------------------------------------------------------------- editing the steps
EXPLODE_DIRECTIONS = {"ขึ้น (+Z)": (0, 0, 1), "ลง (−Z)": (0, 0, -1), "ไปท้ายรถ (+X)": (1, 0, 0), "ไปหน้ารถ (−X)": (-1, 0, 0),
                      "ไปทางขวา (+Y)": (0, 1, 0), "ไปทางซ้าย (−Y)": (0, -1, 0)}


def insert_step(model: AssemblyModel, at: int, step: Step | None = None) -> dict[int, int]:
    """A new, empty step at position `at` (1 … number of steps + 1); the steps from there on move one later.
    Returns {old number: new number} of the steps that moved (for what is kept by step number, like done marks)."""
    at = min(max(at, 1), len(model.steps) + 1)
    moved = {n: n + 1 for n in range(at, len(model.steps) + 1)}
    model.steps.insert(at - 1, step or Step("ขั้นตอนใหม่"))
    for p in model.parts:
        p.step = moved.get(p.step, p.step)
    return moved


def remove_step(model: AssemblyModel, n: int) -> dict[int, int | None]:
    """Step `n` goes; its parts join the step before it (the first step's parts join the next). The last
    remaining step cannot be removed. Returns {old number: new number, n: None}."""
    if not 1 <= n <= len(model.steps) or len(model.steps) < 2:
        return {}
    moved: dict[int, int | None] = {k: k - 1 for k in range(n + 1, len(model.steps) + 1)}
    moved[n] = None
    heir = n - 1 if n > 1 else 1  # counted after the removal
    del model.steps[n - 1]
    for p in model.parts:
        if p.step == n:
            p.step = heir
        elif p.step > n:
            p.step -= 1
    return moved


def move_step(model: AssemblyModel, n: int, delta: int) -> dict[int, int]:
    """Step `n` changes places with its neighbour (delta −1 = earlier, +1 = later), with its parts."""
    m = n + delta
    if delta not in (-1, 1) or not (1 <= n <= len(model.steps) and 1 <= m <= len(model.steps)):
        return {}
    model.steps[n - 1], model.steps[m - 1] = model.steps[m - 1], model.steps[n - 1]
    swap = {n: m, m: n}
    for p in model.parts:
        p.step = swap.get(p.step, p.step)
    return swap


def set_explode(parts: list[Part3D], direction: str, distance: float) -> None:
    """Where the parts wait before they are fitted: `distance` mm along one of EXPLODE_DIRECTIONS."""
    d = EXPLODE_DIRECTIONS[direction]
    for p in parts:
        p.explode = [float(c * distance) for c in d]


# --------------------------------------------------------------------------- a crowded step, group by group
CROWDED_PARTS = 80  # a step with more parts than this (in two groups or more) shows its groups first, not 125 numbers
PDF_LINES = 14  # the printed manual: groups are packed into detail pictures of at most this many numbered lines
GROUP_COLOURS = ["#3E9E4F", "#2F7FD6", "#C6409A", "#D9A404", "#12A0A0", "#7B57C8", "#D9483B", "#8A6B3C", "#5B6ED6",
                 "#E46FA6", "#6E8B1F", "#2C6E8F"]  # one per group of the step, in the order of its list


@dataclass
class StepPlan:
    """What the labels of a crowded step are made from."""
    step: int
    lines: list = field(default_factory=list)  # BomLine, numbered as in the list of the step
    groups: list = field(default_factory=list)  # names, in the order of the list
    colour: dict = field(default_factory=dict)  # group → '#rrggbb'
    no_of: dict = field(default_factory=dict)  # part id → the number of its line
    pieces: dict = field(default_factory=dict)  # group → number of parts
    of_group: dict = field(default_factory=dict)  # group → its lines

    def span(self, group: str) -> str:
        """'№ 48–54': the numbers of a group in the list."""
        lines = self.of_group[group]
        return f"№ {lines[0].no}" + (f"–{lines[-1].no}" if len(lines) > 1 else "")


def step_plan(model: AssemblyModel | None, step: int | None) -> StepPlan | None:
    """The groups of a crowded step with their colours and numbers; None for a step that is not crowded (it is
    shown as it always was: a number on every part)."""
    if model is None or not model.crowded(step):
        return None
    plan = StepPlan(step, model.bom(step))
    key_no = {(b.group, b.name, b.part_no, b.size): b.no for b in plan.lines}
    for b in plan.lines:
        if b.group not in plan.groups:
            plan.groups.append(b.group)
        plan.of_group.setdefault(b.group, []).append(b)
        plan.pieces[b.group] = plan.pieces.get(b.group, 0) + b.qty
    for p in model.parts:
        if p.step == step:
            plan.no_of[p.id] = key_no[(p.group, p.name, p.part_no, p.size)]
    plan.colour = {g: GROUP_COLOURS[i % len(GROUP_COLOURS)] for i, g in enumerate(plan.groups)}
    return plan


def pdf_pictures(plan: StepPlan) -> list[list[str]]:
    """The detail pictures of a crowded step in the printed manual: its groups in the order of the list, packed
    while a picture has at most PDF_LINES numbered lines (a bigger group has a picture to itself)."""
    out: list[list[str]] = []
    count = 0
    for g in plan.groups:
        n = len(plan.of_group[g])
        if out and count + n <= PDF_LINES:
            out[-1].append(g)
            count += n
        else:
            out.append([g])
            count = n
    return out


# --------------------------------------------------------------------------- the 13 steps of a flat tray
# The factory's order of work for กระบะพื้นเรียบ, as RRS gave it (16 Nov 2026): the body is welded complete on the
# jig, lifted onto the chassis and bolted, and the rest is fitted on the vehicle. Each rule: (the group the technician
# reads, step number, words that may be in a name). Rules are tried in this order, so 'ขาป้ายทะเบียน' is a welded
# bracket and not the plate itself, and 'กรอบพื้น' a frame and not a floor. Words are kept as they are misspelt in
# the customer's CAD files too ('บังโครน', 'ฝาทัง', 'ขาบ้าย', 'พิ้น'): a file whose names were corrected sorts the same.
TRAY_PHASES = ("งานบนจิ๊ก", "ยกขึ้นรถ", "งานบนรถ")
# 1. parts RRS sorts by their own name: this wins over the level the part is drawn on
TRAY_NAMED = [
    ("บานพับ", 4, ("บานพับ", "hinge")),
    ("ตะขอผ้าใบ", 4, ("ตะขอ", "hook")),
    ("รองขาเต้า", 4, ("เต้า", "เต่า")),  # ขาเต้า (a bracket); the CAD file writes เต่า
    ("ขาป้ายทะเบียน", 4, ("ขาป้าย", "ขาบ้าย", "ท้ายป้าย")),
    ("ราวท่อข้าง", 4, ("ราวท่อ",)),  # below the floor at the side; not yet confirmed what it is (guard rail or step)
    ("รางพับฝาข้าง", 8, ("รางข้าง", "รางท้าย", "รางพับ", "jnspn")),
    ("บังโคลน", 10, ("บังโคลน", "บังโครน", "fender")),
    ("คอเติมน้ำมัน", 11, ("ฝาถัง", "ฝาทัง", "คอเติม", "คอถัง", "น้ำมัน", "fuel")),
    ("ชุดกล้องถอย", 12, ("rvc kit", "กล้องถอย", "camera")),
]
# 2. the words of a level or group
TRAY_RULES = [
    *TRAY_NAMED,
    ("กล่องหลัง", 12, ("กล่องหลัง", "กล่องท้าย")),
    ("ชุดไฟท้าย", 12, ("ไฟ", "ป้าย", "กล้อง", "lamp", "light", "licen")),
    ("โรบาหลัง", 9, ("โรบา",)),
    ("ฝาข้าง", 8, ("ฝาข้าง", "ฝาท้าย", "ฝาหน้า", "side", "tail")),
    ("ตะแกรงกันหัว", 7, ("ตะแกรง", "กันหัว", "เขาบน", "head")),
    ("โครงตัวบน", 2, ("โครงตัวบน", "กรอบพื้น")),
    ("พื้น", 3, ("พื้น", "พิ้น", "floor")),
    ("โครงตัวล่าง", 1, ("โครงตัวล่าง", "โครงล่าง", "ซับเฟรม", "คานขวาง", "subframe", "sub-frame")),
    ("สลักแท่นยึด", 6, ("สลัก", "น็อต", "แหวน", "bolt", "nut", "washer")),
    ("แท่นยึด", 5, ("แท่นยึด",)),
]
TRAY_OTHER = 4  # what no rule knows waits with the small welded parts until someone sorts it
UNSORTED_GROUP = "ยังไม่จัดกลุ่ม"
FORD_GROUP = "ชุดไฟท้าย Ford"
FORD_PART = re.compile(r"(?i)^(di-p\d+|rsd |n1wj|[a-z0-9]{4}-[a-z0-9]{4,7}-[a-z]|w\d{6}-)")  # the vehicle maker's own parts
FASTENER = re.compile(r"(?i)screw|bolt|\bnut\b|hexagon|washer|\bpin\b|rivet|สกรู|น็อต|โบลต์|แหวนรอง|หมุด|สลักสปริง")
FASTENER_GROUPS = {6: "สลักแท่นยึด", 7: "สลักตะแกรงกันหัว", 8: "สลักฝาข้าง / รางพับ"}
DEFAULT_NAME = re.compile(r"(?i)^(layer|part|ชิ้นที่)[\s_]*\d*([\s_]+\d+)?(_mirror(_\d+)?)?$")  # a name nobody gave
MIRROR = re.compile(r"(?i)(_\d+)?_mirror(_?\d+)?")  # ZW3D's name for the copy on the other side ('_1_Mirror_3')
# names as they are misspelt in the customer's files → what the technician should read
TRAY_SPELLING = [
    ("ตะขอผ้าไบ", "ตะขอผ้าใบ"),
    ("บังโครน ใหม่", "บังโคลน"),
    ("บังโครน", "บังโคลน"),
    ("ฝาทังนำ้ม้น", "ฝาถังน้ำมัน"),
    ("ขาบ้ายะเบียน", "ขาป้ายทะเบียน"),
    ("duratray ตะแกรงห้นา1", "ตะแกรงหน้า (กันหัว)"),
    ("ตะแกรงห้นา", "ตะแกรงหน้า"),
    ("รองขาเต่า", "รองขาเต้า"),
    ("เสาหหลัง", "เสาหลัง"),
    ("บานพันฝา", "บานพับฝา"),
    ("เต่าที่1", "ขาเต้า"),
    ("ขาเต่า", "ขาเต้า"),
    ("ขาเตา", "ขาเต้า"),  # the dump body's file writes it without the tone mark
    ("ตะแกง", "ตะแกรง"),
    ("พื้นเรีบบ", "พื้นเรียบ"),
    ("พิ้น", "พื้น"),
    ("กันนำ้", "กันน้ำ"),  # the box trailer: sara am typed before mai tho
    ("สีเหลื่อง", "สีเหลือง"),
    ("รถล่าก", "รถลาก"),
]


def tray_sequence(job=None, width: float | None = None) -> list[Step]:
    """The 13 steps. `job` gives the bolts and their torque, the cab gap and the lamp height of this vehicle;
    `width` the measured width of the upper frame (mm)."""
    torque = _torque_text(job) if job is not None else "M12 เกรด 10.9: 95–125 Nm"
    gap = f" – งานนี้ {job.cab_gap:g} มม." if job is not None else ""
    lamp = f" – งานนี้ {job.lamp_low} มม." if job is not None else ""
    wide = f" กว้าง {width:,.0f} มม." if width else ""
    rigid = bool(job is not None and job.rigid_subframe)
    jig, lift, on = TRAY_PHASES
    return [
        Step("วางและเชื่อมโครงตัวล่าง",
             "วางชิ้นส่วนโครงตัวล่างบนจิ๊กตามตำแหน่ง แต้มเชื่อม ตรวจระยะทแยงมุม แล้วเชื่อมจริง",
             check="ระยะทแยงมุมสองแนวเท่ากัน", tools="จิ๊ก ฉาก ตลับเมตร เครื่องเชื่อม", phase=jig),
        Step("เชื่อมโครงตัวบนเข้ากับโครงตัวล่าง",
             "วางโครงตัวบนบนโครงตัวล่าง จัดกึ่งกลาง ตรวจระนาบผิวบนและความกว้าง แล้วเชื่อม",
             check=f"ผิวบนอยู่ระนาบเดียวกัน{wide}", tools="ระดับน้ำ ปากกาจับ C เครื่องเชื่อม", ref="1.11.1 J", phase=jig),
        Step("ปูและเชื่อมแผ่นพื้น", "ปูแผ่นพื้นบนโครงตัวบน กดให้แนบ แล้วเชื่อม ตรวจตำแหน่งช่องตะขอ",
             check="แนบสนิท ไม่กระดก ช่องตะขอ 8 จุดตรงตำแหน่ง", tools="ปากกาจับ เครื่องเชื่อม", phase=jig),
        Step("ติดชิ้นเชื่อมย่อยใต้โครง", "เชื่อมรองขาเต้า บานพับ ตะขอผ้าใบ และขาป้ายทะเบียนตามตำแหน่งในภาพ ทาสีกันสนิมรอยเชื่อม",
             check="ตำแหน่งบานพับข้างละ 3 จุด ห่าง 900 มม.", tools="ตลับเมตร เครื่องเชื่อม สีกันสนิม", ref="5.5", phase=jig),
        Step("ตรวจแท่นยึดบนแชสซี แล้วยกโครงวาง",
             "ทำความสะอาดหน้าแท่นยึดบนแชสซีทุกจุด ตรวจแนวท่อ DEF และสายไฟใต้รางแชสซี แล้วยกโครงวางให้นั่งบนแท่นยึด"
             "เต็มหน้าทุกจุดโดยไม่ต้องงัด จัดกึ่งกลางรถ",
             check=f"ช่องห่างหลังเก๋งอย่างน้อย 28 มม. (Ford){gap}", tools="เครน/รอก ตลับเมตร", ref="1.11.3 / 5.1.4 / 3.2.1",
             warning="ห้ามเจาะหรือเชื่อมแชสซีเพิ่ม เว้นแต่ตามคู่มือ Ford ข้อ 5.6.4", phase=lift),
        Step("ขันสลักยึดกับแท่นยึด",
             "ใส่สลักพร้อมแหวนและน็อตล็อกทุกแท่น ขันมือให้ครบก่อน แล้วขันแรงบิดไล่จากกลางออกหัว–ท้าย ทำเครื่องหมายสีเมื่อขันครบ",
             torque=torque, check="ตามคู่มือ Ford: ขั้นต่ำ M12 เกรด 10.9 ขัน 95–125 Nm · ขันครบทุกตัว",
             tools="ประแจวัดแรงบิด บล็อก ปากกาเคมี", ref="5.1.4 / 1.12",
             warning=("ซับเฟรมแข็ง: แท่นคู่หน้าใช้แบบยืดหยุ่น ~1 kN/มม. จำกัด ±12 มม. – แท่นอื่นยึดแข็ง" if rigid
                      else "ใช้จุดยึดบนแชสซีครบทุกจุด – ผิวสัมผัสห้ามเป็นสีฝุ่น"), phase=lift),
        Step("ติดตะแกรงกันหัว", "ตั้งตะแกรงกันหัวด้านหน้า ยึดกับโครง ตรวจฉากกับพื้น",
             check="ตั้งฉากกับพื้น ไม่แตะเก๋ง", tools="ฉาก ระดับน้ำ ประแจ", ref="1.11.3", phase=on),
        Step("แขวนฝาข้างและฝาท้าย", "แขวนฝาข้างซ้าย–ขวาและฝาท้ายเข้ากับบานพับ ปรับกลอน เปิด–ปิดทดสอบ",
             check="ปิดสนิท กลอนล็อกครบ", tools="ประแจ", phase=on),
        Step("ติดโรบาหลัง", "ยึดโรบาหลังเข้ากับโครงด้านท้าย", tools="ประแจ", phase=on),
        Step("ติดบังโคลน", "ยึดบังโคลนซ้าย–ขวา ตรวจระยะห่างจากยางตลอดช่วงยุบ–ยืดของช่วงล่าง",
             check="ระยะห่างยางตามคู่มือ Ford", tools="ประแจ ตลับเมตร", ref="5.1.3", phase=on),
        Step("ติดคอเติมน้ำมันและท่อหายใจ",
             "ยึดคอเติมน้ำมันกับตัวถัง เดินท่อหายใจถังน้ำมันและเฟืองท้าย ท่อต้องไม่ตกท้องช้าง ไม่หักพับ",
             check="มุมปากเติมอย่างน้อย 30° ปลายท่อหายใจสูงจากพื้นอย่างน้อย 850 มม. (Ford)", tools="ตลับเมตร ระดับองศา",
             ref="3.3.2 / 3.3.3 / 3.3.4", warning="ขายึดคอเติมต้องนำไฟฟ้าและต่อกราวด์ถึงแชสซี", phase=on),
        Step("ติดกล่องหลัง ไฟท้าย ป้ายทะเบียน กล้องถอย เดินสายไฟ",
             "ยึดกล่องหลัง ชุดไฟท้าย Ford ป้ายทะเบียน และกล้องถอย เดินสายผ่านยางกันน้ำ ต่อสัญญาณจากสายที่รถเตรียมไว้ ทดสอบไฟทุกดวง",
             check=f"ไฟติดครบ ขอบล่างโคมสูงจากพื้นอย่างน้อย 500 มม. (Ford){lamp}", tools="ชุดย้ำสาย ท่อหด มัลติมิเตอร์",
             ref="4.6.3 / 4.6.9 / 4.6.10 / 4.5.2", warning="ห้ามต่อไฟท้ายใหม่เข้าวงจรไฟท้ายเดิมโดยตรง", phase=on),
        Step("ตรวจขั้นสุดท้าย", "ขันซ้ำทุกจุดยึด ชั่งน้ำหนักเพลาหน้า/หลัง สแกนรหัสเสีย แล้วบันทึกผล",
             check="ขันซ้ำทุกจุด ชั่งน้ำหนัก สแกนรหัสเสีย", tools="ประแจวัดแรงบิด เครื่องชั่ง เครื่องสแกน", ref="1.12 / 1.13.3",
             phase=on, no_parts=True),
    ]


def _own_words(text: str) -> str:
    """A name without what ZW3D adds to it: 'Part5^พื้นเรีบบ champ' is Part5 of that file, not a floor."""
    return text.split("^")[0].strip().lower()


def _rule(rules: list, text: str, ford: int | None = 12) -> tuple[str, int] | None:
    """(group, step) of the first rule with a word in `text`. A name nobody gave says nothing. A part of the vehicle
    maker goes to step `ford` (None: it is not sorted by that)."""
    name = _own_words(text)
    if not name or DEFAULT_NAME.match(name):
        return None
    for group, step, words in rules:
        if any(w in name for w in words):
            return group, step
    return (FORD_GROUP, ford) if ford is not None and FORD_PART.match(name) else None


@dataclass(frozen=True)
class Known:
    """A part the designer left without a telling name ('Part009'), recognised by that name AND its size: another file
    can use the same number for something else."""
    file: str  # the name in the file, in small letters, without what ZW3D adds to a copy
    size: tuple[float, float, float]  # mm, the smallest first
    name: str
    group: str
    step: int


@dataclass(frozen=True)
class Sorting:
    """How the parts of one kind of body go to its steps (see tray_steps)."""
    named: list  # parts sorted by their own name first
    rules: list  # then by the words of their level or group
    other: int  # the step of what no rule knows
    fasteners: dict  # step → the group its bolts, nuts and washers are listed under
    ford: int | None = 12  # the step of the vehicle maker's own parts
    known: tuple = ()  # parts recognised by file name and size, before any word is looked at
    units: dict = field(default_factory=dict)  # the name of a product of several bodies → its `Known.file`


# The parts of 'พื้นเรียบ Ford.stp' that the designer left without a telling name, looked at one by one where they are
# (23 Dec 2026; for RRS to confirm)
TRAY_KNOWN = tuple(Known(*row) for row in (
    ("พื้น ซ้าย2", (86, 99, 2670), "คานข้างกรอบพื้น", "โครงตัวบน", 2), ("part5^พื้นเรีบบ champ", (77, 109, 1954), "คานขวางใต้พื้น", "โครงตัวบน", 2),
    *((f"part8^พื้นเรีบบ champ{tail}", (75.5, 110.3, length), "คานซอยกลางใต้พื้น", "โครงตัวบน", 2)
      for tail, length in (("", 485.5), (" หน้า", 124.9), (" หลัง", 202.6), ("3", 671.7), ("4", 454.7))),
    ("part015", (45, 167, 177), "ขารับโครงในขาเต้า", "รองขาเต้า", 4), ("part020", (45, 142, 177), "ขารับโครงในขาเต้า (ตัวหน้า)", "รองขาเต้า", 4),
    ("part016", (41, 66, 113), "แผ่นปิดหน้าขาเต้า", "รองขาเต้า", 4), ("part017", (4, 136, 208), "ถาดช่องตะขอผูกรัดใต้พื้น", "ช่องตะขอผูกรัด", 4),
    ("ท้าย", (180, 184, 244), "แผ่นมุมท้ายใต้พื้น (โลโก้ RRS)", "แผ่นมุมใต้พื้น", 4), ("ท้าย2", (191, 247, 250), "แผ่นมุมหน้าใต้พื้น (ช่องเหยียบ)", "แผ่นมุมใต้พื้น", 4),
    ("layer0000", (74, 861, 1960), "โครงกันหัว", "ตะแกรงกันหัว", 7), ("layer0000", (7, 37, 74), "แผ่นฐานเสาโครงกันหัว", "ตะแกรงกันหัว", 7),
    ("part002", (25, 25, 534), "เสาตั้งกลางตะแกรงกันหัว", "ตะแกรงกันหัว", 7), ("part002", (3, 25, 80), "แผ่นยึดปลายเสาตั้งกลาง", "ตะแกรงกันหัว", 7),
    ("part003", (25, 325, 536), "เสาเฉียงตะแกรงกันหัว", "ตะแกรงกันหัว", 7), ("part003", (3, 25, 84), "แผ่นยึดปลายเสาเฉียง", "ตะแกรงกันหัว", 7),
    ("part004", (37, 50, 2584.5), "แผ่นยึดคอกกับขอบบนฝาข้าง", "คอกเสริม (รางพับ)", 8), ("part023", (38.6, 51, 2581), "แผ่นยึดคอกกับขอบบนฝาข้าง", "คอกเสริม (รางพับ)", 8),
    ("part006", (37, 50, 1859), "แผ่นยึดคอกกับขอบบนฝาท้าย", "คอกเสริม (รางพับ)", 8), ("part005", (1.2, 346, 1853), "แผ่นเจาะรูคอกท้าย", "คอกเสริม (รางพับ)", 8),
    ("part007", (20, 20, 95), "สลักเสียบมุมคอก", "คอกเสริม (รางพับ)", 8), ("part014", (20, 28, 34), "หูสลักมุมคอก ตัวล่าง", "คอกเสริม (รางพับ)", 8),
    ("part025", (20, 28, 34.6), "หูสลักมุมคอก ตัวบน", "คอกเสริม (รางพับ)", 8),
    ("part009", (68, 120, 298), "แผ่นกลอนมุมฝาท้าย", "กลอนฝาข้าง / ฝาท้าย", 8), ("ล้อ", (68, 120, 298), "แผ่นกลอนมุมฝาท้าย", "กลอนฝาข้าง / ฝาท้าย", 8),
    ("part011", (59, 126, 285), "แผ่นกลอนมุมหน้าฝาข้าง", "กลอนฝาข้าง / ฝาท้าย", 8), ("part026", (16, 84, 162), "มือจับกลอนฝา", "กลอนฝาข้าง / ฝาท้าย", 8),
    ("part001", (81, 855.5, 1797), "เสาโรบาท้าย", "โรบาหลัง", 9), ("part024", (4, 124, 130), "แผ่นรองใต้พื้นของโรบาหลัง", "โรบาหลัง", 9),
    ("part018", (75, 172, 433), "กรอบรองไฟท้าย", "กล่องหลัง", 12), ("part022", (49, 146, 290), "ฝาครอบโคมไฟท้าย Ford", FORD_GROUP, 12),
))
TRAY_SORTING = Sorting(TRAY_NAMED, TRAY_RULES, TRAY_OTHER, FASTENER_GROUPS, known=TRAY_KNOWN)


def tray_step_of(group: str) -> int:
    """The step of the 13 that the parts of a group belong to, by the words in its name."""
    found = _rule(TRAY_RULES, group)
    return found[1] if found else TRAY_OTHER


def tray_group_known(group: str) -> bool:
    return _rule(TRAY_RULES, group) is not None


def tray_sequence_fits(model: AssemblyModel) -> int:
    """How many of the 13 steps would get parts by the names of the groups and parts (0 = the names say nothing)."""
    texts = {t for p in model.parts if p.group != REF_GROUP for t in (p.group, p.name)}
    return len({found[1] for t in texts if (found := _rule(TRAY_RULES, t)) is not None})


def _gap(a: tuple, b: tuple) -> float:
    """Distance between two boxes (0 when they touch or overlap)."""
    return math.sqrt(sum(max(0.0, a[0][i] - b[1][i], b[0][i] - a[1][i]) ** 2 for i in range(3)))


def adopt_groups(model: AssemblyModel, other: AssemblyModel, tol: float = 1.0) -> dict[str, str]:
    """Part id of `model` → the group that the same thing has in `other` (the same assembly from another file: the
    IGES of a tray has the designer's levels, its STEP the names). A part is the same thing when its box is the box
    of a part of `other` within `tol` mm, or when parts of `other` of one group lie inside it and fill its box (a
    solid that the other file holds in several sewn pieces). Nothing is said when the groups disagree."""
    theirs = [(p.bounds(), p.group) for p in other.parts]
    out: dict[str, str] = {}
    cells: dict[tuple, list[int]] = {}  # their boxes by the cell of their lower corner: the search stays near
    size = max(tol * 4, 50.0)
    for n, ((blo, _bhi), _g) in enumerate(theirs):
        cells.setdefault(tuple(int(blo[i] // size) for i in range(3)), []).append(n)
    for part in model.parts:
        lo, hi = part.bounds()
        key = [int(lo[i] // size) for i in range(3)]
        near = [n for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                for n in cells.get((key[0] + dx, key[1] + dy, key[2] + dz), ())]
        same = {theirs[n][1] for n in near
                if all(abs(lo[i] - theirs[n][0][0][i]) <= tol and abs(hi[i] - theirs[n][0][1][i]) <= tol for i in range(3))}
        if len(same) == 1:
            out[part.id] = same.pop()
            continue
        if same:
            continue
        inside = [((blo, bhi), g) for (blo, bhi), g in theirs
                  if all(blo[i] >= lo[i] - tol and bhi[i] <= hi[i] + tol for i in range(3))]
        filled = [group for group in sorted({g for _b, g in inside})
                  if all(abs(min(b[0][i] for b, g in inside if g == group) - lo[i]) <= 2 * tol
                         and abs(max(b[1][i] for b, g in inside if g == group) - hi[i]) <= 2 * tol for i in range(3))]
        if len(filled) == 1:
            out[part.id] = filled[0]
    return out


def _base_group(p: Part3D) -> str:
    """The group to sort a part by: what the file (or the user) said, not what an earlier sorting made of it –
    else a bolt put with its neighbour by a guess would count as a member of that sub-assembly the next time."""
    return p.file_group if p.file_group and p.group == p.auto_group else p.group


_COPY = re.compile(r"(?i)(_\d+)?(\.ptn[\d.]*|_mirror)")  # 'Part004_2.Ptn.0.2.1_Mirror_3' is a copy of Part004
IN_FILE = "ชื่อในไฟล์: "


def file_name(p: Part3D) -> str:
    """The name the part has in the CAD file (kept in its note when the program gave it another)."""
    return p.note.split(IN_FILE, 1)[1].split(" · ")[0].strip() if IN_FILE in p.note else p.name


def plain_words(name: str) -> str:
    """A name without its side and without the number of the copy."""
    return re.sub(r"[\s_]\d{1,2}$", "", " ".join(SIDE.sub("", MIRROR.sub("", name)).split())).strip()


def known_part(sorting: Sorting, p: Part3D) -> Known | None:
    if not sorting.known:
        return None
    base = re.sub(r"\s\d\d$", "", " ".join(_COPY.split(file_name(p))[0].split())).lower()  # 'Part022 01': its first body
    base = sorting.units.get(base, base)
    rows = [k for k in sorting.known if k.file == base]
    if not rows:
        return None
    lo, hi = p.bounds()
    size = sorted(hi[i] - lo[i] for i in range(3))
    near = [k for k in rows if all(abs(a - b) <= max(2.5, 0.01 * b) for a, b in zip(size, k.size))]
    return min(near, key=lambda k: math.dist(size, k.size), default=None)  # the two halves of a clamp are 1 mm apart


def _name_known(model: AssemblyModel, sorting: Sorting, parts: list[Part3D], base: dict[str, str]) -> set[str]:
    """The parts whose name in the file says nothing get the name of what they are (see Known). Returns their ids. Every
    part is back in the group of its file: that and the name tell the side."""
    fresh = set()
    for p in parts:
        p.group = base[p.id]
        known = known_part(sorting, p)
        if known and IN_FILE not in p.note:  # a name the user gives later stays
            p.note = f"{p.note} · {IN_FILE}{p.name}".strip(" ·")
            rename_part(model, p, known.name + ("_Mirror" if MIRROR.search(p.name) else ""))
            fresh.add(p.id)
    return fresh


def tray_steps(model: AssemblyModel, levels: dict[str, str] | None = None,
               sorting: Sorting | None = None) -> dict[str, tuple[int, str, str]]:
    """Every part of a flat tray → (step, group for the technician, how it was found: 'รูปทรง' (see Known) · 'ชื่อ' ·
    'เลเยอร์' · 'กลุ่ม' · 'ชิ้นข้างเคียง' · 'ไม่ทราบ'). In this order: a name RRS sorts by; the designer's level (`levels`, from
    adopt_groups, or the level the part got from an earlier run); the group. A screw, nut or washer follows its
    sub-assembly, then its level, then the part it sits on – the size of a bolt does not say what it fastens. What
    nothing tells stays at step 4, not guessed. `sorting`: the rules of another body (the dump body); the flat tray's
    by default."""
    s = sorting or TRAY_SORTING
    levels = levels or {}
    out: dict[str, tuple[int, str, str]] = {}
    bolts: list[Part3D] = []
    loose: set[str] = set()  # the bolts, nuts and washers: they do not say what a step's parts are called
    for p in model.parts:
        if p.group == REF_GROUP:
            continue
        known = known_part(s, p)
        if known:
            out[p.id] = (known.step, known.group, "รูปทรง")
            continue
        level, group = levels.get(p.id, "") or p.level, _base_group(p)
        bolt = bool(FASTENER.search(_own_words(p.name)))
        if bolt:
            loose.add(p.id)
        named = _rule(s.named, p.name, s.ford) or (None if bolt else _rule(s.named, group, s.ford))  # a bolt is not a hinge
        if named is None and s.ford is not None and (FORD_PART.match(_own_words(p.name))
                                                     or FORD_PART.match(_own_words(group))):
            named = (FORD_GROUP, s.ford)
        by_level, by_group = _rule(s.rules, level, s.ford), _rule(s.rules, group, s.ford)
        if named:
            out[p.id] = (named[1], named[0], "ชื่อ")
        elif bolt:
            if FASTENER.search(_own_words(group)):  # a group that is only the bolt's own name says nothing
                by_group = None
            found = by_group or by_level
            if found:
                own = tidy_name(MIRROR.sub("", group)) if by_group else tidy_name(level)
                out[p.id] = (found[1], s.fasteners.get(found[1], own), "กลุ่ม" if by_group else "เลเยอร์")
            else:
                bolts.append(p)
        elif by_level:
            out[p.id] = (by_level[1], tidy_name(level), "เลเยอร์")
        elif by_group:
            out[p.id] = (by_group[1], tidy_name(MIRROR.sub("", group)), "กลุ่ม")
        else:
            name = UNSORTED_GROUP if DEFAULT_NAME.match(_own_words(group)) else tidy_name(MIRROR.sub("", group))
            out[p.id] = (s.other, name, "ไม่ทราบ")
    # a sub-assembly keeps the name of the designer's level its step is drawn on ('ตะแกรงมีลาย', not a second group)
    count: dict[int, dict[str, int]] = {}
    for pid, (step, group, how) in out.items():
        if how == "เลเยอร์" and pid not in loose:
            count.setdefault(step, {})[group] = count.get(step, {}).get(group, 0) + 1
    main = {step: max(c, key=c.get) for step, c in count.items()}
    for pid, (step, _group, how) in out.items():
        if how == "กลุ่ม" and step in main and pid not in loose:
            out[pid] = (step, main[step], how)
    held = [(p.bounds(), out[p.id]) for p in model.parts if p.id in out and out[p.id][2] != "ไม่ทราบ" and p.id not in loose]
    for p in bolts:  # a bolt belongs to what it fastens
        box = p.bounds()
        gaps = [(_gap(box, b), found) for b, found in held]
        nearest = min((g for g, _f in gaps), default=None)
        if nearest is not None and nearest <= 50.0:
            # it touches the two parts it joins: it is fitted with the later one (not: with whichever is listed first)
            step, group, _how = max((f for g, f in gaps if g <= nearest + 1.0), key=lambda f: f[0])
            out[p.id] = (step, s.fasteners.get(step, group), "ชิ้นข้างเคียง")
        else:
            out[p.id] = (s.other, UNSORTED_GROUP, "ไม่ทราบ")
    return out


def tidy_name(text: str) -> str:
    """A name from the CAD file as the technician should read it: the known misspellings corrected."""
    for wrong, right in TRAY_SPELLING:
        text = text.replace(wrong, right)
    text = re.sub(r"(?i)(_\d+)?\.ptn[\d.]*", "", text)  # ZW3D's name for the copies of a pattern
    return re.sub(r"\s+", " ", text).strip()


SIDE = re.compile(r"ซ้าย|ขวา(?!ง)")  # the side as a word: not the ขวา of คานขวาง


def _with_side(name: str, side: str) -> str:
    """'บานพับ_Mirror 02' + ขวา → 'บานพับ ขวา 02' · 'พื้น ซ้าย2_Mirror' + ขวา → 'พื้น ขวา2'."""
    name = MIRROR.sub("", name).strip()
    if not side:
        return name
    name = re.sub(r"(ซ้าย|ขวา)\s*\+\s*(ซ้าย|ขวา)", side, name)  # 'พาดกลางหลังซ้าย+ขวา': the drawing is for both
    if SIDE.search(name):
        return SIDE.sub(side, name)
    m = re.match(r"^(.*?)(\s+\d+)?$", name)
    return f"{m.group(1)} {side}{m.group(2) or ''}"


def rename_part(model: AssemblyModel, part: Part3D, name: str) -> None:
    """A new name for a part; the photo of the real part, kept by name, goes with it. A part of a CAD file keeps the name it
    has there in its note: by that one it is found in the next edition of the drawing."""
    if part.shape == "mesh" and part.step > 0 and not part.fix and IN_FILE not in part.note and name != part.name:
        part.note = " · ".join(x for x in (part.note, IN_FILE + part.name) if x)
    old, part.name = part.name, name
    if old != name and old in model.photos:
        model.photos.setdefault(name, model.photos[old])
        if not any(p.name == old for p in model.parts):
            del model.photos[old]


def tidy_names(model: AssemblyModel, rear: float = 0.0, fresh: frozenset | set = frozenset()) -> int:
    """Names for the technician: misspellings corrected, and ZW3D's '_Mirror' said as a side. With `rear` (+1: the
    rear of the body is at +X, −1: at −X) the side is where the part really is – left and right as seen from behind
    the vehicle looking forward – for a mirrored part and its original alike; without it a mirrored part is called
    ขวา and its original ซ้าย, as RRS draws them. A bolt, nut or washer gets no side: it is the same part on both.
    The name in the file stays in the part's note; a part that has that note and no side in its name was named by the
    user, and keeps it (`fresh`: ids the program has named just now). Returns how many names changed."""
    real = [p for p in model.parts if p.group != REF_GROUP]
    if not real:
        return 0
    lo, hi = model.bounds(real)
    mid, clear = (lo[1] + hi[1]) / 2, max((hi[1] - lo[1]) * 0.02, 1.0)
    twins = {MIRROR.sub("", t).strip() for p in real for t in (p.name, p.group) if MIRROR.search(t)}
    changed = 0
    for p in real:
        mirrored = bool(MIRROR.search(p.name) or MIRROR.search(p.group))
        side = ""
        own = IN_FILE in p.note and p.id not in fresh and not SIDE.search(p.name)
        if (mirrored or p.name in twins or p.group in twins) and not own and not FASTENER.search(_own_words(p.name)):
            off = p.centre()[1] - mid
            if rear and abs(off) > clear:
                side = "ซ้าย" if off * rear < 0 else "ขวา"
            elif not rear:
                side = "ขวา" if mirrored else "ซ้าย"
        name = tidy_name(_with_side(p.name, side) if side or mirrored else p.name)
        if name != p.name:
            if IN_FILE not in p.note:
                p.note = f"{p.note} · {IN_FILE}{p.name}".strip(" ·")
            rename_part(model, p, name)
            changed += 1
        p.group = tidy_name(MIRROR.sub("", p.group).strip())
    return changed


def apply_tray_sequence(model: AssemblyModel, job=None, explode: bool = True,
                        levels: dict[str, str] | None = None, tidy: bool = False) -> dict[str, int]:
    """The 13 steps put on a model: every part goes to its step (see tray_steps; the vehicle stays step 0). A step
    that gets no part becomes a step of work only. With `explode` the parts of each step wait in the direction they
    are fitted from. With `tidy` (a model from a CAD file) the parts also get the groups the technician reads and
    names without misspellings and '_Mirror'. Returns {group: the step most of its parts went to}."""
    levels = levels or {}
    model.parts = [p for p in model.parts if not p.fix]  # the bolts read from the holes: found again in the new steps
    found = tray_steps(model, levels)
    for p in model.parts:
        if p.id in found:
            p.step = found[p.id][0]
    upper = [p for p in model.parts if p.step == 2]
    width = None
    if upper:
        lo, hi = model.bounds(upper)
        width = hi[1] - lo[1]
    model.steps = tray_sequence(job, width)
    for n, step in enumerate(model.steps, 1):
        if not model.parts_of_step(n):
            step.no_parts = True
    real = [p for p in model.parts if p.step > 0]
    rear = 0.0
    if real:
        lo, hi = model.bounds(real)
        mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
        half = [max((hi[i] - lo[i]) / 2, 1.0) for i in range(3)]
        tail = [p for p in real if p.step in (9, 12)]  # the rear is where the tail bar and the lamps are
        head = [p for p in real if p.step == 7]  # … and opposite the headboard
        if tail:
            rear = -1.0 if sum(p.centre()[0] for p in tail) / len(tail) < mid[0] else 1.0
        elif head:
            rear = 1.0 if sum(p.centre()[0] for p in head) / len(head) < mid[0] else -1.0
    if explode and real:
        auto_explode(model)  # what no rule below covers (small parts, bolts) moves away from the middle
        back = rear or 1.0
        lift = {1: 0.0, 2: 450.0, 3: 650.0, 7: 800.0}  # the lower frame lies on the jig; the rest comes down onto it
        for p in real:
            c = p.centre()
            if p.step in lift:
                p.explode = [0.0, 0.0, lift[p.step]]
            elif p.step in (8, 10):  # sides out to their side; a tailgate out to the rear
                along, across = (c[0] - mid[0]) / half[0], (c[1] - mid[1]) / half[1]
                if p.step == 8 and abs(along) > abs(across) and along * back > 0:
                    p.explode = [back * 600.0, 0.0, 0.0]
                else:
                    p.explode = [0.0, 550.0 if across >= 0 else -550.0, 0.0]
            elif p.step in (9, 12):
                p.explode = [back * 600.0, 0.0, 0.0]
    for p in model.parts:
        if p.id in levels:
            p.level = levels[p.id]  # the next sorting knows it without the other file
    if tidy:
        sorted_parts = [p for p in model.parts if p.id in found]
        base = {p.id: _base_group(p) for p in sorted_parts}
        fresh = _name_known(model, TRAY_SORTING, sorted_parts, base)  # the sides are told from what the file calls a part …
        tidy_names(model, rear, fresh)
        for p in sorted_parts:  # … and only then does the part get the group the technician reads
            p.file_group, p.group, p.auto_group = base[p.id], found[p.id][1], found[p.id][1]
    where: dict[str, dict[int, int]] = {}
    for p in model.parts:
        count = where.setdefault(p.group, {})
        count[p.step] = count.get(p.step, 0) + 1
    return {g: max(c, key=c.get) for g, c in where.items()}


def tray_unsorted(model: AssemblyModel, levels: dict[str, str] | None = None) -> list[Part3D]:
    """The parts whose name, group and level do not say which step they belong to."""
    found = tray_steps(model, levels)
    return [p for p in model.parts if p.id in found and found[p.id][2] == "ไม่ทราบ"]



# --------------------------------------------------------------------------- the 15 steps of a dump body
# A draft order for กระบะดั้มพ์ (RRS to confirm), from the STEP "งานประกอบ ford" (22 Dec 2026): the body is welded on
# the jig, the sub-frame with its chassis brackets on another; on the vehicle the sub-frame is bolted to the chassis
# mounts, the hoist goes on it and the body is lowered onto the rear pivot; the rest is fitted on the vehicle. BEMM 5.1.7:
# the sub-frame runs the full length and carries the motor, pump, reservoir, pivot and ram.
DUMP_PHASES = ("จิ๊ก – ตัวกระบะ", "จิ๊ก – โครงล่าง", "ขึ้นรถ", "งานบนรถ")
# the words of the designer, and those RRS uses in its brochure and warranty booklet: แก๊ปหน้า (the headboard with the
# guard over the cab), บานสวิง (the rear frame that swings from the top of the rear posts), คันกลอน, ราวบน, ราวล่าง
DUMP_NAMED = [
    ("โครงล่าง (ซับเฟรม)", 5, ("ลูกยางกันกระแทก ตัวล่าง",)),
    ("โครงบน (คานกระบะ)", 1, ("ลูกยางกันกระแทก", "ลูกกลิ้งใต้กระบะ", "กระดูกข้าง")),
    # "ford cran": a body behind a crane – the front of its sub-frame, with legs down to the chassis, carries the crane
    ("แก๊ปหน้า", 3, ("ราว เครน", "ราวเครน", "หน้าโปร")),
    ("ฐานเครน", 5, ("ขาเครน", "เครน", "crane")),
    ("ขายึดแชสซี", 5, ("ford 1-3", "ขาเต้า", "ขาเตา", "ขาเต่า", "ขา ที่")),  # 'ขาเตา 4' in the file: the 4th chassis bracket
    ("บานพับหัวอัดจารบี", 11, ("บานพับ", "hinge")),
    ("จุดหมุนบานสวิง", 11, ("จุดหมุนบานสวิง", "ประกับบานสวิง", "หูบน", "หูใน")),
    ("บานสวิง", 11, ("บานสวิง", "กล่องท้าย", "กล่องหลัง")),  # 'กล่องท้าย คอกสูง' in the file
    ("คันกลอน", 11, ("กลอน", "หูข้าง")),  # 'หูข้าง ฝา': the hook the latch lever locks into
    ("ราวล่าง", 12, ("ราวล่าง", "หน้าแปรน ราวข้าง", "หน้าแปลน ราวข้าง")),
    ("กรอบไฟท้าย", 4, ("กรอบไฟ", "ขาไฟ")),
    ("ตะขอผ้าใบ", 4, ("ตะขอ",)),
    ("กรอบฝาถังน้ำมัน", 4, ("กรอบฝาถัง",)),
    ("แก๊ปหน้า", 3, ("แก๊ปหน้า", "บังอาย", "ราวบนด้านหน้า", "ท่อราวหน้า", "กันหัว")),
    ("จุดหมุนท้าย", 10, ("หูช้าง",)),
    ("ชุดยกไฮดรอลิก", 8, ("กระบอก", "มือเสือ", "แกน", "เพลา", "ข้าง ยาว", "ข้างยาว", "damp", "hoist", "cylinder")),
    # the frames by their own long names ('6.โครงชิ้นล่าง เหล็กตัว C … 2400 mm'): one group each for the technician
    ("โครงล่าง (ซับเฟรม)", 5, ("โครงชิ้นล่าง", "โครงล่าง", "ซับเฟรม", "subframe")),
    ("โครงบน (คานกระบะ)", 1, ("โครงชิ้นบน", "โครงบน")),
    ("บังโคลน", 12, ("บังโคลน", "บังโครน", "fender")),  # 'ขายึดบังโคลน' too: it is fitted with the mudguard
    ("คอเติมน้ำมัน", 13, ("ฝาถัง", "ฝาทัง", "คอเติม", "น้ำมัน", "fuel")),
    ("ราวบน (ตะแกรงคอกสูง)", 11, ("ตะแกง", "ตะแกรง", "ราวบน", "กล่อง ราว")),  # before ฝาท้าย: 'ฝาท้าย ตะแกง'
    ("ฝาข้าง ฝาท้าย", 11, ("ฝาข้าง", "ฝาท้าย", "ปลายฝา", "ฉากข้าง")),
    ("ราวล่าง", 12, ("ราวข้าง", "ราวหน้า")),  # the tube under the side, before and behind the wheel
    ("เสาหัว–ท้าย", 3, ("เสา", "กล่องหัว")),
    ("พื้น กระดูกพื้น", 2, ("กระดูกพื้น", "พื้น", "พิ้น", "floor")),
    ("โครงล่าง (ซับเฟรม)", 5, ("แผ่นปิด",)),
    ("โครงบน (คานกระบะ)", 1, ("mo10", "rrs")),  # 'rrs': the front beam with the name
]
DUMP_RULES = [
    *DUMP_NAMED,
    ("สลักแท่นยึด", 7, ("สลัก", "น็อต", "bolt", "nut", "washer")),
    ("ไฟท้าย ป้าย กล้อง", 14, ("ไฟ", "ป้าย", "กล้อง", "lamp", "light")),
]
DUMP_OTHER = 4  # small welded parts, and what no rule knows
# the parts of "งานประกอบ ford" whose names in the file say nothing or something else, named from their shape, their place
# and the photos of RRS (docs/DUMP_BODY_INSTALL.md, section 4.1: what each was, how sure it is)
DUMP_KNOWN = (
    Known("rrs", (49.6, 100.0, 1895.0), "โครงชิ้นบน คานขวางหน้า", "โครงบน (คานกระบะ)", 1),
    Known("mo10 new", (35.0, 84.9, 391.9), "กระดูกข้าง", "โครงบน (คานกระบะ)", 1),
    Known("part1", (29.0, 46.0, 258.0), "แผ่นรับลูกยางกันกระแทก ตัวบน", "โครงบน (คานกระบะ)", 1),
    Known("part22", (58.7, 112.9, 126.6), "ขายึดลูกกลิ้งใต้กระบะ", "โครงบน (คานกระบะ)", 1),
    Known("part003", (353.0, 888.7, 1800.0), "แผงแก๊ปหน้า", "แก๊ปหน้า", 3),
    Known("part002", (124.4, 181.4, 556.7), "แผ่นประกบในบังอาย", "แก๊ปหน้า", 3),
    Known("p6", (20.4, 89.2, 914.2), "แผ่นปิดปลายแก๊ปหน้า", "แก๊ปหน้า", 3),
    Known("เสา 80 แก้ไขแบบใหม่ เสาหน้า", (52.2, 266.0, 885.5), "เสา 80 เสาหน้า", "เสาหัว–ท้าย", 3),
    Known("เสา 80 แก้ไขแบบใหม่ ขวา", (52.2, 227.5, 885.5), "เสา 80 เสาหลัง", "เสาหัว–ท้าย", 3),
    Known("part011", (105.0, 170.0, 388.0), "กรอบไฟท้าย", "กรอบไฟท้าย", 4),
    Known("ฝาทังนำ้ม้น", (39.0, 129.0, 209.0), "กรอบฝาถังน้ำมัน", "กรอบฝาถังน้ำมัน", 4),
    Known("3.โครงชิ้นบน เหล็กราง 1 ตัว ขนาด 4 นิ้ว 10 cm(กลาง ชิ้นหน้า ) hilux revo new 2020 แก้ไข", (50.0, 100.0, 1120.0), "โครงชิ้นล่าง คานขวางกลาง", "โครงล่าง (ซับเฟรม)", 5),
    Known("p1.2", (29.0, 30.0, 233.0), "แผ่นรับลูกยางกันกระแทก ตัวล่าง", "โครงล่าง (ซับเฟรม)", 5),
    Known("ford 1-3 ขวา", (75.0, 99.0, 130.0), "ขาเต้า 1-3", "ขายึดแชสซี", 5),
    Known("ขาเตา 4 แบบใหม่", (75.0, 105.0, 135.0), "ขาเต้า 4 (ตัวท้าย)", "ขายึดแชสซี", 5),
    Known("ข้างกระบอกดั้มพ์", (29.0, 245.3, 663.1), "ข้างกระบอกดั้มพ์ ซ้าย", "ชุดยกไฮดรอลิก", 8),
    Known("ข้างกระบอกดั้มพ์1", (29.0, 245.3, 663.1), "ข้างกระบอกดั้มพ์ ขวา", "ชุดยกไฮดรอลิก", 8),
    Known("part001 damp", (5.0, 226.3, 659.0), "แผ่นเสริมข้างกระบอกดั้มพ์ ซ้าย (โลโก้ RRS)", "ชุดยกไฮดรอลิก", 8),
    Known("part009(default)", (9.0, 226.3, 659.1), "แผ่นเสริมข้างกระบอกดั้มพ์ ขวา (โลโก้ RRS หนา 9 มม.)", "ชุดยกไฮดรอลิก", 8),
    Known("part001 damp 2", (5.0, 226.3, 659.0), "แผ่นเสริมข้างกระบอกดั้มพ์ ขวา (แบบเว้ากลาง)", "ชุดยกไฮดรอลิก", 8),
    Known("part002(default)", (60.8, 64.9, 256.0), "แผ่นขวางยึดข้างกระบอกดั้มพ์", "ชุดยกไฮดรอลิก", 8),
    Known("part003(default)", (9.0, 85.7, 126.6), "แผ่นเสริมปลายข้างยาว (ด้านท้ายรถ)", "ชุดยกไฮดรอลิก", 8),
    Known("part004(default)", (9.0, 77.3, 127.0), "แผ่นเสริมปลายข้างยาว (ด้านหน้ารถ)", "ชุดยกไฮดรอลิก", 8),
    Known("ข้าง ยาว1", (30.0, 74.6, 75.2), "บู๊ชปลายข้างยาว 75 มม. (ด้านท้ายรถ)", "ชุดยกไฮดรอลิก", 8),
    Known("ข้าง ยาว1", (30.0, 64.8, 65.3), "บู๊ชปลายข้างยาว 65 มม. (ด้านหน้ารถ)", "ชุดยกไฮดรอลิก", 8),
    Known("มือเสือ", (45.0, 58.8, 59.4), "บู๊ชมือเสือ", "ชุดยกไฮดรอลิก", 8),
    Known("เพลา บน", (55.0, 62.6, 62.6), "บู๊ชเพลาบน", "ชุดยกไฮดรอลิก", 8),
    Known("กระบอก ตัวนอก", (52.2, 102.0, 104.4), "เกลียวปากกระบอกดั้มพ์", "ชุดยกไฮดรอลิก", 8),
    Known("แกน", (97.6, 227.7, 561.1), "ก้านลูกสูบกระบอกดั้มพ์", "ชุดยกไฮดรอลิก", 8),
    Known("แกนตัวบน", (64.6, 87.9, 166.0), "หัวก้านลูกสูบกระบอกดั้มพ์", "ชุดยกไฮดรอลิก", 8),
    Known("แกนตัวบน", (44.2, 44.5, 290.0), "เพลาบน", "ชุดยกไฮดรอลิก", 8),
    Known("มือเสือ", (64.0, 104.0, 135.0), "มือเสือ", "ชุดยกไฮดรอลิก", 8),
    Known("กระบอก ตัวนอก", (112.7, 249.8, 502.0), "กระบอก ตัวนอก", "ชุดยกไฮดรอลิก", 8),
    Known("กระบอก ฝา", (41.8, 110.1, 112.0), "กระบอก ฝา", "ชุดยกไฮดรอลิก", 8),
    Known("เพลาหลัง", (43.6, 44.0, 340.0), "เพลาหลัง", "ชุดยกไฮดรอลิก", 8),
    Known("เพลาหน้า", (43.6, 44.0, 355.0), "เพลาหน้า", "ชุดยกไฮดรอลิก", 8),
    Known("เพลาหลัง", (30.0, 39.2, 39.6), "ปลายเพลาหลัง", "ชุดยกไฮดรอลิก", 8),
    Known("เพลาหน้า", (39.2, 39.6, 45.0), "ปลายเพลาหน้า", "ชุดยกไฮดรอลิก", 8),
    Known("part022", (19.0, 90.0, 90.0), "บานพับหัวอัดจารบี ตัวบน", "บานพับหัวอัดจารบี", 11),
    Known("part022", (21.2, 44.7, 60.0), "บานพับหัวอัดจารบี ตัวล่าง", "บานพับหัวอัดจารบี", 11),
    Known("uni 5931-8.8_3", (9.8, 9.9, 22.0), "สกรูหัวจม M6×16 ยึดบานพับ", "บานพับหัวอัดจารบี", 11),
    Known("uni 5931-8.8_5", (9.8, 9.9, 20.0), "สกรูหัวจม M6×14 ยึดบานพับ", "บานพับหัวอัดจารบี", 11),
    Known("spring pin iso13337-4x50", (4.5, 4.5, 50.0), "สลักสปริงบานพับ Ø4×50", "บานพับหัวอัดจารบี", 11),
    Known("part013", (44.2, 44.2, 100.7), "สลักจุดหมุนบานสวิง", "จุดหมุนบานสวิง", 11),
    Known("part013", (36.4, 39.0, 120.0), "ประกับจุดหมุนบานสวิง ตัวบน", "จุดหมุนบานสวิง", 11),
    Known("part013", (36.4, 40.0, 120.0), "ประกับจุดหมุนบานสวิง ตัวล่าง", "จุดหมุนบานสวิง", 11),
    Known("กล่องท้าย คอกสูง", (38.0, 75.0, 875.0), "เสากล่องท้าย คอกสูง", "บานสวิง", 11),
    Known("กล่องท้าย คอกสูง", (38.0, 75.0, 1900.0), "คานล่างกล่องท้าย คอกสูง", "บานสวิง", 11),
    Known("ansib18236mvb_m16l80", (27.0, 31.2, 90.8), "โบลต์ M16×80 ยึดประกับบานสวิง", "จุดหมุนบานสวิง", 11),
    Known("p7", (25.0, 50.0, 400.0), "ฉากปิดปลายฝา", "ฝาข้าง ฝาท้าย", 11),
    Known("part009", (15.7, 154.6, 156.7), "คันกลอนข้าง", "คันกลอน", 11),
    Known("part010", (15.7, 156.7, 204.6), "คันกลอนท้าย", "คันกลอน", 11),
    Known("part007", (50.0, 50.6, 76.3), "หูร้อยคันกลอนท้าย", "คันกลอน", 11),
    Known("หูข้าง ฝา", (6.0, 44.4, 78.3), "หูล็อกคันกลอน", "คันกลอน", 11),
    Known("part004", (21.9, 65.0, 127.1), "เหล็กคั่นราวบน", "ราวบน (ตะแกรงคอกสูง)", 11),
    Known("part005", (20.0, 40.0, 120.8), "เหล็กคั่นราวบน ปลายตะแกรงท้าย", "ราวบน (ตะแกรงคอกสูง)", 11),
    Known("ราวข้าง", (48.6, 379.0, 960.1), "ราวล่างหน้าล้อ", "ราวล่าง", 12),
    Known("part006", (48.5, 320.0, 953.3), "ราวล่างหลังล้อ", "ราวล่าง", 12),
    Known("หน้าแปรน ราวข้าง หัว-ท้าย หลัง1", (30.0, 52.0, 90.0), "หน้าแปลนราวล่าง", "ราวล่าง", 12),
    Known("part002", (109.0, 131.0, 168.0), "เท้าขาเครน", "ฐานเครน", 5),
    Known("part004", (33.0, 44.7, 394.0), "กระดูกพื้น หน้า", "พื้น กระดูกพื้น", 2),
    Known("part005", (33.0, 45.6, 542.0), "กระดูกพื้น หลัง", "พื้น กระดูกพื้น", 2),
    Known("ฝาทังนำ้ม้น 2", (2.0, 118.0, 164.2), "ฝาถังน้ำมัน", "คอเติมน้ำมัน", 13),
)
# The names RRS got back in the STEP: a product of several bodies has one name there, its bodies are told by size.
DUMP_UNITS = {
    "บานพับหัวอัดจารบี (ชุด)": "part022", "ประกับจุดหมุนบานสวิง (ชุดพร้อมสลัก)": "part013",
    "กรอบบานสวิง (กล่องท้าย คอกสูง)": "กล่องท้าย คอกสูง", "บู๊ชปลายข้างยาว 75 และ 65 มม.": "ข้าง ยาว1",
    "มือเสือ (พร้อมบู๊ช)": "มือเสือ", "เพลาบน (พร้อมหัวก้านลูกสูบกระบอกดั้มพ์)": "แกนตัวบน",
}
DUMP_SORTING = Sorting(DUMP_NAMED, DUMP_RULES, DUMP_OTHER, {7: "สลักแท่นยึด", 8: "สลักชุดยก", 10: "สลักจุดหมุน"}, None,
                       DUMP_KNOWN, DUMP_UNITS)
DUMP_WORDS = ("กระบอก", "มือเสือ", "หูช้าง", "ดั้มพ์", "ดัมพ์", "hoist", "tipper")  # only a dump body has these


BRING = 600.0  # mm: how far above its place a whole body waits that a step brings (Step.brings)


def dump_sequence(job=None) -> list[Step]:
    """The 15 steps of a dump body. `job` gives the cab (the chassis mounts), the bolts and their torque."""
    from .install_manual import CABS

    cab = CABS.get(getattr(job, "cab", "single"), CABS["single"])
    pairs, spacing = len(cab.mount_spacing) + 1, " / ".join(f"{s:,}" for s in cab.mount_spacing)
    ford = bool(cab.mount_spacing)  # else a vehicle whose mounts the program does not know
    torque = _torque_text(job) if job is not None else "M12 เกรด 10.9: 95–125 Nm"
    gap = f" – งานนี้ {job.cab_gap:g} มม." if job is not None else ""
    body, sub, lift, on = DUMP_PHASES
    stand = "ห้ามเข้าใต้กระบะที่ยกค้างโดยไม่ใส่ขาค้ำนิรภัย"
    return [
        Step("เชื่อมโครงบน (คานกระบะ)", "วางคานตามยาวและคานขวางของตัวกระบะบนจิ๊ก แต้มเชื่อม ตรวจทแยงมุม แล้วเชื่อมจริง",
             check="ระยะทแยงมุมสองแนวเท่ากัน · คานตามยาวขนานกัน", tools="จิ๊ก ฉาก ตลับเมตร เครื่องเชื่อม", phase=body),
        Step("ปูพื้นและกระดูกพื้น", "เชื่อมกระดูกพื้นใต้แผ่นพื้น ปูแผ่นพื้นบนโครงบน กดให้แนบ แล้วเชื่อม",
             check="แนบสนิท ไม่กระดก รอยต่อแผ่นพื้นเชื่อมเต็ม", tools="ปากกาจับ เครื่องเชื่อม", phase=body),
        Step("ตั้งเสาหัว–ท้าย แก๊ปหน้า และบังอาย",
             "ตั้งเสาหัวและเสาท้ายซ้าย–ขวา เชื่อมแผงแก๊ปหน้าเข้ากับเสาหัว พร้อมบังอายที่ยื่นคลุมหลังคาเก๋งและราวบนด้านหน้า",
             check="เสาตั้งฉากกับพื้น · บังอายสูงกว่าหลังคาเก๋งอย่างน้อย 30 มม. เมื่อกระบะลงสุด", tools="ฉาก ระดับน้ำ เครื่องเชื่อม",
             ref="1.11.1 H", phase=body),
        Step("ชิ้นเชื่อมย่อยและเก็บงานเชื่อม", "เชื่อมกรอบไฟท้ายใต้มุมท้าย กรอบฝาถังน้ำมันใต้ขอบพื้น และชิ้นเล็กตามตำแหน่งในภาพ เจียรแต่งแล้วทาสีกันสนิมรอยเชื่อม",
             tools="ตลับเมตร เครื่องเชื่อม สีกันสนิม", ref="5.5", phase=body),
        Step("เชื่อมโครงล่าง (ซับเฟรม) และขายึดแชสซี",
             "เชื่อมโครงล่างยาวต่อเนื่องเต็มความยาว พร้อมขายึดแชสซีให้ตรงแท่นยึดของ Ford ทุกคู่ "
             "และจุดรับชุดยก ปั๊ม มอเตอร์ ถังน้ำมัน และจุดหมุนท้าย",
             check=f"ขายึด {pairs} คู่ ห่าง {spacing} มม. ตรงแท่นยึด {cab.name} (Ford) · โครงล่างยาวถึงหลังเก๋ง" if ford else
             "ขายึดตรงแท่นยึดของรถทุกคู่ (วัดจากรถจริง) · โครงล่างยาวถึงหลังเก๋ง",
             tools="จิ๊ก ตลับเมตร เครื่องเชื่อม", ref="5.1.7 / 5.1.4", phase=sub, without=body),
        Step("วางโครงล่างบนแท่นยึดแชสซี",
             "ทำความสะอาดหน้าแท่นยึดทุกจุด ตรวจแนวท่อ DEF และสายไฟใต้รางแชสซี ยกโครงล่างวางให้ขายึดนั่งเต็มหน้าแท่นทุกจุด "
             "โดยไม่ต้องงัด ปลายหน้าเว้นระยะจากหลังแชสซี",
             check=f"ช่องห่างหลังเก๋งอย่างน้อย 28 มม. (Ford){gap} · ใช้แท่นยึดครบทุกจุด", tools="เครน/รอก ตลับเมตร",
             ref="5.1.7 / 5.1.4 / 3.2.1", warning="ห้ามเจาะหรือเชื่อมแชสซีเพิ่ม เว้นแต่ตามคู่มือ Ford ข้อ 5.6.4",
             phase=lift, without=body, brings=sub, no_parts=True),
        Step("ขันสลักยึดกับแท่นยึด",
             "ใส่สลักพร้อมแหวนหนาและน็อตล็อกทุกแท่น ขันมือให้ครบก่อน แล้วขันแรงบิดไล่จากกลางออกหัว–ท้าย ทำเครื่องหมายสี",
             torque=torque, check="ตามคู่มือ Ford: ขั้นต่ำ M12 เกรด 10.9 · แหวน Ø50×5 · ขันครบทุกตัว",
             tools="ประแจวัดแรงบิด บล็อก ปากกาเคมี", ref="5.1.4 / 1.12",
             warning="ผิวสัมผัสระหว่างแท่นยึดกับขายึดห้ามเป็นสีฝุ่น", phase=lift, without=body),
        Step("ติดตั้งชุดยกไฮดรอลิก", "ยึดชุดยก (กระบอกไฮดรอลิก แขนกรรไกร เพลา) บนโครงล่าง ทาจาระบีทุกเพลา ใส่ปิ้นล็อก",
             check="ชุดยกยึดบนโครงล่าง ไม่ยึดบนแชสซี · เพลาหมุนคล่อง ปิ้นล็อกครบ", tools="ประแจ ปืนอัดจาระบี เครน/รอก",
             ref="5.1.7", phase=lift, without=body),
        Step("ชุดต้นกำลัง: มอเตอร์ ปั๊ม ถังน้ำมัน และท่อ",
             "ยึดชุดต้นกำลังไฮดรอลิกบนโครงล่าง ต่อท่อไฮดรอลิกถึงกระบอก ท่อไม่เสียดสี ไม่ใกล้ท่อไอเสีย",
             check="ข้อต่อแน่น ไม่รั่ว · ท่อมีระยะยืดพอตลอดช่วงยก", tools="ประแจ ประแจปากตาย",
             ref="5.1.7 / 5.1.4", phase=lift, without=body, no_parts=True,
             items=[{"name": "ชุดต้นกำลังไฮดรอลิก 12 V (มอเตอร์ + ปั๊ม + ถังน้ำมัน)", "qty": 1},
                    {"name": "ท่อไฮดรอลิก + ข้อต่อ", "qty": ""}, {"name": "น้ำมันไฮดรอลิก", "qty": ""}]),
        Step("วางตัวกระบะลงบนจุดหมุนท้าย",
             "ยกตัวกระบะวางบนโครงล่าง สอดเพลาจุดหมุนท้ายทั้งสองข้าง ต่อหัวกระบอกเข้ากับตัวกระบะ",
             check="จุดหมุนสองข้างอยู่แนวเดียวกัน · ตัวกระบะนั่งบนโครงล่างเต็มแนว", tools="เครน/รอก ประแจ ปืนอัดจาระบี",
             ref="5.1.7", warning=stand, phase=lift, brings=body),
        Step("แขวนบานสวิง ฝาข้าง ฝาท้าย และราวบน",
             "แขวนกรอบบานสวิงที่หัวเสาท้ายด้วยสลักและประกับ ตั้งฝาข้างซ้าย–ขวาและฝาท้าย ใส่ราวบน (ตะแกรงคอกสูง) "
             "ขันบานพับหัวอัดจารบีใต้ฝาทุกจุด ติดคันกลอน ปรับกลอน เปิด–ปิดทดสอบ แล้วอัดจาระบีบานพับ",
             check="ปิดสนิท คันกลอนล็อกครบ · บานสวิงเปิดออกได้ตอนยกเท", tools="ประแจ ประแจหกเหลี่ยม ปืนอัดจาระบี", phase=on),
        Step("ติดบังโคลน ขายึดบังโคลน และราวล่าง",
             "ยึดบังโคลนซ้าย–ขวา ตรวจระยะห่างจากยางตลอดช่วงยุบ–ยืดของช่วงล่าง ติดราวล่างหน้าล้อและหลังล้อ",
             check="ระยะห่างยางตามคู่มือ Ford · บังโคลนไม่ยื่นเกินแนวตัวรถ", tools="ประแจ ตลับเมตร",
             ref="5.1.3 / 1.11.1 J", phase=on),
        Step("ติดคอเติมน้ำมันและท่อหายใจ",
             "ยึดคอเติมน้ำมันกับโครงล่าง (ไม่ใช่ตัวกระบะที่ยก) เดินท่อหายใจถังน้ำมันและเฟืองท้าย",
             check="มุมปากเติมอย่างน้อย 30° ปลายท่อหายใจสูงจากพื้นอย่างน้อย 850 มม. (Ford)", tools="ตลับเมตร ระดับองศา",
             ref="3.3.2 / 3.3.3 / 3.3.4", warning="ขายึดคอเติมต้องนำไฟฟ้าและต่อกราวด์ถึงแชสซี", phase=on),
        Step("ไฟท้าย ป้าย กล้องถอย สายไฟปั๊ม และสวิตช์ในเก๋ง",
             "ยึดไฟท้าย ป้ายทะเบียน กล้องถอย เดินสายผ่านยางกันน้ำ · สายบวกมอเตอร์ปั๊มจากขั้ว M6 สำรองที่ PDB ผ่านฟิวส์ "
             "กราวด์ที่แท็บกราวด์กระแสสูงของ BMS หรือจุดกราวด์ตัวรถ · สวิตช์หลักในเก๋ง ทำงานเฉพาะเมื่อเครื่องยนต์ติด",
             torque="ขั้ว M6: 9 Nm", check="ไฟติดครบ ขอบล่างโคมสูงจากพื้นอย่างน้อย 500 มม. (Ford) · ห้ามต่อขั้วลบแบต",
             tools="ชุดย้ำสาย ท่อหด มัลติมิเตอร์", ref="4.6.3 / 4.2.1 / 4.2.3 / 5.1.7",
             warning="ห้ามต่อไฟท้ายใหม่เข้าวงจรไฟท้ายเดิมโดยตรง", phase=on,
             items=[{"name": "สวิตช์ควบคุมยกเท (ในเก๋ง)", "qty": 1}, {"name": "ฟิวส์/เบรกเกอร์ไฟมอเตอร์ปั๊ม", "qty": 1},
                    {"name": "สายไฟมอเตอร์ + หางปลา M6 90°", "qty": ""}]),
        Step("ทดสอบยกเทและตรวจขั้นสุดท้าย",
             "ยกเทเต็มช่วง (กระบะเปล่า) อย่างน้อย 3 รอบบนพื้นราบแข็ง ตรวจรั่ว เติมน้ำมันไฮดรอลิก ขันซ้ำทุกจุดยึด "
             "ชั่งน้ำหนักเพลาหน้า/หลัง สแกนรหัสเสีย แล้วบันทึกผล",
             check="ไม่ชนเก๋ง สายไฟ ท่อ ตลอดช่วงยก · ขาค้ำนิรภัยใช้ได้ · น้ำหนักเพลาไม่เกินพิกัด",
             tools="ขาค้ำนิรภัย ประแจวัดแรงบิด เครื่องชั่ง เครื่องสแกน", ref="5.1.7 / 1.12 / 1.13.3", warning=stand,
             phase=on, no_parts=True),
    ]


def dump_sequence_fits(model: AssemblyModel) -> int:
    """How many names of the model are those of a dump body's own parts (a hoist, a rear pivot): 0 = not a dump body."""
    texts = {_own_words(t) for p in model.parts if p.group != REF_GROUP for t in (p.group, p.name)}
    return sum(1 for t in texts if any(w in t for w in DUMP_WORDS))


def dump_unsorted(model: AssemblyModel) -> list[Part3D]:
    found = tray_steps(model, sorting=DUMP_SORTING)
    return [p for p in model.parts if p.id in found and found[p.id][2] == "ไม่ทราบ"]


# the turn of a group inside its step: what must be there before the next can be fitted
DUMP_TURNS = {
    1: (("คาน",), ("กระดูกข้าง",), ("ลูกยาง", "ลูกกลิ้ง")), 2: (("กระดูก",), ("พื้น",)),
    3: (("เสา",), ("แผง", "แก๊ปหน้า", "หน้าโปร"), ("บังอาย",), ("ราว",)),
    5: (("โครงชิ้นล่าง", "โครงล่าง"), ("ขาเต้า", "ขา ที่", "เครน", "ลูกยาง", "แผ่นปิด")),
    # the swing frame lies with its two pins in the lower halves of the clamps; then the upper halves go on
    11: (("บานสวิง ตัวล่าง",), ("กล่องท้าย", "กล่องหลัง", "หูบน", "หูใน", "สลักจุดหมุนบานสวิง"), ("บานสวิง ตัวบน",), ("ฝาข้าง", "ฝาท้าย"),
         ("ฝาท้าย ตะแกรง", "ตะแกรง", "ราวบน"), ("บานพับ",), ("หูล็อกคันกลอน", "หูร้อยคันกลอน"), ("คันกลอน",)),
    12: (("ขายึดบังโคลน", "ขาบังโคลน"), ("บังโคลน",), ("ราว", "หน้าแปลน")), 13: (("กรอบ", "ฝา"),),
}
# welded to another part before it is fitted: goes in with the nearest of those
DUMP_RIDERS = (("ฉาก", "ฝา"), ("คั่น", "ตะแกรง"), ("กล่อง ราว", "ตะแกรง"), ("ปิดเสา", "เสา "), ("เสริมตัวเสา", "เสา "), ("แผ่นปิดปลายแก๊ป", "แผง"),
               ("แผ่นประกบใน", "บังอาย"))
LAST_TURN = 20  # the bolts, screws and pins of a step come when all the rest is in place


def _turn_of(step: int, p: Part3D) -> int:
    turns = DUMP_TURNS.get(step, ())
    best = [(max(len(w) for w in words if w in p.name), n) for n, words in enumerate(turns) if any(w in p.name for w in words)]
    best = max(best, key=lambda b: (b[0], -b[1])) if best else (0, 0)
    if (FASTENER.search(p.name) or p.name.startswith("สลัก")) and best[0] < 12:  # 'โบลต์ … ยึดประกับบานสวิง' is a bolt all the same
        return LAST_TURN
    return best[1]


def _rides_with(p: Part3D, parts: list[Part3D]) -> Part3D | None:
    host = next((h for w, h in DUMP_RIDERS if p.name.startswith(w)), None)
    if host is None:
        return None
    lo, hi = p.bounds()

    def gap(q: Part3D) -> float:
        a, b = q.bounds()
        return sum(max(a[i] - hi[i], lo[i] - b[i], 0.0) for i in range(3)) + 1e-3 * math.dist(p.centre(), q.centre())

    others = [q for q in parts if q is not p and host in q.name and not any(q.name.startswith(w) for w, _h in DUMP_RIDERS)]
    return min(others, key=gap, default=None)


def _dump_ways(model: AssemblyModel, groups: dict[str, str], rear: float) -> None:
    """For every part of a dump body, the turn it is fitted in and the way it comes in (`fitting`): what is fitted as one
    piece moves as one, screws and pins each along their own hole."""
    from . import fitting

    shapes = fitting.Shapes()
    real = [p for p in model.parts if p.step > 0]
    lo, hi = model.bounds(real)
    mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
    back, front = ("+x", "-x") if rear > 0 else ("-x", "+x")
    there: dict[str, list[Part3D]] = {"body": [], "frame": []}  # two jobs until step 10 puts the one on the other
    for n in range(1, len(model.steps) + 1):
        parts = model.parts_of_step(n)
        place = "body" if n <= 4 or n >= 10 else "frame"
        if n == 10:
            there["body"] = there["body"] + there["frame"]
        for p in parts:
            p.turn = _turn_of(n, p)
        riders = {p.id: host for p in parts if (host := _rides_with(p, parts)) is not None}
        for p in parts:
            if p.id in riders:
                p.turn = riders[p.id].turn
        for k, turn in enumerate(sorted({p.turn for p in parts})):
            small = turn == LAST_TURN and n != 8
            families: dict[tuple, dict[str, list[Part3D]]] = {}  # what is fitted alike → its units, left and right
            for p in (p for p in parts if p.turn == turn and p.id not in riders):
                c = p.centre()
                side = "" if abs(c[1] - mid[1]) < 0.25 * (hi[1] - lo[1]) else "L" if c[1] < mid[1] else "R"
                end = (c[0] - mid[0]) * rear > 0.42 * (hi[0] - lo[0])
                hole = tuple(fitting.along(shapes, p)) if small else ()
                name = SIDE.sub("", re.sub(r"\s+\d+$", "", p.name)).strip()
                if small:
                    key = (p.id, side, end, hole)
                elif n in (2, 8, 10) or (n in (1, 5) and not k) or (n == 11 and turn == 1):
                    key, side = ("all", "", end and n == 11, ()), ""  # in one piece, or one after the other from above
                elif n == 5:
                    key = (name, side != "", False, ())
                else:
                    key = (name if n == 11 and turn > 4 else groups.get(p.id, p.group), side != "", end, ())
                families.setdefault(key, {}).setdefault(side if n != 5 else p.id, []).append(p)
            for (_name, outer, at_back, hole), units in families.items():
                sided = []
                for unit in units.values():
                    left = sum(p.centre()[1] for p in unit) / len(unit) < mid[1]
                    sided.append((unit, {"up": "+z", "down": "-z", "back": back, "front": front,
                                         "out": "-y" if left else "+y", "in": "+y" if left else "-y"}))
                if hole:  # a screw: along its own axis, its head outside
                    words = {v: w for w, v in sided[0][1].items()}
                    ways = sorted((words[h] for h in hole), key=lambda w: w not in ("out", "back"))
                elif n in (2, 8, 10) or (n in (1, 5) and not k) or (n == 11 and turn in (0, 2)):
                    ways = ["up"]
                elif n == 11 and turn == 1:
                    ways = ["up", "back"]
                elif n == 3:
                    ways = ["up", "front", "out", "back", "in"]
                elif n == 5:
                    ways = ["out", "down", "back", "front", "in", "up"] if outer else ["up", "down", "in", "out", "back", "front"]
                elif n == 4:
                    ways = ["out", "down", "back", "front", "up"] if outer and not at_back else ["down", "back", "out", "front", "up"]
                elif at_back:
                    ways = ["back", "out", "up", "down", "in", "front"]
                else:
                    ways = ["out", "down", "up", "back", "front", "in"] if outer else ["down", "back", "up", "front", "out", "in"]
                if n in (4, 5) and sum(p.centre()[0] - mid[0] for unit, _a in sided for p in unit) * rear < 0:  # near the front end
                    ways = [{"back": "front", "front": "back"}.get(w, w) for w in ways]
                length = max(float((shapes.box(p)[1] - shapes.box(p)[0]).max()) for unit, _a in sided for p in unit)
                way, _share = fitting.way_out(shapes, sided, there[place], ways, min(length * 1.1, 90.0) if small else 350.0)
                if n in (8, 10):
                    far = 450.0 if n == 8 else BRING
                else:
                    far = 160.0 if small else 600.0 + 100.0 * min(k, 4) if way == "up" else 420.0 + 60.0 * min(k, 5)
                for unit, axes in sided:
                    for p in unit:
                        p.explode = [float(v) * far for v in fitting.AXES[axes[way]]]
            for p in parts:
                if p.turn == turn and p.id in riders:
                    p.explode = list(riders[p.id].explode)
            there[place] = there[place] + [p for p in parts if p.turn == turn]


TYRE = ("LT275/70R18", 421.0, 137.5, 229.0)  # BEMM 5.1.3: the tyre, its radius and half its width, the radius of the rim
TYRE_LOADED = 400.0  # mm from the middle of the wheel to the ground with the vehicle standing on it (about 95 %)


def wheel_meshes(x: float, y: float, z: float, side: int, radius: float = TYRE[1], half: float = TYRE[2], rim: float = TYRE[3],
                 ground: float | None = None, nuts: int = 8) -> tuple[list, list]:
    """(the tyre with its walls, the steel rim with its dish, hub and nuts) of a wheel with its middle there, outside
    towards `side`. `ground`: it stands on it and is flat there. As a plain disc a wheel looks far bigger than it is."""
    def deep(r: float) -> float:  # the profile is that of the Ranger's wheel, stretched to this one
        return rim + (r - TYRE[3]) * (radius - rim) / (TYRE[1] - TYRE[3]) if r >= TYRE[3] else r * rim / TYRE[3]

    def turned(profile: list[tuple[float, float]], sides: int = 64, at=(0.0, 0.0)) -> list:
        """A profile (towards the outside, radius) turned round the axle, or round a point of the wheel."""
        out = []
        for (w0, r0), (w1, r1) in zip(profile, profile[1:]):
            for k in range(sides):
                a, b = 2 * math.pi * k / sides, 2 * math.pi * (k + 1) / sides
                p, q, s, t = ([x + at[0] + r * math.cos(c), y + side * w * half / TYRE[2], z + at[1] + r * math.sin(c)]
                              for w, r, c in ((w0, r0, a), (w1, r1, a), (w1, r1, b), (w0, r0, b)))
                out += [[p, q, s]] if r0 < 1e-6 else [[p, q, t]] if r1 < 1e-6 else [[p, q, s], [p, s, t]]
        return out

    full, rim_, big = TYRE[2], TYRE[3], TYRE[1]
    wall = [(full - 38, rim_), (full - 14, rim_ + 22), (full - 2, rim_ + 70), (full, rim_ + 100), (full - 7, big - 48), (full - 20, big - 17), (full - 38, big - 4)]
    tyre = turned([(w, deep(r)) for w, r in [(-w, r) for w, r in wall] + [(0.0, big)] + wall[::-1]])
    if ground is not None:
        tyre = [[[a, b, max(c, ground)] for a, b, c in f] for f in tyre]
    lip = full - 38
    dish = turned([(w, deep(r)) for w, r in ((-lip, rim_), (-lip, rim_ - 14), (lip - 60, rim_ - 22), (lip, rim_ - 14), (lip, rim_))]) + turned(
        [(w, deep(r)) for w, r in ((lip - 60, rim_ - 22), (lip - 45, 178), (lip - 20, 150), (lip - 20, 92), (lip - 4, 84), (lip + 6, 62), (lip + 6, 0))])
    scale = rim / rim_
    for k in range(nuts):
        a = 2 * math.pi * (k + 0.5) / nuts
        dish += turned([(lip - 20, 13 * scale), (lip - 2, 13 * scale), (lip, 0)], 10, (116 * scale * math.cos(a), 116 * scale * math.sin(a)))
    return tyre, dish


def add_vehicle(model: AssemblyModel, feet: list[Part3D]) -> bool:
    """The chassis under an imported dump body, for the position only: Ford's mounts are where the body's own brackets
    are (`feet`), so they tell where the rails, the rear axle and the back of the cab must be (BEMM 5.1.4, 1.11.1)."""
    from . import samples
    from .install_manual import CABS, VEHICLE as FORD

    model.parts = [p for p in model.parts if not (p.group == REF_GROUP and p.id.startswith("ford"))]
    at: list[list[Part3D]] = []
    for p in sorted(feet, key=lambda p: p.centre()[0]):
        if at and abs(p.centre()[0] - at[-1][0].centre()[0]) < 60:
            at[-1].append(p)
        else:
            at.append([p])
    xs = [sum(p.centre()[0] for p in pair) / len(pair) for pair in at]
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    cab = next((c for c in CABS.values() if len(c.mount_spacing) == len(gaps) and gaps
                and all(abs(g - want) < 25 for g, want in zip(gaps, c.mount_spacing))), None)
    if cab is None:
        return False
    boxes = [p.bounds() for p in feet]
    mid = (min(b[0][1] for b in boxes) + max(b[1][1] for b in boxes)) / 2
    top = min(p.bounds()[0][2] for p in at[0]) - 12.0  # the pads stand 12 mm (the last pair 6 mm) over the rails
    axle = xs[-1] - 940.0
    front, end = axle - cab.body_front_to_rear_axle - FORD.cab_gap_min, axle + FORD.frame_rear_overhang
    rail = 446.0
    note = "ของรถ – ใช้ดูตำแหน่งเท่านั้น ขนาดโดยประมาณจากคู่มือ Ford"

    def add(name: str, shape: str, dims, pos, color: str = VEHICLE, **kw) -> None:
        model.parts.append(Part3D(f"ford{len(model.parts)}", name, REF_GROUP, shape, dims=[float(d) for d in dims], pos=[float(v) for v in pos],
                                  color=color, step=0, note=note, **kw))

    for side in (-1, 1):
        add("แชสซีรถ (รางข้าง)", "mesh", (), (), mesh=samples.rail_shape(front - 300, mid + side * rail - 35, top - 160, end - front + 300, 160, side), cull=True)
        middle = top + 12 - cab.pad_height_mro + TYRE_LOADED
        tyre, rim = wheel_meshes(axle, mid + side * FORD.track / 2, middle, side, ground=middle - TYRE_LOADED)
        add(f"ล้อหลัง – ยาง {TYRE[0]}", "mesh", (), (), "#33363B", mesh=tyre, look="ยาง")
        add("ล้อหลัง – กระทะ 18 นิ้ว", "mesh", (), (), "#D3D7DB", mesh=rim, look="เงิน")
        for pair in at:
            for p in pair:
                (x0, y0, z0), (x1, y1, _z1) = p.bounds()
                if ((y0 + y1) / 2 - mid) * side > 0:
                    inner = mid + side * (rail + 35)
                    outer = y1 if side > 0 else y0
                    add("แท่นยึดบนแชสซี", "box", (x1 - x0 + 20, abs(outer - inner), 10), (x0 - 10, min(inner, outer), z0 - 10), "#7C8894")
    for name, mesh, color in samples.cab_back(front, mid, top, top + 1130):
        add(name, "mesh", (), (), color, mesh=mesh, cull=True)
    return True


def apply_dump_sequence(model: AssemblyModel, job=None, explode: bool = True, tidy: bool = False) -> dict[str, int]:
    """The 15 steps of a dump body put on a model, as apply_tray_sequence does for a flat tray."""
    points = [p for p in model.parts if p.fix]  # the bolts read from the holes are no parts of the file to be sorted
    model.parts = [p for p in model.parts if not p.fix]
    found = tray_steps(model, sorting=DUMP_SORTING)
    for p in model.parts:
        if p.id in found:
            p.step = found[p.id][0]
    model.steps = dump_sequence(job)
    for n, step in enumerate(model.steps, 1):
        if not model.parts_of_step(n):
            step.no_parts = True
    real = [p for p in model.parts if p.step > 0]
    rear = 0.0
    if real:
        lo, hi = model.bounds(real)
        mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
        half = [max((hi[i] - lo[i]) / 2, 1.0) for i in range(3)]
        pivot = [p for p in real if p.step == 10]  # the pivot is at the rear; the cab guard at the front
        head = [p for p in real if p.step == 3 and p.centre()[2] > mid[2]]
        if pivot:
            rear = -1.0 if sum(p.centre()[0] for p in pivot) / len(pivot) < mid[0] else 1.0
        elif head:
            rear = 1.0 if min(p.bounds()[0][0] for p in head) < lo[0] + 0.1 * half[0] else -1.0
    if tidy:
        sorted_parts = [p for p in model.parts if p.id in found]
        base = {p.id: _base_group(p) for p in sorted_parts}
        fresh = _name_known(model, DUMP_SORTING, sorted_parts, base)
        tidy_names(model, rear, fresh)
        for p in sorted_parts:
            p.file_group, p.group, p.auto_group = base[p.id], found[p.id][1], found[p.id][1]
    if explode and real:
        _dump_ways(model, {p.id: found[p.id][1] for p in model.parts if p.id in found}, rear or 1.0)
    add_vehicle(model, [p for p in model.parts if p.id in found and found[p.id][1] == "ขายึดแชสซี"])
    model.parts += points
    where: dict[str, dict[int, int]] = {}
    for p in (p for p in model.parts if not p.id.startswith("ford") and not p.fix):
        count = where.setdefault(p.group, {})
        count[p.step] = count.get(p.step, 0) + 1
    return {g: max(c, key=c.get) for g, c in where.items()}

def _clean_name(text: str, fallback: str) -> str:
    return re.sub(r"\s+", " ", text).strip() or fallback


def _group_of(name: str) -> str:
    """'CROSS_MEMBER_03' / 'คานขวาง-3' / 'Bracket.2' → the name without its running number."""
    return re.sub(r"[\s_.:#-]*\d+$", "", name).strip() or name


def load_obj(path: str | Path, scale: float = 1.0, y_up: bool = False) -> list[Part3D]:
    """Wavefront OBJ: every object / group (o, g) is a part. Faces keep their corners (3 or more)."""
    verts: list[Vec] = []
    parts: list[Part3D] = []
    current: Part3D | None = None

    def start(name: str) -> Part3D:
        part = Part3D(f"m{len(parts) + 1}", _clean_name(name, f"ชิ้นที่ {len(parts) + 1}"), "", "mesh")
        part.group = _group_of(part.name)
        parts.append(part)
        return part

    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        tok = line.split()
        if not tok:
            continue
        if tok[0] == "v" and len(tok) >= 4:
            x, y, z = (float(t) * scale for t in tok[1:4])
            verts.append((x, -z, y) if y_up else (x, y, z))
        elif tok[0] in ("o", "g"):
            current = start(" ".join(tok[1:]))
        elif tok[0] == "f" and len(tok) >= 4:
            if current is None:
                current = start(Path(path).stem)
            idx = [int(t.split("/")[0]) for t in tok[1:]]
            current.mesh.append([list(verts[i - 1 if i > 0 else i]) for i in idx])
    return [p for p in parts if p.mesh]


def load_stl(path: str | Path, scale: float = 1.0, y_up: bool = False) -> Part3D:
    """STL (binary or text): the whole file is one part, named after the file."""
    data = Path(path).read_bytes()
    tris: list[list[list[float]]] = []
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0
    if len(data) == 84 + 50 * count and count:
        import numpy as np

        rows = np.frombuffer(data, np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), count, 84)
        tris = rows["v"].astype(float).round(4).tolist()
    else:
        nums = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data.decode("utf-8", errors="replace"))
        pts = [[float(a), float(b), float(c)] for a, b, c in nums]
        tris = [pts[i:i + 3] for i in range(0, len(pts) - 2, 3)]
    mesh = [[[x * scale, -z * scale, y * scale] if y_up else [x * scale, y * scale, z * scale] for x, y, z in t]
            for t in tris]
    name = _clean_name(Path(path).stem.replace("_", " "), "ชิ้นส่วน")
    return Part3D("m1", name, _group_of(name), "mesh", mesh=mesh)


def model_from_files(paths: list[str | Path], y_up: bool = False) -> AssemblyModel:
    """OBJ / STL files → a model with a step per group and an exploded position per part.
    A model smaller than 50 units is taken as metres (× 1000)."""
    from . import mesh_files

    parts: list[Part3D] = []
    for path in paths:
        kind = Path(path).suffix.lower()
        for p in mesh_files.load(path) if kind in mesh_files.SUFFIXES else load_obj(path, y_up=y_up) if kind == ".obj" else [load_stl(path, y_up=y_up)]:
            if not p.mesh:
                continue
            p.id = f"m{len(parts) + 1}"
            parts.append(p)
    if not parts:
        raise ValueError("ไม่พบชิ้นส่วนในไฟล์ (OBJ, STL, 3MF, PLY หรือ GLB)")
    model = AssemblyModel(Path(paths[0]).stem, parts, source="file")
    lo, hi = model.bounds()
    sure = all(Path(path).suffix.lower() in (".3mf", ".glb") for path in paths)  # those say their unit
    if max(hi[i] - lo[i] for i in range(3)) < 50 and not sure:
        for p in parts:
            p.mesh = [[[c * 1000 for c in pt] for pt in f] for f in p.mesh]
        model.note = "ขนาดโมเดลเล็กกว่า 50 หน่วย – ถือว่าเป็นเมตร (× 1000 เป็น มม.)"
    auto_steps(model)
    auto_explode(model)
    return model


def swap_up_axis(model: AssemblyModel) -> None:
    """Imported meshes drawn with Y up → Z up (and back, turned the other way)."""
    for p in model.parts:
        if p.shape == "mesh":
            p.mesh = [[[x, -z, y] for x, y, z in f] for f in p.mesh]
            ex, ey, ez = p.explode
            p.explode = [ex, -ez, ey]
        if p.fix:
            for key in ("at", "axis"):
                x, y, z = p.fix[key]
                p.fix[key] = [x, -z, y]


def face_count(model: AssemblyModel) -> int:
    return sum(len(p.mesh) for p in model.parts if p.shape == "mesh")


# --------------------------------------------------------------------------- sample models from the job
def _positions(first: float, last: float, pitch: float) -> list[float]:
    n = max(1, math.ceil((last - first) / pitch))
    return [first + (last - first) * i / n for i in range(n + 1)]


class _Builder:
    def __init__(self, name: str):
        self.model = AssemblyModel(name, source="auto")
        self._n = 0
        self.step = 0

    def next_step(self, title: str, detail: str, **kw) -> int:
        self.model.steps.append(Step(title, detail, **kw))
        self.step = len(self.model.steps)
        return self.step

    def add(self, name: str, group: str, shape: str, dims, pos, *, axis="x", explode=(0, 0, 0), color=STEEL,
            size="", flip=False, step: int | None = None, note="") -> Part3D:
        self._n += 1
        part = Part3D(f"p{self._n}", name, group, shape, [float(x) for x in dims], axis, [float(x) for x in pos], flip,
                      color, [float(x) for x in explode], self.step if step is None else step, "", size, note)
        self.model.parts.append(part)
        return part


def _subframe(b: _Builder, job, torque: str) -> float:
    """Vehicle (reference), mounting pads, longitudinal rails, bolts, cross members, floor frame, floor.
    Returns the height of the top of the floor."""
    cab = job.cab_spec
    length, width, gap = float(job.body_length), float(job.body_width), float(job.cab_gap)
    frame = float(cab.frame_behind_cab)
    rail_y = 446.0  # BEMM 5.1.5 dimension A (frame feature centre line) – confirm with the vehicle
    # ---- the vehicle, for the position only
    for side in (-1, 1):
        b.add("แชสซีรถ (รางข้าง)", REF_GROUP, "box", (frame + 300, 70, 160), (-gap - 300, side * rail_y - 35, -172),
              color=VEHICLE, step=0)
    b.add("ผนังหลังเก๋ง", REF_GROUP, "box", (40, 1850, 1250), (-gap - 40, -925, -150), color=VEHICLE, step=0,
          note=f"ช่องห่างหลังเก๋ง {gap:g} มม. (BEMM ≥ 28)")
    pads_x = [150.0, round(frame * 0.5), frame - 200.0]
    pads_x = [x for x in pads_x if x < length - 60]
    b.next_step("ตรวจแท่นยึดบนแชสซี",
                "ทำความสะอาดหน้าแท่นยึดทุกจุด ตรวจว่าไม่มีสี/สนิมหนา ตรวจแนวท่อ DEF และสายไฟใต้รางแชสซีก่อนวางโครง "
                "ใช้แท่นยึดที่รถให้มาครบทุกจุด", check="แท่นยึดครบทั้ง 2 ข้าง หน้าสัมผัสสะอาด", ref="5.1.4 / 3.2.1",
                warning="ห้ามเจาะ/เชื่อมแชสซีเพิ่ม เว้นแต่ตามข้อ 5.6.4")
    for side in (-1, 1):
        for x in pads_x:
            b.add("แท่นยึดบนแชสซี (ของรถ)", "แท่นยึด", "box", (140, 90, 12), (x - 70, side * rail_y - 45, -12),
                  color="#7C8894", size="140×90")
    # ---- longitudinal rails
    b.next_step("วางคานตามยาว (ซับเฟรม) ซ้าย–ขวา",
                "วางคานตามยาวตรงเหนือรางแชสซี ให้นั่งบนแท่นยึดเต็มหน้าทุกจุด ปลายหน้าเว้นจากหลังเก๋งตามช่องห่างที่กำหนด "
                "คานต้องแนบโดยไม่ต้องงัด (ไม่มี pre-load)", check=f"ช่องห่างหลังเก๋ง ≥ 28 มม. (งานนี้ {gap:g} มม.) · "
                "ระยะทแยงมุมสองแนวเท่ากัน", ref="5.1.4 / 5.6.5", tools="เครน/รอก ตลับเมตร ฉาก")
    for side in (-1, 1):
        b.add("คานตามยาว " + ("ซ้าย" if side < 0 else "ขวา"), "ซับเฟรม", "channel", (length, 50, 100, 5),
              (0, side * rail_y + (25 if side < 0 else -25), 0), explode=(0, 0, 420), size=f"C100×50×5 L={length:g}",
              flip=side < 0)
    # ---- bolts
    warn = ("ซับเฟรมแข็ง (ตู้): แท่นคู่หน้าใช้แบบยืดหยุ่น ~1 kN/มม. จำกัด ±12 มม. สลัก captive – แท่นอื่นยึดแข็ง"
            if job.rigid_subframe else "ผิวสัมผัสห้ามเป็นสีฝุ่น – แหวนต้องไม่ยุบที่แรงขันจริง")
    b.next_step(f"ยึดคานตามยาวกับแท่นยึด – สลัก {job.bolt_size} เกรด {job.bolt_grade}",
                "ใส่สลักพร้อมแหวนหนา Ø50×5 และน็อตล็อกทุกแท่น ขันมือให้ครบก่อน แล้วขันแรงบิดไล่จากกลางออกหัว–ท้าย "
                "ทำเครื่องหมายสีที่หัวสลักเมื่อขันครบ", torque=torque, tools="ประแจวัดแรงบิด บล็อก ปากกาเคมี",
                check="ขันครบทุกตัว มีเครื่องหมายสี", ref="5.1.4 / 1.12", warning=warn)
    for side in (-1, 1):
        for x in pads_x:
            for dx in (-35, 35):
                y = side * rail_y
                b.add("แหวนรอง Ø50×5", "สลักยึด", "rod", (5, 25, 14), (x + dx, y, 5), axis="z", color="#9AA5B1",
                      explode=(0, side * 260, 180), size="Ø50×5")
                b.add(f"สลัก {job.bolt_size} เกรด {job.bolt_grade} + น็อตล็อก", "สลักยึด", "rod", (16, 13, 6),
                      (x + dx, y, 10), axis="z", color=BOLT, explode=(0, side * 260, 260), size=job.bolt_size)
    # ---- cross members
    xs = _positions(50.0, length - 90.0, 600.0)
    b.next_step("วางคานขวาง", f"วางคานขวาง {len(xs)} ตัวบนคานตามยาว ระยะห่างไม่เกิน 600 มม. เริ่มจากตัวหน้าและตัวท้าย "
                "ตั้งฉากกับคานตามยาว แต้มเชื่อม/ขันยึดชั่วคราวก่อน ตรวจระนาบแล้วจึงเชื่อม/ขันจริง",
                check="ระยะห่างคานขวาง ≤ 600 มม. · ผิวบนอยู่ระนาบเดียวกัน", ref="5.6.3", tools="ระดับน้ำ ฉาก เครื่องเชื่อม")
    cm_len = width - 100
    for n, x in enumerate(xs, 1):
        b.add("คานขวาง", "คานขวาง", "channel", (cm_len, 40, 75, 4), (x, -cm_len / 2, 100), axis="y",
              explode=(0, 0, 300 + 25 * (n % 2)), size=f"C75×40×4 L={cm_len:g}")
    # ---- floor frame
    b.next_step("ประกอบกรอบพื้น (คานข้าง + คานหัว–ท้าย)",
                "สวมคานข้างซ้าย–ขวาเข้ากับปลายคานขวาง แล้วปิดคานหัวและคานท้าย ตรวจความกว้างรวมและระยะทแยงมุม",
                check=f"กว้างรวม {width:g} มม. (BEMM ≤ {cab.max_body_width}) · ยาว {length:g} มม.", ref="1.11.1",
                tools="ปากกาจับ C ตลับเมตร")
    for side in (-1, 1):
        b.add("คานข้าง " + ("ซ้าย" if side < 0 else "ขวา"), "กรอบพื้น", "box", (length, 50, 75),
              (0, side * (width / 2 - 25) - 25, 100), explode=(0, side * 520, 0), size=f"□75×50 L={length:g}")
    b.add("คานหัว", "กรอบพื้น", "box", (50, cm_len, 75), (0, -cm_len / 2, 100), explode=(-80, 0, 520),
          size=f"□75×50 L={cm_len:g}")
    b.add("คานท้าย", "กรอบพื้น", "box", (50, cm_len, 75), (length - 50, -cm_len / 2, 100), explode=(520, 0, 0),
          size=f"□75×50 L={cm_len:g}")
    # ---- floor
    b.next_step("ปูพื้นกระบะ", "วางแผ่นพื้นซ้าย–ขวาชนกันที่แนวกึ่งกลาง ยึดกับคานขวางและกรอบพื้น – ไม่ยึดกับหลังแชสซีรถ "
                "ซีลรอยต่อและทุกจุดที่ยึดทะลุพื้น", check="แผ่นพื้นแนบสนิท ไม่กระดก", ref="5.6.3 / 5.5",
                tools="สว่าน สกรู/รีเวต ซีลแลนต์")
    for side in (-1, 1):
        b.add("แผ่นพื้น " + ("ซ้าย" if side < 0 else "ขวา"), "พื้น", "box", (length, width / 2, 4),
              (0, -width / 2 if side < 0 else 0, 175), color=PLATE, explode=(0, side * 150, 600),
              size=f"t4 {width / 2:g}×{length:g}")
    return 179.0


def _lamps(b: _Builder, job, floor_z: float) -> None:
    length, width = float(job.body_length), float(job.body_width)
    pad = float(job.cab_spec.pad_height_mro)
    low, high = job.lamp_low - pad, job.lamp_high - pad
    b.next_step("ติดตั้งไฟท้าย ป้ายทะเบียน และเดินสายไฟ",
                "ยึดโคมไฟท้ายซ้าย–ขวาและขายึดป้ายทะเบียน เดินสายผ่านยางกันน้ำ ต่อสัญญาณเบรก/ไฟหรี่จากสายที่รถเตรียมไว้ "
                "ทดสอบไฟทุกดวง",
                check=f"ขอบล่างโคม ≥ 500 มม. จากพื้น (งานนี้ {job.lamp_low}) · ขอบบน ≤ 1200 ({job.lamp_high}) · "
                f"ห่างขอบนอก ≤ 400 ({job.lamp_from_edge})", ref="4.6.3 / 4.6.9 / 4.6.10",
                warning="ห้ามต่อไฟท้ายใหม่เข้าวงจรไฟท้ายเดิมโดยตรง", tools="ชุดย้ำสาย ท่อหด มัลติมิเตอร์")
    lamp_w = 160.0
    for side in (-1, 1):
        b.add("ขาแขวนคานไฟท้าย", "ไฟ & ป้าย", "box", (50, 50, 100 - (low - 20)), (length - 110, side * 446 - 25, low - 20),
              explode=(300, 0, -150), size="□50×50")
    b.add("คานไฟท้าย", "ไฟ & ป้าย", "box", (20, width - 100, high - low + 40), (length - 60, -(width - 100) / 2, low - 20),
          explode=(380, 0, 0), size=f"{width - 100:g}×{high - low + 40:g}")
    for side in (-1, 1):
        y = side * (width / 2 - job.lamp_from_edge) - (lamp_w if side > 0 else 0)
        b.add("ไฟท้ายรวม " + ("ซ้าย" if side < 0 else "ขวา"), "ไฟ & ป้าย", "box", (40, lamp_w, max(60.0, high - low)),
              (length - 40, y, low), color=LAMP, explode=(450, 0, 0), size="โคม LED")
    b.add("ขายึดป้ายทะเบียน", "ไฟ & ป้าย", "box", (10, 440, 160), (length - 10, -220, min(low, floor_z - 420)),
          color="#F2F4F7", explode=(520, 0, 0), size="440×160")


def build_tray(job) -> AssemblyModel:
    """กระบะพื้นเรียบ: sub-frame, floor, headboard, drop sides, lamps – from the sizes of the job."""
    import_torque = _torque_text(job)
    b = _Builder(f"กระบะพื้นเรียบ {job.body_width / 1000:.2f} × {job.body_length / 1000:.2f} ม. – {job.cab_spec.name}")
    z = _subframe(b, job, import_torque)
    length, width, head = float(job.body_length), float(job.body_width), max(400.0, float(job.body_height) - z)
    b.next_step("ติดตั้งโครงกันหัว", "ตั้งเสาโครงกันหัวซ้าย–ขวาบนคานหัว ยึดคานบนและตะแกรง ตรวจฉากกับพื้น "
                "โครงกันหัวต้องไม่แตะเก๋งตลอดช่วงที่แชสซีบิดตัว", check="ช่องห่างหลังเก๋ง ≥ 28 มม. ตลอดความสูง · ตั้งฉากกับพื้น",
                ref="1.11.3", tools="ฉาก ระดับน้ำ")
    for side in (-1, 1):
        b.add("เสาโครงกันหัว " + ("ซ้าย" if side < 0 else "ขวา"), "โครงกันหัว", "box", (50, 50, head),
              (0, side * (width / 2 - 25) - 25, z), explode=(0, side * 200, 650), size=f"□50×50 L={head:g}")
    b.add("คานบนโครงกันหัว", "โครงกันหัว", "box", (50, width - 100, 50), (0, -(width - 100) / 2, z + head - 50),
          explode=(0, 0, 850), size=f"□50×50 L={width - 100:g}")
    b.add("ตะแกรงกันหัว", "โครงกันหัว", "box", (6, width - 100, head - 50), (22, -(width - 100) / 2, z), color="#6F7D8C",
          explode=(-60, 0, 1050), size=f"{width - 100:g}×{head - 50:g}")
    gate = min(350.0, head)
    b.next_step("ติดตั้งฝาข้างและฝาท้าย", "ยึดบานพับกับกรอบพื้น แขวนฝาข้างซ้าย–ขวาและฝาท้าย ปรับกลอนให้ล็อกสนิททุกจุด "
                "เปิด–ปิดทดสอบ", check="ฝาปิดสนิท กลอนล็อกครบ ช่องไฟเท่ากัน", tools="ประแจ สว่าน")
    for side in (-1, 1):
        b.add("ฝาข้าง " + ("ซ้าย" if side < 0 else "ขวา"), "ฝาข้าง", "box", (length - 70, 20, gate),
              (50, side * (width / 2 - 10) - 10, z), color=PLATE, explode=(0, side * 600, 0),
              size=f"{length - 70:g}×{gate:g}")
    b.add("ฝาท้าย", "ฝาท้าย", "box", (20, width - 40, gate), (length - 20, -(width - 40) / 2, z), color=PLATE,
          explode=(650, 0, 0), size=f"{width - 40:g}×{gate:g}")
    _lamps(b, job, z)
    apply_tray_sequence(b.model, job, explode=False)  # the builder's own steps were only the order of building
    b.model.note = SAMPLE_NOTE
    return b.model


def build_box(job) -> AssemblyModel:
    """ตู้ทึบ: the same sub-frame and floor, then front wall, side walls, roof and rear doors."""
    b = _Builder(f"ตู้ทึบ {job.body_width / 1000:.2f} × {job.body_length / 1000:.2f} × {job.body_height / 1000:.2f} ม. – "
                 f"{job.cab_spec.name}")
    z = _subframe(b, job, _torque_text(job))
    length, width, top = float(job.body_length), float(job.body_width), float(job.body_height)
    wall = top - z
    b.next_step("ตั้งผนังหน้า", "ตั้งผนังหน้าบนกรอบพื้น ค้ำชั่วคราว ตรวจดิ่ง", check="ช่องห่างหลังเก๋ง ≥ 28 มม. · "
                "เหนือหลังคาเก๋ง ≥ 30 มม.", ref="1.11.1 F/H", tools="ค้ำยัน ระดับน้ำ")
    b.add("ผนังหน้า", "ผนังตู้", "box", (30, width, wall), (0, -width / 2, z), color=PLATE, explode=(-150, 0, 900),
          size=f"{width:g}×{wall:g}")
    b.next_step("ตั้งผนังข้างซ้าย–ขวา", "ตั้งผนังข้างชนผนังหน้า ยึดกับกรอบพื้นตลอดความยาว ตรวจระยะทแยงมุมของหน้าตัดตู้",
                check=f"กว้างนอก {width:g} มม. · ทแยงมุมเท่ากัน", ref="5.1.1")
    for side in (-1, 1):
        b.add("ผนังข้าง " + ("ซ้าย" if side < 0 else "ขวา"), "ผนังตู้", "box", (length - 30, 30, wall),
              (30, side * (width / 2 - 15) - 15, z), color=PLATE, explode=(0, side * 800, 0), size=f"{length - 30:g}×{wall:g}")
    b.next_step("ปิดหลังคา", "วางหลังคาบนผนังทั้งสามด้าน ยึดและซีลรอยต่อทั้งหมด", check="ซีลรอยต่อครบ ไม่รั่ว",
                ref="5.5", warning=f"ความสูงตัวถังเหนือแชสซี ≤ 2400 มม. (งานนี้ {top:g})")
    b.add("หลังคา", "ผนังตู้", "box", (length, width, 30), (0, -width / 2, top - 30), color=PLATE, explode=(0, 0, 900),
          size=f"{width:g}×{length:g}")
    b.next_step("ติดตั้งประตูท้าย", "แขวนบานประตูซ้าย–ขวา ปรับบานพับและกลอนก้านยาวให้ปิดสนิท ติดยางขอบ",
                check="ประตูปิดสนิท กลอนล็อกครบ")
    for side in (-1, 1):
        b.add("ประตูท้าย " + ("ซ้าย" if side < 0 else "ขวา"), "ประตู", "box", (30, width / 2 - 30, wall - 30),
              (length - 30, -width / 2 + 30 if side < 0 else 0, z), color=PLATE, explode=(700, side * 300, 0),
              size=f"{width / 2 - 30:g}×{wall - 30:g}")
    _lamps(b, job, z)
    b.model.note = SAMPLE_NOTE
    return b.model


SAMPLE_NOTE = ("โมเดลตัวอย่างสร้างจากขนาดในงาน เพื่อแสดงลำดับและตำแหน่งประกอบ – หน้าตัดเหล็ก จำนวนคาน ตำแหน่งแท่นยึด "
               "ไม่ใช่แบบผลิตจริงของ RRS · นำเข้าโมเดลจริง (STEP จาก CAD ละเอียดที่สุด) เพื่อใช้งานจริง")


def _torque_text(job) -> str:
    from .install_manual import torque_for

    t = torque_for(job.bolt_size, job.bolt_grade)
    return f"{job.bolt_size} เกรด {job.bolt_grade}: {t[1]:g}–{t[0]:g} Nm" if t else ""


# --------------------------------------------------------------------------- the detail card of one part
_THREAD = re.compile(r"(?i)(?<![a-z0-9])M(\d{1,2})((?:\s*[x×]\s*\d+(?:\.\d+)?){0,2})")
_GRADE = re.compile(r"(?:เกรด|grade|class)\s*(\d{1,2}\.\d)|-(\d{1,2}\.\d)(?:_\d+)?$|-(\d{1,2})(?:_\d+)?$", re.IGNORECASE)
_STANDARD = re.compile(r"(?i)\b(ISO|DIN|JIS|ANSI)\s*-?\s*(\d{3,5})")
_KINDS = (("washer", "แหวนรอง"), ("แหวน", "แหวนรอง"), ("nut", "น็อต"), ("น็อต", "น็อต"), ("screw", "สลักเกลียว"), ("bolt", "สลักเกลียว"), ("โบลต์", "สลักเกลียว"),
          ("สลัก", "สลักเกลียว"), ("สกรู", "สกรู"))
_NUT_CLASSES = ("4", "5", "6", "8", "10", "12")


def fastener_spec(name: str) -> dict[str, str]:
    """What the name of a bolt, nut or washer says: 'Hex head screw ISO8676-M12x1.25x65-5.6' → kind สลักเกลียว,
    thread M12, pitch 1.25, length 65, grade 5.6, standard ISO 8676. {} when the name is not a fastener's."""
    low = name.lower()
    found = sorted((low.index(word), thai) for word, thai in _KINDS if word in low)
    if not found:
        return {}
    kind = found[0][1]  # 'สลัก M14 + น็อตล็อก' is a bolt that comes with its nut
    out = {"kind": kind}
    if m := _STANDARD.search(name):
        out["standard"] = f"{m.group(1).upper()} {m.group(2)}"
    rest = _STANDARD.sub(" ", name)
    if m := _THREAD.search(rest):
        out["thread"] = f"M{m.group(1)}"
        numbers = re.findall(r"\d+(?:\.\d+)?", m.group(2))
        if len(numbers) == 1:  # 'M8x1' is the pitch of a fine thread, 'M8x25' the length
            numbers = [numbers[0], ""] if float(numbers[0]) < 4 else ["", numbers[0]]
        if numbers and numbers[0]:
            out["pitch"] = numbers[0]
        if len(numbers) > 1 and numbers[1]:
            out["length"] = numbers[1]
    elif m := re.search(r"(?<!\d)(\d{1,2})-\d{3}HV", name):  # 'Washer ISO 7090-12-200HV': for an M12 bolt
        out["thread"] = f"M{m.group(1)}"
    if kind != "แหวนรอง" and (m := _GRADE.search(rest)):
        grade = next(g for g in m.groups() if g)
        if "." in grade or (kind == "น็อต" and grade in _NUT_CLASSES):  # '-0_4' at the end is the CAD's copy number
            out["grade"] = grade
    return out


def part_details(model: AssemblyModel, part: Part3D, job=None) -> dict:
    """Everything the detail card of a part shows. {'title', 'subtitle', 'description', 'rows': [(label, value)],
    'fixings': the nuts, bolts and screws that hold it, 'step': its step number, 'count': how many parts of this name
    the model has, 'photo': base64 JPEG or ''}."""
    from .install_manual import torque_for

    same = [p for p in model.parts if p.name == part.name and p.size == part.size]
    step = model.steps[part.step - 1] if 0 < part.step <= len(model.steps) else None
    lo, hi = part.bounds()
    box = sorted((hi[i] - lo[i] for i in range(3)), reverse=True)
    c = part.centre()
    from .shop_names import call_of, tool_of

    rows: list[tuple[str, str]] = [("กลุ่ม", part.group)]
    if tool_of(part):
        rows.append(("ประแจ", tool_of(part)))
    held = fixing_rows(model, part)
    rows += held if part.fix else []
    if step is not None:
        phase = f" · {step.phase}" if step.phase else ""
        rows.append(("ขั้นประกอบ", f"ขั้นที่ {part.step} / {len(model.steps)}{phase} – {step.title}"))
    else:
        rows.append(("ขั้นประกอบ", "ของรถ (อ้างอิง) – ไม่ต้องประกอบ" if part.group == REF_GROUP else "ยังไม่ได้จัดเข้าขั้น"))
    if part.size and not part.fix:
        rows.append(("ขนาด / หน้าตัด", part.size))
    rows.append(("ขนาดกรอบชิ้น", f"{box[0]:,.0f} × {box[1]:,.0f} × {box[2]:,.0f} มม."))
    in_step = len([p for p in same if p.step == part.step])
    rows.append(("จำนวนในโมเดล", f"{len(same)} ชิ้น" + (f" (ขั้นนี้ {in_step} ชิ้น)" if step is not None and in_step != len(same) else "")))
    spec = fastener_spec(part.name) if not part.fix else {}
    if spec:
        thread = " × ".join(x for x in (spec.get("thread", ""), spec.get("pitch", "")) if x)
        if spec["kind"] == "แหวนรอง" and thread:
            thread = f"สำหรับสลัก {thread}"
        length = f" ยาว {spec['length']} มม." if "length" in spec else ""
        rows.append(("ชนิด", spec["kind"] + (f" {thread}" if thread else "") + length))
        if "grade" in spec:
            rows.append(("เกรด", spec["grade"]))
        if "standard" in spec:
            rows.append(("มาตรฐาน", spec["standard"]))
        t = torque_for(spec.get("thread", ""), spec.get("grade", "")) if spec["kind"] != "แหวนรอง" else None
        if t and not (step is not None and f"{t[1]:g}–{t[0]:g}" in step.torque):  # the step says the same already
            rows.append(("แรงขันตามคู่มือ Ford", f"{t[1]:g}–{t[0]:g} Nm ({spec['thread']} เกรด {spec['grade']})"))
    if step is not None:
        for label, value in (("แรงขันของขั้นนี้", step.torque), ("เครื่องมือ", step.tools), ("จุดตรวจ", step.check),
                             ("คำเตือน", step.warning), ("อ้างอิง BEMM", step.ref)):
            if value:
                rows.append((label, value))
    if part.drawing:
        attached = model.drawing_files.get(part.drawing, "")
        rows.append(("แบบ 2 มิติ", f"{part.drawing}" + (f" ({part.drawing_how})" if part.drawing_how else "")
                     + (" · แนบไฟล์แล้ว" if attached else " · ยังไม่ได้แนบไฟล์ PDF ที่ส่งออกจาก CAD")))
    rows.append(("ตำแหน่งกลางชิ้น", f"X {c[0]:,.0f} · Y {c[1]:,.0f} · Z {c[2]:,.0f} มม."))
    subtitle = " · ".join(x for x in (part.group, f"ขั้นที่ {part.step}" if step is not None else "", part.part_no) if x)
    return {"title": part.name, "subtitle": subtitle, "description": step.detail if step is not None else "", "rows": rows,
            "fixings": held[0][1] if held and not part.fix else "",
            "step": part.step if step is not None else 0, "count": len(same), "photo": model.photos.get(part.name, ""),
            "call": call_of(part), "drawing": part.drawing, "drawing_file": model.drawing_files.get(part.drawing, "") if part.drawing else ""}


def fixing_rows(model: AssemblyModel, part: Part3D) -> list[tuple[str, str]]:
    """What the card says about nuts, bolts and screws: of a point, all that is known of it; of any other part, every
    point that holds it."""
    from . import fixings

    if part.fix:
        fix = part.fix
        rows = [("สถานะ", fixings.CONFIRMED if fix["confirmed"] else "รอยืนยัน – โปรแกรมเสนอจากรูในแบบ"), ("ยึดอะไร", fix["what"])]
        if fix.get("grade") and fix["kind"] in ("โบลต์", fixings.SUNK):
            rows.append(("เกรด", fix["grade"]))
        rows += [(k, v) for k, v in (("แรงขันตามคู่มือ Ford", fixings.torque_text(fix)), ("รูในแบบ", fix["holes"]),
                                     ("หนารวมที่ยึด", f"{fix['grip']:g} มม."), ("ที่มา", fix["from"]), ("ข้อสังเกต", fix["warn"])) if v]
        return rows
    lines = fixings.lines(model, part=part)
    if not lines:
        return []
    out = []
    for n, (fix, points) in enumerate(lines, 1):
        other = " ↔ ".join(x for x in fix["what"].split(" ↔ ") if x != fixings.plain_name(part.name)) or fix["what"]
        torque = fixings.torque_text(fix)
        out.append(f"{n}. {fixings.text_of(fix)} × {len(points)} จุด – ยึดกับ {other}" + (f" · ขัน {torque}" if torque else "")
                   + f" · {fixings.CONFIRMED if fix['confirmed'] else fixings.WAITING}" + (" ⚠" if fix["warn"] else ""))
    return [("น็อต โบลต์ สกรู", "\n".join(out))]


def build_for_job(job) -> AssemblyModel | None:
    """The sample model of the job's product: its parts as they are made in a workshop (see `samples`)."""
    from . import samples, sequences

    kind = job.product_spec.kind
    if why_no_model(job):
        return None
    if kind == "trailer":
        model = samples.build_trailer(job)
    elif kind in ("tray", "box"):
        model = build_tray(job) if kind == "tray" else build_box(job)
        samples.detail(model, job)
    else:
        return None
    for n, step in enumerate(model.steps, 1):
        step.no_parts = not model.parts_of_step(n)
    sequences.fit_ways(model)
    return model


def why_no_model(job) -> str:
    """Why the job has no sample model ('' = it has one)."""
    kind = job.product_spec.kind
    if kind not in ("tray", "box", "trailer"):
        return f"{job.product_spec.name}ยังไม่มีโมเดลตัวอย่าง – นำเข้าแบบจริงจาก CAD (STEP / IGES ละเอียดที่สุด หรือ OBJ / STL)"
    least = {"ยาว": (job.body_length, 600), "กว้าง": (job.body_width, 800)}
    if kind != "tray":
        least["สูง"] = (job.body_height, 500)
    small = [f"{name} {float(size):,.0f} (อย่างน้อย {low})" for name, (size, low) in least.items() if float(size or 0) < low]
    return "ขนาดตัวถังในแท็บ “ข้อมูลงาน” ยังไม่ครบหรือเล็กเกินไป: " + " · ".join(small) + " มม. – แก้ขนาดแล้วโมเดลตัวอย่างจะขึ้นเอง" if small else ""


# --------------------------------------------------------------------------- printable
def render_steps_html(model: AssemblyModel, images: dict, job_no: str = "", done: set[int] | None = None) -> str:
    """The 3D assembly manual: one block per step with its picture, its parts and what to check. `images`: step →
    its picture, or for a crowded step [(picture, the groups numbered in it)] - the first the picture of all groups
    (no groups), then the detail pictures."""
    import html

    from . import fixings

    e = html.escape
    done = done or set()
    blocks = []
    table = "<table width='100%' cellspacing='0' cellpadding='3' border='1'>"
    cols = ("<tr><th width='8%'>#</th><th width='40%'>ชิ้นส่วน</th><th width='27%'>ขนาด</th><th width='15%'>Part No.</th>"
            "<th width='10%'>จำนวน</th></tr>")

    def called(name: str) -> str:
        return f"<br><span style='color:#1F5FA8'>ช่างเรียก: {e(name)}</span>" if name else ""

    def rows_of(lines) -> str:
        return "".join(f"<tr><td align='center'>{b.no}</td><td>{e(b.name)}{called(b.call)}</td><td>{e(b.size)}</td><td>{e(b.part_no)}</td>"
                       f"<td align='center'>{b.qty}</td></tr>" for b in lines)

    def bought(step: Step) -> str:  # items with no CAD shape: under the parts, marked so
        if not step.items:
            return ""
        return ("<tr><td colspan='5' bgcolor='#FFF4E5'><b>ชิ้นซื้อสำเร็จ (ไม่มีแบบ CAD)</b></td></tr>"
                + "".join(f"<tr><td align='center'>ซ</td><td colspan='3'>{e(i['name'])}</td>"
                          f"<td align='center'>{e(str(i.get('qty', '')) or 'ระบุ')}</td></tr>" for i in step.items))

    def points_of(n: int) -> str:
        """The fastening points of a step: the bolt, what it holds, how tight, and whether RRS has confirmed it."""
        found = fixings.lines(model, n)
        if not found:
            return ""
        out = ["<h3>จุดยึดของขั้นนี้ – น็อต โบลต์ สกรู</h3>", table,
               "<tr><th width='29%'>ใช้</th><th width='24%'>ยึดอะไรกับอะไร</th><th width='7%'>จุด</th><th width='11%'>แรงขัน</th>"
               "<th width='13%'>รูในแบบ</th><th width='16%'>สถานะ</th></tr>"]
        for fix, points in found:
            ok = fix["confirmed"]
            out.append(f"<tr><td>{e(fixings.text_of(fix))}{' เกรด ' + e(fix['grade']) if fix.get('grade') else ''}</td><td>{e(fix['what'])}</td>"
                       f"<td align='center'>{len(points)}</td><td align='center'>{e(fixings.torque_text(fix)) or '–'}</td><td>{e(fix['holes'])}</td>"
                       f"<td align='center' bgcolor='{'#E2F3E5' if ok else '#FFF4E5'}'>{fixings.CONFIRMED if ok else fixings.WAITING}</td></tr>")
            if fix["warn"] and not ok:
                out.append(f"<tr><td colspan='6' style='color:#B4411B'>⚠ {e(fix['warn'])}</td></tr>")
        return "".join(out) + "</table>"

    for n, s in enumerate(model.steps, 1):
        plan = step_plan(model, n)
        pictures = images.get(n)
        if isinstance(pictures, str):
            pictures = [(pictures, [])]
        pictures = pictures or []
        extra = "".join(x for x in (
            f"<p><b>แรงขัน:</b> {e(s.torque)}</p>" if s.torque else "",
            f"<p><b>เครื่องมือ:</b> {e(s.tools)}</p>" if s.tools else "",
            f"<p><b>จุดตรวจ:</b> {e(s.check)}</p>" if s.check else "",
            f"<p style='color:#D64545'><b>⚠ {e(s.warning)}</b></p>" if s.warning else ""))
        img = f"<p><img src='{e(pictures[0][0])}' width='640'></p>" if pictures else ""
        photos = [m for m in s.media if is_photo(m) and Path(m).is_file()]
        videos = [Path(m).name for m in s.media if not is_photo(m)]
        img += "".join(f"<p><img src='{e(Path(m).as_uri())}' width='300'></p>" for m in photos[:2])
        img += (f"<p style='color:#6B7A90'>วิดีโองานจริงของขั้นนี้: {e(', '.join(videos))}</p>" if videos else "")
        head = (f"<h2 style='page-break-before:always'>{e(s.phase) + ' · ' if s.phase else ''}ขั้นที่ {n} / {len(model.steps)} – "
                f"{e(s.title)} {'☑' if n in done else '☐'}</h2>{img}<p>{e(s.detail)}</p>{extra}")
        ref = f"<p style='color:#6B7A90'>BEMM {e(s.ref)}</p>" if s.ref else ""
        if plan is None:
            rows = rows_of(model.bom(n))
            if not rows and s.no_parts and not s.items:
                rows = "<tr><td colspan='5' style='color:#6B7A90'>ขั้นนี้เป็นงาน / การตรวจ – ไม่มีชิ้นส่วนใหม่</td></tr>"
            blocks.append(head + table + cols + rows + bought(s) + "</table>" + points_of(n) + ref)
            continue
        # a crowded step: the picture of all groups, a table of the groups, then the groups with their numbers
        summary = (f"<p><b>ขั้นนี้มี {len(plan.groups)} กลุ่ม · {len(plan.lines)} รายการ · {sum(plan.pieces.values())} ชิ้น</b> – "
                   "ภาพบนแสดงตำแหน่งของแต่ละกลุ่ม หมายเลขชิ้นอยู่ในภาพย่อยถัดไป</p>")
        group_cols = ("<tr><th width='6%'></th><th width='44%'>กลุ่ม</th><th width='15%'>รายการ</th><th width='15%'>จำนวนชิ้น</th>"
                      "<th width='20%'>หมายเลข</th></tr>")
        out = [head, summary, table, group_cols]
        for g in plan.groups:
            out.append(f"<tr><td bgcolor='{plan.colour[g]}'></td><td><b>{e(g)}</b></td><td align='center'>{len(plan.of_group[g])}"
                       f"</td><td align='center'>{plan.pieces[g]}</td><td align='center'>{plan.span(g)[2:]}</td></tr>")
        out.append("</table>" + (table + cols + bought(s) + "</table>" if s.items else "") + ref)
        details = pictures[1:] or [("", groups) for groups in pdf_pictures(plan)]  # no pictures given: the lists alone
        for i, (file, groups) in enumerate(details, 1):
            out.append(f"<h3 style='page-break-before:always'>ขั้นที่ {n} · ภาพย่อย {i} / {len(details)} – {e(' · '.join(groups))}</h3>"
                       + (f"<p><img src='{e(file)}' width='640'></p>" if file else "") + table + cols)
            for g in groups:
                out.append(f"<tr><td bgcolor='{plan.colour[g]}'></td><td colspan='4' bgcolor='#EEF2F7'><b>{e(g)}</b> – "
                           f"{len(plan.of_group[g])} รายการ · {plan.pieces[g]} ชิ้น</td></tr>" + rows_of(plan.of_group[g]))
            out.append("</table>")
        blocks.append("".join(out) + points_of(n))
    return (f"<html><head><meta charset='utf-8'><style>body{{font-size:10.5pt;color:#1E2A3A}}h1{{color:#1F4E79;font-size:16pt}}"
            f"h2{{color:#1F4E79;font-size:12pt;margin-top:16px}}h3{{color:#1F4E79;font-size:11pt}}th{{background:#E8EEF6}}</style></head><body>"
            f"<h1>คู่มือประกอบ 3 มิติ – {e(model.name)}</h1><p style='color:#6B7A90'>งาน {e(job_no) or '-'} · "
            f"{len(model.steps)} ขั้นตอน · {sum(p.step > 0 and not p.fix for p in model.parts)} ชิ้น"
            + (f" · จุดยึด {points} จุด (ข้อเสนอจากรูในแบบ – ดูสถานะในตารางของแต่ละขั้น)" if (points := sum(bool(p.fix) for p in model.parts)) else "") + "</p>"
            + (f"<p style='color:#E08A1E'>{e(model.note)}</p>" if model.note else "") + "".join(blocks) + "</body></html>")
