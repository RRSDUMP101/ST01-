"""What the main PC answers the other PCs (core/pc_api.py), over real HTTPS: the calls run on their own threads and the work on
the main one, as in the program. Everything here speaks the wire format itself, not through core/pc_client.py."""

import base64
import gzip
import hashlib
import hmac
import http.client
import json
import os
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEventLoop  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partlist_studio.core import access, certs, pc_api, pc_devices, shelf  # noqa: E402
from partlist_studio.core.access import Perm  # noqa: E402
from partlist_studio.core.mobile import CONFIRMED, MobileError, MobileService, Submission  # noqa: E402
from partlist_studio.core.mobile_server import MobileServer  # noqa: E402
from partlist_studio.core.movements import ST_CANCELLED, ST_DRAFT, ST_POSTED, DocLine  # noqa: E402
from partlist_studio.core.production import Job, JobPart  # noqa: E402
from partlist_studio.core.shelf import key_of  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402
from partlist_studio.ui import state as state_mod  # noqa: E402
from partlist_studio.ui.mobile_hub import MainThreadExecutor  # noqa: E402
from partlist_studio.ui.state import AppState  # noqa: E402

SRC = "คลังทดสอบ"
JPG = b"\xff\xd8\xff" + b"picture" * 30
PNG = b"\x89PNG\r\n\x1a\n" + b"picture" * 30


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _own_settings(app):
    app.setOrganizationName("RRS-tests")
    app.setApplicationName("PcApiTests")
    state_mod.Settings().q.clear()
    yield
    state_mod.Settings().q.clear()


@pytest.fixture(scope="module")
def cert_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("certs")  # making the keys is slow: once


class Main:
    """The main PC: the program's data, the phones' service and the server."""

    def __init__(self, folder, cert_dir):
        self.folder, self.cert_dir = folder, cert_dir
        self.open()

    def open(self):
        self.state = AppState(data_dir=self.folder)
        self.events = []
        self.service = MobileService(self.state, self.state.data_dir() / "mobile", on_event=lambda k, _p: self.events.append(k))
        self.server = MobileServer(self.service, self.cert_dir, MainThreadExecutor(), port=0, http_port=0, host="127.0.0.1")
        self.server.start()
        return self

    def again(self):
        """The program was closed and opened."""
        self.server.stop()
        self.state.deleteLater()
        return self.open()

    def item(self, code):
        return next(i for i in self.state.stock.items if i.code == code)


@pytest.fixture()
def main(app, tmp_path, cert_dir):
    m = Main(tmp_path / "main", cert_dir)
    s = m.state
    s.stock_sources[SRC] = StockList(
        source=SRC,
        items=[StockItem("T-001", "ฝา", on_hand=10, min_qty=2), StockItem("T-002", "เสา", on_hand=10)],
    )
    s.active_sources = [SRC]
    s.jobs = [Job("SO-1", parts=[JobPart("1", "T-001", "ฝา", qty_per_set=1, required=5, route=["ตัด", "พับ"]),
                               JobPart("2", "T-002", "เสา", qty_per_set=1, required=5, route=["ตัด"])])]
    s.rebuild_stock()
    s.start_sharing()
    m.server.call(m.service.count_items)  # what to count today: made once a day
    yield m
    m.server.stop()


def wait(*work):
    """Run these on other threads while the main thread does its work, as the window of the program does."""
    with ThreadPoolExecutor(len(work)) as pool:
        futures = [pool.submit(fn) for fn in work]
        end = time.monotonic() + 40
        while not all(f.done() for f in futures):
            assert time.monotonic() < end, "no answer"
            QCoreApplication.processEvents(QEventLoop.AllEvents, 10)
            time.sleep(0.001)
    out = [f.result() for f in futures]
    return out[0] if len(out) == 1 else out


class Pc:
    """Another PC. Answers are (status, json); `ok` is the json of a 200."""

    def __init__(self, main, token="", ca=None):
        self.main, self.token, self.session, self.rev, self.n = main, token, "", "", 0
        self.schema = shelf.schema_id()
        self.name = f"pc{id(self):x}"
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.check_hostname = False
        self.context.load_verify_locations(cadata=(ca or certs.ca_pem(main.cert_dir)).decode())

    def raw(self, method, path, body=None, headers=None):
        """On the calling thread."""
        head = {"Authorization": f"Bearer {self.token}", "Accept-Encoding": "gzip", "X-Session": self.session,
                "X-Schema": self.schema, **(headers or {})}
        conn = http.client.HTTPSConnection("127.0.0.1", self.main.server.port, timeout=30, context=self.context)
        try:
            data = json.dumps(body, ensure_ascii=False).encode() if isinstance(body, dict) else body
            conn.request(method, "/api/" + path, data, {k: v for k, v in head.items() if v is not None})
            answer = conn.getresponse()
            out = answer.read()
            if answer.getheader("Content-Encoding") == "gzip":
                out = gzip.decompress(out)
            self.headers = answer.headers
            return answer.status, out
        finally:
            conn.close()

    def ask(self, method, path, body=None, headers=None):
        status, out = self.raw(method, path, body, headers)
        return status, json.loads(out) if out else None

    def call(self, method, path, body=None, headers=None):
        return wait(lambda: self.ask(method, path, body, headers))

    def ok(self, method, path, body=None):
        status, out = self.call(method, path, body)
        assert status == 200, out
        return out

    def op(self):
        self.n += 1
        return f"{self.name}-{self.n:06d}"

    def do_body(self, name, op="", **args):
        return {"op": op or self.op(), "base": self.rev, "name": name, "args": args}

    def do(self, name, **args):
        return self.call("POST", "pc/do", self.do_body(name, **args))

    def commit(self, changes, strict=(), log=(), op=""):
        return self.call("POST", "pc/commit",
                         {"op": op or self.op(), "base": self.rev, "changes": changes, "strict": list(strict), "log": list(log)})

    def snapshot(self):
        out = self.ok("GET", "pc/snapshot")
        self.rev = out["rev"]
        return out["records"]


def join(main, role="admin", name="PC-2") -> Pc:
    code = main.service.new_pc_invite(role)
    pc = Pc(main)
    out = pc.ok("POST", "pair", {"kind": "pc", "code": code, "name": name})
    pc.token, pc.id, pc.rev = out["token"], out["device"]["id"], out["hello"]["rev"]
    assert out["device"]["role"] == "pc" and out["hello"]["lib_id"] == main.state.lib_id
    return pc


def phone(main, role="store", name="มือถือ 1"):
    device, token = main.service.pair(main.service.new_pair_code(), name, role)
    return device, Pc(main, token)


def item_key(main, code):
    return key_of("item", SRC, main.item(code).uid)


def saved(main) -> dict:
    return json.loads((main.folder / "library.json").read_text("utf-8"))


