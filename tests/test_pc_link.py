"""A joined PC (core/pc_client.py, core/joining.py, ui/pc_link.py, ui/join_dialog.py): the main PC is another process, as in
the factory, and everything between them goes over real HTTPS."""

import hashlib
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QTableWidget  # noqa: E402

from partlist_studio.core import access, assistant, certs, joining, pc_client  # noqa: E402
from partlist_studio.core.access import Perm  # noqa: E402
from partlist_studio.core.joining import LinkInfo  # noqa: E402
from partlist_studio.core.mobile import MobileError  # noqa: E402
from partlist_studio.core.movements import ST_DRAFT, ST_POSTED, DocLine  # noqa: E402
from partlist_studio.core.pc_client import LinkError, NoAnswer, PcClient, Refused, WrongProof  # noqa: E402
from partlist_studio.core.production import Job  # noqa: E402
from partlist_studio.core.shelf import NotSaved  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402
from partlist_studio.core.users import UserError, UserStore  # noqa: E402
from partlist_studio.ui import join_dialog, pc_link  # noqa: E402
from partlist_studio.ui import state as state_mod  # noqa: E402
from partlist_studio.ui.join_dialog import JoinDialog  # noqa: E402
from partlist_studio.ui.main_window import MainWindow  # noqa: E402
from partlist_studio.ui.state import AppState  # noqa: E402

SRC = "คลังทดสอบ"
JPG = b"\xff\xd8\xff" + b"picture" * 30

# The main PC. A line on stdin is a piece of Python run on its main thread; the answer is one line of JSON (`out`).
MAIN = r'''
import json, sys, threading, traceback
from pathlib import Path
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication
app = QApplication([])
app.setOrganizationName("RRS-tests"); app.setApplicationName("PcLinkMain")
from partlist_studio.core.mobile import MobileService
from partlist_studio.core.mobile_server import MobileServer
from partlist_studio.core.movements import DocLine
from partlist_studio.core.production import Job, JobPart
from partlist_studio.core.stock import StockItem, StockList
from partlist_studio.ui.mobile_hub import MainThreadExecutor
from partlist_studio.ui.state import AppState
folder, certs_, src = sys.argv[1:4]
state = AppState(data_dir=folder)
service = MobileService(state, state.data_dir() / "mobile", on_event=lambda *_a: None)
if not state.stock_sources:
    state.stock_sources[src] = StockList(source=src, items=[
        StockItem("T-001", "ฝา", on_hand=10, min_qty=2), StockItem("T-002", "เสา", on_hand=10)])
    state.active_sources = [src]
    state.jobs = [Job("SO-1", parts=[JobPart("1", "T-001", "ฝา", qty_per_set=1, required=5, route=["ตัด", "พับ"])])]
    state.rebuild_stock()
state.start_sharing()
server = None
def serve(port=0):
    global server
    server = MobileServer(service, certs_, MainThreadExecutor(), port=port, http_port=0, host="127.0.0.1")
    server.start()
    return server.port
def item(code): return next(i for i in state.stock.items if i.code == code)
names = globals()
class Ear(QObject):
    line, end = Signal(str), Signal()
ear = Ear()
def do(text):
    names["out"] = None
    try:
        exec(json.loads(text), names)
        answer = {"out": names["out"]}
    except Exception:
        answer = {"error": traceback.format_exc()}
    sys.stdout.write("=>" + json.dumps(answer) + "\n"); sys.stdout.flush()
ear.line.connect(do, Qt.QueuedConnection)
ear.end.connect(app.quit, Qt.QueuedConnection)  # quit() itself from the other thread can lock up
def listen():
    for line in sys.stdin: ear.line.emit(line)
    ear.end.emit()
threading.Thread(target=listen, daemon=True).start()
sys.stdout.write("=>" + json.dumps({"out": serve(int(sys.argv[4]))}) + "\n"); sys.stdout.flush()
app.exec()
if server: server.stop()
'''


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _own_settings(app):
    app.setOrganizationName("RRS-tests")
    app.setApplicationName("PcLinkTests")
    state_mod.Settings().q.clear()
    yield
    state_mod.Settings().q.clear()


@pytest.fixture(scope="module")
def cert_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("certs")  # making the keys is slow: once


class Main:
    def __init__(self, folder: Path, cert_dir: Path):
        self.folder, self.cert_dir, self.port = folder, cert_dir, 0
        self.open()

    def open(self) -> None:
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
               "PYTHONPATH": str(Path(joining.__file__).parents[2])}
        self.p = subprocess.Popen(
            [sys.executable, "-c", MAIN, str(self.folder), str(self.cert_dir), SRC, str(self.port)], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        self.answers: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, args=(self.p, self.answers), daemon=True).start()
        self.port = self._answer()

    @staticmethod
    def _read(p, answers) -> None:
        for line in p.stdout:
            if line.startswith("=>"):
                answers.put(json.loads(line[2:]))
        answers.put({"error": "the main PC is off"})

    def _answer(self):
        answer = self.answers.get(timeout=60)
        assert "error" not in answer, answer["error"]
        return answer["out"]

    def run(self, code: str):
        self.p.stdin.write(json.dumps(code) + "\n")
        self.p.stdin.flush()
        return self._answer()

    def off(self) -> None:
        """Pulled out, not closed."""
        self.p.kill()
        self.p.wait(20)
        self.p.stdin.close()

    def saved(self) -> dict:
        return json.loads((self.folder / "library.json").read_text(encoding="utf-8"))

    def code(self, role: str = "admin") -> str:
        return self.run(f"out = service.new_pc_invite({role!r})")


@pytest.fixture()
def main(app, tmp_path, cert_dir):
    m = Main(tmp_path / "main", cert_dir)
    yield m
    if m.p.poll() is None:
        m.off()


