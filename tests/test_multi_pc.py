"""Several PCs with one set of data, as in the factory: a main PC and the joined ones really run, and everything between them
goes over real HTTPS. In these tests the PCs are programs of their own (`main`, `far`), or - where a page or a window must be
seen - the main PC lives on its own thread of this program (`here`), because a joined PC waits for its answers.

1 the same item at once - 2 four programs - 3 one draft twice - 4 one box twice - 5 balances that moved - 6 the answer or the
power is cut - 7 the main PC is busy - 8 the main PC comes back with other data - 9 news while somebody types - 10 what is
refused - 11 every button of every page - 12 joining - 13 ports. All rows are made up."""

import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import every_button
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QThread  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from test_one_program import block, hub, program, range_of_ports  # noqa: E402, F401
from test_pc_link import SRC, Main, cert_dir, hashes, item, old_data, pcs, until, with_users  # noqa: E402, F401

from partlist_studio.core import certs, joining, pc_client, shelf  # noqa: E402
from partlist_studio.core.express_moves import ItemMoves, MoveData  # noqa: E402
from partlist_studio.core.express_po import ExpressLine, ExpressPO, PoData  # noqa: E402
from partlist_studio.core.joining import LinkInfo  # noqa: E402
from partlist_studio.core.mobile import MobileService  # noqa: E402
from partlist_studio.core.mobile_server import MobileServer  # noqa: E402
from partlist_studio.core.movements import ST_CANCELLED, ST_DRAFT, ST_POSTED, DocLine  # noqa: E402
from partlist_studio.core.pc_client import NoAnswer, PcClient, Refused, WrongProof  # noqa: E402
from partlist_studio.core.production import Job, JobPart  # noqa: E402
from partlist_studio.core.shelf import NotSaved, key_of  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402
from partlist_studio.ui import one_program, pc_link  # noqa: E402
from partlist_studio.ui import state as state_mod  # noqa: E402
from partlist_studio.ui.item_dialogs import OUT, MoveDialog  # noqa: E402
from partlist_studio.ui.main_window import MainWindow  # noqa: E402
from partlist_studio.ui.mobile_hub import MainThreadExecutor  # noqa: E402
from partlist_studio.ui.pages.movements import MovementsPage  # noqa: E402
from partlist_studio.ui.pages.stock import StockPage  # noqa: E402
from partlist_studio.ui.state import AppState  # noqa: E402

# A joined PC as a program of its own: a line on stdin is a piece of Python, as for the main PC of test_pc_link.
FAR = r'''
import json, os, sys, threading, time, traceback
from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication
app = QApplication([])
app.setOrganizationName("RRS-tests"); app.setApplicationName(sys.argv[3])
from pathlib import Path
from partlist_studio.core import pc_client
from partlist_studio.core.joining import LinkInfo
from partlist_studio.core.movements import DocLine
from partlist_studio.core.shelf import NotSaved
from partlist_studio.ui import pc_link
from partlist_studio.ui.state import AppState
folder, port, name, code = sys.argv[1:5]
Path(folder).mkdir(parents=True, exist_ok=True)
if code:
    info, _hello = pc_client.pair("127.0.0.1", int(port), code, name)
    info.save(Path(folder))
    AppState(data_dir=folder).join(info.lib_id)
state = AppState(data_dir=folder)
link = pc_link.open_link(state)
state.phones = service = pc_link.RemoteService(state, state.data_dir() / "mobile")
link.waits, link.said = (0.1, 0.2), []
link.news.connect(link.said.append)
link.start()
def item(code): return next(i for i in state.stock.items if i.code == code)
def tried(fn):
    """What became of it: [kind of the error or "", what it gave or its text]."""
    try:
        return ["", fn()]
    except NotSaved as e:
        return [type(e).__name__, str(e)]
def at(moment):
    while time.time() < moment: pass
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
def ready():
    if link.mode != pc_link.ONLINE: return QTimer.singleShot(20, ready)
    sys.stdout.write("=>" + json.dumps({"out": 0}) + "\n"); sys.stdout.flush()
ready()
app.exec()
link.close()
'''


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _own_settings(app, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))  # of the other programs
    app.setOrganizationName("RRS-tests")
    app.setApplicationName("MultiPcTests")
    state_mod.Settings().q.clear()
    yield
    state_mod.Settings().q.clear()


class Far(Main):
    """A joined PC in its own process."""

    def __init__(self, main, folder: Path, name: str, role: str = "admin", port: int = 0):
        self.main, self.folder, self.name = main, folder, name
        self.port, self._code = port or main.port, main.code(role)
        self.open()

    def open(self) -> None:
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
               "PYTHONPATH": str(Path(joining.__file__).parents[2])}
        code, self._code = self._code, ""  # only the first time
        self.start([sys.executable, "-c", FAR, str(self.folder), str(self.port), self.name, code], env)
        self._answer()

    def start(self, args, env) -> None:
        import queue

        self.p = subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        self.answers = queue.Queue()
        threading.Thread(target=self._read, args=(self.p, self.answers), daemon=True).start()

    def send(self, code: str) -> None:
        """Without waiting: `answer()` later."""
        self.p.stdin.write(json.dumps(code) + "\n")
        self.p.stdin.flush()

    answer = Main._answer


def told(p: Main, code: str) -> None:
    Far.send(p, code)


@pytest.fixture()
def main(tmp_path, cert_dir):  # noqa: F811
    m = Main(tmp_path / "main", cert_dir)
    yield m
    if m.p.poll() is None:
        m.off()


@pytest.fixture()
def far(main, tmp_path):
    """Makes joined PCs as programs of their own."""
    made = []

    def make(name="PC-A", role="admin", port=0) -> Far:
        made.append(Far(main, tmp_path / name, name, role, port))
        return made[-1]

    yield make
    for f in made:
        if f.p.poll() is None:
            f.off()


TRUTH = "out = [state.rev, dict(state.shelf.truth)]"


def same(main, *others) -> dict:
    """Every PC has exactly the records of the main one (and nothing that is not saved). Gives them."""
    rev, truth = main.run(TRUTH)
    end = time.monotonic() + 20
    for f in others:
        while True:
            theirs = f.run(TRUTH)
            if theirs[0] == rev:
                break
            assert time.monotonic() < end, (f.name, rev, theirs[0])
            time.sleep(0.02)
        assert theirs[1] == truth, f.name
        assert f.run("out = state.shelf.diff()") == []
    return truth