# ---- joining ----------------------------------------------------------------------------------------------------------------
def test_the_code_proves_who_the_main_pc_is(main):
    pc = Pc(main)
    status, out = pc.call("GET", "pc/proof?nonce=" + "a" * 32, headers={"Authorization": None})
    assert (status, out["why"]) == (403, "code")  # nobody opened a code
    code = main.service.new_pc_invite("store")
    old, code = code, main.service.new_pc_invite("store", "คลัง")  # the one before is gone
    nonce = "0123456789abcdef" * 2
    out = pc.ok("GET", f"pc/proof?nonce={nonce}")
    der = ssl.PEM_cert_to_DER_cert(out["ca"])
    key = hashlib.pbkdf2_hmac("sha256", code.encode(), nonce.encode(), 600_000)
    said = b"main" + nonce.encode() + hashlib.sha256(der).hexdigest().encode()
    assert out["proof"] == hmac.new(key, said, hashlib.sha256).hexdigest() == pc_api.make_proof(code, nonce, der)
    assert code not in json.dumps(out)
    assert pc.call("GET", "pc/proof?nonce=short")[0] == 400
    assert pc.call("POST", "pair", {"kind": "pc", "code": old, "name": "x"})[0] == 403

    out = pc.ok("POST", "pair", {"kind": "pc", "code": f"{code[:4]} {code[4:].lower()}", "name": "เครื่องของฉัน"})
    assert out["device"]["name"] == "คลัง" and out["device"]["pc_role"] == "store"  # the name given at the main PC
    hello = out["hello"]
    assert hello["schema"] == shelf.schema_id() and hello["counts"] == {"docs": 0, "jobs": 1, "items": 2}
    assert not hello["signin"] and hello["user"] is None and hello["actor"]["name"] == "คลัง"
    assert set(hello["actor"]["perms"]) == {p.value for p in access.perms_of(["store"]) - pc_devices.NEVER_FROM_PC}
    assert pc.call("POST", "pair", {"kind": "pc", "code": code, "name": "x"})[0] == 403  # for one PC
    assert main.events == ["device"]
    file = (main.folder / "mobile" / "mobile.json").read_text("utf-8")
    assert out["token"] not in file and hashlib.sha256(out["token"].encode()).hexdigest() in file


def test_codes_of_phones_and_pcs_do_not_mix(main):
    code = main.service.new_pc_invite("admin")
    p = Pc(main)
    assert p.call("POST", "pair", {"code": code, "name": "ใคร", "role": "store"})[0] == 403
    assert p.ok("GET", f"paircode?code={code}") == {"ok": False}
    phone_code = main.service.new_pair_code()
    invite = main.service.new_invite("planner")
    for c in (phone_code, invite):
        assert p.call("POST", "pair", {"kind": "pc", "code": c, "name": "ใคร"})[0] == 403
    assert not main.service.data.devices
    main.service.pc_invite["expires"] = main.service.pc_invite["expires"].replace(year=2020)
    assert p.call("POST", "pair", {"kind": "pc", "code": code, "name": "ใคร"})[0] == 403  # too late


def test_codes_cannot_be_tried_out(main):
    main.service.new_pc_invite("admin")
    p = Pc(main)
    main.server._pair_tries["pc 127.0.0.1"] = [time.monotonic()] * 12
    assert p.call("GET", "pc/proof?nonce=" + "a" * 32)[0] == 429
    main.server._pair_tries["127.0.0.1"] = [time.monotonic()] * 12
    assert p.call("POST", "pair", {"kind": "pc", "code": "AAAAAAAA", "name": "x"})[0] == 429


def test_ping_tells_which_pc_is_the_main_one(main):
    p = Pc(main)
    out = p.ok("GET", "ping")
    assert out["main"] is True and out["host"]
    tunnel = p.call("GET", "ping", headers={"X-Forwarded-For": "203.0.113.9"})[1]
    assert "host" not in tunnel and "main" not in tunnel
    main.state.stop_sharing()
    assert p.ok("GET", "ping")["main"] is False


# ---- reading ----------------------------------------------------------------------------------------------------------------
def test_snapshot_and_changes(main):
    pc = join(main)
    records = pc.snapshot()
    assert records == main.state.snapshot()[1] and pc.rev == main.state.rev
    assert all(isinstance(t, str) for t in records.values())
    key = item_key(main, "T-001")

    def later():
        time.sleep(0.2)
        main.server.call(lambda: (setattr(main.item("T-001"), "min_qty", 7), main.state.save_library()))

    began = time.monotonic()
    (status, out), _ = wait(lambda: pc.ask("GET", f"pc/changes?rev={pc.rev}"), later)
    assert status == 200 and time.monotonic() - began < 5
    assert list(out["records"]) == [key] and json.loads(out["records"][key])["min_qty"] == 7
    assert out["rev"] == main.state.rev and out["sections"] == ["stock"] and out["signed_in"] is False
    assert pc.ok("GET", "pc/changes?rev=deadbeef:3")["snapshot"] is True  # of another start of the program


def test_changes_answers_after_a_while_without_news(main, monkeypatch):
    monkeypatch.setattr(pc_api, "WAIT_S", 0.3)
    pc = join(main)
    out = pc.ok("GET", f"pc/changes?rev={main.state.rev}")
    assert out["records"] == {} and out["rev"] == main.state.rev


def test_the_list_of_the_day_is_there_when_nobody_opened_that_page_at_the_main_pc(main, monkeypatch):
    """What to count today is chosen by the main PC alone, so it makes the list for its joined PCs, also after midnight."""
    monkeypatch.setattr(pc_api, "WAIT_S", 0.3)
    pc = join(main)
    book = main.state.counts

    def yesterday():
        book.day, book.keys = "2020-01-01", []
        main.state.save_library()
        return main.state.rev

    for ask in ("pc/hello", "pc/changes?rev="):
        rev = main.server.call(yesterday)
        pc.ok("GET", ask + (rev if ask.endswith("=") else ""))
        assert book.day == main.server.call(lambda: pc_api.date.today().isoformat()) and len(book.keys) == 2
        assert pc.ok("GET", f"pc/changes?rev={rev}")["records"]  # and the joined PC gets it


def test_a_removed_pc_hears_it_while_it_waits(main):
    pc = join(main)

    def remove():
        time.sleep(0.2)
        main.server.call(main.service.remove_device, pc.id)

    (status, out), _ = wait(lambda: pc.ask("GET", f"pc/changes?rev={main.state.rev}"), remove)
    assert (status, out["why"]) == (401, "device")


# ---- changing ---------------------------------------------------------------------------------------------------------------
def test_commit_and_clash(main):
    a, b = join(main, name="PC-A"), join(main, name="PC-B")
    a.snapshot(), b.snapshot()
    key = item_key(main, "T-001")
    status, out = a.commit([{"k": key, "f": [["min_qty", None, 2, 5]]}], log=[
        {"action": "stock.params", "type": "item", "id": "T-001", "before": {"min": 2}, "after": {"min": 5}},
        {"action": "user.add", "type": "user", "id": "x"}])
    assert status == 200 and json.loads(out["records"][key])["min_qty"] == 5 and out["by"] == "PC-A"
    assert main.item("T-001").min_qty == 5 == saved(main)["stock_sources"][SRC]["items"][0]["min_qty"]
    line = main.state.audit.records()[-1]
    assert (line["action"], line["host"], line["actor"]["name"]) == ("stock.params", "PC-A", "PC-A")
    assert not any(r["action"] == "user.add" for r in main.state.audit.records())

    # the other one had seen 2: all or nothing, and it hears what is true now
    status, out = b.commit([{"k": key, "f": [["min_qty", None, 2, 9], ["remark", None, "", "ใหม่"]]}])
    assert (status, out["why"]) == (409, "clash") and out["text"] == out["error"]
    c = out["clash"][0]
    assert (c["key"], c["field"], c["yours"], c["now"], c["why"], c["by"]) == (key, "min_qty", 9, 5, "moved", "PC-A")
    assert json.loads(out["records"][key])["min_qty"] == 5 and out["rev"] == main.state.rev
    assert main.item("T-001").min_qty == 5 and not main.item("T-001").remark
    b.rev = out["rev"]
    assert b.commit([{"k": key, "f": [["remark", None, "", "ใหม่"]]}])[0] == 200  # another field
    assert (main.item("T-001").min_qty, main.item("T-001").remark) == (5, "ใหม่")
    assert main.state.audit.verify() == []