def until(ok, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not ok():
        assert time.monotonic() < end, "it did not happen"
        QCoreApplication.processEvents(QEventLoop.AllEvents, 10)
        time.sleep(0.002)


@pytest.fixture()
def pcs():
    """Makes joined PCs, and closes them."""
    made = []

    def make(main, folder: Path, role: str = "admin", name: str = "PC-2", bring=(), start=True) -> AppState:
        info, _hello = pc_client.pair("127.0.0.1", main.port, main.code(role), name)
        info.bring = list(bring)
        folder.mkdir(parents=True, exist_ok=True)
        info.save(folder)
        state = AppState(data_dir=folder)
        state.join(info.lib_id)
        return again(state, start)

    def again(state: AppState, start=True) -> AppState:
        link = pc_link.open_link(state)
        state.phones = pc_link.RemoteService(state, state.data_dir() / "mobile")
        link.waits = (0.1, 0.2)
        link.said = []
        link.news.connect(link.said.append)
        made.append(link)
        if start:
            link.start()
            until(lambda: link.online)
        return state

    make.again = again
    yield make
    for link in made:
        link.close()


@pytest.fixture()
def pc(main, pcs, tmp_path):
    (tmp_path / "pc").mkdir()
    return pcs(main, tmp_path / "pc")


def item(state, code: str):
    return next(i for i in state.stock.items if i.code == code)


def hashes(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file() and p.parts[len(folder.parts)] not in ("shared", "backups")}


def old_data(folder: Path) -> dict[str, str]:
    """A PC that worked alone until now."""
    s = AppState(data_dir=folder)
    s.stock_sources["เดิม"] = StockList(source="เดิม", items=[StockItem("OLD-1", "ของเดิม", on_hand=3)])
    s.active_sources = ["เดิม"]
    s.catalog.locations.update({"T-001": "A-1", "T-002": "A-2"})
    s.rebuild_stock()
    for n in range(2):
        s.ledger.new_doc("RR", lines=[DocLine("OLD-1", "ของเดิม", 1)])
    s.save_library()
    (folder / "images").mkdir(exist_ok=True)
    (folder / "images" / "a.jpg").write_bytes(JPG)
    s.deleteLater()
    return hashes(folder)


# ---- who the main PC is (plan test 12) -------------------------------------------------------------------------------
def test_the_code_is_only_sent_to_the_pc_that_proved_it(main, tmp_path, monkeypatch):
    sent = []
    real = PcClient.send
    monkeypatch.setattr(PcClient, "send", lambda self, *a, **k: sent.append((a, k)) or real(self, *a, **k))
    code = main.code()
    wrong = "".join("A" if c != "A" else "B" for c in code)
    with pytest.raises(WrongProof):
        pc_client.pair("127.0.0.1", main.port, wrong, "PC-2")
    assert sent == []
    # a false main PC: it answers, but does not know the code - whatever it says about its certificate
    honest = pc_client._ask_anyone

    def false(address, port, path, timeout, headers=None):
        answer = honest(address, port, path, timeout, headers)
        return {**answer, "ca": certs.ca_pem(other).decode()} if path.startswith("pc/proof") else answer

    other = tmp_path / "false"
    certs.ensure_ca(other)
    monkeypatch.setattr(pc_client, "_ask_anyone", false)
    with pytest.raises(WrongProof):
        pc_client.pair("127.0.0.1", main.port, code, "PC-2")
    assert sent == []
    monkeypatch.setattr(pc_client, "_ask_anyone", honest)
    info, hello = pc_client.pair("127.0.0.1", main.port, f" {code[:4].lower()}-{code[4:]} ", "PC-2")
    assert len(sent) == 1 and info.token and hello["counts"]["items"] == 2
    # joined: another certificate at the same address gets not even the token
    fake = PcClient(LinkInfo(**{**info.__dict__, "ca": certs.ca_pem(other).decode()}))
    with pytest.raises(NoAnswer) as e:
        fake.get("pc/hello")
    assert not e.value.sent


def test_addresses_that_people_type():
    split = pc_client.split_address
    assert split(" 192.168.1.5 ") == ("192.168.1.5", 8443)
    assert split("๑๙๒.168.1.5:8444") == ("192.168.1.5", 8444)
    assert split("https://192.168.1.5:8445/x") == ("192.168.1.5", 8445)
    assert split("http://192.168.1.5:8080/") == ("192.168.1.5", 8443)
    for bad in ("", "a b", "1.2.3.4:x"):
        with pytest.raises(LinkError):
            split(bad)


def test_looking_around(main, monkeypatch):
    found = pc_client.ping("127.0.0.1", main.port)
    assert found.main and found.port == main.port
    monkeypatch.setattr(pc_client, "ping", lambda a, p, _t: pc_client.Found(a, p, main=a.endswith(".1")))
    seen = pc_client.look_around(["127.0.0.77"], main.port)
    assert [f.address for f in seen][:1] == ["127.0.0.1"]


# ---- joining and leaving ------------------------------------------------------------------------------------------------
def test_old_data_stays_and_comes_back(main, pcs, tmp_path):
    folder = tmp_path / "pc"
    before = old_data(folder)
    kept = joining.keep_old(folder)
    assert hashes(kept).items() >= {k: v for k, v in before.items() if k in ("library.json", "images/a.jpg")}.items()
    assert json.loads((kept / "sha1.json").read_text(encoding="utf-8"))["library.json"] == before["library.json"]
    state = pcs(main, folder)
    assert [i.code for i in state.stock.items] == ["T-001", "T-002"]
    item(state, "T-001").on_hand = 7
    state.save_library()
    state.link.close()
    assert {k: v for k, v in hashes(folder).items() if k in before} == before  # nothing of it was touched
    join_dialog.leave_now(state)
    assert not (folder / "link.json").exists()
    back = AppState(data_dir=folder)
    assert back.role == "alone" and [i.code for i in back.stock.items] == ["OLD-1"] and len(back.ledger.docs) == 2
    assert back.can(Perm.PLAN)


def test_a_copy_that_is_not_the_same_stops_it(tmp_path, monkeypatch):
    old_data(tmp_path)
    monkeypatch.setattr(joining.shutil, "copy2", lambda a, b: Path(b).write_bytes(b"other"))
    with pytest.raises(OSError):
        joining.keep_old(tmp_path)
    monkeypatch.setattr(joining.shutil, "disk_usage", lambda _p: shutil._ntuple_diskusage(10, 10, 0))
    with pytest.raises(OSError, match="ที่ว่าง"):
        joining.keep_old(tmp_path)


def test_link_json(tmp_path):
    info = LinkInfo("abc", "STORE", ["10.0.0.2"], 8444, "CA", "secret", "PC-2")
    info.save(tmp_path)
    assert LinkInfo.load(tmp_path) == info
    if os.name == "posix":
        assert (tmp_path / "link.json").stat().st_mode & 0o077 == 0
    (tmp_path / "link.json").write_text("{", encoding="utf-8")
    assert LinkInfo.load(tmp_path) is None


def test_a_joined_pc_without_its_link_only_looks(tmp_path):
    s = AppState(data_dir=tmp_path)
    s.join("abc")
    s = AppState(data_dir=tmp_path)
    assert s.role == "joined" and pc_link.open_link(s) is None
    assert not s.can(Perm.PLAN) and s.can(Perm.VIEW)
    s.jobs.append(Job("X"))
    with pytest.raises(NotSaved):
        s.save_library()
    assert s.jobs == []


def test_what_the_main_pc_lacks_is_brought_over_once(main, pcs, tmp_path):
    folder = tmp_path / "pc"
    old_data(folder)
    main.run("state.catalog.locations['T-001'] = 'Z-9'; state.save_library()")
    state = pcs(main, folder, bring=["places"])
    until(lambda: main.run("out = dict(state.catalog.locations)") == {"T-001": "Z-9", "T-002": "A-2"})
    assert LinkInfo.load(folder).bring == []
    assert any("ตำแหน่งเก็บของ 1" in t for t in state.link.said)
    path = tmp_path / "old.xlsx"
    joining.old_list(joining.old_library(folder), path)
    from openpyxl import load_workbook

    book = load_workbook(path)
    assert book.sheetnames == ["เอกสาร", "งานผลิต", "ยอดสต็อก"] and book["เอกสาร"].max_row == 3


# ---- working together ----------------------------------------------------------------------------------------------------
def test_changes_go_both_ways(main, pc):
    assert pc.link.status.startswith("● เชื่อมกับ")
    item(pc, "T-001").location = "B-2"
    pc.save_library()
    assert main.run("out = item('T-001').location") == "B-2"
    heard = []
    pc.stock_changed.connect(lambda: heard.append(1))
    main.run("item('T-002').location = 'C-3'; state.save_library()")
    until(lambda: item(pc, "T-002").location == "C-3" and heard)
    doc = pc.ledger.new_doc("PD", lines=[DocLine("T-001", "ฝา", 4)])
    pc.save_library()
    pc.post_doc(pc.ledger.find(doc.doc_no))
    assert item(pc, "T-001").on_hand == 6 and pc.ledger.find(doc.doc_no).status == ST_POSTED
    assert main.run("out = item('T-001').on_hand") == 6


def test_the_same_box_changed_on_two_pcs(main, pc):
    real, pc.link._take = pc.link._take, lambda feed: None if feed.get("signed_in") is not None else real(feed)
    main.run("item('T-001').location = 'M-1'; state.save_library()")
    item(pc, "T-001").location = "P-1"
    with pytest.raises(NotSaved) as e:
        pc.save_library()
    assert e.value.clashes and item(pc, "T-001").location == "M-1"
    assert main.run("out = item('T-001').location") == "M-1"
    item(pc, "T-001").location = "P-2"  # after looking: now it is saved
    pc.save_library()
    assert main.run("out = item('T-001').location") == "P-2"


def test_without_the_main_pc_it_only_looks(main, pc):
    main.off()
    until(lambda: not pc.link.online)
    assert "ดูได้อย่างเดียว" in pc.link.why_not
    item(pc, "T-001").location = "X"
    with pytest.raises(NotSaved):
        pc.save_library()
    assert item(pc, "T-001").location == "" and pc.link.pending is None
    assert not pc.can(Perm.PLAN) and pc.can(Perm.VIEW)
    main.open()
    until(lambda: pc.link.online)
    item(pc, "T-001").location = "Y"
    pc.save_library()
    assert main.saved()["stock_sources"][SRC]["items"][0]["location"] == "Y"


def test_a_name_nobody_knows_holds_up_nothing(main, pc, monkeypatch):
    """A Mac looks half a minute for the name of a PC that is off, Windows many seconds."""
    looking, go, real = threading.Event(), threading.Event(), socket.getaddrinfo

    def slow(host, *args, **kw):
        if "STORE" not in str(host):
            return real(host, *args, **kw)
        looking.set()
        go.wait(60)
        raise socket.gaierror("no such name")

    pc.link.info.host = "STORE-NAME.example"
    monkeypatch.setattr(socket, "getaddrinfo", slow)
    try:
        main.off()
        until(lambda: not pc.link.online, 5)
        assert "ดูได้อย่างเดียว" in pc.link.why_not and not pc.can(Perm.PLAN)
        until(looking.is_set, 5)
        main.open()
        until(lambda: pc.link.online, 15)  # found at its old address, while the names are still looked for
        assert not go.is_set()
    finally:
        go.set()


def test_the_main_pc_with_a_new_address_is_found_by_its_name(main, pc, monkeypatch):
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, *a, **k: real("127.0.0.1" if str(host).startswith("STORE") else host, *a, **k))
    info = pc.link.info
    for addresses in (["127.9.9.9"], ["STORE-7"]):  # an old address; a name somebody typed
        there = PcClient(replace(info, addresses=list(addresses), host="STORE", port=main.port), connect_s=0.5)
        try:
            assert there.find() == "127.0.0.1" and there.info.addresses == ["127.0.0.1", *addresses]
        finally:
            there.drop()