def reopened(main, tmp_path) -> AppState:
    """What is on the disk of the main PC, read by a program that opens it now."""
    folder = tmp_path / f"copy{time.monotonic_ns()}"
    shutil.copytree(main.folder, folder)
    return AppState(data_dir=folder)


class Cable(threading.Thread):
    """The network between two PCs: passes everything on, or loses the answers from now on, or is pulled out."""

    def __init__(self, port: int):
        super().__init__(daemon=True)
        self.to, self.mode, self.lost = port, "good", 0
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        self.open: list[socket.socket] = []
        self.start()

    def run(self) -> None:
        while True:
            try:
                near, _ = self.s.accept()
            except OSError:
                return
            if self.mode == "out":
                near.close()
                continue
            try:
                there = socket.create_connection(("127.0.0.1", self.to), 5)
            except OSError:
                near.close()
                continue
            self.open += [near, there]
            threading.Thread(target=self._pass, args=(near, there, False), daemon=True).start()
            threading.Thread(target=self._pass, args=(there, near, True), daemon=True).start()

    def _pass(self, a, b, answers: bool) -> None:
        try:
            while data := a.recv(65536):
                if answers and self.mode == "no answers":
                    self.lost += 1
                    break
                b.sendall(data)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def pull(self) -> None:
        self.mode = "out"
        for s in self.open:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.open = []

    def close(self) -> None:
        self.pull()
        self.s.close()


@pytest.fixture()
def cable(main):
    c = Cable(main.port)
    yield c
    c.close()


class Here(QThread):
    """The main PC on a thread of this program, with its own event loop - as its window thread is in the factory."""

    def __init__(self, folder: Path, cert_folder: Path, timeout=15.0, more=60.0):
        super().__init__()
        self.folder, self.certs, self.limits = folder, cert_folder, (timeout, more)
        self.up = threading.Event()
        self.start()
        assert self.up.wait(60)

    def run(self) -> None:
        self.state = s = AppState(data_dir=self.folder)
        self.service = MobileService(s, s.data_dir() / "mobile", on_event=lambda *_a: None)
        s.stock_sources[SRC] = StockList(source=SRC, items=[
            StockItem("T-001", "ฝา", on_hand=10, min_qty=2, unit="ชิ้น"), StockItem("T-002", "เสา", on_hand=10, unit="ชิ้น")])
        s.active_sources = [SRC]
        s.jobs = [Job("SO-1", parts=[JobPart("1", "T-001", "ฝา", qty_per_set=1, required=5, route=["ตัด", "พับ"])])]
        s.rebuild_stock()
        s.start_sharing()
        self.worker = MainThreadExecutor()  # what the test asks for
        self.executor = MainThreadExecutor(*self.limits)
        self.server = MobileServer(self.service, self.certs, self.executor, port=0, http_port=0, host="127.0.0.1")
        self.server.start()
        self.port = self.server.port
        self.up.set()
        self.exec()
        self.server.stop()
        for o in (self.worker, self.executor, s):
            o.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def call(self, fn):
        """fn(state) on the thread of the main PC."""
        return self.worker(fn, self.state)

    def soon(self, fn) -> None:
        """The same without waiting for it."""
        threading.Thread(target=self.call, args=(fn,), daemon=True).start()

    def code(self, role: str = "admin") -> str:
        return self.call(lambda _s: self.service.new_pc_invite(role))

    def close(self) -> None:
        self.quit()
        assert self.wait(20_000)


@pytest.fixture()
def here(app, tmp_path, cert_dir):  # noqa: F811
    made = []

    def make(**kw) -> Here:
        made.append(Here(tmp_path / f"here{len(made)}", cert_dir, **kw))
        return made[-1]

    yield make
    for h in made:
        h.close()


def balance(h: Here, code: str) -> float:
    return h.call(lambda s: item(s, code).on_hand)


def news(h: Here, *states) -> None:
    """Wait until these have what the main PC has, and compare everything."""
    rev, truth = h.call(lambda s: s.snapshot())
    for s in states:
        until(lambda: s.rev == rev)  # noqa: B023
        assert s.shelf.truth == truth and not s.shelf.diff()


class Actions:
    """What a page needs of the menus."""

    def __init__(self):
        self.errors, self.went = [], []

    def __getattr__(self, _name):
        return lambda *a, **k: None

    def error(self, title, text):
        self.errors.append((title, text))

    def go(self, page):
        self.went.append(page)


@pytest.fixture()
def pages(app):
    made = []

    def make(cls, *args):
        made.append(cls(*args))
        return made[-1]

    yield make
    app.processEvents()
    for p in made:
        p.close()
        p.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


# ---- 1. the same item at once -------------------------------------------------------------------------------------------
def ask_phone(port: int, cert_folder: Path, token: str, path: str, method="GET", body=None, **head):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.load_verify_locations(cadata=certs.ca_pem(cert_folder).decode())
    conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=30, context=context)
    try:
        conn.request(method, "/api/" + path, json.dumps(body).encode() if body is not None else None,
                     {"Authorization": f"Bearer {token}", **head})
        answer = conn.getresponse()
        return answer.status, json.loads(answer.read() or b"null")
    finally:
        conn.close()


def test_1_two_pcs_issue_the_same_item_at_once(main, far, cert_dir, tmp_path):  # noqa: F811
    a, b = far("PC-A"), far("PC-B")
    rounds = 6
    main.run(f"""
state.stock_sources[src].items += [StockItem(f"B-{{n}}", "ชิ้น", on_hand=10) for n in range({rounds})]
state.rebuild_stock()
out = service.pair(service.new_pair_code(), "มือถือ 1", "store")[1]
""")
    token = main.run('out = service.pair(service.new_pair_code(), "มือถือ 2", "store")[1]')
    for n in range(rounds):
        code = f"B-{n}"
        same(main, a, b)
        start = time.time() + 0.15
        for pc, qty in ((a, 3), (b, 4)):
            pc.send(f"""
at({start})
doc = state.ledger.new_doc("OU", [DocLine("{code}", "ชิ้น", {qty})])
state.save_library()
state.post_job_doc(doc)
out = [doc.doc_no, doc.status]
""")
        (one, st1), (two, st2) = a.answer(), b.answer()
        assert one != two and st1 == st2 == ST_POSTED
        truth = same(main, a, b)
        docs = {json.loads(t)["doc_no"] for k, t in truth.items() if k.startswith("doc\x1f") and code in t}
        assert docs == {one, two}
        show = f"out = [item('{code}').on_hand, sorted(m.qty for m in state.ledger.movements if m.code == '{code}')]"
        assert [p.run(show) for p in (main, a, b)] == [[3, [-4, -3]]] * 3
        status, listed = ask_phone(main.port, cert_dir, token, f"items?q={code}")
        shown = next(i for i in (listed["items"] if isinstance(listed, dict) else listed) if i["code"] == code)
        assert status == 200 and shown["on_hand"] == 3
    disk = reopened(main, tmp_path)
    assert [item(disk, f"B-{n}").on_hand for n in range(rounds)] == [3] * rounds
    assert len({d.doc_no for d in disk.ledger.docs}) == len(disk.ledger.docs) == 2 * rounds
    assert main.run("out = state.audit.verify()") == []