def test_two_pcs_issue_the_same_item_at_once(main):
    a, b = join(main, name="PC-A"), join(main, name="PC-B")
    start = threading.Barrier(2)

    def post(pc, qty):
        body = pc.do_body("doc.post", expect={"T-001": 10}, new={
            "doc_type": "OU", "date": "2026-01-05", "lines": [{"code": "T-001", "name": "ฝา", "qty": qty}]})
        start.wait()
        return pc.ask("POST", "pc/do", body)

    (s1, one), (s2, two) = wait(lambda: post(a, 3), lambda: post(b, 4))
    assert (s1, s2) == (200, 200)
    numbers = {one["answer"]["doc_no"], two["answer"]["doc_no"]}
    assert len(numbers) == 2 and main.item("T-001").on_hand == 3
    # all agree: the reopened file, both PCs, a phone
    a.rev = one["rev"]
    key = item_key(main, "T-001")
    assert json.loads(a.snapshot()[key])["on_hand"] == json.loads(b.snapshot()[key])["on_hand"] == 3
    _d, p = phone(main)
    assert p.ok("GET", "item?code=T-001")["on_hand"] == 3
    data = saved(main)
    assert data["stock_sources"][SRC]["items"][0]["on_hand"] == 3 and len(data["ledger"]["movements"]) == 2
    assert {d["created_by"] for d in data["ledger"]["docs"]} == {"PC-A", "PC-B"}
    # and a third who still sees 10 and wants more than there is
    status, out = a.do("doc.post", expect={"T-001": 10}, new={"doc_type": "OU", "lines": [{"code": "T-001", "name": "x", "qty": 5}]})
    assert (status, out["why"]) == (409, "clash") and "T-001" in out["text"] and len(main.state.ledger.docs) == 2


def test_one_draft_posted_from_two_pcs_counts_once(main):
    s = main.state
    doc = s.ledger.new_doc("PD", [DocLine("T-001", "ฝา", 3)], job="SO-1", remark="จ่ายชิ้นส่วนประกอบกระบะ")
    s.save_library()
    a, b = join(main, name="PC-A"), join(main, name="PC-B")
    out = wait(lambda: a.ask("POST", "pc/do", a.do_body("doc.post", doc=doc.doc_no, expect={"T-001": 10})),
               lambda: b.ask("POST", "pc/do", b.do_body("doc.post", doc=doc.doc_no, expect={"T-001": 10})))
    assert sorted(status for status, _ in out) == [200, 409]
    late = next(o for status, o in out if status == 409)
    assert late["clash"][0]["why"] == "already" and isinstance(shelf.NotSaved.from_json(late), shelf.AlreadyDone)
    assert main.item("T-001").on_hand == 7 and s.jobs[0].parts[0].issued == 3
    # cancelled: the stock and the job have it back
    status, out = a.do("doc.cancel", doc=doc.doc_no, reason="ผิดงาน")
    assert status == 200 and out["answer"]["uncounted"][0]["code"] == "T-001"
    assert (doc.status, doc.cancel_reason, doc.cancelled_by.split()[0][:3]) == (ST_CANCELLED, "ผิดงาน", "PC-")
    assert main.item("T-001").on_hand == 10 and s.jobs[0].parts[0].issued == 0


def test_an_answer_that_was_lost(main):
    """The same op again, also after the main PC was started again: done once, and pc/op knows it."""
    a = join(main)
    body = a.do_body("doc.post", expect={}, new={"doc_type": "OU", "lines": [{"code": "T-001", "name": "x", "qty": 3}]})
    assert a.ok("GET", f"pc/op?id={body['op']}") == {"known": False}
    first = a.ok("POST", "pc/do", body)["answer"]
    main.again()
    out = a.ok("GET", f"pc/op?id={body['op']}&rev={a.rev}")
    assert out["known"] and out["answer"] == first and out["snapshot"] is True
    out = a.ok("POST", "pc/do", body)
    assert out["answer"] == first and main.item("T-001").on_hand == 7 and len(main.state.ledger.docs) == 1
    key, a.rev = item_key(main, "T-002"), main.state.rev
    op, change = a.op(), [{"k": key, "f": [["min_qty", None, 0, 4]]}]
    assert a.commit(change, op=op)[0] == 200
    status, out = a.commit(change, op=op)
    assert status == 200 and json.loads(out["records"][key])["min_qty"] == 4
    other = join(main, name="PC-3")  # the ids of one PC mean nothing for another
    assert other.ok("GET", f"pc/op?id={op}") == {"known": False}


def test_counts_numbers_and_work(main):
    a = join(main)
    status, out = a.do("count.save", rows=[{"code": "T-001", "counted": 8, "seen": 10}, {"code": "T-002", "counted": 9, "seen": 7}])
    assert status == 409 and out["clash"][0]["now"] == 10  # the second one moved: neither is saved
    assert main.item("T-001").on_hand == 10 and not main.state.counts.last
    status, out = a.do("count.save", rows=[{"code": "T-001", "counted": 8, "seen": 10}])
    assert status == 200 and out["answer"]["posted"] and main.item("T-001").on_hand == 8
    first = a.do("number", book="doc", type="PD")[1]["answer"]["no"]
    second = a.do("number", book="doc", type="PD")[1]["answer"]["no"]
    assert first != second and first.startswith("PD")
    part = main.state.jobs[0].parts[0]
    status, out = a.do("job.record", job="SO-1", note="", rows=[{"uid": part.uid, "code": "T-001", "step": "ตัด", "qty": 9}])
    assert status == 200 and out["answer"]["taken"] == [5.0] and part.done == {"ตัด": 5}
    assert main.state.jobs[0].log[-1].by == "PC-2"
    assert a.do("job.record", job="SO-1", rows=[{"uid": part.uid, "code": "T-009", "step": "ตัด", "qty": 1}])[0] == 409


