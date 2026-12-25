"""Phones and tablets on the factory Wi-Fi (มือถือ / แท็บเล็ต หน้างาน): what the mobile app reads and changes.

The program on the office PC is the hub. The phones open its web app (core/mobile_server.py), and every read and
every change goes through MobileService on the data of the program - the same jobs, stock, catalog and documents
as the screens of the PC. Nothing is copied to the phones.

What a phone can change:
    production  pieces through a step (บันทึกเสร็จ) and pieces spoiled (เสีย) - at once, as on the PC
    problems    แจ้งปัญหา (Andon) - shown on the PC at once; marked solved there or by a planner's phone
    counts      นับสต็อก: counted quantity per code - waits in the inbox; confirmed on the PC → AJ document
    picks       หยิบของตามใบจัดชุด: picked quantity per line of a job - inbox; confirmed → PD (parts to assembly)
Who may do what is the role chosen when the phone is paired (ดูอย่างเดียว changes nothing).

The state passed in needs jobs, stock, catalog, flats, ledger, models and xref_lookup(code), and save_jobs(),
post_doc(doc), save_library() - the AppState of the program has them. The service is not thread-safe: the
server calls it on one thread (the Qt main thread in the program); only wait_version() may be called from any
thread.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import re
import secrets
import socket
import threading
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import access, fileio
from .access import Perm
from .catalog import (
    GROUP_NAMES,
    GROUP_ORDER,
    ITEM_TYPES,
    MADE_TYPES,
    brand_of,
    code_finder,
    group_name,
    item_type,
    job_readiness,
    job_ready_pct,
    part_stock,
    side_of,
)
from .digits import load_json
from .mobile_care import BUY_ROLES, StoreCare
from .mobile_store import CONFIRM_ROLES, PLACE_ROLES, REJECT_REASONS, StoreWork
from .models import Part
from .movements import DocLine, StockDoc, lines_from_parts
from .part_picture import PhotoHashes, PictureFinder, sign_of
from .part_sim import Model as SimModel
from .part_sim import analyse
from .pc_devices import PC_ROLE, PcDevices
from .photo_sharp import PhotoSharpener
from .production import CLOSED, DONE, FROM_STOCK, SCRAP, STEPS, Job, mark_document
from .qr import parse_payload
from .stock import _key
from .shelf import Clash, NotSaved, key_of
from .smart_search import find as find_rows
from .spoken import choose
from .store_board import StoreBoard
from .store_map import StoreMap, direction, merge_racks, parse_location

log = logging.getLogger(__name__)

ROLES = {
    "station": "หน้างานผลิต",
    "store": "สโตร์ / คลัง",
    "planner": "วางแผน / หัวหน้างาน",
    "viewer": "ดูอย่างเดียว",
}
PENDING = "รอตรวจ"
CONFIRMED = "ยืนยันแล้ว"
REJECTED = "ไม่ใช้"
OPEN = "รอแก้"
SOLVED = "แก้แล้ว"
KIND_NAMES = {"count": "นับสต็อก", "pick": "หยิบของ", "problem": "แจ้งปัญหา", "doc": "เบิก / รับ"}
# the stock documents a phone may ask for (the PC confirms them): เบิก = issue, รับ = receive
PHONE_DOCS = {"PD": "เบิกไปผลิต (PD)", "OU": "เบิกใช้ภายใน (OU)", "RR": "รับสินค้าที่ซื้อ (RR)", "FR": "รับชิ้นงานที่ผลิตเสร็จ (FR)"}
SCRAP_REASONS = ["พับผิด", "ตัดผิดขนาด", "เชื่อมเสีย", "รอยบุบ/ขีดข่วน", "วัสดุมีตำหนิ", "แบบผิด"]
PROBLEM_TOPICS = ["เครื่องเสีย", "วัสดุไม่พอ", "แบบไม่ชัด/ผิด", "ขาดชิ้นส่วน", "รอคิวเครื่อง", "คุณภาพ"]
DEFAULT_OPTIONS = {"port": 8443, "http_port": 8080, "autostart": False, "pair_minutes": 15,
                   # ใช้จากนอกโรงงาน (core/tunnel.py): the way, its token / link, open with the app, pair from outside
                   "online_mode": "quick", "online_token": "", "online_url": "", "online_auto": False,
                   "remote_pair": False, "online_short": True,
                   # นับรายการนี้: a count confirmed on the phone changes the balance at once (off: it waits in the inbox)
                   "count_direct": True}
MAX_PHOTO = 4_000_000  # bytes of a photo taken by a phone
KEEP_CLOSED = 400  # closed inbox entries kept


class MobileError(Exception):
    """A request the phone cannot do (shown on the phone as it is)."""

    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.status = status


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _n(v) -> float:
    v = round(float(v or 0), 3)
    return int(v) if v.is_integer() else v


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def thai_date(iso: str) -> str:
    try:
        d = date.fromisoformat((iso or "")[:10])
    except ValueError:
        return iso or ""
    return f"{d.day:02d}/{d.month:02d}/{d.year + 543}"


@dataclass
class Device:
    id: str
    name: str
    role: str = "station"
    token_hash: str = ""
    station: str = ""  # the step this person works at (หน้างานผลิต)
    created: str = field(default_factory=_now)
    last_seen: str = ""
    last_ip: str = ""
    agent: str = ""
    revoked: bool = False
    can_confirm: bool = False  # given on the PC: may confirm the เบิก / รับ / หยิบ other phones sent
    pc_role: str = ""  # of another PC (role "pc", core/pc_devices.py): what may be done there at most

    @property
    def can_change(self) -> bool:
        return self.role in ROLES and self.role != "viewer" and not self.revoked

    @property
    def may_confirm(self) -> bool:
        return self.can_confirm and self.role in CONFIRM_ROLES and not self.revoked

    def to_json(self) -> dict:
        if self.role == PC_ROLE:
            return {"id": self.id, "name": self.name, "role": self.role, "role_name": "คอมพิวเตอร์", "pc_role": self.pc_role,
                    "pc_role_name": access.ROLES.get(self.pc_role, ("",))[0], "created": self.created,
                    "last_seen": self.last_seen}
        return {"id": self.id, "name": self.name, "role": self.role, "role_name": ROLES.get(self.role, self.role),
                "station": self.station, "created": self.created, "last_seen": self.last_seen,
                "can_confirm": self.may_confirm, "can_place": self.can_change and self.role in PLACE_ROLES}


@dataclass
class Submission:
    """Something a phone sent that the PC confirms (count, pick) or solves (problem)."""

    id: str
    kind: str  # count / pick / problem
    by: str  # name of the phone
    device: str = ""
    created: str = field(default_factory=_now)
    status: str = PENDING
    job_no: str = ""
    lines: list = field(default_factory=list)
    text: str = ""
    step: str = ""
    code: str = ""
    name: str = ""
    doc_no: str = ""  # document made when confirmed
    closed: str = ""
    closed_by: str = ""
    reason: str = ""  # why it was refused
    ref: str = ""  # RR: the PO it came with
    vendor: str = ""

    @property
    def is_open(self) -> bool:
        return self.status in (PENDING, OPEN)

    @property
    def kind_name(self) -> str:
        return KIND_NAMES.get(self.kind, self.kind)

    def summary(self) -> str:
        if self.kind == "problem":
            what = " ".join(x for x in (self.job_no, self.code, f"ขั้น{self.step}" if self.step else "") if x)
            return f"{what}: {self.text}" if what else self.text
        if self.kind == "count":
            diff = sum(1 for ln in self.lines if ln.get("diff"))
            return f"{len(self.lines)} รายการ · ไม่ตรง {diff}"
        picked = sum(float(ln.get("qty") or 0) for ln in self.lines)
        if self.kind == "doc":
            what = PHONE_DOCS.get(self.step, self.step)
            return " · ".join(x for x in (what, self.ref, self.job_no, f"{len(self.lines)} รายการ", f"{picked:g} หน่วย") if x)
        return f"{self.job_no} · {len(self.lines)} รายการ · {picked:g} ชิ้น"

    def to_json(self) -> dict:
        data = asdict(self)
        data["kind_name"] = self.kind_name
        data["summary"] = self.summary()
        data["is_open"] = self.is_open
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Submission:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class MobileData:
    devices: list[Device] = field(default_factory=list)
    inbox: list[Submission] = field(default_factory=list)
    store_map: StoreMap = field(default_factory=StoreMap)
    options: dict = field(default_factory=lambda: dict(DEFAULT_OPTIONS))
    photos: dict = field(default_factory=dict)  # key of a code -> {file, code, by, when}: รูปประกอบจริง taken by a phone
    sessions: list[dict] = field(default_factory=list)  # who is signed in at the other PCs (core/pc_devices.py)

    def option(self, key: str):
        return self.options.get(key, DEFAULT_OPTIONS.get(key))

    def to_dict(self) -> dict:
        out = {"devices": [asdict(d) for d in self.devices], "inbox": [asdict(s) for s in self.inbox],
               "store_map": self.store_map.to_dict(), "options": self.options, "photos": self.photos}
        for d in out["devices"]:
            if not d["pc_role"]:  # a phone: as it always was
                del d["pc_role"]
        return out | ({"sessions": self.sessions} if self.sessions else {})

    @classmethod
    def from_dict(cls, data: dict | None) -> MobileData:
        data = data or {}
        options = dict(DEFAULT_OPTIONS)
        options.update({k: v for k, v in (data.get("options") or {}).items() if k in DEFAULT_OPTIONS})
        return cls([Device(**{k: v for k, v in d.items() if k in Device.__dataclass_fields__})
                    for d in data.get("devices", []) if d.get("id")],
                   [Submission.from_dict(s) for s in data.get("inbox", []) if s.get("id")],
                   StoreMap.from_dict(data.get("store_map")), options,
                   {k: v for k, v in (data.get("photos") or {}).items() if isinstance(v, dict) and v.get("file")},
                   [s for s in data.get("sessions") or [] if isinstance(s, dict) and s.get("hash")])

    @classmethod
    def load(cls, path: Path) -> MobileData:
        try:
            return cls.from_dict(load_json(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return cls()

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fileio.atomic_write_text(path, json.dumps(self.to_dict(), ensure_ascii=False, indent=1))


_NAME_WAIT = 2.0  # s; a Mac whose name no DNS server knows answers after half a minute
_name_lookup: tuple[threading.Thread, list[str]] | None = None


def _addresses_of_this_name(wait: float | None = None) -> list[str]:
    """What the network says about the name of this PC, without waiting long for it. A lookup that is still on its way
    is not asked again, so nobody waits for it twice."""
    global _name_lookup
    if _name_lookup and _name_lookup[0].is_alive():
        return list(_name_lookup[1])
    found: list[str] = []

    def ask() -> None:
        try:
            found.extend([info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)])
        except (OSError, UnicodeError):
            pass

    thread = threading.Thread(target=ask, name="name-of-this-pc", daemon=True)
    _name_lookup = (thread, found)
    thread.start()
    thread.join(_NAME_WAIT if wait is None else wait)
    return list(found)


def lan_addresses() -> list[str]:
    """IPv4 addresses of this PC on the local network (192.168…, 10…, 172.16-31…) - the one with the default
    route first."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent: only picks the interface of the route
            found.append(s.getsockname()[0])
    except OSError:
        pass
    found += _addresses_of_this_name()

    def private(ip: str) -> bool:
        a = [int(x) for x in ip.split(".")]
        return a[0] == 10 or (a[0] == 172 and 16 <= a[1] <= 31) or (a[0] == 192 and a[1] == 168)

    out = [ip for ip in dict.fromkeys(found) if not ip.startswith(("127.", "0.", "169.254."))]
    return sorted(out, key=lambda ip: (not private(ip), out.index(ip)))


