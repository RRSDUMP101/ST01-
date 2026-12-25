"""/api/pc/…: what the other PCs ask of the main one (คอมหลายเครื่อง), on the same port as the phones (core/mobile_server.py).
core/pc_client.py is the other end.

Everybody has the same data as records with a revision (core/shelf.py, ui/state.py). A joined PC takes all of them once
(snapshot), hears what changed (changes, a call that waits for news), and sends what its person changed (commit) with the
values it had seen: one that is not true any more refuses the whole set. What must happen only here - numbers, saving and
cancelling documents, counts, the work on a job - is asked for by name (do). Every answer brings what changed meanwhile.

What a call may cost: reading, unpacking and packing are done on the thread of the call; only looking at the data and
changing it runs on the main thread of the program.

Who may: a PC that was paired as a PC (core/pc_devices.py), in the factory's own network, never through the link from
outside. A phone has no business here, and the token of a PC opens nothing of the phones. As soon as there are users, a change
also needs a person who signed in there.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import traceback
import zlib
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs

from .. import __version__
from . import access, certs
from .access import AccessDenied, Perm
from .mobile import MobileError
from .movements import ST_CANCELLED, ST_POSTED
from .pc_devices import LEASE_S, PC_ROLE, LeaseTaken
from .photo_sharp import MAGIC
from .shelf import NotSaved, picture_name, schema_id
from .store_map import Rack
from .users import UserError

ROUNDS = 600_000  # of PBKDF2: the code (15 minutes) cannot be found from its proof
MAX_COMMIT = 64 * 1024 * 1024
MAX_DO = 8 * 1024 * 1024  # a photo as text
MAX_FILE = 8 * 1024 * 1024
MAX_SMALL = 2 * 1024 * 1024
WAIT_S = 20.0
MAX_CHANGES = 200_000
_OP = re.compile(r"[A-Za-z0-9._-]{8,64}")
_DEVICE = re.compile(r"[A-Za-z0-9_-]{1,40}")
_NONCE = re.compile(r"[0-9a-f]{32,64}")
# pictures: the start of the file says what it is
_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".bmp": "image/bmp",
          ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff"}
_SENDMAGIC = (Perm.PLAN, Perm.MASTER_CODES, Perm.STOCK_SOURCES)


class Refuse(Exception):
    """An answer that is not 200."""

    def __init__(self, status: int, why: str, text: str, /, **more):
        super().__init__(text)
        self.status = status
        self.body = {"error": text, "text": text, "why": why, **more}


def bad(text: str = "คำสั่งไม่ถูกต้อง – ยังไม่ได้บันทึก") -> Refuse:
    return Refuse(400, "bad", text)


def make_proof(code: str, nonce: str, ca_der: bytes) -> str:
    """This PC knows the code that is typed on the other one, and this is its certificate."""
    key = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"), nonce.encode("ascii"), ROUNDS)
    said = b"main" + nonce.encode("ascii") + hashlib.sha256(ca_der).hexdigest().encode("ascii")
    return hmac.new(key, said, hashlib.sha256).hexdigest()


def about_this_pc(service) -> dict:
    """For /api/ping in the factory's network: how the other PCs find the main one."""
    return {"host": socket.gethostname(), "main": getattr(service.state, "role", "alone") == "main"}


# --------------------------------------------------------------------------
# The commands of `do` that are not in AppState (ui/state.py: COMMANDS)
# --------------------------------------------------------------------------
def _need(actor, *perms: Perm) -> None:
    if not any(access.can(actor, p) for p in perms):
        raise AccessDenied(perms[0], actor)


def _inbox_confirm(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.PHONE_CONFIRM)
    sub_id = str(a["id"])
    doc = s.confirm(sub_id, actor.name, post=a.get("post") is not False, actor=actor)
    sub = s._submission(sub_id)
    return {"doc_no": doc.doc_no if doc else "", "status": sub.status, "posted": bool(doc and doc.posted_at)}