# ---- what is refused (plan, test 10) -------------------------------------------------------------------------------------------
def test_what_a_joined_pc_may_never_write(main):
    s = main.state
    draft = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    s.save_library()
    a = join(main)
    a.snapshot()
    part = key_of("part", "SO-1", s.jobs[0].parts[0].uid)
    doc = key_of("doc", draft.doc_no)
    before = main.state.snapshot()
    wrong = [
        {"k": key_of("move", "x.1"), "new": {"when": "2026-01-01", "code": "T-001", "qty": 5}},
        {"k": doc, "f": [["status", None, ST_DRAFT, ST_POSTED]]},
        {"k": doc, "f": [["express_no", None, "", "PD0000001"]]},
        {"k": doc, "f": [["cancelled_by", None, "", "ใคร"]]},
        {"k": doc, "f": [["keyed_at", None, "", "2026-01-01"]]},
        {"k": doc, "f": [["origin", None, "", "inbox:1"]]},
        {"k": part, "f": [["issued", None, 0, 5]]},
        {"k": key_of("no", "PD6901"), "new": {"v": 99}},
        {"k": key_of("device", a.id), "f": [["pc_role", None, "admin", "admin"]]},
        {"k": key_of("inbox", "1"), "new": {"id": "1"}},
        {"k": key_of("photo", "T001"), "new": {"v": {}}},
        {"k": key_of("what", "1"), "new": {}},
        {"k": item_key(main, "T-001"), "f": [["secret", None, None, 1]]},
        {"k": item_key(main, "T-001"), "f": [["on_hand", None, 10, "มาก"]]},
        {"k": key_of("set", "online/token"), "new": {"v": "x"}},
    ]
    for change in wrong:
        if change["k"].startswith("set"):
            continue
        status, out = a.commit([{"k": item_key(main, "T-002"), "f": [["min_qty", None, 0, 1]]}, change])
        assert (status, out["why"]) == (409, "clash"), change
        assert out["clash"][0]["why"] in ("not_allowed", "gone"), (change, out["clash"])
    a.commit([wrong[-1]])
    assert "online/token" not in main.state.settings.shared_values()
    assert {k: t for k, t in main.state.snapshot()[1].items() if t != before[1].get(k)} == {}
    assert (draft.status, s.jobs[0].parts[0].issued) == (ST_DRAFT, 0)
    # a document that is made there: whatever it says of itself, it is a draft of this PC
    status, _out = a.do("doc.post", expect={}, new={"doc_type": "OU", "lines": [{"code": "T-002", "name": "x", "qty": 1}],
                                                    "created_by": "ผู้จัดการ", "posted_by": "ผู้จัดการ", "status": ST_POSTED})
    made = s.ledger.docs[-1]
    assert status == 200 and (made.created_by, made.posted_by) == ("PC-2", "PC-2") and main.item("T-002").on_hand == 9


def test_things_that_make_no_sense(main):
    a = join(main)
    rev = main.state.rev
    good = {"op": "abcdefgh1", "base": rev, "changes": []}
    for path, body in [
        ("pc/commit", {**good, "op": "kurz"}),
        ("pc/commit", {**good, "op": None}),
        ("pc/commit", {**good, "changes": {"k": 1}}),
        ("pc/commit", {**good, "strict": [1]}),
        ("pc/commit", b"not json"),
        ("pc/commit", b"[1]"),
        ("pc/commit", b'{"op":"abcdefgh2","base":"","changes":[{"k":"x","new":{"v":NaN}}]}'),
        ("pc/commit", b'{"op":"abcdefgh2","base":"","changes":[{"k":"x","new":{"v":"\\ud800"}}]}'),
        ("pc/do", {"op": "abcdefgh3", "base": rev, "name": "rm", "args": {}}),
        ("pc/do", {"op": "abcdefgh3", "base": rev, "name": ["number"], "args": {}}),
        ("pc/do", {"op": "abcdefgh3", "base": rev, "name": "number", "args": [1]}),
    ]:
        status, out = a.call("POST", path, body)
        assert (status, out["why"]) == (400, "bad"), (path, body)
    for change in ({}, 5, None, {"k": 5, "new": {}}, {"k": "x"}, {"k": item_key(main, "T-001"), "f": [[1, 2, 3, 4]]},
                   {"k": item_key(main, "T-001"), "f": "x"}, {"k": item_key(main, "T-001"), "new": {}, "del": "x"}):
        status, out = a.commit([change])
        assert (status, out["why"]) == (409, "clash"), change
    for name, args in (("doc.post", {}), ("doc.post", {"new": 5}), ("doc.cancel", {"doc": "PD1"}), ("inbox.confirm", {}),
                       ("map.set", {"racks": 1}), ("place.set", {"codes": "T-001", "location": "A-1"}), ("count.per_day", {"n": "x"}),
                       ("photo.save", {"code": "T-001", "data": "????"}), ("bot.renew", {}), ("bot.mark", {"doc": "x"})):
        status, out = a.do(name, **args)
        assert (status, out["why"]) == (409, "clash") and out["text"], name
    assert a.call("GET", "pc/nothing")[0] == 404
    assert main.state.rev == rev, "nothing was changed by any of this"
    a.schema = "000000000000"
    status, out = a.commit([])
    assert (status, out["why"], out["schema"]) == (409, "schema", shelf.schema_id())
    assert a.call("GET", "pc/snapshot")[0] == 200


def test_sign_in_and_rights(main):
    users = main.state.users
    boss, _code = users.add("หัวหน้า", ["admin"], "4826")
    clerk, _ = users.add("สโตร์", ["store"], "7351")
    guest, _ = users.add("ผู้ดู", ["viewer"], "9164")
    a = join(main, "store")
    listed = a.ok("GET", "pc/users")
    assert [u["name"] for u in listed] == ["หัวหน้า", "สโตร์", "ผู้ดู"] and set(listed[0]) == {"id", "name", "roles", "disabled"}
    assert boss.pin_hash not in json.dumps(listed)
    key = item_key(main, "T-001")
    change = [{"k": key, "f": [["min_qty", None, 2, 5]]}]
    status, out = a.commit(change)
    assert (status, out["why"]) == (401, "session")
    assert a.do("number", book="doc", type="PD")[1]["why"] == "session"
    hello = a.ok("GET", "pc/hello")
    assert hello["signin"] and hello["user"] is None and hello["actor"]["perms"] == ["view"]
    a.rev = hello["rev"]

    assert a.call("POST", "pc/signin", {"user": clerk.id, "pin": "0000"})[1]["why"] == "pin"
    out = a.ok("POST", "pc/signin", {"user": boss.id, "pin": "4826"})
    a.session = out["session"]
    perms = set(out["actor"]["perms"])
    assert "doc_post" in perms and "plan" not in perms  # an admin at a PC that was given only the work of the store
    assert not perms & {p.value for p in pc_devices.NEVER_FROM_PC}
    assert out["user"] == {"id": boss.id, "name": "หัวหน้า", "roles": ["admin"], "must_change": False}
    assert out["session"] not in (main.folder / "mobile" / "mobile.json").read_text("utf-8")
    assert a.commit(change)[0] == 200 and main.item("T-001").min_qty == 5
    status, out = a.do("device.remove", id=a.id)
    assert (status, out["why"]) == (403, "denied") and "rev" in out and main.service.pcs()

    # a viewer changes nothing
    viewer = join(main, "admin", "PC-3")
    viewer.session = viewer.ok("POST", "pc/signin", {"user": guest.id, "pin": "9164"})["session"]
    viewer.snapshot()
    status, out = viewer.commit([{"k": key, "f": [["min_qty", None, 5, 6]]}])
    assert (status, out["clash"][0]["why"]) == (409, "not_allowed")
    assert viewer.do("doc.post", expect={}, new={"doc_type": "OU", "lines": [{"code": "T-001", "name": "x", "qty": 1}]})[1]["why"] == "denied"
    assert viewer.do("bot.claim", docs=[])[1]["why"] == "denied"
    assert viewer.call("POST", "pc/file?name=images/a.jpg", JPG)[1]["why"] == "denied"

    # the session belongs to its PC, survives a restart of the main one, and ends with the user
    thief = Pc(main, viewer.token)
    thief.session = a.session
    assert thief.commit([])[1]["why"] == "session"
    main.again()
    assert a.ok("GET", "pc/hello")["user"]["id"] == boss.id
    main.state.users.set_disabled(guest.id, True)
    assert viewer.commit([])[1]["why"] == "session"
    a.ok("POST", "pc/signout", {})
    assert a.commit([])[1]["why"] == "session"
    lines = [(r["action"], r["actor"]["name"], r["host"]) for r in main.state.audit.records()]
    assert ("user.sign_in", "หัวหน้า", "PC-2") in lines and ("user.sign_out", "หัวหน้า", "PC-2") in lines


