"""The other end of core/pc_api.py: how a joined PC talks to the main one. No Qt, usable from any thread (one PcClient
per thread that waits: its requests go one after the other over one connection).

Who is the main PC? Not whoever answers at its address. The person reads a code on the screen of the main PC and types
it here; the main PC then shows that it knows the code too, together with its certificate (`prove`) - before the code
itself is sent. From then on only a server with a certificate of that CA is spoken to; its address may change.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import http.client
import json
import secrets
import socket
import ssl
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from urllib.parse import quote, urlencode, urlsplit

from .digits import arabic
from .joining import LinkInfo
from .names import WAIT_S, is_ip, look_up

APP = "RRS Part List Studio"
CONNECT_S = 3.0
ANSWER_S = 75.0
ROUNDS = 600_000  # of PBKDF2: a code of 8 characters cannot be found from a proof in the 15 minutes it is good for
MAX_ANSWER = 512 * 1024 * 1024  # unpacked

OTHER_VERSION = "โปรแกรมคนละรุ่นกับเครื่องหลัก – อัปเดตโปรแกรมทั้งสองเครื่องให้เป็นรุ่นเดียวกันก่อน (รหัสนี้ยังใช้ได้)"
WRONG_CODE = "รหัสไม่ตรงกับเครื่องหลักนี้ – ตรวจรหัสและเครื่องที่เลือก"
NEW_CERTIFICATE = "เครื่องหลักเปลี่ยนใบรับรองแล้ว – ต้องเชื่อมใหม่ด้วยรหัสใหม่จากเครื่องหลัก"
MORE_PORTS = tuple(range(8444, 8453))  # where the main PC goes when another program has 8443 (core/ports.py)
NOT_FOUND = "ติดต่อเครื่องหลักไม่ได้ – ตรวจว่าเครื่องหลักเปิดโปรแกรมอยู่ และอยู่ในเครือข่ายเดียวกัน"


class LinkError(Exception):
    """.text is for the person."""

    def __init__(self, text: str):
        super().__init__(text)
        self.text = text


class NoAnswer(LinkError):
    """The main PC did not answer. .sent: the request may have reached it - and may have been done."""

    def __init__(self, text: str = NOT_FOUND, sent: bool = False):
        super().__init__(text)
        self.sent = sent


class NewCertificate(NoAnswer):
    """The program answers there as a main PC, but not with the certificate this PC trusts since it was joined."""


class WrongProof(LinkError):
    """This is not the PC whose code was typed. The code was not sent."""


class Refused(LinkError):
    """It answered, but not what was asked: .status, .why, .data (its JSON)."""

    def __init__(self, status: int, data: dict):
        super().__init__(str(data.get("error") or data.get("text") or f"เครื่องหลักตอบ {status}"))
        self.status, self.data, self.why = status, data, str(data.get("why") or "")


# --------------------------------------------------------------------------
# One connection
# --------------------------------------------------------------------------
def pinned(ca_pem: str) -> ssl.SSLContext:
    """Only a certificate signed by this CA; the name in it does not matter (the PC gets a new address now and then)."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=ca_pem)
    return context


