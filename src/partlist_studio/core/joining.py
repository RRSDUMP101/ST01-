"""A PC that starts to use the data of the main PC (คอมหลายเครื่อง): what it must remember, and what becomes of its old data.

    <data>/link.json               how the main PC is found and known: its addresses, its CA, the token of this PC
    <data>/shared/<lib_id>/        the copy of the main PC's data, in the ordinary format (AppState.data_dir)
    <data>/backups/before-join-…/  a copy of the old data of this PC, checked file by file

The old files themselves stay where they are and are never written while the PC is joined: when it stops sharing it
shows its old data again. Documents, balances and jobs of two PCs are never put together - nobody could say afterwards
which number is right. What the main PC does not have yet (flat patterns, models, pairs of codes, shelf places) can be
brought over, and the rest can be saved as an Excel list to look at.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as Space

from .catalog import Catalog
from .company_files import PICTURES, ModelBOM, folder_name
from .digits import load_json
from .laser import FlatLibrary
from .shelf import picture_name
from .stock import _key
from .xref import CodeXref

LINK_FILE = "link.json"
DATA_FILES = ("library.json", "mobile/mobile.json", "users.json")
PICTURE_FOLDERS = ("images", "mobile/photos", "mobile/count_samples")
SPARE = 300_000_000  # bytes that stay free on the disk
BRING = {"flats": "รูปคลี่ชิ้นงาน", "models": "แบบกระบะ", "xref": "คู่รหัส", "places": "ตำแหน่งเก็บของ"}


# --------------------------------------------------------------------------
# link.json
# --------------------------------------------------------------------------
@dataclass
class LinkInfo:
    """The main PC as this one knows it."""

    lib_id: str = ""
    host: str = ""  # its name
    addresses: list[str] = field(default_factory=list)  # the one that worked last comes first
    port: int = 8443
    ca: str = ""  # PEM: only a server with a certificate of this CA is the main PC
    token: str = ""  # who this PC is
    name: str = ""  # its name on the main PC
    signin: bool = False  # the main PC has users: people sign in with their name and PIN
    users: list[dict] = field(default_factory=list)  # their names (never a PIN or its hash), to show them at once
    bring: list[str] = field(default_factory=list)  # chosen when joining, not brought over yet (BRING)
    http_port: int = 8080  # its page that helps a phone to install the app
    device: str = ""  # which PC this one is on the list of the main PC

    @classmethod
    def load(cls, base: str | Path) -> LinkInfo | None:
        try:
            data = load_json((Path(base) / LINK_FILE).read_text(encoding="utf-8"))
            info = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
            info.port, info.http_port = int(info.port), int(info.http_port)
        except (OSError, ValueError, TypeError, AttributeError):
            return None
        return info if info.lib_id and info.ca and info.token and info.addresses else None

    def save(self, base: str | Path) -> None:
        """Readable by this user only: with the token somebody else could be this PC."""
        path = Path(base) / LINK_FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(self), ensure_ascii=False, indent=1))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    @staticmethod
    def forget(base: str | Path) -> None:
        (Path(base) / LINK_FILE).unlink(missing_ok=True)


# --------------------------------------------------------------------------
# The old data of this PC
# --------------------------------------------------------------------------
def file_sha1(path: str | Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha1").hexdigest()


def _old_files(base: Path) -> list[Path]:
    out = [base / name for name in DATA_FILES if (base / name).is_file()]
    for name in PICTURE_FOLDERS:
        if (base / name).is_dir():
            out += sorted(p for p in (base / name).rglob("*") if p.is_file())
    return out


def keep_old(base: str | Path, now: datetime | None = None) -> Path | None:
    """Copy the old data to backups/before-join-<time>/ and read every copy back; None: there was no data. OSError when
    a copy is not the same or the disk is too full - then the PC must not be joined."""
    base = Path(base)
    files = _old_files(base)
    if not files:
        return None
    size = sum(p.stat().st_size for p in files)
    if shutil.disk_usage(base).free < size + SPARE:
        raise OSError(f"ที่ว่างในดิสก์ไม่พอสำหรับสำเนาข้อมูลเดิม ({size / 1e6:.0f} MB)")
    stamp = f"{now or datetime.now():%Y%m%d-%H%M%S}"
    target, n = base / "backups" / f"before-join-{stamp}", 1
    while target.exists():
        n += 1
        target = base / "backups" / f"before-join-{stamp}-{n}"
    sums = {}
    for path in files:
        name = path.relative_to(base)
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target / name)
        sums[name.as_posix()] = file_sha1(path)
        if file_sha1(target / name) != sums[name.as_posix()]:
            raise OSError(f"สำเนาของ {name.as_posix()} ไม่ตรงกับไฟล์เดิม")
    (target / "sha1.json").write_text(json.dumps(sums, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def counts_of(state) -> dict[str, int]:
    """How much data a program has (the same is asked of the main PC)."""
    return {"docs": len(state.ledger.docs), "jobs": len(state.jobs), "items": len(state.stock.items)}


def counts_in(old: dict) -> dict[str, int]:
    """The same of a library.json."""
    sources = old.get("stock_sources") or {}
    codes = {_key(i.get("code", "")) or "#" + _key(i.get("name", "")) for name in old.get("active_sources") or []
             for i in (sources.get(name) or {}).get("items") or []}
    return {"docs": len((old.get("ledger") or {}).get("docs") or []), "jobs": len(old.get("jobs") or []), "items": len(codes)}


def old_library(base: str | Path) -> dict:
    """library.json this PC had before it was joined ({} = none)."""
    try:
        data = load_json((Path(base) / "library.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------
# What the main PC does not have yet
# --------------------------------------------------------------------------
def missing(old: dict, state) -> dict[str, list]:
    """What of the old data `state` (that of the main PC) lacks, by the names of BRING. Something it has under the same
    name is left as it is there."""
    flats = FlatLibrary.from_dict(old.get("flats") or {}).flats
    pairs = {frozenset((_key(e.code_a), _key(e.code_b))) for e in state.xref.entries}
    models = {m.name for m in state.models}
    places = Catalog.from_dict(old.get("catalog")).locations
    out: dict[str, list] = {"flats": [(k, f) for k, f in flats.items() if k not in state.flats.flats],
                            "models": [], "xref": [],
                            "places": [(k, v) for k, v in places.items() if v and not state.catalog.locations.get(k)]}
    for raw in old.get("models") or []:
        model = ModelBOM.from_dict(raw)
        if model.name not in models:
            models.add(model.name)
            out["models"].append(model)
    for e in CodeXref.from_dict(old.get("xref") or {}).entries:
        pair = frozenset((_key(e.code_a), _key(e.code_b)))
        if e.code_a and e.code_b and pair not in pairs:
            pairs.add(pair)
            out["xref"].append(e)
    return out


def bring(old: dict, state, kinds: list[str], base: str | Path) -> dict[str, int]:
    """Put what is missing into `state` (the caller saves: all or nothing). How many of each."""
    found = missing(old, state)
    done = {}
    for kind in kinds:
        rows = found.get(kind) or []
        if kind == "flats":
            state.flats.flats.update(rows)
        elif kind == "places":
            state.catalog.locations.update(rows)
        elif kind == "xref":
            state.xref.entries.extend(rows)
        elif kind == "models":
            for model in rows:
                for row in model.rows:
                    row.image = shared_picture(row.image, Path(base), state.data_dir())
            state.models.extend(rows)
        done[kind] = len(rows)
    return done


def shared_picture(image: str, base: Path, data: Path) -> str:
    """A picture of the old data, or one a Part List names from somewhere else, in the picture folder of the shared data
    (another picture there with the same name is kept). '' when there is no such picture here: the main PC and the phones
    could not show it either."""
    source = Path(image)
    if not image or source.suffix.lower() not in PICTURES or not source.is_file():
        return ""
    name = next((source.relative_to(root) for root in (data, base) if source.is_relative_to(root)), None)
    folders = name.parts[1:-1] if name is not None and name.parts[0] == "images" else ("Part List",)
    if not picture_name("/".join(("images", *map(folder_name, folders), source.name))):
        folders, source_name = ("Part List",), file_sha1(source) + source.suffix.lower()
    else:
        source_name = source.name
    first = data.joinpath("images", *map(folder_name, folders), source_name)
    target, n = first, 1
    while target.exists() and file_sha1(target) != file_sha1(source):
        n += 1
        target = first.with_name(f"{first.stem}-{n}{first.suffix}")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    return str(target)


def old_list(old: dict, path: str | Path) -> None:
    """An Excel file with the documents, jobs and balances this PC had: they are not put together with those of the main
    PC, a person looks what must be made there. No prices."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    book = Workbook()
    ledger = old.get("ledger") or {}
    docs = [["เลขที่", "ประเภท", "วันที่", "สถานะ", "งาน", "เลขที่ Express", "รหัส", "ชื่อ", "จำนวน", "หน่วย", "หมายเหตุ"]]
    for d in ledger.get("docs") or []:
        head = [d.get(k, "") for k in ("doc_no", "doc_type", "date", "status", "job", "express_no")]
        for ln in d.get("lines") or [{}]:
            docs.append(head + [ln.get("code", ""), ln.get("name", ""), ln.get("qty", ""), ln.get("unit", ""),
                                d.get("remark", "")])
    jobs = [["งาน", "ลูกค้า", "สถานะ", "กำหนดส่ง", "รหัส", "ชื่อ", "ต้องใช้", "เบิกแล้ว", "รับแล้ว"]]
    for j in old.get("jobs") or []:
        head = [j.get(k, "") for k in ("job_no", "customer", "status", "due")]
        for p in j.get("parts") or [{}]:
            jobs.append(head + [p.get(k, "") for k in ("code", "name", "required", "issued", "received")])
    items = [["แหล่ง", "รหัส", "ชื่อ", "คงเหลือ", "หน่วย", "ตำแหน่ง"]]
    for name, source in (old.get("stock_sources") or {}).items():
        items += [[name, i.get("code", ""), i.get("name", ""), i.get("on_hand", ""), i.get("unit", ""),
                   i.get("location", "") or i.get("shelf", "")] for i in source.get("items") or []]
    for n, (title, rows) in enumerate((("เอกสาร", docs), ("งานผลิต", jobs), ("ยอดสต็อก", items))):
        sheet = book.active if n == 0 else book.create_sheet()
        sheet.title = title
        for row in rows:
            sheet.append([v if isinstance(v, (int, float)) else str(v if v is not None else "") for v in row])
        for row in sheet.iter_rows():
            for c in row:
                if c.data_type == "f":
                    c.data_type = "s"  # a text that starts with "=" is a text, never a formula
        for c in sheet[1]:
            c.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for i in range(1, len(rows[0]) + 1):
            sheet.column_dimensions[get_column_letter(i)].width = 30 if rows[0][i - 1] in ("ชื่อ", "หมายเหตุ") else 16
    book.save(path)


def holdings(records: dict[str, str]):
    """The records of the main PC, as far as `missing` looks at them: before this PC is joined."""
    from .shelf import split_key

    ids: dict[str, list[tuple[str, str]]] = {}
    for key, text in records.items():
        box, rid = split_key(key)
        if box in ("flat", "model", "xref", "slot"):
            ids.setdefault(box, []).append((rid, text))

    def pairs():
        for _rid, text in ids.get("xref", ()):
            e = json.loads(text)
            yield Space(code_a=str(e.get("code_a") or ""), code_b=str(e.get("code_b") or ""))

    return Space(flats=Space(flats=dict(ids.get("flat", ()))),
                 models=[Space(name=str(json.loads(t).get("name") or "")) for _r, t in ids.get("model", ())],
                 xref=Space(entries=list(pairs())),
                 catalog=Space(locations={r: json.loads(t).get("v") for r, t in ids.get("slot", ())}))
