"""The data that several PCs share, as a shelf of small records (ui/state.py uses it, core/pc_api.py sends them).

Every stock item, document, movement, job, part … is one record with a key; `diff` finds what was changed in the
program since the last time, field by field, and `apply` puts the records of another PC in place - in the very
objects that are open on the screen, so a window that shows a part goes on showing it.

A change carries what the field was before. The main PC takes a set of changes only when every one of those old
values is still true (`check`) and the person may do it (`refused`): two people who change different things both keep
their work, and of two people who change the same field at the same moment the second one is told, instead of one
silently winning. What only one PC may know (the tokens of the phones, the token of the online link) never leaves it.

A key is   <box> SEP <id>          box = kind, or kind SEP owner for what is inside a source or a job:
    item·<source>·<uid>   source·<name>   stock·active_sources   doc·<no>   move·<uid>   no·<prefix>   job·<no>
    part·<job>·<uid>   log·<job>·<uid>   model·<name>   xref·<a|b>   raw·<uid>   flat·<key>   cut·<no>   cutno·<prefix>
    group·<key>   slot·<key>   count·<key>   plan·<field>   req·<no>   reqno·<prefix>   set·<name>
    inbox·<id>   device·<id>   rack·<code>   photo·<key>      (these four are in mobile.json)
A change is one of
    {"k": key, "new": record}          {"k": key, "del": record_hash of the old one}
    {"k": key, "f": [[field, sub key or None, was, now], …]}
A record is sent and kept as text (JSON); its last field "#" is where it stands in its list.
"""

from __future__ import annotations

import hashlib
import json
import math
import pickle
import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import MISSING, asdict, dataclass, fields, is_dataclass
from itertools import count
from pathlib import Path, PurePath

from .access import Perm
from .company_files import PICTURES, ModelBOM, ModelRow
from .cycle_count import LastCount
from .laser import CutProgram, FlatLibrary, FlatPattern
from .movements import ST_DRAFT, DocLine, Movement, StockDoc
from .production import Job, JobPart, LogEntry, RawUse
from .purchasing import Request, RequestLine
from .stock import StockItem, StockList
from .xref import XrefEntry

SEP = "\x1f"  # between the parts of a key: never in a name
PLACE = "#"  # the pseudo field of a record: where it stands in its list
DATA = "@data/"  # the start of the path of a picture that is in the data folder: another folder on every PC

_PLACE_MARK = ',"#":'
_IMAGE = re.compile(r'"image":"@data/([^"]*)"')
_START = secrets.token_hex(5)
_NEXT = count(1)
_encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode
_SIMPLE = (str, float, int, bool, type(None))


def new_uid() -> str:
    return f"{_START}.{next(_NEXT):x}"


def key_of(*parts: str) -> str:
    """key_of("doc", "PD6912-0001"), key_of("part", job_no, uid) …"""
    return SEP.join(parts)


def kind_of(key: str) -> str:
    return key.split(SEP, 1)[0]


def split_key(key: str) -> tuple[str, str]:
    """(box, id)."""
    box, _s, rid = key.rpartition(SEP)
    return box, rid


# --------------------------------------------------------------------------
# "Not saved", said to the person
# --------------------------------------------------------------------------
_KINDS = {
    "source": "แหล่งสต็อก",
    "stock": "แหล่งสต็อกที่ใช้",
    "job": "งาน",
    "model": "แบบ",
    "xref": "คู่รหัส",
    "raw": "วัตถุดิบต่อชิ้น",
    "flat": "รูปคลี่",
    "cut": "โปรแกรมตัด",
    "group": "กลุ่มของ",
    "slot": "ตำแหน่งเก็บของ",
    "count": "การนับ",
    "plan": "รายการนับ",
    "req": "ใบขอซื้อ",
    "set": "ค่าตั้ง",
    "device": "มือถือ",
    "rack": "ผังสโตร์",
    "photo": "รูปของ",
    "inbox": "รายการจากมือถือ",
    "no": "เลขที่เอกสาร",
    "cutno": "เลขที่โปรแกรมตัด",
    "reqno": "เลขที่ใบขอซื้อ",
    "log": "บันทึกงานผลิต",
    "move": "การเคลื่อนไหว",
}
_FIELDS = {
    "code": "รหัส",
    "spec": "ขนาด/ความหนา",
    "category": "หมวด",
    "account_group": "กลุ่มบัญชี",
    "unit_cost": "ราคาต่อหน่วย",
    "code_truncated": "รหัสไม่ครบ",
    "extra": "ข้อมูลอื่น",
    "on_hand": "ยอดคงเหลือ",
    "min_qty": "Min",
    "max_qty": "Max",
    "location": "ตำแหน่งเก็บ",
    "shelf": "ชั้น",
    "name": "ชื่อ",
    "remark": "หมายเหตุ",
    "lines": "รายการ",
    "status": "สถานะ",
    "due": "กำหนดส่ง",
    "date": "วันที่",
    "job": "งาน",
    "customer": "ลูกค้า",
    "sets": "จำนวนคัน",
    "required": "จำนวนที่ต้องใช้",
    "done": "ขั้น",
    "scrapped": "เสีย",
    "route": "ขั้นตอน",
    "rows": "รายการ",
    "cut_sheets": "แผ่นที่ตัดแล้ว",
    "department": "แผนก",
    "express_no": "เลขที่ Express",
    "unit": "หน่วย",
    "material": "วัสดุ",
    "qty": "จำนวน",
    "po_no": "เลขที่ PO",
    "docs": "เอกสาร",
    # documents, requests
    "doc_type": "ชนิดเอกสาร",
    "doc_no": "เลขที่เอกสาร",
    "vendor": "ผู้จำหน่าย",
    "vendor_code": "รหัสผู้จำหน่าย",
    "ref": "อ้างอิง PO",
    "posted_at": "เวลาที่บันทึก",
    "posted_by": "ผู้บันทึก",
    "created_by": "ผู้ทำ",
    "cancelled_at": "เวลาที่ยกเลิก",
    "cancelled_by": "ผู้ยกเลิก",
    "cancel_reason": "เหตุผลที่ยกเลิก",
    "express_no_at": "เวลาที่ใส่เลขที่ Express",
    "express_no_by": "ผู้ใส่เลขที่ Express",
    "keyed_at": "เวลาที่คีย์เข้า Express",
    "keyed_by": "ผู้คีย์เข้า Express",
    "key_partial": "คีย์เข้า Express ไม่ครบ",
    "void_in_express": "ยกเลิกใน Express",
    "po_seen": "ยอด PO ที่เห็น",
    "origin": "ที่มา",
    "marked": "ยอดที่นับในใบงาน",
    "no": "เลขที่",
    "po_at": "วันที่ใส่เลขที่ PO",
    "closed": "ปิดแล้ว",
    "closed_at": "เวลาที่ปิด",
    "closed_by": "ผู้ปิด",
    "reason": "เหตุผล",
    # jobs, parts, models, codes
    "job_no": "งาน / SO",
    "model": "แบบ",
    "title": "ชื่อแบบ",
    "vehicle": "รถ",
    "variant": "แบบย่อย",
    "body": "ตัวกระบะ",
    "brand": "ยี่ห้อรถ",
    "created": "วันที่ทำ",
    "parts": "ชิ้นส่วน",
    "log": "บันทึกงานผลิต",
    "item_no": "ลำดับ",
    "qty_per_set": "จำนวนต่อคัน",
    "from_stock": "ใช้จากสต็อก",
    "issued": "เบิกแล้ว",
    "received": "รับเข้าแล้ว",
    "image": "รูป",
    "drawing_code": "รหัสในแบบ",
    "drawing_no": "เลขที่แบบ",
    "thickness": "หนา (มม.)",
    "when": "เวลา",
    "step": "ขั้น",
    "note": "หมายเหตุ",
    "by": "ผู้ทำ",
    "source": "ที่มา",
    "code_a": "รหัส Express / แบบ",
    "code_b": "รหัสนับสต็อก",
    "method": "วิธีจับคู่",
    "confirmed": "ยืนยันแล้ว",
    "part_code": "รหัสชิ้นส่วน",
    "raw_code": "รหัสวัตถุดิบ",
    "raw_name": "วัตถุดิบ",
    # laser
    "outline": "รูปคลี่",
    "revision": "Rev.",
    "saved": "วันที่บันทึก",
    "bend_lines": "เส้นพับ",
    "fixes": "จุดที่แก้ให้",
    "family": "วัสดุ",
    "sheet_w": "ความกว้างแผ่น",
    "sheet_h": "ความยาวแผ่น",
    "sheet_code": "รหัสแผ่น",
    "sheet_name": "แผ่น",
    "repeat": "จำนวนแผ่น",
    "items": "ชิ้นในแผ่น",
    "placements": "การวางชิ้น",
    "cut_length": "ระยะตัด",
    "pierces": "จำนวนเจาะ",
    "minutes": "เวลาตัด",
    "utilization": "ใช้เหล็ก %",
    "cut_at": "วันที่ตัด",
    "operator": "ผู้ตัด",
    "remnant": "เศษที่เหลือ",
    "pd_doc": "ใบเบิกแผ่น",
    "files": "ไฟล์",
    # phones, racks
    "role": "บทบาท",
    "pc_role": "บทบาทของคอม",
    "station": "สถานีงาน",
    "revoked": "หยุดใช้",
    "can_confirm": "ยืนยันบนมือถือได้",
    "device": "เครื่อง",
    "kind": "ชนิด",
    "text": "ข้อความ",
    "aisle": "ทางเดิน",
    "side": "ฝั่ง",
    "order": "ลำดับจากทางเข้า",
    "levels": "จำนวนชั้น",
    "slots": "ช่องต่อชั้น",
    "bottom_first": "ชั้น 1 อยู่ล่าง",
    "left_to_right": "เลขช่อง ซ้าย→ขวา",
    PLACE: "ลำดับ",
}


