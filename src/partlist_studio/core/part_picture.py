"""รูปจริงของชิ้นส่วน – which picture of the standard Part Lists (แบบกระบะมาตรฐาน) is a real picture of a stock code.

A row of a standard Part List has a code, a name and a photo, all put in by people: the register words the same part
in another way (ท้ายเฟรมล่าง / ปิดหลังเฟรมล่าง), left and right codes are swapped, one row stands for both sides or for
five numbers, a photo sits on the wrong row. A wrong picture is worse than none, so a picture is shown only when it
is of this very part, looked for in this order (within a step the row that fits best, not the first one):

1. a row with this very code. The same code in both lists is the same part unless something contradicts it: the name of
   the whole on the code of its member (เฟรมบน / ข้างเฟรมบน: ข้าง, หน้า, ท้าย, กลาง, ปิด … + X is not X), another
   place (เสาหน้า / เสาหลัง), names that have nothing in common, the other side. The side is the one written in the
   NAME of the row: that is what its photo shows, also when the codes of left and right are swapped.
2. a row that shows this part under another code: left and right swapped, or RRS-A-033 on the Part List of the flat bed
   (พื้นเรียบ) where the register has RRS-A-033-PR
3. a row of the other side that stands for both: its remark says ซ้าย+ขวา, or it has no side in its name and an even
   quantity
4. a row for several numbers: กระดูกกลางเบอร์ 1-5 is also เบอร์ 2 … 5
5. a row used with every model (ใช้ด้วยกันทุกรุ่น): the part for every brand (RRS-A-…) and the other brands, not a
   special version (เครน, พิเศษ), nor a brand's own code beside a common RRS-A-… row: it has one because it differs
6. a code with exactly the same name in the register
7. a row whose code is tied to this one by the code matching of the program (aliases_of: RRS-T-039 = RRS-A-039-NO1-PR)
8. a row without a code, or with the code of another part, that its name ties to this one code only

The photo itself is compared with the photos of all the other rows (PhotoHashes): a photo that more rows use for
another kind of part is of that part, one used as often for two parts is of neither. One photo for several sizes,
sides or brands of the same part is normal.

A code without a real picture gets the nearest one of another part (near: another size, brand or side) with what is
different about it. problems() lists the rows whose data look wrong, to be corrected in the Part List.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import time
import zlib
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from io import BytesIO
from pathlib import Path

from .catalog import MADE_TYPES, item_type
from .digits import arabic, thai
from .express_codes import _PART_WORDS, ST_AUTO, ST_EXACT, Context, _tokens, model_context, resolve_row
from .part_match import _LETTER_BRAND, ALL_BRANDS, BRAND_LETTERS, split_code
from .stock import StockList, _key

SIDES = {"L": "ซ้าย", "R": "ขวา"}


@dataclass
class Found:
    path: str = ""
    source: str = ""  # where the picture is, for people
    note: str = ""  # why there is none
    near: dict | None = None  # {"code", "name", "source", "why", "path"}: a real picture of the nearest other part


# --------------------------------------------------------------------------
# What a photo shows
# --------------------------------------------------------------------------
class PhotoHashes:
    """A small fingerprint of what each picture shows (difference hash, 16 x 16): the same photo is known again in
    another size, stretched or saved anew. Kept by path, time and size (and by content) in a file of the mobile data
    folder, so a picture is read once in its life: some 0.4 ms each, the pictures of all models in about 50 ms."""

    SAME = 40  # bits of 256: the same photo differs by up to 21, two photos of the same floor by 67 and more
    KEEP = 4000  # pictures remembered

    def __init__(self, file: str | Path | None = None):
        self.file = Path(file) if file else None
        self._files: dict[str, tuple] | None = None  # path -> (time, size, checksum, hash or None: not readable)

    def read(self, pictures, seconds: float | None = None) -> dict[str, int | str] | None:
        """path -> its hash (the path itself for a picture that cannot be read), without the files that are gone.
        pictures: (path, name of its row). seconds: stop after that time -> None when not all are read yet."""
        files = self._load()
        known = {(size, check): value for _time, size, check, value in files.values()}
        out: dict[str, int | str] = {}
        alike: dict[tuple, tuple] = {}  # (size, name): the picture of the same row of another model
        end = time.perf_counter() + seconds if seconds is not None else float("inf")
        new = late = False
        for path, name in pictures:
            if path in out:
                continue
            try:
                st = os.stat(path)
                entry = files.get(path)
                if not entry or entry[:2] != (st.st_mtime_ns, st.st_size):
                    twin = alike.get((st.st_size, name))
                    if twin:
                        check, value = twin[2:]
                    elif time.perf_counter() > end:
                        late = True
                        continue
                    else:
                        data = Path(path).read_bytes()
                        check = zlib.crc32(data)
                        if (st.st_size, check) not in known:
                            known[st.st_size, check] = _photo_hash(data)
                        value = known[st.st_size, check]
                    entry = files[path] = (st.st_mtime_ns, st.st_size, check, value)
                    new = True
            except OSError:
                continue
            alike[st.st_size, name] = entry
            out[path] = path if entry[3] is None else entry[3]
        if new:
            self._save(out)
        return None if late else out

    def size_of(self, path: str) -> int:
        entry = self._load().get(path)
        return entry[1] if entry else 0

    def _load(self) -> dict[str, tuple]:
        if self._files is None:
            self._files = {}
            try:
                raw = json.loads(self.file.read_text(encoding="utf-8")) if self.file else {}
                self._files = {path: (int(when), int(size), int(check), int(value, 16) if value else None)
                               for path, (when, size, check, value) in raw.get("photos", {}).items()}
            except (OSError, ValueError, TypeError, AttributeError):
                pass  # missing or damaged: the pictures are read again
        return self._files

    def _save(self, used) -> None:
        if self.file is None:
            return
        if len(self._files) > self.KEEP:
            self._files = {path: entry for path, entry in self._files.items() if path in used}
        data = {"photos": {path: [when, size, check, "" if value is None else f"{value:x}"]
                           for path, (when, size, check, value) in self._files.items()}}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temp = self.file.with_name(self.file.name + ".part")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self.file)
        except OSError:
            pass  # read again next time


def _photo_hash(data: bytes) -> int | None:
    from PIL import Image

    try:
        with Image.open(BytesIO(data)) as im:
            im.draft("L", (68, 64))  # a JPEG is decoded at a fraction of its size
            px = im.convert("L").resize((17, 16), Image.BOX).tobytes()
    except Exception:  # noqa: BLE001 - not a picture, or damaged: compared by its path only
        return None
    bits = 0
    for y in range(0, 272, 17):
        row = px[y:y + 17]
        for a, b in zip(row, row[1:]):
            bits = bits << 1 | (a > b)
    return bits


def _same_photo(a: int | str, b: int | str) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return (a ^ b).bit_count() <= PhotoHashes.SAME


# --------------------------------------------------------------------------
# What a name says
# --------------------------------------------------------------------------
_SPELLING = [("\u0e4d\u0e49\u0e32", "\u0e49\u0e33"), ("\u0e4d\u0e32", "\u0e33"), ("\xa0", " "), ("ล็อค", "ล็อก"),
             ("คัตชี", "คัดซี"), ("คัตซี", "คัดซี"), ("คัสซี", "คัดซี"), ("โครน", "โคลน"), ("ซัพ", "ซับ"),
             ("ทะเปียน", "ทะเบียน"), ("บู๊ช", "บูช"), ("โรลบาร์", "โรบาร์"), ("น็อก", "น็อค"),
             ("แชมป์", " CHAMP "), ("ใหม่", " NEW "), ("เก่า", " OLD "), ("เครน", " CRANE "), ("พิเศษ", " SPC ")]
# another wording of the same part
_SYNONYMS = [("ด้านข้าง", "ข้าง"), ("หลังเฟรม", "ท้ายเฟรม"), ("ปิดหน้าเฟรม", "หน้าเฟรม"), ("ปิดท้ายเฟรม", "ท้ายเฟรม"),
             ("ปิดกลางเฟรม", "กลางเฟรม"), ("เฟรมบนล่าง", "เฟรม"), ("หูบนตัวล่าง", "หูบนตัวนอก"),
             ("กล่องปิดท้าย", "กล่องฝาท้าย"), ("ราวบนฝา", "ราวฝา"), ("ราวข้าง", "ราวฝาข้าง"),
             ("ราวบนท้าย", "ราวฝาท้าย")]
_EVERY_MODEL = re.compile(r"ใช้\S{0,12}?\s*ทุก\s*(?:รุ่น|ยี่ห้อ)")
_BOTH_SIDES = re.compile(r"ซ้าย.*ขวา|ขวา.*ซ้าย|left\W+(?:and\W+)?right|right\W+(?:and\W+)?left",
                         re.IGNORECASE | re.DOTALL)
_SIDE = re.compile(r"(?:(?<![ก-๎])ข้าง)?(?:ซ้าย|ขวา)")
_PIECE = re.compile(r"(?:เบอร์|ตัวที่|ชิ้นที่|อันที่|ที่|\bNO\.?)\s*(\d{1,2}(?:\s*(?:[-–,+]|ถึง)\s*\d{1,2})*)(?![\d.])")
_LAST_NUMBER = re.compile(r"(?<=[ก-๎])\s?(1?\d)\s*$")  # เต้า1
_RAILS = re.compile(r"([2-4])\s*ราว")
_YEAR = re.compile(r"(?<!\d)(20[12]\d)(?!\d)|\b[TIMNFS]\s?([12]\d)(?![\d.])")  # 2024, M24, I 20
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_LATIN = re.compile(r"[A-Z][A-Z./]*")
_BRANDS = {"T": "T", "TOYOTA": "T", "I": "I", "ISUZU": "I", "M": "M", "MITSU": "M", "MITSUBISHI": "M", "N": "N",
           "NISSAN": "N", "F": "F", "FORD": "F", "S": "S", "SUZUKI": "S"}
_SPECIAL = {"CRANE": "เครน", "CR": "เครน", "SPC": "พิเศษ", "SP": "พิเศษ"}
_MODEL_WORDS = {"CLAMP": "CHAMP", "CRAMP": "CHAMP", "CHAM": "CHAMP", "MITY": "MIGHTY"}
_NO_MODEL = {"CM", "MM", "NO", "PR", "RRS", "RRA"}
_BEDS = ("พื้นเรียบ", "คอกสูง", "คอกเตี้ย")
_FORMS = ("ขาสั้น", "ขายาว", "สั้น", "ยาว", "ตรง", "เหลี่ยม", "เล็ก", "ใหญ่", "บานสวิง", "น็อคดาวน์", "สแตนเลสเงา",
          "สแตนเลส", "เสาเดิม", "กระบะเดิม", "มีรางรถไฟ", "ขึ้นไป", "ลงมา", "สรรไท")
_ONE_OF = [{"ขาสั้น", "ขายาว"}, {"สั้น", "ยาว"}, {"ตรง", "เหลี่ยม"}, {"เล็ก", "ใหญ่"}, {"ขึ้นไป", "ลงมา"}]
_HEADS = ("เหล็ก", "ตัว", "แผ่น", "ชุด", "โครง")  # do not say what the part is: ตัวปิดฝาท้าย = เหล็กปิดฝาท้าย
_PLACES = ({"ข้าง", "หน้า", "กลาง", "ท้าย"}, {"บน", "ล่าง"}, {"ใน", "นอก"})  # a part is at one of them
_PLACE_ENDS = ("หน้า", "หลัง", "ท้าย", "กลาง", "ข้าง")
_THINGS = frozenset(_PART_WORDS)


@dataclass(frozen=True)
class Name:
    """What the name of a part says."""
    kind: str = ""  # the part itself, without side, size, brand and model: ข้างเฟรมบน, เสาหน้า
    words: frozenset[str] = frozenset()  # the known words in it: เสา, หน้า
    side: str = ""  # L / R
    both: bool = False  # both sides are named
    sizes: frozenset[float] = frozenset()  # 80, 161, 230 (2.30)
    rails: str = ""  # '3' of 3 ราว
    numbers: frozenset[int] = frozenset()  # เบอร์ 1-5: 1 … 5
    brand: str = ""  # T of T80, TOYOTA
    models: frozenset[str] = frozenset()  # CHAMP, REVO, NEW, OLD, 2024
    special: frozenset[str] = frozenset()  # เครน, พิเศษ
    forms: frozenset[str] = frozenset()  # ขาสั้น, ตรง, บานสวิง
    bed: str = ""  # พื้นเรียบ / คอกสูง / คอกเตี้ย


@lru_cache(maxsize=8192)
def read_name(text: str, frame: str = "") -> Name:
    """frame: เฟรมบน / เฟรมล่าง when the name stands in the Part List of a frame (ปิดท้าย = ท้ายเฟรมบน)."""
    t = arabic(text or "")
    for a, b in _SPELLING:
        t = t.replace(a, b)
    t = _EVERY_MODEL.sub(" ", t.upper())
    left, right = "ซ้าย" in t, "ขวา" in t
    t = _SIDE.sub(" ", t)
    numbers: set[int] = set()

    def pieces(found) -> str:
        for part in re.split(r"[,+]", found[1]):
            ends = [int(n) for n in re.findall(r"\d+", part)]
            if ends:
                numbers.update(range(min(ends), max(ends) + 1))
        return " "

    t = _PIECE.sub(pieces, t)
    # numbers that belong to what the part is (ราง 4 คู่, 5 มิล), kept as letters of the word; never shown so
    t = re.sub(r"ราง\s*(\d)\s*คู่", lambda m: f"ราง{thai(m[1])}คู่", t)
    t = re.sub(r"(\d+)\s*มิล(?!ลิ)", lambda m: f"{thai(m[1])}มิล", t)
    rails = _RAILS.search(t)
    t = _RAILS.sub(lambda m: " " if m.string[:m.start()].strip() else "ราว", t)  # 3ราวฝาท้าย / ราวบน 3 ราว
    models = {f"20{y[1]}" if y[1] else y[0] for y in _YEAR.findall(t)} | set(re.findall(r"\bP\d\b", t))
    t = _YEAR.sub(" ", t)
    if not numbers:
        t = _LAST_NUMBER.sub(pieces, t)
    sizes = set()
    for n in _NUMBER.findall(t):
        v = float(n.replace(",", "."))
        v = round(v * 100 if 2 <= v < 3 else v, 1)  # a bed of 2.30 m
        if 20 <= v <= 1000:
            sizes.add(v)
    t = _NUMBER.sub(" ", t)
    special, brand = set(), ""
    for word in _LATIN.findall(t):
        word = word.replace(".", "").replace("/", "")
        word = _MODEL_WORDS.get(word, word)
        if word in _BRANDS:
            brand = brand or _BRANDS[word]
        elif word in _SPECIAL:
            special.add(_SPECIAL[word])
        elif len(word) > 1 and word not in _NO_MODEL:
            models.add(word)
    bed = next((b for b in _BEDS if b in t), "")
    t = re.sub(r"^\s*พื้นเรียบ", "พื้น", t)  # พื้นเรียบ CHAMP is a floor
    for b in _BEDS:
        t = t.replace(b, " ")
    t = re.sub(r"-\s*รางรถไฟ\s*$", " มีรางรถไฟ", t)
    kind = re.sub(r"[^ก-๙]+", "", t)
    forms = set()
    while form := next((f for f in _FORMS if kind.endswith(f) and len(kind) > len(f)), ""):
        forms.add(form)
        kind = kind[:-len(form)]
    kind = kind.replace("กระบะ", "") or kind
    if kind == "ราวบน" and rails:
        kind = "ราวฝาข้าง"  # ราวบน 3 ราว
    if frame and kind.endswith("เฟรม"):
        kind += frame.removeprefix("เฟรม")
    elif frame and "เฟรม" not in kind and kind.endswith(_PLACE_ENDS) and not kind.startswith("กระดูก"):
        kind += frame
    for a, b in _SYNONYMS:
        kind = kind.replace(a, b)
    if kind == "ป้ายทะเบียน":
        kind = "กรอบป้ายทะเบียน"
    words = frozenset("ท้าย" if w == "หลัง" else w for w in _tokens(kind))
    while head := next((h for h in _HEADS if kind.startswith(h) and len(kind) >= len(h) + 4), ""):
        kind = kind[len(head):]
    return Name(kind, words, "L" if left and not right else "R" if right and not left else "", left and right,
                frozenset(sizes), rails[1] if rails else "", frozenset(numbers), brand, frozenset(models),
                frozenset(special), frozenset(forms), bed)


SAME, LIKE, WEAK, OTHER = 3, 2, 1, 0


@lru_cache(maxsize=32768)
def compare(a: Name, b: Name) -> int:
    """Are two names of one part? SAME, LIKE (one says more: เสา / เสาหน้า, or a like wording), WEAK (they share only
    a word: แผ่น…) or OTHER: the whole and its member, another place, nothing in common."""
    if not a.kind or not b.kind:
        return LIKE  # nothing to go by
    if a.kind == b.kind:
        return SAME
    short, long = sorted((a.kind, b.kind), key=len)
    if short in long:
        return LIKE if long.startswith(short) else OTHER  # ข้าง|เฟรมบน, ปิด|ฝาท้าย, ฉาก|ฝาข้าง: a member of it
    for places in _PLACES:
        if a.words & places and b.words & places and not a.words & b.words & places:
            return OTHER
    if difflib.SequenceMatcher(None, a.kind, b.kind).ratio() >= 0.65:
        return LIKE
    return WEAK if a.words & b.words & _THINGS else OTHER


def _member_of(member: Name, whole: Name) -> bool:
    """ข้างเฟรมล่าง is a member of เฟรมล่าง."""
    return bool(whole.kind) and whole.kind != member.kind and member.kind.endswith(whole.kind)


def _place_off(kind: str) -> str:
    """ซองเสา of ซองเสาหลัง."""
    return re.sub(rf"(?:{'|'.join(_PLACE_ENDS)})+$", "", kind)


def _clash(a: Name, b: Name) -> bool:
    """Another size or another form of a part: 80 / 40, 3 ราว / 2 ราว, ขาสั้น / ขายาว."""
    return (bool(a.sizes and b.sizes and not a.sizes & b.sizes) or bool(a.rails and b.rails and a.rails != b.rails)
            or any(len(group & (a.forms | b.forms)) > 1 for group in _ONE_OF))


# --------------------------------------------------------------------------
# The rows and the parts
# --------------------------------------------------------------------------
@dataclass(eq=False)
class _Row:
    """A row of a Part List that has a picture."""
    image: str
    codes: list[str]
    name: str
    where: str  # Part List มาตรฐาน … ลำดับ 4
    line: tuple  # its line of the Part List: the left and the right part of a line are one line
    said: Name
    both: bool = False  # it says that it stands for left and right
    even: bool = False  # an even quantity
    every_model: bool = False  # ใช้ด้วยกันทุกรุ่น
    sheet: Context | None = None
    model: object = None  # the ModelBOM and its ModelRow; None: a part of a job
    source: object = None
    twin: _Row | None = None  # the row of a model that this part of a job has its picture from
    items: list = None  # the items of the stock with its codes
    side: str = ""  # the side of its code
    fits: bool = False  # it has a code, and what the stock calls it does not contradict the name of the row
    shown: _Part | None = None  # the part its photo shows (PictureFinder._shows_part)
    photo: list[_Row] | None = None  # the rows with the same photo; None: the file is gone
    owner: tuple[str, bool] | None = None  # (why the photo is not of its part, it is of a like part)

    @property
    def flat(self) -> bool:
        return self.sheet is not None and "PR" in self.sheet.brands


@dataclass
class _Part:
    """A part: the one a picture is wanted for, or the one a row shows."""
    code: str
    title: str  # its name as written
    name: Name
    listed: Name  # its name in the register
    side: str = ""
    item: object = None  # its item in the stock
    number: str = ""  # 022 of RRS-T-022-L-84
    brand: str = ""  # T; A = every brand
    models: frozenset[str] = frozenset()
    special: frozenset[str] = frozenset()  # เครน, พิเศษ
    flat: bool = False  # of a flat bed (พื้นเรียบ)


def _written(code: str) -> str:
    return re.sub(r"\s+", "", (code or "").upper())


def _letter(code: str) -> str:
    """The side in a code: RRS-T-022-L-84 -> L."""
    return next((x for x in _written(code).split("-")[2:] if x in SIDES), "")


def _other_letter(code: str) -> str:
    """RRS-T-022-L-84 -> RRS-T-022-R-84."""
    return re.sub(r"(?<=-)([LR])(?=-|$)", lambda m: "R" if m[1] == "L" else "L", _written(code), count=1)


def _mirrored(name: str) -> str:
    return re.sub("ซ้าย|ขวา", lambda m: "ขวา" if m[0] == "ซ้าย" else "ซ้าย", name or "")


def _even(qty) -> bool:
    return (qty or 0) >= 2 and qty % 2 == 0


def _numbers(row: _Row) -> set[str]:
    return {p.number for p in map(split_code, row.codes) if p}


def _one_part(a: _Row, b: _Row) -> bool:
    """Two rows name the same part, whatever its size, side and brand."""
    if not a.said.kind or not b.said.kind:
        return _key(a.name) == _key(b.name) or bool(_numbers(a) & _numbers(b))
    grade = compare(a.said, b.said)
    # แผ่นซับท้ายเฟรมล่าง / แผ่นปิดโครงคัดซี of one part number
    return grade >= LIKE or grade == WEAK and bool(_numbers(a) & _numbers(b))


def _not_words(words) -> str:
    """ไม่ใช่เครน / ไม่ใช่ CHAMP."""
    return re.sub(r"(?<=ไม่ใช่) (?=[ก-๙])", "", f"ไม่ใช่ {' '.join(sorted(words))}")


def sign_of(models, jobs, stock) -> tuple:
    """Changes when a Part List, a job or the stock changes: the finder is then built again."""
    items = stock.items if stock is not None else ()
    return (id(models), tuple(id(m) for m in models), id(stock), hash(tuple((i.code, i.name) for i in items)),
            hash(tuple((r.image, r.name, r.remark, r.item_no, r.qty, tuple(r.codes)) for m in models for r in m.rows)),
            hash(tuple((p.image, p.code, p.drawing_code, p.name) for j in jobs for p in j.parts if p.image)))


class PictureFinder:
    """The real pictures of the parts: built once per change of the Part Lists, the jobs or the stock (sign_of), then
    cheap to ask many times. aliases_of(code) -> the keys of the same part under other codes."""

    def __init__(self, models, jobs, stock, aliases_of, hashes: PhotoHashes | None = None):
        self.models, self.jobs, self.stock, self.aliases_of = models, jobs, stock, aliases_of
        self.hashes = hashes or PhotoHashes()
        self.sign: tuple = ()  # what it was built from, kept by the caller
        self._memo: dict[tuple[str, str], Found] = {}
        self._photos_read = False
        self._items: dict[str, list] = {}
        self._titles: dict[str, list] = {}  # name -> items
        self._kinds: dict[str, list] = {}  # what a part is -> the items with a part number
        for item in stock.items if stock is not None else ():
            if item.code:
                self._items.setdefault(_key(item.code), []).append(item)
                self._titles.setdefault(_key(item.name), []).append(item)
                if split_code(item.code):
                    self._kinds.setdefault(read_name(item.name).kind, []).append(item)

    # ---- what is asked --------------------------------------------------------------------------------------------
    def find(self, code: str, name: str = "") -> Found:
        """The real picture of a code; name: as the caller calls it (else its name in the stock)."""
        ask = (_written(code), name or "")
        found = self._memo.get(ask)
        if found is None or not all(os.path.isfile(p) for p in (found.path, (found.near or {}).get("path")) if p):
            found = self._memo[ask] = self._look(self._part(code, name)) if ask[0] else Found()
        return found

    def item_of(self, code: str):
        """The item of the stock with this code, exactly as written first: two codes may differ by a dash only."""
        items = self._items.get(_key(code), [])
        return next((i for i in items if _written(i.code) == _written(code)), items[0] if items else None)

    def warm(self, seconds: float = 0.03) -> bool:
        """Read pictures that are new for some time at most, before one is asked for; True = all are known."""
        return self._photos_read or self.hashes.read([(r.image, r.name) for r in self.rows], seconds) is not None

    def problems(self) -> list[dict]:
        """The rows of the standard Part Lists with a picture whose data look wrong."""
        return [{"model": row.model.name, "item_no": row.source.item_no, "code": row.codes[0] if row.codes else "",
                 "name": row.name, "problem": text}
                for row in self.rows if row.source is not None for text in self._problems_of(row)]

    # ---- the steps ------------------------------------------------------------------------------------------------
    def _look(self, part: _Part) -> Found:
        note = ""
        for step, need in ((self._same_code, WEAK), (self._under_another_code, WEAK), (self._pair, LIKE),
                           (self._several_numbers, SAME), (self._every_model, SAME), (self._same_name, SAME),
                           (self._tied_code, LIKE), (self._name_only, SAME)):
            good = []
            for row, said in step(part):
                why = self._not_this(part, row, need) or self._not_its_photo(row)[0]
                if why:
                    note = note or f"รูปใน {row.where} ไม่ใช่ชิ้นนี้ ({why}) – ไม่แสดง"
                elif os.path.isfile(row.image):
                    good.append((row, said))
            if good:
                row, said = min(good, key=lambda g: self._rank(part, g[0]))
                return Found(row.image, self._source(part, row, said))
        made = item_type(part.code, part.title) in MADE_TYPES
        return Found(note=note, near=self._near(part) if made else None)

    def _same_code(self, part: _Part):
        for row in self._by_key.get(_key(part.code), ()):
            if part.item is None or any(i is part.item for i in row.items):
                yield row, ""

    def _under_another_code(self, part: _Part):
        for row in self._by_number.get(part.number, ()) if part.item is not None else ():
            if self._shows_part(row).item is part.item and not any(i is part.item for i in row.items):
                yield row, f"ในแบบใส่รหัส {row.codes[0]}"

    def _pair(self, part: _Part):
        for key in self._other_sides(part) if part.side else ():
            for row in self._by_key.get(key, ()):
                if self._shows(row, part.side):
                    yield row, ""

    def _several_numbers(self, part: _Part):
        for row in self._by_number.get(part.number, ()):
            if len(row.said.numbers) > 1 and part.name.numbers and part.name.numbers <= row.said.numbers:
                yield row, ""

    def _every_model(self, part: _Part):
        for row in self._by_number.get(part.number, ()) if not part.special else ():
            shown = self._shows_part(row)
            if (row.every_model and shown.code and not shown.special and not _clash(part.name, shown.name)
                    and (part.brand == ALL_BRANDS or shown.brand != ALL_BRANDS)):
                yield row, "ใช้ด้วยกันทุกรุ่น"

    def _same_name(self, part: _Part):
        for item in self._titles.get(_key(part.item.name), ()) if part.item is not None and part.listed.kind else ():
            other = self._part(item.code)
            if item is not part.item and (other.brand, other.special) == (part.brand, part.special):
                for row in self._by_key.get(_key(item.code), ()):
                    yield row, f"ชื่อเดียวกับรหัส {item.code}"

    def _tied_code(self, part: _Part):
        for key in sorted(self.aliases_of(part.code)):
            for row in self._by_key.get(key, ()):
                if not _clash(part.name, row.said):
                    yield row, f"ในแบบใส่รหัส {next(c for c in row.codes if _key(c) == key)}"

    def _name_only(self, part: _Part):
        if part.item is not None and part.number and not part.special:
            for row in self.rows:
                if row.source is not None and not row.fits and self._only_name(part, row):
                    yield row, f"ในแบบใส่รหัส {row.codes[0]}" if row.codes else "ในแบบไม่ใส่รหัส"

    # ---- is it this part? -----------------------------------------------------------------------------------------
    def _not_this(self, part: _Part, row: _Row, need: int) -> str:
        """Why a row is not of this part ('' = nothing says so)."""
        if self._grade(part, row) < need:
            if _member_of(part.name, row.said):
                return f"เป็นรูปทั้งชุด {row.name}"
            return f"ชื่อไม่ตรงกัน: {row.name}"
        if not self._shows(row, part.side):
            return f"รูปเป็นข้าง{SIDES[row.said.side or row.side]} ชิ้นนี้ข้าง{SIDES[part.side]}"
        if part.name.numbers and row.said.numbers and not part.name.numbers <= row.said.numbers:
            return f"คนละเบอร์: {row.name}"
        return ""

    def _grade(self, part: _Part, row: _Row) -> int:
        """How well the names agree: the name of the row, or (when its code fits its name) that code's in the stock."""
        ours = {part.name} | ({part.listed} if compare(part.name, part.listed) >= LIKE else set())
        theirs = {row.said} | ({read_name(i.name) for i in row.items if i is not part.item} if row.fits else set())
        return max(compare(a, b) for a in ours for b in theirs)

    def _shows(self, row: _Row, side: str) -> bool:
        """The photo of a row shows the left / the right part."""
        if not side or row.both:
            return True
        if row.said.side:
            return row.said.side == side
        return row.even or row.side in ("", side)

    def _not_its_photo(self, row: _Row) -> tuple[str, bool]:
        """(why the photo is not of the part its row names, '' = it is; but it is of a like part)."""
        self._read_photos()
        if row.owner is None:
            parts: list[list[_Row]] = []  # the rows with this photo, by the part they name
            for other in (r for r in row.photo or () if r.twin is None):
                same = next((p for p in parts if any(_one_part(other, x) for x in p)), None)
                if same is None:
                    parts.append([other])
                else:
                    same.append(other)
            mine = next((p for p in parts if (row.twin or row) in p), [])
            lines = {id(p): len({r.line for r in p}) for p in parts}
            top = max((p for p in parts if p is not mine), key=lambda p: lines[id(p)], default=None)
            row.owner = "", True
            if top is not None and lines[id(top)] >= lines.get(id(mine), 0):
                like = bool(top[0].said.words & row.said.words & _THINGS)  # ราวฝาข้าง / ราวฝาท้าย of 2 ราว
                if lines[id(top)] > lines.get(id(mine), 0):
                    row.owner = f"เป็นรูปของ {top[0].name}: {top[0].where}", False
                else:
                    row.owner = (f"รูปเดียวใช้กับ {len(parts)} ชิ้นส่วน: {' / '.join(p[0].name for p in parts)} – "
                                 f"เป็นรูปรวม ไม่ใช่รูปของชิ้นนี้"), like
        return row.owner

    def _only_name(self, part: _Part, row: _Row) -> bool:
        """The name of a row without a (right) code leaves this one part of the stock, or the matching of the standard
        Part Lists with the stock (express_codes) is sure of it."""
        name, said, sheet = part.name, row.said, row.sheet
        if (compare(name, said) != SAME or (name.forms, name.rails) != (said.forms, said.rails) or said.special
                or part.flat != row.flat or part.brand not in (ALL_BRANDS, self._shows_part(row).brand)
                or name.sizes and not name.sizes & (said.sizes | {float(h) for h in sheet.heights})):
            return False
        same = self._kinds.get(name.kind, [])
        mates = {id(part.item)} | {id(i) for k in self._other_sides(part) for i in self._items.get(k, ())}
        if all(id(i) in mates for i in same):
            return True
        found = resolve_row(row.model, sheet, replace(row.source, codes=[], raw_code=""), StockList(items=same))
        return any(r.status in (ST_AUTO, ST_EXACT) and _written(r.code) == _written(part.code) for r in found)

    # ---- which row, and what is said about it ----------------------------------------------------------------------
    def _rank(self, part: _Part, row: _Row) -> tuple:
        want = part.name.sizes or part.listed.sizes
        sheet = {float(h) for h in row.sheet.heights} if row.sheet else set()
        size = 0 if not want or want & row.said.sizes else 3 if row.said.sizes else 1 if want & sheet or not sheet else 2
        return -self._grade(part, row), row.source is None, part.flat != row.flat, size, -self.hashes.size_of(row.image)

    def _source(self, part: _Part, row: _Row, said: str) -> str:
        more = ["รูปคู่ ซ้าย-ขวา"] if part.side and (row.both or row.even and not row.said.side) else []
        numbers = sorted(row.said.numbers)
        if len(numbers) > 1:
            more.append(f"รูปรวมเบอร์ {numbers[0]}-{numbers[-1]}")
        if said:
            more.append(said)
        sizes = {min(r.said.sizes or self._shows_part(r).name.sizes or {0}) for r in row.photo or () if _one_part(r, row)}
        sizes -= {0}
        if len(sizes) > 1:
            more.append("รูปเดียวกันทุกขนาด " + "/".join(f"{s:g}" for s in sorted(sizes)))
        elif sizes and part.name.sizes and not sizes & part.name.sizes:
            more.append(f"รูปขนาด {sizes.pop():g}")
        return row.where + (f" ({' · '.join(more)})" if more else "")

    # ---- the nearest other part --------------------------------------------------------------------------------------
    def _near(self, part: _Part) -> dict | None:
        others = [(*away, row) for row in self._real if part.item is None or self._shows_part(row).item is not part.item
                  if (away := self._difference(part, row))]
        for _far, why, row in sorted(others, key=lambda o: o[0]):
            if os.path.isfile(row.image):
                shown = self._shows_part(row)
                return {"code": shown.code, "name": shown.title, "source": row.where, "why": why, "path": row.image}
        for row in self._by_key.get(_key(part.code), ()):  # the assembly on its own row
            if _member_of(part.name, row.said) and not self._not_its_photo(row)[0] and os.path.isfile(row.image):
                return {"code": "", "name": row.name, "source": row.where, "why": f"รูปทั้งชุด {row.name}",
                        "path": row.image}
        return None

    @cached_property
    def _real(self) -> list[_Row]:
        """The rows whose photo is of the part they name (or a like one), one per part and photo: the biggest file."""
        best: dict[tuple, _Row] = {}
        for row in self.rows:
            why, like = self._not_its_photo(row)
            if row.photo is None or row.twin is not None or why and not like:
                continue
            shown = self._shows_part(row)
            key = (shown.code or (row.said, shown.brand, shown.flat), id(row.photo))
            if key not in best or self.hashes.size_of(row.image) > self.hashes.size_of(best[key].image):
                best[key] = row
        return list(best.values())

    def _difference(self, part: _Part, row: _Row) -> tuple[float, str] | None:
        """(how far the part of a row is from this one, what is different about it); None = not a part of this kind."""
        shown = self._shows_part(row)
        a, b = part.name, shown.name
        far, why = 0.0, []

        def differs(weight: float, text: str = "") -> None:
            nonlocal far
            far += weight
            if text:
                why.append((weight, arabic(text)))

        if not a.kind:
            return None
        if a.kind != b.kind:
            if a.kind == row.said.kind:
                differs(2, "ชื่อใกล้เคียง")
            elif _place_off(a.kind) and _place_off(a.kind) == _place_off(b.kind):
                differs(4, f"คนละตำแหน่ง ({b.kind.removeprefix(_place_off(b.kind))})")
            else:
                return None
        if part.flat != shown.flat:
            differs(4.5, "แบบพื้นเรียบ" if shown.flat else "ไม่ใช่แบบพื้นเรียบ")
        if a.forms != b.forms:
            differs(3, f"คนละแบบ ({' '.join(sorted(b.forms - a.forms)) or _not_words(a.forms - b.forms)})")
        if a.rails and b.rails and a.rails != b.rails:
            differs(4, f"คนละแบบ ({b.rails} ราว)")
        if a.numbers and b.numbers and not a.numbers <= b.numbers:
            differs(2, f"คนละเบอร์ (เบอร์ {min(b.numbers)})")
        if not self._shows(row, part.side):
            differs(2.5, f"ข้าง{SIDES[row.said.side or row.side]}")
        elif part.side and shown.side and part.side != shown.side:
            differs(0.5)  # the photo shows both, but the code of its own side is nearer
        if a.sizes and b.sizes and not a.sizes & b.sizes:
            gap, size = min((abs(x - y) / max(x, y), y) for x in a.sizes for y in b.sizes)
            differs(0.5 + 12 * min(gap, 0.5), f"คนละขนาด ({size:g})")
        elif bool(a.sizes) != bool(b.sizes):
            differs(0.3, f"ขนาด {min(b.sizes):g}" if b.sizes else "")
        if part.special != shown.special:
            differs(4)
        for word in part.models ^ shown.models:
            differs(0.4 if word in ("NEW", "OLD", "ALL") or word.isdigit() else 0.7)
        mine, its = part.models | part.special, shown.models | shown.special
        if mine != its:
            text = " ".join(sorted(its - mine))
            if not text or part.special - shown.special:  # ข้างเฟรม NEW for the one of a crane
                text += (" " if text else "") + _not_words(part.special - shown.special or mine - its)
            why.append((4 if part.special != shown.special else 1, arabic(f"คนละรุ่น ({text})")))
        if shown.brand and part.brand != shown.brand:
            if shown.brand == ALL_BRANDS:
                differs(1, "" if shown.models else "แบบใช้ทุกยี่ห้อ")
            else:
                differs(1 if part.brand == ALL_BRANDS else 2,
                        f"คนละยี่ห้อ ({BRAND_LETTERS.get(shown.brand, shown.brand)})")
        if not shown.code:
            differs(1 if shown.brand and shown.brand == part.brand else 3.5,
                    "ในแบบใส่รหัสอื่น" if row.codes else "ในแบบไม่ใส่รหัส")
        elif part.number != shown.number:
            differs(0.4)
        why.sort(key=lambda w: -w[0])
        return far, " · ".join(text for _w, text in why[:2]) or f"คนละรหัส ({shown.code})"

    # ---- what the data say ------------------------------------------------------------------------------------------
    def _part(self, code: str, name: str = "") -> _Part:
        item = self.item_of(code)
        listed = read_name(item.name) if item is not None else Name()
        said = read_name(name) if name else listed
        title = name or (item.name if item is not None else "")
        if not said.kind and listed.kind:
            said, title = listed, item.name  # ชิ้นที่ 5: says nothing
        parts = split_code(code)
        rest = set(parts.rest) if parts else set()
        side = said.side or listed.side
        if not side and _letter(code):  # a letter alone may be something else (RRS-A-093-r-2): not beside a name
            named = bool(said.kind or listed.kind)  # without a side, unless the code of the other side is there too
            side = _letter(code) if not named or _key(_other_letter(code)) in self._items else ""
        special = said.special | listed.special | {_SPECIAL[x] for x in rest if x in _SPECIAL}
        brand = parts.brand if parts else ""
        if brand == ALL_BRANDS:
            brand = said.brand or listed.brand or brand  # RRS-A-024-80 is บังอาย T80
        return _Part(code, title, said, listed, side, item, parts.number if parts else "", brand,
                     said.models | listed.models, special, "พื้นเรียบ" in (said.bed, listed.bed) or "PR" in rest)

    def _other_sides(self, part: _Part) -> list[str]:
        """The keys of the other side of a part: by its code (…-L ↔ …-R), else by its name (ซ้าย ↔ ขวา)."""
        out = [_key(_other_letter(part.code))] if _letter(part.code) else []
        if part.item is not None and _mirrored(part.item.name) != part.item.name:
            out += [_key(i.code) for i in self._titles.get(_key(_mirrored(part.item.name)), ())]
        return [k for k in dict.fromkeys(out) if k != _key(part.code)]

    def _shows_part(self, row: _Row) -> _Part:
        """The part the photo of a row shows: that of its code when the code fits the name of the row - the other side
        when left and right are swapped, the version for a flat bed (พื้นเรียบ) on its Part List -, else a part without
        a code, of the brand and model of the Part List."""
        if row.shown is None:
            part = self._part(row.codes[0]) if row.fits else None
            if part is None:
                words = set(row.sheet.brands) if row.sheet else set()
                brand = next((k for k, b in _LETTER_BRAND.items() if b in words), "")
                part = _Part("", row.name, row.said, row.said, row.said.side, brand=row.said.brand or brand,
                             models=row.said.models | {w for w in words if w == "CHAMP" or w.isdigit()},
                             special=row.said.special, flat=row.flat or row.said.bed == "พื้นเรียบ")
            elif part.item is None:
                part.title, part.name = row.name, row.said
            else:
                if part.side and row.said.side and part.side != row.said.side:
                    code = next((k for k in self._other_sides(part) if k in self._items), "")
                    part = self._part(self._items[code][0].code) if code else part
                if row.flat and not part.flat:
                    part = next((p for i in self._kinds.get(part.name.kind, ()) for p in [self._part(i.code)]
                                 if p.flat and not _clash(p.name, part.name) and (p.number, p.side, p.special) ==
                                 (part.number, part.side, part.special)), part)
            row.shown = part
        return row.shown

    def _problems_of(self, row: _Row):
        part = self._part(row.codes[0]) if row.codes else None
        if part is not None and part.item is not None:
            shown = self._shows_part(row)
            if not row.fits:
                whole = " (รูปทั้งชุด)" if _member_of(part.name, row.said) else ""
                right = [i.code for i in self._kinds.get(row.said.kind, ()) if self._only_name(self._part(i.code), row)]
                yield (f"รหัสนี้ในทะเบียนคือ {part.item.name} แต่แถวนี้คือ {row.name}{whole}"
                       + (f" – น่าจะเป็น {' / '.join(right)}" if right else ""))
            elif part.side and not self._shows(row, part.side):
                yield f"รหัสนี้ในทะเบียนคือข้าง{SIDES[part.side]} แต่แถวนี้เป็นข้าง{SIDES[row.said.side]}"
            elif shown.item is not part.item:
                yield f"แบบพื้นเรียบ แต่ใส่รหัสของแบบอื่น – ในทะเบียนมี {shown.code} {shown.item.name}"
            sizes = row.said.sizes or ({float(h) for h in row.sheet.heights} if min(part.name.sizes, default=99) < 90
                                       else set())
            if row.fits and sizes and part.name.sizes and not sizes & part.name.sizes:
                yield (f"รหัสนี้ในทะเบียนคือขนาด {min(part.name.sizes):g} แต่แบบนี้ขนาด "
                       f"{'/'.join(f'{s:g}' for s in sorted(sizes))} – ตรวจรหัสอีกครั้ง")
        why = self._not_its_photo(row)[0]
        if row.photo is None:
            yield "ไม่พบไฟล์รูป"
        elif why:
            yield why.replace(" – เป็นรูปรวม ไม่ใช่รูปของชิ้นนี้", "")

    # ---- the rows ---------------------------------------------------------------------------------------------------
    @cached_property
    def rows(self) -> list[_Row]:
        """The rows with a picture: of the standard Part Lists, then the parts of the jobs. A job made from a model has
        the pictures of its rows: such a part says nothing new, unless it has another code."""
        out: list[_Row] = []
        by_image: dict[str, _Row] = {}
        for m, model in enumerate(self.models):
            sheet = model_context(model)
            for n, r in enumerate(model.rows):
                if r.image:
                    said = read_name(r.name, sheet.frame)
                    out.append(_Row(r.image, [c for c in r.codes if c], r.name,
                                    f"Part List มาตรฐาน {model.name} ลำดับ {r.item_no}", (m, r.item_no or -n), said,
                                    said.both or bool(_BOTH_SIDES.search(r.remark or "")), _even(r.qty),
                                    bool(_EVERY_MODEL.search(f"{r.name} {r.remark}")), sheet, model, r))
                    by_image.setdefault(r.image, out[-1])
        for job in self.jobs:
            for p in job.parts:
                twin = by_image.get(p.image) if p.image else None
                codes = [c for c in (p.code, p.drawing_code) if c]
                if not p.image or twin and {_key(c) for c in codes} <= {_key(c) for c in twin.codes}:
                    continue
                where = f"Part List ของงาน {job.job_no}"
                if twin:
                    out.append(replace(twin, codes=codes, where=where, model=None, source=None, twin=twin))
                else:
                    out.append(_Row(p.image, codes, p.name, where, ("job", p.image), read_name(p.name),
                                    even=_even(p.qty_per_set)))
        for row in out:
            row.items = [i for i in map(self.item_of, row.codes) if i is not None]
            row.side = self._part(row.codes[0]).side if row.codes else ""
            row.fits = bool(row.codes) and all(compare(read_name(i.name), row.said) >= WEAK for i in row.items)
        return out

    @cached_property
    def _by_key(self) -> dict[str, list[_Row]]:
        out: dict[str, list[_Row]] = {}
        for row in self.rows:
            for key in dict.fromkeys(_key(c) for c in row.codes):
                out.setdefault(key, []).append(row)
        return out

    @cached_property
    def _by_number(self) -> dict[str, list[_Row]]:
        out: dict[str, list[_Row]] = {}
        for row in self.rows:
            for number in _numbers(row):
                out.setdefault(number, []).append(row)
        return out

    def _read_photos(self) -> None:
        """The rows with the same photo find each other."""
        if self._photos_read:
            return
        self._photos_read = True
        shown = self.hashes.read([(r.image, r.name) for r in self.rows])
        photos: list[tuple] = []  # (hash, its rows)
        for row in self.rows:
            value = shown.get(row.image)
            if value is not None:
                row.photo = next((rows for v, rows in photos if _same_photo(v, value)), None)
                if row.photo is None:
                    row.photo = []
                    photos.append((value, row.photo))
                row.photo.append(row)