# ---- 2. four programs -----------------------------------------------------------------------------------------------------
WORK = r'''
import random
from PySide6.QtCore import QTimer
from partlist_studio.core.access import AccessDenied
from partlist_studio.core.shelf import AlreadyDone, NotSaved
got = {"posted": [], "cancelled": [], "counted": [], "refused": 0, "already": 0, "left": 0}
def one(rng):
    x, code = rng.random(), rng.choice(["T-001", "T-002", "T-003"])
    if x < 0.55:
        kind = rng.choice(["OU", "RR", "PD", "FR"])
        doc = state.ledger.new_doc(kind, [DocLine(code, "ชิ้น", rng.randint(1, 3))], job="SO-1" if kind == "PD" else "",
                                   remark="จ่ายชิ้นส่วน" if kind == "PD" else "")
        try:
            state.post_job_doc(doc)
        except NotSaved:
            state.ledger.docs = [d for d in state.ledger.docs if d is not doc]
            raise
        got["posted"].append(doc.doc_no)
    elif x < 0.8:
        docs = [d for d in state.ledger.docs[-25:] if d.status != "ร่าง" and d.doc_type != "AJ"]
        if docs:
            doc = rng.choice(docs)
            state.cancel_doc(doc, "ทดสอบ")
            got["cancelled"].append(doc.doc_no)
    else:
        seen = item(code).on_hand
        answer = state.save_counts([(code, seen + rng.choice([-2, -1, 0, 1, 2]), seen)])
        got["counted"].append(answer["doc_no"])
def work(seed, times, start):
    rng = random.Random(seed)
    got["left"] = times
    def step():
        try:
            one(rng)
        except AlreadyDone:
            got["already"] += 1
        except NotSaved:
            got["refused"] += 1
        got["left"] -= 1
        if got["left"]:
            QTimer.singleShot(0, step)
    QTimer.singleShot(max(0, int((start - time.time()) * 1000)), step)
'''


def test_2_four_programs_at_work_at_the_same_time(main, far, tmp_path):
    times = 200
    main.run("""
import time
state.stock_sources[src].items = [StockItem(c, "ชิ้น", on_hand=5000) for c in ("T-001", "T-002", "T-003")]
state.jobs = [Job("SO-1", parts=[JobPart(str(n), c, "ชิ้น", qty_per_set=1, required=100000, route=["ตัด"])
                                 for n, c in enumerate(("T-001", "T-002", "T-003"))])]
state.rebuild_stock()
""")
    programs = [main, far("PC-A"), far("PC-B"), far("PC-C")]
    for p in programs:
        p.run(WORK)
    start = time.time() + 0.5
    for n, p in enumerate(programs):
        told(p, f"work({n + 1}, {times}, {start}); out = 0")
    for p in programs:
        p._answer()
    end = time.monotonic() + 200
    while any(p.run("out = got['left']") for p in programs):
        assert time.monotonic() < end, [p.run("out = got") for p in programs]
        time.sleep(0.1)
    same(main, *programs[1:])
    got = [p.run("out = got") for p in programs]
    for g in got:  # everybody got something done, of every kind
        assert g["posted"] and g["cancelled"] and g["counted"]
        assert len(g["posted"]) + len(g["cancelled"]) + len(g["counted"]) + g["refused"] + g["already"] >= times * 0.9
    posted = [no for g in got for no in g["posted"]]
    cancelled = [no for g in got for no in g["cancelled"]]
    counts = [no for g in got for no in g["counted"] if no]
    assert len(set(posted)) == len(posted) and len(set(cancelled)) == len(cancelled) and len(set(counts)) == len(counts)
    assert main.run("out = state.audit.verify()") == []
    logged = Counter(tuple(x) for x in main.run("out = [[r['action'], r['obj']['id']] for r in state.audit.records()]"))
    assert all(logged["doc.post", no] == 1 for no in posted + counts) and all(logged["doc.cancel", no] == 1 for no in cancelled)
    disk = reopened(main, tmp_path)
    docs = {d.doc_no: d for d in disk.ledger.docs}
    assert len(docs) == len(disk.ledger.docs) and set(docs) == set(posted) | set(counts)  # what was said to be saved is there
    assert {no for no, d in docs.items() if d.status == ST_CANCELLED} == set(cancelled)
    assert len(disk.ledger.movements) == len(posted) + len(counts) + len(cancelled)
    for code in ("T-001", "T-002", "T-003"):
        assert item(disk, code).on_hand == 5000 + sum(m.qty for m in disk.ledger.movements if m.code == code)
        issued = sum(ln.qty for d in docs.values() for ln in d.lines if d.job and d.status == ST_POSTED and ln.code == code)
        assert next(p for p in disk.jobs[0].parts if p.code == code).issued == issued
        for p in programs:
            assert p.run(f"out = item('{code}').on_hand") == item(disk, code).on_hand


# ---- 3. one draft saved from two PCs ---------------------------------------------------------------------------------------
def test_3_one_draft_saved_from_two_pcs_counts_once(main, far):
    a, b = far("PC-A"), far("PC-B")
    results = []
    for _round in range(4):
        no = main.run("""
d = state.ledger.new_doc("PD", [DocLine("T-001", "ฝา", 1)], job="SO-1", remark="จ่ายชิ้นส่วน")
state.save_library(); out = d.doc_no""")
        same(main, a, b)
        start = time.time() + 0.1
        for pc in (a, b):
            pc.send(f"doc = state.ledger.find('{no}'); at({start}); out = tried(lambda: state.post_job_doc(doc))")
        results.append(sorted(x[0] for x in (a.answer(), b.answer())))
        same(main, a, b)
    assert results == [["", "AlreadyDone"]] * 4
    for p in (main, a, b):
        assert p.run("out = [item('T-001').on_hand, state.jobs[0].parts[0].issued, len(state.ledger.movements)]") == [6, 4, 4]
    # cancelled twice the same way
    start = time.time() + 0.1
    for pc in (a, b):
        pc.send(f"doc = state.ledger.docs[0]; at({start}); out = tried(lambda: len(state.cancel_doc(doc, 'ทดสอบ')))")
    assert sorted(x[0] for x in (a.answer(), b.answer())) == ["", "AlreadyDone"]
    same(main, a, b)
    assert main.run("out = [item('T-001').on_hand, state.jobs[0].parts[0].issued]") == [7, 3]