def test_opened_without_the_main_pc_it_shows_its_copy(main, pcs, tmp_path):
    (tmp_path / "pc").mkdir()
    pc = pcs(main, tmp_path / "pc")
    item(pc, "T-001").location = "B-3"
    pc.save_library()
    pc.link.close()
    main.off()
    again = pcs.again(AppState(data_dir=tmp_path / "pc"), start=False)
    again.link.start()
    until(lambda: again.link.mode == pc_link.OFFLINE)
    assert item(again, "T-001").location == "B-3" and again.jobs[0].job_no == "SO-1"
    assert not again.can(Perm.PLAN) and "ข้อมูลถึง" in again.link.why_not


def test_another_version_and_other_data(main, pcs, tmp_path, monkeypatch):
    (tmp_path / "pc").mkdir()
    pc = pcs(main, tmp_path / "pc")
    pc.link.close()
    with monkeypatch.context() as m:
        m.setattr(pc_link.shelf, "schema_id", lambda: "older")
        again = pcs.again(AppState(data_dir=tmp_path / "pc"), start=False)
        again.link.start()
        until(lambda: again.link.mode == pc_link.VERSION)
        assert "อัปเดต" in again.link.why_not and not again.can(Perm.PLAN)
        again.link.close()
    main.run("state.lib_id = 'other1'")
    again = pcs.again(AppState(data_dir=tmp_path / "pc"), start=False)
    again.link.start()
    until(lambda: again.link.mode == pc_link.OTHER)
    assert not again.link.online


def test_express_is_read_by_the_main_pc(main, pc):
    main.run("""
from datetime import datetime
from partlist_studio.core.express_po import PoData
state.po_data = PoData(company='ทดสอบ', read_at=datetime(2026, 1, 31, 8, 0))
state.orders_changed.emit(); item('T-001').location = 'E-1'; state.save_library()
""")
    until(lambda: pc.po_data is not None)
    assert pc.po_data.company == "ทดสอบ" and pc.po_data.read_at.hour == 8
    until(lambda: (pc.data_dir() / "express.json").is_file())


# ---- the answer that was lost ------------------------------------------------------------------------------------------
def lose_answers(link, monkeypatch, after: bool, times: int = 100) -> list:
    """The network goes away: before a commit arrived, or after it was done."""
    real, calls = link.client.post, []

    def post(path, body, timeout=75):
        if path == "pc/commit" and len(calls) < times:
            calls.append(body["op"])
            if after:
                real(path, body, timeout)
            raise NoAnswer(sent=True)
        return real(path, body, timeout)

    monkeypatch.setattr(link.client, "post", post)
    return calls


def test_an_answer_that_was_lost_is_found(main, pc, monkeypatch):
    calls = lose_answers(pc.link, monkeypatch, after=True, times=1)
    item(pc, "T-001").on_hand = 8
    pc.save_library()  # asked by its number: it was done
    assert len(calls) == 1 and item(pc, "T-001").on_hand == 8
    assert main.run("out = item('T-001').on_hand") == 8
    assert not (pc.data_dir() / "pending.json").exists()


@pytest.mark.parametrize("arrived", [True, False])
def test_unknown_until_the_main_pc_is_back(main, pc, monkeypatch, arrived):
    link = pc.link
    real_get = link.client.get

    def get(path, timeout=75, **query):
        if path == "pc/op" and not back:
            raise NoAnswer(sent=True)
        return real_get(path, timeout, **query)

    back = []
    monkeypatch.setattr(link.client, "get", get)
    lose_answers(link, monkeypatch, after=arrived, times=1)
    doc = pc.ledger.new_doc("PD", lines=[DocLine("T-001", "ฝา", 4)])
    with pytest.raises(NotSaved, match="ห้ามทำซ้ำ"):
        pc.save_library()
    assert not link.online and link.why_not == pc_link.T_UNKNOWN
    kept = json.loads((pc.data_dir() / "pending.json").read_text(encoding="utf-8"))
    assert kept["body"]["op"] and kept["path"] == "commit"
    with pytest.raises(NotSaved):  # nothing else until it is known
        pc.save_library() if pc.shelf.diff() else link.commit([], [])
    back.append(1)
    link._settle_at = 0.0
    until(lambda: link.pending is None)
    until(lambda: link.online)
    assert main.run("out = len(state.ledger.docs)") == 1 and len(pc.ledger.docs) == 1
    assert pc.ledger.docs[0].status == ST_DRAFT and pc.ledger.docs[0].doc_no == doc.doc_no
    assert not (pc.data_dir() / "pending.json").exists()
    assert any("บันทึกที่เครื่องหลักแล้ว" in t for t in link.said)