def test_a_session_is_over_after_a_day_of_work(main, monkeypatch):
    user, _ = main.state.users.add("หัวหน้า", ["admin"], "4826")
    a = join(main)
    a.session = a.ok("POST", "pc/signin", {"user": user.id, "pin": "4826"})["session"]
    assert a.commit([])[0] == 200
    now = time.time()
    monkeypatch.setattr(pc_devices.time, "time", lambda: now + pc_devices.SESSION_S + 1)
    assert a.commit([])[1]["why"] == "session"


def test_wrong_pins_lock_the_name_once_for_all_pcs(main):
    user, _ = main.state.users.add("หัวหน้า", ["admin"], "4826")
    a, b = join(main), join(main, name="PC-3")
    for n in range(5):
        (a if n % 2 else b).call("POST", "pc/signin", {"user": user.id, "pin": "1111"})
    status, out = a.call("POST", "pc/signin", {"user": user.id, "pin": "4826"})
    assert (status, out["why"]) == (403, "pin") and "ล็อก" in out["text"]
    tried = [r for r in main.state.audit.records() if r["action"] == "user.sign_in_failed"]
    assert len(tried) == 6 and {r["host"] for r in tried} == {"PC-2", "PC-3"}  # written down as at the main PC itself
    assert all(r["obj"]["id"] == user.id and r["actor"]["kind"] == "system" and r["reason"] for r in tried)
    said = json.dumps([{k: v for k, v in r.items() if k not in ("hash", "prev", "ts", "obj")} for r in tried])  # not what is random
    assert "1111" not in said and "4826" not in said and main.state.audit.verify() == []


def test_phones_tunnel_and_removed_pcs(main):
    pc = join(main)
    device, p = phone(main)
    for path in ("pc/hello", "pc/snapshot", "pc/files", "pc/users"):
        assert p.call("GET", path)[1]["why"] == "not_pc"
    assert p.commit([])[1]["why"] == "not_pc" and p.do("number", book="job")[1]["why"] == "not_pc"
    for method, path, body in (("GET", "hello", None), ("GET", "events?since=0", None), ("GET", "image?code=T-001", None),
                               ("POST", "record", {"job_no": "SO-1", "index": 0, "step": "ตัด", "qty": 1})):
        assert pc.call(method, path, body)[0] == 403
    for head in ({"X-Forwarded-For": "203.0.113.9"}, {"Cf-Connecting-Ip": "203.0.113.9"}):
        assert pc.call("GET", "pc/hello", headers=head)[1]["why"] == "remote"
        assert pc.call("GET", "pc/proof?nonce=" + "a" * 32, headers=head)[1]["why"] == "remote"
        assert pc.call("POST", "pc/commit", {"op": "abcdefgh"}, headers=head)[1]["why"] == "remote"
        code = main.service.new_pc_invite("admin")
        assert pc.call("POST", "pair", {"kind": "pc", "code": code, "name": "x"}, headers=head)[1]["why"] == "remote"
        assert main.service.pc_code() == code
    assert Pc(main, "wrong").call("GET", "pc/hello")[1]["why"] == "device"
    assert Pc(main).call("GET", "pc/snapshot")[0] == 401

    main.service.set_device(pc.id, revoked=True)
    assert pc.call("GET", "pc/snapshot")[1]["why"] == "device"
    main.service.set_device(pc.id, revoked=False, role="planner")
    assert main.service.pcs()[0].role == "pc", "a PC never becomes a phone"
    assert pc.call("GET", "pc/hello")[0] == 200
    main.state.stop_sharing()
    assert pc.call("GET", "pc/hello")[1]["why"] == "not_main"
    main.service.remove_device(pc.id)
    assert pc.call("GET", "pc/hello")[1]["why"] == "device"


def test_large_bodies(main, monkeypatch):
    a = join(main)
    a.snapshot()
    key = item_key(main, "T-001")
    body = {"op": a.op(), "base": a.rev, "changes": [{"k": key, "f": [["remark", None, "", "ก" * 1_000_000]]}]}
    packed = gzip.compress(json.dumps(body).encode())
    status, _ = a.call("POST", "pc/commit", packed, {"Content-Encoding": "gzip"})
    assert status == 200 and len(main.item("T-001").remark) == 1_000_000  # 3 MB: more than a phone may send
    monkeypatch.setattr(pc_api, "MAX_COMMIT", 100_000)
    bomb = gzip.compress(b'{"op":"' + b"a" * 5_000_000 + b'"}')
    assert len(bomb) < 100_000 and a.call("POST", "pc/commit", bomb, {"Content-Encoding": "gzip"})[0] == 413
    assert a.call("POST", "pc/commit", b" " * 300_000)[0] == 413  # said, not only a broken connection
    assert a.call("POST", "pc/commit", b"\x1f\x8bxx", {"Content-Encoding": "gzip"})[0] == 400

    # refused before it is read: the connection goes on with the next call
    def two():
        conn = http.client.HTTPSConnection("127.0.0.1", main.server.port, timeout=20, context=a.context)
        conn.request("POST", "/api/pc/commit", b"x" * 90_000, {"Authorization": "Bearer nobody"})
        first = conn.getresponse()
        first.read()
        conn.request("GET", "/api/pc/hello", headers={"Authorization": f"Bearer {a.token}"})
        second = conn.getresponse()
        second.read()
        conn.close()
        return first.status, second.status

    assert wait(two) == (401, 200)


def test_the_work_of_others_waits_for_the_work_of_the_main_pc(main):
    """A window asks something in the middle of one_save (its own event loop runs then)."""
    a = join(main)
    device, p = phone(main, "station")
    key = item_key(main, "T-001")
    change, record = [{"k": key, "f": [["min_qty", None, 2, 5]]}], {"job_no": "SO-1", "index": 0, "step": "ตัด", "qty": 2}
    with main.state.one_save():
        a.rev = main.state.rev
        assert a.commit(change, op="same-op-1")[0] == a.do("number", book="job")[0] == p.call("POST", "record", record)[0] == 503
    assert main.item("T-001").min_qty == 2 and not main.state.jobs[0].parts[0].done
    assert a.commit(change, op="same-op-1")[0] == p.call("POST", "record", record)[0] == 200


def test_many_at_once(main):
    """Four PCs save and cancel documents and count, all at the same time: the balance is what the movements say."""
    pcs = [join(main, name=f"PC-{n}") for n in range(4)]
    main.state.stock_sources[SRC].items[0].on_hand = 1000.0
    main.state.save_library()
    left = threading.Barrier(4)

    def work(pc, n):
        left.wait()
        done = []
        for i in range(12):
            status, out = pc.ask("POST", "pc/do", pc.do_body("doc.post", expect={}, new={
                "doc_type": "OU" if i % 2 else "RR", "lines": [{"code": "T-001", "name": "ฝา", "qty": n + 1}]}))
            assert status == 200, out
            done.append(out["answer"]["doc_no"])
            if i % 4 == 3:
                assert pc.ask("POST", "pc/do", pc.do_body("doc.cancel", doc=done[-1]))[0] == 200
            if i % 5 == 4:  # only when nobody else was in between
                seen = main.item("T-001").on_hand
                assert pc.ask("POST", "pc/do", pc.do_body("count.save", rows=[
                    {"code": "T-001", "counted": seen + 1, "seen": seen}]))[0] in (200, 409)
        return done

    numbers = [no for done in wait(*(lambda pc=pc, n=n: work(pc, n) for n, pc in enumerate(pcs))) for no in done]
    assert len(numbers) == len(set(numbers)) == 48
    s = main.state
    assert len({d.doc_no for d in s.ledger.docs}) == len(s.ledger.docs)
    assert main.item("T-001").on_hand == 1000 + sum(m.qty for m in s.ledger.movements)
    assert saved(main)["stock_sources"][SRC]["items"][0]["on_hand"] == main.item("T-001").on_hand
    assert s.audit.verify() == [] and pcs[0].snapshot() == s.snapshot()[1]