# the value itself is not said: a cost (who may not see costs reads this too), the path of a picture, texts of the program
_NOT_SAID = frozenset({"unit_cost", "extra", "image", "origin"})


@dataclass
class Clash:
    key: str
    field: str = ""  # what of it ('done.พับ' = one step)
    yours: object = None
    now: object = None
    why: str = "moved"  # moved / gone / exists / not_allowed / busy_editing / already
    by: str = ""  # who changed it
    when: str = ""
    what: str = ""  # in words: 'T-001 · ยอดคงเหลือ'

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> Clash:
        return _known(cls)(data)

    @property
    def text(self) -> str:
        what = self.what or SEP.join(self.key.split(SEP)[1:]).replace(SEP, " ") or self.key
        by = f" โดย {self.by}" if self.by else ""
        at = f" เมื่อ {self.when[11:16]}" if len(self.when) >= 16 else ""
        if self.why == "gone":
            return f"{what} ไม่มีแล้ว – ถูกลบ{by}{at}"
        if self.why == "exists":
            return f"{what} มีอยู่แล้ว{by}{at}"
        if self.why == "not_allowed":
            return f"ไม่มีสิทธิ์แก้ {what} จากเครื่องนี้"
        if self.why == "busy_editing":
            return "เครื่องหลักกำลังเปิดหน้าต่างแก้ไขอยู่ – ลองอีกครั้ง"
        if self.why == "already":
            return f"{what} บันทึกแล้ว{by} – ไม่ได้ตัดยอดซ้ำ"
        quiet = self.field.partition(".")[0] in _NOT_SAID
        if quiet or not _short(self.now) and not _short(self.yours):
            return f"{what} เพิ่งถูกแก้{by}{at} – ตรวจแล้วทำอีกครั้ง"
        yours = f" (ที่คุณใส่: {_short(self.yours)})" if _short(self.yours) else ""
        return f"{what} ถูกแก้เป็น {_short(self.now) or 'ว่าง'}{by}{at}{yours}"


def _short(value) -> str:
    if value is None or isinstance(value, (list, dict)):
        return ""
    if isinstance(value, bool):
        return "ใช่" if value else "ไม่ใช่"
    if isinstance(value, float):
        return f"{value:g}"
    text = str(value)
    return text if len(text) <= 40 else text[:39] + "…"


class NotSaved(Exception):
    """A change was not saved and the program shows again what is saved; .text is for the person, .clashes say why."""

    def __init__(self, text: str = "", clashes: Iterable[Clash] = ()):
        self.clashes = list(clashes)
        if not text:
            text = "\n".join(c.text for c in self.clashes[:6]) or "ยังไม่ได้บันทึก"
            if len(self.clashes) > 6:
                text += f"\n… และอีก {len(self.clashes) - 6} รายการ"
            if any(c.why in ("moved", "gone", "exists") for c in self.clashes):
                text += "\nตอนนี้หน้าจอแสดงค่าล่าสุดแล้ว ตรวจแล้วทำอีกครั้ง"
        super().__init__(text)
        self.text = text

    def to_json(self) -> dict:
        return {"text": self.text, "clash": [c.to_json() for c in self.clashes]}

    @staticmethod
    def from_json(data: dict) -> NotSaved:
        """The same error on the other PC (AlreadyDone when the document was saved by somebody before)."""
        clashes = [Clash.from_json(c) for c in data.get("clash") or []]
        kind = AlreadyDone if any(c.why == "already" for c in clashes) else NotSaved
        return kind(str(data.get("text") or ""), clashes)


class AlreadyDone(NotSaved):
    """The document was saved (or cancelled) before: nothing was done a second time."""

    @staticmethod
    def of(doc: StockDoc) -> AlreadyDone:
        gone = doc.status != "บันทึกแล้ว"
        by, when = (doc.cancelled_by, doc.cancelled_at) if gone else (doc.posted_by, doc.posted_at)
        text = f"{doc.doc_no} ยกเลิกแล้ว{f' โดย {by}' if by else ''}" if gone else ""
        return AlreadyDone(text, [Clash(key_of("doc", doc.doc_no), why="already", by=by, when=when, what=doc.doc_no)])


# --------------------------------------------------------------------------
# Values and texts
# --------------------------------------------------------------------------
def plain(value):
    """The value as JSON gives it back."""
    if type(value) in _SIMPLE:
        return value
    if is_dataclass(value):
        return {k: plain(v) for k, v in vars(value).items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    return value


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_copy(v) for v in value)
    return value


def _hash(data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=16).digest()


def record_hash(text: str) -> str:
    """Of the content, whatever the order of the fields."""
    return hashlib.blake2b(json.dumps(json.loads(text), sort_keys=True).encode(), digest_size=12).hexdigest()