# ---- 4. the same box, different boxes ----------------------------------------------------------------------------------------
def test_4_the_same_box_on_two_pcs(main, far):
    a, b = far("PC-A"), far("PC-B")
    same(main, a, b)
    b.run("item('T-001').location = 'B-1'; item('T-002').min_qty = 7")  # typed, not saved yet
    a.run("item('T-001').location = 'A-1'; item('T-001').remark = 'จาก A'; state.save_library()")
    kind, text = b.run("out = tried(state.save_library)")
    assert kind == "NotSaved" and "A-1" in text
    same(main, a, b)
    show = "out = [item('T-001').location, item('T-001').remark, item('T-002').min_qty]"
    assert [p.run(show) for p in (main, a, b)] == [["A-1", "จาก A", 0]] * 3  # nothing of the second one was kept
    b.run("item('T-001').location = 'B-2'; state.save_library()")  # after looking
    a.run("item('T-001').min_qty = 4")
    b.run("item('T-001').max_qty = 9; state.save_library()")
    a.run("state.save_library()")  # another box of the same row
    same(main, a, b)
    assert main.run("out = [item('T-001').location, item('T-001').min_qty, item('T-001').max_qty]") == ["B-2", 4, 9]


def test_4_the_page_shows_the_value_of_the_other_one(here, pcs, pages, tmp_path, app, monkeypatch):  # noqa: F811
    h = here()
    s = pcs(h, tmp_path / "pc")
    page = pages(StockPage, s, Actions())
    from partlist_studio.core.stock import STOCK_KEYS

    col, row = STOCK_KEYS.index("min_qty"), [i.code for i in s.stock.items].index("T-001")
    other = STOCK_KEYS.index("max_qty")
    h.call(lambda m: (setattr(item(m, "T-001"), "min_qty", 5), m.save_library()))  # not heard here yet
    said = []
    monkeypatch.setattr(sys, "excepthook", lambda _kind, error, _trace: said.append(error))
    page.stock_model.setData(page.stock_model.index(row, col), 6)
    assert isinstance(said[0], NotSaved) and "5" in str(said[0])
    app.processEvents()
    row = [i.code for i in page.stock_model.stock.items].index("T-001")
    assert float(page.stock_model.index(row, col).data()) == 5 == item(s, "T-001").min_qty
    page.stock_model.setData(page.stock_model.index(row, other), 9)
    news(h, s)
    assert h.call(lambda m: (item(m, "T-001").min_qty, item(m, "T-001").max_qty)) == (5, 9)


# ---- 5. balances that moved ----------------------------------------------------------------------------------------------------
def test_5_a_count_or_an_import_never_goes_over_a_balance_that_moved(here, pcs, tmp_path):  # noqa: F811
    h = here()
    s = pcs(h, tmp_path / "pc")
    news(h, s)

    def issue(m, n=1):
        m.post_job_doc(m.ledger.new_doc("OU", [DocLine("T-001", "ฝา", n)]))

    h.call(issue)  # a moment ago, and this PC did not hear it yet
    assert item(s, "T-001").on_hand == 10
    with pytest.raises(NotSaved) as e:
        s.save_counts([("T-001", 12, 10), ("T-002", 9, 10)])
    assert e.value.clashes[0].now == 9 and balance(h, "T-001") == 9 and balance(h, "T-002") == 10
    news(h, s)
    h.call(issue)

    def read():
        return StockList(source=SRC, items=[StockItem("T-001", "ฝา", on_hand=50, unit="ชิ้น"), StockItem("T-009", "ใหม่", on_hand=1)])

    with pytest.raises(NotSaved):
        s.add_stock_source(SRC, read())  # the file was made before that document
    assert balance(h, "T-001") == 8 and h.call(lambda m: [i.code for i in m.stock.items]) == ["T-001", "T-002"]
    news(h, s)
    assert [i.code for i in s.stock.items] == ["T-001", "T-002"] and item(s, "T-001").on_hand == 8
    s.save_counts([("T-001", 12, 8)])
    s.add_stock_source(SRC, read())
    news(h, s)
    assert balance(h, "T-001") == 50 and balance(h, "T-009") == 1


# ---- 6. the answer or the power is cut --------------------------------------------------------------------------------------------
POST = """
doc = state.ledger.new_doc("PD", [DocLine("T-001", "ฝา", 4)], job="SO-1", remark="จ่ายชิ้นส่วน")
state.save_library()
"""


@pytest.mark.parametrize("again", ["nobody", "joined", "main", "both"])
def test_6_an_answer_cut_after_saving(main, far, cable, again):
    a = far("PC-A", port=cable.port)
    a.run(POST)
    cable.mode = "no answers"
    kind, text = a.run("out = tried(lambda: state.post_job_doc(doc))")
    assert kind == "NotSaved" and "ห้ามทำซ้ำ" in text and cable.lost
    assert main.run("out = [item('T-001').on_hand, len(state.ledger.movements)]") == [6, 1]  # it was saved
    assert (a.folder / "shared").is_dir() and list(a.folder.rglob("pending.json"))
    assert a.run("out = tried(lambda: state.post_job_doc(state.ledger.docs[0]))")[0] == "NotSaved"  # nothing until it is known
    if again in ("joined", "both"):
        a.off()
    if again in ("main", "both"):
        main.off()
    cable.mode = "good"
    if again in ("main", "both"):
        main.open()
    if again in ("joined", "both"):
        a.open()
    end = time.monotonic() + 20
    while not a.run("out = link.online"):
        assert time.monotonic() < end
        time.sleep(0.05)
    same(main, a)
    for p in (main, a):
        assert p.run("out = [item('T-001').on_hand, len(state.ledger.docs), len(state.ledger.movements), "
                     "state.jobs[0].parts[0].issued, state.ledger.docs[0].status]") == [6, 1, 1, 4, ST_POSTED]
    assert not list(a.folder.rglob("pending.json"))
    assert any("บันทึกที่เครื่องหลักแล้ว" in t for t in a.run("out = link.said"))