def _inbox_reject(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.PHONE_CONFIRM)
    sub = s._submission(str(a["id"]))
    if not sub.is_open or sub.kind == "problem":
        raise MobileError(f"รายการนี้ปิดแล้ว ({sub.status})" if not sub.is_open else "ใช้ แก้แล้ว กับการแจ้งปัญหา")
    s.reject(sub.id, actor.name, " ".join(str(a.get("reason") or "").split())[:120])
    s.state.log("phone.reject", "submission", sub.id, reason=sub.reason, actor=actor)
    return {"status": sub.status}


def _problem_solve(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.PRODUCTION_RECORD, Perm.PLAN, Perm.PHONE_CONFIRM)
    sub = s._submission(str(a["id"]))
    if not sub.is_open:
        raise MobileError(f"รายการนี้ปิดแล้ว ({sub.status})")
    return {"status": s.solve_problem(sub.id, actor.name)["status"]}


def _place_set(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.PLAN, Perm.DOC_DRAFT)
    if not isinstance(a.get("codes"), list):
        raise ValueError("ยังไม่ได้เลือกสินค้า")
    return s.put_in_slot(str(a.get("location") or ""), a["codes"], a.get("new_ok") is True,
                         lambda *line: s.state.log(*line, actor=actor))


def _map_set(s, a: dict, actor, device) -> dict:
    """racks: the map as the other PC made it, seen: the one it was made from (without it racks are only added)."""
    _need(actor, Perm.PLAN, Perm.DOC_DRAFT)

    def read(rows) -> list[Rack]:
        if not isinstance(rows, list) or len(rows) > 2000 or not all(isinstance(r, dict) for r in rows):
            raise ValueError("ผังสโตร์ไม่ถูกต้อง")
        racks = [Rack.from_dict({k: v for k, v in r.items() if isinstance(v, (str, int, float))}) for r in rows]
        for r in racks:
            r.name, r.bottom_first, r.left_to_right = str(r.name)[:80], bool(r.bottom_first), bool(r.left_to_right)
        return [r for r in racks if r.code]

    racks = read(a["racks"])
    s.set_racks(racks, read(a.get("seen") or []))
    s.state.log("store.map", "map", "", after={"racks": len(racks)}, actor=actor)
    return {"count": len(racks)}


def _photo_save(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.PLAN, Perm.MASTER_CODES, Perm.DOC_DRAFT, Perm.PRODUCTION_RECORD)
    return {"file": "mobile/photos/" + s.keep_photo(str(a["code"]), str(a["data"]), actor.name)}


def _count_per_day(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.DOC_DRAFT)
    return {"n": s.set_per_day(int(a["n"]))}


def _device_set(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.DEVICE_ADMIN)  # nobody has it from another PC: the phones are looked after at the main one
    known = ("role", "station", "name", "revoked", "can_confirm")
    return {"ok": s.set_device(str(a["id"]), **{k: a[k] for k in known if k in a}) is not None}


def _device_remove(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.DEVICE_ADMIN)
    s.remove_device(str(a["id"]))
    return {"ok": True}


def _bot_docs(s, a: dict) -> list:
    docs = [s.state._doc_named(no) for no in a.get("docs") or []]
    for d in docs:
        if d.status != ST_POSTED:
            raise ValueError(f"{d.doc_no} {d.status} – คีย์เข้า Express ไม่ได้")
        if (d.keyed_at or d.express_no) and a.get("again") is not True:
            raise ValueError(f"{d.doc_no} คีย์เข้า Express แล้ว" + (f" โดย {d.keyed_by}" if d.keyed_by else "")
                             + " – ตรวจใน Express ก่อน")
    return docs


def _bot_claim(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.EXPRESS_KEY)
    if s.bot.taken and s.bot.owner != device.id:  # the first thing to say: who is typing
        s.bot.claim(device.id)
    docs = _bot_docs(s, a)
    return {"lease": s.bot.claim(device.id, device.name), "seconds": int(LEASE_S), "docs": [d.doc_no for d in docs]}


def _bot_renew(s, a: dict, actor, device) -> dict:
    _need(actor, Perm.EXPRESS_KEY)
    return {"lease": s.bot.renew(str(a["lease"]), device.id, device.name), "seconds": int(LEASE_S)}