def to_text(record: dict | str) -> str:
    """A record as text, its place at the very end (it can be cut off without reading the rest)."""
    if isinstance(record, str):
        record = json.loads(record)
    body = _encode({k: v for k, v in record.items() if k != PLACE})
    return _with_place(body, float(record.get(PLACE) or 0))


def _with_place(body: str, place: float) -> str:
    return f"{body[:-1]}{_PLACE_MARK}{place!r}}}" if body != "{}" else f'{{"#":{place!r}}}'


def cut_place(text: str) -> tuple[str, float]:
    """(the record without its place, the place)."""
    at = text.rfind(_PLACE_MARK)  # a quote inside a value has a backslash before it: this is never inside a text
    if at < 0:
        record = json.loads(text)
        place = float(record.pop(PLACE, 0) or 0)
        return _encode(record), place
    return text[:at] + "}", float(text[at + len(_PLACE_MARK) : -1])


def _portable(path: str, root: str) -> str:
    """The path of a picture below the data folder as '@data/images/…'; every other path as it is."""
    if not path or not root or path.startswith(DATA):
        return path
    try:
        out = DATA + PurePath(path).relative_to(root).as_posix()
    except ValueError:
        return path
    return out if local_path(out, root) == path else path  # only what comes back exactly as it was


def local_path(path: str, root) -> str:
    """'@data/images/…' as a path of this PC (one that leads out of the folder stays as it is: it opens nothing)."""
    if not isinstance(path, str) or not path.startswith(DATA):
        return path
    parts = path[len(DATA) :].split("/")
    if any(x in ("", ".", "..") or ":" in x or "\\" in x for x in parts):
        return path
    return str(Path(root, *parts))


class Box:
    """One list or table of the program: read() gives [(id, value)], write(rows) puts them back."""

    def __init__(
        self,
        name: str,
        read,
        write,
        make=None,
        skip=(),
        section: str = "",
        file: str = "library",
        images=None,
        light: bool = False,
    ):
        self.name, self.read, self.write, self.make, self.skip = name, read, write, make, skip
        self.section, self.file = section, file
        self.images = images  # (record, change of a path): the records that have paths of pictures in them
        self.light = light  # small and many: looked at value by value, which is faster than a fingerprint
        self.root = ""

    def dump(self, value) -> dict:
        if self.make is None:
            return {"v": plain(value)}
        data = {k: v if type(v) in _SIMPLE else plain(v) for k, v in vars(value).items() if k not in self.skip}
        if self.images is not None:
            self.images(data, lambda p: _portable(p, self.root))
        return data

    def sign(self, value):
        """How a record looks now; unchanged() says later whether it still does."""
        if self.light:
            return tuple([v if type(v) in _SIMPLE else _copy(v) for v in vars(value).values()])
        if self.make is None:
            return _hash(pickle.dumps(value))
        data = vars(value)
        if self.skip:
            data = {k: v for k, v in data.items() if k not in self.skip}
        return _hash(pickle.dumps(data))

    def unchanged(self, value, sign) -> bool:
        if sign is None:
            return False
        return tuple(vars(value).values()) == sign if self.light else self.sign(value) == sign

    def build(self, record: dict):
        if self.make is None:
            return record.get("v")
        data = json.loads(_encode({k: v for k, v in record.items() if k != PLACE}))  # its own lists, nobody else's
        if self.images is not None:
            self.images(data, lambda p: local_path(p, self.root))
        return self.make(data)


def _own_image(record: dict, change) -> None:
    if record.get("image"):
        record["image"] = change(record["image"])


def _row_images(record: dict, change) -> None:
    for row in record.get("rows") or []:
        if isinstance(row, dict) and row.get("image"):
            row["image"] = change(row["image"])


def _known(cls):
    names = {f.name for f in fields(cls)}
    return lambda d: cls(**{k: v for k, v in d.items() if k in names})


def _flat(d: dict) -> FlatPattern:
    return next(iter(FlatLibrary.from_dict({"flats": [d]}).flats.values()))


def _job(d: dict) -> Job:
    return Job.from_dict({**d, "parts": [], "log": []})


MOBILE_KINDS = frozenset({"inbox", "device", "rack", "photo"})  # the records that are in mobile.json