@pytest.mark.parametrize("moment", ["before", "between", "after"])
def test_6_the_main_pc_loses_its_power_while_it_writes(main, far, moment, tmp_path):
    """Confirming what a phone sent writes library.json and mobile.json: the document must be there once, whatever was cut."""
    a = far("PC-A")
    main.run("""
from partlist_studio.core.mobile import Submission
service.data.inbox.append(Submission("a1", "pick", "มือถือ 1", lines=[{"index": 0, "code": "T-001", "qty": 4}], job_no="SO-1"))
state.save_mobile(); state.save_library()
""")
    same(main, a)
    main.run(f"""
import os
real, moment = os.replace, {moment!r}
def replace(x, y):
    name = Path(y).name
    if name == "library.json" and moment == "before": os._exit(9)
    real(x, y)
    if name == "library.json" and moment == "between" or name == "mobile.json" and moment == "after": os._exit(9)
os.replace = replace
""")
    a.send("out = tried(lambda: service.confirm('a1', post=True) and 1)")
    assert main.p.wait(30) == 9
    main.p.stdin.close()
    main.open()  # while the joined one still asks what became of it, or after it gave up
    kind, _text = a.answer()
    assert kind in ("", "NotSaved")
    end = time.monotonic() + 20
    while not a.run("out = link.online and link.pending is None"):
        assert time.monotonic() < end
        time.sleep(0.05)
    same(main, a)
    show = """
out = [item('T-001').on_hand, [(d.status, d.origin) for d in state.ledger.docs], len(state.ledger.movements),
       state.jobs[0].parts[0].issued, len(service.pending())]"""
    expected = [6, [[ST_POSTED, "inbox:a1"]], 1, 4, 0]
    assert main.run(show) == expected == a.run(show)
    assert item(reopened(main, tmp_path), "T-001").on_hand == 6
    assert main.run("out = state.audit.verify()") == []


# ---- 7. the main PC is busy ---------------------------------------------------------------------------------------------------------
def test_7_a_busy_main_pc_does_it_once_or_not_at_all(here, pcs, tmp_path):  # noqa: F811
    h = here(timeout=0.15, more=0.2)
    s = pcs(h, tmp_path / "pc")
    done = []
    real = h.state._do_doc_post
    h.state._do_doc_post = lambda a, actor: (done.append(1), real(a, actor))[1]
    doc = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 4)])
    s.save_library()
    until(lambda: s.link.online)
    # a long window of its own work: the calls that wait too long are taken back and never run
    client = s.link.client.clone()
    held = threading.Event()
    h.soon(lambda _m: (held.set(), time.sleep(0.6)))
    assert held.wait(5)
    body = {"op": "given-up-01", "base": s.rev, "name": "doc.post", "args": {"doc": doc.doc_no, "expect": {}}}
    with pytest.raises(Refused) as e:
        client.post("pc/do", body)
    assert e.value.status == 503 and h.call(lambda m: m.ledger.docs[0].status) == ST_DRAFT and not done
    client.drop()
    held.clear()
    h.soon(lambda _m: (held.set(), time.sleep(0.5)))
    assert held.wait(5)
    try:
        s.post_job_doc(doc)
    except NotSaved as x:
        assert "ห้ามทำซ้ำ" in str(x)  # not known yet: it finds out by itself
        s.link._settle_at = 0.0
    until(lambda: s.link.online and s.link.pending is None)
    news(h, s)
    assert done == [1] and s.ledger.find(doc.doc_no).status == ST_POSTED and balance(h, "T-001") == 6
    # it began, and takes longer than the other side waits: known later under its number
    h.state._do_doc_post = lambda a, actor: (done.append(1), time.sleep(0.6), real(a, actor))[2]
    late = s.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    s.save_library()
    try:
        s.post_job_doc(late)
    except NotSaved as x:
        assert "ห้ามทำซ้ำ" in str(x)
        s.link._settle_at = 0.0
    until(lambda: s.link.online and s.link.pending is None)
    news(h, s)
    assert done == [1, 1] and balance(h, "T-001") == 5 and len(h.state.ledger.movements) == 2


# ---- 8. the main PC comes back with other data ------------------------------------------------------------------------------------------
def older(folder: Path) -> None:
    """library.json as the version before this one writes it: no names of rows, nothing about sharing."""
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in ("uid", "ops", "shared", "marked", "origin")}
        return [strip(v) for v in x] if isinstance(x, list) else x

    file = folder / "library.json"
    file.write_text(json.dumps(strip(json.loads(file.read_text("utf-8"))), ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("what", ["restart", "backup", "older"])
def test_8_the_main_pc_comes_back_with_other_data(main, far, what):
    a, b = far("PC-A"), far("PC-B")
    main.run("state.models = []; state.raw_uses = []; item('T-002').location = 'M-1'; state.save_library()")
    same(main, a, b)
    before = (main.folder / "library.json").read_bytes()
    a.run(POST + "state.post_job_doc(doc); item('T-002').remark = 'ใหม่'; state.save_library()")
    same(main, a, b)
    b.off()  # this one is closed meanwhile
    main.off()
    if what == "backup":
        (main.folder / "library.json").write_bytes(before)
    elif what == "older":
        older(main.folder)
    main.open()
    b.open()
    truth = same(main, a, b)
    issued = 0 if what == "backup" else 4
    for p in (main, a, b):
        assert p.run("out = [item('T-001').on_hand, len(state.ledger.docs), item('T-002').location]") == [10 - issued, bool(issued), "M-1"]
    assert not issued or any(k.startswith("move\x1f") for k in truth)
    b.run(POST + "state.post_job_doc(doc)")  # and everybody can go on
    same(main, a, b)
    assert main.run("out = item('T-001').on_hand") == 6 - issued


# ---- 9. news while somebody types -----------------------------------------------------------------------------------------------------------
def test_9_news_while_a_header_a_cell_or_a_window_is_open(here, pcs, pages, tmp_path, app):  # noqa: F811
    h = here()
    s = pcs(h, tmp_path / "pc")
    s.editing = pc_link.Typing()
    pc_link.Refresher(s, s.link)
    page = pages(MovementsPage, s, Actions(), None)
    page.show()
    doc = page.new_doc("OU", [DocLine("T-001", "ฝา", 1)], remark="ก")
    news(h, s)
    # a box half typed
    page.activateWindow()
    page.vendor.setFocus()
    page.vendor.setText("กำลังพิม")
    page.vendor.setModified(True)
    h.call(lambda m: (setattr(m.ledger.find(doc.doc_no), "remark", "ข"), m.save_library()))
    until(lambda: s.ledger.find(doc.doc_no).remark == "ข")
    until(lambda: page.remark.text() == "ข")
    assert page.vendor.text() == "กำลังพิม" and page.doc is doc and s.ledger.find(doc.doc_no) is doc
    page.vendor.setText("กำลังพิมพ์")
    page.vendor.editingFinished.emit()
    assert h.call(lambda m: (m.ledger.docs[0].vendor, m.ledger.docs[0].remark)) == ("กำลังพิมพ์", "ข")
    # a cell that is open: its line stays the same object, what is typed stays, and it is saved
    line = doc.lines[0]
    page.lines.setCurrentCell(0, 3)
    page.lines.editItem(page.lines.item(0, 3))
    from PySide6.QtWidgets import QAbstractItemView, QLineEdit

    editor = page.lines.viewport().findChild(QLineEdit)
    editor.setText("3")
    h.call(lambda m: (setattr(item(m, "T-001"), "location", "H-1"), setattr(m.ledger.docs[0], "ref", "PO-9"), m.save_library()))
    until(lambda: item(s, "T-001").location == "H-1" and doc.ref == "PO-9")
    assert page.lines.state() == QAbstractItemView.State.EditingState and editor.text() == "3" and doc.lines[0] is line
    page.lines.commitData(editor)
    page.lines.closeEditor(editor, page.lines.itemDelegate().EndEditHint.NoHint) if hasattr(
        page.lines.itemDelegate(), "EndEditHint") else None
    assert h.call(lambda m: m.ledger.docs[0].lines[0].qty) == 3
    # a window of one item: the item is the same object with the new balance
    thing = item(s, "T-001")
    dlg = MoveDialog(s, s.phones, thing, OUT)
    dlg.show()
    dlg.qty.setValue(2)
    h.call(lambda m: m.post_job_doc(m.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 5)])))
    until(lambda: thing.on_hand == 5)
    assert item(s, "T-001") is thing and dlg.qty.value() == 2
    dlg.save(True)
    assert balance(h, "T-001") == 3 and thing.on_hand == 3
    dlg.deleteLater()
    news(h, s)