def test_a_full_disk_is_said_and_nothing_stays(main, monkeypatch):
    a = join(main)
    a.snapshot()
    from partlist_studio.core import fileio

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(fileio, "atomic_write_texts", full)
    op, change = a.op(), [{"k": item_key(main, "T-001"), "f": [["min_qty", None, 2, 5]]}]
    status, out = a.commit(change, op=op)
    assert status == 409 and "ดิสก์" in out["text"] and main.item("T-001").min_qty == 2
    monkeypatch.undo()
    assert a.ok("GET", f"pc/op?id={op}") == {"known": False}
    assert a.commit(change, op=op)[0] == 200 and main.item("T-001").min_qty == 5


# ---- pictures, Express, the keying bot ------------------------------------------------------------------------------------------
def test_pictures(main):
    a = join(main)
    name = "pc/file?name=images/%E0%B9%81%E0%B8%9A%E0%B8%9A/row001.jpg"
    out = a.ok("POST", name, JPG)
    sha1 = hashlib.sha1(JPG).hexdigest()
    assert out == {"name": "images/แบบ/row001.jpg", "size": len(JPG), "sha1": sha1}
    assert (main.folder / "images" / "แบบ" / "row001.jpg").read_bytes() == JPG
    assert a.ok("GET", "pc/files") == [out]
    assert wait(lambda: a.raw("GET", name)) == (200, JPG) and a.headers["Content-Type"] == "image/jpeg"
    other = JPG + b"!"
    status, out = a.call("POST", name, other)
    assert (status, out["why"], out["sha1"]) == (409, "exists", sha1)
    a.ok("POST", name + f"&was={sha1}", other)
    a.ok("POST", name, other)  # the same again is fine
    assert a.ok("GET", "pc/files")[0]["sha1"] == hashlib.sha1(other).hexdigest()
    (main.folder / "secret.jpg").write_bytes(JPG)
    for bad_name in ("../library.json", "images/../secret.jpg", "images/..%5Csecret.jpg", "images//secret.jpg", "/etc/passwd",
                     "images/a.json", "library.json", "images/C:/x.jpg", "images/con.jpg", "images/.", "mobile/mobile.json",
                     "mobile/photos/../mobile.json", "images/a%00.jpg", ""):
        assert a.call("GET", f"pc/file?name={bad_name}")[0] == 400, bad_name
        assert a.call("POST", f"pc/file?name={bad_name}", JPG)[0] == 400, bad_name
    assert a.call("POST", "pc/file?name=images/a.jpg", b"MZ program")[0] == 400
    assert a.call("POST", "pc/file?name=mobile/photos/a.jpg", JPG)[0] == 400
    assert a.call("GET", "pc/file?name=images/none.jpg")[1]["why"] == "gone"
    assert not list(main.folder.rglob("*.tmp"))

    status, out = a.do("photo.save", code="T-001", data=base64.b64encode(PNG).decode())
    assert status == 200 and key_of("photo", "T001") in out["records"]
    first = out["answer"]["file"]
    assert (main.folder / first).read_bytes() == PNG
    out = a.do("photo.save", code="T-001", data=base64.b64encode(JPG).decode())[1]
    names = [f["name"] for f in a.ok("GET", "pc/files")]
    assert out["answer"]["file"] in names and first not in names


class _Read:
    def __init__(self, rows):
        self.rows = rows

    def to_dict(self):
        return {"rows": self.rows}


def test_what_was_read_from_express(main):
    a = join(main)
    assert a.ok("GET", "pc/hello")["express"] == "" and a.ok("GET", "pc/express") == {"po": None, "moves": None}
    main.state.po_data = _Read(["PO 1"])
    stamp = a.ok("GET", "pc/hello")["express"]
    assert stamp and a.ok("GET", "pc/express") == {"po": {"rows": ["PO 1"]}, "moves": None}
    etag = a.headers["ETag"]
    assert stamp in etag and wait(lambda: a.raw("GET", "pc/express", headers={"If-None-Match": etag}))[0] == 304
    main.state.move_data = _Read([1])
    assert a.ok("GET", "pc/hello")["express"] != stamp
    status, out = wait(lambda: a.raw("GET", "pc/express", headers={"If-None-Match": etag, "Accept-Encoding": "identity"}))
    assert status == 200 and json.loads(out)["moves"] == {"rows": [1]}


def test_one_pc_keys_into_express_at_a_time(main):
    s = main.state
    doc = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    draft = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    s.post_job_doc(doc)
    clock = [100.0]
    main.service.bot._clock = lambda: clock[0]  # the clock of the main PC alone
    a, b = join(main, name="PC-A"), join(main, name="PC-B")
    assert a.do("bot.claim", docs=[draft.doc_no])[0] == 409
    out = a.do("bot.claim", docs=[doc.doc_no])[1]["answer"]
    lease = out["lease"]
    assert out["seconds"] == 120 and out["docs"] == [doc.doc_no]
    status, out = b.do("bot.claim", docs=[doc.doc_no])
    assert status == 409 and out["text"].startswith("PC-A กำลังคีย์เข้า Express อยู่")
    with pytest.raises(pc_devices.LeaseTaken):
        main.service.bot.claim("main")
    clock[0] += 100
    assert a.do("bot.renew", lease=lease)[0] == 200
    clock[0] += 100
    assert b.do("bot.claim", docs=[])[0] == 409 and b.do("bot.mark", lease="x", doc=doc.doc_no, state="keyed")[0] == 409
    b.do("bot.release", lease=lease)
    assert main.service.bot.taken, "only by the PC that has it"
    status, out = a.do("bot.mark", lease=lease, doc=doc.doc_no, state="partial")
    assert status == 200 and doc.key_partial and not doc.keyed_at
    status, out = a.do("bot.mark", lease=lease, doc=doc.doc_no, state="keyed")
    assert status == 200 and (doc.keyed_by, doc.key_partial) == ("PC-A", "") and key_of("doc", doc.doc_no) in out["records"]
    assert saved(main)["ledger"]["docs"][0]["keyed_at"] == doc.keyed_at == out["answer"]["keyed_at"]
    clock[0] += 121  # silent: somebody else may
    status, out = b.do("bot.claim", docs=[doc.doc_no])
    assert status == 409 and "คีย์เข้า Express แล้ว" in out["text"]
    assert b.do("bot.claim", docs=[doc.doc_no], again=True)[0] == 200
    assert a.do("bot.renew", lease=lease)[0] == 409  # too late
    main.service.set_device(b.id, revoked=True)
    assert not main.service.bot.taken