# --------------------------------------------------------------------------
# The shelf
# --------------------------------------------------------------------------
class Shelf:
    def __init__(self, state):
        self.state = state
        self.truth: dict[str, str] = {}  # key -> the record as it was last agreed on (written / received), as text
        self.place: dict[str, float] = {}
        # typed here but not saved while another PC changed the same field: its value before. Saving it then clashes
        self.stale: dict[str, dict[tuple, object]] = {}
        # deleted by another PC, still in the lists here because a window or a cell is open (drop_held takes them out)
        self.held: dict[str, str] = {}
        self._sign: dict[str, object] = {}
        self._fresh: dict[str, tuple[object, str]] = {}  # of the last diff: how the changed records look in memory now

    # ---- where the records live in the program ----------------------------------------------------------------------
    def boxes(self) -> list[Box]:
        s = self.state

        def by_uid(items):
            seen = set()
            for x in items:
                if not x.uid or x.uid in seen:  # a new one, or a copy of another one
                    x.uid = new_uid()
                seen.add(x.uid)
            return [(x.uid, x) for x in items]

        def named(items, name):
            out, seen = [], {}
            for x in items:
                k = str(name(x))
                n = seen[k] = seen.get(k, 0) + 1
                out.append((k if n == 1 else f"{k}~{n}", x))
            return out

        def of_list(name, holder, attr, ids, make, section, skip=(), file="library", images=None):
            return Box(
                name,
                lambda: ids(getattr(holder, attr)),
                lambda rows: setattr(holder, attr, [v for _k, v in rows]),
                make,
                skip,
                section,
                file,
                images,
                ids is by_uid,
            )

        def of_dict(name, table, section, make=None, file="library"):
            def write(rows):
                table.clear()
                table.update(rows)

            return Box(name, lambda: list(table.items()), write, make, (), section, file)

        def of_field(name, holder, attrs, section, file="library"):
            def write(rows):
                for k, v in rows:
                    if k in attrs:
                        setattr(holder, k, v)

            return Box(name, lambda: [(a, getattr(holder, a)) for a in attrs], write, None, (), section, file)

        out = [
            of_dict(
                "source",
                s.stock_sources,
                "stock",
                lambda d: StockList(source=d.get("source", ""), has_quantities=d.get("has_quantities", True)),
            )
        ]
        out[0].skip = ("items",)
        for name, source in s.stock_sources.items():
            out.append(of_list(f"item{SEP}{name}", source, "items", by_uid, _known(StockItem), "stock"))
        out.append(of_field("stock", s, ("active_sources",), "stock"))
        led = s.ledger
        out += [
            of_list("doc", led, "docs", lambda x: named(x, lambda d: d.doc_no), StockDoc.from_dict, "ledger"),
            of_list("move", led, "movements", by_uid, _known(Movement), "ledger"),
            of_dict("no", led.counters, "ledger"),
            of_list("job", s, "jobs", lambda x: named(x, lambda j: j.job_no), _job, "jobs", ("parts", "log")),
        ]
        for job_id, job in named(s.jobs, lambda j: j.job_no):
            out.append(of_list(f"part{SEP}{job_id}", job, "parts", by_uid, _known(JobPart), "jobs", images=_own_image))
            out.append(of_list(f"log{SEP}{job_id}", job, "log", by_uid, _known(LogEntry), "jobs"))
        cat, counts = s.catalog, s.counts
        out += [
            of_list("model", s, "models", lambda x: named(x, lambda m: m.name), ModelBOM.from_dict, "models", images=_row_images),
            of_list("xref", s.xref, "entries", lambda x: named(x, lambda e: f"{e.code_a}|{e.code_b}"), _known(XrefEntry), "xref"),
            of_list("raw", s, "raw_uses", by_uid, _known(RawUse), "raw"),
            of_dict("flat", s.flats.flats, "laser", _flat),
            of_list("cut", s.cut_queue, "programs", lambda x: named(x, lambda p: p.no), CutProgram.from_dict, "laser"),
            of_dict("cutno", s.cut_queue.counters, "laser"),
            of_dict("group", cat.groups, "catalog"),
            of_dict("slot", cat.locations, "catalog"),
            of_dict("count", counts.last, "catalog", _known(LastCount)),
            of_field("plan", counts, ("day", "keys", "why", "per_day"), "catalog"),
            of_list("req", s.requests, "requests", lambda x: named(x, lambda r: r.no), Request.from_dict, "orders"),
            of_dict("reqno", s.requests.counters, "orders"),
        ]
        mobile = s.mobile_data
        if mobile is not None:
            from .mobile import Device, Submission
            from .store_map import Rack

            out += [
                of_list(
                    "inbox", mobile, "inbox", lambda x: named(x, lambda i: i.id), Submission.from_dict, "mobile", (), "mobile"
                ),
                of_list(
                    "device",
                    mobile,
                    "devices",
                    lambda x: named(x, lambda d: d.id),
                    _known(Device),
                    "mobile",
                    SECRET_DEVICE,
                    "mobile",
                ),
                of_list(
                    "rack",
                    mobile.store_map,
                    "racks",
                    lambda x: named(x, lambda r: r.code),
                    Rack.from_dict,
                    "mobile",
                    (),
                    "mobile",
                ),
                of_dict("photo", mobile.photos, "mobile", file="mobile"),
            ]
        shared = s.settings.shared_values()
        out.append(
            Box(
                "set",
                lambda: list(shared.items()),
                lambda rows: s.settings.take_shared(dict(rows)),
                None,
                (),
                "settings",
                "settings",
            )
        )
        root = str(s.data_dir())
        for box in out:
            box.root = root
        return out

    # ---- what changed here ----------------------------------------------------------------------------------------------
    def _order(self, box: Box, rows: list) -> list[tuple[str, object, float]]:
        """The rows with their places: rising numbers; a row put between two others gets a number between theirs."""
        head = box.name + SEP
        keys = [head + k for k, _v in rows]
        have = [self.place.get(k) for k in keys]
        last = None
        again = False
        for k, p in zip(keys, have):
            if p is None:
                continue
            if last is not None and (p, k) <= last:
                again = True
                break
            last = (p, k)
        if not again and None in have:
            i, before = 0, 0.0
            while i < len(have):
                if have[i] is not None:
                    before = have[i]
                    i += 1
                    continue
                j = i
                while j < len(have) and have[j] is None:
                    j += 1
                step = 1.0 if j == len(have) else (have[j] - before) / (j - i + 1)
                if step < 1e-6:
                    again = True
                    break
                for n in range(i, j):
                    before = have[n] = before + step if j < len(have) else float(int(before) + 1)
                i = j
        if again:
            have = [float(n) for n in range(1, len(keys) + 1)]
        return [(k, v, p) for k, (_id, v), p in zip(keys, rows, have)]

    def _text(self, box: Box, value, place: float) -> str:
        return _with_place(_encode(box.dump(value)), place)

    def learn(self, files: Iterable[str] | None = None) -> None:
        """Everything as it is now is agreed on (the main PC when it starts to share, a joined PC with its copy).
        `files`: only what is in those files ('mobile')."""
        if files is None:
            for table in (self.truth, self.place, self._sign, self.stale, self.held, self._fresh):
                table.clear()
        for box in self.boxes():
            if files is not None and box.file not in files:
                continue
            for key in [k for k in self.truth if split_key(k)[0] == box.name] if files is not None else ():
                self._forget(key)
            for key, value, place in self._order(box, box.read()):
                self.place[key] = place
                self.truth[key] = self._text(box, value, place)
                self._sign[key] = box.sign(value)

    def records(self):
        """(key, record as text, section) of everything in the program now."""
        for box in self.boxes():
            for key, value, place in self._order(box, box.read()):
                yield key, self._text(box, value, place), box.section

    def diff(self, kinds: Iterable[str] | None = None) -> list[dict]:
        """The changes since the last agreement (`kinds`: only of these)."""
        kinds = set(kinds) if kinds is not None else None
        out, seen = [], set()
        phones = self.state.mobile_data is not None  # without the phones' service their records are not here: not deleted
        self._fresh = {} if kinds is None else self._fresh
        for box in self.boxes():
            if kinds is not None and kind_of(box.name) not in kinds:
                continue
            for key, value, place in self._order(box, box.read()):
                seen.add(key)
                known = self._sign.get(key)
                if place == self.place.get(key) and box.unchanged(value, known):
                    continue
                old, sign = self.truth.get(key), box.sign(value)
                if old is None:
                    old = self.held.get(key)
                    if old is not None:  # deleted by another PC
                        if known == sign:
                            continue  # and nothing typed in it here
                        place = cut_place(old)[1]
                text = self._text(box, value, place)
                if old is None:
                    out.append({"k": key, "new": json.loads(text)})
                    self._fresh[key] = (sign, text)
                    continue
                changed = fields_changed(json.loads(old), json.loads(text))
                if changed:
                    before = self.stale.get(key)
                    if before:
                        changed = [[f, sub, _before(before, f, sub, was), now] for f, sub, was, now in changed]
                    out.append({"k": key, "f": changed})
                    self._fresh[key] = (sign, text)
                else:
                    self._sign[key] = sign
                    self.stale.pop(key, None)
        out += [
            {"k": k, "del": record_hash(text)}
            for k, text in self.truth.items()
            if k not in seen and (kinds is None or kind_of(k) in kinds)
            and (phones or kind_of(k) not in MOBILE_KINDS)
        ]
        return out

    def mine(self, changes: list[dict]) -> dict[str, str | None]:
        """The changed records as they are in this program (right after diff): key -> text, None = gone."""
        return {c["k"]: None if "del" in c else self._fresh[c["k"]][1] for c in changes}

    def after(self, changes: list[dict]) -> dict[str, str | None]:
        """The records as the changes of another PC leave them; nothing is changed yet."""
        out: dict[str, str | None] = {}
        for c in changes:
            if "new" in c:
                out[c["k"]] = to_text(c["new"])
            elif "del" in c:
                out[c["k"]] = None
            else:
                record = json.loads(self.truth[c["k"]])
                for field, sub, _was, now in c["f"]:
                    _put(record, field, sub, now)
                out[c["k"]] = to_text(record)
        return out

    def accept(self, records: dict[str, str | None]) -> None:
        """What this program has now is agreed on: after `mine(changes)` was saved."""
        for key, text in records.items():
            if text is None:
                self._forget(key)
                continue
            self._keep(key, text)
            fresh = self._fresh.pop(key, None)
            if fresh is not None and fresh[1] == text:
                self._sign[key] = fresh[0]
                self.stale.pop(key, None)
            else:
                self._sign.pop(key, None)  # looked at again by the next diff

    def _forget(self, key: str) -> None:
        for table in (self.truth, self.place, self._sign, self.stale, self.held, self._fresh):
            table.pop(key, None)

    def _keep(self, key: str, text: str) -> None:
        self.truth[key] = text
        self.place[key] = cut_place(text)[1]

    def share_pictures(self, changes: list[dict], change: Callable[[str], str]) -> bool:
        """A joined PC, before it sends: change(path) for the pictures the main PC would refuse (a Part List of another PC names
        them where they are there). True when there was one: `diff` again."""
        wrong = {c["k"] for c in changes if _wrong_pictures(kind_of(c["k"]), c, {}, self.truth)}
        for box in self.boxes() if wrong else ():
            for key, value, _place in self._order(box, box.read()) if box.images is not None else ():
                for x in getattr(value, "rows", [value]) if key in wrong else ():
                    if not picture_for_all(_portable(x.image, box.root), self.truth):
                        x.image = change(x.image)
        return bool(wrong)

    # ---- what changed on another PC -------------------------------------------------------------------------------------
    def apply(self, records: dict[str, str | None], whole: bool = False, hold: bool = False) -> set[str]:
        """Put the records in place and agree on them; never saves. Only the fields that changed are touched, and what
        was typed here and is not saved yet stays (`stale`). `whole`: the program is made exactly like the records,
        also where something was changed here. `hold`: what is deleted stays in the lists for now (drop_held).
        Returns the sections of the program that changed."""
        sections: set[str] = set()
        todo: dict[str, dict[str, str | None]] = {}
        for key, text in records.items():
            if text is not None and not isinstance(text, str):
                text = to_text(text)
            todo.setdefault(split_key(key)[0], {})[key] = text
        first = [n for n in ("source", "job") if n in todo]  # the lists before what is in them
        boxes = {b.name: b for b in self.boxes()}
        clean = []
        for name in first + [n for n in todo if n not in first]:
            box = boxes.get(name)
            if box is None:  # its source or its job is gone too, or there are no phones here
                for key, text in todo[name].items():
                    self._forget(key) if text is None else self._keep(key, text)
                continue
            if self._apply_box(box, todo[name], whole, hold):
                sections.add(box.section)
            if name in ("source", "job"):  # their lists came or went with them
                boxes = {b.name: b for b in self.boxes()}
        if "stock" in sections:
            clean = (
                [
                    (b, k, v)
                    for b in boxes.values()
                    if b.name.startswith("item" + SEP)
                    for k, v in ((b.name + SEP + rid, v) for rid, v in b.read())
                    if b.unchanged(v, self._sign.get(k))
                ]
                if self.state.role == "joined"
                else []
            )
            self.state._merge_stock()
            for box, key, value in clean:  # what the list filled in by itself is not a change of this person
                self._sign[key] = box.sign(value)
        return sections

    def _apply_box(self, box: Box, records: dict[str, str | None], whole: bool, hold: bool) -> bool:
        have = dict(box.read())
        moved = touched = False
        for key, text in records.items():
            rid = split_key(key)[1]
            old = self.truth.get(key)
            if text is None:
                sign = self._sign.get(key)
                self._forget(key)
                if rid in have:
                    touched = True
                    if hold and old is not None:
                        self.held[key] = old
                        if sign is not None:
                            self._sign[key] = sign
                    else:
                        del have[rid]
                        moved = True
                continue
            self.held.pop(key, None)
            body, place = cut_place(text)
            if self.place.get(key) != place:
                moved = True
            fresh = self._fresh.get(key)
            self._keep(key, text)
            if rid not in have:
                have[rid] = value = box.build(json.loads(body))
                self._sign[key] = box.sign(value)
                self.stale.pop(key, None)
                moved = True
                continue
            if fresh is not None and fresh[1] == text and not whole and box.sign(have[rid]) == fresh[0]:
                self._sign[key] = fresh[0]  # what this PC sent itself
                self.stale.pop(key, None)
                continue
            if old is not None and not whole and cut_place(old)[0] == body:
                continue  # only its place in the list
            touched |= self._merge(box, key, have, rid, json.loads(body), old, whole)
        if moved:
            head = box.name + SEP
            box.write(sorted(have.items(), key=lambda kv: (self.place.get(head + kv[0], float("inf")), head + kv[0])))
        return moved or touched

    def _merge(self, box: Box, key: str, have: dict, rid: str, record: dict, old: str | None, whole: bool) -> bool:
        """One record that is here already gets the new values."""
        value = have[rid]
        mine = json.loads(_encode(box.dump(value)))
        typed = False
        if whole or old is None:
            names = {f for f, *_rest in fields_changed(mine, record)} | {f for f in mine if f not in record}
            target = record
            self.stale.pop(key, None)
        else:
            before = json.loads(cut_place(old)[0])
            local = fields_changed(before, mine)
            names, target = set(), mine
            for f, sub, _was, now in fields_changed(before, record):
                own = [x for x in local if x[0] == f and (x[1] == sub or x[1] is None or sub is None)]
                if own and not same(_get(mine, f, sub), now):  # typed here and not saved: it stays, and will clash
                    for x in own:
                        self.stale.setdefault(key, {}).setdefault((x[0], x[1]), x[2])
                    continue
                _put(target, f, sub, now)
                names.add(f)
            typed = bool(fields_changed(target, record))
        if names:
            if box.make is None:
                have[rid] = value = box.build(target)
                box.write(list(have.items()))
            else:
                fresh = box.build(target)
                for n in names:
                    if hasattr(fresh, n):
                        setattr(value, n, getattr(fresh, n))
        if typed:
            self._sign.pop(key, None)
        else:
            self._sign[key] = box.sign(value)
            self.stale.pop(key, None)
        return bool(names)

    def replace(self, records: dict[str, str]) -> set[str]:
        """The whole set of the main PC (a snapshot): what is not in it is gone; what is typed here and not saved stays."""
        todo: dict[str, str | None] = {k: t for k, t in records.items() if self.truth.get(k) != t}
        todo.update({k: None for k in self.truth if k not in records})
        return self.apply(todo) if todo else set()

    def drop_held(self) -> set[str]:
        """Nothing is being edited any more: take out what other PCs deleted meanwhile."""
        held, self.held = self.held, {}
        return self.apply({k: None for k in held}) if held else set()

    def take_back(self, changes: list[dict]) -> set[str]:
        """Undo changes that were not saved: the program shows again what is agreed on."""
        return self.apply({c["k"]: self.truth.get(c["k"]) for c in changes}, whole=True) if changes else set()

    # ---- the main PC looks at the changes of another one ----------------------------------------------------------------
    def check(self, changes: list[dict]) -> list[Clash]:
        """The old values that are not true any more. Nothing is taken when there is one."""
        return check(self.truth, changes)

    def what(self, key: str, field: str = "") -> str:
        """A record (and its field) in words, for the person."""
        text = self.truth.get(key)
        return describe(key, field, json.loads(text) if text else {})