# ---- 10. what is refused ------------------------------------------------------------------------------------------------------------------------
def test_10_what_no_joined_pc_may_do(main, far, cert_dir):  # noqa: F811
    with_users(main)
    main.run("""
state.users.add("ผู้ดู", ["viewer"], "615243")[0].id = "guest"
state.users.save()
draft = state.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)]); state.save_library(); state.save_mobile()
""")
    a = far("PC-A")
    info = LinkInfo.load(a.folder)
    client = PcClient(info)
    client.schema = shelf.schema_id()
    n = [0]

    def ask(path, body, who=client, **head):
        n[0] += 1
        answer = who.send("POST", path, {"op": f"op-test-{n[0]:05d}", "base": rev, **body}, headers=head)
        return answer.status, answer.json()

    rev, truth = main.run(TRUTH)
    assert ask("pc/commit", {"changes": []})[1]["why"] == "session"  # nobody signed in
    client.session = client.post("pc/signin", {"user": "boss", "pin": "482913"})["session"]
    part = next(k for k in truth if k.startswith("part\x1f"))
    doc = next(k for k in truth if k.startswith("doc\x1f"))
    thing = next(k for k in truth if k.startswith("item\x1f") and "T-001" in truth[k])
    for change in (
            {"k": key_of("move", "x.1"), "new": {"when": "2026-01-01", "code": "T-001", "qty": 5}},
            {"k": doc, "f": [["status", None, ST_DRAFT, ST_POSTED]]},
            {"k": doc, "f": [["express_no", None, "", "PD0000001"]]},
            {"k": doc, "f": [["posted_by", None, "", "ผู้จัดการ"]]},
            {"k": part, "f": [["issued", None, 0, 5]]},
            {"k": key_of("no", "PD6901"), "new": {"v": 99}},
            {"k": key_of("inbox", "1"), "new": {"id": "1"}},
            {"k": key_of("device", info.token), "new": {"id": "x"}}):
        status, out = ask("pc/commit", {"changes": [{"k": thing, "f": [["remark", None, "", "x"]]}, change], "strict": [], "log": []})
        assert status == 409 and out["clash"][0]["why"] in ("not_allowed", "gone"), change
    assert main.run(TRUTH) == [rev, truth]
    # a false name: in the document and in the lines of the log
    lines = [{"action": "user.add", "id": "x"}, {"action": "doc.post", "id": "PD1"},
             {"action": "stock.edit", "id": "T-001", "actor": {"name": "ผู้จัดการใหญ่"}, "user": "ผู้จัดการใหญ่", "host": "อื่น"}]
    assert ask("pc/commit", {"changes": [{"k": thing, "f": [["remark", None, "", "y"]]}], "strict": [], "log": lines})[0] == 200
    status, _out = ask("pc/do", {"name": "doc.post", "args": {"expect": {}, "new": {
        "doc_type": "OU", "lines": [{"code": "T-002", "name": "x", "qty": 1}], "created_by": "ผู้จัดการใหญ่",
        "posted_by": "ผู้จัดการใหญ่"}}})
    assert status == 200 and main.run("d = state.ledger.docs[-1]; out = [d.created_by, d.posted_by]") == ["หัวหน้า"] * 2
    log = main.run("out = [r for r in state.audit.records()]")
    assert "ผู้จัดการใหญ่" not in json.dumps(log, ensure_ascii=False) and not any(r["action"] == "user.add" and
                                                                           r.get("host") == "PC-A" for r in log)
    rev, truth = main.run(TRUTH)
    good = {"changes": [{"k": thing, "f": [["remark", None, "y", "z"]]}], "strict": [], "log": []}
    # through the tunnel, from outside
    for head in ({"X-Forwarded-For": "203.0.113.9"}, {"Cf-Connecting-Ip": "203.0.113.9"}):
        assert ask("pc/commit", good, **head)[1]["why"] == "remote"
    # a phone
    token = main.run('out = service.pair(service.new_pair_code(), "มือถือ 1", "manager")[1]')
    assert ask_phone(main.port, cert_dir, token, "pc/commit", "POST", {"op": "phone-0001", "base": rev, **good})[1]["why"] == "not_pc"
    assert ask_phone(main.port, cert_dir, token, "pc/snapshot")[1]["why"] == "not_pc"
    # somebody who may only look, on the same PC; then a user that was switched off
    boss = client.session
    client.session = client.post("pc/signin", {"user": "guest", "pin": "615243"})["session"]
    status, out = ask("pc/commit", good)
    assert (status, out["clash"][0]["why"]) == (409, "not_allowed")
    assert ask("pc/do", {"name": "doc.cancel", "args": {"doc": doc.split("\x1f")[1]}})[0] in (403, 409)
    client.session = client.post("pc/signin", {"user": "store1", "pin": "739154"})["session"]
    main.run("state.users.set_disabled('store1', True)")
    assert ask("pc/commit", good)[1]["why"] == "session"
    with pytest.raises(Refused):
        client.post("pc/signin", {"user": "store1", "pin": "739154"})
    client.session = boss
    assert ask("pc/commit", good)[1]["why"] in ("session", "clash")  # one person at a PC: the one before is signed out
    client.session = client.post("pc/signin", {"user": "boss", "pin": "482913"})["session"]
    # taken off the list
    main.run("service.remove_device(service.pcs()[0].id)")
    assert ask("pc/commit", good)[1]["why"] == "device"
    end = time.monotonic() + 20
    while a.run("out = link.mode") != pc_link.REMOVED:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert main.run("out = [item('T-001').remark, item('T-001').on_hand, item('T-002').on_hand]") == ["y", 10, 9]
    client.drop()