def test_open_question_after_a_power_cut(main, pcs, tmp_path):
    (tmp_path / "pc").mkdir()
    pc = pcs(main, tmp_path / "pc")
    item(pc, "T-001").location = "B-7"
    body = {"op": "after-power-cut", "base": pc.rev, "strict": [], "changes": pc.shelf.diff(), "log": []}
    pc.link.close()
    file = pc.data_dir() / "pending.json"
    file.write_text(json.dumps({"path": "commit", "body": body, "at": time.time()}), encoding="utf-8")
    again = pcs.again(AppState(data_dir=tmp_path / "pc"), start=False)
    assert again.link.pending and not again.link.online
    again.link.start()
    until(lambda: again.link.online)
    assert main.run("out = item('T-001').location") == "B-7" and item(again, "T-001").location == "B-7"


def test_an_old_open_question_is_not_sent_again(main, pcs, tmp_path):
    (tmp_path / "pc").mkdir()
    pc = pcs(main, tmp_path / "pc")
    item(pc, "T-001").location = "B-7"
    body = {"op": "long-ago-1", "base": pc.rev, "strict": [], "changes": pc.shelf.diff(), "log": []}
    pc.link.close()
    file = pc.data_dir() / "pending.json"
    file.write_text(json.dumps({"path": "commit", "body": body, "at": time.time() - pc_link.TOO_OLD - 60}), encoding="utf-8")
    again = pcs.again(AppState(data_dir=tmp_path / "pc"))
    assert main.run("out = item('T-001').location") == "" and not file.exists()
    assert any("ยังไม่ได้บันทึก" in t for t in again.link.said)


def test_a_main_pc_that_cannot_save(main, pc, monkeypatch):
    tries = []

    def post(path, body, timeout=75):
        tries.append(body["op"])
        raise Refused(500, {"error": "x"})

    monkeypatch.setattr(pc.link.client, "post", post)
    item(pc, "T-001").location = "B-7"
    with pytest.raises(NotSaved, match="ยังไม่ได้บันทึก"):
        pc.save_library()
    assert len(tries) == 2 and len(set(tries)) == 1
    assert pc.link.pending is None and item(pc, "T-001").location == ""


# ---- people --------------------------------------------------------------------------------------------------------------
def with_users(main) -> None:
    main.run("""
state.users.add("หัวหน้า", ["admin"], "482913")[0].id = "boss"
state.users.add("คลัง", ["store"], "739154")[0].id = "store1"
state.users.save()
""")


def test_people_sign_in_at_the_main_pc(main, pcs, tmp_path):
    with_users(main)
    (tmp_path / "pc").mkdir()
    pc = pcs(main, tmp_path / "pc", role="admin")
    assert pc.signin_on and pc.actor == access.VIEWER and not pc.can(Perm.PLAN)
    assert {u.id for u in pc.users.users} == {"boss", "store1"}
    everything = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (tmp_path / "pc").rglob("*.json"))
    keys = {k.lower() for k in re.findall(r'"(\w+)"\s*:', everything)}  # not the text: a certificate may contain "pin"
    assert "users" in keys and not [k for k in keys if "salt" in k or ("pin" in k and "pinned" not in k)]
    with pytest.raises(UserError):
        pc.users.check("boss", "111111")
    user = pc.users.check("boss", "482913")
    pc.set_actor(pc.users.actor(user))
    assert pc.can(Perm.PLAN)
    for never in (Perm.USERS, Perm.RESTORE, Perm.DEVICE_ADMIN, Perm.ONLINE, Perm.EXPRESS_CONFIG):
        assert not pc.can(never)
    with pytest.raises(UserError):
        pc.users.set_pin("boss", "482913")
    left = []
    pc.link.signed_out.connect(lambda: left.append(1))
    main.run("service.end_session(service.pcs()[0])")
    item(pc, "T-001").location = "B-1"
    with pytest.raises(NotSaved, match="เข้าสู่ระบบ"):
        pc.save_library()
    until(lambda: bool(left))
    assert pc.actor.id == "viewer" and item(pc, "T-001").location == ""


def test_a_pin_from_the_administrator_is_changed_first(main, pcs, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from partlist_studio.ui.login_dialog import LoginDialog

    with_users(main)
    main.run("state.users.set_pin('store1', '555111', must_change=True)")
    (tmp_path / "pc").mkdir()
    pc = pcs(main, tmp_path / "pc", role="admin")
    user = pc.users.check("store1", "555111")
    assert user.must_change and pc.users.actor(user) == access.VIEWER and not pc.link.client.session
    assert main.run("out = service.data.sessions") == []
    typed = iter([("739155", True), ("739155", True)])
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_a, **_k: next(typed)))
    dlg = LoginDialog(pc)
    dlg.names.setCurrentRow(1)
    dlg.pin.setText("555111")
    dlg.sign_in()
    assert dlg.result() == QDialog.Accepted and pc.actor.name == "คลัง" and pc.can(Perm.DOC_POST) and pc.link.client.session
    assert main.run("out = state.users.check('store1', '739155').must_change") is False
    with pytest.raises(UserError):
        pc.users.set_pin("store1", "111222")  # only that once, and only the own one
    dlg.deleteLater()


def test_who_leaves_is_taken_off_the_list(main, pc):
    assert main.run("out = [d.name for d in service.pcs()]") == ["PC-2"]
    join_dialog.leave_now(pc)
    assert pc.role == "alone" and main.run("out = [d.name for d in service.pcs()]") == []
    assert "pc.left" in main.run("out = [r['action'] for r in state.audit.records()]")


def test_a_removed_pc_only_looks(main, pc):
    main.run("service.remove_device(service.pcs()[0].id)")
    until(lambda: pc.link.mode == pc_link.REMOVED)
    assert "เชื่อมใหม่" in pc.link.why_not
    with pytest.raises(NotSaved):
        pc.link.do("number", book="ledger", type="PD")


# ---- files, the copy, phones --------------------------------------------------------------------------------------------
def test_pictures_and_the_copy(main, pc):
    from partlist_studio.core.company_files import ModelRow, ModelBOM

    name = pc.image_dir() / "part.jpg"
    name.write_bytes(JPG)
    pc.models.append(ModelBOM("M-1", rows=[ModelRow(image=str(name))]))
    pc.save_library()
    assert (main.folder / "images" / "part.jpg").read_bytes() == JPG
    assert main.run("out = state.models[0].rows[0].image") == str(main.folder / "images" / "part.jpg")
    main.run(f"""
from partlist_studio.core.company_files import ModelRow, ModelBOM
p = state.image_dir() / 'main.jpg'; p.write_bytes({JPG!r} + b'2')
state.models.append(ModelBOM('M-2', rows=[ModelRow(image=str(p))])); state.save_library()
""")
    until(lambda: (pc.image_dir() / "main.jpg").is_file())
    assert (pc.image_dir() / "main.jpg").read_bytes() == JPG + b"2"
    pc.link.copy_ms = 10
    item(pc, "T-001").location = "B-5"
    pc.save_library()
    pc.link.close()  # what was not written yet is written
    copy = json.loads((pc.data_dir() / "library.json").read_text(encoding="utf-8"))
    assert copy["stock_sources"][SRC]["items"][0]["location"] == "B-5" and len(copy["models"]) == 2