# ---- the phones' side of it -----------------------------------------------------------------------------------------------------
def test_inbox_from_another_pc(main):
    a = join(main)
    device, p = phone(main)
    sent = p.ok("POST", "pick", {"job_no": "SO-1", "lines": [{"index": 0, "code": "T-001", "qty": 2}]})
    a.rev = main.state.rev
    status, out = a.do("inbox.confirm", id=sent["id"], post=True)
    assert status == 200 and out["answer"]["posted"] and out["answer"]["status"] == CONFIRMED
    doc = main.state.ledger.docs[-1]
    assert (doc.origin, doc.posted_by, doc.status) == (f"inbox:{sent['id']}", "PC-2", ST_POSTED)
    assert main.item("T-001").on_hand == 8 and main.state.jobs[0].parts[0].issued == 2
    assert {key_of("doc", doc.doc_no), key_of("inbox", sent["id"])} <= set(out["records"])
    status, out = a.do("inbox.confirm", id=sent["id"], post=True)
    assert status == 409 and "ปิดแล้ว" in out["text"] and main.item("T-001").on_hand == 8
    assert a.do("inbox.reject", id=sent["id"])[0] == 409
    second = p.ok("POST", "stockdoc", {"doc_type": "OU", "lines": [{"code": "T-001", "qty": 2}]})
    assert a.do("inbox.reject", id=second["id"], reason="ส่งซ้ำ")[1]["answer"]["status"] == "ไม่ใช้"
    problem = p.ok("POST", "problem", {"text": "เครื่องเสีย"})
    assert a.do("problem.solve", id=problem["id"])[0] == 200
    status, out = a.do("place.set", location="A-01", codes=["T-001"], new_ok=True)
    assert status == 200 and main.state.catalog.locations["T001"] == "A-01"
    assert a.do("place.set", location="B-77", codes=["T-001"])[0] == 409  # not on the map
    assert a.do("map.set", racks=[{"code": "a", "name": "ชั้น", "levels": 2, "slots": 4}])[1]["answer"] == {"count": 1}
    assert a.do("count.per_day", n=3)[1]["answer"] == {"n": 3} and main.state.counts.per_day == 3


def test_confirm_goes_on_where_the_pc_went_off(main):
    """library.json had the document, mobile.json did not yet have the closed entry: it is only closed, not made again."""
    sub = Submission("a1", "doc", "มือถือ 1", lines=[{"code": "T-001", "qty": 1}], step="OU")
    main.service.data.inbox.append(sub)
    main.service.save()
    doc = main.service.confirm("a1", post=True)
    sub.status, sub.doc_no, sub.closed = "รอตรวจ", "", ""
    main.service.save()
    assert main.service.pending()
    assert main.service.confirm("a1", post=True).doc_no == doc.doc_no
    assert not main.service.pending() and len(main.state.ledger.docs) == 1 and main.item("T-001").on_hand == 9
    sub.status, sub.doc_no, sub.closed = "รอตรวจ", "", ""
    main.service.save()
    main.again()  # the next start sees it by itself
    assert main.service.data.inbox[0].doc_no == doc.doc_no
    assert not main.service.pending() and len(main.state.ledger.docs) == 1 and main.item("T-001").on_hand == 9


def test_confirm_is_one_save(main, monkeypatch):
    """The entry cannot be closed: no document, no balance, no count on the job, and nobody is told."""
    main.service.data.inbox.append(Submission("a1", "doc", "มือถือ 1", lines=[{"code": "T-001", "qty": 1}], step="PD", job_no="SO-1"))
    main.service.save()
    main.events.clear()
    monkeypatch.setattr(main.service, "save", lambda: (_ for _ in ()).throw(MobileError("หยุด")))
    with pytest.raises(MobileError):
        main.service.confirm("a1", post=True)
    monkeypatch.undo()
    assert main.item("T-001").on_hand == 10 and not main.state.ledger.docs and main.state.jobs[0].parts[0].issued == 0
    assert main.service.pending()[0].status == "รอตรวจ" and not main.events
    writes = []
    from partlist_studio.core import fileio

    real = fileio.atomic_write_texts
    monkeypatch.setattr(fileio, "atomic_write_texts", lambda files, **k: (writes.append(len(files)), real(files, **k)))
    main.service.confirm("a1", post=True)
    assert writes == [2] and main.events == ["confirmed"]


@pytest.mark.parametrize("sharing", [True, False])
def test_a_phone_that_sends_again_after_a_restart(main, sharing):
    if not sharing:
        main.state.stop_sharing()
    device, p = phone(main, "station")
    body = {"job_no": "SO-1", "index": 0, "code": "T-001", "step": "ตัด", "qty": 2}
    status, first = p.call("POST", "record", body, {"X-Request-Id": "r-1"})
    assert status == 200 and first["taken"] == 2
    main.again()
    status, second = p.call("POST", "record", body, {"X-Request-Id": "r-1"})
    assert status == 200 and second["taken"] == 2 and main.state.jobs[0].parts[0].done == {"ตัด": 2}
    assert main.state.jobs[0].log[-1].by == "มือถือ 1" and len(main.state.jobs[0].log) == 1
    status, _ = p.call("POST", "problem", {"text": "เครื่องเสีย"}, {"X-Request-Id": "r-2"})
    main.again()  # this one is only in mobile.json
    p.call("POST", "problem", {"text": "เครื่องเสีย"}, {"X-Request-Id": "r-2"})
    assert status == 200 and len(main.service.data.inbox) == 1


def test_a_phone_that_shows_an_old_list(main):
    device, p = phone(main, "station")
    main.state.jobs[0].parts.reverse()
    main.state.save_jobs()
    for name, more in (("record", {}), ("scrap", {"reason": "พับผิด"})):
        body = {"job_no": "SO-1", "index": 0, "code": "T-001", "step": "ตัด", "qty": 1, **more}
        assert p.call("POST", name, body)[0] == 409
        assert p.call("POST", name, {**body, "index": 1})[0] == 200
    lines = [{"index": 0, "code": "T-001", "qty": 1}]
    assert p.call("POST", "pick", {"job_no": "SO-1", "lines": lines})[0] == 409
    lines[0]["code"] = "T-002"
    assert p.call("POST", "pick", {"job_no": "SO-1", "lines": lines})[0] == 200
    assert p.call("POST", "record", {"job_no": "SO-1", "index": 0, "step": "ตัด", "qty": 1})[0] == 200  # an older app


def test_a_pc_alone_answers_no_other_pc(app, tmp_path, cert_dir):
    m = Main(tmp_path / "one", cert_dir)
    try:
        code = m.service.new_pc_invite("admin")
        p = Pc(m)
        assert p.call("POST", "pair", {"kind": "pc", "code": code, "name": "x"})[1]["why"] == "not_main"
        assert p.call("GET", "pc/proof?nonce=" + "a" * 32)[0] == 403
        phone(m)
        data = json.loads((tmp_path / "one" / "mobile" / "mobile.json").read_text("utf-8"))
        assert "sessions" not in data and "pc_role" not in data["devices"][0] and "ops" not in data
    finally:
        m.server.stop()


def test_rights_named_here_exist():
    assert {Perm.USERS, Perm.DEVICE_ADMIN} <= pc_devices.NEVER_FROM_PC
    assert set(pc_api.COMMANDS).isdisjoint(AppState.COMMANDS)