def _before(stale: dict, field: str, sub, was):
    """The value a field had when it was typed over here."""
    for (f, s), v in stale.items():
        if f == field and (s == sub or s is None or sub is None):
            return v
    return was


def _get(record: dict, field: str, sub):
    value = record.get(field)
    return value if sub is None else value.get(sub) if isinstance(value, dict) else None


def _put(record: dict, field: str, sub, now) -> None:
    if sub is None:
        record[field] = now
        return
    table = record.get(field)
    if not isinstance(table, dict):
        table = record[field] = {}
    if now is None:
        table.pop(sub, None)
    else:
        table[sub] = now


def check(truth: dict[str, str], changes: list[dict]) -> list[Clash]:
    out, gone = [], set()
    for c in changes:
        key, text = c["k"], truth.get(c["k"])
        if "new" in c:
            if text is not None:
                out.append(Clash(key, why="exists"))
        elif text is None:
            out.append(Clash(key, why="gone"))
        elif "del" in c:
            gone.add(key)
            if record_hash(text) != c["del"]:
                out.append(Clash(key))
        else:
            record = json.loads(text)
            for field, sub, was, now in c["f"]:
                mine = record.get(field)
                if sub is not None:
                    mine = mine.get(sub) if isinstance(mine, dict) else mine
                if not same(mine, was):
                    out.append(Clash(key, field if sub is None else f"{field}.{sub}", now, mine))
    # a source or a job goes only with everything that is in it now
    inside = [
        f"{child}{SEP}{split_key(k)[1]}"
        for k in gone
        for child in {"source": ("item",), "job": ("part", "log")}.get(kind_of(k), ())
    ]
    if inside:
        left = {split_key(k)[0] for k in truth if k not in gone} & set(inside)
        out += [Clash(key_of("source" if n.startswith("item") else "job", n.split(SEP, 1)[1])) for n in sorted(left)]
    return out


