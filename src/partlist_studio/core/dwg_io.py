"""2D drawings from ZWCAD (ZW2D): DWG/DXF import and DXF/DWG table export.

DWG is a closed binary format, so a .dwg is first converted to DXF with an
external converter (ODA File Converter - free for Windows/macOS/Linux - or
LibreDWG's dwg2dxf). DXF files are read directly with ezdxf.

From a drawing we extract what the store / warehouse / production flow needs:
  * title block attributes  -> drawing no., part name, material, thickness, qty, rev.
  * BOM table (ACAD_TABLE or TEXT grid) -> rows of the Part List
  * closed profiles (flat patterns)     -> net area, cutting length, weight per piece
  * standard-part blocks (bolts, hinges) -> purchased items to check against stock
"""

from __future__ import annotations

import bisect
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from glob import glob
from pathlib import Path

from . import cad_fix
from .cad_fix import (BEND_TOUCH, FIX_BEND, FIX_DUP_LOOP, FIX_GLYPH, FIX_OPEN, FIX_OPEN_IN_PART, FIX_OVERSHOOT,
                      FIX_STRAY, FIX_TEXT, GAP_TOL, GLYPH_MAX, UNFIXED, Fix, GlyphItem, Piece)
from .digits import arabic
from .mapping import CAD_HEADERS, match_header, normalize
from .models import COLUMN_KEYS, COLUMN_LABELS, Part, PartList, parse_thickness, strip_thickness, to_number
from .partlist_io import TableImport, prepare_rows

DRAWING_SUFFIXES = {".dwg", ".dxf"}

# kg/dm3 (= g/cm3). Matched against the material text by prefix/substring.
DEFAULT_DENSITIES: dict[str, float] = {
    "SUS": 7.93,
    "STAINLESS": 7.93,
    "AL": 2.70,
    "A50": 2.68,
    "A60": 2.70,
    "CU": 8.96,
    "BRASS": 8.50,
    "SS400": 7.85,
    "SPHC": 7.85,
    "SPCC": 7.85,
    "SGCC": 7.85,
    "ST": 7.85,
}
STEEL_DENSITY = 7.85

# Layers that never hold cutting profiles.
IGNORE_LAYER_RE = re.compile(r"dim|text|title|frame|border|center|hidden|hatch|defpoints|note|bend|fold|"
                             r"ขอบ|กรอบ|ตาราง|พับ",
                             re.IGNORECASE)
NON_CUT_LINETYPES = {"CENTER", "CENTER2", "CENTERX2", "HIDDEN", "HIDDEN2", "DASHED", "PHANTOM", "DASHDOT", "DOT"}
# bend lines are usually on their own layer or drawn dashed / centre lines (never cut, can be marked)
BEND_LAYER_RE = re.compile(r"bend|fold|พับ|center|centre|hidden|^cl$|ctr", re.IGNORECASE)
# a number, an angle or a dimension written in a part ('90', '90°', 'UP 90° R 0', 'R5', 'Ø10', '2-Ø10'): not cut
DIM_TEXT_RE = re.compile(r"^\s*(?:\d+\s*-\s*)?(?:up|down|ขึ้น|ลง|พับ)?\s*(?:R|Ø|⌀|ø)?\s*[-+]?\d+(?:[.,]\d+)?\s*"
                         r"(?:°|องศา|deg|mm|มม\.?)?(?:\s*[xX×]\s*\d+(?:\.\d+)?)?(?:\s*R\s*[\d.]+)?\s*$", re.IGNORECASE)

# Title-block attribute tags -> Part / drawing fields (besides the generic header aliases).
TITLE_TAGS: dict[str, list[str]] = {
    "drawing_no": ["dwg no", "dwgno", "drawing no", "drawingno", "drg no", "dwg", "เลขที่แบบ", "เลขแบบ"],
    "part_no": ["part no", "partno", "part number", "code", "รหัสชิ้นส่วน", "รหัส"],
    "name": ["title", "name", "part name", "partname", "description", "ชื่อชิ้นงาน", "ชื่อชิ้นส่วน", "ชื่อแบบ"],
    "material": ["material", "mat", "matl", "วัสดุ"],  # not "m": 'M=Steel' is the label of one part
    "thickness": ["thk", "thickness", "t", "ความหนา"],
    "qty": ["qty", "quantity", "จำนวน"],
    "revision": ["rev", "revision", "แก้ไขครั้งที่"],
    "customer": ["customer", "client", "ลูกค้า"],
    "vehicle_model": ["model", "vehicle", "รุ่นรถ", "รุ่น"],
    "so_no": ["so", "so no", "order no", "job no"],
    "scale": ["scale", "มาตราส่วน"],
    "drawn_by": ["drawn", "drawn by", "designer", "ผู้เขียนแบบ", "ผู้ออกแบบ"],
}
_TITLE_LOOKUP = {normalize(alias): key for key, aliases in TITLE_TAGS.items() for alias in aliases}
# Keys that describe one part when written next to / inside its flat pattern (the rest describe the drawing).
PART_LABEL_KEYS = ("part_no", "name", "thickness", "material", "qty")
DRAWING_KEYS = {key for key in TITLE_TAGS if key not in PART_LABEL_KEYS}

# Part codes written on a flat pattern: RRS-T-001, RRS-TB-001, STD-M10-30 (letters, then dash groups, some digit).
_CODE_RE = re.compile(r"(?<![\w-])([A-Za-z]{2,6}(?:-[A-Za-z0-9]+){1,6})(?![\w-])")
_NUM = r"(\d{1,3}(?:,\d{3})+|\d+)"
# Quantity of a part: '16 ชิ้น', '16ชิ้น', 'จำนวน 16', 'QTY: 4', '8 pcs', '1,000 ชิ้น' (Thai digits too).
_QTY_RE = re.compile(rf"(?:\bqty|\bq'ty|จำนวน)\s*[:=.]?\s*{_NUM}|{_NUM}\s*(?:ชิ้น|pcs?\b|ea\b)", re.IGNORECASE)
# Material written after the quantity: 'M=Steel', 'M=Aluminium', 'M="SUS304"', 'MAT: SS400', 'วัสดุ=อลูมิเนียม'.
_MAT_RE = re.compile(r"(?<![A-Za-z0-9])(?:material|matl|mat|m|วัสดุ)\s*[=:]\s*[\"'“”]?"
                     r"([A-Za-z\u0E00-\u0E7F][\w.\-\u0E00-\u0E7F]*)[\"'“”]?", re.IGNORECASE)
# 'อย่างละ 2 ชิ้น' / '2 pcs each': the note is meant for every part it stands next to, not only the nearest.
_EACH_RE = re.compile(r"อย่างละ|\beach\b", re.IGNORECASE)
# Words around a quantity that are not part of a name: 'อย่างละ 2 ชิ้น', 'รวม 16 ชิ้น'.
_QTY_WORDS_RE = re.compile(r"อย่างละ|ทั้งหมด|จำนวน|รวม|\beach\b|\btotal\b", re.IGNORECASE)
# Bend notes from sheet-metal programs: '90.0', '-90.0', 'UP 90° R 0', 'DOWN 45°'.
_BEND_RE = re.compile(r"^(?:up|down|ขึ้น|ลง)?\s*-?\d+(?:\.\d+)?\s*°?(?:\s*r\s*[\d.]+)?$", re.IGNORECASE)
# A text this many text heights away from a flat pattern is still its label.
LABEL_DISTANCE = 5.0

THK_FROM_PART = "แบบ (ป้ายที่ชิ้นงาน)"
THK_FROM_TITLE = "แบบ (Title Block)"
THK_FROM_BOM = "แบบ (ตาราง BOM)"
THK_DEFAULT = "ค่าเริ่มต้น"
THK_MANUAL = "กำหนดเอง"
THK_MISSING = "ไม่พบในแบบ"
THICKNESS_MODES = {"drawing": "ตามแบบ (ถ้าแบบไม่ระบุ ใช้ค่าเริ่มต้น)", "fixed": "กำหนดเองทุกชิ้น (ไม่ใช้ค่าในแบบ)"}

QTY_FROM_PART = "แบบ (ป้ายที่ชิ้นงาน)"
QTY_FROM_NOTE = "แบบ (หมายเหตุในแบบ)"
QTY_FROM_TITLE = "แบบ (Title Block)"
QTY_FROM_BOM = "แบบ (ตาราง BOM)"
QTY_FROM_BLOCKS = "แบบ (นับบล็อก)"
QTY_DEFAULT = "ไม่ระบุในแบบ (ใช้ 1)"
QTY_MANUAL = "กำหนดเอง"
QTY_FROM_PAIR = "แบบ (ป้ายของคู่ซ้าย-ขวา)"  # written on one piece of a pair drawn side by side
MAT_FROM_PART = "แบบ (ป้ายที่ชิ้นงาน)"
MAT_FROM_NOTE = "แบบ (หมายเหตุในแบบ)"
MAT_FROM_TITLE = "แบบ (Title Block)"
MAT_MANUAL = "กำหนดเอง"
MAT_MISSING = "ไม่พบในแบบ"
MAT_AS_DRAWN = "ตามแบบ"
SIDE_FROM_LAYOUT = "แบบ (วางคู่ในแนวนอน)"  # the left piece of the two = ซ้าย, the right one = ขวา
SIDE_FROM_PAIR = "แบบ (ตรงข้ามกับชิ้นคู่)"  # its twin's name or code says the side
SIDE_FROM_TEXT = "แบบ (ชื่อ/รหัส)"
SIDE_MANUAL = "กำหนดเอง"
_FALLBACK_NAME = re.compile(r"ชิ้นที่ \d+")  # the name given to a flat pattern without one
# offered in the material pickers (any other text can be typed)
MATERIAL_CHOICES = ["Steel", "Stainless", "Aluminium", "Galvanized", "SS400", "SPHC", "SUS304", "SUS430", "AL5052"]

# "MATERIAL : SS400", "THK. 3.2", "วัสดุ: SUS304" written as plain text.
_KEY_VALUE_RE = re.compile(r"^\s*([A-Za-z\u0E00-\u0E7F][\w\u0E00-\u0E7F .]*?)\s*[:=]\s*(.+?)\s*$")

_EMPTY_VALUES = {"-", "--", "---", "n/a", "N/A", "NA"}

_UNIT_TO_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}


class DrawingError(Exception):
    pass


# --------------------------------------------------------------------------
# DWG -> DXF conversion
# --------------------------------------------------------------------------
@dataclass
class Converter:
    kind: str  # "oda" | "libredwg"
    exe: str

    @property
    def label(self) -> str:
        return {"oda": "ODA File Converter", "libredwg": "LibreDWG dwg2dxf"}[self.kind] + f" ({self.exe})"


def _oda_candidates() -> list[str]:
    system = platform.system()
    if system == "Windows":
        roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")]
        found = []
        for root in filter(None, roots):
            found += sorted(glob(os.path.join(root, "ODA", "ODAFileConverter*", "ODAFileConverter.exe")), reverse=True)
        return found
    if system == "Darwin":
        return ["/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"]
    return ["/usr/bin/ODAFileConverter", "/usr/local/bin/ODAFileConverter"]