# ---- what another PC may not send -------------------------------------------------------------------------------------------
def test_a_picture_is_only_a_picture_of_the_data_folder(main):
    """The path of a picture is opened by the main PC and handed to every phone."""
    a, (_d, p) = join(main), phone(main)
    a.snapshot()
    secret = main.folder / "users.json"
    secret.write_text('{"pin": "x"}', "utf-8")
    fake = main.folder / "images" / "x.png"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text('{"pin": "x"}', "utf-8")
    part = main.state.jobs[0].parts[0]
    key = key_of("part", "SO-1", part.uid)
    for bad in (str(secret), "@data/users.json", "@data/images/../users.json", "@data/mobile/photos/x.png", "@data/images/x.json",
                "@data/images/x.png\0", "\\\\server\\share\\x.png", 5):
        assert a.commit([{"k": key, "f": [["image", None, "", bad]]}])[0] == 409, bad
        row = {"name": "T", "title": "", "rows": [{"name": "ฝา", "codes": ["T-001"], "image": bad}], "source": ""}
        assert a.commit([{"k": key_of("model", "T"), "new": row}])[0] == 409, bad
    part.image = str(secret)  # whatever is in the data already
    main.state.save_jobs()
    for q in ("orig=1", "s=200", ""):
        status, out = p.call("GET", f"image?code=T-001&{q}")
        assert status == 404 and "pin" not in str(out)
    part.image = ""
    main.state.save_jobs()
    # one of the folder is fine, whether it is there yet or not; a file that only has the name of a picture is not sent
    a.snapshot()
    assert a.commit([{"k": key, "f": [["image", None, "", "@data/images/x.png"]]}])[0] == 200
    assert p.call("GET", "image?code=T-001&orig=1")[0] == 404
    fake.write_bytes(PNG)
    status, out = wait(lambda: p.raw("GET", "image?code=T-001&orig=1"))
    assert (status, out) == (200, PNG)
    # one that a part has already may go with it into another job
    a.snapshot()
    outside = main.state.data_dir().parent / "elsewhere.png"
    main.state.jobs[0].parts[1].image = str(outside)
    main.state.save_jobs()
    a.snapshot()
    assert a.commit([{"k": key, "f": [["image", None, "@data/images/x.png", str(outside)]]}])[0] == 200


def test_settings_and_places_of_the_wrong_kind_are_refused(main):
    a = join(main)
    records = a.snapshot()
    a.rev, before = main.state.rev, dict(main.state.shelf.truth)
    s_key = lambda name: key_of("set", name)  # noqa: E731
    was = lambda name: json.loads(records[s_key(name)])["v"]  # noqa: E731
    bad = [{"k": s_key(n), "f": [["v", None, was(n), v]]} for n, v in (
        ("stock/replenish", "[1, 2]"), ("stock/replenish", '{"lead_days": "x"}'), ("stock/replenish", '{"lead_days": NaN}'),
        ("stock/replenish", 5), ("stock/replenish", "{"), ("laser/params", "[]"), ("laser/params", '{"speeds": 5}'),
        ("dwg/densities", '{"SS400": null}'), ("laser/custom_sheets", "{}"), ("laser/custom_sheets", "[5]"),
        ("dwg/default_thickness", "nan"), ("match/nearest", {"a": 1}))]
    bad += [{"k": s_key("users/admin"), "new": {"v": "x"}}, {"k": key_of("slot", "T-001"), "new": {"v": 5}},
            {"k": key_of("slot", "T-001"), "new": {"v": ["A"]}}, {"k": key_of("group", "T-001"), "new": {"v": {"a": 1}}},
            {"k": key_of("stock", "active_sources"), "f": [["v", None, [SRC], [5]]]},
            {"k": key_of("source", "ใหม่"), "new": {"source": 5, "has_quantities": True}},
            {"k": key_of("source", "ใหม่"), "new": {"source": "x", "has_quantities": "no"}}]
    for change in bad:
        status, out = a.commit([change])
        assert status == 409 and out["clash"][0]["why"] == "not_allowed", (change, out)
    assert main.state.shelf.truth == before
    good = [("stock/replenish", '{"lead_days": 9}'), ("laser/custom_sheets", '[[1219, 2438, 0, "x"]]'), ("dwg/default_thickness", "3")]
    assert a.commit([{"k": s_key(n), "f": [["v", None, was(n), v]]} for n, v in good])[0] == 200
    assert main.state.settings.replenish.lead_days == 9 and main.state.settings.custom_sheets
    assert a.commit([{"k": key_of("slot", "T001"), "new": {"v": "P-A-01"}}])[0] == 200


@pytest.mark.parametrize("text", ["[1]", "5", "null", '{"lead_days": "x", "speeds": {"a": 5}, "pierce": 1}', '{"history_days": 1e999}'])
def test_a_setting_nobody_can_read_does_not_stop_the_program(main, text):
    for key in ("stock/replenish", "laser/params", "dwg/densities", "laser/custom_sheets"):
        main.state.settings.q.setValue(key, text)
    s = main.state.settings
    assert s.replenish.lead_days > 0 and s.laser.gap >= 0 and s.densities and s.custom_sheets == []


def test_the_audit_log_takes_no_made_up_lines(main):
    viewer, store = join(main, "viewer", "PC-V"), join(main, "store", "PC-S")
    made_up = [{"action": x, "type": "job", "id": "SO-1", "after": {"x": 1}} for x in (
        "job.undo_cancelled", "phone.reject", "doc.keyed", "doc.key_partial", "doc.void_in_express_done", "stock.location", "store.map",
        "pc.joined", "sharing.main", "user.add", "doc.post", "doc.cancel", "doc.express_no", "stock.count", "device.role", "anything")]
    n = len(main.state.audit.records())
    for pc in (viewer, store):
        pc.snapshot()
        assert pc.commit([], log=made_up)[0] == 200
    assert viewer.commit([], log=[{"action": "pr.new", "type": "pr", "id": "PR1"}, {"action": "bot.run_end"}])[0] == 200
    assert len(main.state.audit.records()) == n
    long = {"action": "pr.new", "type": "pr", "id": "PR1", "after": {"x": "y" * 900_000}}
    assert store.commit([], log=[long])[0] == 200
    (line,) = main.state.audit.records()[n:]
    assert line["action"] == "pr.new" and len(json.dumps(line)) < 2000
    # the place of an item, together with the change itself
    assert store.commit([{"k": key_of("slot", "T001"), "new": {"v": "A-1"}}],
                        log=[{"action": "stock.location", "type": "item", "id": "T-001"}])[0] == 200
    assert main.state.audit.records()[-1]["action"] == "stock.location"


def test_the_second_file_cannot_be_put_in_place(main, monkeypatch):
    """The balances and the phones' data are two files: 'not saved' has to be true after the program is opened again too."""
    s, real = main.state, os.replace
    doc = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 3)])
    s.save_library()
    tries = []

    def locked(a, b):
        if str(b).endswith("mobile.json"):
            tries.append(b)
            raise PermissionError(13, "in use")
        return real(a, b)

    def both():
        with s.one_save():
            s.post_job_doc(doc)
            main.service.data.options["x"] = 1
            main.service.save()

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(shelf.NotSaved):
        both()
    assert len(tries) > 2 and main.item("T-001").on_hand == 10
    monkeypatch.setattr(os, "replace", real)
    assert saved(main)["stock_sources"][SRC]["items"][0]["on_hand"] == 10
    assert not list(main.folder.glob("**/*.tmp")) + list(main.folder.glob("**/*.old"))
    # only held for a moment by another program: saved
    n = []
    monkeypatch.setattr(os, "replace", lambda a, b: n.append(b) or locked(a, b) if len(n) < 2 else real(a, b))
    both()
    monkeypatch.setattr(os, "replace", real)
    assert saved(main)["stock_sources"][SRC]["items"][0]["on_hand"] == 7
    assert not list(main.folder.glob("**/*.tmp")) + list(main.folder.glob("**/*.old"))
