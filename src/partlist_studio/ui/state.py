"""Shared application state and persisted settings."""

from __future__ import annotations

import json
import math
import secrets
import shutil
import socket
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QObject, QSettings, QStandardPaths, QTimer, Signal

from ..core import access, fileio
from ..core.access import Perm
from ..core.audit import AuditLog
from ..core.users import UserStore
from ..core import stock as stock_mod
from ..core.cad_fix import GAP_TOL
from ..core.catalog import Catalog, code_finder
from ..core.company_files import ModelBOM
from ..core import cycle_count, express_out, joining, shelf as shelf_mod
from ..core.cycle_count import CountBook
from ..core.digits import arabic, load_json
from ..core.dwg_io import DEFAULT_DENSITIES, DrawingData, find_converter
from ..core.laser import CutQueue, FlatLibrary, LaserParams
from ..core.models import PartList
from ..core.movements import DOC_TYPES, OUT_TYPES, ST_CANCELLED, ST_DRAFT, ST_POSTED, Ledger, StockDoc
from ..core.production import (
    CLOSED,
    DONE,
    STEPS,
    Job,
    JobPart,
    RawUse,
    Uncount,
    cancelled_counts,
    hand_over,
    mark_document,
    take_off,
    unmark_document,
)
from ..core.purchasing import RequestBook, note_seen
from ..core.replenish import ReplenishParams
from ..core.shelf import AlreadyDone, Clash, NotSaved, Shelf, key_of, kind_of
from ..core.stock import RequirementLine, StockItem, StockList, _key
from ..core.xref import CodeXref

MANUAL_SOURCE = "เพิ่มเอง"
MOVED_SOURCE = "รับเข้าในโปรแกรม"  # items first received by a document (FR/RR) that no source had

# settings that are the same on every PC that shares the data (the rest belongs to each PC)
SHARED_SETTINGS = ("stock/replenish", "laser/params", "laser/custom_sheets", "dwg/densities", "dwg/default_thickness",
                   "match/nearest", "express/warehouse", "express/department", "express/outbox_minmax")
# which signals tell that a section of the data (core/shelf.py) changed
SECTIONS = {"stock": ("stock_changed",), "ledger": ("ledger_changed",), "jobs": ("jobs_changed",), "models": ("models_changed",),
            "xref": ("xref_changed", "stock_changed"), "raw": ("raw_changed",), "laser": ("laser_changed",),
            "catalog": ("catalog_changed",), "orders": ("orders_changed",), "mobile": ("mobile_changed",),
            "settings": ("settings_changed",)}
RING_BYTES = 20_000_000  # changes kept for the other PCs; one that is further behind takes everything again
KEEP_OPS, KEEP_ANSWERS, MAX_ANSWER = 2000, 300, 8000
FREE_COMMANDS = frozenset({"number"})  # commands that need nothing saved before (PcLink.do does not commit first)
MAX_LOG_VALUE = 20_000  # of before / after in one line of the audit log from another PC
LOG_AT_MAIN = frozenset({"stock.count", "doc.post", "doc.cancel", "doc.express_no"})  # written where they are done
# what a joined PC may tell the audit log: action, or 'group.' -> (one of these rights, one of these records changed with it)
LOG_FROM_PCS: dict[str, tuple[tuple[Perm, ...], tuple[str, ...]]] = {
    "pr.": ((Perm.DOC_DRAFT,), ()),
    "stock.": ((Perm.STOCK_SOURCES, Perm.STOCK_PARAMS, Perm.PLAN, Perm.DOC_DRAFT), ("item", "source", "stock", "slot")),
    "doc.delete_draft": ((Perm.DOC_DRAFT, Perm.DOC_DELETE_DRAFT), ()),
    "doc.rekey": ((Perm.EXPRESS_KEY,), ()),
    "bot.run_start": ((Perm.EXPRESS_KEY,), ()),
    "bot.run_end": ((Perm.EXPRESS_KEY,), ()),
    "setting.change": ((Perm.SETTINGS_ADMIN, Perm.USERS), ()),
    "program.update": ((Perm.DOC_DRAFT, Perm.SETTINGS_ADMIN), ()),
    "program.update_failed": ((Perm.DOC_DRAFT, Perm.SETTINGS_ADMIN), ()),
    "program.auto_update": ((Perm.DOC_DRAFT, Perm.SETTINGS_ADMIN), ()),
}
MOBILE_KINDS = shelf_mod.MOBILE_KINDS
KIND_SECTIONS = {"item": ("stock",), "source": ("stock",), "stock": ("stock",), "doc": ("ledger",), "move": ("ledger",), "no": ("ledger",),
                 "job": ("jobs",), "part": ("jobs",), "log": ("jobs",), "model": ("models",), "xref": ("xref",), "raw": ("raw",),
                 "flat": ("laser",), "cut": ("laser",), "cutno": ("laser",), "group": ("catalog",), "slot": ("catalog",),
                 "count": ("catalog",), "plan": ("catalog",), "req": ("orders",), "reqno": ("orders",), "set": ("settings",),
                 "inbox": ("mobile",), "device": ("mobile",), "rack": ("mobile",), "photo": ("mobile",)}
OFFLINE = "ติดต่อเครื่องหลักไม่ได้ – ดูได้อย่างเดียว ยังไม่ได้บันทึก"
DISK = "บันทึกลงดิสก์ไม่ได้ – ยังไม่ได้บันทึก หน้าจอแสดงค่าที่บันทึกไว้ล่าสุดแล้ว"


class Settings:
    def __init__(self):
        self.q = QSettings()
        self.others: dict[str, str | None] | None = None  # on a joined PC: the shared settings of the main PC
        self.on_shared: Callable[[], None] | None = None  # a shared one was changed here

    def get(self, key: str, default: str = "") -> str:
        if self.others is not None and key in SHARED_SETTINGS:
            value = self.others.get(key)
            return default if value is None else str(value)
        value = self.q.value(key, default)
        return "" if value is None else str(value)

    def set(self, key: str, value) -> None:
        if key not in SHARED_SETTINGS:
            self.q.setValue(key, value)
            return
        before = self.shared_values()[key]
        if self.others is not None:
            self.others[key] = "" if value is None else str(value)
        else:
            self.q.setValue(key, value)
        if self.on_shared is not None and before != self.shared_values()[key]:
            self.on_shared()

    def shared_values(self) -> dict[str, str | None]:
        """The settings every PC uses the same (None: not set, the program's own default)."""
        if self.others is not None:
            return {k: self.others.get(k) for k in SHARED_SETTINGS}
        return {k: str(self.q.value(k, "") or "") if self.q.contains(k) else None for k in SHARED_SETTINGS}

    def take_shared(self, values: dict[str, str | None]) -> None:
        for k, v in values.items():
            if k not in SHARED_SETTINGS:
                continue
            if self.others is not None:
                self.others[k] = v
            elif v is None:
                self.q.remove(k)
            elif self.shared_values()[k] != v:
                self.q.setValue(k, v)

    @property
    def densities(self) -> dict[str, float]:
        try:
            data = json.loads(self.get("dwg/densities", ""))
            return {str(k): float(v) for k, v in data.items()} or dict(DEFAULT_DENSITIES)
        except (ValueError, TypeError, AttributeError):
            return dict(DEFAULT_DENSITIES)

    @densities.setter
    def densities(self, value: dict[str, float]) -> None:
        self.set("dwg/densities", json.dumps(value))

    def converter(self):
        return find_converter(self.get("dwg/converter_path"))

    @property
    def default_thickness(self) -> float:
        """mm for flat patterns whose drawing gives no thickness (0 = none)."""
        try:
            return max(0.0, float(self.get("dwg/default_thickness", "0") or 0))
        except ValueError:
            return 0.0

    @default_thickness.setter
    def default_thickness(self, value: float) -> None:
        self.set("dwg/default_thickness", f"{float(value):g}")

    @property
    def thickness_mode(self) -> str:
        """"drawing" = as written in the drawing, "fixed" = the default thickness for every plate part."""
        return "fixed" if self.get("dwg/thickness_mode") == "fixed" else "drawing"

    @thickness_mode.setter
    def thickness_mode(self, value: str) -> None:
        self.set("dwg/thickness_mode", value)

    @property
    def auto_fix(self) -> bool:
        """Repair the cut lines while importing (gaps, overshoots, lines drawn twice, bend lines, letters)."""
        return self.get("dwg/auto_fix", "1") != "0"

    @auto_fix.setter
    def auto_fix(self, value: bool) -> None:
        self.set("dwg/auto_fix", "1" if value else "0")

    @property
    def gap_tol(self) -> float:
        """mm: loose ends of cut lines closer than this are joined."""
        try:
            return min(5.0, max(0.05, float(self.get("dwg/gap_tol", "") or GAP_TOL)))
        except ValueError:
            return GAP_TOL

    @gap_tol.setter
    def gap_tol(self, value: float) -> None:
        self.set("dwg/gap_tol", f"{float(value):g}")

    @property
    def replenish(self) -> ReplenishParams:
        p = ReplenishParams()
        try:
            data = json.loads(self.get("stock/replenish", "") or "{}")
        except ValueError:
            data = {}
        for k, v in data.items() if isinstance(data, dict) else ():
            if k in p.__dataclass_fields__:
                try:
                    setattr(p, k, float(v) if k != "history_days" else int(v))
                except (TypeError, ValueError, OverflowError):
                    pass  # this one stays as the program has it
        return p

    @replenish.setter
    def replenish(self, p: ReplenishParams) -> None:
        self.set("stock/replenish", json.dumps(p.__dict__))

    @property
    def laser(self) -> LaserParams:
        try:
            return LaserParams.from_dict(json.loads(self.get("laser/params", "") or "{}"))
        except (ValueError, TypeError, AttributeError):  # no setting may keep the window from opening
            return LaserParams()

    @laser.setter
    def laser(self, p: LaserParams) -> None:
        self.set("laser/params", json.dumps(p.to_dict(), ensure_ascii=False))

    @property
    def custom_sheets(self) -> list[tuple[float, float, float, str]]:
        """Sheet sizes added by hand for the cutting plan: (width, length, thickness 0 = every thickness, note)."""
        try:
            rows = json.loads(self.get("laser/custom_sheets", "") or "[]")
            return [(float(w), float(h), float(t), str(n)) for w, h, t, n in rows]
        except (ValueError, TypeError):
            return []

    @custom_sheets.setter
    def custom_sheets(self, rows: list) -> None:
        self.set("laser/custom_sheets", json.dumps([list(r) for r in rows], ensure_ascii=False))