def find_converter(custom_path: str = "") -> Converter | None:
    """Locate a DWG->DXF converter. custom_path (from Settings) wins."""
    if custom_path:
        if Path(custom_path).is_file():
            kind = "libredwg" if "dwg2dxf" in Path(custom_path).name.lower() else "oda"
            return Converter(kind, custom_path)
        return None
    for exe in _oda_candidates():
        if Path(exe).is_file():
            return Converter("oda", exe)
    for exe in _bundled_candidates():
        if exe.is_file():
            return Converter("libredwg", str(exe))
    for name in ("ODAFileConverter", "dwg2dxf"):
        exe = shutil.which(name)
        if exe:
            return Converter("oda" if name.startswith("ODA") else "libredwg", exe)
    return None


def _bundled_candidates() -> list[Path]:
    """dwg2dxf shipped inside the Windows installer (folder 'libredwg' next to the program)."""
    name = "dwg2dxf.exe" if platform.system() == "Windows" else "dwg2dxf"
    roots = [Path(sys.executable).resolve().parent]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS))
    return [root / "libredwg" / name for root in roots]


def _run(cmd: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    kwargs = {}
    if platform.system() == "Windows":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kwargs)


def convert_dwg_to_dxf(dwg_path: str | Path, converter: Converter, out_dir: str | Path | None = None) -> Path:
    dwg_path = Path(dwg_path)
    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="partlist_dwg_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    if converter.kind == "libredwg":
        if platform.system() != "Windows" and not os.access(converter.exe, os.X_OK):
            os.chmod(converter.exe, 0o755)  # execute bit can get lost when copied into an app bundle
        target = out_dir / (dwg_path.stem + ".dxf")
        result = _run([converter.exe, "-y", "-o", str(target), str(dwg_path)])
    else:
        # ODAFileConverter <in dir> <out dir> <version> <type> <recurse> <audit> <filter>
        in_dir = Path(tempfile.mkdtemp(prefix="partlist_dwg_in_"))
        shutil.copy2(dwg_path, in_dir / dwg_path.name)
        cmd = [converter.exe, str(in_dir), str(out_dir), "ACAD2018", "DXF", "0", "1", dwg_path.name]
        if platform.system() == "Linux" and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a"] + cmd
        result = _run(cmd)
        shutil.rmtree(in_dir, ignore_errors=True)
        target = out_dir / (dwg_path.stem + ".dxf")
    if not target.is_file():
        detail = (result.stderr or result.stdout or "").strip()[-400:]
        raise DrawingError(f"แปลงไฟล์ DWG ไม่สำเร็จ: {dwg_path.name}\n{detail}")
    return target