def _bot_release(s, a: dict, actor, device) -> dict:
    if s.bot.owner == device.id:
        s.bot.release(str(a.get("lease") or ""))
    return {"ok": True}


def _bot_mark(s, a: dict, actor, device) -> dict:
    """A document was typed into Express: 'keyed' = saved there, 'partial' = it is open there and not saved."""
    _need(actor, Perm.EXPRESS_KEY)
    if not s.bot.holds(str(a.get("lease") or ""), device.id):
        s.bot.renew(str(a.get("lease") or ""), device.id, device.name)  # silent for a while: fine when nobody else began
    doc, state = s.state._doc_named(a["doc"]), a["state"]
    now = datetime.now().isoformat(timespec="seconds")
    if state == "keyed":
        doc.keyed_at, doc.key_partial, doc.keyed_by = now, "", actor.name
    elif state == "partial":
        doc.key_partial = now
    else:
        raise ValueError("สถานะการคีย์ไม่ถูกต้อง")
    if doc.status == ST_CANCELLED:  # cancelled while it was typed: it has to go in Express too
        doc.void_in_express = True
    s.state.log("doc.keyed" if state == "keyed" else "doc.key_partial", "doc", doc.doc_no, source="bot", actor=actor)
    s.state.save_library()
    s.state._say("ledger")
    return {"doc_no": doc.doc_no, "keyed_at": doc.keyed_at, "key_partial": doc.key_partial}


# name -> (work, saved: it changes the data, so it is done once per op and all or nothing)
COMMANDS = {
    "inbox.confirm": (_inbox_confirm, True),
    "inbox.reject": (_inbox_reject, True),
    "problem.solve": (_problem_solve, True),
    "place.set": (_place_set, True),
    "map.set": (_map_set, True),
    "photo.save": (_photo_save, True),
    "count.per_day": (_count_per_day, True),
    "device.set": (_device_set, True),
    "device.remove": (_device_remove, True),
    "bot.claim": (_bot_claim, False),
    "bot.renew": (_bot_renew, False),
    "bot.release": (_bot_release, False),
    "bot.mark": (_bot_mark, True),
}