def test_the_phones_data_on_a_joined_pc(main, pc):
    service = pc.phones
    service.set_per_day(7)
    assert main.run("out = service.counts.per_day") == 7 and service.counts.per_day == 7
    answer = service.set_location(None, "A-01", ["T-001"], new_ok=True)
    assert answer["items"][0]["code"] == "T-001"
    for refused in (service.new_pair_code, lambda: service.remove_device("x")):
        with pytest.raises(MobileError):
            refused()


# ---- when changes are shown ------------------------------------------------------------------------------------------------
def test_changes_wait_for_the_person_who_types(app, tmp_path):
    s = AppState(data_dir=tmp_path)
    busy = [True]
    s.editing = lambda: busy[0]
    shown = []
    s.stock_changed.connect(lambda: shown.append(1))
    refresher = pc_link.Refresher(s)
    refresher.emit({"stock"})
    until(lambda: refresher._timer.isActive())
    assert shown == []
    busy[0] = False
    until(lambda: shown == [1])


def test_what_counts_as_typing(app, monkeypatch):
    keying = [False]
    typing = pc_link.Typing(lambda: keying[0])
    box, cells = QLineEdit(), QTableWidget(1, 1)
    focus = [box]
    monkeypatch.setattr(QApplication, "focusWidget", staticmethod(lambda: focus[0]))
    assert not typing()
    box.setText("x")
    box.setModified(True)
    assert typing()
    typing.IDLE_S = 0.0  # left alone for a while
    assert not typing()
    focus[0] = cells
    cells.show()
    assert not typing()
    from PySide6.QtWidgets import QTableWidgetItem

    cells.setItem(0, 0, QTableWidgetItem("a"))
    cells.editItem(cells.item(0, 0))
    assert typing()
    cells.close()
    focus[0] = None
    keying[0] = True
    assert typing()


# ---- the window ----------------------------------------------------------------------------------------------------------
@pytest.fixture()
def window(app, tmp_path):
    made = []

    def make(folder) -> MainWindow:
        w = MainWindow(AppState(data_dir=folder))
        w.show()
        made.append(w)
        return w

    yield make
    for w in made:
        w.state.dirty = False
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_not_saved_is_always_said(app, window, tmp_path, capsys):
    w = window(tmp_path / "pc")
    sys.excepthook(NotSaved, NotSaved("ยังไม่ได้บันทึก เพราะทดสอบ"), None)
    until(lambda: w.findChildren(QMessageBox, "Unsaved"))
    box = w.findChildren(QMessageBox, "Unsaved")[0]
    assert "เพราะทดสอบ" in box.text()
    box.close()
    sys.excepthook(ValueError, ValueError("other"), None)
    assert "other" in capsys.readouterr().err


def test_nothing_is_chosen_until_somebody_does(window, tmp_path):
    folder = tmp_path / "pc"
    w = window(folder)
    card = w.sharing
    assert card.chosen == "" and not any(b.isChecked() for b in card.choices.values())
    assert not (folder / "sharing.json").exists() and w.link_label.isHidden() and w.link_bar.isHidden()
    card.choose("alone")
    assert card.choices["alone"].isChecked() and w.state.role == "alone" and card.not_yet.isHidden()


def test_this_pc_becomes_the_main_one(window, tmp_path, monkeypatch):
    monkeypatch.setattr("partlist_studio.ui.mobile_hub.MobileHub._ports", lambda _self: (0, 0))
    w = window(tmp_path / "pc")
    w.sharing.choose("main")
    until(lambda: w.mobile_hub.running)
    assert w.state.role == "main" and w.sharing.main_part.isVisibleTo(w.sharing)
    w.sharing.role.setCurrentIndex(w.sharing.role.findData("store"))
    w.sharing.add_pc()
    code = w.mobile_hub.service.pc_code()
    assert code[:4] in w.sharing.code.text() and w.mobile_hub.service.pc_invite["role"] == "store"
    device, _token = w.mobile_hub.service.pair_pc(code, "PC-2")
    w.sharing.refresh()
    assert w.sharing.pcs.rowCount() == 1 and w.sharing.code.isHidden()
    w.sharing.pcs.selectRow(0)
    w.sharing.role.setCurrentIndex(w.sharing.role.findData("planner"))
    w.sharing.change_role()
    assert device.pc_role == "planner"
    w.sharing.stop_pc()
    assert device.revoked and w.sharing.stop_btn.text() == "ให้ใช้ต่อ"
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.Yes))
    w.sharing.remove_pc()
    assert w.mobile_hub.service.pcs() == []
    w.sharing.choose("alone")
    assert w.state.role == "alone"


def dialog_joins(main, monkeypatch, tick=(), code=None):
    """Fill in the dialog as a person does."""
    seen = {}

    def run(dlg: JoinDialog):
        dlg.show()
        dlg.address.setText(f"127.0.0.1:{main.port}")
        dlg.code.setText(code or main.code())
        dlg.name.setText("PC-2")
        dlg._go()
        until(lambda: dlg.pages.currentIndex() == 1 or (not dlg._busy and dlg.message.text()))
        seen["message"], seen["more"] = dlg.message.text(), dlg.more_here.text() if dlg.more_here.isVisible() else ""
        seen["boxes"] = {k: b.text() for k, b in dlg.boxes.items() if b.isVisible()}
        seen["default"] = dlg.cancel.isDefault()
        if dlg.pages.currentIndex() == 0:
            dlg.reject()
            return QDialog.Rejected
        for k in tick:
            dlg.boxes[k].setChecked(True)
        dlg._go()
        until(lambda: not dlg.isVisible())
        return QDialog.Accepted if dlg.result() == QDialog.Accepted else QDialog.Rejected

    monkeypatch.setattr(JoinDialog, "exec", run)
    return seen