def _anyone() -> ssl.SSLContext:
    """For looking around (is this the program at all?) and for `prove`: nothing secret goes through it."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _body(answer: http.client.HTTPResponse) -> bytes:
    data = answer.read()
    if (answer.getheader("Content-Encoding") or "") == "gzip":
        data = gzip.decompress(data)
        if len(data) > MAX_ANSWER:
            raise ValueError("too large")
    return data


@dataclass
class Answer:
    status: int
    data: bytes
    headers: dict = field(default_factory=dict)

    def json(self) -> dict:
        """The digits stay as they are written: the texts of records are compared as they are."""
        if not self.data:
            return {}
        try:
            out = json.loads(self.data)
        except ValueError:
            raise NoAnswer("เครื่องหลักตอบไม่ถูกต้อง", True) from None
        return out if isinstance(out, dict) else {"list": out}


def split_address(text: str, port: int = 8443) -> tuple[str, int]:
    """What a person types: '192.168.1.5', '192.168.1.5:8444', 'https://192.168.1.5:8443/…', 'STORE-PC'."""
    text = arabic(text or "").strip()
    parts = urlsplit(text if "//" in text else "//" + text)
    try:
        host, own = parts.hostname or "", parts.port
    except ValueError:
        raise LinkError("ที่อยู่เครื่องหลักไม่ถูกต้อง") from None
    if not host or any(c.isspace() for c in host):
        raise LinkError("ใส่ที่อยู่ของเครื่องหลัก เช่น 192.168.1.10")
    if parts.scheme == "http":
        own = None  # the setup page of the phones: the program itself is on the other port
    return host, own or port


class PcClient:
    """Requests to the main PC with the token of this one. `info` is shared: whoever finds a new address tells all."""

    def __init__(self, info: LinkInfo, connect_s: float = CONNECT_S):
        self.info = info
        self.connect_s = connect_s
        self.schema = ""  # which records this program knows (shelf.schema_id): the main PC takes changes only of the same
        self.session = ""  # who is signed in (a random word of the main PC, never on the disk)
        self._context = pinned(info.ca)
        self._conn: http.client.HTTPSConnection | None = None
        self._at = ("", 0)
        self._lock = threading.Lock()
        self._closed = False  # close() was called: the broken connection is not opened again by itself

    def clone(self) -> PcClient:
        """For another thread."""
        other = PcClient(self.info, self.connect_s)
        other.schema, other.session = self.schema, self.session
        return other

    def close(self) -> None:
        """Also from another thread: a request that waits (or the next one) comes back with NoAnswer."""
        self._closed = True
        conn = self._conn
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def drop(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()

    def _connect(self, address: str) -> None:
        self.drop()
        conn = http.client.HTTPSConnection(address, self.info.port, timeout=self.connect_s, context=self._context)
        conn.connect()
        self._conn, self._at, self._closed = conn, (address, self.info.port), False

    def send(self, method: str, path: str, body=None, timeout: float = ANSWER_S, headers: dict | None = None,
             binary: bytes | None = None) -> Answer:
        """One request to the address that worked last. NoAnswer when there is no connection or no answer."""
        with self._lock:
            return self._send(method, path, body, timeout, headers or {}, binary)

    def _send(self, method: str, path: str, body, timeout: float, headers: dict, binary: bytes | None) -> Answer:
        head = {"Authorization": f"Bearer {self.info.token}", "Accept-Encoding": "gzip", **headers}
        if self.session:
            head["X-Session"] = self.session
        if self.schema:
            head["X-Schema"] = self.schema
        data = binary
        if binary is not None:
            head["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            head["Content-Type"] = "application/json; charset=utf-8"
        address = self.info.addresses[0]
        sent = False  # stays: the first try may have arrived, also when the second one finds nobody
        for _try in (1, 2):
            kept = self._conn is not None and self._at == (address, self.info.port)
            try:
                if not kept:
                    self._connect(address)
                self._conn.sock.settimeout(timeout)
                sent = True
                self._conn.request(method, "/api/" + path, data, head)
                answer = self._conn.getresponse()
                out = Answer(answer.status, _body(answer), {k.lower(): v for k, v in answer.getheaders()})
                if answer.will_close:
                    self.drop()
                return out
            except TimeoutError as e:
                self.drop()
                raise NoAnswer("เครื่องหลักไม่ตอบ" if sent else NOT_FOUND, sent) from e
            except (OSError, http.client.HTTPException, ValueError, EOFError) as e:
                self.drop()
                closed, self._closed = self._closed, False
                if kept and not closed and isinstance(e, (ConnectionError, http.client.RemoteDisconnected, ssl.SSLError)):
                    continue  # the kept connection was closed meanwhile: once more over a new one (same request id)
                raise NoAnswer(NOT_FOUND, sent) from e
        raise NoAnswer(NOT_FOUND, True)

    def get(self, path: str, timeout: float = ANSWER_S, **query) -> dict:
        return self._good(self.send("GET", path + ("?" + urlencode(query) if query else ""), timeout=timeout))

    def post(self, path: str, body: dict, timeout: float = ANSWER_S) -> dict:
        return self._good(self.send("POST", path, body, timeout))

    @staticmethod
    def _good(answer: Answer) -> dict:
        data = answer.json()
        if answer.status != 200:
            raise Refused(answer.status, data)
        return data

    def find(self, missed: Callable[[], None] = lambda: None, name_s: float = WAIT_S) -> str:
        """Try the addresses it had, then its name; the first where the main PC answers goes to the front. missed() is
        called as soon as nobody answers at the address that worked last. The network gets name_s to answer for the
        names; what it says later is tried the next time, so a main PC that is back is found at its old address at once."""
        host = self.info.host.strip().split(".")[0]
        known = list(self.info.addresses)
        names = [*(a for a in known if not is_ip(a)), *([f"{host}.local", host] if host else [])]
        error: Exception | None = None
        strange = []  # somebody answers there with another certificate
        tried = set()

        def answers(address: str) -> bool:
            nonlocal error
            tried.add(address)
            try:
                self._connect(address)
            except (OSError, ValueError) as e:
                error = e
                if isinstance(e, ssl.SSLCertVerificationError):
                    strange.append(address)
                return False
            if self.info.addresses[:1] != [address]:
                self.info.addresses = [address, *(a for a in self.info.addresses if a != address)][:8]
            return True

        with self._lock:
            for n, address in enumerate(a for a in known if is_ip(a)):
                if answers(address):
                    return address
                if n == 0 and address not in strange:
                    missed()
            if names:
                for address in (a for found in look_up(names, name_s).values() for a in found):
                    if address not in tried and answers(address):
                        return address
            if not strange:
                missed()
        for address in strange:
            try:
                if ping(address, self.info.port).main:
                    raise NewCertificate(NEW_CERTIFICATE) from error
            except NewCertificate:
                raise
            except LinkError:
                continue
        raise NoAnswer(NOT_FOUND) from error

    # ---- files ----
    def get_file(self, name: str) -> bytes:
        answer = self.send("GET", f"pc/file?name={quote(name)}")
        if answer.status != 200:
            raise Refused(answer.status, answer.json())
        return answer.data

    def put_file(self, name: str, data: bytes, was: str = "") -> dict:
        """`was`: the sha1 of the picture there that it takes the place of."""
        path = f"pc/file?name={quote(name)}" + (f"&was={was}" if was else "")
        return self._good(self.send("POST", path, binary=data))


# --------------------------------------------------------------------------
# Finding the main PC, and knowing that it is the one
# --------------------------------------------------------------------------
def _ask_anyone(address: str, port: int, path: str, timeout: float, headers: dict | None = None) -> dict:
    conn = http.client.HTTPSConnection(address, port, timeout=timeout, context=_anyone())
    try:
        conn.request("GET", "/api/" + path, headers={"Accept-Encoding": "gzip", **(headers or {})})
        answer = conn.getresponse()
        out = Answer(answer.status, _body(answer)).json()
        if answer.status != 200:
            raise Refused(answer.status, out)
        return out
    except (OSError, http.client.HTTPException, ValueError, EOFError) as e:
        raise NoAnswer() from e
    finally:
        conn.close()


@dataclass
class Found:
    """A PC in the network where this program answers."""

    address: str
    port: int
    host: str = ""
    main: bool = False  # it shares its data
    version: str = ""


def ping(address: str, port: int = 8443, timeout: float = CONNECT_S) -> Found:
    data = _ask_anyone(address, port, "ping", timeout)
    if data.get("app") != APP:
        raise NoAnswer("ที่อยู่นี้ไม่ใช่โปรแกรม RRS Part List Studio")
    return Found(address, port, str(data.get("host") or ""), bool(data.get("main")), str(data.get("version") or ""))


def look_around(addresses: list[str], port: int = 8443, timeout: float = 0.5,
                stop: Callable[[], bool] = lambda: False, more: Iterable[int] = ()) -> list[Found]:
    """Ask every address of the networks this PC is in (the last number 1-254) - only when a person pressed the
    button. When no main PC is at the port: the ports `more` too. The main PCs first."""
    own = set(addresses)
    every = [f"{a.rsplit('.', 1)[0]}.{n}" for a in addresses for n in range(1, 255)]
    every = [a for a in dict.fromkeys(every) if a not in own]

    def one(place: tuple[str, int]) -> Found | None:
        address, port = place
        if stop():
            return None
        try:
            with socket.create_connection((address, port), timeout):
                pass
            return ping(address, port, 3.0)
        except (OSError, LinkError):
            return None

    if not every:
        return []
    with ThreadPoolExecutor(128 if more else 64, thread_name_prefix="find-main") as pool:
        found = [f for f in pool.map(one, [(a, port) for a in every]) if f is not None]
        if more and not any(f.main for f in found):
            found += [f for f in pool.map(one, [(a, p) for p in more for a in every]) if f is not None]
    return sorted(found, key=lambda f: (not f.main, f.address))


def clean_code(code: str) -> str:
    return "".join(arabic(code or "").upper().split()).replace("-", "")


def proof_of(code: str, nonce: str, ca_der: bytes) -> str:
    """What only a PC that knows the code can say about its certificate (core/pc_api.py makes the same)."""
    key = hashlib.pbkdf2_hmac("sha256", clean_code(code).encode("utf-8"), nonce.encode("ascii"), ROUNDS)
    said = b"main" + nonce.encode("ascii") + hashlib.sha256(ca_der).hexdigest().encode("ascii")
    return hmac.new(key, said, hashlib.sha256).hexdigest()


def prove(address: str, port: int, code: str, schema: str = "") -> str:
    """The CA (PEM) of the PC at this address, when it proves that it knows the code. The code is not sent: a PC that
    only pretends learns nothing. schema: another version there is told now, while the code is still good."""
    code = clean_code(code)
    if len(code) != 8:
        raise LinkError("ใส่รหัส 8 ตัวที่เห็นบนเครื่องหลัก")
    nonce = secrets.token_hex(16)
    try:
        data = _ask_anyone(address, port, f"pc/proof?nonce={nonce}", 20.0)
    except Refused as e:
        if e.status in (403, 404):  # its own words are for a person who sits there
            raise LinkError("เครื่องนั้นยังไม่ได้เปิดรหัสให้คอมเครื่องใหม่ – กด + เพิ่มคอม ที่เครื่องหลักก่อน") from e
        raise
    ca = str(data.get("ca") or "")
    try:
        der = ssl.PEM_cert_to_DER_cert(ca)
    except ValueError:
        raise WrongProof(WRONG_CODE) from None
    if not hmac.compare_digest(str(data.get("proof") or "").encode(), proof_of(code, nonce, der).encode()):
        raise WrongProof(WRONG_CODE)
    if schema and data.get("schema") != schema:
        raise LinkError(OTHER_VERSION)
    return ca


def ask_there(info: LinkInfo, address: str, port: int) -> dict:
    """Is the main PC of `info` at this address? Its hello. LinkError says why not; nothing of `info` changes. The token
    goes only to a server with the certificate this PC trusts already."""
    there = replace(info, addresses=[address], port=port, host="")
    client = PcClient(there)
    try:
        client.find(name_s=20.0)  # also tells a new certificate from nobody there
        hello = client.get("pc/hello", timeout=15)
    finally:
        client.drop()
    if hello.get("lib_id") != info.lib_id:
        raise LinkError("เครื่องนั้นใช้ข้อมูลชุดอื่น – ถ้าต้องการใช้ข้อมูลของเครื่องนั้น กด เชื่อมใหม่")
    return hello


def pair(address: str, port: int, code: str, name: str, schema: str = "") -> tuple[LinkInfo, dict]:
    """Join the main PC at this address: (what link.json keeps, its answer). The proof comes first; the code goes only
    to the server with the certificate that was proven."""
    ca = prove(address, port, code, schema)
    info = LinkInfo(addresses=[address], port=port, ca=ca, name=name)
    client = PcClient(info)
    try:
        answer = client.post("pair", {"kind": "pc", "code": clean_code(code), "name": name}, timeout=20)
    finally:
        client.drop()
    info.token, hello = str(answer.get("token") or ""), answer.get("hello") or {}
    info.lib_id, info.host = str(hello.get("lib_id") or ""), str(hello.get("host") or "")
    info.signin, info.device = bool(hello.get("signin")), str((answer.get("device") or {}).get("id") or "")
    if not info.token or not info.lib_id:
        raise LinkError("เครื่องหลักตอบไม่ครบ – อัปเดตโปรแกรมทั้งสองเครื่องแล้วลองใหม่")
    return info, hello