# ---- 12. joining -------------------------------------------------------------------------------------------------------------------------------------
class Pretender(threading.Thread):
    """Somebody else in the network who says he is the main PC; keeps every word that is sent to him."""

    def __init__(self, folder: Path, answer):
        super().__init__(daemon=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certs.ensure_server_cert(folder, ["127.0.0.1"]))
        self.s, self.context = socket.create_server(("127.0.0.1", 0)), context
        self.port, self.calls, self.heard, self.answer = self.s.getsockname()[1], 0, b"", answer
        self.start()

    def run(self) -> None:
        while True:
            try:
                plain, _ = self.s.accept()
            except OSError:
                return
            self.calls += 1
            try:
                plain.settimeout(5)
                with self.context.wrap_socket(plain, server_side=True) as conn:
                    data = conn.recv(65536)
                    self.heard += data
                    body = json.dumps(self.answer(data.decode("latin-1"))).encode()
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
                    conn.recv(1)
            except OSError:
                plain.close()


def test_12_a_pretender_never_hears_the_code(main, tmp_path):
    code = main.code()
    own = tmp_path / "pretender"

    def invented(_request):
        return {"ca": certs.ca_pem(own).decode(), "proof": "0" * 64}

    def passed_on(request):  # asks the real one the same question and gives its answer on
        path = request.split(" ")[1].removeprefix("/api/")
        return pc_client._ask_anyone("127.0.0.1", main.port, path, 10)

    for answer, error in ((invented, WrongProof), (passed_on, NoAnswer)):
        p = Pretender(own, answer)
        with pytest.raises(error):
            pc_client.pair("127.0.0.1", p.port, code, "PC-2")
        p.s.close()
        assert p.calls and b"pc/proof" in p.heard
        assert code.encode() not in p.heard and b"POST" not in p.heard and b'"code"' not in p.heard
    assert main.run("out = len(service.pcs())") == 0
    wrong = "".join("A" if c != "A" else "B" for c in code)
    with pytest.raises(WrongProof):
        pc_client.pair("127.0.0.1", main.port, wrong, "PC-2")
    assert main.run("out = len(service.pcs())") == 0
    info, _hello = pc_client.pair("127.0.0.1", main.port, code, "PC-2")
    with pytest.raises((Refused, pc_client.LinkError)):  # one code, one PC
        pc_client.pair("127.0.0.1", main.port, code, "PC-3")
    assert info.token and main.run("out = len(service.pcs())") == 1


def test_12_the_old_data_of_a_joined_pc_stays_as_it_was(main, far, tmp_path):
    folder = tmp_path / "PC-A"
    folder.mkdir()
    before = old_data(folder)
    a = far("PC-A")
    a.run(POST + "state.post_job_doc(doc); item('T-002').location = 'Z-1'; state.save_library()")
    same(main, a)
    a.p.stdin.close()  # closed as a person does it: the copy is written
    assert a.p.wait(30) == 0
    assert {k: v for k, v in hashes(folder).items() if k in before} == before
    copy = json.loads(next((folder / "shared").rglob("library.json")).read_text("utf-8"))
    assert len(copy["ledger"]["docs"]) == 1
    from partlist_studio.ui import join_dialog

    s = AppState(data_dir=folder)
    assert s.role == "joined" and item(s, "T-002").location == "Z-1"
    link = pc_link.open_link(s)
    link.start()
    until(lambda: link.online)
    join_dialog.leave_now(s)
    s = AppState(data_dir=folder)
    assert s.role == "alone" and [i.code for i in s.stock.items] == ["OLD-1"] and len(s.ledger.docs) == 2
    assert {k: v for k, v in hashes(folder).items() if k in before} == before
    assert main.run("out = [len(service.pcs()), len(state.ledger.docs)]") == [0, 1]