_FILL_EXTRA = ("width_mm", "length_mm", "count_code", "category_name", "item_kind")


def _fill_item(item: StockItem, other: StockItem) -> bool:
    """What `item` lacks of the master data (material, thickness, plate size, stock-count code) from `other`. True:
    something was filled in."""
    before = item.material, item.spec, len(item.extra)
    if not item.material and other.material:
        item.material = other.material
    if not item.spec and other.spec:
        item.spec = other.spec
    for key in _FILL_EXTRA:
        if key in other.extra and key not in item.extra:
            item.extra[key] = other.extra[key]
    return before != (item.material, item.spec, len(item.extra))


class AppState(QObject):
    partlist_changed = Signal()  # rows or job info changed
    partlist_replaced = Signal()  # a different document was opened
    stock_changed = Signal()
    requirements_changed = Signal()
    models_changed = Signal()
    xref_changed = Signal()
    jobs_changed = Signal()
    ledger_changed = Signal()
    laser_changed = Signal()  # flat pattern library or cut programs changed
    catalog_changed = Signal()  # assembly groups / shelf locations set by hand
    actor_changed = Signal()  # someone signed in / out
    orders_changed = Signal()  # ใบขอซื้อ, or the POs / the movements of Express were read again
    went_low = Signal(list)  # a saved document took these items (codes) below their Min
    raw_changed = Signal()  # วัตถุดิบต่อชิ้น
    settings_changed = Signal()  # a shared setting (on any PC)
    mobile_changed = Signal()  # what the phones sent, the phones, the map, the photos
    link_changed = Signal()  # role of this PC, connection to the main PC
    message = Signal(str)

    def __init__(self, data_dir: str | Path | None = None):
        super().__init__()
        self.settings = Settings()
        self.partlist = PartList()
        self.stock = StockList()  # merged view of the active stock sources
        self.stock_sources: dict[str, StockList] = {}
        self.active_sources: list[str] = []
        self.models: list[ModelBOM] = []
        self.xref = CodeXref()
        self.ledger = Ledger()
        self.jobs: list[Job] = []
        self.raw_uses: list[RawUse] = []
        self.flats = FlatLibrary()  # คลังรูปคลี่: flat pattern of every part code from the drawings
        self.cut_queue = CutQueue()  # laser cut programs
        self.catalog = Catalog()  # assembly group and shelf location set by hand per code
        self.counts = CountBook()  # ทยอยนับสต็อก: when each item was counted last, the list of today
        self.requests = RequestBook()  # ใบขอซื้อ made here
        self.po_data = None  # the POs of Express (core/express_po.PoData), read in the background - never saved
        self.move_data = None  # what moved in Express and when (core/express_moves.MoveData), read with them
        self.requirements: list[RequirementLine] = []
        self.part_matches: list = []  # (Part, part_match.PartMatch) of the last material check
        self.drawing_cache: dict[str, DrawingData] = {}
        self.path: str = ""
        self.dirty = False
        self._data_dir = Path(data_dir) if data_dir else None
        self._sharing_vars()
        stock_mod.XREF_LOOKUP = self.xref_lookup
        stock_mod.XREF_ENTRIES = lambda: self.xref.entries
        self._read_role()
        self.settings.others = {} if self.role == "joined" else None
        self.load_library()
        self._start_role()
        self.audit = AuditLog(self.base_dir() / "audit")
        self.users_problem = ""
        try:
            self.users = UserStore.load(self.base_dir() / "users.json")
        except (OSError, ValueError, TypeError) as e:  # a broken users file: view only until IT looks at it
            self.users = UserStore(self.base_dir() / "users.json.unreadable")
            self.users_problem = f"อ่านรายชื่อผู้ใช้ไม่ได้ ({type(e).__name__}) – ใช้ได้แบบดูอย่างเดียว"
        # a joined PC only looks until the main PC said who is there and what this PC may do
        self.actor = access.VIEWER if (self.users.active or self.users_problem or self.role == "joined") else access.OPEN

    # ---- company data kept between sessions (stock sources, model BOMs, code table) ------------
    def base_dir(self) -> Path:
        """This PC's own folder, whatever it shares."""
        if self._data_dir is None:
            self._data_dir = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
        self._data_dir.mkdir(parents=True, exist_ok=True)
        return self._data_dir

    def data_dir(self) -> Path:
        """The folder of the data in use: on a joined PC its copy of the main PC's data, else base_dir()."""
        if self.role != "joined":
            return self.base_dir()
        folder = self.base_dir() / "shared" / self.lib_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def image_dir(self) -> Path:
        path = self.data_dir() / "images"
        path.mkdir(exist_ok=True)
        return path

    def xref_lookup(self, code: str) -> list[str]:
        return self.xref.lookup(code)

    def load_library(self) -> None:
        """Read library.json. A file that cannot be read is set aside and the newest copy is read instead; when no
        copy can be read either, nothing is saved (an empty program must never be written over the company data)."""
        file = self.data_dir() / "library.json"
        self.library_problem = ""
        self._library_load_failed = False
        if not file.is_file():
            self._hook_numbers()
            return
        tries = [file] + fileio.backups(file)
        for i, path in enumerate(tries):
            try:
                self._read_library(load_json(path.read_text(encoding="utf-8")))
            except (ValueError, TypeError, KeyError, AttributeError, OSError) as e:
                if i == 0:
                    try:
                        bad = fileio.set_aside(file)
                    except OSError:
                        bad = file
                    self.library_problem = f"อ่านข้อมูล {file.name} ไม่ได้ ({type(e).__name__}) – เก็บไฟล์เสียไว้ที่ {bad.name}"
                continue
            if i > 0:
                self.library_problem += f" · ใช้สำเนา {path.name} แทน (ข้อมูลหลังสำเนานี้หายไป – ตรวจยอดอีกครั้ง)"
                if self.role != "joined":
                    self._write_alone()
            return
        self._empty_library()
        if self.role == "joined":  # only a copy: the main PC sends everything again
            return
        self._library_load_failed = True
        self.library_problem += " · ไม่มีสำเนาที่อ่านได้ – โปรแกรมจะไม่บันทึกทับจนกว่า IT จะตรวจ"

    def _empty_library(self) -> None:
        self.stock_sources, self.active_sources, self.models = {}, [], []
        self.xref, self.ledger, self.jobs, self.raw_uses = CodeXref(), Ledger(), [], []
        self.flats, self.cut_queue, self.catalog = FlatLibrary(), CutQueue(), Catalog()
        self.counts, self.requests = CountBook(), RequestBook()
        self._hook_numbers()
        self._merge_stock()

    def _read_library(self, data: dict) -> None:
        if not isinstance(data, dict):
            raise TypeError("library.json is not an object")
        self.stock_sources = {k: StockList.from_dict(v) for k, v in data.get("stock_sources", {}).items()}
        self.active_sources = [n for n in data.get("active_sources", []) if n in self.stock_sources]
        self.models = [ModelBOM.from_dict(m) for m in data.get("models", [])]
        self.xref = CodeXref.from_dict(data.get("xref", {}))
        self.ledger = Ledger.from_dict(data.get("ledger", {}))
        self.jobs = [Job.from_dict(j) for j in data.get("jobs", [])]
        self.raw_uses = [RawUse(**{k: v for k, v in r.items() if k in RawUse.__dataclass_fields__})
                         for r in data.get("raw_uses", [])]
        self.flats = FlatLibrary.from_dict(data.get("flats", {}))
        self.cut_queue = CutQueue.from_dict(data.get("cut_queue", {}))
        self.catalog = Catalog.from_dict(data.get("catalog"))
        self.counts = CountBook.from_dict(data.get("counts"))
        self.requests = RequestBook.from_dict(data.get("requests"))
        shared = data.get("shared") if isinstance(data.get("shared"), dict) else {}
        self._read_ops(shared.get("ops"))
        if self.role == "joined":
            self.settings.take_shared(shared.get("settings") or {})
        self._hook_numbers()
        self._merge_stock()

    def save_library(self, strict: tuple[str, ...] = ()) -> None:
        """Everything that changed is saved: written here (this PC alone, or the main one), or sent to the main PC (a
        joined one). NotSaved: nothing was, and the program shows again what is saved. Inside one_save it is saved at the
        end. `strict`: kinds of records nobody may have changed meanwhile ('item', 'move': an import of balances)."""
        self._strict |= set(strict)
        if self._depth:
            self._marked = True
        else:
            self._save()

    def save_mobile(self) -> None:
        """mobile.json changed (MobileService.save): the same way, with the same rules."""
        if self.role == "joined" or self.mobile is None:
            return
        self._mobile_marked = True
        if not self._depth:
            self._save(library=False)

    def _write_alone(self) -> None:
        data = {
            "stock_sources": {k: v.to_dict() for k, v in self.stock_sources.items()},
            "active_sources": self.active_sources,
            "models": [m.to_dict() for m in self.models],
            "xref": self.xref.to_dict(),
            "ledger": self.ledger.to_dict(),
            "jobs": [j.to_dict() for j in self.jobs],
            "raw_uses": [r.__dict__ for r in self.raw_uses],
            "flats": self.flats.to_dict(),
            "cut_queue": self.cut_queue.to_dict(),
            "catalog": self.catalog.to_dict(),
            "counts": self.counts.to_dict(),
            "requests": self.requests.to_dict(),
        }
        if self._ops:
            data["shared"] = {"ops": self._ops_rows()}
        text = json.dumps(data, ensure_ascii=False).replace(', "uid": ""', "")  # names of records are for sharing only
        file = self.data_dir() / "library.json"
        self._keep_copy(file)
        fileio.atomic_write_text(file, text)

    def _keep_copy(self, file: Path) -> None:
        """The first save of a session: keep the last good file, and one copy a day."""
        if not getattr(self, "_backed_up", False) and file.is_file() and file.stat().st_size:
            try:
                shutil.copy2(file, file.with_name(file.name + ".bak"))
                fileio.backup_daily(file)
            except OSError:
                pass
            self._backed_up = True

    def allow_saving_anyway(self) -> None:
        """IT decided to start again from the copy loaded (or empty): saving is allowed again."""
        self._library_load_failed = False
        if self.role == "main" and self.shelf is None:
            self._open_shelf()

    def _merge_stock(self) -> None:
        self.stock = self._merged()

    def _merged(self) -> StockList:
        """One item per code over the active sources, the first source first. A list without balances (the steel
        register, an item list) gives way to a later source that has the balance of the same code, and what one
        of them lacks (material, thickness, plate size, stock-count code) is filled in from the other."""
        kept: dict[str, tuple[StockItem, bool]] = {}
        order: list[str] = []
        for name in self.active_sources:
            if name not in self.stock_sources:
                continue
            source = self.stock_sources[name]
            for item in source.items:
                key = _key(item.code) or "#" + _key(item.name)
                if key not in kept:
                    kept[key] = (item, source.has_quantities)
                    order.append(key)
                    continue
                first, counted = kept[key]
                if not counted and source.has_quantities:
                    self._filled |= _fill_item(item, first)
                    kept[key] = (item, True)
                else:
                    self._filled |= _fill_item(first, item)
        items = [kept[k][0] for k in order]
        return StockList(items=items, source=" + ".join(self.active_sources),
                         has_quantities=all(self.stock_sources[n].has_quantities for n in self.active_sources if n in self.stock_sources))

    def rebuild_stock(self, strict: tuple[str, ...] = ()) -> None:
        self._merge_stock()
        self.save_library(strict)
        self._say("stock")

    def add_stock_source(self, name: str, stock: StockList, activate: bool = True) -> None:
        name = arabic(name)  # a file name
        self.stock_sources[name] = stock
        if activate and name not in self.active_sources:
            self.active_sources.append(name)
        self.rebuild_stock(("item", "move"))  # new balances: not over a document saved on another PC meanwhile

    def remove_stock_source(self, name: str) -> None:
        self.stock_sources.pop(name, None)
        self.active_sources = [n for n in self.active_sources if n != name]
        self.rebuild_stock(("item", "move"))

    def set_source_active(self, name: str, active: bool) -> None:
        if active and name not in self.active_sources:
            self.active_sources.append(name)
        elif not active:
            self.active_sources = [n for n in self.active_sources if n != name]
        self.rebuild_stock()

    def add_manual_item(self) -> StockItem:
        source = self.stock_sources.setdefault(MANUAL_SOURCE, StockList(source=MANUAL_SOURCE))
        item = StockItem()
        source.items.append(item)
        if MANUAL_SOURCE not in self.active_sources:
            self.active_sources.append(MANUAL_SOURCE)
        self.rebuild_stock()
        return item

    def remove_items(self, items: list[StockItem]) -> None:
        ids = {id(i) for i in items}
        for source in self.stock_sources.values():
            source.items = [i for i in source.items if id(i) not in ids]
        self.rebuild_stock()

    def set_models(self, models: list[ModelBOM], replace_same_name: bool = True) -> None:
        names = {m.name for m in models}
        self.models = [m for m in self.models if not (replace_same_name and m.name in names)] + models
        self.save_library()
        self._say("models")

    def set_xref(self, xref: CodeXref) -> None:
        self.xref = xref
        self.save_library()
        self._say("xref")

    # ---- Express item list, documents, jobs ------------------------------------------------------
    def express_stock(self) -> StockList | None:
        """The Express item list (STMASR0200 / 4.สินค้า export) with the most RRS codes."""
        express = [s for n, s in self.stock_sources.items() if n.startswith("Express")]
        if not express:
            return None
        return max(express, key=lambda s: sum(1 for i in s.items if i.code.upper().startswith("RRS")))

    # ---- who is using the program ------------------------------------------------------------
    @property
    def signin_on(self) -> bool:
        return self.users.active or bool(self.users_problem)

    @property
    def now_acting(self) -> access.Actor:
        """Who the work is done for: the person of another PC or phone while its command runs, else who is signed in."""
        return self._acting or self.actor

    def can(self, perm: Perm) -> bool:
        if self.role == "joined" and perm not in (Perm.VIEW, Perm.EXPORT_COST) and not (self.link and self.link.online):
            return False  # without the main PC everything can be seen and nothing changed
        return access.can(self.now_acting, perm)

    def require(self, perm: Perm) -> None:
        if not self.can(perm):
            if self.role == "joined" and access.can(self.now_acting, perm):
                raise NotSaved(self._why_offline())
            raise access.AccessDenied(perm, self.now_acting)

    def set_actor(self, actor: access.Actor) -> None:
        old = self.actor
        self.actor = actor
        if old.id != actor.id and self.role != "joined":  # there the main PC writes who signs in
            self.log("user.sign_in" if actor.kind == "pc" and actor.id != "viewer" else "user.sign_out", "user",
                     actor.id if actor.id != "viewer" else old.id)
        self.actor_changed.emit()

    def log(self, action: str, obj_type: str = "", obj_id: str = "", before=None, after=None, reason: str = "",
            source: str = "pc", actor: access.Actor | None = None) -> None:
        """One line in the audit log (never fails the work when the disk does). It is written when what it tells about
        is saved, and only by the main PC."""
        if self.role == "joined":
            self._logs.append({"action": action, "type": obj_type, "id": obj_id, "before": before, "after": after, "reason": reason,
                               "source": source})
            self._later(())
            return
        self._logs.append((actor or self.now_acting, action, obj_type, obj_id, before, after, reason, source, self._host))
        if not self._depth:
            self._write_logs()

    def _write_logs(self) -> None:
        lines, self._logs = self._logs, []
        for actor, action, obj_type, obj_id, before, after, reason, source, host in lines:
            try:
                self.audit.append(actor, action, obj_type, obj_id, before, after, reason, source, host=host)
            except OSError:
                pass

    def who(self) -> str:
        actor = self.now_acting
        return actor.name if actor.kind != "open" else ""

    # ---- stock documents ---------------------------------------------------------------------------------------------
    def post_doc(self, doc: StockDoc, actor: access.Actor | None = None) -> list[str]:
        """Save a stock document: balances change and the movements are recorded. The pages and the phones use
        post_job_doc, which also counts it on its job and saves both at once."""
        if self.role == "joined":
            return self.post_job_doc(doc, actor)
        actor = actor or self.now_acting
        access.require(actor, Perm.DOC_POST_AJ if doc.doc_type == "AJ" else Perm.DOC_POST)
        new_items = self.stock_sources.setdefault(MOVED_SOURCE, StockList(source=MOVED_SOURCE))
        if doc not in self.ledger.docs:
            if not doc.doc_no:
                doc.doc_no = self.ledger.next_no(doc.doc_type, doc.date)
            self.ledger.docs.append(doc)
        find = code_finder(self.stock)
        above = {i.code: i for i in (find(ln.code) for ln in doc.lines) if i is not None and i.min_qty and i.on_hand >= i.min_qty}
        note_seen(doc, self.po_data)
        warnings = self.ledger.post(doc, self.stock, new_items)
        low = [code for code, i in above.items() if i.on_hand < i.min_qty]
        if doc.status == ST_POSTED:
            doc.posted_by = actor.name if actor.kind != "open" else ""
            self.log("doc.post", "doc", doc.doc_no, after={"type": doc.doc_type, "lines": [
                {"code": ln.code, "qty": ln.qty} for ln in doc.lines]}, actor=actor)
        if new_items.items and MOVED_SOURCE not in self.active_sources:
            self.active_sources.append(MOVED_SOURCE)
        if not new_items.items:
            self.stock_sources.pop(MOVED_SOURCE, None)
        self._low = low
        self.rebuild_stock()
        self._say("ledger")
        if low:
            self._after(lambda: self.went_low.emit(low))
        return warnings

    def _job_of(self, doc: StockDoc) -> Job | None:
        return next((j for j in self.jobs if j.job_no == doc.job), None) if doc.job else None

    def post_job_doc(self, doc: StockDoc, actor: access.Actor | None = None) -> list[str]:
        """Save a draft: balances, movements and what its job has issued / received, in one write. Returns warnings.
        AlreadyDone when somebody saved or cancelled it before: nothing happens twice."""
        if self.role == "joined":
            return self._post_there(doc)
        if doc.status != ST_DRAFT:
            raise AlreadyDone.of(doc)
        access.require(actor or self.now_acting, Perm.DOC_POST_AJ if doc.doc_type == "AJ" else Perm.DOC_POST)
        with self.one_save():
            warnings = self.post_doc(doc, actor)
            job = self._job_of(doc)
            if job is not None:
                mark_document(job, doc)
                self.save_jobs()
        return warnings

    def _content_of(self, doc_no: str) -> str:
        """A mark of the content of a saved document, the same on every PC that has the same one."""
        return shelf_mod.record_hash(shelf_mod.cut_place(self.shelf.truth[key_of("doc", doc_no)])[0])

    def _post_there(self, doc: StockDoc) -> list[str]:
        """On a joined PC: the main one saves it. A document it does not know yet goes with the command, so that a refused
        one leaves nothing behind."""
        if doc.status != ST_DRAFT:
            raise AlreadyDone.of(doc)
        known = doc.doc_no and self.shelf is not None and key_of("doc", doc.doc_no) in self.shelf.truth
        if known:
            content = doc.to_dict()
            self.save_now()  # what was typed in it goes first; the answer may bring what others typed in it
            if doc.status != ST_DRAFT:
                raise AlreadyDone.of(doc)
            if doc.to_dict() != content:
                raise NotSaved(clashes=[Clash(key_of("doc", doc.doc_no), what=f"ร่าง {doc.doc_no}")])
        find = code_finder(self.stock)
        items = [i for i in (find(ln.code) for ln in doc.lines) if i is not None]
        args = {"expect": {i.code: i.on_hand for i in items if i.code}}
        if known:
            args["doc"], args["seen"] = doc.doc_no, self._content_of(doc.doc_no)
        else:
            self.ledger.docs = [d for d in self.ledger.docs if d is not doc]
            args["new"] = doc.to_dict()
        answer = self._ask("doc.post", **args)
        saved = self.ledger.find(answer.get("doc_no") or doc.doc_no)
        if saved is not None and saved is not doc:  # the window that made it goes on with the same document
            doc.__dict__.update(saved.__dict__)
            self.ledger.docs = [doc if d is saved else d for d in self.ledger.docs]
        self._later(("stock", "ledger", "jobs"))
        if answer.get("low"):
            self.went_low.emit(list(answer["low"]))
        return list(answer.get("warnings") or [])

    def doc_of_origin(self, origin: str) -> StockDoc | None:
        """The document made from this ('inbox:<id>'), so that it is not made again."""
        return next((d for d in self.ledger.docs if origin and d.origin == origin), None)

    def cancel_doc(self, doc: StockDoc, reason: str = "", actor: access.Actor | None = None) -> list[Uncount]:
        """Cancel a saved document: its stock comes back, and what it had added to issued / received of its job is taken
        back (returned, row by row). One already keyed / numbered in Express needs the right to do so and is marked to be
        cancelled in Express too."""
        if self.role == "joined":
            answer = self._ask("doc.cancel", doc=doc.doc_no, reason=reason)
            self._later(("stock", "ledger", "jobs"))
            return [Uncount(**r) for r in answer.get("uncounted") or []]
        if doc.status == ST_CANCELLED:
            raise AlreadyDone.of(doc)
        actor = actor or self.now_acting
        in_express = bool(doc.express_no or doc.keyed_at)
        access.require(actor, Perm.DOC_CANCEL_KEYED if in_express else Perm.DOC_CANCEL)
        rows: list[Uncount] = []
        with self.one_save():
            job = self._job_of(doc) if doc.status == ST_POSTED else None
            self.ledger.cancel(doc, self.stock)
            if job is not None:
                rows = unmark_document(job, doc, self.ledger.docs)
            doc.cancelled_by, doc.cancel_reason = actor.name if actor.kind != "open" else "", reason
            doc.cancelled_at = datetime.now().isoformat(timespec="seconds")
            doc.void_in_express = in_express
            after = {**({"express_no": doc.express_no} if in_express else {}), **({"job": job.job_no, "taken_back": [
                {"code": r.code, "field": r.field, "qty": r.qty} for r in rows]} if rows else {})}
            self.log("doc.cancel", "doc", doc.doc_no, after=after or None, reason=reason, actor=actor)
            self.rebuild_stock()
            self._say("ledger")
            if rows:
                self._say("jobs")
        return rows

    def cancelled_counts(self) -> list[Uncount]:
        """Jobs whose issued / received still count a document cancelled earlier: to show, nothing is changed."""
        return cancelled_counts(self.jobs, self.ledger.docs)

    def undo_cancelled(self, rows: list[Uncount], actor: access.Actor | None = None) -> int:
        """Take those the person looked at and chose (rows of cancelled_counts) off the jobs, all or none: NotSaved when
        one of the numbers moved since. Returns how many."""
        if not rows:
            return 0
        if self.role == "joined":
            answer = self._ask("doc.undo_cancelled", rows=[r.__dict__ for r in rows])
            self._later(("jobs",))
            return int(answer.get("done") or 0)
        access.require(actor or self.now_acting, Perm.DOC_CANCEL)
        now = self.cancelled_counts()
        clashes = [Clash(key_of("job", r.job_no), r.field, r.after, r.now, what=f"งาน {r.job_no} {r.code or r.name}")
                   for r in rows if r not in now]
        if clashes:
            raise NotSaved("ยอดในใบงานเพิ่งเปลี่ยน – ตรวจรายการใหม่แล้วทำอีกครั้ง", clashes)
        left = {(r.job_no, r.doc_no) for r in now if r not in rows}
        with self.one_save():
            for no in dict.fromkeys(r.job_no for r in rows):
                job = next(j for j in self.jobs if j.job_no == no)
                mine = [r for r in now if r.job_no == no and r in rows]
                before = [getattr(job.parts[r.at], r.field) for r in mine]
                take_off(job, mine)
                self.log("job.undo_cancelled", "job", no, actor=actor,
                         before=[{"doc": r.doc_no, "code": r.code, "field": r.field, "qty": n} for r, n in zip(mine, before)],
                         after=[{"doc": r.doc_no, "code": r.code, "field": r.field, "qty": getattr(job.parts[r.at], r.field)}
                                for r in mine])
                done = {r.doc_no for r in mine}
                for d in self.ledger.docs:
                    if d.doc_no in done and d.job == no and d.status == ST_CANCELLED and (no, d.doc_no) not in left:
                        d.marked = []  # nothing of it is left on the job
                hand_over(job, self.ledger.docs)
            self.save_jobs()
        return len(rows)

    def set_express_no(self, doc: StockDoc, number: str, source: str = "pc", actor: access.Actor | None = None,
                       seen: str | None = None) -> bool:
        """The one way an Express number is set or changed (the outbox, the bot, a file, the เบิก / รับ page). The caller
        saves (on a joined PC the main one has saved it when this returns). `seen`: the number the person looked at -
        NotSaved when somebody gave it another one since."""
        actor = actor or self.now_acting
        if self.role == "joined":
            self.require(Perm.EXPRESS_NUMBER)
        else:
            access.require(actor, Perm.EXPRESS_NUMBER)
        number = (number or "").strip().upper()
        if doc.status == ST_CANCELLED:
            raise ValueError(f"{doc.doc_no} ยกเลิกแล้ว – ใส่เลขที่ Express ไม่ได้")
        if number == doc.express_no:
            return False
        if seen is not None and seen != doc.express_no and self.role != "alone":
            by, when = self._touched(key_of("doc", doc.doc_no))
            raise NotSaved(clashes=[Clash(key_of("doc", doc.doc_no), "express_no", number, doc.express_no, by=by, when=when,
                                          what=f"เลขที่ Express ของ {doc.doc_no}")])
        if self.role == "joined":
            answer = self._ask("doc.express_no", numbers={doc.doc_no: {"number": number, "was": doc.express_no}}, source=source)
            self._later(("ledger",))
            return bool(answer.get("changed"))
        before = doc.express_no
        express_out.apply_express_numbers(self.ledger, {doc.doc_no: number}, allow_clear=True)
        doc.express_no_by = actor.name if actor.kind != "open" else ""
        doc.express_no_at = datetime.now().isoformat(timespec="seconds")
        self.log("doc.express_no", "doc", doc.doc_no, {"express_no": before}, {"express_no": number}, source=source, actor=actor)
        return True

    def void_done(self, docs: list[StockDoc], actor: access.Actor | None = None) -> int:
        """Documents cancelled here after they were keyed are cancelled in Express too now. Returns how many (all saved)."""
        docs = [d for d in docs if d.void_in_express]
        if self.role == "joined":
            self.require(Perm.DOC_CANCEL_KEYED)
            done = self._ask("doc.void_done", docs=[d.doc_no for d in docs]).get("done") if docs else 0
            self._later(("ledger",))
            return int(done or 0)
        access.require(actor or self.now_acting, Perm.DOC_CANCEL_KEYED)
        with self.one_save():
            for d in docs:
                d.void_in_express = False
                self.log("doc.void_in_express_done", "doc", d.doc_no, after={"express_no": d.express_no}, actor=actor)
            self.save_library()
            self._say("ledger")
        return len(docs)

    # ---- work on a job, counts, numbers --------------------------------------------------------------------------------
    def record_parts(self, job: Job, rows: list[tuple[JobPart, str, float]], note: str = "", by: str = "",
                     actor: access.Actor | None = None, seen: list[float] | None = None) -> list[float]:
        """Pieces through a step, [(part, step, quantity)] (step 'เสร็จ' = all steps left). What is waiting now counts, not
        what the screen showed - but a number typed over another one (`seen`, for every row) is only for that one: NotSaved
        when it moved. Returns the pieces taken of every row."""
        return self._work("job.record", job, rows, note, by, actor, seen)

    def scrap_parts(self, job: Job, rows: list[tuple[JobPart, str, float]], reason: str = "", by: str = "",
                    actor: access.Actor | None = None) -> list[float]:
        """Pieces spoiled at a step. Returns the pieces taken of every row."""
        return self._work("job.scrap", job, rows, reason, by, actor)

    def _work(self, name: str, job: Job, rows: list, note: str, by: str, actor: access.Actor | None,
              seen: list[float] | None = None) -> list[float]:
        clashes = [Clash(key_of("part", job.job_no, p.uid), f"done.{step}", before + qty, p.done_at(step),
                         what=f"งาน {job.job_no} {p.code} · {step}")
                   for (p, step, qty), before in zip(rows, seen or ()) if before is not None and p.done_at(step) != before]
        if clashes:
            raise NotSaved(clashes=clashes)
        if self.role == "joined":
            answer = self._ask(name, job=job.job_no, note=note, rows=[
                {"uid": p.uid, "code": p.code, "step": step, "qty": qty} | ({"seen": seen[i]} if seen else {})
                for i, (p, step, qty) in enumerate(rows)])
            self._later(("jobs",))
            return [float(x) for x in answer.get("taken") or []]
        if actor is not None and not (access.can(actor, Perm.PRODUCTION_RECORD) or access.can(actor, Perm.PLAN)):
            raise access.AccessDenied(Perm.PRODUCTION_RECORD, actor)
        do = job.record if name == "job.record" else job.scrap
        with self.one_save():
            taken = [do(part, step, qty, note, by) for part, step, qty in rows]
            self.save_jobs()
        return taken

    def save_counts(self, rows: list[tuple[str, float, float | None]], by: str = "", actor: access.Actor | None = None) -> dict:
        """Counted stock, [(code, counted, the balance the person looked at)]: all or nothing - NotSaved when one of the
        balances moved. An AJ for what differs, saved, or a draft for accounting when this person may not adjust; every
        count is remembered. Answers {"doc_no", "posted", "lines" (that differ), "count"}."""
        if self.role == "joined":
            answer = self._ask("count.save", rows=[{"code": c, "counted": n, "seen": seen} for c, n, seen in rows])
            self._later(("stock", "ledger", "catalog"))
            return answer
        person = actor or self.now_acting
        if actor is not None:
            access.require(actor, Perm.DOC_DRAFT)
        find, good, clashes = code_finder(self.stock), [], []
        for code, counted, seen in rows:
            item = find(code)
            if item is None:
                clashes.append(Clash(key_of("item", code), why="gone", what=code))
            elif seen is not None and abs(float(seen) - item.on_hand) > 1e-3:
                clashes.append(Clash(key_of("item", item.code), "on_hand", float(counted), item.on_hand, what=f"ยอด {item.code}"))
            else:
                good.append((item, float(counted), item.on_hand))
        if clashes:
            raise NotSaved(clashes=clashes)
        doc = cycle_count.adjustment([(item, n) for item, n, _seen in good], by)
        posted = False
        with self.one_save():
            for item, n, before in good:
                self.counts.record(item.code, n, before, by or "คอม")
            if doc is not None:
                for ln in doc.lines:
                    ln.warehouse = self.settings.get("express/warehouse", "01") or "01"
                doc.created_by = by
                if access.can(person, Perm.DOC_POST_AJ):
                    self.post_job_doc(doc, person)
                    posted = True
                else:
                    doc.doc_no = self.ledger.next_no(doc.doc_type, doc.date)
                    self.ledger.docs.append(doc)
            self.log("stock.count", "count", doc.doc_no if doc else "", None, {"items": [
                {"code": item.code, "counted": n, "on_hand": before} for item, n, before in good]}, actor=person)
            self.save_library()
            self._say("ledger", "catalog")
        return {"doc_no": doc.doc_no if doc else "", "posted": posted, "lines": len(doc.lines) if doc else 0, "count": len(good)}

    def number(self, book: str, type: str = "", when: str | None = None) -> str:  # noqa: A002 - as in the command
        """The next number of a book: 'doc' (type PD, OU …), 'pr' ใบขอซื้อ, 'lc' โปรแกรมตัด, 'job'. The main PC gives it."""
        if self.role == "joined":
            return str(self._ask("number", book=book, type=type, date=when or "")["no"])
        if book == "doc":
            return self.ledger.next_no(type, when or None)
        if book == "pr":
            return self.requests.next_no(when or None)
        if book == "lc":
            return self.cut_queue.next_no(when or None)
        if book != "job":
            raise ValueError(f"no such book: {book}")
        used, n = {j.job_no for j in self.jobs}, len(self.jobs) + 1
        while f"JOB-{n:03d}" in used:
            n += 1
        return f"JOB-{n:03d}"

    # ---- one set of data for several PCs ---------------------------------------------------------------------------------
    #
    # role "alone"   as always: this PC reads and writes its own files.
    # role "main"    the only one that writes. The shelf (core/shelf.py) knows what is saved; every save finds what changed,
    #                writes the files, and puts the change in the ring for the other PCs (changes_since, wait_changes).
    # role "joined"  works on a copy in memory (and in data_dir()); a save sends the change through .link, which raises
    #                NotSaved when the main PC refuses it or does not answer. Then the program shows again what is saved.
    # What is chosen is kept in <base_dir>/sharing.json; nothing is there until somebody chose something.
    def _sharing_vars(self) -> None:
        self.role = "alone"
        self.lib_id = ""  # which set of data this is
        self.shelf: Shelf | None = None
        self.link = None  # ui/pc_link.PcLink on a joined PC
        self.mobile = None  # the MobileService, once there is one
        self.refresher = None  # .emit(sections): shows changes of other PCs when nobody is typing (ui/pc_link.Refresher)
        self.editing: Callable[[], bool] | None = None  # a window or a cell is being edited (MainWindow)
        self.rev = ""  # "<boot>:<n>": how new the data is
        self.fresh_at: datetime | None = None  # joined: when the main PC was heard last
        self._boot, self._n = "", 0
        self._ring: deque[tuple[int, dict, str, set, str, int]] = deque()  # n, records, by, sections, when, size
        self._ring_size = 0
        self._news = threading.Condition(threading.RLock())
        self._filled = False  # _merged put something of one list into an item of another
        self._depth, self._marked, self._mobile_marked = 0, False, False
        self._mobile_last = ""
        self._strict: set[str] = set()
        self._acting: access.Actor | None = None
        self._host = ""
        self._logs: list = []
        self.open_request = ""  # a request to the old main PC that nobody knows about, said when this PC went on without it
        self._low: list[str] = []
        self._ops: OrderedDict[str, tuple[float, object]] = OrderedDict()  # done for a phone or another PC: id -> time, answer
        self._said: set[str] = set()  # sections to tell when one_save is through
        self._afterwards: list[Callable[[], None]] = []
        self._pending: set[str] = set()
        self._emitted: set[str] = set()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._tell_now)
        for section, names in SECTIONS.items():
            getattr(self, names[0]).connect(lambda *_a, x=section: self._emitted.add(x))
        self.settings.on_shared = self._setting_changed

    # ---- which role ----
    def _role_file(self) -> Path:
        return self.base_dir() / "sharing.json"

    def _read_role(self) -> None:
        try:
            data = json.loads(self._role_file().read_text(encoding="utf-8"))
            role, lib_id = str(data.get("role") or ""), str(data.get("lib_id") or "")
        except (OSError, ValueError, AttributeError):
            return
        self.lib_id = lib_id if lib_id.isalnum() else ""
        if role in ("main", "joined") and self.lib_id:
            self.role = role

    def _write_role(self) -> None:
        fileio.atomic_write_text(self._role_file(), json.dumps({"role": self.role, "lib_id": self.lib_id}))

    def _start_role(self) -> None:
        if self.role == "main" and not self._library_load_failed:
            self._open_shelf()
        elif self.role == "joined":
            self.shelf, self.rev = Shelf(self), ""
            self.shelf.learn()

    def _open_shelf(self) -> None:
        with self._news:
            self.shelf = Shelf(self)
            self.shelf.learn()
            self._new_boot()

    def _new_boot(self) -> None:
        """What the other PCs have may be anything: they take everything again."""
        self._boot, self._n = secrets.token_hex(4), 0
        self.rev = f"{self._boot}:0"
        self._ring.clear()
        self._ring_size = 0
        self._news.notify_all()

    def start_sharing(self) -> None:
        """This PC becomes the main one: its data is the data of all."""
        if self.role == "joined":
            raise NotSaved("เครื่องนี้ใช้ข้อมูลร่วมกับเครื่องหลักอยู่ – เลิกใช้ร่วมกันก่อน")
        if self._library_load_failed:
            raise NotSaved("อ่านข้อมูลของเครื่องนี้ไม่ได้ – ให้ IT ตรวจก่อนใช้ร่วมกันหลายเครื่อง")
        if self.role == "main" and self.shelf is not None:
            return
        self.role = "main"
        self.lib_id = self.lib_id or secrets.token_hex(8)
        self._write_role()
        self._open_shelf()
        self.link_changed.emit()

    def stop_sharing(self) -> None:
        """Back to one PC; its data stays as it is."""
        if self.role != "main":
            return
        self.save_library()
        with self._news:
            self.role, self.shelf = "alone", None
            self._new_boot()
        self._write_role()
        self.link_changed.emit()

    def join(self, lib_id: str, link=None) -> None:
        """This PC uses the data of the main one from now on (its own files stay as they are, untouched). The data comes
        with take_snapshot; until then the last copy is shown."""
        if not lib_id.isalnum():
            raise ValueError("lib_id")
        self.stop_sharing()
        self.role, self.lib_id, self.link = "joined", lib_id, link
        self._write_role()
        self._reload()

    def leave(self) -> None:
        """No longer together: the data this PC had before is back."""
        if self.role != "joined":
            return
        self.role, self.lib_id, self.link, self.shelf = "alone", "", None, None
        self._write_role()
        self._reload()

    def _reload(self) -> None:
        self.mobile = None  # the pages make a new one for the other folder
        self.settings.others = {} if self.role == "joined" else None
        self._ops.clear()
        self._logs, self._backed_up = [], False
        self._empty_library()
        self.load_library()
        self._start_role()
        self.emit_sections(SECTIONS)
        self.link_changed.emit()

    def take_over(self) -> None:
        """The main PC is broken for good: the copy of this one becomes the data of all, under a new name (the phones and
        the other PCs are paired again). What this PC had before is kept in backups/."""
        if (
            self.role != "joined"
            or self.shelf is None
            or not self.shelf.truth
            or not (self.rev or (self.data_dir() / "library.json").is_file())
        ):
            raise NotSaved("เครื่องนี้ยังไม่มีสำเนาข้อมูลของเครื่องหลัก")
        copy, base, truth = self.data_dir(), self.base_dir(), dict(self.shelf.truth)
        keep = base / "backups" / f"before-takeover-{datetime.now():%Y%m%d-%H%M%S}"
        for name in ("library.json", "mobile/mobile.json", "users.json"):
            if (base / name).is_file():
                (keep / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(base / name, keep / name)
        for name in ("images", "mobile/photos", "mobile/count_samples"):
            if (copy / name).is_dir():
                shutil.copytree(copy / name, base / name, dirs_exist_ok=True)
        try:
            options = load_json((base / "mobile" / "mobile.json").read_text(encoding="utf-8")).get("options") or {}
        except (OSError, ValueError, AttributeError):
            options = {}
        phones = {k: t for k, t in truth.items() if kind_of(k) != "device"}
        (base / "mobile").mkdir(exist_ok=True)
        fileio.atomic_write_texts(
            [
                (base / "library.json", shelf_mod.library_text(truth, base)),
                (base / "mobile" / "mobile.json", shelf_mod.mobile_text(phones, {"options": options})),
            ]
        )
        self.role, self.lib_id, self.link, self.shelf = "main", secrets.token_hex(8), None, None
        self.settings.others = None
        self.settings.take_shared(shelf_mod.settings_of(truth))
        self._write_role()
        self._reload()

    # ---- the phones' data (mobile.json) ----
    def attach_mobile(self, service) -> None:
        """MobileService says it is there: its data is shared too, and what was done for a phone is known after a restart."""
        self.mobile = service
        self._mobile_last = ""
        try:
            ops = load_json(Path(service.path).read_text(encoding="utf-8")).get("ops")
        except (OSError, ValueError, AttributeError):
            ops = None
        self._read_ops(ops)
        if self.shelf is None:
            return
        with self._news:
            if self.role == "joined" and self.rev:  # the main PC sent it before the page was there
                self.shelf.apply({k: t for k, t in self.shelf.truth.items() if kind_of(k) in MOBILE_KINDS}, whole=True)
            else:
                self.shelf.learn(("mobile",))
                if self.role == "main":
                    self._new_boot()

    @property
    def mobile_data(self):
        return self.mobile.data if self.mobile is not None else None

    # ---- telling the pages ----
    def emit_sections(self, sections) -> None:
        """The signals that belong to these sections of the data, each once."""
        for name in dict.fromkeys(n for s in SECTIONS if s in set(sections) for n in SECTIONS[s]):
            getattr(self, name).emit()

    def _say(self, *sections: str) -> None:
        """Changed here: told at once, or when one_save is through."""
        if self._depth:
            self._said |= set(sections)
        elif self._acting is not None and self.role != "alone":
            self._later(sections)  # done for somebody else: not while the person here is typing
        else:
            self.emit_sections(sections)

    def _after(self, fn: Callable[[], None]) -> None:
        self._afterwards.append(fn) if self._depth else fn()

    def _later(self, sections) -> None:
        """Told when the running piece of work is over, unless the page tells it by itself until then."""
        self._pending |= set(sections)
        self._emitted -= set(sections)
        if QCoreApplication.instance() is None:
            self._tell_now()
        elif not self._timer.isActive():
            self._timer.start()

    def _tell_now(self) -> None:
        sections, self._pending = self._pending - self._emitted, set()
        self._emitted.clear()
        if sections:
            self.refresher.emit(sections) if self.refresher is not None else self.emit_sections(sections)
        if self.role == "joined" and self._logs and self.link is not None and self.link.online:
            logs, self._logs = self._logs, []
            try:
                self.link.commit([], logs)
            except NotSaved:
                self._logs = logs + self._logs  # with the next change

    def busy_editing(self) -> bool:
        return bool(self.editing is not None and self.editing())

    def drop_held(self) -> None:
        """Nothing is being edited any more: what other PCs deleted meanwhile goes out of the lists."""
        if self.shelf is not None and self.shelf.held:
            self._later(self.shelf.drop_held())

    # ---- saving ----
    @contextmanager
    def one_save(self, op: str = ""):
        """Several changes that belong together: saved once, at the end - all or nothing. The value of `with` has .answer;
        with `op` (the id of a request) it is kept in the same write, and the request is never done twice."""
        box = SimpleNamespace(answer=None)
        if self._depth:  # inside another one: that one saves
            self._depth += 1
            try:
                yield box
            finally:
                self._depth -= 1
            return
        self._depth, self._marked = 1, False
        try:
            yield box
        except BaseException:
            self._depth = 0
            self._give_up()
            raise
        self._depth = 0
        said, self._said = self._said, set()
        after, self._afterwards = self._afterwards, []
        self._save(library=self._marked, op=op, answer=box.answer)
        if self._acting is not None and self.role != "alone":
            self._later(said)
        else:
            self.emit_sections(said)
        for fn in after:
            fn()

    def _give_up(self) -> None:
        """Something in one_save went wrong: nothing of it is kept. A PC alone has no copy of what was saved: what was
        saved step by step until now is written, as it always was."""
        said, self._said, self._afterwards = self._said, set(), []
        marked, self._marked = self._marked, False
        if self.shelf is not None:
            self._logs, self._mobile_marked, self._strict = [], False, set()
            with self._news:
                self._later(self.shelf.take_back(self.shelf.diff()) | said)
            return
        try:
            self._save(library=marked)
        except OSError:
            pass
        self.emit_sections(said)

    @property
    def in_work(self) -> bool:
        """In the middle of one_save: work of others must wait, or it would become a part of it."""
        return bool(self._depth)

    def save_now(self) -> None:
        """What is pending is saved at once, also inside one_save (PcLink.do, before a command that needs it)."""
        self._save()

    def _save(self, library: bool = True, op: str = "", answer=None, given: tuple | None = None) -> None:
        mobile, self._mobile_marked = self._mobile_marked, False
        strict, self._strict = tuple(sorted(self._strict)), set()
        if self.role == "joined":
            self._send(strict)
        elif self.shelf is None:
            self._save_alone(library, mobile, op, answer)
        else:
            with self._news:
                self._save_main(library, mobile, op, answer, given)

    def _save_alone(self, library: bool, mobile: bool, op: str, answer) -> None:
        if op:
            self._remember(op, answer)
        try:
            if library and not self._library_load_failed:  # it could not be read: no empty program over it
                self._write_alone()
            if mobile:
                fileio.atomic_write_text(self.mobile.path, self._mobile_text())
        except OSError:
            self._ops.pop(op, None)
            raise
        self._write_logs()

    def _mobile_text(self) -> str:
        data = self.mobile.data.to_dict()
        if self._ops:
            data["ops"] = self._ops_rows()
        return json.dumps(data, ensure_ascii=False, indent=1)

    def _save_main(self, library: bool, mobile: bool, op: str, answer, given: tuple | None) -> None:
        shelf = self.shelf
        changes = shelf.diff()
        if any(kind_of(c["k"]) in ("item", "source", "stock") for c in changes) or (given and "stock" in given[2]):
            self._filled = False
            self._merged()  # what the list of the stock fills in by itself belongs to the same change on every PC
            if self._filled:
                changes = [c for c in changes if kind_of(c["k"]) != "item"] + shelf.diff(("item",))
        records = shelf.mine(changes)
        every = {**(given[0] if given else {}), **records}
        kinds = {kind_of(k) for k in every}
        sections = {s for c in kinds for s in KIND_SECTIONS.get(c, ())} | (given[2] if given else set())
        file = self.data_dir() / "library.json"
        library = bool(kinds - MOBILE_KINDS - {"set"}) or library and not file.is_file()
        mobile = self.mobile is not None and (mobile or bool(kinds & MOBILE_KINDS))
        if op:
            self._remember(op, answer)
            library = library or bool(every) and not mobile
        files = []
        if library:
            truth = {k: t for k, t in {**shelf.truth, **records}.items() if t is not None}
            files.append((file, shelf_mod.library_text(truth, self.data_dir(), {"ops": self._ops_rows()} if self._ops else None)))
        text = self._mobile_text() if mobile else ""
        if mobile and text != self._mobile_last:
            Path(self.mobile.path).parent.mkdir(parents=True, exist_ok=True)
            files.append((self.mobile.path, text))
        if files:
            try:
                if library:
                    self._keep_copy(file)
                fileio.atomic_write_texts(files)
            except OSError as e:
                self._ops.pop(op, None)
                self._logs, self._mobile_last = [], ""
                self._later(shelf.take_back(changes))
                if given:
                    self._later(shelf.apply(given[1], whole=True))
                raise NotSaved(DISK) from e
        if mobile:
            self._mobile_last = text
        shelf.accept(records)
        if every:
            self._publish(every, sections)
        self._write_logs()
        if every and self.mobile is not None:
            self.mobile.bump("pc")
        self._later(sections)

    def _send(self, strict: tuple[str, ...]) -> None:
        """The changes of a joined PC go to the main one; what it answers is put in place by the link (take)."""
        shelf = self.shelf
        if shelf is None:
            return
        changes = shelf.diff()
        try:
            if shelf.share_pictures(changes, lambda p: joining.shared_picture(p, self.base_dir(), self.data_dir())):
                changes = shelf.diff()
        except OSError as e:
            self._later(shelf.take_back(changes))
            raise NotSaved(DISK) from e
        if not changes:
            return  # lines of the log alone follow by themselves (_tell_now)
        logs, self._logs = self._logs, []
        records, rev = shelf.mine(changes), self.rev
        try:
            if self.link is None or not self.link.online:
                raise NotSaved(self._why_offline())
            self.link.commit(changes, logs, strict)
        except NotSaved:
            self._later(shelf.take_back(changes))
            raise
        if self.rev == rev:
            shelf.accept(records)
        self._later({s for k in records for s in KIND_SECTIONS.get(kind_of(k), ())})

    def _why_offline(self) -> str:
        return (getattr(self.link, "why_not", "") if self.link is not None else "") or OFFLINE

    def _ask(self, name: str, **args) -> dict:
        """A command only the main PC can do."""
        if self.link is None or not self.link.online:
            raise NotSaved(self._why_offline())
        return self.link.do(name, **args) or {}

    def _setting_changed(self) -> None:
        if self.role != "alone" and self.shelf is not None:
            self.save_library()

    # ---- what was done for phones and other PCs (a request sent again is not done again) ----
    def _remember(self, op: str, answer) -> None:
        try:
            small = len(json.dumps(answer, ensure_ascii=False)) <= MAX_ANSWER
        except (TypeError, ValueError):
            small = False
        self._ops[op] = (round(time.time(), 3), {"answer": answer} if small else None)
        while len(self._ops) > KEEP_OPS:
            self._ops.popitem(last=False)
        if len(self._ops) > KEEP_ANSWERS:
            old = list(self._ops)[-KEEP_ANSWERS - 1]
            self._ops[old] = (self._ops[old][0], None)

    def _ops_rows(self) -> list:
        return [[op, at, kept] for op, (at, kept) in self._ops.items()]

    def _read_ops(self, rows) -> None:
        for row in rows if isinstance(rows, list) else ():
            try:
                op, at, kept = str(row[0]), float(row[1]), row[2]
            except (TypeError, ValueError, IndexError):
                continue
            if op not in self._ops or self._ops[op][1] is None:
                self._ops[op] = (at, kept if isinstance(kept, dict) and "answer" in kept else None)
        self._ops = OrderedDict(sorted(self._ops.items(), key=lambda kv: kv[1][0])[-KEEP_OPS:])

    def op_answer(self, op: str) -> tuple[bool, object]:
        """(done before, its answer - {"ok": True} when only that is still known)."""
        if not op or op not in self._ops:
            return False, None
        kept = self._ops[op][1]
        return True, kept["answer"] if kept is not None else {"ok": True}

    # ---- the main PC: what changed, for the other PCs ----
    def _publish(self, records: dict, sections: set) -> None:
        self._n += 1
        self.rev = f"{self._boot}:{self._n}"
        by = " · ".join(dict.fromkeys(x for x in (self.who(), self._host or socket.gethostname()) if x))
        size = sum(len(k) + len(t or "") for k, t in records.items())
        self._ring.append((self._n, records, by, set(sections), datetime.now().isoformat(timespec="seconds"), size))
        self._ring_size += size
        while self._ring_size > RING_BYTES and len(self._ring) > 1:
            self._ring_size -= self._ring.popleft()[5]
        self._news.notify_all()

    def _behind(self, rev: str) -> int | None:
        """The number of a revision still in the ring; None: that PC takes everything again."""
        boot, _c, n = str(rev or "").partition(":")
        if boot != self._boot or not n.isdigit() or not self._boot:
            return None
        first = self._ring[0][0] - 1 if self._ring else self._n
        return int(n) if first <= int(n) <= self._n else None

    def changes_since(self, rev: str) -> dict:
        """What changed after `rev`: {"rev", "records": {key: text or None}, "by", "sections"}, or {"snapshot": True}. Any
        thread."""
        with self._news:
            n = self._behind(rev) if self.role == "main" else None
            if n is None:
                return {"snapshot": True}
            records: dict[str, str | None] = {}
            sections: set[str] = set()
            by = ""
            for number, changed, who, where, _when, _size in self._ring:
                if number > n:
                    records.update(changed)
                    sections |= where
                    by = who
            return {"rev": self.rev, "records": records, "by": by, "sections": sorted(sections)}

    def wait_changes(self, rev: str, timeout: float = 20.0) -> dict:
        """changes_since, when there is something new or after `timeout` seconds. Any thread but the main one."""
        with self._news:
            self._news.wait_for(lambda: self.rev != rev or self.role != "main", timeout=timeout)
            return self.changes_since(rev)

    def snapshot(self) -> tuple[str, dict[str, str]]:
        """Everything: (rev, key -> record as text). Any thread."""
        with self._news:
            if self.role != "main" or self.shelf is None:
                raise NotSaved("เครื่องนี้ยังไม่ได้เปิดใช้ร่วมกัน")
            return self.rev, dict(self.shelf.truth)

    def _touched(self, key: str) -> tuple[str, str]:
        """(who, when) changed it last, as far as the ring goes back."""
        return next(((by, when) for _n, records, by, _s, when, _z in reversed(self._ring) if key in records), ("", ""))

    # ---- the main PC: work for a phone or another PC (always on the Qt thread) ----
    @contextmanager
    def _as(self, actor: access.Actor | None, host: str):
        before = self._acting, self._host
        self._acting, self._host = actor, host
        try:
            yield
        finally:
            self._acting, self._host = before

    def run_remote(self, op: str, actor: access.Actor | None, fn: Callable[[], object], host: str = ""):
        """fn() for a phone or another PC: once per `op`, saved with its op id in one write, nothing kept when it fails.
        While it runs who(), can() and require() are of `actor`."""
        done, answer = self.op_answer(op)
        if done:
            return answer
        if self.shelf is not None:
            self.save_library()  # what was typed here and is not saved yet: not mixed with the work of others
        with self._as(actor, host), self.one_save(op) as box:
            box.answer = fn()
        return box.answer

    def commit_remote(
        self,
        op: str,
        base: str,
        changes: list,
        strict: tuple | list = (),
        log: list | tuple = (),
        actor: access.Actor | None = None,
        host: str = "",
    ) -> dict:
        """The changes of a joined PC, all or none: NotSaved with the clashes, else changes_since(base) - with them."""
        if self.role != "main" or self.shelf is None:
            raise NotSaved("เครื่องนี้ไม่ได้เป็นเครื่องหลัก")
        if self.op_answer(op)[0]:
            return self.changes_since(base)
        self.save_library()
        shelf = self.shelf
        with self._news, self._as(actor or access.VIEWER, host):
            clashes = shelf_mod.refused(changes, shelf.truth, self.can)
            if not clashes and strict:
                clashes = self._strict_clashes(base, set(strict))
            if not clashes and self.busy_editing() and any("del" in c for c in changes):
                clashes = [Clash(c["k"], why="busy_editing") for c in changes if "del" in c][:1]
            if not clashes:
                clashes = shelf.check(changes)
            for c in clashes:
                c.what = c.what or shelf.what(c.key, c.field)
                c.by, c.when = self._touched(c.key) if c.why != "not_allowed" else ("", "")
            if clashes:
                raise NotSaved(clashes=clashes)
            shelf_mod.signed_by(changes, self.who())
            records = shelf.after(changes)
            old = {k: shelf.truth.get(k) for k in records}
            try:
                sections = shelf.apply(records)
            except Exception as e:  # noqa: BLE001 - a record this program cannot read: nothing of it stays
                shelf.apply(old, whole=True)
                raise NotSaved("ข้อมูลที่ส่งมาไม่ถูกต้อง – ยังไม่ได้บันทึก") from e
            log, most = list(log or ()), 200 + len(changes)  # a line for every record, and some for what has none
            for line in log[:most]:
                self._log_line(line, records)
            if len(log) > most:
                self.log("pc.log_left_out", "device", host, after={"lines": len(log) - most})
            if records or op:
                self._save(op=op, answer={"ok": True}, given=(records, old, sections))
            self._write_logs()
        return self.changes_since(base)

    def _log_line(self, line, records: dict) -> None:
        """A line of the audit log from another PC: only about what a joined PC does itself (LOG_FROM_PCS), of a person who
        may do it, and under the name of the session. What the main PC does it writes itself."""
        if not isinstance(line, dict):
            return
        action = str(line.get("action") or "")[:40]
        perms, kinds = LOG_FROM_PCS.get(action) or LOG_FROM_PCS.get(action.partition(".")[0] + ".") or ((), ())
        if action in LOG_AT_MAIN or not any(self.can(p) for p in perms):
            return
        if kinds and not any(kind_of(k) in kinds for k in records):
            return  # nothing of the kind was changed
        for part in ("before", "after"):
            if len(json.dumps(line.get(part), ensure_ascii=False)) > MAX_LOG_VALUE:
                line = {**line, part: {"text": "…"}}
        self._logs.append(
            (
                self.now_acting,
                action,
                str(line.get("type") or "")[:40],
                str(line.get("id") or "")[:80],
                line.get("before"),
                line.get("after"),
                str(line.get("reason") or "")[:300],
                str(line.get("source") or "pc")[:60],
                self._host,
            )
        )

    def _strict_clashes(self, base: str, kinds: set[str]) -> list[Clash]:
        n = self._behind(base)
        if n is None:
            return [Clash("", what="ข้อมูล")]
        return [Clash(k) for number, records, *_rest in self._ring if number > n for k in records if kind_of(k) in kinds][:20]

    COMMANDS = (
        "number",
        "doc.post",
        "doc.cancel",
        "doc.express_no",
        "doc.void_done",
        "doc.undo_cancelled",
        "job.record",
        "job.scrap",
        "count.save",
    )

    def remote_do(self, op: str, base: str, name: str, args: dict, actor: access.Actor, host: str = "") -> dict:
        """One of COMMANDS for a joined PC: changes_since(base) + {"answer"}. Raises NotSaved / AccessDenied."""
        if name in FREE_COMMANDS:  # not saved: the next change saves the counter, and a number used twice is refused
            with self._as(actor, host):
                answer = self.run_command(name, args, actor)
        else:
            answer = self.run_remote(op, actor, lambda: self.run_command(name, args, actor), host)
        return {**self.changes_since(base), "answer": answer}

    def run_command(self, name: str, args: dict, actor: access.Actor) -> dict:
        """The work of a command on the main PC (inside run_remote). The arguments are those the methods above send."""
        try:
            return getattr(self, "_do_" + name.replace(".", "_"))(args, actor)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            if isinstance(e, ValueError) and str(e) and not isinstance(e, UnicodeError):
                raise NotSaved(str(e)) from e
            raise NotSaved("คำสั่งไม่ถูกต้อง – ยังไม่ได้บันทึก") from e

    def _do_number(self, a: dict, actor: access.Actor) -> dict:
        if not (access.can(actor, Perm.DOC_DRAFT) or access.can(actor, Perm.PLAN)):
            raise access.AccessDenied(Perm.DOC_DRAFT, actor)
        kind = str(a.get("type") or "")
        if a["book"] == "doc" and kind not in DOC_TYPES:
            raise ValueError("ไม่รู้จักประเภทเอกสาร")
        return {"no": self.number(str(a["book"]), kind, str(a.get("date") or "") or None)}

    def _doc_named(self, no) -> StockDoc:
        doc = self.ledger.find(str(no or ""))
        if doc is None:
            raise NotSaved(clashes=[Clash(key_of("doc", str(no)), why="gone", what=str(no))])
        return doc

    def _do_doc_post(self, a: dict, actor: access.Actor) -> dict:
        if a.get("new") is not None:
            raw = {k: v for k, v in a["new"].items() if k not in shelf_mod.MAIN_ONLY_DOC}
            doc = StockDoc.from_dict(raw)
            if doc.doc_type not in DOC_TYPES or not doc.lines:
                raise ValueError("เอกสารไม่ถูกต้อง")
            for ln in doc.lines:
                ln.qty, ln.unit_cost = float(ln.qty), float(ln.unit_cost or 0)
                if not math.isfinite(ln.qty) or not math.isfinite(ln.unit_cost):
                    raise ValueError("จำนวนไม่ถูกต้อง")
            before = self.ledger.find(doc.doc_no) if doc.doc_no else None
            if before is not None:
                raise (
                    AlreadyDone.of(before)
                    if before.status != ST_DRAFT
                    else NotSaved(clashes=[Clash(key_of("doc", doc.doc_no), why="exists", what=doc.doc_no)])
                )
            doc.created_by = self.who()
        else:
            doc = self._doc_named(a["doc"])
        if doc.status != ST_DRAFT:
            raise AlreadyDone.of(doc)
        if a.get("new") is None and a.get("seen") not in (None, self._content_of(doc.doc_no)):  # not the lines this person looked at
            key = key_of("doc", doc.doc_no)
            by, when = self._touched(key)
            raise NotSaved(clashes=[Clash(key, by=by, when=when, what=f"ร่าง {doc.doc_no}")])
        self._still_enough(doc, a.get("expect") or {})
        self._low = []
        warnings = self.post_job_doc(doc, actor)
        return {"doc_no": doc.doc_no, "warnings": warnings, "low": self._low}

    def _still_enough(self, doc: StockDoc, seen: dict) -> None:
        """The balances moved since the person looked: a count is made again; an issue only when there was enough then and
        is not now (two people who take from the same shelf both may)."""
        find, need = code_finder(self.stock), {}
        for ln in doc.lines:
            need[ln.code] = need.get(ln.code, 0) + ln.qty
        clashes = []
        for code, qty in need.items():
            item = find(code)
            if item is None or item.code not in seen:
                continue
            before, now = float(seen[item.code]), item.on_hand
            if abs(before - now) > 1e-6 and (doc.doc_type == "AJ" or doc.doc_type in OUT_TYPES and before >= qty > now):
                clashes.append(Clash(key_of("item", item.code), "on_hand", None, now, what=f"ยอด {item.code}"))
        if clashes:
            raise NotSaved(
                "\n".join(f"ยอด {c.key.split(shelf_mod.SEP)[1]} เพิ่งเปลี่ยนเป็น {c.now:g}" for c in clashes[:6])
                + " – ตรวจแล้วบันทึกอีกครั้ง",
                clashes,
            )

    def _do_doc_cancel(self, a: dict, actor: access.Actor) -> dict:
        doc = self._doc_named(a["doc"])
        return {
            "doc_no": doc.doc_no,
            "uncounted": [dict(r.__dict__) for r in self.cancel_doc(doc, str(a.get("reason") or "")[:300], actor)],
        }

    def _do_doc_express_no(self, a: dict, actor: access.Actor) -> dict:
        source = str(a.get("source") or "pc")[:60]
        numbers = {no: (x["number"], str(x["was"] or "")) if isinstance(x, dict) else (x, None) for no, x in a["numbers"].items()}
        changed = [
            no
            for no, (number, was) in numbers.items()
            if self.set_express_no(self._doc_named(no), str(number or ""), source, actor, seen=was)
        ]
        self.save_library()
        self._say("ledger")
        return {"changed": changed}

    def _do_doc_void_done(self, a: dict, actor: access.Actor) -> dict:
        return {"done": self.void_done([self._doc_named(no) for no in a["docs"]], actor)}

    def _do_doc_undo_cancelled(self, a: dict, actor: access.Actor) -> dict:
        return {"done": self.undo_cancelled([Uncount(**r) for r in a["rows"]], actor)}

    def _do_job_record(self, a: dict, actor: access.Actor) -> dict:
        return self._job_work(self.record_parts, a, actor)

    def _do_job_scrap(self, a: dict, actor: access.Actor) -> dict:
        return self._job_work(self.scrap_parts, a, actor)

    def _job_work(self, do, a: dict, actor: access.Actor) -> dict:
        job = next((j for j in self.jobs if j.job_no == a["job"]), None)
        if job is None:
            raise NotSaved(clashes=[Clash(key_of("job", str(a["job"])), why="gone", what=f"งาน {a['job']}")])
        if job.status in CLOSED:
            raise ValueError(f"งาน {job.job_no} ปิดแล้ว ({job.status})")
        parts, rows, seen = {p.uid: p for p in job.parts if p.uid}, [], []
        for x in a["rows"]:
            part, qty = parts.get(x["uid"]), float(x["qty"])
            if part is None or part.code != x.get("code", part.code):
                raise NotSaved(
                    clashes=[
                        Clash(key_of("part", job.job_no, str(x["uid"])), why="gone", what=f"งาน {job.job_no} {x.get('code', '')}")
                    ]
                )
            if not math.isfinite(qty) or str(x["step"]) not in (*STEPS, DONE):
                raise ValueError("จำนวนหรือขั้นไม่ถูกต้อง")
            rows.append((part, str(x["step"]), qty))
            seen.append(None if x.get("seen") is None else float(x["seen"]))
        more = {"seen": seen} if do == self.record_parts else {}
        return {"taken": do(job, rows, str(a.get("note") or "")[:200], self.who(), actor, **more)}

    def _do_count_save(self, a: dict, actor: access.Actor) -> dict:
        rows = [(str(x["code"]), float(x["counted"]), None if x.get("seen") is None else float(x["seen"])) for x in a["rows"]]
        if any(not math.isfinite(n) or n < 0 for _c, n, _s in rows):
            raise ValueError("จำนวนไม่ถูกต้อง")
        return self.save_counts(rows, self.who(), actor)

    # ---- a joined PC: what the main one sends (always on the Qt thread) ----
    def _hook_numbers(self) -> None:
        """On a joined PC the main one gives the numbers of documents, requests and cut programs."""
        joined = self.role == "joined"
        self.ledger.numbers = (lambda kind, when=None: self.number("doc", kind, when)) if joined else None
        self.requests.numbers = (lambda when=None: self.number("pr", "", when)) if joined else None
        self.cut_queue.numbers = (lambda when=None: self.number("lc", "", when)) if joined else None

    def take(self, rev: str, records: dict) -> bool:
        """Changes of the main PC (its feed, or the answer to a change of this one): put in place, never saved. False: not
        newer than what is here. What is typed here and not saved stays; deleted things stay in the lists while a window
        or a cell is open (busy_editing; then call drop_held)."""
        boot, _c, n = rev.partition(":")
        mine, _c, have = self.rev.partition(":")
        self.fresh_at = datetime.now()
        if self.role != "joined" or self.shelf is None or boot != mine or not n.isdigit() or int(n) <= int(have):
            return False
        busy = self.busy_editing()
        sections = set() if busy or not self.shelf.held else self.shelf.drop_held()
        sections |= self.shelf.apply(records, hold=busy)
        self._taken(rev, sections)
        return True

    def take_snapshot(self, rev: str, records: dict[str, str]) -> None:
        """All records of the main PC (at the start, or when this one was away too long): the program becomes the same."""
        if self.role != "joined" or self.shelf is None:
            return
        self._taken(rev, self.shelf.replace(records))

    def _taken(self, rev: str, sections: set[str]) -> None:
        self.rev, self.fresh_at = rev, datetime.now()
        if self.mobile is not None:
            self.mobile.bump("pc")
        self._later(sections)

    def copy_job(self) -> Callable[[], None]:
        """Call on the Qt thread; what it returns writes the copy of this joined PC (library.json, mobile/mobile.json) and
        may run on any other thread."""
        truth, folder = dict(self.shelf.truth), self.data_dir()
        shared = {
            "rev": self.rev,
            "saved": datetime.now().isoformat(timespec="seconds"),
            "settings": shelf_mod.settings_of(truth),
        }

        def write() -> None:
            (folder / "mobile").mkdir(exist_ok=True)
            fileio.atomic_write_texts(
                [
                    (folder / "library.json", shelf_mod.library_text(truth, folder, shared)),
                    (folder / "mobile" / "mobile.json", shelf_mod.mobile_text(truth)),
                ]
            )

        return write

    def save_jobs(self) -> None:
        self.save_library()
        self._say("jobs")

    def save_laser(self) -> None:
        self.save_library()
        self._say("laser")

    def save_orders(self) -> None:
        self.save_library()
        self._say("orders")

    def save_catalog(self) -> None:
        self.save_library()
        self._say("catalog")

    def mark_dirty(self) -> None:
        self.dirty = True
        self.partlist_changed.emit()

    def replace(self, partlist: PartList, path: str = "") -> None:
        self.partlist = partlist
        self.path = path
        self.dirty = False
        self.requirements = []
        self.part_matches = []
        self.drawing_cache.clear()
        self.partlist_replaced.emit()
        self.partlist_changed.emit()
        self.requirements_changed.emit()

    def notify(self, text: str) -> None:
        self.message.emit(text)