def test_joining_and_leaving_in_the_window(main, window, tmp_path, monkeypatch):
    folder = tmp_path / "pc"
    old_data(folder)
    w = window(folder)
    w.go("settings")
    main.run("state.jobs.append(Job('SO-2')); state.save_library()")
    seen = dialog_joins(main, monkeypatch, tick=["places"])
    w.sharing.choose("joined")
    assert "2 / 0" in seen["more"] and seen["default"]  # this PC has more documents: better the other way round
    assert set(seen["boxes"]) == {"places"}
    until(lambda: w.link is not None and w.link.online)
    assert w.state.role == "joined" and w.current_page() == "settings"
    assert [j.job_no for j in w.state.jobs] == ["SO-1", "SO-2"]
    assert w.link_label.text().startswith("● เชื่อมกับ") and w.link_bar.isHidden()
    until(lambda: main.run("out = dict(state.catalog.locations)") == {"T-001": "A-1", "T-002": "A-2"})
    main.run("item('T-002').location = 'C-3'; state.save_library()")
    until(lambda: item(w.state, "T-002").location == "C-3")
    assert isinstance(w.mobile_hub.service, pc_link.RemoteService) and not w.mobile_hub.running
    kept = list((folder / "backups").glob("before-join-*/library.json"))
    assert len(kept) == 1 and joining.file_sha1(kept[0]) == hashes(folder)["library.json"]
    # the main PC goes away: a line over the page says it
    main.off()
    until(lambda: not w.link.online)
    until(lambda: w.link_bar.isVisible())
    assert "ดูได้อย่างเดียว" in w.link_bar.text() and w.sharing.over_btn.isVisibleTo(w.sharing)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.Yes))
    w.sharing.choose("alone")
    assert w.state.role == "alone" and w.link is None
    assert [i.code for i in w.state.stock.items] == ["OLD-1"] and w.state.can(Perm.PLAN)
    assert not (folder / "link.json").exists()


def test_the_list_of_the_main_pc_follows_joining_again_leaving_and_giving_up(main, window, tmp_path, monkeypatch):
    """Joined again, left, or stopped after the code was used: no old name stays on the list of the main PC."""
    ids = "out = [d.id for d in service.pcs()]"
    w = window(tmp_path / "pc")
    dialog_joins(main, monkeypatch)
    w.sharing.choose("joined")
    until(lambda: w.link is not None and w.link.online)
    first = main.run(ids)
    # the QR for phones is that of the main PC, with its own port of the setup page
    port = main.run("out = server.http_port")
    assert w.mobile_hub.main_setup_url() == f"http://127.0.0.1:{port}/" and port
    page = w.pages["mobile"]
    assert not page.port.isEnabled() and not page.http_port.isEnabled() and not page.toggle_btn.isEnabled()
    w.join_main()
    until(lambda: w.link is not None and w.link.online)
    second = main.run(ids)
    assert len(first) == len(second) == 1 and first != second
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.Yes))
    w.sharing.leave()
    assert w.state.role == "alone" and main.run(ids) == []

    def give_up(dlg: JoinDialog):
        dlg.show()
        dlg.address.setText(f"127.0.0.1:{main.port}")
        dlg.code.setText(main.code())
        dlg._go()
        until(lambda: dlg.pages.currentIndex() == 1 and not dlg._busy)
        assert len(main.run(ids)) == 1
        dlg.reject()
        return QDialog.Rejected

    monkeypatch.setattr(JoinDialog, "exec", give_up)
    w.join_main()
    assert w.state.role == "alone" and main.run(ids) == [] and not (tmp_path / "pc" / "link.json").exists()


def test_a_wrong_code_changes_nothing(main, window, tmp_path, monkeypatch):
    folder = tmp_path / "pc"
    old_data(folder)
    w = window(folder)
    main.code()
    state = w.state
    seen = dialog_joins(main, monkeypatch, code="WRNGCDE2")
    w.sharing.choose("joined")
    assert "รหัส" in seen["message"] and w.state is state and state.role == "alone"
    assert not (folder / "link.json").exists() and not (folder / "sharing.json").exists()
    assert not any(b.isChecked() for b in w.sharing.choices.values())


def test_a_joined_pc_takes_over(main, window, tmp_path, monkeypatch):
    monkeypatch.setattr("partlist_studio.ui.mobile_hub.MobileHub._ports", lambda _self: (0, 0))
    folder = tmp_path / "pc"
    w = window(folder)
    dialog_joins(main, monkeypatch)
    w.sharing.choose("joined")
    until(lambda: w.link is not None and w.link.online)
    said = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **_k: said.append(a[2])))
    w.sharing.take_over()  # not while the main PC answers
    assert said and w.state.role == "joined"
    lib = w.state.lib_id
    main.off()
    until(lambda: not w.link.online)

    def agree(box):
        assert not box.button(QMessageBox.Yes).isEnabled()
        box.checkBox().setChecked(True)
        assert box.button(QMessageBox.Yes).isEnabled()
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "exec", agree)
    w.sharing.take_over()
    assert w.state.role == "main" and w.state.lib_id != lib and w.link is None
    assert [i.code for i in w.state.stock.items] == ["T-001", "T-002"]
    item(w.state, "T-001").location = "N-1"
    w.state.save_library()
    assert json.loads((folder / "library.json").read_text(encoding="utf-8"))["stock_sources"][SRC]["items"][0]["location"] == "N-1"


def test_joining_that_fails_leaves_everything(main, app, tmp_path, monkeypatch):
    before = old_data(tmp_path / "pc")
    state = AppState(data_dir=tmp_path / "pc")
    info, _hello = pc_client.pair("127.0.0.1", main.port, main.code(), "PC-2")

    def broken(*_a):
        raise OSError("disk")

    monkeypatch.setattr(state, "take_snapshot", broken)
    with pytest.raises(OSError):
        join_dialog.join_now(state, info, "a:0", {})
    assert state.role == "alone" and [i.code for i in state.stock.items] == ["OLD-1"]
    assert not (tmp_path / "pc" / "link.json").exists()
    assert hashes(tmp_path / "pc")["library.json"] == before["library.json"]


def test_signing_in_in_the_window(main, window, tmp_path, monkeypatch):
    from partlist_studio.ui import login_dialog

    with_users(main)
    w = window(tmp_path / "pc")
    dialog_joins(main, monkeypatch)
    asked = []

    def sign_in(dlg):
        asked.append([dlg.names.item(i).text() for i in range(dlg.names.count())])
        dlg.names.setCurrentRow(1)
        dlg.pin.setText("739154")
        dlg.sign_in()
        return dlg.result()

    monkeypatch.setattr(login_dialog.LoginDialog, "exec", sign_in)
    w.sharing.choose("joined")
    until(lambda: bool(asked))
    until(lambda: w.state.actor.id == "store1")
    assert len(asked) == 1 and w.state.can(Perm.VIEW) and not w.state.can(Perm.SETTINGS_ADMIN)
    assert w.state.link.client.session
    errors = []
    monkeypatch.setattr(w.actions, "error", lambda _t, text: errors.append(text))
    w.open_users()
    assert errors and "เครื่องหลัก" in errors[0]


# ---- the person, the open request, and a main PC that changed -------------------------------------------------------------------
def test_signed_in_while_the_question_for_news_was_waiting(main, pcs, tmp_path):
    """The question that waits at the main PC was asked when nobody was signed in: its answer ends no newer sign-in."""
    with_users(main)
    main.run("from partlist_studio.core import pc_api; pc_api.WAIT_S = 1.5")
    pc = pcs(main, tmp_path / "pc")
    out = []
    pc.link.signed_out.connect(lambda: out.append(1))
    answers = []
    real = pc.link._on_heard
    pc.link._heard.connect(lambda kind, _d: answers.append(kind))
    assert real
    time.sleep(0.3)  # the feed waits now
    user = pc.users.check("boss", "482913")
    pc.set_actor(pc.users.actor(user))
    n = answers.count("news")
    until(lambda: answers.count("news") >= n + 3)
    assert not out and pc.actor.name == "หัวหน้า" and pc.link.client.session
    # an answer about the sign-in of now counts: switched off at the main PC
    main.run("service.end_session(service.pcs()[0])")
    until(lambda: out)
    assert pc.actor == access.VIEWER