def same(a, b) -> bool:
    """7 and 7.0 are the same number, a list and a tuple the same list; True is not 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


def fields_changed(old: dict, new: dict) -> list[list]:
    """[[field, sub key or None, was, now]]: a table inside a record (pieces done per step) is compared key by key."""
    out = []
    for f, b in new.items():
        a = old.get(f)
        if same(a, b):
            continue
        if f != "v" and isinstance(a, dict) and isinstance(b, dict) and None not in a.values() and None not in b.values():
            out += [[f, k, a.get(k), b.get(k)] for k in sorted(a.keys() | b.keys()) if not same(a.get(k), b.get(k))]
        else:
            out.append([f, None, a, b])
    return out


def describe(key: str, field: str, record: dict) -> str:
    kind, *rest = key.split(SEP)
    name = rest[-1] if rest else ""
    if kind == "item":
        name = record.get("code") or record.get("name") or "สินค้า"
    elif kind == "part":
        name = " ".join(x for x in (rest[0], record.get("code") or record.get("name")) if x)
    elif kind in ("raw", "move", "log"):
        name = record.get("part_code") or record.get("code") or ""
    elif kind in ("count", "flat"):
        name = record.get("code") or name
    elif kind in ("no", "cutno", "reqno", "plan", "stock", "set"):
        name = ""
    head = " ".join(x for x in (_KINDS.get(kind, ""), name) if x)
    f, _dot, sub = field.partition(".")
    label = "" if f in ("", "v") else (_FIELDS.get(f, f) + sub if sub else _FIELDS.get(f, f))
    return " · ".join(x for x in (head, label) if x)


# --------------------------------------------------------------------------
# What another PC may change
# --------------------------------------------------------------------------
SECRET_DEVICE = ("token_hash", "last_seen", "last_ip", "agent")
_ID_FIELD = {
    "item": "uid",
    "part": "uid",
    "log": "uid",
    "raw": "uid",
    "doc": "doc_no",
    "job": "job_no",
    "model": "name",
    "cut": "no",
    "req": "no",
}
_CLASSES = {
    "item": StockItem,
    "doc": StockDoc,
    "job": Job,
    "part": JobPart,
    "log": LogEntry,
    "model": ModelBOM,
    "xref": XrefEntry,
    "raw": RawUse,
    "flat": FlatPattern,
    "cut": CutProgram,
    "req": Request,
}
# of a document: only the main PC writes these (commands doc.post, doc.cancel, doc.express_no, bot.mark)
MAIN_ONLY_DOC = frozenset(
    {
        "status",
        "posted_at",
        "posted_by",
        "cancelled_by",
        "cancelled_at",
        "cancel_reason",
        "express_no",
        "express_no_by",
        "express_no_at",
        "keyed_at",
        "keyed_by",
        "key_partial",
        "void_in_express",
        "po_seen",
        "origin",
        "marked",
    }
)
_STOCK_PARAMS = {"min_qty", "max_qty", "location", "shelf", "remark"}
_CUT_WORK = {"cut_sheets", "status", "cut_at", "operator", "remnant", "pd_doc"}
P = Perm
_RIGHTS: dict[str, tuple[Perm, ...]] = {
    "item": (P.STOCK_SOURCES,),
    "source": (P.STOCK_SOURCES,),
    "stock": (P.STOCK_SOURCES,),
    "doc": (P.DOC_DRAFT,),
    "job": (P.PLAN,),
    "part": (P.PLAN,),
    "log": (P.PLAN, P.PRODUCTION_RECORD),
    "model": (P.PLAN, P.MASTER_CODES),
    "xref": (P.MASTER_CODES, P.PLAN),
    "raw": (P.MASTER_CODES, P.PLAN),
    "flat": (P.PLAN,),
    "cut": (P.PLAN,),
    "group": (P.PLAN, P.DOC_DRAFT),
    "slot": (P.PLAN, P.DOC_DRAFT),
    "req": (P.DOC_DRAFT,),
    "set": (P.SETTINGS_ADMIN, P.PLAN),
}
_WHO = {"doc": "created_by", "req": "created_by", "log": "by"}  # the main PC knows who it was


def _perms_for(kind: str, change: dict) -> tuple[Perm, ...]:
    """Any one of these is enough for the change; () = never from another PC."""
    out = _RIGHTS.get(kind, ())
    if "del" in change:
        return (P.DOC_DELETE_DRAFT,) if kind == "doc" else (P.PLAN,) if kind == "log" else out
    if "new" in change:
        return out
    names = {f for f, *_rest in change["f"]} - {PLACE}
    if kind == "item" and names <= _STOCK_PARAMS:
        return (*out, P.STOCK_PARAMS)
    if kind == "job" and names <= {"status", "docs"}:
        return (*out, P.PRODUCTION_RECORD, P.DOC_DRAFT)
    if kind == "part" and names <= {"done", "scrapped"} or kind == "cut" and names <= _CUT_WORK:
        return (*out, P.PRODUCTION_RECORD)
    if kind == "log":
        return ()  # what is written in the log of a job stays as it is
    return out


def _wrong_shape(change) -> bool:
    if not isinstance(change, dict) or not isinstance(change.get("k"), str) or SEP not in change["k"]:
        return True
    if len([1 for x in ("new", "del", "f") if x in change]) != 1:
        return True
    if "new" in change:
        return not isinstance(change["new"], dict)
    if "del" in change:
        return not isinstance(change["del"], str)
    return not isinstance(change["f"], list) or not all(
        isinstance(x, (list, tuple)) and len(x) == 4 and isinstance(x[0], str) and (x[1] is None or isinstance(x[1], str))
        for x in change["f"]
    )


def refused(changes: list, truth: dict[str, str], can: Callable[[Perm], bool]) -> list[Clash]:
    """What another PC may not change at all: records only the main PC writes, unknown kinds and fields, no right."""
    out = []

    def no(change, field: str = "") -> None:
        out.append(Clash(str(change.get("k", "")) if isinstance(change, dict) else "", field, why="not_allowed"))

    new_owners = {c["k"] for c in changes if isinstance(c, dict) and "new" in c and isinstance(c.get("k"), str)}
    seen = set()
    for c in changes:
        if _wrong_shape(c) or c["k"] in seen:
            no(c)
            continue
        key = c["k"]
        seen.add(key)
        kind, (box, rid) = kind_of(key), split_key(key)
        perms = _perms_for(kind, c)
        if not any(can(p) for p in perms) or box.count(SEP) != (1 if kind in ("item", "part", "log") else 0):
            no(c)
            continue
        if kind in ("item", "part", "log") and "del" not in c:
            owner = key_of("source" if kind == "item" else "job", box.split(SEP, 1)[1])
            if owner not in truth and owner not in new_owners:
                out.append(Clash(key, why="gone"))
                continue
        cls = _CLASSES.get(kind)
        known = (
            {f.name for f in fields(cls)} - ({"parts", "log"} if cls is Job else set())
            if cls
            else ({"source", "has_quantities"} if kind == "source" else {"v"})
        )
        names = set(c.get("new") or ()) if "new" in c else {x[0] for x in c.get("f") or ()}
        names.discard(PLACE)
        if names - known:
            no(c, sorted(names - known)[0])
            continue
        now = json.loads(truth[key]) if "f" in c and key in truth else {}
        wrong = _wrong_values(kind, cls, c, now, rid) or _wrong_pictures(kind, c, now, truth)
        if wrong:
            no(c, wrong)
            continue
        same_name = _ID_FIELD.get(kind)
        if "new" in c and same_name:
            ident = str(c["new"].get(same_name) or "")
            if not ident or not (rid == ident or re.fullmatch(re.escape(ident) + r"~\d+", rid)):
                no(c, same_name)
                continue
        elif "f" in c and same_name in names:
            no(c, same_name)
            continue
        if kind == "stock" and rid != "active_sources":
            no(c)
        elif kind == "doc":
            _look_at_doc(c, truth, no)
        elif kind == "part":  # issued / received follow the documents
            if (
                any(x[0] in ("issued", "received") for x in c.get("f") or ())
                or c.get("new", {}).get("issued")
                or c.get("new", {}).get("received")
            ):
                no(c, "issued")
        elif kind == "set" and (key not in truth or "f" not in c):  # every shared setting is there, also one not set
            no(c)
    return out


_TABLES = {("doc", "lines"): DocLine, ("model", "rows"): ModelRow, ("req", "lines"): RequestLine}


def _fits(type_name: str, value) -> bool:
    """A value as the program expects it in a field of this type: a text in a balance would stop every page."""
    if isinstance(value, float) and not math.isfinite(value):
        return False
    if value is None:
        return "None" in type_name
    if type_name in ("float", "int"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "str":
        return isinstance(value, (str, int, float)) and not isinstance(value, bool)
    if type_name == "bool":
        return isinstance(value, bool)
    if type_name.startswith("list"):
        return isinstance(value, (list, tuple))
    if type_name.startswith("dict"):
        return isinstance(value, dict) and ("float" not in type_name or all(_fits("float", v) for v in value.values()))
    return True


BAD_NAME = re.compile(r'[<>:"\\|?*\x00-\x1f]|[. ]$|^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)', re.IGNORECASE)


def picture_name(name) -> bool:
    """A picture below a folder of the data ('images/a/b.png'): no way out of the folder, a name every system can write."""
    parts = name.split("/") if isinstance(name, str) else []
    return (len(parts) > 1 and len(parts) <= 8 and len(name) <= 240 and name.lower().endswith(PICTURES)
            and not any(x in ("", ".", "..") or BAD_NAME.search(x) for x in parts))


def _wrong_pictures(kind: str, change: dict, now: dict, truth: dict[str, str]) -> str:
    """The path of a picture is opened by the main PC and handed to every phone: another PC may only name one that is in the
    picture folder of the data, or one that a part or a model has already (a part made from a model)."""
    if "del" in change or kind not in ("part", "model"):
        return ""
    pairs = change["new"].items() if "new" in change else [(f, v) for f, _sub, _was, v in change["f"]]
    for f, v in pairs:
        paths = [v] if f == "image" else [row.get("image") for row in v] if (kind, f) == ("model", "rows") else []
        kept = {now.get("image"), *(r.get("image") for r in now.get("rows") or ())}
        if not all(path in kept or picture_for_all(path, truth) for path in paths):
            return f
    return ""


def picture_for_all(path, truth: dict[str, str]) -> bool:
    """A picture another PC may name in a part or a model ('' = none)."""
    if not path or str(path).startswith(DATA + "images/") and picture_name(str(path)[len(DATA):]):
        return True
    text = '"image":' + json.dumps(path, ensure_ascii=False)
    return any(text in body for key, body in truth.items() if kind_of(key) in ("part", "model"))


def _no_constant(name: str):
    raise ValueError(name)  # NaN / Infinity: no number a page could work with


def _numbers(value) -> bool:
    return isinstance(value, dict) and all(_fits("float", v) for v in value.values())


_SET_JSON: dict[str, Callable] = {  # the settings that are a JSON text, and what must be in it
    "stock/replenish": _numbers,
    "dwg/densities": _numbers,
    "laser/params": lambda v: isinstance(v, dict) and all(isinstance(v.get(k, {}), dict) for k in ("speeds", "pierce")),
    "laser/custom_sheets": lambda v: isinstance(v, list) and all(isinstance(r, list) and len(r) == 4 for r in v),
}


def _plain_value(kind: str, rid: str, field: str, v) -> bool:
    """Records that are no class of the program: source, stock, group, slot, set."""
    if kind == "source":
        return isinstance(v, bool if field == "has_quantities" else str)
    if kind == "stock":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if kind != "set":
        return isinstance(v, str)
    if v is None or v == "":
        return True
    if not isinstance(v, str):
        return False
    try:
        if rid in _SET_JSON:
            return _SET_JSON[rid](json.loads(v, parse_constant=_no_constant))
        return rid != "dwg/default_thickness" or math.isfinite(float(v))
    except (ValueError, RecursionError):
        return False


def _wrong_values(kind: str, cls, change: dict, now: dict, rid: str = "") -> str:
    """The first field whose value the program could not use ('' = all fine)."""
    if "del" in change:
        return ""
    types = {f.name: str(f.type) for f in fields(cls)} if cls else {}
    pairs = (
        [(f, None, v) for f, v in change["new"].items()] if "new" in change else [(f, sub, v) for f, sub, _was, v in change["f"]]
    )
    for f, sub, v in pairs:
        if f == PLACE:
            if not _fits("float", v):
                return f
            continue
        if cls is None:
            if sub is not None or not _plain_value(kind, rid, f, v):
                return f
            continue
        if sub is not None:
            if not types[f].startswith("dict") or v is not None and "float" in types[f] and not _fits("float", v):
                return f
        elif not _fits(types[f], v) and ("new" in change or type(v) is not type(now.get(f))):
            return f
        row = _TABLES.get((kind, f))
        if row is not None:
            inner = {x.name: str(x.type) for x in fields(row)}
            if not all(isinstance(x, dict) and all(_fits(inner.get(n, ""), y) for n, y in x.items()) for x in v):
                return f
    return ""


def _look_at_doc(c: dict, truth: dict[str, str], no) -> None:
    """Only a draft, and nothing of what saving, cancelling and Express write."""
    text = truth.get(c["k"])
    if "new" in c:
        for f in fields(StockDoc):
            if f.name in MAIN_ONLY_DOC and f.name in c["new"]:
                empty = f.default_factory() if f.default_factory is not MISSING else f.default
                if not same(c["new"][f.name], empty):
                    no(c, f.name)
                    return
        return
    if text is not None and json.loads(text).get("status") != ST_DRAFT:
        no(c, "status")
        return
    for x in c.get("f") or ():
        if x[0] in MAIN_ONLY_DOC:
            no(c, x[0])
            return


def signed_by(changes: list[dict], name: str) -> None:
    """The main PC writes who it was, whatever the message says."""
    for c in changes:
        kind = kind_of(c["k"])
        field = _WHO.get(kind)
        if field and "new" in c and (kind != "log" or name):
            c["new"][field] = name
        elif "f" in c:
            for x in c["f"]:
                if x[0] == field:
                    x[3] = x[2]  # who made it does not change
                elif kind == "req" and x[0] == "closed_by" and x[3]:
                    x[3] = name


# --------------------------------------------------------------------------
# The files, written from the texts (nothing of the program is read: any thread)
# --------------------------------------------------------------------------
def _sorted(truth: dict[str, str]) -> dict[str, list[tuple[str, str]]]:
    """box -> [(id, record without place)] in the order of their places."""
    rows: dict[str, list[tuple[float, str, str]]] = {}
    for key, text in truth.items():
        name = key.rpartition(SEP)[0]
        at = text.rfind(_PLACE_MARK)
        row = (float(text[at + 5 : -1]), key, text[:at] + "}") if at > 0 else (cut_place(text)[1], key, cut_place(text)[0])
        rows[name].append(row) if name in rows else rows.__setitem__(name, [row])
    return {name: [(k.rpartition(SEP)[2], body) for _p, k, body in sorted(r)] for name, r in rows.items()}


def _local(body: str, root) -> str:
    if '"image":"@data/' not in body:
        return body
    return _IMAGE.sub(lambda m: '"image":' + _encode(local_path(DATA + json.loads(f'"{m.group(1)}"'), root)), body)


def _table(rows) -> str:
    """The records {"v": value} as one object."""
    return "{" + ",".join(f"{_encode(k)}:{body[5:-1]}" for k, body in rows) + "}"


def _objects(rows) -> str:
    return "{" + ",".join(f"{_encode(k)}:{body}" for k, body in rows) + "}"


def library_text(truth: dict[str, str], root, shared: dict | None = None) -> str:
    """library.json in the format of every version of the program, + "shared" (older versions do not look at it)."""
    rows = _sorted(truth)

    def get(name):
        return rows.get(name, [])

    def array(name):
        return "[" + ",".join(_local(body, root) for _k, body in get(name)) + "]"

    def one(name, field, empty):
        return next((body[5:-1] for k, body in get(name) if k == field), empty)

    sources = "{" + ",".join(f'{_encode(k)}:{body[:-1]},"items":{array("item" + SEP + k)}}}' for k, body in get("source")) + "}"
    jobs = (
        "["
        + ",".join(f'{body[:-1]},"parts":{array("part" + SEP + k)},"log":{array("log" + SEP + k)}}}' for k, body in get("job"))
        + "]"
    )
    counts = (
        f'{{"last":{_objects(get("count"))},"day":{one("plan", "day", _encode(""))},"keys":{one("plan", "keys", "[]")},'
        f'"why":{one("plan", "why", "{}")},"per_day":{one("plan", "per_day", "0")}}}'
    )
    parts = {
        "stock_sources": sources,
        "active_sources": one("stock", "active_sources", "[]"),
        "models": array("model"),
        "xref": f'{{"entries":{array("xref")}}}',
        "ledger": f'{{"docs":{array("doc")},"movements":{array("move")},"counters":{_table(get("no"))}}}',
        "jobs": jobs,
        "raw_uses": array("raw"),
        "flats": f'{{"flats":{array("flat")}}}',
        "cut_queue": f'{{"programs":{array("cut")},"counters":{_table(get("cutno"))}}}',
        "catalog": f'{{"groups":{_table(get("group"))},"locations":{_table(get("slot"))}}}',
        "counts": counts,
        "requests": f'{{"requests":{array("req")},"counters":{_table(get("reqno"))}}}',
    }
    if shared:
        parts["shared"] = _encode(shared)
    return "{" + ",".join(f'"{k}":{v}' for k, v in parts.items()) + "}"


def mobile_text(truth: dict[str, str], extra: dict | None = None) -> str:
    """mobile.json of a PC that has a copy: what the phones sent, the map, the photos - no tokens, no options."""
    rows = _sorted(truth)
    parts = {
        name: "[" + ",".join(body for _k, body in rows.get(box, [])) + "]"
        for name, box in (("devices", "device"), ("inbox", "inbox"))
    }
    parts["store_map"] = '{"racks":[' + ",".join(body for _k, body in rows.get("rack", [])) + "]}"
    parts["photos"] = _table(rows.get("photo", []))
    parts.update({k: _encode(v) for k, v in (extra or {}).items()})
    return "{" + ",".join(f'"{k}":{v}' for k, v in parts.items()) + "}"


def settings_of(truth: dict[str, str]) -> dict[str, str | None]:
    return {split_key(k)[1]: json.loads(text).get("v") for k, text in truth.items() if kind_of(k) == "set"}


def record_classes() -> tuple[type, ...]:
    """Every class whose fields are in the records."""
    from .mobile import Device, Submission
    from .store_map import Rack

    return (
        StockItem,
        StockList,
        StockDoc,
        DocLine,
        Movement,
        Job,
        JobPart,
        LogEntry,
        ModelBOM,
        ModelRow,
        XrefEntry,
        RawUse,
        FlatPattern,
        CutProgram,
        LastCount,
        Request,
        RequestLine,
        Device,
        Submission,
        Rack,
    )


def schema_id() -> str:
    """Two programs that share data must know the same records: the names and types of all fields of all kinds."""
    from .cycle_count import CountBook

    text = "3|" + "|".join(
        f"{c.__name__}:{','.join(f'{f.name}={f.type}' for f in fields(c))}" for c in (*record_classes(), CountBook)
    )
    return hashlib.sha1(text.encode()).hexdigest()[:12]


__all__ = [
    "DATA",
    "MAIN_ONLY_DOC",
    "PLACE",
    "SEP",
    "AlreadyDone",
    "Clash",
    "NotSaved",
    "Shelf",
    "check",
    "cut_place",
    "describe",
    "fields_changed",
    "key_of",
    "kind_of",
    "library_text",
    "local_path",
    "mobile_text",
    "new_uid",
    "record_classes",
    "record_hash",
    "refused",
    "same",
    "schema_id",
    "settings_of",
    "signed_by",
    "split_key",
    "to_text",
]