def simplify(loop: list, tol: float) -> list:
    """Douglas-Peucker on a closed loop of (x, y)."""
    pts = [(float(x), float(y)) for x, y in loop]
    if len(pts) < 5:
        return pts

    def dp(a: int, b: int, out: list) -> None:
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy) or 1e-9
        best, far = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / length
            if d > best:
                best, far = d, i
        if best > tol and far > 0:
            dp(a, far, out)
            dp(far, b, out)
        else:
            out.append(pts[b])

    half = len(pts) // 2
    out = [pts[0]]
    dp(0, half, out)
    dp(half, len(pts) - 1, out)
    return out if len(out) >= 3 else pts


class MobileService(StoreWork, StoreCare, StoreBoard, PcDevices):
    def __init__(self, state, data_dir: str | Path, on_event=None):
        self.state = state
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "mobile.json"
        self.data = MobileData.load(self.path)
        self.on_event = on_event  # callable(kind, payload) for the PC: 'problem', 'count', 'pick', 'device', 'record'
        self.pair_code = ""
        self.pair_role = ""
        self.pair_expires: datetime | None = None
        self.invites: dict[str, dict] = {}  # code -> {role, name, expires}: one phone each, from anywhere
        self._cond = threading.Condition()
        self._version = 1
        self._kinds: list[tuple[int, str]] = []
        self._sims: dict = {"sign": None, "known": {}, "numbers": {}}  # code -> its 3D model, decided
        self._models3d: OrderedDict[tuple, dict] = OrderedDict()  # the last models that were built
        self._requests: OrderedDict[str, dict] = OrderedDict()  # X-Request-Id -> answer (a phone sends again)
        self._cache: dict = {}
        self._seen_saved = datetime.now()
        self._alias_cache: tuple | None = None
        self.sharp = PhotoSharpener(self.data_dir / "sharp")  # clearer copies of the real pictures
        self._finder: PictureFinder | None = None  # the real pictures of the parts (core/part_picture.py)
        self._hashes = PhotoHashes(self.data_dir / "photo_hashes.json")  # what those pictures show
        self.online_url = ""  # the link from outside the factory while the tunnel is on (core/tunnel.py)
        self.online_short = ""  # the same, shortened (is.gd) to send by LINE
        self._pc_vars()
        self._close_done()
        if hasattr(state, "attach_mobile"):  # its data is saved with the rest of the program, and shared with other PCs
            state.attach_mobile(self)

    def _close_done(self) -> None:
        """The power went between writing library.json and mobile.json: what a phone sent has its document already, so it
        does not wait to be confirmed any more."""
        find = getattr(self.state, "doc_of_origin", None)
        if find is None or getattr(self.state, "role", "") == "joined":
            return
        for sub in self.data.inbox:
            doc = find(f"inbox:{sub.id}") if sub.is_open and sub.kind != "problem" else None
            if doc is not None:
                sub.doc_no, sub.status = doc.doc_no, CONFIRMED
                sub.closed, sub.closed_by = _now(), doc.posted_by

    # ---- saving, versions --------------------------------------------------------------------------
    def save(self) -> None:
        closed = [s for s in self.data.inbox if not s.is_open]
        if len(closed) > KEEP_CLOSED:
            drop = {id(s) for s in closed[:-KEEP_CLOSED]}
            self.data.inbox = [s for s in self.data.inbox if id(s) not in drop]
        if getattr(self.state, "mobile", None) is self:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.state.save_mobile()
        else:
            self.data.save(self.path)

    def _one_save(self):
        """What belongs together is saved together: all or nothing (AppState.one_save)."""
        one_save = getattr(self.state, "one_save", None)
        return one_save() if one_save is not None else nullcontext()

    def bump(self, kind: str = "data") -> int:
        """Something changed (on a phone or on the PC): phones waiting on /api/events fetch again."""
        self._cache.clear()
        with self._cond:
            self._version += 1
            self._kinds.append((self._version, kind))
            del self._kinds[:-50]
            self._cond.notify_all()
            return self._version

    @property
    def version(self) -> int:
        with self._cond:
            return self._version

    def wait_version(self, since: int, timeout: float = 25.0) -> dict:
        """Long poll: returns when the version is past `since` or after `timeout` s. Any thread."""
        with self._cond:
            self._cond.wait_for(lambda: self._version > since, timeout=timeout)
            kinds = sorted({k for v, k in self._kinds if v > since})
            return {"version": self._version, "kinds": kinds}

    def _event(self, kind: str, payload=None) -> None:
        self._cache.clear()  # what is worked out from now on sees it

        def tell() -> None:
            self.bump(kind)
            if self.on_event is not None:
                self.on_event(kind, payload)

        after = getattr(self.state, "_after", None)  # inside one_save: when it is saved, and not at all when it is not
        after(tell) if after is not None else tell()

    def once(self, request_id: str, fn, device: Device | None = None):
        """Run a change once per request id: a phone that lost the answer sends the same id again. The program remembers
        the ids with the data, so also after it was started again; what fails is taken back as a whole."""
        run = getattr(self.state, "run_remote", None)
        if run is not None:
            if self.state.in_work:  # a window of the PC asks something in the middle of its own work: not a part of that
                raise MobileError("โปรแกรมบนคอมกำลังบันทึกงานอยู่ – ลองอีกครั้ง", 503)
            actor = access.phone_actor(device) if device is not None else None
            try:
                return run(request_id, actor, fn, "" if self.state.role == "alone" else "มือถือ")
            except BaseException:
                self._cache.clear()  # may be worked out from what was taken back
                raise
        if request_id and request_id in self._requests:
            return self._requests[request_id]
        answer = fn()
        if request_id:
            self._requests[request_id] = answer
            while len(self._requests) > 500:
                self._requests.popitem(last=False)
        return answer

    # ---- pairing and devices ---------------------------------------------------------------------------
    def new_pair_code(self, minutes: float | None = None, role: str = "") -> str:
        """A code to pair one phone. role: the role the PC gives it ("" = the phone may ask for station / store /
        viewer, never planner - a planner is given on the PC)."""
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        self.pair_code = "".join(secrets.choice(alphabet) for _ in range(8))
        self.pair_role = role if role in ROLES else ""
        self.pair_expires = datetime.now() + timedelta(minutes=minutes or self.data.option("pair_minutes"))
        return self.pair_code

    def close_pairing(self) -> None:
        self.pair_code = ""
        self.pair_expires = None
        self.pair_role = ""

    # an invitation: a code for ONE phone, the role (and the name) given on the PC, usable from outside the factory
    # (the link is sent by LINE) whatever the option of pairing from outside; used once, then gone
    INVITE_MINUTES = (30, 120, 24 * 60)

    def new_invite(self, role: str, name: str = "", minutes: float = 30) -> str:
        if role not in ROLES:
            raise MobileError("เลือกบทบาทของเครื่องที่เชิญ")
        self._drop_old_invites()
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        code = "".join(secrets.choice(alphabet) for _ in range(8))
        self.invites[code] = {"role": role, "name": " ".join((name or "").split())[:40],
                              "expires": datetime.now() + timedelta(minutes=max(1.0, min(float(minutes), 24 * 60)))}
        return code

    def invite_message(self, code: str, link: str) -> str:
        """The message to send by LINE with an invitation: the link, what to do, until when, for one phone."""
        inv = self.invites.get(code)
        if inv is None or not link:
            return ""
        who = f" ({inv['name']})" if inv["name"] else ""
        when = inv["expires"]
        until = when.strftime("%H:%M น.") if when.date() == datetime.now().date() else when.strftime("%d/%m %H:%M น.")
        return (f"เชิญใช้แอป RRS บนมือถือ{who} – บทบาท {ROLES[inv['role']]}\n"
                f"1. แตะลิงก์ {link}\n"
                f"2. ใส่ชื่อ แล้วกด เริ่มใช้งาน\n"
                f"ใช้ได้ 1 เครื่อง ถึง {until} · รหัส {code[:4]} {code[4:]}")

    def cancel_invite(self, code: str) -> None:
        self.invites.pop(code, None)

    def _drop_old_invites(self) -> None:
        now = datetime.now()
        for code in [c for c, v in self.invites.items() if v["expires"] <= now]:
            del self.invites[code]

    def invite(self, code: str) -> dict | None:
        self._drop_old_invites()
        code = (code or "").strip().upper().replace("-", "").replace(" ", "")
        return next((v for c, v in self.invites.items() if secrets.compare_digest(c, code)), None) if code else None

    def code_info(self, code: str) -> dict:
        """What the pairing screen shows for a code before pairing: the role given on the PC (then the phone does
        not choose), the name suggested; nothing for a wrong code."""
        inv = self.invite(code)
        if inv is not None:
            return {"ok": True, "invite": True, "role": inv["role"], "role_name": ROLES[inv["role"]], "name": inv["name"],
                    "until": inv["expires"].strftime("%H:%M")}
        code = (code or "").strip().upper().replace("-", "").replace(" ", "")
        if code and self.pairing_open and secrets.compare_digest(code, self.pair_code):
            role = getattr(self, "pair_role", "")
            return {"ok": True, "invite": False, "role": role, "role_name": ROLES.get(role, ""), "name": "",
                    "until": self.pair_expires.strftime("%H:%M")}
        return {"ok": False}

    @property
    def pairing_open(self) -> bool:
        return bool(self.pair_code) and self.pair_expires is not None and datetime.now() < self.pair_expires

    def pair(self, code: str, name: str, role: str = "station", station: str = "", ip: str = "",
             agent: str = "") -> tuple[Device, str]:
        code = (code or "").strip().upper().replace("-", "").replace(" ", "")
        inv = self.invite(code)
        if inv is None and (not self.pairing_open or not secrets.compare_digest(code, self.pair_code)):
            raise MobileError("รหัสจับคู่ไม่ถูกต้องหรือหมดเวลา – สร้างรหัสใหม่ที่หน้า มือถือ & AR บนคอม", 403)
        name = " ".join((name or (inv or {}).get("name", "")).split())[:40]
        if not name:
            raise MobileError("ใส่ชื่อผู้ใช้ก่อน")
        if name.lower() in ("คอม", "pc", "ระบบ", "system"):
            raise MobileError("ชื่อนี้ใช้ไม่ได้ – ใส่ชื่อคน")
        given = inv["role"] if inv is not None else getattr(self, "pair_role", "")
        role = given or (role if role in ROLES and role != "planner" else "station")
        station = station if station in STEPS else ""
        token = secrets.token_urlsafe(32)
        device = Device(id=secrets.token_hex(6), name=name, role=role, token_hash=_hash(token), station=station,
                        last_seen=_now(), last_ip=ip, agent=(agent or "")[:160])
        self.data.devices.append(device)
        if inv is not None:
            self.cancel_invite(code)  # an invitation is for one phone
        elif self.data.option("remote_pair") or given:
            self.close_pairing()  # one phone per code when it can be used from outside or carries a role
        self.save()
        self._event("device", device)
        return device, token

    def authenticate(self, token: str, ip: str = "") -> Device | None:
        if not token:
            return None
        h = _hash(token)
        device = next((d for d in self.data.devices if secrets.compare_digest(d.token_hash, h)), None)
        if device is None or device.revoked:
            return None
        device.last_seen = _now()
        if ip:
            device.last_ip = ip
        if datetime.now() - self._seen_saved > timedelta(minutes=10):
            self._seen_saved = datetime.now()
            try:
                self.save()
            except (OSError, NotSaved):
                pass  # only when it was seen last: a full disk must not stop the reading
        return device

    def set_device(self, device_id: str, **changes) -> Device | None:
        device = next((d for d in self.data.devices if d.id == device_id), None)
        if device is None:
            return None
        for key, value in changes.items():
            if key == "role" and value in ROLES and device.role != PC_ROLE:  # a PC never becomes a phone
                device.role = value
            elif key == "station" and (value in STEPS or value == ""):
                device.station = value
            elif key == "name" and str(value).strip():
                device.name = " ".join(str(value).split())[:40]
            elif key == "revoked":
                device.revoked = bool(value)
            elif key == "pc_role" and device.role == PC_ROLE and value in access.ROLES:
                device.pc_role = value
            elif key == "can_confirm":
                device.can_confirm = bool(value) and device.role in CONFIRM_ROLES
        if device.role not in CONFIRM_ROLES:
            device.can_confirm = False  # another role: the right does not come back by itself
        if device.revoked:
            self._pc_changed(device.id)
        self.save()
        self._event("device", device)
        return device

    def remove_device(self, device_id: str) -> None:
        self.data.devices = [d for d in self.data.devices if d.id != device_id]
        self._pc_changed(device_id)
        self.save()
        self._event("device", None)

    def update_profile(self, device: Device, name: str = "", station: str | None = None) -> dict:
        changes = {}
        if name:
            changes["name"] = name
        if station is not None:
            changes["station"] = station
        self.set_device(device.id, **changes)
        return device.to_json()

    @staticmethod
    def _need(device: Device) -> None:
        if not device.can_change:
            raise MobileError("บทบาท ดูอย่างเดียว บันทึกไม่ได้ – ให้หัวหน้าเปลี่ยนบทบาทที่คอม", 403)

    # ---- lookups ------------------------------------------------------------------------------------
    def _warehouse(self) -> str:
        """คลัง of the lines a phone makes (Express: 01, ST01, ST05 …) - as set on the PC's Express page."""
        try:
            return self.state.settings.get("express/warehouse", "01") or "01"
        except Exception:  # noqa: BLE001 - no settings (tests)
            return "01"

    def _find(self):
        if "find" not in self._cache:
            self._cache["find"] = code_finder(self.state.stock)
        return self._cache["find"]

    def _parts(self) -> dict:
        """_key(code) -> PartStock of the made parts and the parts of open jobs (the six numbers)."""
        if "parts" not in self._cache:
            rows = part_stock(self.state.stock, self.state.jobs, self.state.catalog)
            self._cache["parts"] = {_key(r.code): r for r in rows}
        return self._cache["parts"]

    def _job(self, job_no: str) -> Job:
        job = next((j for j in self.state.jobs if j.job_no == job_no), None)
        if job is None:
            raise MobileError(f"ไม่พบงาน {job_no}", 404)
        return job

    def _job_part(self, job_no: str, index) -> tuple[Job, object]:
        job = self._job(job_no)
        try:
            i = int(index)
        except (TypeError, ValueError):
            i = -1
        if not 0 <= i < len(job.parts):
            raise MobileError("ไม่พบรายการนี้ในงาน", 404)
        return job, job.parts[i]

    def _same_part(self, part, code: str) -> None:
        """The phone also says which part it showed: rows of a job move when it is changed on a PC."""
        if code and _key(str(code)) != _key(part.code):
            item = self._find()(part.code)  # a pick list shows the code of the stock item
            if item is None or _key(str(code)) != _key(item.code):
                raise MobileError("รายการในงานนี้เพิ่งเปลี่ยน – เปิดงานใหม่แล้วลองอีกครั้ง", 409)

    def _flat(self, code: str):
        """The flat pattern (แบบ 2D) of a code - also of a stock code whose drawing has another code (RRS-A-022-L-84
        is drawn as RRS-T-022): the same matching as จับคู่รหัสอัตโนมัติ (_aliases)."""
        lookup = getattr(self.state, "xref_lookup", None)
        flats = self.state.flats
        flat = flats.get(code, lookup)
        if flat is None:
            for other in sorted(self._aliases_of(code)):
                flat = flats.flats.get(other)
                if flat is not None:
                    break
        return flat

    def _alias_base(self) -> dict:
        """What the matching works from, kept until the flat patterns, the models, the stock or the jobs change:
        the links of the job parts (code <-> the code it was drawn as), the shared codes of a standard Part List
        row, and the flat patterns / standard rows by part number (RRS-?-039-… -> 039)."""
        from .part_match import split_code, xref_aliases

        stock = self.state.stock
        flats = getattr(self.state.flats, "flats", {})
        models = getattr(self.state, "models", [])
        sign = (id(stock), len(stock.items), len(flats), sum(len(m.rows) for m in models), id(models),
                sum(len(j.parts) for j in self.state.jobs))
        if self._alias_cache and self._alias_cache["sign"] == sign:
            return self._alias_cache
        links: dict[str, set[str]] = {}

        def link(a: str, b: str) -> None:
            a, b = _key(a), _key(b)
            if a and b and a != b:
                links.setdefault(a, set()).add(b)
                links.setdefault(b, set()).add(a)

        for job in self.state.jobs:
            for p in job.parts:
                link(p.code, p.drawing_code)
        by_number: dict[str, list[tuple]] = {}  # part number -> (code, name, spec, material, thickness)
        for f in flats.values():
            parts = split_code(f.code)
            if parts:
                by_number.setdefault(parts.number, []).append((f.code, f.name, "", f.material, f.thickness))
        for m in models:
            for r in m.rows:
                for other in r.codes[1:]:
                    link(r.codes[0], other)
                parts = split_code(r.codes[0]) if r.codes else None
                if parts:
                    by_number.setdefault(parts.number, []).append((r.codes[0], r.name, r.size, "", 0))
        self._alias_cache = {"sign": sign, "links": links, "by_number": by_number, "xref": xref_aliases(stock),
                             "known": {}}
        return self._alias_cache

    def _aliases_of(self, code: str) -> set[str]:
        """The keys of the same part under other codes - the automatic code matching of the program (as for a DWG
        or a Part List against the stock, part_match.match_part): a flat pattern or a row of the standard Part List
        whose part number is the code's and that the matching ties to this stock code (RRS-T-039 เต้า1 ->
        RRS-A-039-NO1-PR), plus the code a job part was drawn as. Worked out once per code."""
        from .part_match import match_part, split_code

        base = self._alias_base()
        key = _key(code)
        if key in base["known"]:
            return base["known"][key]
        out = set(base["links"].get(key, set()))
        parts = split_code(code)
        for other, name, spec, material, thickness in base["by_number"].get(parts.number if parts else "", []):
            if _key(other) == key:
                continue
            try:
                match = match_part(Part(part_no=other, name=name, spec=spec, material=material, thickness=thickness),
                                   self.state.stock, aliases=base["xref"])
            except Exception:  # noqa: BLE001 - a part the matching cannot read: no alias
                continue
            if any(_key(item.code) == key for item, _share in match.items):
                out.add(_key(other))
        base["known"][key] = out
        return out

    # ---- รูปประกอบจริง: a photo taken by a phone, else the picture of the standard Part List when it is this part ---
    def image_path(self, code: str) -> str:
        return self.photo(code)["path"]

    def photo(self, code: str, name: str = "") -> dict:
        """{path, kind ('taken' / 'standard' / ''), source, note}: the photo a phone took of this code, else the
        picture of this very part in the standard Part List (แบบกระบะ) or in the Part List of a job, checked by
        core/part_picture.py. A picture that is not surely of it is not shown (note says why)."""
        key = _key(code)
        taken = self.data.photos.get(key)
        if taken and (self.data_dir / "photos" / taken["file"]).is_file():
            return {"path": str(self.data_dir / "photos" / taken["file"]), "kind": "taken",
                    "source": f"ถ่ายโดย {taken.get('by', '')} · {_short_when(taken.get('when', ''))}", "note": ""}
        found = self.standard_picture(code, name)
        return {"path": found["path"], "kind": "standard" if found["path"] else "", "source": found["source"],
                "note": found["note"]}

    def real_pictures(self) -> list[str]:
        """Every real picture the program has: of the Part Lists, of the jobs, taken with the phones."""
        rows = [r for m in getattr(self.state, "models", []) for r in m.rows] + [p for j in self.state.jobs for p in j.parts]
        taken = [str(self.data_dir / "photos" / t["file"]) for t in self.data.photos.values()]
        return list(dict.fromkeys(x for x in taken + [getattr(r, "image", "") for r in rows] if x))

    def _name_of(self, code: str) -> str:
        item = self._find()(code)
        if item is not None and item.name:
            return item.name
        row = self._parts().get(_key(code))
        return row.name if row else ""

    def standard_picture(self, code: str, name: str = "") -> dict:
        """{path, source, note, near}: the picture of this part in the standard Part Lists (and the Part Lists of the
        jobs), and when there is none the real picture of the nearest other part (near)."""
        found = self._pictures().find(code, name or self._name_of(code))
        return {"path": found.path, "source": found.source, "note": found.note, "near": found.near}

    def near_path(self, code: str) -> str:
        """The picture of the nearest other part, of a code without a real picture of its own ('' = none)."""
        near = None if self.photo(code)["path"] else self.standard_picture(code)["near"]
        return near["path"] if near else ""

    def _pictures(self) -> PictureFinder:
        """The finder of the real pictures, built again when a Part List, a job or the stock changes."""
        state = self.state
        models = getattr(state, "models", [])
        sign = sign_of(models, state.jobs, state.stock)
        if self._finder is None or self._finder.sign != sign:
            self._finder = PictureFinder(models, state.jobs, state.stock, self._aliases_of, self._hashes)
            self._finder.sign = sign
        return self._finder

    def warm_pictures(self, seconds: float = 0.03) -> bool:
        """Look at new pictures of the Part Lists for a moment (called again until True): the first scan of a phone
        then does not wait for all of them."""
        return self._pictures().warm(seconds)

    def save_photo(self, device: Device, code: str, data: str) -> dict:
        """ถ่ายรูปประกอบจริง: a JPEG / PNG from the phone (base64) becomes the photo of the code (the one before it is
        removed)."""
        if not device.can_change:
            raise MobileError("บทบาท ดูอย่างเดียว – เพิ่มรูปไม่ได้", 403)
        self.keep_photo(code, data, device.name)
        return {"ok": True, "photo": self.photo_json((code or "").strip())}

    def keep_photo(self, code: str, data: str, by: str) -> str:
        """The photo (base64) becomes the one of the code, for a phone or another PC. Returns the name of its file."""
        code = (code or "").strip()
        if not code:
            raise MobileError("ไม่มีรหัสชิ้นส่วน")
        try:
            raw = base64.b64decode((data or "").split(",", 1)[-1], validate=True)
        except (ValueError, TypeError):
            raise MobileError("รูปไม่ถูกต้อง") from None
        if raw[:3] == b"\xff\xd8\xff":
            ext = ".jpg"
        elif raw[:8] == b"\x89PNG\r\n\x1a\n":
            ext = ".png"
        else:
            raise MobileError("รับเฉพาะรูป JPEG / PNG")
        if len(raw) > MAX_PHOTO:
            raise MobileError(f"รูปใหญ่เกินไป (เกิน {MAX_PHOTO // 1_000_000} MB)")
        folder = self.data_dir / "photos"
        folder.mkdir(parents=True, exist_ok=True)
        key = _key(code)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", key).strip("-")[:60] or "part"
        name = f"{safe}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}{ext}"
        (folder / name).write_bytes(raw)
        old = self.data.photos.get(key)
        self.data.photos[key] = {"file": name, "code": code, "by": by, "when": _now()}
        self.save()

        def saved() -> None:  # the one before goes when it is sure that this one stays
            if old and old.get("file") != name:
                (folder / old["file"]).unlink(missing_ok=True)
            self.sharp.ask(str(folder / name))

        after = getattr(self.state, "_after", None)
        after(saved) if after is not None else saved()
        self._event("photo", {"code": code, "by": by})
        return name

    def save_count_sample(self, device: Device, data: str, info: dict | None = None) -> dict:
        """นับอัตโนมัติผิด: the still picture of a count, where it was tapped and how many it found / should be, kept
        on the PC (mobile/count_samples) to check and improve the counting with real photos."""
        try:
            raw = base64.b64decode((data or "").split(",", 1)[-1], validate=True)
        except (ValueError, TypeError):
            raise MobileError("รูปไม่ถูกต้อง") from None
        if raw[:3] != b"\xff\xd8\xff":
            raise MobileError("รับเฉพาะรูป JPEG")
        if len(raw) > 2_500_000:
            raise MobileError("รูปใหญ่เกินไป (เกิน 2.5 MB)")
        folder = self.data_dir / "count_samples"
        folder.mkdir(parents=True, exist_ok=True)
        base = f"count-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
        (folder / f"{base}.jpg").write_bytes(raw)
        keep = {k: v for k, v in (info or {}).items() if k in ("tap", "found", "real", "method", "r", "item", "dots")}
        keep.update(by=device.name, when=_now())
        (folder / f"{base}.json").write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
        self._event("count_sample", {"by": device.name, "file": f"{base}.jpg", "found": keep.get("found"),
                                     "real": keep.get("real")})
        return {"ok": True, "file": f"{base}.jpg"}

    def photo_json(self, code: str, name: str = "") -> dict:
        info = self.photo(code, name)
        taken = self.data.photos.get(_key(code)) or {}
        near = None if info["path"] else self.standard_picture(code, name)["near"]
        return {"has": bool(info["path"]), "kind": info["kind"], "source": info["source"], "note": info["note"],
                "version": taken.get("when", "") if info["kind"] == "taken" else "",
                "near": {k: v for k, v in near.items() if k != "path"} if near else None}

    # ---- โมเดล 3D: worked out by core/part_sim.py until the real drawing is imported --------------------------------
    def _sim(self, code: str, name: str = "", flat=None, spec: str = "", material: str = "", thickness: float = 0
             ) -> SimModel | None:
        """The model of a code, decided once until the drawings, the stock or the Part Lists change (no body is built)."""
        from .part_match import split_code

        base = self._alias_base()
        flats = getattr(self.state.flats, "flats", {})
        sign = (id(base), hash(tuple((k, f.saved, f.revision, f.name, len(f.outline)) for k, f in flats.items())))
        if self._sims["sign"] != sign:
            self._sims = {"sign": sign, "known": {}, "numbers": {}}
        key = (_key(code), name, spec, material, thickness, flat.code if flat else "")
        known = self._sims["known"]
        if key not in known:
            if len(known) > 4000:
                known.clear()
            if flat is None:
                flat = self._flat(code)
            numbers = self._sims["numbers"]
            if not numbers:
                for f in flats.values():
                    if part := split_code(f.code):
                        numbers.setdefault(part.number, []).append(f)
            part = split_code(code)
            known[key] = analyse(code, name, flat=flat, flats=numbers.get(part.number, []) if part else [], spec=spec,
                                 material=material, thickness=thickness)
        return known[key]

    def sim_json(self, code: str, name: str = "", **known) -> dict | None:
        """{has, kind, confirmed, title, version} of the model, None when the part cannot be worked out."""
        model = self._sim(code, name, **known)
        return model.flag() if model else None

    def _relative_name(self, code: str) -> str:
        """The name of the stock item nearest to a code that is not in the stock: same part number, same side, most
        of the code the same."""
        from .part_match import split_code

        part = split_code(code)
        if part is None:
            return ""
        best = ("", 0.0)
        for item in self.state.stock.items:
            other = split_code(item.code)
            if other is None or other.number != part.number or not item.name:
                continue
            mine, theirs = {part.brand, *part.rest}, {other.brand, *other.rest}
            share = 1 + len(mine & theirs) - 0.1 * len(mine ^ theirs) - (3 if {"L", "R"} & (mine ^ theirs) else 0)
            if not best[0] or share > best[1]:
                best = (item.name, share)
        # the sizes are those of the code that was scanned: RRS-A-099-L-72 is 72 high, not 40 as its nearest relative
        sized = any(re.match(r"\d{2,3}", x) for x in part.rest)
        return re.sub(r"(?<![\d.])\d{2,3}(\.\d+)?(?!\d)", "", best[0]).strip() if sized else best[0]

    def still(self, item) -> tuple[Path, SimModel] | None:
        """(file, model) of the simulated picture of a stock item for the PC; the file is drawn when it is first asked for
        (core/still.py), a big one of the same name in the folder `big` when somebody looks closely. None: nothing honest to show."""
        from .still import STYLE

        model = self._sim(item.code, item.name, spec=item.spec, material=item.material)
        if model is None:
            return None
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", _key(item.code) or "x").strip("-")[:40] or "x"
        return self.data_dir / "stills" / f"{safe}-{model.version}-{STYLE}.jpg", model

    def model3d(self, code: str) -> dict:
        """The bodies of the model of a code for the phone (js/sim3d.js)."""
        code = (code or "").strip()
        item = self._find()(code)
        name, borrowed = self._name_of(code), ""
        real = item.code if item else code
        model = self._sim(real, name, spec=item.spec if item else "", material=item.material if item else "")
        if model is None:  # a part of a job that is not kept in the stock, or has a better name there
            p = next((p for j in self.state.jobs for p in j.parts if _key(p.code) == _key(code)), None)
            if p is not None:
                name = p.name
                model = self._sim(real, name, spec=p.spec, material=p.material, thickness=p.thickness)
        if model is None and not name:
            borrowed = self._relative_name(code)
            model = self._sim(real, borrowed)
        if model is None:
            raise MobileError("ยังสร้างโมเดล 3D ของรหัสนี้ไม่ได้ – ชื่อชิ้นงานไม่บอกรูปทรง และยังไม่มีแบบ DWG", 404)
        key = (real, model.version)
        if key not in self._models3d:
            try:
                made = model.to_json()
            except Exception as exc:  # noqa: BLE001 - a drawing the bending cannot read
                log.warning("model of %s: %s", code, exc)
                raise MobileError("สร้างโมเดล 3D ของรหัสนี้ไม่สำเร็จ", 404) from None
            if borrowed:
                made["assumed"].insert(0, f"ไม่พบรหัสนี้ในสต็อก – แสดงทรงของเลขชิ้นส่วนเดียวกัน ({borrowed})")
            self._models3d[key] = made
            while len(self._models3d) > 24:
                self._models3d.popitem(last=False)
        self._models3d.move_to_end(key)
        return self._models3d[key]

    def _location(self, code: str, item=None) -> str:
        return self.state.catalog.location_of(code, item)

    def _slot(self, location: str) -> dict:
        return parse_location(location, self.data.store_map.racks).to_dict()

    # ---- JSON of things -------------------------------------------------------------------------------
    def item_json(self, code: str, location: str = "") -> dict:
        """What the phone shows of a code: the six numbers (made parts) or the balance, where it is kept, its size."""
        find = self._find()
        item = find(code)
        row = self._parts().get(_key(item.code if item else code))
        real = item.code if item else (row.code if row else code)
        name = (item.name if item else "") or (row.name if row else "")
        unit = (item.unit_name if item else "") or (row.unit if row else "") or "ชิ้น"
        kind = item_type(real, name, item.unit_name if item else "")
        flat = self._flat(real)
        loc = location or self._location(real, item)
        out = {
            "found": bool(item or row), "key": _key(real), "code": real, "name": name, "unit": unit,
            "type": kind, "type_name": ITEM_TYPES.get(kind, ""), "location": loc,
            "slot": self._slot(loc) if loc else None,
            "group": self.state.catalog.group_of(real, name) if kind in MADE_TYPES or row else "",
            "brand": brand_of(real), "side": side_of(real, name),
            "on_hand": _n(item.on_hand if item else (row.on_hand if row else 0)),
            "min": _n(item.min_qty if item else 0), "max": _n(item.max_qty if item else 0),
            "material": (flat.material if flat else "") or (item.material if item else ""),
            "thickness": _n(flat.thickness if flat else 0), "spec": item.spec if item else "",
            "size": "", "has_outline": bool(flat and flat.outline), "outline_code": flat.code if flat else "",
        }
        out["photo"] = self.photo_json(real, name)
        out["sim"] = self.sim_json(real, name, flat=flat, spec=out["spec"], material=item.material if item else ""
                                   ) if out["found"] else None
        out["has_image"] = out["photo"]["has"]
        out["group_name"] = group_name(out["group"]) if out["group"] else ""
        if flat is not None and flat.outline:
            w, h = flat.size
            out["size"] = f"{w:.0f} × {h:.0f} มม."
        if row is not None:
            out.update({"reserved": _n(row.reserved), "free": _n(row.free), "wip": {k: _n(v) for k, v in row.wip.items()},
                        "wip_text": row.wip_text, "incoming": _n(row.incoming), "need": _n(row.need),
                        "short": _n(row.short), "status": row.status, "jobs": row.jobs})
        else:
            out.update({"reserved": 0, "wip": {}, "wip_text": "", "incoming": 0, "need": 0, "jobs": [],
                        **(self.stock_numbers(item) if item else {"free": 0, "short": 0, "status": "-"})})
        return out

    def stock_numbers(self, item) -> dict:
        """{free, short, status} of a stock item: what no job has asked for, what the jobs still lack."""
        row = self._parts().get(_key(item.code)) if item.code else None
        if row is not None and row.item is not None:
            status = row.status if row.status != "-" else "หมด"
            return {"free": _n(row.free), "short": _n(row.short), "status": status if item.on_hand >= 0 or row.short else "ยอดติดลบ"}
        low = bool(item.min_qty and item.on_hand < item.min_qty)
        return {"free": _n(item.on_hand), "short": 0, "status": "ยอดติดลบ" if item.on_hand < 0 else "ต่ำกว่า Min" if low else
                "พอ" if item.on_hand > 0 else "หมด"}

    def part_json(self, job: Job, i: int) -> dict:
        p = job.parts[i]
        waiting = p.waiting()
        find = self._find()
        item = find(p.code)
        loc = self._location(p.code, item)
        flat = self._flat(p.drawing_code or p.code) or self._flat(p.code)
        nxt = next(iter(waiting), "")
        out = {
            "job_no": job.job_no, "index": i, "key": _key(p.code), "code": p.code, "name": p.name, "unit": p.unit,
            "drawing_code": p.drawing_code, "required": _n(p.required), "from_stock": _n(p.from_stock),
            "to_make": _n(p.to_make), "finished": _n(p.finished), "received": _n(p.received), "issued": _n(p.issued),
            "route": [{"step": s, "done": _n(p.done_at(s)), "waiting": _n(waiting.get(s, 0)),
                       "scrapped": _n(p.scrapped.get(s, 0))} for s in p.route],
            "status": p.status, "status_text": p.status_text, "progress": round(p.progress, 3), "next_step": nxt,
            "next_qty": _n(waiting.get(nxt, 0)), "scrapped": _n(p.scrapped_total), "location": loc,
            "slot": self._slot(loc) if loc else None, "material": p.material or (flat.material if flat else ""),
            "thickness": _n(p.thickness or (flat.thickness if flat else 0)), "spec": p.spec, "remark": p.remark,
            "has_outline": bool(flat and flat.outline), "outline_code": flat.code if flat else "",
            "photo": self.photo_json(p.code, p.name), "sim": self.sim_json(p.code, p.name, flat=flat),
        }
        out["has_image"] = out["photo"]["has"]
        return out

    def job_json(self, job: Job, readiness: bool = False) -> dict:
        today = date.today()
        try:
            days = (date.fromisoformat(job.due[:10]) - today).days if job.due else None
        except ValueError:
            days = None
        waiting: dict[str, float] = {}
        for p in job.parts:
            for s, q in p.waiting().items():
                waiting[s] = waiting.get(s, 0) + q
        groups = job_readiness(job, self.state.catalog, self.state.stock)
        out = {"job_no": job.job_no, "title": job.title or job.model, "model": job.model, "customer": job.customer,
               "vehicle": job.vehicle, "body": job.body, "sets": _n(job.sets), "due": job.due,
               "due_text": thai_date(job.due), "days_left": days, "status": job.status,
               "closed": job.status in CLOSED, "overdue": job.overdue, "progress": round(job.progress, 3),
               "ready_pct": round(job_ready_pct(groups), 3), "parts": len(job.parts),
               "parts_done": sum(1 for p in job.parts if p.status in (DONE, FROM_STOCK)),
               "waiting": {s: _n(q) for s, q in sorted(waiting.items(), key=lambda kv: _step_order(kv[0]))}}
        if readiness:
            out["groups"] = [{"group": g.group, "name": g.name, "pct": round(g.pct, 3), "complete": g.complete,
                              "required": _n(g.required), "ready": _n(g.ready), "missing": g.missing_text()}
                             for g in groups]
        return out

    # ---- reading -----------------------------------------------------------------------------------
    def hello(self, device: Device) -> dict:
        from .. import APP_NAME, __version__

        return {"app": APP_NAME, "version": __version__, "server": socket.gethostname(), "time": _now(),
                "device": device.to_json(), "roles": ROLES, "steps": STEPS,
                "groups": [{"key": g, "name": GROUP_NAMES[g]} for g in GROUP_ORDER],
                "scrap_reasons": SCRAP_REASONS, "problem_topics": PROBLEM_TOPICS, "events": self.version,
                "online_url": self.online_url, "online_short": self.online_short, "doc_types": PHONE_DOCS,
                "reject_reasons": REJECT_REASONS, "count_direct": bool(self.data.option("count_direct"))}

    def dashboard(self, device: Device | None = None) -> dict:
        jobs = [j for j in self.state.jobs if j.status not in CLOSED]
        today = date.today().isoformat()
        soon = (date.today() + timedelta(days=3)).isoformat()
        wip: dict[str, float] = {}
        for j in jobs:
            for p in j.parts:
                for s, q in p.waiting().items():
                    wip[s] = wip.get(s, 0) + q
        done_today = scrap_today = 0.0
        for j in self.state.jobs:
            for e in j.log:
                if e.when[:10] != today:
                    continue
                if e.step in STEPS:
                    done_today += e.qty
                elif e.step.startswith(SCRAP):
                    scrap_today += e.qty
        parts = self._parts().values()
        short = [r for r in parts if r.short > 0]
        low = [r for r in parts if not r.short and r.min_qty and r.free < r.min_qty]
        order = sorted(jobs, key=lambda j: (not j.overdue, j.due or "9999", j.job_no))
        mine = []
        if device is not None and device.station:
            mine = self.queue(device.station)[:5]
        return {
            "open_jobs": len(jobs), "overdue": sum(1 for j in jobs if j.overdue),
            "due_soon": sum(1 for j in jobs if j.due and not j.overdue and today <= j.due[:10] <= soon),
            "wip": {s: _n(q) for s, q in sorted(wip.items(), key=lambda kv: _step_order(kv[0]))},
            "wip_total": _n(sum(wip.values())), "done_today": _n(done_today), "scrap_today": _n(scrap_today),
            "short": len(short), "below_min": len(low),
            "short_items": [{"code": r.code, "name": r.name, "short": _n(r.short), "location": r.location}
                            for r in sorted(short, key=lambda r: -r.short)[:5]],
            "problems": [s.to_json() for s in self.data.inbox if s.kind == "problem" and s.is_open][-10:][::-1],
            "inbox": sum(1 for s in self.data.inbox if s.kind != "problem" and s.is_open),
            "alerts": self.alerts() if device is None or device.role in BUY_ROLES else None,
            "jobs": [self.job_json(j) for j in order[:6]], "my_queue": mine, "events": self.version,
        }

    def jobs(self, include_closed: bool = False) -> list[dict]:
        jobs = [j for j in self.state.jobs if include_closed or j.status not in CLOSED]
        jobs.sort(key=lambda j: (j.status in CLOSED, not j.overdue, j.due or "9999", j.job_no))
        return [self.job_json(j) for j in jobs]

    def job(self, job_no: str) -> dict:
        job = self._job(job_no)
        out = self.job_json(job, readiness=True)
        out["parts_list"] = [self.part_json(job, i) for i in range(len(job.parts))]
        out["log"] = [asdict(e) for e in job.log[-30:][::-1]]
        return out

    def stations(self) -> list[dict]:
        out = []
        for step in STEPS:
            pieces, lines, jobs = 0.0, 0, set()
            for j in self.state.jobs:
                if j.status in CLOSED:
                    continue
                for p in j.parts:
                    q = p.waiting().get(step, 0)
                    if q > 0:
                        pieces += q
                        lines += 1
                        jobs.add(j.job_no)
            out.append({"step": step, "pieces": _n(pieces), "lines": lines, "jobs": len(jobs)})
        return out

    def queue(self, step: str) -> list[dict]:
        """Parts waiting at a step over the open jobs: late jobs first, then by the due date."""
        if step not in STEPS:
            raise MobileError(f"ไม่มีขั้น {step}")
        rows = []
        for j in self.state.jobs:
            if j.status in CLOSED:
                continue
            for i, p in enumerate(j.parts):
                q = p.waiting().get(step, 0)
                if q > 0:
                    rows.append((j, i, q))
        rows.sort(key=lambda t: (not t[0].overdue, t[0].due or "9999", t[0].job_no, t[1]))
        out = []
        for j, i, q in rows:
            entry = self.part_json(j, i)
            entry.update({"step": step, "waiting_here": _n(q), "job_title": j.title or j.model, "due": j.due,
                          "due_text": thai_date(j.due), "overdue": j.overdue, "customer": j.customer})
            out.append(entry)
        return out

    def activity(self, limit: int = 30) -> list[dict]:
        rows = []
        for j in self.state.jobs:
            for e in j.log[-limit:]:
                rows.append({"when": e.when, "kind": "scrap" if e.step.startswith(SCRAP) else "record",
                             "job_no": j.job_no, "code": e.code, "name": e.name, "step": e.step, "qty": _n(e.qty),
                             "note": e.note, "by": e.by or "คอม"})
        for s in self.data.inbox[-limit:]:
            rows.append({"when": s.created, "kind": s.kind, "job_no": s.job_no, "code": s.code, "name": s.name,
                         "step": s.step, "qty": 0, "note": s.summary(), "by": s.by, "status": s.status})
        rows.sort(key=lambda r: r["when"], reverse=True)
        return rows[:limit]

    def search(self, query: str = "", group: str = "", only: str = "", limit: int = 60) -> list[dict]:
        """Made parts (six numbers) and the other stock items, by code / name / location."""
        rows: dict[str, dict] = {}
        for key, r in self._parts().items():
            rows[key] = {"key": key, "code": r.code, "name": r.name, "unit": r.unit, "location": r.location,
                         "group": r.group, "group_name": group_name(r.group), "on_hand": _n(r.on_hand),
                         "free": _n(r.free), "short": _n(r.short), "status": r.status, "made": True,
                         "wip_text": r.wip_text, "min": _n(r.min_qty)}
        for item in self.state.stock.items:
            key = _key(item.code)
            if not key or key in rows:
                continue
            low = bool(item.min_qty and item.on_hand < item.min_qty)
            rows[key] = {"key": key, "code": item.code, "name": item.name, "unit": item.unit_name,
                         "location": self._location(item.code, item), "group": "", "group_name": "",
                         "on_hand": _n(item.on_hand), "free": _n(item.on_hand), "short": 0,
                         "status": "ต่ำกว่า Min" if low else ("พอ" if item.on_hand > 0 else "หมด"), "made": False,
                         "wip_text": "", "min": _n(item.min_qty)}
        out = []
        for r in rows.values():
            if group and r["group"] != group:
                continue
            if only == "short" and not (r["short"] > 0 or r["status"] in ("ขาด", "ต่ำกว่า Min", "หมด")):
                continue
            if only == "made" and not r["made"]:
                continue
            out.append(r)
        order = {g: i for i, g in enumerate(GROUP_ORDER)}
        out.sort(key=lambda r: (not r["made"], order.get(r["group"], 99), r["code"]))
        out = [out[i] for i, _s in find_rows(query, [(r["code"], r["name"], r["location"]) for r in out])]
        return out[:max(1, min(int(limit or 60), 300))]

    def heard(self, device, texts, where: str = "") -> dict:
        """ค้นหาด้วยเสียง: the guesses of the phone → {text: what to search with, hits, said: the first guess}."""
        texts = [str(t)[:200] for t in (texts if isinstance(texts, list) else [texts]) if str(t or "").strip()][:6]
        if not texts:
            raise MobileError("ไม่ได้ยินคำพูด")
        if where == "locations":
            rows = [(r["location"], r["name"]) for r in self.locations("", 2000)]
        elif where == "orders":
            rows = self.order_words(device)
        else:
            rows = {_key(i.code): (i.code, i.name, self._location(i.code, i)) for i in self.state.stock.items if i.code}
            rows.update({k: (r.code, r.name, r.location) for k, r in self._parts().items()})
            rows = rows.values()
        text, hits = choose(texts, rows)
        return {"text": text, "hits": hits, "said": texts[0]}

    def item(self, code: str) -> dict:
        out = self.item_json(code)
        if not out["found"]:
            raise MobileError(f"ไม่พบรหัส {code}", 404)
        key = out["key"]
        moves = [m for m in self.state.ledger.movements if _key(m.code) == key][-8:][::-1]
        out["ordered"] = self.ordered_text(out["code"])
        last = self.counts.last.get(key)
        out["last_count"] = {"when": thai_date(last.when), "counted": _n(last.counted), "by": last.by} if last else None
        out["movements"] = [{"when": m.when, "doc": f"{m.doc_type} {m.doc_no}", "qty": _n(m.qty),
                             "balance": _n(m.balance), "job": m.job} for m in moves]
        out["job_lines"] = [{"job_no": j.job_no, "index": i, "status_text": p.status_text, "need": _n(p.required - p.issued)}
                            for j in self.state.jobs if j.status not in CLOSED
                            for i, p in enumerate(j.parts) if _key(p.code) == key][:12]
        return out

    def outline(self, code: str) -> dict:
        flat = self._flat(code)
        if flat is None or not flat.outline:
            raise MobileError("ยังไม่มีรูปคลี่ของรหัสนี้ (นำเข้าแบบ DWG ก่อน)", 404)
        w, h = flat.size
        tol = max(0.2, max(w, h) / 500)
        loops = [simplify(loop, tol) for loop in flat.outline]
        total = sum(len(lp) for lp in loops)
        if total > 4000:  # very detailed drawings: coarser
            loops = [simplify(loop, tol * total / 2000) for loop in flat.outline]
        return {"code": flat.code, "name": flat.name, "thickness": _n(flat.thickness), "material": flat.material,
                "width": round(w, 1), "length": round(h, 1),
                "loops": [[[round(x, 2), round(y, 2)] for x, y in loop] for loop in loops],
                "bends": [[[round(x, 2), round(y, 2)] for x, y in line] for line in flat.bend_lines],
                "drawing": " ".join(x for x in (flat.drawing_no, f"Rev.{flat.revision}" if flat.revision else "") if x)}

    def resolve(self, texts: list[str]) -> list[dict]:
        """What each QR the camera sees is: a job ticket, a shelf label, a location label or a code."""
        out = []
        for text in list(dict.fromkeys(str(t) for t in texts or []))[:40]:
            out.append(self._resolve_one(text))
        return out

    def _resolve_one(self, text: str) -> dict:
        scan = parse_payload(text)
        base = {"text": text, "kind": scan.kind}
        if scan.kind == "job":
            job = next((j for j in self.state.jobs if j.job_no == scan.job_no), None)
            if job is None:
                return {**base, "found": False, "message": f"ไม่พบงาน {scan.job_no}", "code": scan.code}
            i = scan.line - 1
            if not (0 <= i < len(job.parts)) or (scan.code and _key(job.parts[i].code) != _key(scan.code)):
                i = next((k for k, p in enumerate(job.parts) if _key(p.code) == _key(scan.code)), -1)
            if i < 0:
                return {**base, "found": False, "message": f"ไม่พบ {scan.code} ในงาน {scan.job_no}", "code": scan.code}
            part = self.part_json(job, i)
            return {**base, "found": True, "key": part["key"], "code": part["code"], "name": part["name"],
                    "location": part["location"], "slot": part["slot"], "part": part,
                    "job": {"job_no": job.job_no, "title": job.title or job.model, "due_text": thai_date(job.due),
                            "overdue": job.overdue}}
        if scan.kind == "location":
            return self._location_json(base, scan.location)
        code = scan.code
        item = self.item_json(code, scan.location if scan.kind == "item" else "")
        if item["found"]:
            if scan.kind == "item" and scan.location:
                now = self._location(item["code"], self._find()(item["code"]))
                if now and _key(now) != _key(scan.location):
                    item["moved_to"] = now  # the label is an old one: the item was given another slot since
                item["location"] = scan.location
                item["slot"] = self._slot(scan.location)
            return {**base, "kind": "item", "found": True, "key": item["key"], "code": item["code"],
                    "name": item["name"], "location": item["location"], "slot": item["slot"], "item": item}
        locations = {self._location(r.code, r.item) for r in self._parts().values()} | \
            {v for v in self.state.catalog.locations.values()}
        if scan.kind == "text" and _key(code) in {_key(x) for x in locations if x}:
            return self._location_json(base, code)
        borrowed = self._relative_name(code)
        return {**base, "found": False, "code": code, "message": f"ไม่พบ {code} ในสต็อก", "near_name": borrowed,
                "sim": self.sim_json(code, borrowed) if borrowed or self._flat(code) else None}

    def _location_json(self, base: dict, location: str) -> dict:
        slot = self._slot(location)
        key = _key(location)
        items = []
        seen = set()
        for code, name, on_hand, loc in [(r.code, r.name, r.on_hand, r.location) for r in self._parts().values()] + \
                [(i.code, i.name, i.on_hand, self._location(i.code, i)) for i in self.state.stock.items]:
            if loc and _key(loc) == key and _key(code) not in seen:
                seen.add(_key(code))
                items.append({"key": _key(code), "code": code, "name": name, "on_hand": _n(on_hand)})
        return {**base, "kind": "location", "found": True, "key": "", "code": "", "name": slot.get("rack_name", ""),
                "location": slot["location"], "slot": slot, "items": items[:12], "count": len(items)}

    def store_map(self) -> dict:
        racks = self.data.store_map.racks
        return {"racks": [r.to_dict() | {"where": r.where} for r in racks],
                "aisles": sorted({r.aisle for r in racks})}

    def navigate(self, seen_location: str, target_location: str) -> dict:
        racks = self.data.store_map.racks
        return direction(parse_location(seen_location, racks), parse_location(target_location, racks)).to_dict()

    # ---- production ----------------------------------------------------------------------------------
    def _through(self, name: str, job: Job, part, step: str, qty: float, note: str, by: str) -> float:
        """record_parts / scrap_parts of the program: worked and saved in one, the same way as on the PC."""
        do = getattr(self.state, f"{name}_parts", None)
        if do is not None:
            return do(job, [(part, step, qty)], note, by)[0]
        taken = getattr(job, name)(part, step, qty, note, by)
        if taken:
            self.state.save_jobs()
        return taken

    def record(self, device: Device, job_no: str, index, step: str, qty, note: str = "", code: str = "") -> dict:
        self._need(device)
        job, p = self._job_part(job_no, index)
        self._same_part(p, code)
        if job.status in CLOSED:
            raise MobileError(f"งาน {job_no} ปิดแล้ว")
        if step not in p.route:
            raise MobileError(f"ชิ้นนี้ไม่มีขั้น{step} (ขั้นตอน: {' → '.join(p.route) or 'ไม่มี'})")
        qty = _qty(qty)
        taken = self._through("record", job, p, step, qty, note.strip()[:200], device.name)
        if not taken:
            raise MobileError(f"ขั้น{step} ไม่มีชิ้นรอ – ตรวจขั้นก่อนหน้า")
        self._event("record", (job.job_no, step, taken))
        return {"taken": _n(taken), "part": self.part_json(job, int(index)), "job_status": job.status}

    def scrap(self, device: Device, job_no: str, index, step: str, qty, reason: str = "", code: str = "") -> dict:
        self._need(device)
        job, p = self._job_part(job_no, index)
        self._same_part(p, code)
        if step not in p.route:
            raise MobileError(f"ชิ้นนี้ไม่มีขั้น{step}")
        reason = reason.strip()[:200]
        if not reason:
            raise MobileError("เลือกหรือพิมพ์สาเหตุที่เสีย")
        taken = self._through("scrap", job, p, step, _qty(qty), reason, device.name)
        if not taken:
            raise MobileError(f"ขั้น{step} ไม่มีชิ้นรอให้บันทึกเสีย")
        self._event("scrap", (job.job_no, step, taken))
        return {"taken": _n(taken), "part": self.part_json(job, int(index))}

    def report_problem(self, device: Device, text: str, job_no: str = "", index=None, step: str = "") -> dict:
        if device.revoked:
            raise MobileError("อุปกรณ์นี้ถูกยกเลิกสิทธิ์", 403)
        text = " ".join((text or "").split())[:300]
        if not text:
            raise MobileError("พิมพ์หรือเลือกปัญหาก่อนส่ง")
        code = name = ""
        if job_no:
            job = self._job(job_no)
            if index is not None and str(index) != "":
                _job, p = self._job_part(job_no, index)
                code, name = p.code, p.name
            job_no = job.job_no
        sub = Submission(id=secrets.token_hex(6), kind="problem", by=device.name, device=device.id, status=OPEN,
                         job_no=job_no, text=text, step=step if step in STEPS else "", code=code, name=name)
        self.data.inbox.append(sub)
        self.save()
        self._event("problem", sub)
        return sub.to_json()

    def solve_problem(self, sub_id: str, by: str, device: Device | None = None) -> dict:
        if device is not None and device.role != "planner":
            raise MobileError("หัวหน้างาน/วางแผน เท่านั้นที่ปิดปัญหาได้", 403)
        sub = self._submission(sub_id)
        if sub.kind != "problem":
            raise MobileError("ไม่ใช่การแจ้งปัญหา")
        sub.status, sub.closed, sub.closed_by = SOLVED, _now(), by
        self.save()
        self._event("problem_solved", sub)
        return sub.to_json()

    # ---- counts ----------------------------------------------------------------------------------------
    def submit_count(self, device: Device, lines: list[dict], note: str = "") -> dict:
        sub = self._new_count(device, lines, note)
        self._event("count", sub)
        return sub.to_json()

    def _new_count(self, device: Device, lines: list[dict], note: str = "") -> Submission:
        """The lines a phone counted, in the inbox (nobody told yet)."""
        self._need(device)
        find = self._find()
        out, seen = [], set()
        for raw in lines or []:
            code = str(raw.get("code") or "").strip()
            if not code:
                continue
            counted = _qty(raw.get("counted"), allow_zero=True)
            item = find(code)
            key = _key(item.code if item else code)
            if key in seen:  # counted twice in one session: the last count
                out = [ln for ln in out if ln["key"] != key]
            seen.add(key)
            system = item.on_hand if item else 0
            out.append({"key": key, "code": item.code if item else code, "name": item.name if item else "",
                        "unit": item.unit_name if item else "", "location": str(raw.get("location") or "")
                        or self._location(code, item), "counted": _n(counted), "system": _n(system),
                        "diff": _n(counted - system), "found": item is not None,
                        "method": str(raw.get("method") or "")[:20], "note": str(raw.get("note") or "")[:120]})
        if not out:
            raise MobileError("ยังไม่มีรายการที่นับ")
        sub = Submission(id=secrets.token_hex(6), kind="count", by=device.name, device=device.id, lines=out,
                         text=" ".join((note or "").split())[:200])
        self.data.inbox.append(sub)
        self.save()
        return sub

    # ---- picking -------------------------------------------------------------------------------------------
    def _pick_lines(self, job: Job) -> list[dict]:
        racks = self.data.store_map.racks
        find = self._find()
        lines = []
        for i, p in enumerate(job.parts):
            need = p.required - p.issued
            if need <= 0:
                continue
            ready = p.required if p.to_make <= 0 else min(p.required, p.from_stock + p.finished)
            now = max(0.0, min(need, ready - p.issued))
            item = find(p.code)
            loc = self._location(p.code, item)
            slot = parse_location(loc, racks)
            where = "ใช้จากสต็อก" if p.to_make <= 0 else p.status_text
            if p.to_make > 0 and p.finished >= p.to_make:
                where = "เสร็จ" if p.received >= p.to_make else "เสร็จ รอรับเข้า"
            flat = self._flat(p.drawing_code or p.code) or self._flat(p.code)
            rack = slot.rack
            lines.append({"index": i, "key": _key(item.code if item else p.code), "code": item.code if item else p.code,
                          "name": p.name, "unit": p.unit, "need": _n(need), "pick_now": _n(now), "ready": now > 0,
                          "where": where, "location": loc, "slot": slot.to_dict() if loc else None,
                          "group_name": group_name(self.state.catalog.group_of(item.code if item else p.code, p.name)),
                          "side": side_of(p.code, p.name), "thickness": _n(p.thickness or (flat.thickness if flat else 0)),
                          "material": p.material or (flat.material if flat else ""),
                          "has_outline": bool(flat and flat.outline), "has_image": bool(self.image_path(p.code)),
                          "outline_code": flat.code if flat else "", "sim": self.sim_json(p.code, p.name, flat=flat),
                          "_order": (not now > 0, not loc, rack.aisle if rack else 99, rack.order if rack else 99,
                                     rack.side if rack else "", slot.rack_code, slot.level, slot.column, loc, i)})
        lines.sort(key=lambda ln: ln.pop("_order"))
        return lines

    def picklists(self) -> list[dict]:
        out = []
        for j in self.state.jobs:
            if j.status in CLOSED:
                continue
            lines = self._pick_lines(j)
            if not lines:
                continue
            info = self.job_json(j)
            info.update({"lines": len(lines), "ready_lines": sum(1 for ln in lines if ln["ready"]),
                         "pieces": _n(sum(ln["pick_now"] for ln in lines)),
                         "pending": any(s.kind == "pick" and s.job_no == j.job_no and s.is_open for s in self.data.inbox)})
            out.append(info)
        out.sort(key=lambda r: (-r["ready_lines"] / max(1, r["lines"]), r["due"] or "9999"))
        return out

    def picklist(self, job_no: str) -> dict:
        job = self._job(job_no)
        out = self.job_json(job)
        out["lines"] = self._pick_lines(job)
        return out

    def submit_pick(self, device: Device, job_no: str, lines: list[dict], note: str = "") -> dict:
        self._need(device)
        job = self._job(job_no)
        out = []
        for raw in lines or []:
            try:
                i = int(raw.get("index"))
            except (TypeError, ValueError):
                continue
            if not 0 <= i < len(job.parts):
                continue
            p = job.parts[i]
            self._same_part(p, raw.get("code") or "")
            qty = min(_qty(raw.get("qty"), allow_zero=True), max(0.0, p.required - p.issued))
            if qty <= 0:
                continue
            item = self._find()(p.code)
            out.append({"index": i, "key": _key(item.code if item else p.code), "code": item.code if item else p.code,
                        "name": p.name, "unit": p.unit, "qty": _n(qty), "location": self._location(p.code, item),
                        "verified": bool(raw.get("verified")), "note": str(raw.get("note") or "")[:120]})
        if not out:
            raise MobileError("ยังไม่มีรายการที่หยิบ")
        sub = Submission(id=secrets.token_hex(6), kind="pick", by=device.name, device=device.id, job_no=job.job_no,
                         lines=out, text=" ".join((note or "").split())[:200])
        self.data.inbox.append(sub)
        self.save()
        self._event("pick", sub)
        return sub.to_json()

    # ---- เบิก / รับ สต็อก: a document asked for by a phone, posted when the store confirms it on the PC ---------
    def submit_doc(self, device: Device, doc_type: str, lines: list[dict], job_no: str = "", note: str = "",
                   ref: str = "", vendor: str = "") -> dict:
        self._need(device)
        if doc_type not in PHONE_DOCS:
            raise MobileError("เลือกชนิดเอกสาร เบิก หรือ รับ")
        job_no = (job_no or "").strip()
        if job_no:
            self._job(job_no)
        find = self._find()
        out, seen = [], {}
        for raw in lines or []:
            code = str(raw.get("code") or "").strip()
            if not code:
                continue
            qty = _qty(raw.get("qty"))
            item = find(code)
            key = _key(item.code if item else code)
            if key in seen:  # the same item twice: one line
                out[seen[key]]["qty"] = _n(out[seen[key]]["qty"] + qty)
                continue
            seen[key] = len(out)
            out.append({"key": key, "code": item.code if item else code, "name": item.name if item else "",
                        "unit": item.unit_name if item else "", "qty": _n(qty), "on_hand": _n(item.on_hand if item else 0),
                        "found": item is not None, "location": self._location(code, item),
                        "note": str(raw.get("note") or "")[:120]})
        if not out:
            raise MobileError("ยังไม่มีรายการ")
        sub = Submission(id=secrets.token_hex(6), kind="doc", by=device.name, device=device.id, job_no=job_no,
                         step=doc_type, lines=out, text=" ".join((note or "").split())[:200],
                         ref=" ".join((ref or "").split())[:40], vendor=" ".join((vendor or "").split())[:80])
        self.data.inbox.append(sub)
        self.save()
        self._event("doc", sub)
        return sub.to_json()

    def docs(self, limit: int = 40) -> list[dict]:
        """The stock documents of the program, newest first (เบิก / รับ / ปรับยอด)."""
        rows = []
        for d in self.state.ledger.docs[-limit:][::-1]:
            rows.append({"doc_no": d.doc_no, "doc_type": d.doc_type, "type_name": d.type_name, "date": d.date,
                         "job": d.job, "status": d.status, "remark": d.remark, "lines": len(d.lines),
                         "qty": _n(sum(abs(ln.qty) for ln in d.lines)), "express_no": d.express_no})
        return rows

    def doc(self, doc_no: str) -> dict:
        d = self.state.ledger.find(doc_no)
        if d is None:
            raise MobileError(f"ไม่พบเอกสาร {doc_no}", 404)
        find = self._find()
        out = {"doc_no": d.doc_no, "doc_type": d.doc_type, "type_name": d.type_name, "date": d.date, "job": d.job,
               "status": d.status, "remark": d.remark, "express_no": d.express_no, "lines": []}
        for ln in d.lines:
            item = find(ln.code)
            out["lines"].append({"code": ln.code, "name": ln.name, "qty": _n(ln.qty), "unit": ln.unit,
                                 "on_hand": _n(item.on_hand) if item else None, "remark": ln.remark})
        return out

    # ---- งานผลิต: one part of a job, step by step ---------------------------------------------------------------
    def part_track(self, job_no: str, index) -> dict:
        """ติดตามสถานะรายชิ้น: the part of the job with each step (done / waiting / spoilt), its history (who, when),
        the documents of it and where it is kept."""
        job, part = self._job_part(job_no, index)
        i = job.parts.index(part)
        out = self.part_json(job, i)
        out["job_title"] = job.title or job.model
        out["job_due"] = thai_date(job.due) if job.due else ""
        key = _key(part.code)
        history = [asdict(e) for e in job.log if _key(e.code) == key][::-1]
        out["history"] = history[:60]
        steps = []
        for s in part.route:
            done = part.done_at(s)
            steps.append({"step": s, "done": _n(done), "of": _n(part.to_make), "waiting": _n(part.waiting().get(s, 0)),
                          "scrapped": _n(part.scrapped.get(s, 0)),
                          "last": next((h["when"] for h in history if h["step"] == s), "")})
        out["steps"] = steps
        out["docs"] = [{"doc_no": d.doc_no, "type_name": d.type_name, "date": d.date, "status": d.status,
                        "qty": _n(sum(abs(ln.qty) for ln in d.lines if _key(ln.code) == key))}
                       for d in self.state.ledger.docs if d.job == job.job_no
                       and any(_key(ln.code) == key for ln in d.lines)][::-1][:20]
        return out

    # ---- the inbox on the PC ---------------------------------------------------------------------------
    def _submission(self, sub_id: str) -> Submission:
        sub = next((s for s in self.data.inbox if s.id == sub_id), None)
        if sub is None:
            raise MobileError("ไม่พบรายการ", 404)
        return sub

    def pending(self) -> list[Submission]:
        return [s for s in self.data.inbox if s.is_open]

    def document_for(self, sub: Submission) -> StockDoc:
        """The AJ (count) or PD (pick) a submission makes - not saved."""
        stock = self.state.stock
        if sub.kind == "count":
            lines = [DocLine(ln["code"], ln.get("name", ""), ln["diff"], ln.get("unit", ""), self._warehouse(), 0,
                             f"นับได้ {ln['counted']:g} (ระบบ {ln['system']:g}) · {sub.by}")
                     for ln in sub.lines if ln.get("diff")]
            for line in lines:
                item = self._find()(line.code)
                if item is not None:
                    line.unit_cost = item.unit_cost
            return StockDoc("AJ", remark=f"ตรวจนับด้วยมือถือ ({sub.by})" + (f" · {sub.text}" if sub.text else ""),
                            lines=lines)
        if sub.kind == "pick":
            parts = [Part(part_no=ln["code"], name=ln.get("name", ""), qty=float(ln["qty"]), unit=ln.get("unit", ""))
                     for ln in sub.lines]
            return StockDoc("PD", job=sub.job_no, remark=f"จ่ายชิ้นส่วนประกอบกระบะ – หยิบด้วยมือถือ ({sub.by})",
                            lines=lines_from_parts(parts, stock))
        if sub.kind == "doc":
            lines = []
            for ln in sub.lines:
                item = self._find()(ln["code"])
                lines.append(DocLine(item.code if item else ln["code"], (item.name if item else "") or ln.get("name", ""),
                                     float(ln["qty"]), ln.get("unit", ""), self._warehouse(), item.unit_cost if item else 0,
                                     ln.get("note", "")))
            return StockDoc(sub.step, job=sub.job_no, lines=lines, ref=sub.ref, vendor=sub.vendor,
                            remark=(f"รับตาม {sub.ref}" if sub.ref else PHONE_DOCS.get(sub.step, sub.step)) + f" – จากมือถือ ({sub.by})" + (f" · {sub.text}" if sub.text else ""))
        raise MobileError("รายการนี้ไม่มีเอกสาร")

    def confirm(self, sub_id: str, by: str = "คอม", post: bool = True, actor=None) -> StockDoc | None:
        """Count → AJ, pick → PD; posted at once (post=False: a draft for the เบิก / รับ page). A count where every
        line matches makes no document."""
        sub = self._submission(sub_id)
        if not sub.is_open or sub.kind == "problem":
            raise MobileError("รายการนี้ปิดแล้ว" if not sub.is_open else "ใช้ แก้แล้ว กับการแจ้งปัญหา")
        origin = f"inbox:{sub.id}"
        before = getattr(self.state, "doc_of_origin", lambda _o: None)(origin)
        doc = before or self.document_for(sub)
        can = (lambda perm: access.can(actor, perm)) if actor is not None else getattr(self.state, "can", None)
        if post and doc.doc_type == "AJ" and can is not None and not can(Perm.DOC_POST_AJ):
            post = False  # a count adjustment is saved by accounting: it waits as a draft
        with self._one_save():  # the document, the balances, the job and this entry: all of it or nothing
            if before is None:  # else it was made, and only closing the entry was lost (the PC went off)
                doc.origin = origin
                if sub.kind == "count":
                    self.note_counts(sub.lines, sub.by, sub.created)
                if doc.lines:
                    doc.created_by = f"{sub.by} (มือถือ)"
                    self._make(doc, post, actor)
                else:
                    self.state.save_library()
            sub.doc_no = doc.doc_no
            sub.status, sub.closed, sub.closed_by = CONFIRMED, _now(), by
            self.save()
            self._event("confirmed", sub)
        return doc if doc.lines else None

    def _make(self, doc: StockDoc, post: bool, actor) -> None:
        """The document of a submission, saved (balances and its job too) or as a draft."""
        state = self.state
        if not post:
            doc.doc_no = state.ledger.next_no(doc.doc_type, doc.date)
            state.ledger.docs.append(doc)
            state.save_library()
        elif hasattr(state, "post_job_doc"):
            state.post_job_doc(doc, actor)
        else:
            state.post_doc(doc, actor) if actor is not None else state.post_doc(doc)
            job = next((j for j in state.jobs if j.job_no == doc.job), None) if doc.job else None
            if job is not None:
                mark_document(job, doc)
            state.save_jobs()

    def reject(self, sub_id: str, by: str = "คอม", reason: str = "") -> None:
        sub = self._submission(sub_id)
        sub.reason = reason
        sub.status, sub.closed, sub.closed_by = REJECTED, _now(), by
        self.save()
        self._event("rejected", sub)

    def my_submissions(self, device: Device, limit: int = 20) -> list[dict]:
        return [s.to_json() for s in self.data.inbox if s.device == device.id][-limit:][::-1]

    # ---- store map ---------------------------------------------------------------------------------------
    def all_locations(self) -> list[str]:
        locs = {v for v in self.state.catalog.locations.values() if v}
        locs |= {(i.location or i.shelf) for i in self.state.stock.items if (i.location or i.shelf)}
        return sorted(locs)

    def set_racks(self, racks, seen=None) -> None:
        """The map as somebody made it. `seen` (racks): the map they made it from - only what they changed is changed, and
        NotSaved when one of those racks was changed by somebody else meanwhile."""
        if seen is not None:
            racks, clashes = merge_racks(seen, racks, self.data.store_map.racks)
            if clashes:
                raise NotSaved(clashes=[Clash(key_of("rack", code), why=why, what=f"ชั้นวาง {code}") for code, why in clashes])
        self.data.store_map.racks = list(racks)
        self.save()
        self._event("map")


def _qty(value, allow_zero: bool = False) -> float:
    try:
        q = float(value)
    except (TypeError, ValueError):
        raise MobileError("จำนวนไม่ถูกต้อง") from None
    if math.isnan(q) or q < 0 or (q == 0 and not allow_zero) or q > 1e6:
        raise MobileError("จำนวนไม่ถูกต้อง")
    return q


def _step_order(step: str) -> int:
    return STEPS.index(step) if step in STEPS else 99


def _short_when(when: str) -> str:
    try:
        d = datetime.fromisoformat(when)
    except ValueError:
        return when
    return f"{d.day}/{d.month}/{(d.year + 543) % 100:02d} {d.hour:02d}:{d.minute:02d}"