def _open_question(main, pc, monkeypatch, arrived: bool, work) -> None:
    """work(pc) is sent; its answer is lost and the main PC is out of reach."""
    link, real = pc.link, pc.link.client.post

    def post(path, body, timeout=75):
        if path in ("pc/do", "pc/commit") and body.get("name") != "number":
            if arrived:
                real(path, body, timeout)
            raise NoAnswer(sent=True)
        return real(path, body, timeout)

    def get(path, timeout=75, **query):
        raise NoAnswer(sent=True)

    with monkeypatch.context() as m:
        m.setattr(link.client, "post", post)
        m.setattr(link.client, "get", get)
        with pytest.raises(NotSaved, match="ห้ามทำซ้ำ"):
            work(pc)
        link._stop.set()  # nobody settles it before this PC is joined again
    link._stop.clear()


@pytest.mark.parametrize("arrived", [True, False])
@pytest.mark.parametrize("name", ["joined again", "left and joined"])
def test_an_open_request_is_never_sent_twice_by_a_pc_joined_again(main, pcs, tmp_path, monkeypatch, arrived, name):
    folder = tmp_path / "pc"
    pc = pcs(main, folder)
    main.run("d = state.ledger.new_doc('OU', [DocLine('T-001', 'ฝา', 4)]); state.save_library()")
    until(lambda: pc.ledger.docs)

    def work(s):
        s.post_job_doc(s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 4)]))  # a new one, with the command

    _open_question(main, pc, monkeypatch, arrived, work)
    text = pc.link.open_request()
    assert "T-001 × 4" in text and "บันทึกเอกสาร" in text
    if name == "joined again":
        info, _hello = pc_client.pair("127.0.0.1", main.port, main.code(), "PC-2")
        client = PcClient(info)
        snapshot = client.get("pc/snapshot")
        client.drop()
        join_dialog.join_now(pc, info, snapshot["rev"], snapshot["records"])
    else:
        join_dialog.leave_now(pc)
        assert "T-001 × 4" in pc.open_request
        assert list((folder / "shared").glob("*/pending-*.json"))
        info, _hello = pc_client.pair("127.0.0.1", main.port, main.code(), "PC-2")
        info.save(folder)
        pc = AppState(data_dir=folder)
        pc.join(info.lib_id)
    again = pcs.again(AppState(data_dir=folder))
    until(lambda: again.link.online)
    posted = "out = [d.doc_no for d in state.ledger.docs if d.status == 'บันทึกแล้ว']"
    until(lambda: again.link.pending is None)
    assert len(main.run(posted)) == int(arrived)
    assert main.run("out = item('T-001').on_hand") == (6 if arrived else 10) == item(again, "T-001").on_hand
    if name == "joined again":
        said = "\n".join(again.link.said)
        assert ("บันทึกที่เครื่องหลักแล้ว" in said) == arrived and ("T-001 × 4" in said) == (not arrived)
    assert not list((folder / "shared").glob("*/pending.json"))


def test_a_main_pc_that_stopped_sharing_is_not_broken(main, window, tmp_path, monkeypatch):
    w = window(tmp_path / "pc")
    dialog_joins(main, monkeypatch)
    w.sharing.choose("joined")
    until(lambda: w.link is not None and w.link.online)
    w.link.waits = (0.1,)
    main.run("state.stop_sharing()")
    until(lambda: w.link.mode == pc_link.NOT_MAIN)
    until(lambda: w.link_bar.isVisible())
    assert "ปิดการใช้ร่วมกัน" in w.link_bar.text() and w.sharing.over_btn.isHidden()
    said = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **_k: said.append(a[2])))
    w.sharing.take_over()
    assert said and w.state.role == "joined"
    main.run("state.start_sharing()")
    until(lambda: w.link.online)  # by itself


def test_the_main_pc_on_another_port_and_with_a_new_certificate(main, window, tmp_path, monkeypatch):
    w = window(tmp_path / "pc")
    dialog_joins(main, monkeypatch)
    w.sharing.choose("joined")
    until(lambda: w.link is not None and w.link.online)
    w.link.waits = (0.1,)
    old = main.port
    main.port = main.run("server.stop(); out = serve(0)")
    until(lambda: w.link.mode == pc_link.OFFLINE)
    assert main.port != old and w.sharing.where_btn.isVisibleTo(w.sharing)

    def fill(dlg):
        dlg.show()
        dlg.box.setText(f"127.0.0.1:{old}")
        dlg.check()
        until(lambda: dlg.ok.isEnabled() and dlg.message.text())
        assert dlg.isVisible()  # nobody there: nothing is changed
        dlg.box.setText(f"127.0.0.1:{main.port}")
        dlg.check()
        until(lambda: not dlg.isVisible())
        return dlg.result()

    monkeypatch.setattr(join_dialog.AddressDialog, "exec", fill)
    w.sharing.change_address()
    until(lambda: w.link.online)
    assert LinkInfo.load(tmp_path / "pc").port == main.port and len(main.run("out = [d.id for d in service.pcs()]")) == 1
    # the main PC gets new certificates
    main.run(f"""
import shutil
server.stop()
certs_ = {str(tmp_path / 'new-certs')!r}
serve({main.port})""")
    w.link.client.drop()
    until(lambda: w.link.mode == pc_link.CERTIFICATE)
    until(lambda: w.link_bar.isVisible())
    assert "ใบรับรอง" in w.link_bar.text() and "รหัสใหม่" in w.link_bar.text()
    assert w.sharing.over_btn.isHidden()  # it is there: a second main PC would be made
    w.join_main()  # with a new code; the old name goes from the list
    until(lambda: w.link is not None and w.link.online)
    assert len(main.run("out = [d.id for d in service.pcs()]")) == 1


def test_only_the_same_main_pc_can_be_another_address(main, app, tmp_path, cert_dir):
    info, _hello = pc_client.pair("127.0.0.1", main.port, main.code(), "PC-2")
    assert pc_client.ask_there(info, "127.0.0.1", main.port)["lib_id"] == info.lib_id
    other = Main(tmp_path / "other", tmp_path / "other-certs")  # another main PC
    try:
        with pytest.raises(LinkError, match="ใบรับรอง"):
            pc_client.ask_there(info, "127.0.0.1", other.port)
    finally:
        other.off()
    same_ca = Main(tmp_path / "third", cert_dir)
    try:
        with pytest.raises(LinkError):
            pc_client.ask_there(info, "127.0.0.1", same_ca.port)
    finally:
        same_ca.off()
    assert info.port == main.port


def test_the_search_goes_on_at_the_next_ports(monkeypatch):
    asked = []

    class Sock:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

    def connect(at, _timeout):
        asked.append(at)
        if at != ("10.0.0.7", 8446) and at != ("10.0.0.9", 8443):
            raise OSError
        return Sock()

    monkeypatch.setattr(pc_client.socket, "create_connection", connect)
    monkeypatch.setattr(pc_client, "ping", lambda a, p, _t: pc_client.Found(a, p, main=p == 8446))
    found = pc_client.look_around(["10.0.0.5"], more=pc_client.MORE_PORTS)
    assert [(f.address, f.port, f.main) for f in found] == [("10.0.0.7", 8446, True), ("10.0.0.9", 8443, False)]
    asked.clear()
    monkeypatch.setattr(pc_client, "ping", lambda a, p, _t: pc_client.Found(a, p, main=True))
    assert len(pc_client.look_around(["10.0.0.5"], more=pc_client.MORE_PORTS)) == 1
    assert {p for _a, p in asked} == {8443}  # found at the usual port: nobody else is asked