def export_dxf_to_dwg(dxf_path: str | Path, dwg_path: str | Path, converter: Converter) -> Path:
    """DXF -> DWG (ODA File Converter only)."""
    if converter.kind != "oda":
        raise DrawingError("การบันทึกเป็น DWG ต้องใช้ ODA File Converter")
    dxf_path, dwg_path = Path(dxf_path), Path(dwg_path)
    in_dir = Path(tempfile.mkdtemp(prefix="partlist_dxf_in_"))
    out_dir = Path(tempfile.mkdtemp(prefix="partlist_dxf_out_"))
    shutil.copy2(dxf_path, in_dir / dxf_path.name)
    _run([converter.exe, str(in_dir), str(out_dir), "ACAD2018", "DWG", "0", "1", dxf_path.name])
    produced = out_dir / (dxf_path.stem + ".dwg")
    if not produced.is_file():
        raise DrawingError("บันทึกเป็น DWG ไม่สำเร็จ")
    shutil.move(str(produced), dwg_path)
    shutil.rmtree(in_dir, ignore_errors=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    return dwg_path


# --------------------------------------------------------------------------
# Extracted data
# --------------------------------------------------------------------------
@dataclass
class TextItem:
    text: str
    x: float  # approximate centre, mm
    y: float
    height: float
    layer: str = ""
    width: float = 0  # estimated
    key: str = ""  # Part field of the attribute tag this text came from (PART_NO -> part_no)
    title: bool = False  # part of the title block, never the label of one flat pattern

    @property
    def left(self) -> float:
        return self.x - self.width / 2

    @property
    def right(self) -> float:
        return self.x + self.width / 2


def _text_width(text: str, height: float) -> float:
    # Thai vowels and tone marks above/below the line take no width.
    return sum(1 for ch in text if not unicodedata.category(ch).startswith("M")) * height * 0.7


@dataclass
class Profile:
    points: list[tuple[float, float]]
    area: float  # mm2, gross (outer loop)
    perimeter: float  # mm
    layer: str = ""
    holes: list[int] = field(default_factory=list)  # indexes of hole profiles
    parent: int | None = None
    is_container: bool = False  # drawing frame / table border - not a part
    label: str = ""  # text written inside the outline (part name / number)
    net_area: float = 0
    cut_length: float = 0
    info: dict = field(default_factory=dict)  # read from its labels: part_no, name, thickness, material, qty
    is_glyph: bool = False  # a letter / digit of text exploded into lines - not cut
    bends: list = field(default_factory=list)  # bend lines across it [((x, y), (x, y)), ...] (not cut, marks)

    @cached_property
    def bbox(self) -> tuple[float, float, float, float]:  # points never change once the loop is built
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return min(xs), min(ys), max(xs), max(ys)

    @cached_property
    def polygon(self) -> list:
        from ezdxf.math import Vec2

        return [Vec2(p) for p in self.points]

    @property
    def size(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bbox
        return x1 - x0, y1 - y0

    @property
    def is_outer(self) -> bool:
        return self.parent is None and not self.is_container and not self.is_glyph


@dataclass
class DrawingData:
    path: str
    source_path: str = ""  # original .dwg when converted
    units_to_mm: float = 1.0
    title_block: dict[str, str] = field(default_factory=dict)
    attributes: list[tuple[str, str, str]] = field(default_factory=list)  # (block, tag, value)
    bom: TableImport | None = None
    bom_source: str = ""  # "table" | "text"
    profiles: list[Profile] = field(default_factory=list)
    blocks: Counter = field(default_factory=Counter)
    texts: list[TextItem] = field(default_factory=list)
    preview: list[list[tuple[float, float]]] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    inserts: list[list[TextItem]] = field(default_factory=list)  # attribute texts of each block with attributes
    notes: list[TextItem] = field(default_factory=list)  # texts next to no flat pattern (general notes)
    note_qty: float = 0  # the one quantity written in the general notes ('16 ชิ้น'), 0 = none or several
    note_qty_each: bool = False  # written as 'อย่างละ N ชิ้น': for every part
    note_qty_text: str = ""
    note_material: str = ""  # 'M=Steel' written once for the whole drawing
    note_material_text: str = ""
    open_chains: int = 0  # cut lines that do not close into a loop (a laser cannot cut them as a part)
    open_examples: list = field(default_factory=list)  # (x, y) where they start (first 300), mm
    fixes: list[Fix] = field(default_factory=list)  # what the check before cutting found and repaired
    removed: list = field(default_factory=list)  # (kind, [(x, y) ...]) lines not cut: bend, stray, glyph, open
    gap_tol: float = 0.0  # mm the repair joined ends within (0 = lines read as drawn, not repaired)
    repair_note: str = ""  # why the lines were not checked
    bend_raw: list = field(default_factory=list)  # straight lines on bend / centre layers (maybe bend lines)
    dim_points: list = field(default_factory=list)  # where dimensions touch the drawing (mm): dimensioned = real

    @property
    def file_name(self) -> str:
        return Path(self.source_path or self.path).name

    @property
    def outer_profiles(self) -> list[Profile]:
        return [p for p in self.profiles if p.is_outer]

    @property
    def thickness(self) -> float:
        return parse_thickness(self.title_block.get("thickness", "")) or parse_thickness(
            self.title_block.get("material", ""))


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------
def read_drawing(path: str | Path, converter: Converter | None = None, cut_layer: str = "",
                 repair: bool = True, gap_tol: float = GAP_TOL) -> DrawingData:
    """Read a DWG (via converter) or DXF file and extract Part List information.
    repair: cut lines that do not close are repaired (gaps up to gap_tol mm joined, overshoots, lines drawn twice,
    stray lines, bend lines and text drawn as lines taken out) and every change is listed in data.fixes."""
    import ezdxf

    path = Path(path)
    source = ""
    if path.suffix.lower() == ".dwg":
        if converter is None:
            raise DrawingError("ยังไม่พบโปรแกรมแปลง DWG (ODA File Converter)\n"
                               "ติดตั้งแล้วระบุตำแหน่งในหน้า 'ตั้งค่า' หรือบันทึกแบบจาก ZWCAD เป็น DXF")
        source = str(path)
        path = convert_dwg_to_dxf(path, converter)
    try:
        doc = _open_dxf(path)
    except OSError as exc:
        raise DrawingError(f"เปิดไฟล์ไม่ได้: {exc}") from exc
    except ezdxf.DXFStructureError as exc:
        raise DrawingError(f"โครงสร้างไฟล์ DXF เสียหาย: {exc}") from exc

    scale = _UNIT_TO_MM.get(doc.header.get("$INSUNITS", 4), 1.0)
    data = DrawingData(path=str(path), source_path=source, units_to_mm=scale,
                       gap_tol=max(0.0, float(gap_tol)) if repair else 0.0)
    data.layers = sorted(layer.dxf.name for layer in doc.layers)
    msp = doc.modelspace()

    texts: list[TextItem] = []
    tables: list[list[list[str]]] = []
    edge_entities = []
    closed_paths = []

    for entity in msp:
        _collect(entity, data, texts, tables, edge_entities, closed_paths, depth=0, cut_layer=cut_layer)
    # Paper space usually holds the frame + title block.
    for layout in doc.layouts:
        if layout.name.lower() == "model":
            continue
        for entity in layout:
            if entity.dxftype() in ("INSERT", "TEXT", "MTEXT", "ACAD_TABLE"):
                _collect(entity, data, texts, tables, [], [], depth=0, cut_layer=cut_layer)

    data.texts = texts
    _title_from_attributes(data)
    _title_from_texts(data, texts)
    _find_bom(data, tables, texts)
    if data.bom and data.gap_tol:  # an assembly drawing: its parts come from the BOM, its views are not cut
        data.gap_tol, data.repair_note = 0.0, "แบบประกอบ (มีตาราง BOM) – ชิ้นส่วนอ่านจากตาราง ไม่ได้ตรวจเส้นตัด"
    data.profiles, open_chains, fixed = _build_profiles(edge_entities, closed_paths, scale,
                                                         data.gap_tol if data.gap_tol else None)
    data.open_chains, data.open_examples = len(open_chains), open_chains[:300]
    if fixed is not None:
        data.fixes += fixed.fixes
        _drop_duplicate_loops(data)
    _classify_profiles(data, fixed.pieces if fixed is not None else [])
    _label_profiles(data)
    if fixed is not None:
        _settle_fixes(data, fixed)
    data.note_qty, data.note_qty_each, data.note_qty_text = _note_qty(data.notes)
    data.note_material, data.note_material_text = _note_material(data.notes)
    if not data.bom and not data.outer_profiles and not data.title_block:
        data.warnings.append("ไม่พบ Title Block, ตาราง BOM หรือรูปคลี่ชิ้นงานในไฟล์นี้")
    return data


def _open_dxf(path: Path):
    import ezdxf
    from ezdxf import recover

    try:
        return ezdxf.readfile(path)
    except ezdxf.DXFStructureError:
        pass
    try:
        return recover.readfile(path)[0]
    except ezdxf.DXFStructureError:
        repaired = repair_wrapped_values(path)
        if repaired is None:
            raise
        return recover.readfile(repaired)[0]


def repair_wrapped_values(path: Path) -> Path | None:
    """Re-join values that a converter wrapped onto a new line.

    LibreDWG's dwg2dxf breaks long MTEXT strings (common with Thai text in ZWCAD) in the
    middle of a value, so the next line is not a group code. Such a line belongs to the value
    before it. Returns the repaired copy, or None when nothing needed fixing.
    """
    raw = Path(path).read_bytes()
    lines = raw.split(b"\n")
    out: list[bytes] = []
    fixed = 0
    expect_code = True
    for line in lines:
        if expect_code:
            if line.strip().lstrip(b"-").isdigit() or not line.strip():
                out.append(line)
                expect_code = False
            else:  # continuation of the previous value
                out[-1] = out[-1].rstrip(b"\r") + line
                fixed += 1
        else:
            out.append(line)
            expect_code = True
    if not fixed:
        return None
    target = Path(path).with_name(Path(path).stem + "_repaired.dxf")
    target.write_bytes(b"\n".join(out))
    return target


def _collect(entity, data: DrawingData, texts, tables, edge_entities, closed_paths, depth: int, cut_layer: str):
    from ezdxf import path as ezpath

    kind = entity.dxftype()
    layer = entity.dxf.get("layer", "0")
    if kind in ("TEXT", "MTEXT", "ATTRIB"):
        item = _text_item(entity, data.units_to_mm)
        if item:
            texts.append(item)
        return
    if kind == "ACAD_TABLE":
        try:
            from ezdxf.entities.acad_table import read_acad_table_content

            tables.append([[_clean_text(c) for c in row] for row in read_acad_table_content(entity)])
        except Exception as exc:  # noqa: BLE001 - malformed tables are common, keep going
            data.warnings.append(f"อ่านตาราง ACAD_TABLE ไม่ได้: {exc}")
        return
    if kind == "INSERT":
        name = entity.dxf.name
        attribs = list(entity.attribs)
        items = []
        for attrib in attribs:
            tag, value = attrib.dxf.tag, _clean_text(attrib.dxf.text)
            if value in _EMPTY_VALUES:
                value = ""
            data.attributes.append((name, tag, value))
            item = _text_item(attrib, data.units_to_mm)
            if item is None:
                item = TextItem("", 0, 0, 0)
            item.text = value
            item.key = _TITLE_LOOKUP.get(normalize(tag), "")
            items.append(item)
            if value:
                texts.append(item)
        if items:
            data.inserts.append(items)
        if not name.startswith("*") and not attribs and depth == 0:
            data.blocks[name] += 1
        if depth < 2:
            try:
                for sub in entity.virtual_entities():
                    if sub.dxftype() != "ATTDEF":
                        _collect(sub, data, texts, tables, edge_entities, closed_paths, depth + 1, cut_layer)
            except Exception:  # noqa: BLE001 - non-uniform scaling etc.
                pass
        return
    if kind == "DIMENSION":
        if depth == 0:
            data.dim_points += _dim_points(entity, data.units_to_mm)
        return
    if kind not in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"):
        return
    try:
        p = ezpath.make_path(entity)
    except Exception:  # noqa: BLE001
        return
    if len(data.preview) < 20000:
        pts = [(v.x * data.units_to_mm, v.y * data.units_to_mm) for v in p.flattening(0.5)]
        if len(pts) >= 2:
            data.preview.append(pts)
    # Geometry inside blocks (bolts, hinges, title frames) is shown but is not a cutting profile,
    # unless the user named the cutting layer explicitly.
    if (depth > 0 and not cut_layer) or not _is_cut_entity(entity, layer, cut_layer):
        if depth == 0 and kind in ("LINE", "LWPOLYLINE") and (
                BEND_LAYER_RE.search(layer) or _linetype(entity, layer) in NON_CUT_LINETYPES):
            pts = [(v.x * data.units_to_mm, v.y * data.units_to_mm) for v in p.flattening(0.05)]
            if len(pts) >= 2 and cad_fix.is_straight(pts):
                data.bend_raw.append((pts[0], pts[-1], layer))  # maybe a bend line: decided once parts are known
        return
    if _is_closed(entity, p):
        closed_paths.append((p, layer))
    elif kind in ("LINE", "ARC", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"):
        edge_entities.append(entity)


def _dim_points(entity, k: float) -> list[tuple[float, float]]:
    """Where a dimension touches the drawing: the ends of its extension lines, the point on an arc."""
    out = []
    for name in ("defpoint2", "defpoint3", "defpoint4", "defpoint5"):
        if entity.dxf.hasattr(name):
            v = entity.dxf.get(name)
            out.append((v.x * k, v.y * k))
    return out


def _is_cut_entity(entity, layer: str, cut_layer: str) -> bool:
    if cut_layer:
        return layer.lower() == cut_layer.lower()
    if IGNORE_LAYER_RE.search(layer):
        return False
    return _linetype(entity, layer) not in NON_CUT_LINETYPES


def _linetype(entity, layer: str) -> str:
    linetype = entity.dxf.get("linetype", "BYLAYER").upper()
    if linetype == "BYLAYER" and entity.doc and layer in entity.doc.layers:
        linetype = entity.doc.layers.get(layer).dxf.get("linetype", "CONTINUOUS").upper()
    return linetype


def _is_closed(entity, p) -> bool:
    kind = entity.dxftype()
    if kind == "CIRCLE":
        return True
    if kind in ("LWPOLYLINE", "POLYLINE"):  # POLYLINE (R12 files) says is_closed, LWPOLYLINE closed
        closed = entity.is_closed if kind == "POLYLINE" else entity.closed
        return bool(closed) or (len(p) > 0 and p.start.isclose(p.end, abs_tol=1e-6))
    if kind == "ELLIPSE":
        return math.isclose(abs(entity.dxf.end_param - entity.dxf.start_param), math.tau, abs_tol=1e-6)
    if kind == "SPLINE":
        return bool(entity.closed) or (len(p) > 0 and p.start.isclose(p.end, abs_tol=1e-6))
    return False


def _clean_text(text) -> str:
    text = "" if text is None else arabic(str(text))
    text = text.replace("%%c", "Ø").replace("%%C", "Ø").replace("%%d", "°").replace("%%p", "±")
    text = re.sub(r"\\[A-Za-z][^;\\]*;|\\P|[{}]", " ", text)  # MTEXT inline codes
    return re.sub(r"\s+", " ", text).strip()


def _text_item(entity, scale: float) -> TextItem | None:
    kind = entity.dxftype()
    if kind == "MTEXT":
        text = _clean_text(entity.plain_text())
        height = entity.dxf.get("char_height", 2.5)
        x, y = entity.dxf.insert.x, entity.dxf.insert.y
        attach = entity.dxf.get("attachment_point", 1)
        halign = (attach - 1) % 3  # 0 left, 1 centre, 2 right
        valign = (attach - 1) // 3  # 0 top, 1 middle, 2 bottom
        y += {0: -height / 2, 1: 0, 2: height / 2}[valign]
    else:
        text = _clean_text(entity.dxf.get("text", ""))
        height = entity.dxf.get("height", 2.5)
        h = entity.dxf.get("halign", 0)
        v = entity.dxf.get("valign", 0)
        if (h or v) and entity.dxf.hasattr("align_point"):
            x, y = entity.dxf.align_point.x, entity.dxf.align_point.y
        else:
            x, y = entity.dxf.insert.x, entity.dxf.insert.y
        halign = {0: 0, 1: 1, 2: 2, 4: 1}.get(h, 0)
        if v in (0, 1):
            y += height / 2
        elif v == 3:
            y -= height / 2
    if not text:
        return None
    width = _text_width(text, height)
    x += {0: width / 2, 1: 0, 2: -width / 2}[halign]
    return TextItem(text, x * scale, y * scale, height * scale, entity.dxf.get("layer", "0"), width * scale)


def _title_from_attributes(data: DrawingData) -> None:
    """A block whose attributes name the drawing (DWG_NO, REV, SCALE ...) is the title block. Blocks with only
    part attributes (PART_NO, NAME, THK) are labels of single flat patterns - unless there is just one of them."""
    titles = [items for items in data.inserts if any(t.key in DRAWING_KEYS for t in items)]
    labels = [items for items in data.inserts if items not in titles and any(t.key for t in items)]
    if not titles and len(labels) == 1:
        titles = labels
    for items in titles:
        for item in items:
            item.title = True
            if item.key and item.text and item.key not in data.title_block:
                data.title_block[item.key] = item.text


def _title_from_texts(data: DrawingData, texts: list[TextItem]) -> None:
    """'MATERIAL : SS400' style notes. A key written with different values in one drawing
    (e.g. 'Thickness=3.00' and 'Thickness=4.00' next to each flat pattern exported from a
    sheet-metal program) describes single parts, not the whole drawing, so it is skipped."""
    found: dict[str, set[str]] = {}
    for item in texts:
        match = _KEY_VALUE_RE.match(item.text)
        if not match:
            continue
        key, value = _TITLE_LOOKUP.get(normalize(match.group(1))), match.group(2)
        if not key or value in _EMPTY_VALUES or (key == "material" and value.isdigit()):
            continue
        found.setdefault(key, set()).add(value)
    for key, values in found.items():
        if len(values) == 1 and key not in data.title_block:
            data.title_block[key] = values.pop()


# ---- BOM table ----------------------------------------------------------
def _find_bom(data: DrawingData, tables: list[list[list[str]]], texts: list[TextItem]) -> None:
    best: TableImport | None = None
    for rows in tables:
        candidate = prepare_rows(rows)
        if len(candidate.mapping) >= 2 and (best is None or len(candidate.data_rows) > len(best.data_rows)):
            best = candidate
    if best:
        data.bom, data.bom_source = best, "table"
        return
    grid = _text_grid_table(texts)
    if grid:
        data.bom, data.bom_source = grid, "text"


def _group_rows(texts: list[TextItem]) -> list[list[TextItem]]:
    rows: list[list[TextItem]] = []
    for item in sorted(texts, key=lambda t: -t.y):
        if rows:
            ref = rows[-1][0]
            if abs(ref.y - item.y) <= max(ref.height, item.height) * 0.6:
                rows[-1].append(item)
                continue
        rows.append([item])
    for row in rows:
        row.sort(key=lambda t: t.x)
    return rows


def _text_grid_table(texts: list[TextItem]) -> TableImport | None:
    """Rebuild a BOM drawn as lines + TEXT (the usual way in ZWCAD title blocks)."""
    candidates = [t for t in texts if not _KEY_VALUE_RE.match(t.text)]
    rows = _group_rows(candidates)
    header_idx, header_hits = -1, 0
    for i, row in enumerate(rows):
        hits = len({match_header(t.text) for t in row} - {None})
        if hits >= 3 and hits > header_hits:
            header_idx, header_hits = i, hits
    if header_idx < 0:
        return None
    header = rows[header_idx]
    # Column boundaries half way between neighbouring header captions. Using the caption extents
    # (not their centres) keeps short left-aligned values such as "P-1" in the right column.
    bounds = [(a.right + b.left) / 2 for a, b in zip(header, header[1:])]
    margin = header[0].height * 6
    left, right = header[0].left - margin, header[-1].right + margin
    pitch = header[0].height * 2.5

    def to_cells(row: list[TextItem]) -> list[str] | None:
        cells = [""] * len(header)
        inside = [t for t in row if left <= t.x <= right]
        if not inside:
            return None
        for t in inside:
            idx = bisect.bisect(bounds, t.x)
            cells[idx] = (cells[idx] + " " + t.text).strip()
        return cells

    def collect(direction: int) -> list[list[str]]:
        out, last_y, i, limit = [], header[0].y, header_idx + direction, pitch * 2.2
        while 0 <= i < len(rows):
            row = rows[i]
            gap = abs(row[0].y - last_y)
            if gap > limit:
                break
            cells = to_cells(row)
            if cells is None or sum(1 for c in cells if c) < 2:
                break
            if not out:
                limit = max(limit, gap * 1.6)  # actual row pitch of this table
            out.append(cells)
            last_y = row[0].y
            i += direction
        return out

    below = collect(+1)
    above = collect(-1)  # BOM grows upward from the title block -> header at the bottom
    body = below if len(below) >= len(above) else above
    if not body:
        return None
    item_col = next((i for i, t in enumerate(header) if match_header(t.text) == "item_no"), None)
    if item_col is not None and all(re.fullmatch(r"\d+", r[item_col] or "") for r in body):
        body.sort(key=lambda r: int(r[item_col]))
    table = prepare_rows([[t.text for t in header]] + body)
    table.header_index = 0
    return table


# ---- profiles -------------------------------------------------------------
def _polygon(p, scale: float) -> list[tuple[float, float]]:
    return [(v.x * scale, v.y * scale) for v in p.flattening(0.05)]


def _area(points: list[tuple[float, float]]) -> float:
    s = 0.0
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        s += x0 * y1 - x1 * y0
    return abs(s) / 2


def _perimeter(points: list[tuple[float, float]], closed: bool = True) -> float:
    pts = points + points[:1] if closed else points
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def _build_profiles(edge_entities, closed_paths, scale: float, gap_tol: float | None = None
                    ) -> tuple[list[Profile], list[tuple[float, float]], cad_fix.Repair | None]:
    """Closed loops of the cut lines, and the start point of every chain of lines that does not close.
    gap_tol given: the chains that do not close are repaired (cad_fix.repair_lines) and their loops added."""
    profiles: list[Profile] = []
    open_chains: list[tuple[float, float]] = []
    loose: list[tuple[list[tuple[float, float]], str]] = []
    for p, layer in closed_paths:
        pts = _polygon(p, scale)
        if len(pts) >= 3:
            profiles.append(Profile(pts, _area(pts), _perimeter(pts), layer))
    if edge_entities:
        from ezdxf import edgeminer, edgesmith

        try:
            edges = list(edgesmith.edges_from_entities_2d(edge_entities, gap_tol=0.01))
            deposit = edgeminer.Deposit(edges, gap_tol=0.01)
            for chain in edgeminer.find_all_simple_chains(deposit):
                payload = getattr(chain[0], "payload", None)
                layer = payload.dxf.layer if payload is not None else ""
                if edgeminer.is_loop(chain, gap_tol=0.01):
                    pts = _polygon(edgesmith.path2d_from_chain(chain), scale)
                    if len(pts) >= 3:
                        profiles.append(Profile(pts, _area(pts), _perimeter(pts), layer))
                    continue
                if gap_tol is not None:
                    try:
                        pts = _polygon(edgesmith.path2d_from_chain(chain), scale)
                    except Exception:  # noqa: BLE001 - fall back to the ends of every edge
                        pts = [(v.x * scale, v.y * scale) for e in chain for v in (e.start, e.end)]
                    loose.append((pts, layer))
                elif sum(e.length for e in chain) * scale >= 5.0:  # a gap at a corner, a line drawn short
                    open_chains.append((round(chain[0].start.x * scale, 1), round(chain[0].start.y * scale, 1)))
        except Exception:  # noqa: BLE001 - chaining is best effort
            pass
    fixed = None
    if gap_tol is not None:
        fixed = cad_fix.repair_lines(loose, gap_tol)
        for pts, layer in fixed.loops:
            profiles.append(Profile(pts, _area(pts), _perimeter(pts), layer))
    return [p for p in profiles if p.area > 1.0], open_chains, fixed  # drop specks (< 1 mm2)


def _drop_duplicate_loops(data: DrawingData) -> None:
    """A loop drawn twice (two polylines on top of each other) would be cut twice: keep one."""
    seen: set[tuple] = set()
    kept = []
    for prof in data.profiles:
        x0, y0, x1, y1 = prof.bbox
        sig = (round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1), round(prof.area), round(prof.perimeter))
        if sig in seen:
            data.fixes.append(Fix(FIX_DUP_LOOP, (x0 + x1) / 2, y1, prof.perimeter))
            continue
        seen.add(sig)
        kept.append(prof)
    data.profiles = kept


def _inside(inner: Profile, outer: Profile) -> bool:
    ix0, iy0, ix1, iy1 = inner.bbox
    ox0, oy0, ox1, oy1 = outer.bbox
    if ix0 < ox0 or iy0 < oy0 or ix1 > ox1 or iy1 > oy1 or inner.area >= outer.area:
        return False
    from ezdxf.math import Vec2, is_point_in_polygon_2d

    probe = inner.points[: max(1, min(8, len(inner.points)))]
    return all(is_point_in_polygon_2d(Vec2(pt), outer.polygon) >= 0 for pt in probe)


def _point_in(profile: Profile, x: float, y: float) -> bool:
    x0, y0, x1, y1 = profile.bbox
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    from ezdxf.math import Vec2, is_point_in_polygon_2d

    return is_point_in_polygon_2d(Vec2(x, y), profile.polygon) > 0


def _classify_profiles(data: DrawingData, pieces: list[Piece] | None = None) -> None:
    profiles = data.profiles
    profiles.sort(key=lambda p: -p.area)
    # Frames and table borders: they contain the title block / BOM text (not the labels of one part).
    table_points = [(t.x, t.y) for t in data.texts if t.title or _is_table_text(t)]
    for prof in profiles:
        if any(_point_in(prof, x, y) for x, y in table_points):
            prof.is_container = True
    # Containment tree among the remaining loops (smallest enclosing loop = parent).
    active = [i for i, p in enumerate(profiles) if not p.is_container]

    def link(loops: list[int]) -> None:
        for pos, i in enumerate(loops):
            profiles[i].parent = None
            for j in reversed(loops[:pos]):
                if _inside(profiles[i], profiles[j]):
                    profiles[i].parent = j
                    break

    link(active)
    if data.gap_tol and _find_glyphs(data, active, pieces or []):
        active = [i for i in active if not profiles[i].is_glyph]
        link(active)  # without the letters a part no longer looks like a frame around parts
    # A loop whose children have children is a frame around parts, not a part.
    for i in active:
        kids = [k for k in active if profiles[k].parent == i]
        if any(profiles[g].parent in kids for g in active):
            profiles[i].is_container = True
            for k in kids:
                profiles[k].parent = None
    for i in active:
        prof = profiles[i]
        if prof.is_container:
            continue
        if prof.parent is not None and profiles[prof.parent].is_container:
            prof.parent = None
        if prof.parent is not None:
            profiles[prof.parent].holes.append(i)
    for prof in profiles:
        if prof.is_outer:
            holes = [profiles[h] for h in prof.holes]
            prof.net_area = prof.area - sum(h.area for h in holes)
            prof.cut_length = prof.perimeter + sum(h.perimeter for h in holes)
            labels = [t.text for t in data.texts
                      if _point_in(prof, t.x, t.y) and not any(_point_in(h, t.x, t.y) for h in holes)]
            prof.label = " ".join(labels[:2])


def _find_glyphs(data: DrawingData, active: list[int], pieces: list[Piece]) -> bool:
    """Text exploded into lines inside a part ('90' left from the bend note): small loops and strokes written
    next to each other like letters. They are taken out (not cut); True when any was found."""
    profiles = data.profiles
    kids: dict[int, list[int]] = {}
    for i in active:
        if profiles[i].parent is not None:
            kids.setdefault(profiles[i].parent, []).append(i)

    def small_in(size: float, host: int) -> bool:
        hw, hh = profiles[host].size
        return size <= GLYPH_MAX and size * 2 <= min(hw, hh)

    by_host: dict[int, list[GlyphItem]] = {}
    for i in active:
        prof = profiles[i]
        if (prof.parent is None or not small_in(max(prof.size), prof.parent) or cad_fix.is_circle(prof.points)
                or cad_fix.is_slot(prof.points)):  # round and oblong holes are cut, never letters
            continue
        counter = bool(kids.get(i))
        concave = prof.area < 0.88 * cad_fix.hull_area(prof.points)
        by_host.setdefault(prof.parent, []).append(GlyphItem(prof.bbox, counter or concave, ("loop", i), counter))
    by_area = sorted(active, key=lambda k: profiles[k].area)
    for n, piece in enumerate(pieces):
        if piece.spur or len(piece.points) < 2:
            continue
        x0, y0, x1, y1 = piece.bbox
        x, y = piece.points[0]
        host = next((k for k in by_area if profiles[k].parent is None and _point_in(profiles[k], x, y)), None)
        if host is None or not small_in(max(x1 - x0, y1 - y0), host):
            continue
        # a curved stroke looks like a letter; straight strokes ('1', '-', a centre mark '+') only go with one
        by_host.setdefault(host, []).append(GlyphItem(piece.bbox, not piece.straight, ("piece", n)))
    found = False
    for host, items in by_host.items():
        for group in cad_fix.text_clusters(items):
            x0 = min(it.bbox[0] for it in group)
            y0 = min(it.bbox[1] for it in group)
            x1 = max(it.bbox[2] for it in group)
            y1 = max(it.bbox[3] for it in group)
            why = _cut_on_purpose(group, host, profiles, kids, pieces, data.dim_points)
            if why:  # lettering / a pattern of the part itself: cut as drawn
                data.fixes.append(Fix(cad_fix.FIX_KEPT, (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0),
                                      f"{len(group)} ส่วน ขนาด {x1 - x0:.0f}x{y1 - y0:.0f} มม. – {why}", part=host))
                continue
            found = True
            for item in group:
                kind, k = item.ref
                if kind == "piece":
                    pieces[k].kind = FIX_GLYPH
                    continue
                stack = [k]
                while stack:
                    g = stack.pop()
                    profiles[g].is_glyph = True
                    stack += kids.get(g, [])
            data.fixes.append(Fix(FIX_GLYPH, (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0),
                                  f"{len(group)} ส่วน ขนาด {x1 - x0:.0f}x{y1 - y0:.0f} มม. – ไม่ตัด", part=host))
    for prof in profiles:
        if prof.is_glyph:
            data.removed.append((FIX_GLYPH, prof.points + prof.points[:1]))
    return found


def _cut_on_purpose(group: list, host: int, profiles: list, kids: dict, pieces: list, dims: list) -> str:
    """Why a group that looks like letters is cut as drawn ('' = text left on the drawing, taken out):
    a dimension on it (a real hole, not text), the RRS logo - a pattern of many plain shapes packed together (its
    honeycomb) - or pieces of lettering whose other letters are cut holes of the same part (the G of the RUNGRUENG
    stencil). A number or word alone in a part ('90') is taken out as before."""
    x0, y0 = min(it.bbox[0] for it in group), min(it.bbox[1] for it in group)
    x1, y1 = max(it.bbox[2] for it in group), max(it.bbox[3] for it in group)
    h = y1 - y0

    def points(item) -> list:
        kind, k = item.ref
        return profiles[k].points if kind == "loop" else pieces[k].points

    for item in group:
        bx0, by0, bx1, by1 = item.bbox
        for dx, dy in dims:
            if (bx0 - 1 <= dx <= bx1 + 1 and by0 - 1 <= dy <= by1 + 1
                    and cad_fix.dist_to_loop((dx, dy), points(item)) <= 1.0):
                return "มีบอกขนาดในแบบ เป็นรูตัดจริง"
    loops = [it for it in group if it.ref[0] == "loop"]
    if len(loops) >= 12 and len(loops) >= 0.8 * len(group) and not any(it.counter for it in loops):
        plain = sum(1 for it in loops
                    if profiles[it.ref[1]].area >= 0.88 * cad_fix.hull_area(profiles[it.ref[1]].points))
        if plain >= 0.7 * len(loops):
            return "โลโก้ RRS (ลวดลายที่ตัดในชิ้นงาน) – ไม่ลบ"
    members = {it.ref[1] for it in loops}
    for k in kids.get(host, []):
        letter = profiles[k]
        if k in members or letter.is_glyph or cad_fix.is_circle(letter.points) or cad_fix.is_slot(letter.points):
            continue
        if not (kids.get(k) or letter.area < 0.88 * cad_fix.hull_area(letter.points)):
            continue  # a plain hole, not a letter
        _lx0, ly0, _lx1, ly1 = letter.bbox
        lh = ly1 - ly0
        if (0.5 * h <= lh <= 2.5 * h and min(y1, ly1) - max(y0, ly0) >= 0.5 * min(h, lh)
                and cad_fix._bbox_gap((x0, y0, x1, y1), letter.bbox) <= max(h, lh)):
            return "ตัวอักษรที่ตัดในชิ้นงาน (เช่น RUNGRUENG) – ไม่ลบ"
    return ""


def _settle_fixes(data: DrawingData, fixed: cad_fix.Repair) -> None:
    """Decide what every line taken out was (overshoot, bend line, stray line, a line that does not close),
    find the part every fix belongs to and list what cannot be repaired."""
    profiles = data.profiles
    outers = [i for i, p in enumerate(profiles) if p.is_outer]

    def inside(x: float, y: float) -> int:
        return next((i for i in outers if _point_in(profiles[i], x, y)), -1)

    def near(x: float, y: float, tol: float = BEND_TOUCH) -> int:
        hit = inside(x, y)
        if hit >= 0:
            return hit
        best, best_d = -1, tol
        for i in outers:
            bx0, by0, bx1, by1 = profiles[i].bbox
            if bx0 - tol <= x <= bx1 + tol and by0 - tol <= y <= by1 + tol:
                d = cad_fix.dist_to_loop((x, y), profiles[i].points)
                if d <= best_d:
                    best, best_d = i, d
        return best

    def in_hole(i: int, x: float, y: float) -> bool:
        return any(_point_in(profiles[h], x, y) for h in profiles[i].holes)

    def add_bend(i: int, a, b, text: str = "") -> None:
        profiles[i].bends.append((a, b))
        data.fixes.append(Fix(FIX_BEND, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, math.dist(a, b), text, part=i))
        data.removed.append((FIX_BEND, [a, b]))

    def is_bend(i: int, a, b) -> bool:
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        loop = profiles[i].points
        return (math.dist(a, b) >= 10 and not in_hole(i, mx, my)
                and cad_fix.dist_to_loop(a, loop) <= BEND_TOUCH and cad_fix.dist_to_loop(b, loop) <= BEND_TOUCH)

    for f in data.fixes:
        if f.part < 0:
            f.part = near(f.x, f.y)
    open_at: list[tuple[float, float]] = []
    for piece in fixed.pieces:
        pts = piece.points
        if piece.kind == FIX_GLYPH:
            data.removed.append((FIX_GLYPH, pts))
            continue
        a, b = pts[0], pts[-1]
        mid = pts[len(pts) // 2] if len(pts) > 2 else ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if piece.spur:
            piece.kind = FIX_OVERSHOOT
            data.fixes.append(Fix(FIX_OVERSHOOT, mid[0], mid[1], piece.length, part=near(*(piece.base or mid))))
        else:
            host = inside(*mid)
            if host >= 0 and piece.straight and is_bend(host, a, b):
                add_bend(host, a, b, "เส้นบนเลเยอร์ตัด – ไม่ตัด")
                continue
            if host >= 0 and piece.straight:
                piece.kind = FIX_STRAY
                data.fixes.append(Fix(FIX_STRAY, mid[0], mid[1], piece.length, part=host))
            elif host >= 0:
                piece.kind = FIX_OPEN_IN_PART
                text = f"ยาว {piece.length:.0f} มม." + (f" ปลายห่าง {piece.gap:.1f} มม." if piece.gap else "")
                data.fixes.append(Fix(FIX_OPEN_IN_PART, a[0], a[1], piece.length, text, part=host))
                open_at.append(a)
            elif piece.length >= 5.0:
                piece.kind = FIX_OPEN
                text = f"ยาว {piece.length:.0f} มม." + (
                    f" ปลายห่าง {piece.gap:.1f} มม. (ต่อเองได้ไม่เกิน {data.gap_tol:g} มม.)" if piece.gap else "")
                data.fixes.append(Fix(FIX_OPEN, a[0], a[1], piece.length, text))
                open_at.append(a)
            else:
                continue
        data.removed.append((piece.kind, pts))
    for a, b in fixed.bends:  # straight lines dividing a part, on the cut layer
        host = inside((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if host >= 0:
            add_bend(host, a, b, "เส้นบนเลเยอร์ตัด – ไม่ตัด")
    for a, b, layer in data.bend_raw:  # lines on bend / centre layers across a part
        host = inside((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if host >= 0 and is_bend(host, a, b):
            add_bend(host, a, b, f"เลเยอร์ {layer}")
    for t in data.texts:  # '90' / 'UP 90° R 0' written in the part: the laser files only carry the cut lines
        if t.title or not t.text or not DIM_TEXT_RE.match(t.text):
            continue
        host = inside(t.x, t.y)
        if host >= 0:
            data.fixes.append(Fix(FIX_TEXT, t.x, t.y, t.height, f"'{t.text}'", part=host))
    data.open_chains = sum(1 for f in data.fixes if f.kind in UNFIXED)
    data.open_examples = [(round(x, 1), round(y, 1)) for x, y in open_at][:300]


def part_fixes(data: DrawingData, index: int) -> list[Fix]:
    return [f for f in data.fixes if f.part == index]


def profile_bends(data: DrawingData, prof: Profile) -> list[list[tuple[float, float]]]:
    """Bend lines of a part in the coordinates of profile_outline (origin at the bounding box corner)."""
    x0, y0, _x1, _y1 = prof.bbox
    return [[(round(a[0] - x0, 2), round(a[1] - y0, 2)), (round(b[0] - x0, 2), round(b[1] - y0, 2))]
            for a, b in prof.bends]


def _is_table_text(t: TextItem) -> bool:
    if t.key:  # attribute of a part label block
        return False
    match = _KEY_VALUE_RE.match(t.text)
    if match:
        return _TITLE_LOOKUP.get(normalize(match.group(1))) in DRAWING_KEYS
    return len(normalize(t.text)) > 1 and match_header(t.text) not in (None, "thickness")


# ---- labels of each flat pattern: code, name, thickness ------------------
def _bbox_gap(bbox: tuple[float, float, float, float], t: TextItem) -> float:
    """Distance between a part's bounding box and the box of a text (0 when they overlap)."""
    x0, y0, x1, y1 = bbox
    dx = max(x0 - t.right, 0, t.left - x1)
    dy = max(y0 - (t.y + t.height / 2), 0, (t.y - t.height / 2) - y1)
    return math.hypot(dx, dy)


class _BoxGrid:
    """Bounding boxes in a uniform grid, to find the parts near a text without measuring all of them."""

    def __init__(self, boxes: dict[int, tuple[float, float, float, float]]):
        sizes = sorted(max(x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes.values())
        self.cell = max(sizes[len(sizes) // 2], sizes[-1] / 64, 1e-6)  # a box covers at most 65 x 65 cells
        self.ids = set(boxes)
        self.cells: dict[tuple[int, int], list[int]] = {}
        for i, box in boxes.items():
            for key in self._keys(*self._span(*box)):
                self.cells.setdefault(key, []).append(i)

    def _span(self, x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        c = self.cell
        return math.floor(x0 / c), math.floor(y0 / c), math.floor(x1 / c), math.floor(y1 / c)

    @staticmethod
    def _keys(gx0: int, gy0: int, gx1: int, gy1: int):
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                yield gx, gy

    def near(self, x0: float, y0: float, x1: float, y1: float) -> set[int]:
        """Every box that may touch the area (and some that do not)."""
        gx0, gy0, gx1, gy1 = self._span(x0, y0, x1, y1)
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > len(self.ids):  # a huge text over small parts: check them all
            return set(self.ids)
        out: set[int] = set()
        for key in self._keys(gx0, gy0, gx1, gy1):
            out.update(self.cells.get(key, ()))
        return out


def _label_profiles(data: DrawingData) -> None:
    """Give every text near a flat pattern to that part (inside it, or within LABEL_DISTANCE text heights)
    and read its code (RRS-T-001), name (เฟรมบน), thickness (t3 / Thickness=3.00 / หนา 3 มิล), material, qty."""
    profiles = data.profiles
    outers = [i for i, p in enumerate(profiles) if p.is_outer]
    if not outers:
        data.notes = [t for t in data.texts if t.text and not t.title]
        return
    boxes = {i: profiles[i].bbox for i in outers}
    grid = _BoxGrid(boxes)
    containers = [p for p in profiles if p.is_container]
    part_frames = {i: {c for c, frame in enumerate(containers) if _point_in(frame, *profiles[i].points[0])}
                   for i in outers}
    near: dict[int, list[tuple[float, TextItem]]] = {i: [] for i in outers}
    data.notes = []
    owned: list[tuple[TextItem, float, int]] = []
    for t in data.texts:
        if t.title or not t.text:
            continue
        owners = _owners(t, grid, boxes, profiles, containers, part_frames)
        if not owners:
            data.notes.append(t)
        for gap, i in owners:
            near[i].append((gap, t))
        if len(owners) == 1:
            owned.append((t, *owners[0]))
    _stacked_material(data, owned, near)
    for i, items in near.items():
        profiles[i].info = read_labels(items)


def _stacked_material(data: DrawingData, owned: list[tuple[TextItem, float, int]],
                      near: dict[int, list[tuple[float, TextItem]]]) -> None:
    """'M=Steel' as one more line under the code / name / thickness / qty lines of a part belongs to that
    part even when the column of lines reaches past LABEL_DISTANCE (else it would be a note for every part)."""
    moved = True
    while moved:
        moved = False
        for t in [n for n in data.notes if parse_material(n.text)[0] or parse_tooling(n.text)]:
            h = max(t.height, 1e-6)
            tool = bool(parse_tooling(t.text))  # a die line is often written indented under its punch
            above = [(gap, i) for o, gap, i in owned
                     if (abs(o.left - t.left) <= h or (tool and abs(o.left - t.left) <= 12 * h))
                     and 0 < abs(o.y - t.y) <= 1.8 * max(h, o.height)]
            if len({i for _gap, i in above}) != 1:
                continue
            gap, i = min(above)
            data.notes.remove(t)
            near[i].append((gap + h, t))
            owned.append((t, gap + h, i))
            moved = True


def _owners(t: TextItem, grid: _BoxGrid, boxes, profiles: list[Profile], containers: list[Profile],
            part_frames: dict[int, set[int]]) -> list[tuple[float, int]]:
    """(gap, part) the text labels: the part it is written in, else the nearest part within LABEL_DISTANCE
    text heights - every such part for 'อย่างละ 2 ชิ้น'. [] = a general note of the drawing."""
    limit = LABEL_DISTANCE * max(t.height, 1e-6)
    found = grid.near(t.left - limit, t.y - t.height / 2 - limit, t.right + limit, t.y + t.height / 2 + limit)
    if not found:
        return []
    inside = [i for i in found if _point_in(profiles[i], t.x, t.y)]
    if inside:
        return [(0.0, min(inside, key=lambda i: (profiles[i].area, i)))]
    close = sorted((gap, i) for i in found if (gap := _bbox_gap(boxes[i], t)) <= limit)
    if not close:
        return []
    frames = {c for c, frame in enumerate(containers) if _point_in(frame, t.x, t.y)}
    close = [(gap, i) for gap, i in close if frames <= part_frames[i]]  # not a title block cell next to a part
    return close if _EACH_RE.search(t.text) else close[:1]


def parse_qty(text) -> float:
    """'16 ชิ้น', '16ชิ้น', 'จำนวน 16', 'QTY: 4', '8 pcs', '1,000 ชิ้น' -> the quantity; 0 when the text gives none."""
    match = _QTY_RE.search("" if text is None else arabic(str(text)))
    return to_number(match.group(1) or match.group(2)) if match else 0


# Tools of the press brake written under the part's lines by the drafter, one tool a line:
#   Sec.1 = P ("punch") - L400      section 1 of the bends: punch P, 400 long
#           DV22 - L400             its die: V 22, 400 long
_TOOL_RE = re.compile(r"(?:\bsec(?:tion)?\s*\.?\s*(\d+)\s*[=:]\s*)?\b([A-Za-z][A-Za-z0-9./]*?)\s*"
                      r"(\([^)]*\))?\s*[-–]\s*L\s*\.?\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)


def parse_tooling(text) -> list[dict]:
    """'Sec.1 = P ("punch") - L400' -> [{sec: 1, tool: 'P', note: 'punch', length: 400}]; 'DV22 - L400' -> [{sec:
    None, tool: 'DV22', length: 400}]; [] for a text that is not a tool."""
    out = []
    for m in _TOOL_RE.finditer("" if text is None else str(text)):
        note = (m.group(3) or "").strip("() \"'“”")
        out.append({"sec": int(m.group(1)) if m.group(1) else None, "tool": m.group(2).upper(), "note": note,
                    "length": to_number(m.group(4))})
    return out


def _is_die(tool: str) -> bool:
    return bool(re.match(r"^(?:D|V)\w*\d", tool))  # DV22, V16, D25


def tooling_sections(lines: list[str]) -> list[dict]:
    """The tool lines of a part, top to bottom -> its sections of bends: [{sec, punch, punch_len, die, die_len}].
    'Sec.N = …' starts a section with its punch; a die line (DV22) goes to the section above it."""
    sections: list[dict] = []
    for line in lines:
        for item in parse_tooling(line):
            if item["sec"] is not None or not sections or (not _is_die(item["tool"]) and sections[-1]["punch"]):
                if _is_die(item["tool"]) and item["sec"] is None:
                    sections.append({"sec": len(sections) + 1, "punch": "", "punch_len": 0, "die": item["tool"],
                                     "die_len": item["length"]})
                    continue
                sections.append({"sec": item["sec"] or len(sections) + 1, "punch": "", "punch_len": 0, "die": "",
                                 "die_len": 0})
            sec = sections[-1]
            if _is_die(item["tool"]) and not sec["die"]:
                sec["die"], sec["die_len"] = item["tool"], item["length"]
            elif not sec["punch"]:
                sec["punch"], sec["punch_len"] = item["tool"], item["length"]
                if item["note"]:
                    sec["punch_note"] = item["note"]
    return sections


def tooling_text(sections: list[dict]) -> str:
    """As the drafter writes it, on one line for the Part List:
    'Sec.1 = P (punch) - L400, DV22 - L400 / Sec.2 = …'."""
    out = []
    for s in sections:
        punch = (f"{s['punch']}" + (f" ({s['punch_note']})" if s.get("punch_note") else "")
                 + f" - L{s['punch_len']:g}") if s.get("punch") else ""
        die = f"{s['die']} - L{s['die_len']:g}" if s.get("die") else ""
        out.append(f"Sec.{s['sec']} = " + ", ".join(x for x in (punch, die) if x))
    return " / ".join(out)


def parse_material(text) -> tuple[str, str]:
    """('Steel', 'M=Steel') from a text holding 'M=Steel'; ('', '') without one.
    'steel' / 'STEEL' -> 'Steel', 'aluminium' -> 'Aluminium', codes stay upper case: 'ss400' -> 'SS400'."""
    match = _MAT_RE.search("" if text is None else str(text))
    if not match:
        return "", ""
    value = match.group(1).strip(".-")
    if value.isascii():
        value = value.capitalize() if value.isalpha() else value.upper()
    return value, match.group(0).strip()


def _note_material(notes: list[TextItem]) -> tuple[str, str]:
    """The material of the general notes when they give just one ('M=Steel' for the whole drawing)."""
    found = [m for t in notes if (m := parse_material(t.text))[0]]
    if not found or len({m for m, _t in found}) > 1:
        return "", ""
    return found[0]


def _note_qty(notes: list[TextItem]) -> tuple[float, bool, str]:
    """The quantity of the general notes when they give just one: (qty, written as 'อย่างละ', the text)."""
    found = [(q, bool(_EACH_RE.search(t.text)), t.text) for t in notes if (q := parse_qty(t.text))]
    if not found or len({q for q, _each, _text in found}) > 1:
        return 0, False, ""
    return found[0][0], any(each for _q, each, _text in found), found[0][2]


def _name_text(text: str) -> str:
    """The text when it can be a part name: not a bend note ('90.0', 'UP 90° R 0') or a lone letter ('t')."""
    text = re.sub(r"\s+", " ", text or "").strip(" -:=,/")
    letters = sum(1 for ch in text if ch.isalpha())
    if _BEND_RE.match(text) or (letters < 2 and not re.fullmatch(r"[A-Za-z]{1,3}\d+", text)):
        return ""
    return text


def read_labels(items: list[tuple[float, TextItem]]) -> dict:
    """items: (distance from the part, text). Nearer texts win; an attribute or 'KEY: value' wins over a guess.
    A name written with no key is kept as 'label_name' (the one closest to the code, else the nearest)."""
    info: dict = {}
    names: list[tuple[int, float, float, str, float, float]] = []  # (rank, gap, -height, name, x, y)
    code_at = None
    tools = sorted(((t.y, t.x, t.text.strip()) for _gap, t in items if not t.key and parse_tooling(t.text)),
                   key=lambda v: (-v[0], v[1]))  # top to bottom: Sec.1, its die, Sec.2 …
    if tools:
        info["tooling"] = tooling_sections([text for _y, _x, text in tools])
        info["tooling_lines"] = [text for _y, _x, text in tools]
    for gap, t in sorted(items, key=lambda it: it[0]):
        text = t.text.strip()
        if not t.key and parse_tooling(text):
            continue  # a tool of the press brake: not a name, a thickness or a quantity
        material, material_text = parse_material(text) if not t.key else ("", "")
        if material:  # 'RRS-T-001 เฟรมบน t3 16 ชิ้น M=Steel': the material, then read the rest
            if "material" not in info:
                info["material"], info["material_text"] = material, material_text
            text = _MAT_RE.sub(" ", text).strip()
            if not text:
                continue
        key, value = t.key, text
        if not key:
            match = _KEY_VALUE_RE.match(text)
            if match:
                key, value = _TITLE_LOOKUP.get(normalize(match.group(1)), "-"), match.group(2).strip()
        if key:
            if key not in PART_LABEL_KEYS or not value or value in _EMPTY_VALUES:
                continue  # 'Main Unit=Millimeters', 'DWG NO: ...'
            if key == "thickness":
                value = parse_thickness(value)
            elif key == "qty":
                value = to_number(value)
                if value and "qty" not in info:
                    info["qty_text"] = f"QTY = {text}" if t.key else text  # an attribute holds the number only
            elif key == "material" and value.isdigit():
                continue  # 'Material=1' from sheet-metal exports
            elif key == "material" and "material" not in info:
                info["material_text"] = f"{t.key}={value}" if t.key else text
            elif key == "part_no" and _CODE_RE.fullmatch(value):
                value = value.upper()
            if value and key not in info:
                info[key] = value
            continue
        code = next((m for m in _CODE_RE.finditer(text) if any(ch.isdigit() for ch in m.group(1))), None)
        rest = text
        if code:
            info.setdefault("part_no", code.group(1).upper())
            code_at = code_at or (t.x, t.y)
            rest = (text[:code.start()] + " " + text[code.end():]).strip()
        thickness = parse_thickness(rest, plain_number=False)
        if thickness:
            info.setdefault("thickness", thickness)
        qty = parse_qty(rest)
        if qty and "qty" not in info:
            info["qty"], info["qty_text"] = qty, text
        if code:  # 'RRS-T-001 เฟรมบน t3': the rest of the code's text is the name
            name = _name_text(_QTY_RE.sub(" ", strip_thickness(rest)))
            rank = 0
        elif thickness:  # a note with a thickness is not a name ('หนา 9มิล 4 ชิ้น', '3 มิล 1 ชิ้น แก้ความยาว')
            name, rank = "", 1
        elif qty:  # 'ขาจับ 16 ชิ้น' -> 'ขาจับ', used when no other text names the part
            name, rank = _name_text(_QTY_WORDS_RE.sub(" ", _QTY_RE.sub(" ", text))), 2
        else:
            name, rank = _name_text(text), 1
        if name:
            names.append((rank, gap, -t.height, name, t.x, t.y))
    if "name" not in info and names:
        tallest = max(-n[2] for n in names)
        names = [n for n in names if -n[2] >= 0.3 * tallest]  # a small note ('t-tr') is not the name

        def order(n):
            near = n[1] if code_at is None else math.hypot(n[4] - code_at[0], n[5] - code_at[1])
            return n[0], near, n[2]

        info["label_name"] = min(names, key=order)[3]
    return info


# --------------------------------------------------------------------------
# Drawing -> Part List rows
# --------------------------------------------------------------------------


def density_for(material: str, densities: dict[str, float] | None = None) -> float:
    densities = densities or DEFAULT_DENSITIES
    mat = (material or "").upper().replace(" ", "")
    for key in sorted(densities, key=len, reverse=True):
        if mat.startswith(key.upper()) or (len(key) > 3 and key.upper() in mat):
            return densities[key]
    return STEEL_DENSITY


def plate_weight(net_area_mm2: float, thickness_mm: float, density: float) -> float:
    """kg = mm2 x mm x kg/dm3 x 1e-6"""
    return round(net_area_mm2 * thickness_mm * density * 1e-6, 3)


@dataclass
class CandidatePart:
    part: Part
    source: str  # "bom" | "title" | "profile" | "block"
    profile_index: int | None = None
    selected: bool = True
    thickness_source: str = ""  # THK_FROM_PART, THK_FROM_TITLE, THK_DEFAULT, THK_MANUAL ... ("" = not a plate)
    qty_source: str = ""  # QTY_FROM_PART, QTY_FROM_NOTE, QTY_FROM_TITLE, QTY_FROM_BOM, QTY_DEFAULT, QTY_MANUAL
    qty_text: str = ""  # the text of the drawing the quantity was read from ('16 ชิ้น')
    material_source: str = ""  # MAT_FROM_PART ('M=Steel'), MAT_FROM_NOTE, MAT_FROM_TITLE, MAT_MANUAL, MAT_MISSING
    side_source: str = ""  # SIDE_FROM_LAYOUT, SIDE_FROM_PAIR, SIDE_MANUAL ('' = the drawing does not tell)

    def set_qty(self, qty: float, source: str, text: str = "") -> None:
        """Quantity read from the drawing; the part keeps it (drawing_qty) and where it came from (qty_source)."""
        self.part.qty = qty
        self.part.drawing_qty = 0 if source == QTY_DEFAULT else qty
        self.part.qty_source = qty_source_text(source, text)
        self.qty_source, self.qty_text = source, text


def qty_source_text(source: str, text: str = "") -> str:
    return f"{source}: “{text}”" if text else source


def resolve_qty(own: float, note: float = 0, title: float = 0) -> tuple[float, str]:
    """(quantity, where it came from): written next to the part ('16 ชิ้น'), in a general note of the drawing,
    QTY of the title block - else 1."""
    if own:
        return own, QTY_FROM_PART
    if note:
        return note, QTY_FROM_NOTE
    if title:
        return title, QTY_FROM_TITLE
    return 1, QTY_DEFAULT


def resolve_thickness(own: float, drawing: float, default: float = 0,
                      mode: str = "drawing") -> tuple[float, str]:
    """(thickness, where it came from). own = written on the part, drawing = title block,
    default = the user's value; mode "fixed" uses the default for every part whatever the drawing says."""
    if mode == "fixed" and default:
        return default, THK_MANUAL
    if own:
        return own, THK_FROM_PART
    if drawing:
        return drawing, THK_FROM_TITLE
    if default:
        return default, THK_DEFAULT
    return 0, THK_MISSING


def drawing_to_candidates(data: DrawingData, densities: dict[str, float] | None = None,
                          include_blocks: bool = False, default_thickness: float = 0,
                          thickness_mode: str = "drawing") -> list[CandidatePart]:
    """Propose Part List rows from a drawing. The user reviews them before they are added.
    Each flat pattern takes its code / name / thickness / quantity from its own labels first, then from the
    general notes ('อย่างละ 2 ชิ้น' for every part, '16 ชิ้น' for a drawing of one part), then from the title block."""
    tb = data.title_block
    drawing_no = tb.get("drawing_no") or Path(data.file_name).stem
    material = tb.get("material", "")
    title_qty = to_number(tb.get("qty", 0))
    candidates: list[CandidatePart] = []

    def qty_text(source: str, lab: dict) -> str:
        if source == QTY_FROM_PART:
            return lab.get("qty_text", "")
        if source == QTY_FROM_NOTE:
            return data.note_qty_text
        return f"QTY {tb['qty']}" if source == QTY_FROM_TITLE else ""

    if data.bom:
        for part in data.bom.to_parts():
            part.drawing_no = part.drawing_no or drawing_no
            if not part.material and material:
                part.material = material
            own = part.thickness or parse_thickness(part.spec, plain_number=False)
            cand = CandidatePart(part, "bom")
            cand.set_qty(part.qty, QTY_FROM_BOM)
            if own:  # plate rows only - bolts and bought parts have no thickness
                part.drawing_thickness = own
                value, source = resolve_thickness(own, 0, default_thickness, thickness_mode)
                cand.thickness_source = THK_FROM_BOM if source == THK_FROM_PART else source
                set_part_thickness(part, value, densities)
            candidates.append(cand)

    outers = [(i, p) for i, p in enumerate(data.profiles) if p.is_outer]
    if not data.bom and outers:
        single = len(outers) == 1
        for n, (i, prof) in enumerate(outers, start=1):
            w, h = prof.size
            lab = prof.info
            own = to_number(lab.get("thickness", 0))
            thickness, source = resolve_thickness(own, data.thickness, default_thickness, thickness_mode)
            if lab.get("material"):
                mat, mat_source, mat_text = lab["material"], MAT_FROM_PART, lab.get("material_text", "")
            elif data.note_material:
                mat, mat_source, mat_text = data.note_material, MAT_FROM_NOTE, data.note_material_text
            elif material:
                mat, mat_source, mat_text = material, MAT_FROM_TITLE, f"MATERIAL {material}"
            else:
                mat, mat_source, mat_text = "", MAT_MISSING, ""
            part = Part(
                part_no=lab.get("part_no") or ((tb.get("part_no") or tb.get("drawing_no", "")) if single else ""),
                drawing_no=drawing_no,
                name=lab.get("name") or (tb.get("name", "") if single else "") or lab.get("label_name")
                or _name_text(prof.label) or f"ชิ้นที่ {n}",
                material=mat,
                spec=plate_spec(thickness, w, h),
                thickness=thickness,
                process="ตัด/พับ",
                remark=f"พื้นที่สุทธิ {prof.net_area / 1e6:.4f} m² · ระยะตัด {prof.cut_length:,.0f} mm"
                       f" · รู {len(prof.holes)}",
            )
            part.drawing_thickness = own or data.thickness
            part.drawing_material = mat
            part.material_source = qty_source_text(mat_source, mat_text)
            if thickness:
                part.weight = plate_weight(prof.net_area, thickness, density_for(mat, densities))
            part.outline = profile_outline(data, prof)
            part.bend_lines = profile_bends(data, prof)
            if lab.get("tooling"):  # 'Sec.1 = P ("punch") - L400' / 'DV22 - L400' written under the part
                part.bend_setups = lab["tooling"]
                part.bend_tools = tooling_text(lab["tooling"])
            part.drawing_box = [round(v, 1) for v in prof.bbox]
            part.cad_fixes = cad_fix.fix_summary(part_fixes(data, i))
            cand = CandidatePart(part, "profile", profile_index=i, thickness_source=source, material_source=mat_source)
            qty, qty_source = resolve_qty(to_number(lab.get("qty", 0)),
                                          data.note_qty if (single or data.note_qty_each) else 0,
                                          title_qty if single else 0)
            cand.set_qty(qty, qty_source, qty_text(qty_source, lab))
            candidates.append(cand)
        read_sides(data, candidates, densities)
        order = {"L": 0, "R": 1}
        # by code (the left piece before the right one), uncoded parts last
        candidates.sort(key=lambda c: (not c.part.part_no, c.part.part_no, order.get(part_side(c.part), 2)))
    elif not data.bom and (tb.get("name") or tb.get("part_no")):
        thickness, source = resolve_thickness(0, data.thickness, default_thickness, thickness_mode)
        part = Part(part_no=tb.get("part_no", ""), drawing_no=drawing_no, name=tb.get("name", ""),
                    material=material, spec=f"t{_fmt(thickness)}" if thickness else "", thickness=thickness)
        part.drawing_thickness = data.thickness
        cand = CandidatePart(part, "title", thickness_source=source)
        qty, qty_source = resolve_qty(0, data.note_qty, title_qty)
        cand.set_qty(qty, qty_source, qty_text(qty_source, {}))
        candidates.append(cand)

    if include_blocks:
        for name, count in sorted(data.blocks.items()):
            cand = CandidatePart(Part(name=name, drawing_no=drawing_no, process="ซื้อสำเร็จ", unit="ตัว"),
                                 "block", selected=False)
            cand.set_qty(count, QTY_FROM_BLOCKS)
            candidates.append(cand)
    return candidates


def part_side(part: Part) -> str:
    """L / R the part's name or code says ('หูช้าง (ซ้าย)', RRS-A-027-L), '' = none."""
    from .sides import side_of

    return side_of(part.name, part.part_no)


def read_sides(data: DrawingData, candidates: list[CandidatePart], densities: dict[str, float] | None = None) -> None:
    """ซ้าย / ขวา of a part drawn twice next to each other on one row (laid out horizontally): the piece on the
    left is ซ้าย (L), the piece on the right is ขวา (R), and the name says it ('หูช้าง (ซ้าย)'). The two pieces
    are one part when they carry the same code, or when one has no code and is the outline of the other (as
    drawn or mirrored): it takes the code, name, thickness and material of its twin. A quantity written on one
    of the two only is for the pair when it is even (2 ชิ้น = ซ้าย 1 + ขวา 1), for each piece when it is odd.
    A side the name or code already says stays and its twin takes the other. Pieces drawn one above the other,
    or three in a row, do not tell the side."""
    from . import sides

    cands = [c for c in candidates if c.source == "profile" and c.profile_index is not None]
    profs = [data.profiles[c.profile_index] for c in cands]
    boxes = [p.bbox for p in profs]
    codes = [re.sub(r"\s+", "", c.part.part_no.upper()) for c in cands]

    def between(i: int, j: int) -> bool:  # another piece on the row between the two
        lo, hi = sorted((sides.centre(boxes[i])[0], sides.centre(boxes[j])[0]))
        return any(k not in (i, j) and lo < sides.centre(boxes[k])[0] < hi and sides.side_by_side(boxes[k], boxes[i])
                   for k in range(len(boxes)))

    near: list[set[int]] = [set() for _ in cands]
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            if not sides.side_by_side(boxes[i], boxes[j]):
                continue
            if codes[i] and codes[i] == codes[j]:
                same = True
            elif codes[i] and codes[j]:
                same = False  # two codes: two parts (the code matching may still pair them)
            else:  # a copy without a code: the outline of the piece next to it, as drawn or mirrored
                same = (_same_name(cands[i].part.name, cands[j].part.name) and _distinct(profs[i])
                        and _twin_shape(profs[i], profs[j]) and not between(i, j))
            if same:
                near[i].add(j)
                near[j].add(i)
    for i, js in enumerate(near):
        if len(js) != 1:
            continue
        j = next(iter(js))
        if j < i or near[j] != {i}:
            continue  # each pair once; a piece with two twins next to it (three in a row) tells nothing
        li, ri = sides.left_right(boxes[i], boxes[j])
        left, right = (cands[i], cands[j])[li], (cands[i], cands[j])[ri]
        _pair_up(left, right, densities)


def _same_name(a: str, b: str) -> bool:
    """Names of two pieces that may be one part: the same, or one is only the name given to a nameless one."""
    from .sides import with_side

    if not a or not b or _FALLBACK_NAME.fullmatch(a) or _FALLBACK_NAME.fullmatch(b):
        return True
    return with_side(a, "").replace(" ", "") == with_side(b, "").replace(" ", "")


def _distinct(prof: Profile) -> bool:
    """An outline that is not a plain rectangle: two copies of it are one part, not two plates of one size."""
    return bool(prof.holes) or len(set(prof.points)) > 4


def _twin_shape(a: Profile, b: Profile) -> bool:
    """b is the outline of a drawn again: as it is, mirrored or turned half a turn."""
    (wa, ha), (wb, hb) = a.size, b.size
    tol = max(1.0, 0.005 * max(wa, ha))
    if abs(wa - wb) > tol or abs(ha - hb) > tol or len(a.holes) != len(b.holes):
        return False
    if (abs(a.net_area - b.net_area) > 0.01 * max(a.net_area, 1.0)
            or abs(a.cut_length - b.cut_length) > 0.01 * max(a.cut_length, 1.0)):
        return False
    ax, ay, bx, by = a.bbox[0], a.bbox[1], b.bbox[0], b.bbox[1]
    loop = [(x - bx, y - by) for x, y in b.points]
    pts = [(x - ax, y - ay) for x, y in a.points]
    pts = pts[::max(1, len(pts) // 48)]
    for fx, fy in ((False, False), (True, False), (False, True), (True, True)):
        if all(cad_fix.dist_to_loop((wa - x if fx else x, ha - y if fy else y), loop) <= tol for x, y in pts):
            return True
    return False


def _pair_up(left: CandidatePart, right: CandidatePart, densities: dict[str, float] | None) -> None:
    """The left and the right piece of one part: what one of them lacks comes from the other, then the sides."""
    from . import sides

    told = [part_side(left.part), part_side(right.part)]  # what the names / codes say before they are filled
    for a, b in ((left, right), (right, left)):
        if not a.part.part_no and b.part.part_no and not sides.side_of("", b.part.part_no):
            a.part.part_no = b.part.part_no  # not a code of one side (…-L): the other side has another code
        if b.part.name and not _FALLBACK_NAME.fullmatch(b.part.name) and (
                not a.part.name or _FALLBACK_NAME.fullmatch(a.part.name)):
            a.part.name = sides.with_side(b.part.name, "")
        if a.thickness_source != THK_FROM_PART and b.thickness_source == THK_FROM_PART:
            set_part_thickness(a.part, b.part.thickness, densities)
            a.part.drawing_thickness = b.part.drawing_thickness
            a.thickness_source = THK_FROM_PART
        if a.material_source != MAT_FROM_PART and b.material_source == MAT_FROM_PART:
            set_part_material(a.part, b.part.material, densities)
            a.part.drawing_material, a.part.material_source = b.part.drawing_material, b.part.material_source
            a.material_source = MAT_FROM_PART
    for a, b in ((left, right), (right, left)):
        if a.qty_source == QTY_FROM_PART and b.qty_source == QTY_DEFAULT:
            total = a.part.qty
            each = total / 2 if total % 2 == 0 else total
            text = (f"{a.qty_text} = ซ้าย {each:g} + ขวา {each:g}" if each != total
                    else f"{a.qty_text} = ข้างละ {each:g}")
            for c in (a, b):
                c.set_qty(each, QTY_FROM_PAIR, text)
            break
    if all(told):
        return  # both say their side
    known = next((k for k in (0, 1) if told[k]), None)
    if known is None:
        wanted = [sides.L, sides.R]
    else:
        wanted = [told[known]] * 2
        wanted[1 - known] = sides.opposite(told[known])
    for k, c in enumerate((left, right)):
        if told[k]:
            continue
        side = wanted[k]
        c.part.name = sides.with_side(c.part.name, side)
        if known is None:
            c.side_source = SIDE_FROM_LAYOUT
            c.part.side_source = f"{SIDE_FROM_LAYOUT}: ชิ้นที่วางฝั่ง{('ซ้าย', 'ขวา')[k]} = {sides.LABELS[side]}"
        else:
            c.side_source = SIDE_FROM_PAIR
            c.part.side_source = (f"{SIDE_FROM_PAIR}: ชิ้นคู่เป็นข้าง{sides.WORDS[told[known]]} "
                                  f"= {sides.LABELS[side]}")


def plate_spec(thickness: float, w: float, h: float) -> str:
    return f"t{_fmt(thickness)} x {w:.0f} x {h:.0f}" if thickness else f"{w:.0f} x {h:.0f}"


_SPEC_THICK_RE = re.compile(r"^\s*(?:t|thk\.?)\s*=?\s*\d+(?:\.\d+)?\s*(?:mm)?\s*(?:[x×*]\s*)?", re.IGNORECASE)
_SPEC_SIZE_RE = re.compile(r"^\s*\d+(?:\.\d+)?\s*[x×*]\s*\d+(?:\.\d+)?\s*$")


def spec_with_thickness(spec: str, thickness: float) -> str:
    """'t3 x 500 x 200' -> 't4 x 500 x 200'; '500 x 200' -> 't4 x 500 x 200'; other specs ('50x50x2.3') stay."""
    spec = spec or ""
    match = _SPEC_THICK_RE.match(spec)
    if match:
        rest = spec[match.end():].strip()
        if not thickness:
            return rest
        return f"t{_fmt(thickness)} x {rest}" if rest else f"t{_fmt(thickness)}"
    if not thickness:
        return spec
    if not spec.strip():
        return f"t{_fmt(thickness)}"
    if _SPEC_SIZE_RE.match(spec):
        return f"t{_fmt(thickness)} x {spec.strip()}"
    return spec


def outline_net_area(outline: list) -> float:
    """mm2 of a stored flat pattern: outer loop minus its holes."""
    if not outline:
        return 0
    loops = [abs(_area([(float(x), float(y)) for x, y in loop])) for loop in outline]
    return max(loops[0] - sum(loops[1:]), 0)


def set_part_thickness(part: Part, thickness: float, densities: dict[str, float] | None = None) -> None:
    """Change a part's thickness and keep its size text and weight in step: a flat pattern is weighed again
    from its area, a part without one (from a BOM) has its weight scaled by the new / old thickness."""
    thickness = to_number(thickness)
    old = part.thickness
    part.thickness = thickness
    part.spec = spec_with_thickness(part.spec, thickness)
    area = outline_net_area(part.outline)
    if area:
        part.weight = plate_weight(area, thickness, density_for(part.material, densities)) if thickness else 0
    elif old and thickness and part.weight:
        part.weight = round(part.weight * thickness / old, 3)


def set_part_material(part: Part, material: str, densities: dict[str, float] | None = None,
                      manual: bool = True) -> bool:
    """Change a part's material (picked by hand, or back to the drawing's) and weigh it again with the new
    density. Returns False when nothing changed."""
    material = re.sub(r"\s+", " ", material or "").strip()
    if material == part.material:
        return False
    old_density = density_for(part.material, densities)
    part.material = material
    if part.drawing_material and material == part.drawing_material:
        part.material_source = f"{MAT_AS_DRAWN}: {material}"
    elif manual:
        part.material_source = MAT_MANUAL + (f" (ในแบบ {part.drawing_material})" if part.drawing_material else "")
    if outline_net_area(part.outline) and part.thickness:
        set_part_thickness(part, part.thickness, densities)
    elif part.weight and old_density:
        part.weight = round(part.weight * density_for(material, densities) / old_density, 3)
    return True


def reset_part_material(part: Part, densities: dict[str, float] | None = None) -> bool:
    """Back to the material the drawing gave ('M=Steel'); False when the drawing gave none."""
    if not part.drawing_material:
        return False
    return set_part_material(part, part.drawing_material, densities, manual=False)


def profile_outline(data: DrawingData, prof: Profile) -> list[list[tuple[float, float]]]:
    """Outer loop + holes moved to the origin of the bounding box (mm, 0.01 mm) - kept on the part for nesting
    and for the laser files (arcs are flattened to within 0.05 mm, circles are written back as circles)."""
    x0, y0, _x1, _y1 = prof.bbox
    loops = [prof.points] + [data.profiles[h].points for h in prof.holes]
    return [[(round(x - x0, 2), round(y - y0, 2)) for x, y in loop] for loop in loops]


def _fmt(value: float) -> str:
    return f"{value:g}"


def drawing_record(data: DrawingData, part_count: int, parts: list[Part] | None = None):
    from .models import DrawingRecord

    tb = data.title_block
    thicknesses = sorted({p.thickness for p in parts or [] if p.thickness})
    return DrawingRecord(
        file_name=data.file_name,
        path=data.source_path or data.path,
        drawing_no=tb.get("drawing_no", "") or Path(data.file_name).stem,
        title=tb.get("name", ""),
        revision=tb.get("revision", ""),
        material=tb.get("material", ""),
        thickness=", ".join(_fmt(t) for t in thicknesses) if thicknesses else
        (_fmt(data.thickness) if data.thickness else ""),
        part_count=part_count,
        pieces=round(sum(p.qty for p in parts or [])),
    )


# --------------------------------------------------------------------------
# Export: Part List as a table drawing ZWCAD can open / insert
# --------------------------------------------------------------------------
_DXF_COL_WIDTH = {"item_no": 12, "part_no": 35, "drawing_no": 35, "name": 60, "material": 28, "spec": 40,
                  "thickness": 18, "qty": 15, "unit": 15, "weight": 22, "stock_code": 30, "process": 28, "bend_tools": 70,
                  "status": 22, "remark": 60}


def export_dxf_table(partlist: PartList, path: str | Path, thai_headers: bool = True,
                     text_height: float = 3.5) -> Path:
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.styles.add("PARTLIST", font="tahoma.ttf")  # Tahoma renders Thai in ZWCAD on Windows/macOS
    for name, color in (("PARTLIST-GRID", 8), ("PARTLIST-TEXT", 7)):
        doc.layers.add(name, color=color)
    msp = doc.modelspace()
    row_h = text_height * 2.2
    widths = [_DXF_COL_WIDTH[k] for k in COLUMN_KEYS]
    total_w = sum(widths)
    attribs_grid = {"layer": "PARTLIST-GRID"}

    def put(text, x, y, align=TextEntityAlignment.MIDDLE_LEFT, height=text_height):
        if text in ("", None):
            return
        msp.add_text(str(text), height=height, dxfattribs={"layer": "PARTLIST-TEXT", "style": "PARTLIST"}
                     ).set_placement((x, y), align=align)

    info = partlist.info
    put(f"PART LIST  {info.drawing_no}  {info.vehicle_model}", 0, row_h * 2.2, height=text_height * 1.6)
    put(f"SO: {info.so_no}   ลูกค้า: {info.customer}   แบบงาน: {info.job_type}   Rev.{info.revision}"
        f"   จำนวนผลิต {info.build_qty} คัน", 0, row_h * 1.0)
    headers = [COLUMN_LABELS[k] if thai_headers else CAD_HEADERS[k] for k in COLUMN_KEYS]
    rows = [headers] + [[_dxf_value(p, k) for k in COLUMN_KEYS] for p in partlist.parts]
    n = len(rows)
    for r in range(n + 1):
        msp.add_line((0, -r * row_h), (total_w, -r * row_h), dxfattribs=attribs_grid)
    x = 0.0
    for w in widths + [0]:
        msp.add_line((x, 0), (x, -n * row_h), dxfattribs=attribs_grid)
        x += w
    for r, row in enumerate(rows):
        y = -(r + 0.5) * row_h
        x = 0.0
        for key, w, value in zip(COLUMN_KEYS, widths, row):
            centered = r == 0 or key in ("item_no", "thickness", "qty", "unit", "weight", "status")
            if centered:
                put(value, x + w / 2, y, TextEntityAlignment.MIDDLE_CENTER)
            else:
                put(value, x + 1.5, y)
            x += w
    path = Path(path)
    doc.saveas(path)
    return path


def _dxf_value(part: Part, key: str) -> str:
    value = part.get(key)
    if key in ("weight", "thickness"):
        return f"{value:g}" if value else ""
    if key == "qty":
        return f"{value:g}"
    return str(value)