# --------------------------------------------------------------------------
# The calls
# --------------------------------------------------------------------------
class PcApi:
    """One per MobileServer. `h` is the handler of the call (core/mobile_server._Handler)."""

    def __init__(self, hub):
        self.hub = hub
        self.schema = schema_id()
        self._sums: dict[str, tuple[int, int, str]] = {}  # path -> size, time, sha1
        self._lock = threading.Lock()
        self._express: tuple = (None, None, "", b"")  # po_data, move_data, stamp, packed

    @property
    def service(self):
        return self.hub.service

    @property
    def state(self):
        return self.hub.service.state

    # ---- one call ------------------------------------------------------------------------------------------------------
    def handle(self, h, method: str, name: str, query: str) -> None:
        from .mobile_server import Busy

        q = {k: v[-1] for k, v in parse_qs(query).items()}  # as it is written: a name of a file, a revision
        try:
            self._handle(h, method, name, q)
        except Refuse as e:
            self._refuse(h, e.status, e.body)
        except MobileError as e:
            self._refuse(h, e.status, {"error": str(e), "text": str(e), "why": "large" if e.status == 413 else "bad"})
        except Busy:
            self._refuse(h, 503, {"error": "เครื่องหลักกำลังทำงานอื่นอยู่ – ลองอีกครั้ง", "why": "busy"})
        except (ConnectionError, TimeoutError, OSError) as e:
            if isinstance(e, (ConnectionError, TimeoutError)):
                h.close_connection = True
                return
            traceback.print_exc()
            self._refuse(h, 500, {"error": "เครื่องหลักอ่านหรือเขียนไฟล์ไม่ได้", "why": "error"})
        except Exception:  # noqa: BLE001 - the other PC gets a message, this one the trace
            traceback.print_exc()
            self._refuse(h, 500, {"error": "เกิดข้อผิดพลาดในโปรแกรมบนเครื่องหลัก", "why": "error"})

    def _refuse(self, h, status: int, body: dict) -> None:
        try:
            self._drain(h)
            self._send(h, body, status)
        except OSError:
            h.close_connection = True

    @staticmethod
    def _drain(h) -> None:
        """What was sent and not read would be taken for the next call of the connection; nothing of it is kept."""
        if h.command != "POST" or hasattr(h, "_body"):
            return
        h._body = b""
        try:
            left = int(h.headers.get("Content-Length") or 0)
        except ValueError:
            left = MAX_COMMIT + 1
        if not 0 <= left <= 4 * MAX_COMMIT:
            h.close_connection = True
            return
        while left > 0:
            piece = h.rfile.read(min(left, 65536))
            if not piece:
                h.close_connection = True
                return
            left -= len(piece)

    @staticmethod
    def _send(h, obj, status: int = 200, headers: dict | None = None) -> None:
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")
        headers = {"Cache-Control": "no-store", **(headers or {})}
        if len(data) > 1024 and "gzip" in (h.headers.get("Accept-Encoding") or ""):
            data = gzip.compress(data, 1)  # quick: the network in a factory is fast enough
            headers |= {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
        h.send_bytes(status, data, "application/json; charset=utf-8", headers)

    def _handle(self, h, method: str, name: str, q: dict) -> None:
        if h.remote:
            raise Refuse(403, "remote", "คอมเครื่องอื่นใช้ข้อมูลร่วมกันได้เฉพาะในเครือข่ายของโรงงาน")
        if (method, name) == ("GET", "proof"):
            self._send(h, self._proof(h, q))
            return
        auth = h.headers.get("Authorization") or ""
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        device = self.hub.call(self.service.authenticate, token, h.where)
        if device is None:
            raise Refuse(401, "device", "คอมเครื่องนี้ยังไม่ได้เชื่อมกับเครื่องหลัก หรือถูกยกเลิกแล้ว")
        if device.role != PC_ROLE:
            raise Refuse(403, "not_pc", "ส่วนนี้สำหรับคอมเท่านั้น")
        if getattr(self.state, "role", "") != "main":
            raise Refuse(403, "not_main", "เครื่องนี้ไม่ได้เป็นเครื่องหลัก หรือปิดการใช้ร่วมกันแล้ว")
        word = (h.headers.get("X-Session") or "")[:100]
        route = {
            ("GET", "hello"): lambda: self.hub.call(self.hello, device, word),
            ("GET", "snapshot"): self._snapshot,
            ("GET", "changes"): lambda: self._changes(device, word, token, h.where, q),
            ("GET", "op"): lambda: self.hub.call(self._op_known, device, q),
            ("GET", "users"): lambda: self.hub.call(self._user_list),
            ("GET", "files"): self._files,
            ("POST", "commit"): lambda: self._commit(device, word, self._json(h, MAX_COMMIT)),
            ("POST", "do"): lambda: self._do(device, word, self._json(h, MAX_DO)),
            ("POST", "signin"): lambda: self.hub.call(self._signin, device, self._json(h, MAX_SMALL)),
            ("POST", "signout"): lambda: self.hub.call(self._signout, device, word),
            ("POST", "leave"): lambda: self.hub.call(self._leave, device),
        }.get((method, name))
        if route is not None:
            if method == "POST":
                if name in ("commit", "do"):
                    self._same_schema(h)
                    self.hub.call(self._person, device, word)  # before a large body is read
                elif name in ("signout", "leave"):
                    h.read_body(MAX_SMALL)
            self._send(h, route())
        elif name == "file":
            self._file(h, method, device, word, q)
        elif (method, name) == ("GET", "express"):
            self._send_express(h)
        else:
            raise Refuse(404, "bad", "ไม่พบคำสั่งนี้")

    def _same_schema(self, h) -> None:
        if (h.headers.get("X-Schema") or "") != self.schema:
            raise Refuse(409, "schema", "โปรแกรมคนละรุ่นกับเครื่องหลัก – ดูได้อย่างเดียว กรุณาอัปเดต", schema=self.schema,
                         version=__version__)

    @staticmethod
    def _json(h, limit: int) -> dict:
        """The body, read as it is: digits.load_json would change texts, and then what the other PC saw would not be the
        same as what is here."""
        size = h.headers.get("Content-Length") or "0"
        if size.isdigit() and int(size) > limit:  # said before it is read, and then it is let through and forgotten (_drain)
            raise MobileError("ข้อมูลใหญ่เกินไป", 413)
        raw = h.read_body(limit)
        if (h.headers.get("Content-Encoding") or "").lower() == "gzip":
            packed = zlib.decompressobj(31)
            try:
                raw = packed.decompress(raw, limit + 1)
            except zlib.error:
                raise bad("ข้อมูลไม่ถูกต้อง") from None
            if len(raw) > limit:
                raise MobileError("ข้อมูลใหญ่เกินไป", 413)
        try:
            data = json.loads(raw or b"{}", parse_constant=_no_number)
            if b"\\ud" in raw.lower():  # half a character: it could never be written to a file
                json.dumps(data, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError):  # also of the text itself
            raise bad("ข้อมูลไม่ถูกต้อง") from None
        if not isinstance(data, dict):
            raise bad("ข้อมูลไม่ถูกต้อง")
        return data

    # ---- joining -------------------------------------------------------------------------------------------------------
    def _proof(self, h, q: dict) -> dict:
        nonce = q.get("nonce", "")
        if not _NONCE.fullmatch(nonce):
            raise bad("ข้อมูลไม่ถูกต้อง")
        if not self.hub.allow_pair_try(f"pc {h.client_ip}"):
            raise Refuse(429, "tries", "ลองเชื่อมหลายครั้งเกินไป รอ 10 นาที")
        code = self.hub.call(self.service.pc_code) if getattr(self.state, "role", "") == "main" else ""
        if not code:
            raise Refuse(403, "code", "เครื่องนี้ยังไม่ได้เปิดรหัสให้คอมเครื่องใหม่ – กด + เพิ่มคอม ที่เครื่องหลัก")
        folder = self.hub.cert_dir
        return {"ca": certs.ca_pem(folder).decode("ascii"), "proof": make_proof(code, nonce, certs.ca_der(folder)),
                "schema": self.schema, "version": __version__}

    def pair(self, h, body: dict) -> dict:
        """POST pair with {"kind": "pc"} (the server counted the tries)."""
        if h.remote:
            raise Refuse(403, "remote", "เชื่อมคอมเครื่องใหม่ได้เฉพาะในเครือข่ายของโรงงาน")
        if getattr(self.state, "role", "") != "main":
            raise Refuse(403, "not_main", "เครื่องนี้ไม่ได้เป็นเครื่องหลัก")

        def work() -> dict:
            device, token = self.service.pair_pc(body.get("code", ""), body.get("name", ""), h.where,
                                                 h.headers.get("User-Agent", ""))
            self.state.log("pc.joined", "device", device.id, after={"name": device.name, "role": device.pc_role},
                           actor=access.SYSTEM)
            return {"token": token, "device": device.to_json(), "hello": self.hello(device, "")}

        return self.hub.call(work)

    # ---- reading -------------------------------------------------------------------------------------------------------
    def hello(self, device, word: str) -> dict:
        s, state = self.service, self.state
        user = s.session_user(device, word)
        self._list_of_the_day()
        return {
            "lib_id": state.lib_id, "rev": state.rev, "schema": self.schema, "version": __version__,
            "host": socket.gethostname(), "signin": s.signin_on, "user": _user(user) if user else None,
            "actor": _actor(s.pc_actor(device, user)),
            "counts": {"docs": len(state.ledger.docs), "jobs": len(state.jobs), "items": len(state.stock.items)},
            "express": self._express_stamp(), "device": device.to_json(), "http_port": self.hub.http_port,
            "time": datetime.now().isoformat(timespec="seconds"),
        }

    def _snapshot(self) -> dict:
        rev, records = self.state.snapshot()  # a copy of the table: packed here, on this thread
        return {"rev": rev, "records": records}

    def _changes(self, device, word: str, token: str, where: str, q: dict) -> dict:
        """Waits on this thread; the window of the main PC never does."""
        rev, end = q.get("rev", ""), time.monotonic() + WAIT_S
        while True:
            left = end - time.monotonic()
            out = self.state.wait_changes(rev, max(0.0, min(1.0, left)))  # in short steps: the server may be stopped
            if out.get("snapshot") or out["rev"] != rev or left <= 0 or not self.hub.running:
                break

        def still_there() -> dict:
            if self.service.authenticate(token, where) is not device:  # removed while it waited
                raise Refuse(401, "device", "คอมเครื่องนี้ถูกยกเลิกแล้ว")
            self._list_of_the_day()
            return {"signed_in": self.service.session_user(device, word) is not None, "express": self._express_stamp()}

        return {**out, **self.hub.call(still_there)}

    def _list_of_the_day(self) -> None:
        """What to count today is chosen by the main PC alone; a joined PC must have it also when nobody opened that page
        at the main PC. The next call for news brings it."""
        if self.state.stock.items and self.service.counts.day != date.today().isoformat():
            self.service.count_items()

    def _op_known(self, device, q: dict) -> dict:
        """Was this request done? `device`: this PC was joined again since it sent it and has another name on the list; the
        number of a request is a random word, so nobody asks about the work of others by chance."""
        before = q.get("device", "")
        if before and not _DEVICE.fullmatch(before):
            raise bad()
        op = self._op_id(device, q.get("id"))
        done, answer = self.state.op_answer(f"{before}:{q['id']}" if before else op)
        if not done:
            return {"known": False}
        return {"known": True, "answer": answer, **(self.state.changes_since(q["rev"]) if q.get("rev") else {})}

    # ---- people --------------------------------------------------------------------------------------------------------
    def _user_list(self) -> list:
        return [{"id": u.id, "name": u.name, "roles": list(u.roles), "disabled": u.disabled} for u in self.state.users.users]

    def _free(self) -> None:
        """A window of this PC asks something in the middle of a piece of work (one_save): the work of others must not
        become part of it. Nothing was done; the other PC sends the same again."""
        if self.state.in_work:
            raise Refuse(503, "busy", "เครื่องหลักกำลังบันทึกงานอยู่ – ลองอีกครั้ง")

    def _person(self, device, word: str) -> access.Actor:
        """Who changes something there, now: a user who was switched off a minute ago is nobody."""
        user = self.service.session_user(device, word)
        if user is None and self.service.signin_on:
            raise Refuse(401, "session", "ต้องเข้าสู่ระบบก่อน – ใส่ชื่อและ PIN อีกครั้ง")
        return self.service.pc_actor(device, user)

    def _signin(self, device, body: dict) -> dict:
        users = self.state.users
        if not users.active:
            raise Refuse(403, "pin", self.state.users_problem or "เครื่องหลักยังไม่ได้ตั้งชื่อผู้ใช้")
        try:
            user = users.check(str(body.get("user") or "")[:40], str(body.get("pin") or "")[:40])
            if user.must_change and body.get("new_pin"):  # set by an administrator for the first time: now one of their own
                users.set_pin(user.id, str(body["new_pin"])[:40])
                self._log_there("user.pin", user.id, self.service.pc_actor(device, user), device)
        except UserError as e:
            who, why = str(body.get("user") or "")[:40], str(e)
            self.state.run_remote("", access.SYSTEM, lambda: self.state.log(
                "user.sign_in_failed", "user", who, reason=why, actor=access.SYSTEM), device.name)
            raise Refuse(403, "pin", why) from None
        if user.must_change:
            return {"session": "", "user": _user(user), "actor": _actor(access.VIEWER)}  # nothing before that
        word = self.service.start_session(device, user)
        actor = self.service.pc_actor(device, user)
        self._log_there("user.sign_in", user.id, actor, device)
        return {"session": word, "user": _user(user), "actor": _actor(actor)}

    def _signout(self, device, word: str) -> dict:
        user = self.service.session_user(device, word)
        if self.service.end_session(device) and user is not None:
            self._log_there("user.sign_out", user.id, self.service.pc_actor(device, user), device)
        return {"ok": True}

    def _leave(self, device) -> dict:
        """That PC stops sharing: it takes itself off the list, its token is worth nothing any more."""
        self.service.remove_device(device.id)
        self.state.log("pc.left", "device", device.id, after={"name": device.name}, actor=access.SYSTEM)
        return {"ok": True}

    def _log_there(self, action: str, user_id: str, actor, device) -> None:
        self.state.run_remote("", actor, lambda: self.state.log(action, "user", user_id, actor=actor), device.name)

    # ---- changing ------------------------------------------------------------------------------------------------------
    @staticmethod
    def _op_id(device, op) -> str:
        if not isinstance(op, str) or not _OP.fullmatch(op):
            raise bad()
        return f"{device.id}:{op}"

    def _work(self, base: str, fn) -> dict:
        """A refusal also brings what changed meanwhile: the other PC shows that first, and then says why."""
        try:
            return fn()
        except AccessDenied as e:
            raise Refuse(403, "denied", str(e), **self._since(base)) from e
        except NotSaved as e:
            raise Refuse(409, "clash", e.text, **{**e.to_json(), **self._since(base)}) from e
        except (MobileError, LeaseTaken) as e:
            raise Refuse(409, "clash", str(e), clash=[], **self._since(base)) from e

    def _since(self, base: str) -> dict:
        self.service._cache.clear()  # may be worked out from what was taken back
        return self.state.changes_since(base)

    def _commit(self, device, word: str, body: dict) -> dict:
        op, base = self._op_id(device, body.get("op")), str(body.get("base") or "")
        changes, strict, log = body.get("changes"), body.get("strict") or [], body.get("log") or []
        if (not isinstance(changes, list) or len(changes) > MAX_CHANGES or not isinstance(log, list)
                or not isinstance(strict, list) or not all(isinstance(x, str) for x in strict)):
            raise bad()

        def work() -> dict:
            self._free()
            actor = self._person(device, word)
            return self._work(base, lambda: self.state.commit_remote(op, base, changes, strict, log, actor, device.name))

        return self.hub.call(work)

    def _do(self, device, word: str, body: dict) -> dict:
        op, base = self._op_id(device, body.get("op")), str(body.get("base") or "")
        name, args = body.get("name"), body.get("args") or {}
        state = self.state
        if not isinstance(name, str) or not isinstance(args, dict) or name not in COMMANDS and name not in state.COMMANDS:
            raise bad("ไม่พบคำสั่งนี้")

        def work() -> dict:
            self._free()
            actor = self._person(device, word)
            if name not in COMMANDS:
                return self._work(base, lambda: state.remote_do(op, base, name, args, actor, device.name))
            do, saved = COMMANDS[name]

            def run() -> dict:
                try:
                    return do(self.service, args, actor, device)
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as e:
                    good = isinstance(e, ValueError) and str(e) and not isinstance(e, UnicodeError)
                    raise NotSaved(str(e) if good else "คำสั่งไม่ถูกต้อง – ยังไม่ได้บันทึก") from e

            def all_of_it() -> dict:
                answer = state.run_remote(op, actor, run, device.name) if saved else run()
                return {**state.changes_since(base), "answer": answer}

            return self._work(base, all_of_it)

        return self.hub.call(work)

    # ---- pictures ------------------------------------------------------------------------------------------------------
    def _roots(self) -> dict[str, Path]:
        """The folders whose pictures the records name, as they are called on every PC."""
        phones = Path(self.service.data_dir)
        return {"images": self.state.data_dir() / "images", "mobile/photos": phones / "photos",
                "mobile/count_samples": phones / "count_samples"}

    def _sum(self, path: Path) -> tuple[int, str]:
        st = path.stat()
        known = self._sums.get(str(path))
        if known is None or known[:2] != (st.st_size, st.st_mtime_ns):
            with open(path, "rb") as fh:
                known = (st.st_size, st.st_mtime_ns, hashlib.file_digest(fh, "sha1").hexdigest())
            self._sums[str(path)] = known
        return known[0], known[2]

    def _files(self) -> list:
        out = []
        for name, root in self._roots().items():
            for path in sorted(root.rglob("*")) if root.is_dir() else ():
                if path.suffix.lower() not in MAGIC or path.is_symlink():
                    continue
                try:
                    size, sha1 = self._sum(path)
                except OSError:
                    continue  # replaced this very moment
                out.append({"name": f"{name}/{path.relative_to(root).as_posix()}", "size": size, "sha1": sha1})
        return out

    def _path(self, name: str) -> tuple[str, Path]:
        """(its folder, where it is) of a picture; only below the folders above, whatever the name says."""
        for top, root in self._roots().items():
            if not name.startswith(top + "/"):
                continue
            parts = name[len(top) + 1:].split("/")
            path = root.joinpath(*parts)
            if len(parts) <= 6 and picture_name(name) and path.resolve().is_relative_to(root.resolve()):
                return top, path
            break
        raise bad("ชื่อรูปไม่ถูกต้อง")

    def _file(self, h, method: str, device, word: str, q: dict) -> None:
        top, path = self._path(q.get("name", ""))
        if method == "GET":
            if not path.is_file():
                raise Refuse(404, "gone", "ไม่มีรูปนี้แล้ว")
            h.send_bytes(200, path.read_bytes(), _TYPES[path.suffix.lower()], {"Cache-Control": "no-store"})
            return
        self._same_schema(h)
        actor = self.hub.call(self._person, device, word)
        if top != "images":
            raise bad("รูปถ่ายของมือถือส่งด้วยคำสั่ง photo.save")
        if not any(access.can(actor, p) for p in _SENDMAGIC):
            raise Refuse(403, "denied", str(AccessDenied(_SENDMAGIC[0], actor)))
        data = h.read_body(MAX_FILE)
        if not data.startswith(MAGIC[path.suffix.lower()]):
            raise bad("ไฟล์นี้ไม่ใช่รูป")
        sha1 = hashlib.sha1(data).hexdigest()
        with self._lock:  # two PCs that import the same workbook
            if path.is_file() and (there := self._sum(path)[1]) not in (sha1, q.get("was", "")):
                raise Refuse(409, "exists", "มีรูปอื่นชื่อนี้อยู่แล้ว", sha1=there)
            if not path.is_file() or self._sum(path)[1] != sha1:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f".{secrets.token_hex(6)}.tmp")
                try:
                    with open(tmp, "wb") as fh:
                        fh.write(data)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, path)
                finally:
                    tmp.unlink(missing_ok=True)
        self._send(h, {"name": q["name"], "size": len(data), "sha1": sha1})

    # ---- what the main PC read from Express -----------------------------------------------------------------------------
    def _express_stamp(self) -> str:
        """Another one whenever Express was read again (the program makes new objects then)."""
        po, moves = self.state.po_data, self.state.move_data
        with self._lock:
            if self._express[0] is not po or self._express[1] is not moves:
                stamp = secrets.token_hex(8) if po is not None or moves is not None else ""
                self._express = (po, moves, stamp, b"")
            return self._express[2]

    def _send_express(self, h) -> None:
        stamp = self._express_stamp()
        po, moves, stamp, packed = self._express
        etag = f'"{stamp}"'
        if h.headers.get("If-None-Match") == etag:
            h.send_response(304)
            h.send_header("ETag", etag)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        if not packed:
            data = {"po": po.to_dict() if po is not None else None, "moves": moves.to_dict() if moves is not None else None}
            packed = gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 5)
            with self._lock:
                if self._express[2] == stamp:
                    self._express = (po, moves, stamp, packed)
        headers = {"Cache-Control": "no-store", "ETag": etag}
        if "gzip" in (h.headers.get("Accept-Encoding") or ""):
            headers |= {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
        else:
            packed = gzip.decompress(packed)
        h.send_bytes(200, packed, "application/json; charset=utf-8", headers)


def _user(user) -> dict:
    return {"id": user.id, "name": user.name, "roles": list(user.roles), "must_change": user.must_change}


def _actor(actor: access.Actor) -> dict:
    return {"id": actor.id, "name": actor.name, "roles": list(actor.roles), "perms": sorted(p.value for p in actor.perms)}


def _no_number(text: str):
    raise ValueError(f"{text} is not a number")