@pytest.mark.parametrize("why", ["version", "no answer", "given up", "given up at the end"])
def test_no_name_stays_when_joining_does_not_work(main, app, tmp_path, monkeypatch, why):
    ids = "out = [d.id for d in service.pcs()]"
    dlg = JoinDialog(AppState(data_dir=tmp_path / "pc"))
    dlg.address.setText(f"127.0.0.1:{main.port}")
    code = main.code()
    dlg.code.setText(code)
    real = PcClient.get
    if why == "version":
        monkeypatch.setattr(join_dialog.shelf, "schema_id", lambda: "other")
    else:
        def get(self, path, timeout=75, **query):
            if path == "pc/snapshot":
                if why == "no answer":
                    raise NoAnswer()
                if why == "given up":
                    dlg._closed = True  # the window was closed while it was asked
            return real(self, path, timeout, **query)

        monkeypatch.setattr(PcClient, "get", get)
    dlg.connect_to()
    if why == "given up at the end":  # the answer is there and the window does not know it yet
        end = time.monotonic() + 20
        while dlg._paired is None and time.monotonic() < end:
            time.sleep(0.005)
        time.sleep(0.05)
        dlg.reject()
        assert dlg.pages.currentIndex() == 0
    elif why != "given up":
        until(lambda: not dlg._busy)
        assert dlg.message.text() and dlg.pages.currentIndex() == 0
    if why == "version":
        assert "คนละรุ่น" in dlg.message.text() and main.run("out = service.pc_code()") == code  # the code is still good
    until(lambda: main.run(ids) == [])
    QCoreApplication.processEvents()
    dlg.info = None
    dlg.deleteLater()


def test_taking_over_with_an_open_request_says_so(main, window, tmp_path, monkeypatch):
    monkeypatch.setattr("partlist_studio.ui.mobile_hub.MobileHub._ports", lambda _self: (0, 0))
    folder = tmp_path / "pc"
    w = window(folder)
    dialog_joins(main, monkeypatch)
    w.sharing.choose("joined")
    until(lambda: w.link is not None and w.link.online)
    w.link.waits = (0.1,)
    _open_question(main, w.state, monkeypatch, False,
                   lambda s: s.post_job_doc(s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 4)], job="SO-1")))
    main.off()
    until(lambda: w.link.mode == pc_link.OFFLINE)
    asked = []

    def agree(box):
        asked.append(box.text())
        box.checkBox().setChecked(True)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "exec", agree)
    w.sharing.take_over()
    assert "T-001 × 4" in asked[0] and "SO-1" in asked[0] and w.state.role == "main"
    boxes = [b for b in w.findChildren(QMessageBox, "Unsaved") if "T-001 × 4" in b.text()]
    assert len(boxes) == 1 and "ทำใหม่" in boxes[0].text()
    boxes[0].close()
    assert not list((folder / "shared").glob("*/pending.json")) and list((folder / "shared").glob("*/pending-*.json"))


def test_the_menu_commands_of_the_palette_are_alive(window, tmp_path):
    """In PySide6 6.7 (the macOS builds) an action dies with the menu it was read from."""
    w = window(tmp_path / "pc")
    commands = w.commands()
    menu = [c for c in commands if c.where.startswith("เมนู")]
    assert len(menu) > 40 and all(c.run.__defaults__[0].text() for c in menu)
    next(c for c in menu if c.title == "ตารางเทียบรหัส").run()
    assert w.current_page() == "express" and w.pages["express"].tabs.currentIndex() == 1
    assert all(c.run.__defaults__[3].text() for c in commands if len(c.run.__defaults__ or ()) == 5)  # of the buttons with a menu


def test_taking_over_names_the_old_users_of_this_pc(main, window, tmp_path, monkeypatch):
    """The users this PC had before it was joined count again: said before, not found out when nobody can save. The page of the
    phones and the guide say on a joined PC what is true there."""
    monkeypatch.setattr("partlist_studio.ui.mobile_hub.MobileHub._ports", lambda _self: (0, 0))
    w = window(tmp_path / "pc")
    here = w.pages["mobile"].steps.text()
    assert "สแกน QR" in here and "คอมเครื่องนี้" in here
    dialog_joins(main, monkeypatch)
    w.sharing.choose("joined")
    until(lambda: w.link is not None and w.link.online)
    w.go("mobile")
    text = w.pages["mobile"].steps.text()
    assert "อยู่ในคอมเครื่องนี้" not in text and "ไฟร์วอลล์" not in text and "เครื่องหลัก" in text and "ติดตั้งแล้ว" in text

    w.show()
    w.assistant.guide.start(assistant.topic("main_pc_off"))
    assert not w.assistant.guide.ring.isVisible() and "ยังไม่ขึ้น" in w.assistant.guide.note.text()  # only while it is away
    w.assistant.guide.stop()

    main.off()
    until(lambda: not w.link.online)
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box.text()) or QMessageBox.No)
    w.sharing.take_over()
    assert "ต้องตั้งใหม่" in asked[-1]
    users = UserStore.load(w.state.base_dir() / "users.json")
    users.add("หัวหน้าเก่า", ["admin"], "4826")
    w.sharing.take_over()
    assert "ชื่อและ PIN เดิมของเครื่องนี้ (หัวหน้าเก่า)" in asked[-1] and "ต้องตั้งใหม่" not in asked[-1]
    (w.state.base_dir() / "users.json").write_text("{", encoding="utf-8")
    w.sharing.take_over()
    assert "อ่านไม่ได้" in asked[-1] and w.state.role == "joined"


def test_the_page_of_the_phones_names_the_pcs_it_cuts_off(app, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from partlist_studio.ui.pages import mobile as mobile_page

    asked = []
    monkeypatch.setattr(mobile_page.QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    pcs_ = [SimpleNamespace(name="คลัง-PC", revoked=False), SimpleNamespace(name="เก่า", revoked=True)]
    spin = lambda v: SimpleNamespace(value=lambda: v)  # noqa: E731
    page = SimpleNamespace(
        _allowed=lambda _p: True, state=SimpleNamespace(role="main"), port=spin(9443), http_port=spin(8080),
        hub=SimpleNamespace(service=SimpleNamespace(pcs=lambda: pcs_, data=SimpleNamespace(devices=pcs_)), option=lambda _k: 8443))
    page._pcs_after = lambda what: mobile_page.MobilePage._pcs_after(page, what)
    mobile_page.MobilePage.renew_cert(page)
    mobile_page.MobilePage.apply_ports(page)
    assert len(asked) == 2 and all("คลัง-PC" in t and "เก่า" not in t for t in asked)
    assert "รหัสใหม่" in asked[0] and "เปลี่ยนที่อยู่" in asked[1] and ":9443" in asked[1]
