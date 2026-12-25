"""A joined PC and its main PC (คอมหลายเครื่อง), the Qt side of core/pc_client.py.

    PcLink         AppState.link: every save goes through it to the main PC; a thread of its own hears what the others
                   change, another one fetches their pictures, a third one writes the copy on this PC
    Refresher      shows changes of others - not while somebody is typing or a window is open (also on the main PC)
    RemoteUsers    the users of the main PC; the PIN is checked there
    RemoteService  what the phones sent, read from the copy; confirming … is done by the main PC
    show_unsaved   sys.excepthook: "ยังไม่ได้บันทึก" is always said to the person, whichever page it was

"Saved" is only said after the main PC wrote it to its disk. When its answer is lost nobody knows whether it was saved:
the request is kept in <copy>/pending.json (written before it is sent) and until it is settled - the main PC is asked
for its number, and it is sent again under the same number when it never arrived - nothing else can be saved here.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import weakref
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QAbstractItemView, QApplication, QLineEdit, QMessageBox, QPlainTextEdit, QTextEdit

from ..core import access, fileio, joining, shelf
from ..core.access import AccessDenied, Perm
from ..core.joining import LinkInfo
from ..core.mobile import MobileError, MobileService
from ..core.pc_client import LinkError, NewCertificate, NoAnswer, PcClient, Refused
from ..core.shelf import NotSaved
from ..core.users import User, UserError
from .state import FREE_COMMANDS, AppState

CONNECTING, ONLINE, OFFLINE, VERSION, REMOVED, OTHER = "connecting", "online", "offline", "version", "removed", "other"
NOT_MAIN, CERTIFICATE = "not_main", "certificate"  # it is there: it stopped sharing / it has a new certificate
FREE = FREE_COMMANDS | {"bot.claim", "bot.renew", "bot.release"}  # change no records: asked again without harm
WAITS = (1, 2, 3, 5, 10, 15)  # seconds between two tries to reach the main PC
COPY_MS = 5000
TOO_OLD = 12 * 3600  # seconds: a request nobody settled for so long is not sent again, a person looks

T_UNKNOWN = ("สัญญาณหลุดระหว่างบันทึก – กำลังตรวจกับเครื่องหลักว่าบันทึกแล้วหรือยัง ห้ามทำซ้ำ")
T_VERSION = "โปรแกรมคนละรุ่นกับเครื่องหลัก – ดูได้อย่างเดียว กรุณาอัปเดต"
T_REMOVED = "เครื่องหลักยกเลิกการเชื่อมของเครื่องนี้แล้ว – ดูได้อย่างเดียว เชื่อมใหม่ได้ที่หน้า ตั้งค่า"
T_OTHER = "เครื่องหลักใช้ข้อมูลชุดอื่นแล้ว – ดูได้อย่างเดียว เชื่อมใหม่ได้ที่หน้า ตั้งค่า"
T_NOT_MAIN = "เครื่องหลักปิดการใช้ร่วมกันแล้ว – ดูได้อย่างเดียว ให้เปิดที่หน้า ตั้งค่า › คอมหลายเครื่อง ของเครื่องหลัก"
T_CERTIFICATE = "เครื่องหลักเปลี่ยนใบรับรองแล้ว – ดูได้อย่างเดียว ต้องเชื่อมใหม่ด้วยรหัสใหม่ที่หน้า ตั้งค่า"
T_SIGNIN = "หมดเวลาเข้าสู่ระบบ – เข้าสู่ระบบใหม่แล้วทำอีกครั้ง (ยังไม่ได้บันทึก)"
T_AT_MAIN = "ทำได้ที่เครื่องหลักเท่านั้น"
UNSAVED = "ยังไม่ได้บันทึก"
COMMAND_NAMES = {
    "doc.post": "บันทึกเอกสาร", "doc.cancel": "ยกเลิกเอกสาร", "doc.express_no": "ใส่เลขที่ Express", "doc.void_done": "ยกเลิกใน Express แล้ว",
    "doc.undo_cancelled": "แก้ยอดในใบงานของเอกสารที่ยกเลิก", "job.record": "บันทึกงานผลิต", "job.scrap": "บันทึกของเสีย",
    "count.save": "บันทึกยอดนับ", "inbox.confirm": "ยืนยันรายการจากมือถือ", "inbox.reject": "ไม่รับรายการจากมือถือ",
    "problem.solve": "ปิดเรื่องที่แจ้งปัญหา", "place.set": "ตั้งตำแหน่งเก็บ", "map.set": "แก้ผังสโตร์", "photo.save": "บันทึกรูปของ",
    "count.per_day": "ตั้งจำนวนที่นับต่อวัน", "bot.mark": "จดผลการคีย์เข้า Express"}


@contextmanager
def _wait_cursor():
    if QApplication.instance() is None:
        yield
        return
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


def actor_of(data: dict) -> access.Actor:
    """Who works at this PC, with the rights the main PC gives (the person's, as far as this PC may have them)."""
    known = {p.value for p in Perm}
    perms = frozenset(Perm(p) for p in data.get("perms") or () if p in known)
    return access.Actor(str(data.get("id") or "viewer"), str(data.get("name") or ""), tuple(data.get("roles") or ()), "pc",
                        perms=perms)


def clock(when: datetime | None) -> str:
    if when is None:
        return "–"
    return f"{when:%H:%M}" if when.date() == date.today() else f"{when:%d/%m %H:%M}"


def describe_request(state: AppState, pending: dict) -> str:
    """What the open request was to do, in words: a person has to look for it."""
    body = pending.get("body") or {}
    lines: list[str] = []
    if pending.get("path") == "commit":
        for c in body.get("changes") or ():
            record = c.get("new")
            if record is None:
                text = state.shelf.truth.get(c["k"]) if state.shelf is not None else None
                record = json.loads(text) if text else {}
            kind = shelf.kind_of(c["k"])
            if "f" in c:
                for f, part, _was, now in c["f"]:
                    if f != shelf.PLACE:
                        value = f" → {now}" if isinstance(now, (str, int, float)) and str(now).strip() else ""
                        lines.append(shelf.describe(c["k"], f + (f".{part}" if part else ""), record) + value[:60])
            else:
                lines.append(shelf.describe(c["k"], "", record) + (" (ลบ)" if "del" in c else " (ใหม่)"))
                if kind == "doc" and "new" in c:
                    lines += _doc_lines(record)
    else:
        name, args = str(body.get("name") or ""), body.get("args") or {}
        lines.append(COMMAND_NAMES.get(name, name))
        new = args.get("new") if isinstance(args.get("new"), dict) else None
        doc_no = args.get("doc") or (new or {}).get("doc_no")
        doc = state.ledger.find(str(doc_no)) if doc_no else None
        if doc_no:
            lines[0] += f" {doc_no}"
        if new or doc is not None:
            raw = new or doc.to_dict()
            lines[0] += "".join(f" · {x}" for x in (raw.get("doc_type"), raw.get("job") and f"งาน {raw['job']}") if x)
            lines += _doc_lines(raw)
        if args.get("job"):
            lines[0] += f" · งาน {args['job']}"
        for no, x in (args.get("numbers") or {}).items():
            lines.append(f"{no} → {x.get('number') if isinstance(x, dict) else x}")
        for x in args.get("rows") or ():
            code = x.get("code") or x.get("name") or ""
            many = x.get("counted", x.get("qty", x.get("after", "")))
            lines.append(" ".join(str(v) for v in (code, x.get("step"), many) if v not in (None, "")))
        for key in ("codes", "docs"):
            lines += [str(x) for x in args.get(key) or ()]
        for key in ("code", "location"):
            if isinstance(args.get(key), str) and args[key]:
                lines.append(args[key])
        if name.startswith(("inbox.", "problem.")) and state.mobile is not None:
            sub = next((s for s in state.mobile.data.inbox if s.id == args.get("id")), None)
            if sub is not None:
                lines += [f"ส่งโดย {sub.by}" + (f" · งาน {sub.job_no}" if sub.job_no else ""),
                          *(f"{x.get('code') or x.get('name') or ''} × {x.get('qty', x.get('counted', ''))}" for x in sub.lines
                            if isinstance(x, dict))]
    lines = [x for x in dict.fromkeys(lines) if x]
    more = f"\n… และอีก {len(lines) - 12} รายการ" if len(lines) > 12 else ""
    return "\n".join("• " + x for x in lines[:12]) + more


def _doc_lines(raw: dict) -> list[str]:
    return [f"{x.get('code') or x.get('name')} × {x.get('qty', 0):g}" for x in raw.get("lines") or () if isinstance(x.get("qty", 0), (int, float))]


# --------------------------------------------------------------------------
# The link
# --------------------------------------------------------------------------
class PcLink(QObject):
    online_changed = Signal()  # connected, lost, other version, a lost answer settled … (see .mode, .why_not)
    signed_out = Signal()  # the main PC ended the sign-in of the person here
    news = Signal(str)  # something to say to the person that is not the answer to a click
    pictures_changed = Signal()
    _heard = Signal(str, object)  # from the threads

    def __init__(self, state: AppState, info: LinkInfo, parent=None):
        super().__init__(parent)
        self.state, self.info = state, info
        self.mode = CONNECTING
        self.hello: dict = {}
        self.pending: dict | None = None  # the request whose answer was lost
        self._folder = state.data_dir()  # of the copy: also when this PC goes on with other data
        self.copy_ms, self.waits = COPY_MS, WAITS
        self.client = PcClient(info)
        self.client.schema = shelf.schema_id()
        self._stop = threading.Event()
        self._hurry = threading.Event()  # try to reach it now
        self._clients: list[PcClient] = [self.client]
        self._thread: threading.Thread | None = None
        self._files: dict[str, str] | None = None  # the pictures of the main PC: name -> sha1
        self._shas: dict[str, tuple[int, int, str]] = {}
        self._file_lock = threading.Lock()
        self._file_thread: threading.Thread | None = None
        self._files_again = False
        self._copy_thread: threading.Thread | None = None
        self._copy_due = False
        self._settle_at = 0.0
        self._settle_timer = QTimer(self)  # not only with the next news, that may be 20 seconds away
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._settle)
        self._express = ""
        self._heard.connect(self._on_heard, Qt.QueuedConnection)
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._copy_now)
        state.link = self
        state.users = RemoteUsers(self)
        state.users_problem = ""
        self._read_pending()
        self._read_express()

    # ---- start / stop ----
    def start(self) -> None:
        if self._thread is None:
            feed = self.client.clone()
            self._clients.append(feed)
            self._feed_client = feed
            self._thread = threading.Thread(target=self._listen, args=(feed,), daemon=True, name="pc-feed")
            self._thread.start()

    def close(self) -> None:
        """The program closes, or this PC stops sharing."""
        self._stop.set()
        self._hurry.set()
        if self.client.session:
            self.sign_out()
        for client in self._clients:
            client.close()
        for thread in (self._thread, self._file_thread, self._copy_thread):
            if thread is not None and thread.is_alive():
                thread.join(3)
        if self._copy_due and self.state.link is self and self.state.shelf is not None and self.state.rev:
            self._copy_timer.stop()
            self._write(self.state.copy_job())
        self._copy_due = False
        for client in self._clients:
            client.drop()

    @property
    def closed(self) -> bool:
        return self._stop.is_set()

    def try_now(self) -> None:
        self._hurry.set()

    def say_goodbye(self) -> bool:
        """This PC stops sharing: the main PC takes it off its list. False: it could not be told, a person removes it there."""
        if self.mode != ONLINE:
            return False
        try:
            self.client.post("pc/leave", {}, timeout=5)
        except LinkError:
            return False
        self._use_session("")
        return True

    # ---- how it stands ----
    @property
    def online(self) -> bool:
        return self.mode == ONLINE and self.pending is None and not self._stop.is_set()

    @property
    def why_not(self) -> str:
        """Why nothing can be saved now ('' = it can)."""
        if self.pending is not None:
            return T_UNKNOWN
        return {ONLINE: "", VERSION: T_VERSION, REMOVED: T_REMOVED, OTHER: T_OTHER, NOT_MAIN: T_NOT_MAIN, CERTIFICATE: T_CERTIFICATE,
                CONNECTING: "กำลังเชื่อมกับเครื่องหลัก – ดูได้อย่างเดียวจนกว่าจะเชื่อมได้"}.get(
            self.mode, f"ติดต่อเครื่องหลักไม่ได้ – ดูได้อย่างเดียว ข้อมูลถึง {clock(self.fresh)} น. · กำลังลองใหม่")

    @property
    def fresh(self) -> datetime | None:
        """How new what is shown is."""
        if self.state.fresh_at is not None:
            return self.state.fresh_at
        try:
            return datetime.fromtimestamp((self.state.data_dir() / "library.json").stat().st_mtime)
        except OSError:
            return None

    @property
    def status(self) -> str:
        """The line in the status bar."""
        return f"● เชื่อมกับ {self.info.host or 'เครื่องหลัก'} · ข้อมูลล่าสุด {clock(self.fresh)}" if self.online else self.why_not

    def _set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self._told()

    def _told(self) -> None:
        self.online_changed.emit()
        self.state.link_changed.emit()

    # ---- the thread that listens ----
    def _listen(self, client: PcClient) -> None:
        with contextlib.suppress(RuntimeError):  # the program closes: the object behind the signal is gone
            self._listen_on(client)

    def _missed(self) -> None:
        """Nobody at the address that worked last: said at once, the search goes on. (A reason that is known stays.)"""
        if self.mode in (ONLINE, CONNECTING):
            self._heard.emit(OFFLINE, None)

    def _listen_on(self, client: PcClient) -> None:
        rev, tries, here = "", 0, False
        while not self._stop.is_set():
            try:
                word = client.session = self.client.session  # who is signed in when this question leaves
                if not here:
                    client.find(self._missed)
                    hello = client.get("pc/hello", timeout=15)
                    if hello.get("lib_id") != self.info.lib_id:
                        self._heard.emit(OTHER, None)
                        self._pause(30)
                        continue
                    if hello.get("schema") != self.client.schema:
                        self._heard.emit(VERSION, hello)
                        self._pause(30)
                        continue
                    news = None
                    if not rev or rev.partition(":")[0] != str(hello.get("rev")).partition(":")[0]:
                        news = client.get("pc/snapshot")
                        rev = news["rev"]
                    self._heard.emit("hello", (hello, news, word))
                    here, tries = True, 0
                    self._ask_express(client, str(hello.get("express") or ""))
                    word = client.session = self.client.session
                news = client.get("pc/changes", timeout=60, rev=rev)
                if news.get("snapshot"):
                    news = {**client.get("pc/snapshot"), "snapshot": True}
                rev = news["rev"]
                self._heard.emit("news", {**news, "word": word})
                self._ask_express(client, str(news.get("express", self._express) or ""))
                if "mobile" in (news.get("sections") or ()):  # maybe the role of this PC was changed
                    word = client.session = self.client.session
                    self._heard.emit("hello", (client.get("pc/hello", timeout=15), None, word))
            except Refused as e:
                here = False
                if e.status == 401 and e.why == "device":
                    self._heard.emit(REMOVED, None)
                    self._pause(60)
                    continue
                self._heard.emit(NOT_MAIN if e.why == "not_main" else OFFLINE, None)
                self._pause(self.waits[min(tries, len(self.waits) - 1)])
                tries += 1
            except (LinkError, KeyError, TypeError, ValueError) as e:
                if not here:  # a connection that broke is tried again at once, without a word
                    self._heard.emit(CERTIFICATE if isinstance(e, NewCertificate) else OFFLINE, None)
                    self._pause(self.waits[min(tries, len(self.waits) - 1)])
                    tries += 1
                here = False

    def _pause(self, seconds: float) -> None:
        self._hurry.wait(seconds)
        self._hurry.clear()

    def _ask_express(self, client: PcClient, stamp: str) -> None:
        """What the main PC read of Express (POs, movements): a joined PC does not open the Express folder itself."""
        if stamp == self._express or self._stop.is_set():
            return
        answer = client.send("GET", "pc/express")
        if answer.status == 200:
            self._heard.emit("express", answer.json())
            self._express = stamp

    @Slot(str, object)
    def _on_heard(self, kind: str, data) -> None:
        if self._stop.is_set() or self.state.link is not self:
            return
        if kind == "hello":
            self._greeted(*data)
        elif kind == "news":
            self._take(data)
            if self.pending is not None:
                self._settle()
            # somebody may have signed in while this question waited: the answer is about the one before
            if data.get("signed_in") is False and self.client.session and data.get("word") == self.client.session:
                self._session_over()
        elif kind == "express":
            self._take_express(data)
            self._write_express(data)
        elif kind == "files":
            self.pictures_changed.emit()
        elif kind == "copied":
            if self._copy_due:
                self._copy_timer.start(self.copy_ms)
        else:
            if kind == VERSION:
                self.hello = data
            self._set_mode(kind)

    def _greeted(self, hello: dict, snapshot: dict | None, word: str = "") -> None:
        """word: who was signed in here when it was asked."""
        first = self.mode != ONLINE
        self.hello = hello
        if snapshot is not None:
            self._take({**snapshot, "snapshot": True})
        users = self.info.users
        if hello.get("signin") and (first or not users):
            try:
                users = [u for u in self.client.get("pc/users", timeout=15).get("list", []) if isinstance(u, dict)]
            except LinkError:
                pass
        host, signin = str(hello.get("host") or self.info.host), bool(hello.get("signin"))
        now = (self.info.host, self.info.http_port, self.info.signin, self.info.users, list(self.info.addresses))
        device = str((hello.get("device") or {}).get("id") or "")
        renamed, self.info.device = bool(device) and device != self.info.device, device or self.info.device
        self.info.host, self.info.signin, self.info.users = host, signin, users if signin else []
        self.info.http_port = int(hello.get("http_port") or self.info.http_port)
        if first or renamed or now != (host, self.info.http_port, signin, self.info.users, self.info.addresses):
            self._save_info()
        self.mode = ONLINE
        if self.pending is not None:
            self._settle()
        if signin and word != self.client.session:
            pass  # signed in or out meanwhile: hello is about the one before
        elif self.client.session and signin and not hello.get("user"):
            self._session_over()
        elif not signin or self.client.session:
            actor = actor_of(hello.get("actor") or {})
            if (actor, actor.perms) != (self.state.actor, self.state.actor.perms):
                self.state.set_actor(actor)
        elif self.state.actor.id != access.VIEWER.id:  # users were set up at the main PC meanwhile: who is it?
            self.state.set_actor(access.VIEWER)
            self.signed_out.emit()
        if first:
            self._told()
            self.fetch_files()
        self.bring_over()

    def _save_info(self) -> None:
        try:
            self.info.save(self.state.base_dir())
        except OSError:
            pass  # only the last address and the names: the next time

    # ---- changes of others, and the answers to changes of this PC ----
    def _take(self, feed: dict) -> None:
        rev, records = feed.get("rev"), feed.get("records")
        if rev is None or records is None:
            return
        if feed.get("snapshot"):
            boot, _c, n = rev.partition(":")
            mine, _c, have = self.state.rev.partition(":")
            if boot == mine and n.isdigit() and have.isdigit() and int(n) < int(have):
                return  # it was on its way while this PC got something newer
            self.state.take_snapshot(rev, records)
            changed = True
        else:
            changed = self.state.take(rev, records) and bool(records)
        if changed:
            self._copy_due = True
            if not self._copy_timer.isActive():
                self._copy_timer.start(self.copy_ms)
            if feed.get("snapshot") or {"models", "jobs", "mobile"} & set(feed.get("sections") or ()):
                self.fetch_files()

    def _take_answer(self, answer: dict) -> None:
        """What changed until and with this request. When everything must be fetched again and that does not work, the
        thread does it: the change itself is saved."""
        if answer.get("snapshot"):
            try:
                answer = {**self.client.get("pc/snapshot"), "snapshot": True}
            except LinkError:
                return
        self._take(answer)

    # ---- saving ----
    def commit(self, changes: list, log: list, strict: tuple = ()) -> None:
        """AppState: what was changed here goes to the main PC, all or nothing (NotSaved)."""
        self._ready()
        with _wait_cursor():
            self._send_pictures(changes)
            answer = self._change("commit", {"strict": list(strict), "changes": changes, "log": log})
            self._take_answer(answer)

    def do(self, name: str, **args) -> dict:
        """A command of the main PC (AppState.COMMANDS and those of the phones' data); its answer."""
        self._ready()
        if name in FREE:
            with _wait_cursor():
                answer = self._ask_free(name, args)
        else:
            self.state.save_now()  # what was typed before belongs to it
            with _wait_cursor():
                answer = self._change("do", {"name": name, "args": args})
        self._take_answer(answer)
        return answer.get("answer") or {}

    def _ready(self) -> None:
        if self.pending is not None and self.mode == ONLINE:
            self._settle()
        if not self.online:
            raise NotSaved(self.why_not or T_UNKNOWN)

    def _new_op(self) -> str:
        return secrets.token_hex(12)

    def _ask_free(self, name: str, args: dict) -> dict:
        body = {"op": self._new_op(), "base": self.state.rev, "name": name, "args": args}
        for last in (False, True):
            try:
                return self.client.post("pc/do", body, timeout=30)
            except Refused as e:
                if e.status not in (500, 503) or last:
                    self._refused(e)
            except NoAnswer as e:
                if last or not e.sent:
                    self._lost()
                    raise NotSaved(self.why_not) from e
        raise NotSaved(UNSAVED)

    def _change(self, path: str, body: dict) -> dict:
        """Send a change under its own number, and find out what became of it."""
        body = {"op": self._new_op(), "base": self.state.rev, **body}
        self._keep({"path": path, "body": body, "at": time.time(), "device": self.info.device})
        try:
            return self._until_known(path, body)
        except NoAnswer as e:
            if not e.sent:  # it never left this PC
                self._keep(None)
                self._lost()
                raise NotSaved(self.why_not) from e
            self._lost()
            raise NotSaved(T_UNKNOWN) from e

    def _until_known(self, path: str, body: dict) -> dict:
        """The answer of the main PC. NoAnswer(sent) when it stays unknown (.pending is kept then)."""
        failed = 0
        for turn in range(4):
            try:
                answer = self.client.post(f"pc/{path}", body)
                self._keep(None)
                return answer
            except NoAnswer as e:
                if not e.sent and turn == 0:
                    raise
            except Refused as e:
                if e.status not in (500, 503):
                    self._keep(None)
                    self._refused(e)
                failed += e.status == 500
            known = self._known(body["op"])
            if known is not None:
                self._keep(None)
                return known
            if failed >= 2:
                self._keep(None)
                raise NotSaved("เครื่องหลักบันทึกไม่ได้ – ยังไม่ได้บันทึก ลองอีกครั้ง หรือให้ IT ตรวจที่เครื่องหลัก")
        raise NoAnswer(T_UNKNOWN, True)

    def _known(self, op: str, device: str = "") -> dict | None:
        """Was this request done? Its answer, or None. NoAnswer(sent) when nobody can say now. device: this PC as it was
        called when it sent it, if it was joined again since."""
        try:
            data = self.client.get("pc/op", timeout=20, id=op, rev=self.state.rev, **({"device": device} if device else {}))
        except NoAnswer as e:
            raise NoAnswer(e.text, True) from e
        except Refused as e:
            raise NoAnswer(e.text, True) from e
        return data if data.get("known") else None

    def _refused(self, e: Refused) -> None:
        """Nothing was saved: the newest values are on the screen before the person reads why. Always raises."""
        if "records" in e.data or e.data.get("snapshot"):
            self._take_answer(e.data)
        if e.why == "clash":
            raise NotSaved.from_json(e.data) from e
        if e.why == "schema":
            self._set_mode(VERSION)
            raise NotSaved(T_VERSION) from e
        if e.why == "session":
            QTimer.singleShot(0, self._session_over)
            raise NotSaved(T_SIGNIN) from e
        if e.why == "device":
            self._set_mode(REMOVED)
            raise NotSaved(T_REMOVED) from e
        if e.why == "not_main":
            self._set_mode(NOT_MAIN)
            self._hurry.set()
            raise NotSaved(T_NOT_MAIN) from e
        raise NotSaved(e.text) from e

    def _lost(self) -> None:
        self._set_mode(OFFLINE)
        self._hurry.set()
        if self._thread is not None:
            self._feed_client.close()  # the thread waits on a dead connection: it looks for the main PC now

    # ---- a lost answer ----
    def _pending_file(self) -> Path:
        return self._folder / "pending.json"

    def _keep(self, pending: dict | None) -> None:
        """On the disk before the request leaves: also after a power cut it is known that something is open."""
        before, self.pending = self.pending, pending
        try:
            if pending is None:
                self._pending_file().unlink(missing_ok=True)
            else:
                fileio.atomic_write_text(self._pending_file(), json.dumps(pending, ensure_ascii=False))
        except OSError as e:
            if pending is not None:
                self.pending = before
                raise NotSaved("เขียนลงดิสก์ของเครื่องนี้ไม่ได้ – ยังไม่ได้บันทึก") from e

    def _read_pending(self) -> None:
        try:
            data = json.loads(self._pending_file().read_text(encoding="utf-8"))
            if data["path"] in ("commit", "do") and data["body"]["op"]:
                self.pending = {"path": data["path"], "body": data["body"], "at": float(data["at"]),
                                "device": str(data.get("device") or "")}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self._pending_file().unlink(missing_ok=True)  # cut off while it was written: it was never sent

    def open_request(self) -> str:
        """What is not known yet, in words ('' = nothing is open)."""
        return describe_request(self.state, self.pending) if self.pending is not None else ""

    def set_aside(self) -> str:
        """This PC stops working with that main PC: the open request is never sent again. Its file stays for IT, under
        another name. What it was, in words."""
        text = self.open_request()
        if self.pending is not None:
            self.pending = None
            file = self._pending_file()
            try:
                os.replace(file, file.with_name(f"pending-{datetime.now():%Y%m%d-%H%M%S}.json"))
            except OSError:
                pass
        return text

    def use_address(self, address: str, port: int) -> None:
        """The main PC is somewhere else now (asked there first: pc_client.ask_there)."""
        self.info.addresses = [address, *(a for a in self.info.addresses if a != address)][:8]
        self.info.port = port
        self._save_info()
        self.try_now()
        self._told()

    @Slot()
    def _settle(self) -> None:
        """Find out about the request whose answer was lost; one that never arrived is sent again under its number."""
        pending = self.pending
        if pending is None or self.mode != ONLINE or self._stop.is_set():
            return  # with the next hello
        wait = self._settle_at - time.monotonic()
        if wait > 0:
            self._settle_timer.start(int(wait * 1000) + 10)
            return
        self._settle_at = time.monotonic() + 3
        before = pending.get("device") or ""  # joined again since: the main PC knows the request under the old name
        before = before if before != self.info.device else ""
        try:
            answer = self._known(pending["body"]["op"], before)
            if answer is None:
                if before:  # sent again it would be a new request: never without a person
                    text = describe_request(self.state, pending)
                    self._keep(None)
                    self.news.emit("รายการที่ค้างตอนสัญญาณหลุด ไม่พบว่าบันทึกที่เครื่องหลัก – โปรแกรมไม่ได้ส่งซ้ำให้ เพราะเครื่องนี้เชื่อมใหม่แล้ว "
                                   f"ตรวจแล้วทำใหม่\n\n{text}")
                    self._told()
                    return
                if time.time() - pending["at"] > TOO_OLD:
                    self._keep(None)
                    self.news.emit("รายการที่ค้างตอนสัญญาณหลุดยังไม่ได้บันทึก และเก่าเกินกว่าจะส่งซ้ำเอง – ตรวจแล้วทำใหม่")
                    self._told()
                    return
                answer = self._until_known(pending["path"], pending["body"])
        except NoAnswer:
            self._settle_timer.start(3000)  # still open
            return
        except NotSaved as e:
            self._keep(None)
            self.news.emit(f"รายการที่ค้างตอนสัญญาณหลุด ยังไม่ได้บันทึก\n{e.text}")
            self._told()
            return
        self._keep(None)
        self._take_answer(answer)
        self.news.emit("รายการที่ค้างตอนสัญญาณหลุด บันทึกที่เครื่องหลักแล้ว – ไม่ต้องทำซ้ำ")
        self._told()

    # ---- who works here ----
    def sign_in(self, user_id: str, pin: str, new_pin: str = "") -> dict:
        """The answer of pc/signin; UserError with the words of the main PC. new_pin: for a PIN that must be changed first."""
        if self.mode != ONLINE:
            raise UserError(self.why_not)
        try:
            with _wait_cursor():
                answer = self.client.post(
                    "pc/signin", {"user": user_id, "pin": pin, **({"new_pin": new_pin} if new_pin else {})}, timeout=20)
        except LinkError as e:
            raise UserError(e.text) from e
        self._use_session(str(answer.get("session") or ""))
        return answer

    def sign_out(self) -> None:
        """Locked, somebody else, or closed."""
        if not self.client.session:
            return
        try:
            if self.mode == ONLINE:
                self.client.post("pc/signout", {}, timeout=3)
        except LinkError:
            pass  # it ends by itself after 12 hours
        self._use_session("")

    def _use_session(self, session: str) -> None:
        for client in self._clients:
            client.session = session

    @Slot()
    def _session_over(self) -> None:
        if self.client.session:
            self._use_session("")
            self.state.set_actor(access.VIEWER)
            self.signed_out.emit()

    # ---- pictures ----
    def _sha(self, path: Path) -> str:
        try:
            st = path.stat()
        except OSError:
            return ""
        known = self._shas.get(str(path))
        if known is None or known[:2] != (st.st_size, st.st_mtime_ns):
            known = self._shas[str(path)] = (st.st_size, st.st_mtime_ns, joining.file_sha1(path))
        return known[2]

    def _send_pictures(self, changes: list) -> None:
        """The pictures these changes name, when the main PC does not have them: before the change itself."""
        names = dict.fromkeys(_pictures_in(changes))
        if not names:
            return
        root = self.state.data_dir()
        try:
            for name in names:
                path = Path(shelf.local_path(shelf.DATA + name, root))
                sha = self._sha(path)
                if not sha:
                    continue
                if self._files is None:
                    self._files = self._list(self.client)
                if self._files.get(name) == sha:
                    continue
                data = path.read_bytes()
                try:
                    self.client.put_file(name, data, self._files.get(name, ""))
                except Refused as e:
                    if e.why != "exists":
                        raise
                    self._files = self._list(self.client)  # somebody put another one there meanwhile
                    if self._files.get(name) != sha:
                        self.client.put_file(name, data, self._files.get(name, ""))
                self._files = {**self._files, name: sha}
        except Refused as e:
            self._refused(e)
        except NoAnswer as e:
            self._lost()
            raise NotSaved(self.why_not) from e
        except OSError as e:
            raise NotSaved(f"อ่านรูปไม่ได้ – ยังไม่ได้บันทึก ({e.strerror or e})") from e

    @staticmethod
    def _list(client: PcClient) -> dict[str, str]:
        return {str(f["name"]): str(f["sha1"]) for f in client.get("pc/files").get("list", [])}

    def fetch_files(self) -> None:
        """Pictures of the main PC that this one does not have yet, in the background."""
        with self._file_lock:
            self._files_again = True
            if self._file_thread is not None or self._stop.is_set() or self._thread is None:
                return
            self._file_thread = threading.Thread(target=self._fetch, daemon=True, name="pc-files")
            self._file_thread.start()

    def _fetch(self) -> None:
        client, root = self.client.clone(), self.state.data_dir()
        self._clients.append(client)
        try:
            while True:
                with self._file_lock:
                    if not self._files_again or self._stop.is_set():
                        self._file_thread = None
                        return
                    self._files_again = False
                before, there, got = self._files or {}, self._list(client), 0
                self._files = there
                for name, sha in there.items():
                    if self._stop.is_set():
                        break
                    target = Path(shelf.local_path(shelf.DATA + name, root))
                    if not target.is_relative_to(root) or not name.startswith(tuple(f + "/" for f in joining.PICTURE_FOLDERS)):
                        continue
                    have = self._sha(target)
                    if have == sha or have and before.get(name) == sha:  # there, or changed here and not sent yet
                        continue
                    try:
                        data = client.get_file(name)
                    except Refused:
                        continue  # gone meanwhile
                    if hashlib.sha1(data).hexdigest() != sha:
                        self._files_again = True
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    tmp = target.with_name(target.name + ".part")
                    tmp.write_bytes(data)
                    os.replace(tmp, target)
                    got += 1
                if got:
                    self._heard.emit("files", got)
        except (LinkError, OSError, KeyError, TypeError, RuntimeError):
            with self._file_lock:
                self._file_thread = None  # with the next connection or change
        finally:
            client.drop()
            if client in self._clients:
                self._clients.remove(client)

    # ---- the copy on this PC ----
    def _copy_now(self) -> None:
        """Written a few seconds after the last change, on another thread: the window does not wait for the disk."""
        if self._copy_thread is not None and self._copy_thread.is_alive():
            self._copy_timer.start(1000)
            return
        if not self._copy_due or self.state.shelf is None or not self.state.rev:
            return
        self._copy_due = False
        job = self.state.copy_job()
        self._copy_thread = threading.Thread(target=self._write_and_tell, args=(job,), daemon=True, name="pc-copy")
        self._copy_thread.start()

    def _write_and_tell(self, job: Callable[[], None]) -> None:
        self._write(job)
        try:
            self._heard.emit("copied", None)
        except RuntimeError:
            pass

    @staticmethod
    def _write(job: Callable[[], None]) -> None:
        try:
            job()
        except OSError:
            pass  # only a copy; the data is on the main PC

    # ---- Express, read by the main PC ----
    def _express_file(self) -> Path:
        return self.state.data_dir() / "express.json"

    def _write_express(self, data: dict) -> None:
        try:
            fileio.atomic_write_text(self._express_file(), json.dumps(data, ensure_ascii=False))
        except OSError:
            pass

    def _read_express(self) -> None:
        try:
            self._take_express(json.loads(self._express_file().read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass

    def _take_express(self, data: dict) -> None:
        from ..core.express_moves import MoveData
        from ..core.express_po import PoData

        def read(cls, raw):
            try:
                return cls.from_dict(raw) if raw else None
            except (AttributeError, KeyError, TypeError, ValueError):
                return None  # another version wrote it

        self.state.po_data, self.state.move_data = read(PoData, data.get("po")), read(MoveData, data.get("moves"))
        if self.state.refresher is not None:
            self.state.refresher.emit({"orders"})
        else:
            self.state.orders_changed.emit()

    # ---- what was chosen when joining ----
    def bring_over(self) -> None:
        """Flat patterns, models … of the old data of this PC the main PC did not have: once somebody with the right to
        plan is here."""
        kinds = [k for k in self.info.bring if k in joining.BRING]
        if not kinds or not self.online or not self.state.rev or not self.state.can(Perm.PLAN):
            return
        self.info.bring = []
        base = self.state.base_dir()
        try:
            with _wait_cursor(), self.state.one_save():
                done = joining.bring(joining.old_library(base), self.state, kinds, base)
                self.state.save_library()
        except (NotSaved, OSError) as e:
            self.news.emit(f"นำข้อมูลเดิมของเครื่องนี้ไปไว้ที่เครื่องหลักไม่ได้ – ข้อมูลเดิมยังอยู่ครบ\n{getattr(e, 'text', e)}")
        else:
            if any(done.values()):
                self.state.emit_sections(("laser", "models", "xref", "catalog"))
                self.news.emit("นำข้อมูลเดิมของเครื่องนี้ไปไว้ที่เครื่องหลักแล้ว: "
                               + " · ".join(f"{joining.BRING[k]} {n}" for k, n in done.items() if n))
        self._save_info()


def _pictures_in(value) -> list[str]:
    """'images/…' of every '@data/images/…' in a change."""
    if isinstance(value, str):
        return [value[len(shelf.DATA):]] if value.startswith(shelf.DATA + "images/") else []
    if isinstance(value, dict):
        value = list(value.values())
    return [x for v in value for x in _pictures_in(v)] if isinstance(value, (list, tuple)) else []


def open_link(state: AppState, parent=None) -> PcLink | None:
    """The link of a joined PC (AppState.link); not started yet. None when link.json is gone or cannot be read."""
    if state.role != "joined":
        return None
    info = LinkInfo.load(state.base_dir())
    if info is None or info.lib_id != state.lib_id:
        return None
    try:
        return PcLink(state, info, parent)
    except (OSError, ValueError):  # a broken certificate
        return None


# --------------------------------------------------------------------------
# The users of the main PC
# --------------------------------------------------------------------------
class RemoteUsers:
    """The read side of core/users.UserStore. PINs, roles and lock-outs stay on the main PC."""

    remote = True

    def __init__(self, link: PcLink):
        self.link = weakref.ref(link)
        self._actor: access.Actor | None = None
        self._first: tuple[str, str] | None = None  # (user, PIN given by the administrator): a new one comes next

    @property
    def users(self) -> list[User]:
        link = self.link()
        return [User(str(u.get("id")), str(u.get("name")), list(u.get("roles") or []), disabled=bool(u.get("disabled")))
                for u in link.info.users] if link is not None else []

    @property
    def active(self) -> bool:
        link = self.link()
        return link is not None and link.info.signin

    def get(self, user_id: str) -> User | None:
        return next((u for u in self.users if u.id == user_id), None)

    def admins(self) -> list[User]:
        return []  # a forgotten PIN is set on the main PC

    def locked_for(self, user: User, now=None):  # noqa: ARG002 - the main PC says it when somebody tries
        from datetime import timedelta

        return timedelta(0)

    def check(self, user_id: str, pin: str) -> User:
        link = self.link()
        if link is None:
            raise UserError(T_AT_MAIN)
        answer = link.sign_in(user_id, pin)
        user = answer.get("user") or {}
        change = bool(user.get("must_change"))
        self._first = (user_id, pin) if change else None
        self._actor = None if change else actor_of(answer.get("actor") or {})
        return User(str(user.get("id") or user_id), str(user.get("name") or ""), list(user.get("roles") or []), must_change=change)

    def set_pin(self, user_id: str, pin: str, must_change: bool = False) -> None:  # noqa: ARG002 - as UserStore.set_pin
        """Only the own PIN, right after check() said that it must be changed; everything else is done at the main PC."""
        link = self.link()
        if link is None or self._first is None or self._first[0] != user_id:
            self._elsewhere()
        answer = link.sign_in(user_id, self._first[1], pin)
        self._first, self._actor = None, actor_of(answer.get("actor") or {})

    def actor(self, user: User) -> access.Actor:
        """After check(): the person with the rights that count on this PC."""
        return self._actor or access.VIEWER

    def _elsewhere(self, *_args, **_kw):
        raise UserError(f"{T_AT_MAIN} – เปิด ผู้ใช้และสิทธิ์ ที่เครื่องหลัก")

    add = set_roles = set_disabled = unlock = recover = _elsewhere


# --------------------------------------------------------------------------
# What the phones sent
# --------------------------------------------------------------------------
class RemoteService(MobileService):
    """MobileService of a joined PC: everything is read from the copy, everything that changes something is done by the
    main PC. The phones themselves are connected to the main PC only."""

    def save(self) -> None:
        pass  # mobile.json here is a copy, written by PcLink

    def _do(self, name: str, **args) -> dict:
        link = self.state.link
        if link is None:
            raise NotSaved(self.state._why_offline())
        answer = link.do(name, **args)
        self._cache.clear()
        return answer

    @staticmethod
    def _elsewhere(*_args, **_kw):
        raise MobileError(f"{T_AT_MAIN} (หน้า มือถือ & AR)", 403)

    pair = new_pair_code = new_invite = set_device = remove_device = _elsewhere

    def authenticate(self, token: str, ip: str = ""):  # noqa: ARG002
        return None

    def confirm(self, sub_id: str, by: str = "คอม", post: bool = True, actor=None):  # noqa: ARG002 - the main PC knows who
        answer = self._do("inbox.confirm", id=sub_id, post=post)
        self.bump("confirmed")
        return self.state.ledger.find(answer.get("doc_no") or "") if answer.get("doc_no") else None

    def reject(self, sub_id: str, by: str = "คอม", reason: str = "") -> None:  # noqa: ARG002
        self._do("inbox.reject", id=sub_id, reason=reason)
        self.bump("rejected")

    def solve_problem(self, sub_id: str, by: str, device=None) -> dict:  # noqa: ARG002
        self._do("problem.solve", id=sub_id)
        self.bump("problem_solved")
        return self._submission(sub_id).to_json()

    def set_location(self, device, location: str, codes: list, new_ok: bool = False) -> dict:  # noqa: ARG002
        answer = self._do("place.set", location=location, codes=list(codes or []), new_ok=bool(new_ok))
        self.bump("location")
        return answer

    def set_racks(self, racks, seen=None) -> None:
        self._do("map.set", racks=[r.to_dict() for r in racks],
                 seen=[r.to_dict() for r in (self.data.store_map.racks if seen is None else seen)])
        self.bump("map")

    def save_photo(self, device, code: str, data: str) -> dict:  # noqa: ARG002
        self._do("photo.save", code=code, data=data)
        self.bump("photo")
        return {"ok": True, "photo": self.photo_json(code)}

    def set_per_day(self, n) -> int:
        self._do("count.per_day", n=int(n))
        self.bump("counts")
        return self.counts.per_day

    def count_items(self) -> list:
        """The list of the day the main PC made (never made here: it would be another one on every PC)."""
        self._day()
        if "count_items" not in self._cache:
            book, find = self.counts, self._find()
            keys = book.keys if book.day == date.today().isoformat() else []
            self._cache["count_items"] = [i for i in (find(k) for k in keys) if i is not None]
        return self._cache["count_items"]


# --------------------------------------------------------------------------
# Showing changes of others at the right moment
# --------------------------------------------------------------------------
class Typing:
    """AppState.editing: is somebody in the middle of something here - a window is open, a cell or a box is being filled
    in? A box that was left alone for a while does not count, or a search text would stop the news for hours."""

    IDLE_S = 4.0

    def __init__(self, keying: Callable[[], bool] = lambda: False):
        self.keying = keying
        self._last: tuple[int, str, float] = (0, "", 0.0)

    def __call__(self) -> bool:
        if QApplication.instance() is None:
            return False
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None or self.keying():
            return True
        widget = QApplication.focusWidget()
        parent = widget
        while parent is not None:
            if isinstance(parent, QAbstractItemView) and parent.state() == QAbstractItemView.State.EditingState:
                return True
            parent = parent.parentWidget()
        if isinstance(widget, QLineEdit):
            text = widget.text() if widget.isModified() and not widget.isReadOnly() else ""
        elif isinstance(widget, (QPlainTextEdit, QTextEdit)):
            text = widget.toPlainText() if widget.document().isModified() and not widget.isReadOnly() else ""
        else:
            text = ""
        now = time.monotonic()
        if self._last[:2] != (id(widget), text):
            self._last = (id(widget), text, now)
        return bool(text) and now - self._last[2] < self.IDLE_S


class Refresher(QObject):
    """AppState.refresher: the values are in place already; the lists are drawn again when nobody is typing."""

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self._due: set[str] = set()
        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._look)
        state.refresher = self

    def emit(self, sections) -> None:
        self._due |= set(sections)
        if self.state.busy_editing():
            self._timer.start()
        else:
            self._show()

    def _look(self) -> None:
        if not self.state.busy_editing():
            self._show()

    def _show(self) -> None:
        self._timer.stop()
        self.state.drop_held()
        due, self._due = self._due, set()
        if due:
            self.state.emit_sections(due)


# --------------------------------------------------------------------------
# "Not saved" is always said
# --------------------------------------------------------------------------
_window: Callable[[], object] = lambda: None
_before = None


def show_unsaved(window) -> None:
    """From now on a NotSaved (or AccessDenied) no page caught is shown on `window`; every other error goes on as it did."""
    global _window, _before
    _window = weakref.ref(window)
    if sys.excepthook is not _hook:
        _before = sys.excepthook
        sys.excepthook = _hook


def _hook(kind, error, trace) -> None:
    window = _window()
    if isinstance(error, (NotSaved, AccessDenied)) and window is not None and threading.current_thread() is threading.main_thread():
        text = getattr(error, "text", "") or str(error)
        moved = any(c.why in ("moved", "gone", "exists") for c in getattr(error, "clashes", ()))
        title = "ไม่มีสิทธิ์" if isinstance(error, AccessDenied) else f"{UNSAVED} – ข้อมูลเพิ่งเปลี่ยน" if moved else UNSAVED
        QTimer.singleShot(0, lambda: say(window, title, text))  # not inside the click that failed
        return
    (_before or sys.__excepthook__)(kind, error, trace)


def say(window, title: str, text: str) -> None:
    """A message that does not stop the program; the same one twice is one."""
    try:
        for box in window.findChildren(QMessageBox, "Unsaved"):
            if box.isVisible() and box.text() == text:
                return
        box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.Ok, window)
    except RuntimeError:  # the window is gone
        return
    box.setObjectName("Unsaved")
    box.setTextFormat(Qt.PlainText)
    box.setAttribute(Qt.WA_DeleteOnClose)
    box.open()


def pc_name(text: str) -> str:
    """A name for this PC the main one takes."""
    return re.sub(r"\s+", " ", text or "").strip()[:40] or "PC"