# ---- 13. ports --------------------------------------------------------------------------------------------------------------------------------------------
def test_13_the_ports_of_a_main_pc_and_its_joined_ones(app, hub, block, pcs, tmp_path):  # noqa: F811
    """8443 taken by another program: before the first joined PC another port is used and told, afterwards never silently."""
    port, setup = range_of_ports(45000), range_of_ports(47000)
    block(port)
    block(setup)
    h = hub("main", port=port, http_port=setup)
    h.state.start_sharing()
    until(lambda: h.running)
    assert (h.server.port, h.server.http_port) == (port + 1, setup + 1) and str(port + 1) in h.notice
    other = hub("other", port=port + 1, http_port=setup + 1)  # another data folder, on the same PC
    assert not other.start() and other.other_program == f"https://127.0.0.1:{port + 1}/"
    device, token = h.service.pair_pc(h.service.new_pc_invite("admin"), "PC-2")
    h.stop()
    held = block(port + 1)
    assert not h.start() and "ต้องเปิดที่อยู่ใหม่" in h.error and h.option("port") == port + 1
    held.close()
    until(h.start)  # free again: the same port, and the PC that was joined finds it there
    info = LinkInfo(h.state.lib_id, "MAIN", ["127.0.0.1"], port + 1, certs.ca_pem(h.server.cert_dir).decode(), token, "PC-2")
    box = []
    threading.Thread(target=lambda: box.append(PcClient(info).get("pc/hello")), daemon=True).start()
    until(lambda: box)
    assert box[0]["http_port"] == setup + 1 and box[0]["lib_id"] == h.state.lib_id


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the folder of the data is set by XDG_DATA_HOME")
def test_13_the_real_program_as_the_main_pc(app, program, tmp_path):  # noqa: F811
    """`python -m partlist_studio` with data that is shared: it opens the port by itself; a second start, a new version that
    checks itself and a restart (as after an update) change nothing for the PC that is joined."""
    from partlist_studio.core.updater import SELF_CHECK

    first = program()
    until(lambda: next((tmp_path / "data").rglob(one_program.LOCK), None), 60)
    data = next((tmp_path / "data").rglob(one_program.LOCK)).parent
    first.kill()
    first.wait(20)
    port, setup = range_of_ports(49000), range_of_ports(51000)
    s = AppState(data_dir=data)
    s.start_sharing()
    service = MobileService(s, s.data_dir() / "mobile")
    service.data.options.update(port=port, http_port=setup)
    _device, token = service.pair_pc(service.new_pc_invite("admin"), "PC-2")
    s.stock_sources[SRC] = StockList(source=SRC, items=[StockItem("T-001", "ฝา", on_hand=10)])
    s.active_sources = [SRC]
    s.rebuild_stock()
    service.save()
    s.save_library()
    cert_folder = data / "mobile" / "certs"
    certs.ensure_ca(cert_folder)
    info = LinkInfo(s.lib_id, "MAIN", ["127.0.0.1"], port, certs.ca_pem(cert_folder).decode(), token, "PC-2", http_port=setup)
    s.deleteLater()

    def hello():
        client = PcClient(info)
        try:
            return client.get("pc/hello", timeout=5)
        except NoAnswer:
            return None
        finally:
            client.drop()

    one = program()
    until(hello, 60)
    folder = tmp_path / "joined"
    folder.mkdir()
    info.save(folder)
    j = AppState(data_dir=folder)
    j.join(info.lib_id)
    link = pc_link.open_link(j)
    link.waits = (0.1, 0.3)
    link.start()
    try:
        until(lambda: link.online)
        doc = j.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 4)])
        j.post_job_doc(doc)
        assert item(j, "T-001").on_hand == 6
        assert program().wait(60) == 0 and one.poll() is None and link.online
        answer = tmp_path / "answer.json"
        assert program(SELF_CHECK, str(answer)).wait(90) == 0
        assert json.loads(answer.read_text())["ok"] and one.poll() is None and link.online
        with socket.socket() as probe:  # the joined PC opens no port of its own; the main one has both
            assert probe.connect_ex(("127.0.0.1", setup)) == 0
        one.terminate()
        one.wait(20)
        until(lambda: not link.online)
        program()
        until(lambda: link.online, 60)
        assert item(j, "T-001").on_hand == 6
        j.save_counts([("T-001", 7, 6)])
        assert item(j, "T-001").on_hand == 7
    finally:
        link.close()
    kept = json.loads((data / "library.json").read_text("utf-8"))
    assert kept["stock_sources"][SRC]["items"][0]["on_hand"] == 7 and len(kept["ledger"]["movements"]) == 2


# ---- what the main PC read from Express, over the wire ------------------------------------------------------------------------------------------------------
def test_what_the_main_pc_read_from_express_is_the_same_here(here, pcs, tmp_path):  # noqa: F811
    h = here()
    s = pcs(h, tmp_path / "pc")
    at = datetime(2026, 1, 2, 3, 4, 5)
    po = PoData("D:/x", "บริษัทสมมติ", at, (("POPR.DBF", 5, 6),),
                [ExpressPO("PO1", date(2026, 1, 1), "V1", "ร้าน", "PR1", None, date(2026, 1, 2), "N",
                           [ExpressLine("T-001", "ฝา", "ชิ้น", 5, 2, 1.5)])])
    moves = MoveData("D:/x", at, (("STLOC.DBF", 1, 2),), 24312,
                     {"T001": ItemMoves("T-001", "ฝา", "ชิ้น", date(2026, 1, 1), 5, True, {"01": 5})})

    def read(m):
        m.po_data, m.move_data = po, moves
        m.orders_changed.emit()
        item(m, "T-001").location = "E-1"
        m.save_library()

    h.call(read)
    until(lambda: s.po_data is not None and s.move_data is not None)
    assert s.po_data.orders == po.orders and s.move_data.items == moves.items and s.po_data.folder == ""
    assert "D:/x" not in (s.data_dir() / "express.json").read_text("utf-8")


# ---- 11. every button of every page -----------------------------------------------------------------------------------------
@pytest.fixture()
def hands(app, main, tmp_path, monkeypatch):
    """The whole window of a joined PC, and the main PC as another program with something for every button."""
    main.run(f"""
sys.path.insert(0, {str(Path(__file__).parent)!r})
import every_button
every_button.seed(state, service)
""")
    folder = tmp_path / "PC-2"
    own = old_data(folder)
    info, _hello = pc_client.pair("127.0.0.1", main.port, main.code("admin"), "PC-2")
    info.save(folder)
    AppState(data_dir=folder).join(info.lib_id)
    w = MainWindow(AppState(data_dir=folder))
    w.show()
    w.state.link.waits = (0.1, 0.2)
    until(lambda: w.state.link.online and w.state.shelf.truth)
    every_button.part_list(w.state)
    hands = every_button.Hands(w, main, until, monkeypatch, tmp_path)
    hands.own = own
    yield hands
    monkeypatch.undo()
    w.state.dirty = False
    w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def in_order(truth: dict) -> dict:
    """The records in the order of their lists: the numbers of the places begin again at 1 when the program opens."""
    out = {k: json.loads(t) for k, t in truth.items()}
    lists = {}
    for k in sorted(out, key=lambda k: out[k].pop("#", 0) if isinstance(out[k], dict) else 0):
        lists.setdefault(k.split("\x1f")[0], []).append((k, out[k]))
    return lists


@pytest.mark.parametrize("page", every_button.PAGES)
def test_11_every_button_of(hands, page, tmp_path):
    """Pressed on the joined PC as a person does: the main PC has what this PC shows, nothing else, and it is on its disk."""
    hands.on(page)
    every_button.PAGES[page](hands)
    hands.on(page).finish(every_button.QUIET.get(page, {}))
    hands.main.off()  # pulled out
    hands.main.open()
    assert in_order(hands.main.run(TRUTH)[1]) == in_order(hands.truth), "what the main PC has on its disk"
    now = hashes(tmp_path / "PC-2")
    assert hands.own == {p: now[p] for p in hands.own}, "the data this PC had for itself"
