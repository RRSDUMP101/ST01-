"""ชื่อที่ช่างเรียก: what the workshop calls a part, beside the name the drawing office gave it.

A technician does not ask for a 'โบลต์ M14': he asks for a 'น็อตเบอร์ 22' - the number on the spanner that fits it (22 mm
across the flats, DIN 931/933), never the thread. Those names follow from the size and a table anybody can change; every
other name is typed once, kept in the dictionary of the workshop, and stands beside that part in every model from then on.
Not every technician says the same: a part may have several names ('หูช้าง / ปีกนก', the usual one first), any of them can
be changed at any time, and the names it had before are kept to go back to.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from .assembly3d import AssemblyModel, Part3D, fastener_spec

# thread → the spanner. DIN 931 / 933 / 934, as hexagon bolts are sold in Thailand; ISO 4017 has 16, 18, 21 for M10, M12, M14
WRENCH = {"M4": "7", "M5": "8", "M6": "10", "M8": "13", "M10": "17", "M12": "19", "M14": "22", "M16": "24", "M18": "27", "M20": "30", "M22": "32", "M24": "36"}
# the hexagon key ('แอล') of a cap screw with its head sunk in (ISO 4762) and of a flat head (ISO 10642)
KEY_CAP = {"M4": "3", "M5": "4", "M6": "5", "M8": "6", "M10": "8", "M12": "10", "M14": "12", "M16": "14", "M20": "17", "M24": "19"}
KEY_FLAT = {"M4": "2.5", "M5": "3", "M6": "4", "M8": "5", "M10": "6", "M12": "8", "M14": "10", "M16": "10", "M20": "12"}
INCH = {"3.2": "1/8", "4": "5/32", "4.0": "5/32", "4.8": "3/16", "6.4": "1/4"}  # blind rivets are asked for in inches
TABLES = {"ประแจ (หัวหกเหลี่ยม)": WRENCH, "แอล – หัวจม": KEY_CAP, "แอล – หัวเตเปอร์": KEY_FLAT}
DEFAULTS = {name: dict(table) for name, table in TABLES.items()}
FLAT, CAP = re.compile(r"(?i)เตเปอร์|หัวเรียบ|countersunk|flat head"), re.compile(r"(?i)หัวจม|socket|cap screw")
CARRIAGE = re.compile(r"(?i)cup head|square neck|carriage|คอเหลี่ยม")


PAST = 8  # so many earlier names are kept for each part
BOLT = re.compile(r"(โบลต์|สกรูหัวเตเปอร์|รีเวต|สลัก) [MØ][\d.]+×\d+")  # a fastening point, as `key_of` writes it


def _kind(part: Part3D) -> tuple[str, str, str]:
    """What sort of fastener: ('hex' · 'flat' · 'cap' · 'carriage' · 'nut' · 'washer' · 'rivet' · 'pin' · '', thread or
    diameter, length)."""
    if part.fix:
        kind = {"โบลต์": "hex", "สกรูหัวเตเปอร์": "flat", "รีเวต": "rivet", "สลัก": "pin"}.get(part.fix["kind"], "")
        return kind, str(part.fix["size"]), str(part.fix["length"])
    spec = fastener_spec(part.name)
    thread = spec.get("thread", "")
    if not thread:
        return "", "", ""
    kind = "nut" if spec["kind"] == "น็อต" else "washer" if spec["kind"] == "แหวนรอง" else "flat" if FLAT.search(part.name) else "cap" if CAP.search(part.name) \
        else "carriage" if CARRIAGE.search(part.name) else "hex"
    return kind, thread, spec.get("length", "")


def tool_of(part: Part3D) -> str:
    """'เบอร์ 22' or 'แอล 5': what turns it; '' when nothing does."""
    kind, size, _long = _kind(part)
    if kind in ("hex", "nut", "carriage"):
        return f"เบอร์ {WRENCH[size]}" if WRENCH.get(size) else ""
    table = KEY_FLAT if kind == "flat" else KEY_CAP if kind == "cap" else {}
    return f"แอล {table[size]}" if table.get(size) else ""


def spoken(part: Part3D) -> str:
    """The name that follows from the size of a nut, bolt or screw: 'น็อตเบอร์ 22 (เกลียว 14) ยาว 45 มม.'; '' for all else."""
    kind, size, length = _kind(part)
    tool, thread = tool_of(part), size.lstrip("MØ")
    long = f" ยาว {length} มม." if length else ""
    if kind == "rivet":
        return f"ลูกรีเวต {thread} มม." + (f" ({INCH[thread]} นิ้ว)" if thread in INCH else "")
    if kind == "washer":
        return f"แหวนอีแปะ เกลียว {thread}"
    if not tool:
        return ""
    if kind == "nut":
        return f"ตัวเมีย{tool} (เกลียว {thread})"
    word = {"hex": "น็อต", "carriage": "น็อตหัวกลมคอเหลี่ยม ", "flat": "น็อตหัวเตเปอร์ ", "cap": "น็อตหัวจม "}[kind]
    return f"{word}{tool} (เกลียว {thread}){long}"


def call_of(part: Part3D) -> str:
    """What the workshop calls this part: what was typed for it, else what follows from its size; '' = not known."""
    return part.call or spoken(part)


def tidy(text: str) -> str:
    """What was typed, as it is kept: several names are parted by ' / ', none twice: 'หูช้าง, ปีกนก' → 'หูช้าง / ปีกนก'.
    A slash or comma inside a size stays: '3/16 นิ้ว', '1,200'."""
    names: list[str] = []
    for name in re.split(r"\s*[|;\n]\s*|\s+/\s*|\s*/\s+|(?<!\d)/|/(?!\d)|,(?!\d)", text):
        name = " ".join(name.split())
        if name and name.lower() not in (n.lower() for n in names):
            names.append(name)
    return " / ".join(names)


def key_of(part: Part3D) -> str:
    """Under what a name is kept: a bolt by its size, any other part by its name without side and copy number."""
    from .fixings import plain_name

    if part.fix:
        return f"{part.fix['kind']} {part.fix['size']}×{part.fix['length']}"
    return re.sub(r"\s+", " ", plain_name(part.name)).strip().lower()


def tools(parts: list[Part3D]) -> list[str]:
    """The spanners and keys these parts ask for, small ones first: ['เบอร์ 13', 'เบอร์ 22', 'แอล 3']."""
    found = {t for t in (tool_of(p) for p in parts) if t}
    return sorted(found, key=lambda t: (t.startswith("แอล"), float(t.split()[-1])))


def tools_text(parts: list[Part3D]) -> str:
    """'ประแจเบอร์ 13, 22 · แอลเบอร์ 3'."""
    found = tools(parts)
    ring, key = ([t.split()[-1] for t in found if t.startswith(w)] for w in ("เบอร์", "แอล"))
    return " · ".join(x for x in (f"ประแจเบอร์ {', '.join(ring)}" if ring else "", f"แอลเบอร์ {', '.join(key)}" if key else "") if x)


class ShopNames:
    """The dictionary of the workshop, in a file of its own: one for all models and all jobs."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.names: dict[str, str] = {}
        self.past: dict[str, list[dict]] = {}  # the names a part had before: [{'name', 'at', 'by'}], the last one first
        self.by = ""  # who types now
        for name, table in TABLES.items():
            table.clear()
            table.update(DEFAULTS[name])
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        self.names = {str(k): str(v) for k, v in (data.get("names") or {}).items() if v}
        self.past = {str(k): [x for x in v if isinstance(x, dict)][:PAST] for k, v in (data.get("past") or {}).items() if isinstance(v, list)}
        for name, changed in (data.get("tables") or {}).items():
            if name in TABLES and isinstance(changed, dict):
                TABLES[name].update({str(k): str(v) for k, v in changed.items()})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        changed = {name: {k: v for k, v in table.items() if DEFAULTS[name].get(k) != v} for name, table in TABLES.items()}
        text = json.dumps({"names": dict(sorted(self.names.items())), "tables": {n: c for n, c in changed.items() if c}, "past": self.past}, ensure_ascii=False, indent=1)
        fresh = self.path.with_suffix(".tmp")
        fresh.write_text(text, encoding="utf-8")
        os.replace(fresh, self.path)

    def apply(self, model: AssemblyModel | None) -> int:
        """Put the names on the parts of a model. A name that came with the model's file stays where the dictionary never had
        one; a name that was taken away here goes from every model."""
        count = 0
        for p in model.parts if model else []:
            key = key_of(p)
            name = self.names.get(key, "" if key in self.past else None)
            if name is not None and p.call != name:
                p.call = name
                count += 1
        return count

    def learn(self, model: AssemblyModel, part: Part3D, name: str) -> int:
        """A person typed a name (or took it away): it holds for every part like this one, here and in every model to come.
        Returns how many parts of this model have it."""
        name, key = tidy(name), key_of(part)
        if name == tidy(spoken(part)):
            name = ""  # the same as without the dictionary: nothing to keep
        self.put(key, name, before=part.call)
        same = [p for p in model.parts if key_of(p) == key]
        for p in same:
            p.call = name
        self.save()
        return len(same)

    def put(self, key: str, name: str, before: str = "") -> bool:
        """The name of one kind of part ('' = back to the one of its size). The name it had is kept in its past."""
        name, old = tidy(name), self.names.get(key, before)
        if name == old:
            return False
        if old:
            told = [x for x in self.past.get(key, []) if x.get("name") != old]
            self.past[key] = [{"name": old, "at": datetime.now().strftime("%d/%m/%Y %H:%M"), "by": self.by}, *told][:PAST]
        if name:
            self.names[key] = name
        else:
            self.names.pop(key, None)
        return True

    def before(self, key: str) -> list[str]:
        """The names this part had, the last one first, without the one it has now."""
        return [x["name"] for x in self.past.get(key, []) if x.get("name") and x["name"] != self.names.get(key)]

    # ---- as a workbook: the workshop fills it in
    def rows(self, model: AssemblyModel | None) -> list[dict]:
        """Every kind of part of the model, and every name that is kept: {'key', 'name', 'call', 'auto', 'count', 'group'}."""
        out: dict[str, dict] = {}
        for p in model.parts if model else []:
            if p.step <= 0:
                continue
            key = key_of(p)
            row = out.setdefault(key, {"key": key, "name": key if p.fix else _shown(p), "call": self.names.get(key, p.call), "auto": spoken(p), "count": 0, "group": p.group})
            row["count"] += 1
        for key in (*self.names, *self.past):
            name = self.names.get(key, "")
            out.setdefault(key, {"key": key, "name": key, "call": name, "auto": "", "count": 0, "group": ""})
        return sorted(out.values(), key=lambda row: (not row["count"], not row["auto"]))  # nuts and bolts first, then as in the model

    def to_xlsx(self, model: AssemblyModel | None, path: str | Path) -> int:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

        book = Workbook()
        sheet = book.active
        sheet.title = "ชื่อที่ช่างเรียก"
        thin = Side(style="thin", color="C9CED6")
        box = Border(left=thin, right=thin, top=thin, bottom=thin)
        sheet["A1"] = "ชื่อที่ช่างเรียก – กรอกช่องสีเหลือง แล้วนำเข้ากลับในโปรแกรม (ห้ามแก้คอลัมน์ A) · หลายชื่อคั่นด้วย /"
        sheet["A1"].font = Font(name="Tahoma", size=13, bold=True, color="1F3A5F")
        for c, (text, width) in enumerate((("ชื่อในแบบ", 46), ("กลุ่ม", 24), ("จำนวนในโมเดล", 14), ("ชื่อจากเบอร์ประแจ (อัตโนมัติ)", 44), ("ชิ้นส่วนที่ช่างเรียก", 40)), 1):
            cell = sheet.cell(3, c, text)
            cell.font, cell.fill, cell.border = Font(name="Tahoma", size=10, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F"), box
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            sheet.column_dimensions[cell.column_letter].width = width
        rows = self.rows(model)
        for r, row in enumerate(rows, 4):
            for c, value in enumerate((row["name"], row["group"], row["count"] or None, row["auto"], row["call"]), 1):
                cell = sheet.cell(r, c, value)
                cell.font, cell.border = Font(name="Tahoma", size=10), box
                cell.alignment = Alignment(vertical="center", wrap_text=True)
            sheet.cell(r, 5).fill = PatternFill("solid", fgColor="FFF6CC")
        sheet.freeze_panes = "A4"
        sizes = book.create_sheet("เบอร์ประแจ")
        for c, text in enumerate(("เกลียว", *TABLES), 1):
            cell = sizes.cell(1, c, text)
            cell.font, cell.fill, cell.border = Font(name="Tahoma", size=10, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F"), box
            sizes.column_dimensions[cell.column_letter].width = 22
        threads = sorted({t for table in TABLES.values() for t in table}, key=lambda t: float(t.lstrip("M")))
        for r, thread in enumerate(threads, 2):
            sizes.cell(r, 1, thread).border = box
            for c, table in enumerate(TABLES.values(), 2):
                cell = sizes.cell(r, c, table.get(thread, ""))
                cell.fill, cell.border = PatternFill("solid", fgColor="FFF6CC"), box
        book.save(str(path))
        return len(rows)

    def from_xlsx(self, path: str | Path) -> int:
        """Take the names (and the table of spanners) back from the workbook. An empty cell takes a name away. Returns how many
        names were changed."""
        from openpyxl import load_workbook

        book = load_workbook(str(path), data_only=True)
        sheet = book["ชื่อที่ช่างเรียก"] if "ชื่อที่ช่างเรียก" in book.sheetnames else book.worksheets[0]
        head = next((r for r in range(1, min(sheet.max_row, 12) + 1) if any("ช่างเรียก" in str(c.value or "") and "กรอก" not in str(c.value) for c in sheet[r])), None)
        if head is None:
            raise ValueError("ไม่พบคอลัมน์ “ชิ้นส่วนที่ช่างเรียก” ในไฟล์นี้")
        at = next(c.column for c in sheet[head] if "ช่างเรียก" in str(c.value or ""))
        changed = 0
        for r in range(head + 1, sheet.max_row + 1):
            key, name = (" ".join(str(sheet.cell(r, c).value or "").split()) for c in (1, at))
            if not key:
                continue
            changed += self.put(key if BOLT.fullmatch(key) else key.lower(), name)
        if "เบอร์ประแจ" in book.sheetnames:
            sizes = book["เบอร์ประแจ"]
            for c, table in enumerate(TABLES.values(), 2):
                for r in range(2, sizes.max_row + 1):
                    thread, number = str(sizes.cell(r, 1).value or "").strip().upper(), str(sizes.cell(r, c).value or "").strip()
                    if re.fullmatch(r"M\d+", thread) and re.fullmatch(r"\d+(\.\d+)?", number):
                        table[thread] = number.removesuffix(".0")
        self.save()
        return changed


def _shown(part: Part3D) -> str:
    from .fixings import plain_name

    return plain_name(part.name)
