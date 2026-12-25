"""One program for one set of data (ui/one_program.py), calls of the phones on the main thread, the ports of the server."""

import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QCoreApplication, QEvent, QSysInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from partlist_studio.core import awake, joining, ports  # noqa: E402
from partlist_studio.core import mobile_server as servers  # noqa: E402
from partlist_studio.core import tunnel as tunnels  # noqa: E402
from partlist_studio.ui import mobile_hub, one_program  # noqa: E402
from partlist_studio.ui.mobile_hub import MainThreadExecutor, MobileHub  # noqa: E402
from partlist_studio.ui.state import AppState  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


@pytest.fixture
def app(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("RRS-Test")
    app.setApplicationName("OneProgramTest")
    monkeypatch.setattr(mobile_hub, "CLEAR_AFTER", 10_000_000)
    return app


def until(test, seconds=15):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, "waited too long"
        QApplication.processEvents()
        time.sleep(0.005)


def in_thread(fn, *args):
    """fn on a thread of its own while this one runs the events; what it gave."""
    box = {}

    def work():
        try:
            box["value"] = fn(*args)
        except BaseException as e:  # noqa: BLE001
            box["error"] = e

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread, box


# ---- the lock ---------------------------------------------------------------------------------------------------------
def test_only_one_program_has_the_data(app, tmp_path):
    first = one_program.claim(tmp_path / "ข้อมูล", 0)
    assert first is not None and first.isLocked()
    assert one_program.claim(tmp_path / "ข้อมูล", 0) is None
    who = one_program.holder(tmp_path / "ข้อมูล")
    assert who.pid == os.getpid() and who.here
    assert not one_program.drop(tmp_path / "ข้อมูล")  # nobody can take it away from a program that is open
    assert one_program.claim(tmp_path / "other", 0) is not None
    threading.Timer(0.2, first.unlock).start()  # it closes: the one that waits gets the data
    assert one_program.claim(tmp_path / "ข้อมูล", 10) is not None


def lock_file(folder, pid="99999999", host="PC-STORE", machine="0123", boot="0"):
    folder.mkdir(exist_ok=True)
    (folder / one_program.LOCK).write_bytes(  # as Qt writes it, on Windows too
        f"{pid}\nprogram\n{host}\n{machine}\n{boot}\n".encode())


def test_a_crashed_program_leaves_no_lock(app, tmp_path):
    lock_file(tmp_path, host=QSysInfo.machineHostName(), machine=bytes(QSysInfo.machineUniqueId()).decode())
    assert one_program.claim(tmp_path, 0) is not None


def test_a_lock_without_a_name_after_a_power_cut(app, tmp_path):
    file = tmp_path / one_program.LOCK
    file.write_bytes(b"\0" * 40)
    assert one_program.claim(tmp_path, 0) is None  # a moment old: another program may be writing it just now
    os.utime(file, (time.time() - 60,) * 2)
    assert one_program.claim(tmp_path, 0) is not None


def test_another_computer_on_a_shared_folder_is_named(app, tmp_path, monkeypatch):
    lock_file(tmp_path)
    asked = []

    def ask(who, folder):
        asked.append((who, one_program.message(who, folder)))
        return len(asked) < 2

    monkeypatch.setattr(one_program, "show_first", lambda *_a: pytest.fail("it cannot be asked"))
    assert one_program.begin(tmp_path, [], wait_s=0, ask=ask) is None  # looked again once, then closed
    who, (title, text) = asked[0]
    assert len(asked) == 2 and not who.here and who.host == "PC-STORE"
    assert "PC-STORE" in title and "ปิดโปรแกรมที่เครื่อง PC-STORE" in text and str(tmp_path) in text

    def gone(_who, folder):  # the person knows that the other computer lost its power
        return one_program.drop(folder)

    assert one_program.begin(tmp_path, [], wait_s=0, ask=gone) is not None


def test_the_question_does_not_end_the_program(app, tmp_path, monkeypatch):
    lock_file(tmp_path)

    def press(text):
        def exec_(box):
            button = next(b for b in box.buttons() if text in b.text())
            monkeypatch.setattr(QMessageBox, "clickedButton", lambda _box: button)
        monkeypatch.setattr(QMessageBox, "exec", exec_)

    who = one_program.holder(tmp_path)
    press("ปิดไปแล้ว")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    assert one_program.ask_person(who, tmp_path) and (tmp_path / one_program.LOCK).exists()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert one_program.ask_person(who, tmp_path) and not (tmp_path / one_program.LOCK).exists()
    press("ลองอีกครั้ง")
    assert one_program.ask_person(one_program.Holder(), tmp_path)
    press("ปิด")
    assert not one_program.ask_person(one_program.Holder(), tmp_path)
    assert app.quitOnLastWindowClosed()


# ---- the second start ----------------------------------------------------------------------------------------------------
class Window:
    """What the first program needs of MainWindow."""

    def __init__(self):
        from PySide6.QtWidgets import QWidget

        self.w = QWidget()
        self.w.show()
        self.opened, self.said, self.busy, self.keying = [], [], "", False
        self.raised = 0
        self.actions = self.state = self
        for name in ("isVisible", "windowState", "setWindowState", "show", "activateWindow"):
            setattr(self, name, getattr(self.w, name))

    def raise_(self):
        self.raised += 1

    def busy_with(self):
        return self.busy

    def open(self, path):
        self.opened.append(path)

    def notify(self, text):
        self.said.append(text)


@pytest.fixture
def first(app, tmp_path):
    there = one_program.FirstProgram(tmp_path)
    yield there
    there.close()


def second(folder, *args, wait=8):
    thread, box = in_thread(one_program.show_first, folder, list(args), wait)
    until(lambda: not thread.is_alive())
    app = QApplication.instance()
    app.processEvents()
    app.processEvents()
    assert "error" not in box, box
    return box["value"]


def test_the_first_program_comes_to_the_front_and_opens_the_file(first, tmp_path, monkeypatch):
    monkeypatch.setattr(QApplication, "alert", lambda *_a: None)
    window = Window()
    first.use(window)
    assert second(tmp_path) and window.raised == 1 and not window.opened
    assert "เปิดอยู่แล้ว" in window.said[-1]
    monkeypatch.chdir(tmp_path)
    assert second(tmp_path, "งาน 1.rrspl")
    assert window.opened == [str(tmp_path / "งาน 1.rrspl")]  # the whole path, wherever it was started
    window.busy = "มีหน้าต่างเปิดค้างอยู่"  # nothing is opened behind a question that waits
    assert second(tmp_path, "b.rrspl") and len(window.opened) == 1 and window.busy in window.said[-1]
    before, window.keying = window.raised, True  # typing into Express: no window comes in front of it
    assert second(tmp_path) and window.raised == before


def test_who_asks_before_the_window_is_there_gets_the_answer_then(first, tmp_path):
    thread, box = in_thread(one_program.show_first, tmp_path, ["x.rrspl"], 8)
    until(lambda: first._asked)
    window = Window()
    first.use(window)
    until(lambda: not thread.is_alive() and window.opened)
    assert box == {"value": True} and not first._asked


def test_a_program_that_is_closing_or_silent_is_no_answer(first, tmp_path):
    assert not second(tmp_path, wait=0.2)  # not up yet, and too slow
    until(lambda: not first._asked)
    window = Window()
    first.use(window)
    window.w.hide()
    assert not second(tmp_path) and not window.raised
    first.close()
    assert not second(tmp_path)
    assert not one_program.show_first(tmp_path / "nobody", [], 0.2)


def test_the_new_program_waits_for_the_old_one_to_end(app, tmp_path):
    """Opened again by an update: the old one still holds the data for a moment."""
    old = one_program.claim(tmp_path, 0)
    threading.Timer(0.3, old.unlock).start()
    lock = one_program.begin(tmp_path, [], wait_s=10, ask=lambda *_a: pytest.fail("no question"))
    assert lock is not None and lock.isLocked()


@pytest.fixture
def program(tmp_path):
    """The real program in its own process and folders."""
    env = {**os.environ, "PYTHONPATH": str(SRC), "QT_QPA_PLATFORM": "offscreen", "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "XDG_DATA_HOME": str(tmp_path / "data"), "XDG_CONFIG_HOME": str(tmp_path / "config")}
    procs = []

    def start(*args):
        procs.append(subprocess.Popen([sys.executable, "-m", "partlist_studio", *args], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return procs[-1]

    yield start
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait(10)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the folder of the data is set by XDG_DATA_HOME")
def test_second_start_crash_and_self_check_of_the_real_program(program, tmp_path):
    from partlist_studio.core.updater import SELF_CHECK

    one = program()
    until(lambda: next((tmp_path / "data").rglob(one_program.LOCK), None), 60)
    data = next((tmp_path / "data").rglob(one_program.LOCK)).parent
    two = program()
    assert two.wait(60) == 0 and one.poll() is None  # it ended by itself, the first one goes on
    answer = tmp_path / "answer.json"
    assert program(SELF_CHECK, str(answer)).wait(90) == 0  # a new version is tried out while the program is open
    assert json.loads(answer.read_text())["ok"] and one.poll() is None
    held = one_program.holder(data)
    assert held.pid == one.pid
    one.send_signal(signal.SIGKILL)
    one.wait(10)
    three = program()
    until(lambda: (one_program.holder(data) or held).pid == three.pid, 60)  # what the crash left is no hindrance


# ---- calls of the phones on the main thread ----------------------------------------------------------------------------------
def test_an_abandoned_call_never_runs(app):
    run, done = MainThreadExecutor(timeout=0.1, more=5), []
    thread, box = in_thread(run, done.append, 1)
    thread.join(5)  # the main thread is busy: no events
    assert isinstance(box["error"], servers.Busy)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
    app.processEvents()
    assert done == []
    thread, box = in_thread(run, lambda: done.append(2) or "answer")  # the phone sends it again
    until(lambda: not thread.is_alive())
    assert done == [2] and box == {"value": "answer"}


def test_a_call_that_began_is_waited_for(app):
    run = MainThreadExecutor(timeout=0.05, more=5)
    thread, box = in_thread(run, lambda: time.sleep(0.4) or "late")
    until(lambda: not thread.is_alive())
    assert box == {"value": "late"}
    thread, box = in_thread(run, lambda: [][1])
    until(lambda: not thread.is_alive())
    assert isinstance(box["error"], IndexError)
    assert run(lambda: "here") == "here"  # from the main thread itself


def test_a_busy_program_and_the_same_request_id_change_once(app, tmp_path):
    """The phone's side of it: 503, then the same id again - also when the first try ran after all."""
    run, done = MainThreadExecutor(timeout=0.05, more=0.05), []
    answers = {}

    def once(rid):
        if rid not in answers:
            time.sleep(0.3)
            done.append(rid)
            answers[rid] = len(done)
        return answers[rid]

    thread, box = in_thread(run, once, "a")
    until(lambda: not thread.is_alive())
    assert isinstance(box["error"], servers.Busy)  # it began, but took too long: not known yet
    until(lambda: done)
    thread, box = in_thread(MainThreadExecutor(), once, "a")
    until(lambda: not thread.is_alive())
    assert done == ["a"] and box == {"value": 1}


API_CHECK = """
globalThis.window = { addEventListener() {} };
globalThis.document = { querySelector: () => null };
globalThis.location = { hash: '' };
const real = setTimeout;
globalThis.setTimeout = (fn, ms, ...a) => real(fn, ms > 10000 ? ms : 1, ...a);
const { api } = await import('./api.js');
const { local, waits } = await import('./lib.js');
const plan = []; const sent = [];
globalThis.fetch = async (url, o) => {
  sent.push(o.headers['X-Request-Id']);
  const s = plan.shift() ?? 200;
  if (s === 0) throw new Error('no Wi-Fi');
  return { ok: s === 200, status: s, json: async () => (s === 200 ? { ok: 1 } : { error: 'x' }) };
};
const say = (name, ok) => { if (!ok) { console.log('FAILED', name, sent, local.get('outbox', [])); process.exit(1); } };
plan.push(503, 503); let a = await api.change('record', {}, 'x');
say('again with the same id', a.ok && sent.length === 3 && new Set(sent).size === 1);
sent.length = 0; plan.push(503, 503, 503, 503); a = await api.change('record', {}, 'x');
say('kept after three more tries', a.queued && sent.length === 4 && local.get('outbox', [])[0].rid === sent[0]);
const rid = sent[0]; sent.length = 0; plan.push(503); await api.flush();
say('a busy PC does not drop what waits', local.get('outbox', []).length === 1);
await api.flush();
say('sent later with the same id', local.get('outbox', []).length === 0 && sent[0] === rid && sent[1] === rid);
sent.length = 0; plan.push(409); let e = null; try { await api.change('record', {}, 'x'); } catch (x) { e = x; }
say('a refusal is not repeated', e && e.status === 409 && sent.length === 1);
sent.length = 0; plan.push(503); a = await api.post('confirm', {}, { rid: 'r1' });
say('a post with an id too', a.ok && sent.join() === 'r1,r1');
sent.length = 0; plan.push(503); e = null; try { await api.post('profile', {}); } catch (x) { e = x; }
say('a post without an id not', e && e.status === 503 && sent.length === 1);
sent.length = 0; plan.push(0); a = await api.change('record', {}, 'x');
say('no Wi-Fi: kept at once', a.queued && sent.length === 1);
console.log('all passed'); process.exit(0);
"""
FAKE_LIB = """
const data = new Map(); let n = 0;
export const local = { get: (k, d) => (data.has(k) ? JSON.parse(data.get(k)) : d), set: (k, v) => data.set(k, JSON.stringify(v)) };
export const store = { state: { online: true }, set(s) { Object.assign(this.state, s); } };
export const toast = () => {}; export const uid = () => `id${n += 1}`;
export const useEffect = 0, useRef = 0, useState = 0, useStore = 0;
"""


def test_the_phone_sends_a_change_again_when_the_pc_is_busy(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not installed")
    (tmp_path / "package.json").write_text('{"type": "module"}')
    shutil.copy(SRC / "partlist_studio" / "resources" / "mobile" / "js" / "api.js", tmp_path / "api.js")
    (tmp_path / "lib.js").write_text(FAKE_LIB, encoding="utf-8")
    (tmp_path / "check.js").write_text(API_CHECK, encoding="utf-8")
    run = subprocess.run([node, "check.js"], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False)
    assert run.returncode == 0 and "all passed" in run.stdout, run.stdout + run.stderr


# ---- the ports -------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def block():
    """Two free ports next to free ones; take(port) = another program has it."""
    held = []

    def take(port):
        s = socket.socket()
        if sys.platform != "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", port))
        s.listen(8)
        held.append(s)
        return s

    yield take
    for s in held:
        s.close()


def range_of_ports(start):
    """The first port with ten free ones behind it."""
    return next(p for p in range(start, 60000, 23) if all(ports.is_free(p + i) for i in range(12)))


@pytest.fixture
def hub(app, tmp_path, monkeypatch):
    made, real = [], ports.soon_free
    monkeypatch.setattr(ports, "soon_free", lambda port, wait_s=0.0: real(port, 0.0))
    monkeypatch.setattr(ports.is_this_program, "__defaults__", (0.3,))

    def make(name="data", **options):
        state = AppState(data_dir=tmp_path / name)
        h = MobileHub(state)
        h.service.data.options.update(options)
        made.append(h)
        return h

    yield make
    for h in made:
        h.stop()
        h.awake.off()


def ping(port):
    context = ssl._create_unverified_context()
    with urllib.request.urlopen(f"https://127.0.0.1:{port}/api/ping", context=context, timeout=10) as res:
        return json.loads(res.read())


def test_the_setup_page_moves_when_its_port_is_taken(hub, block):
    app_port, setup = range_of_ports(21000), range_of_ports(23000)
    block(setup)
    block(setup + 1)
    h = hub(port=app_port, http_port=setup)
    assert h.start(), h.error
    assert h.server.port == app_port and h.server.http_port == setup + 2
    assert f":{setup + 2}/" in h.setup_url() and str(setup) in h.notice and str(setup + 2) in h.notice
    assert h.option("http_port") == setup  # only this time
    assert ping(app_port)["app"] == ports.PROGRAM
    h.stop()
    for i in range(2, 10):
        block(setup + i)
    assert h.start() and h.server.http_port not in range(setup, setup + 10)  # all taken: any free one
    assert str(h.server.http_port) in h.notice


def test_the_port_of_the_app_moves_only_when_nobody_is_paired(hub, block):
    port, setup = range_of_ports(25000), range_of_ports(27000)
    block(port)
    h = hub(port=port, http_port=setup)
    assert h.start(), h.error
    assert h.server.port == h.option("port") == port + 1 and str(port + 1) in h.notice
    assert json.loads((h.folder / "mobile.json").read_text(encoding="utf-8"))["options"]["port"] == port + 1
    device, _token = h.service.pair(h.service.new_pair_code(minutes=5), "มือถือ", "store", "")
    h.stop()
    block(port + 1)
    assert not h.start() and not h.running  # a phone looks for it there: never silently
    assert f"พอร์ต {port + 1} มีโปรแกรมอื่นใช้อยู่" in h.error and "ต้องเปิดที่อยู่ใหม่" in h.error
    assert h.option("port") == port + 1 and not h.other_program
    h.service.set_device(device.id, revoked=True)
    h.set_options(online_mode=tunnels.TOKEN)  # a tunnel of the company points to the port
    assert not h.start()
    h.set_options(online_mode=tunnels.QUICK)
    assert h.start() and h.server.port == port + 2


def test_two_programs_on_one_pc(hub):
    port, setup = range_of_ports(29000), range_of_ports(31000)
    a, b = hub("a", port=port, http_port=setup), hub("b", port=port, http_port=setup)
    assert a.start() and not b.start()
    assert b.other_program == f"https://127.0.0.1:{port}/" and "อยู่แล้วบนเครื่องนี้" in b.error
    assert b.option("port") == port
    b.set_options(port=port + 5)
    assert b.start() and b.server.port == port + 5 and b.server.http_port == setup + 1
    assert ping(port)["ok"] and ping(port + 5)["ok"]


class Actions:
    def __init__(self):
        self.errors = []

    def error(self, title, text):
        self.errors.append(text)


def test_the_page_shows_the_ports_and_offers_the_other_program(hub, block, monkeypatch):
    from partlist_studio.ui.pages.mobile import MobilePage

    port, setup = range_of_ports(33000), range_of_ports(35000)
    a, b = hub("a", port=port, http_port=setup), hub("b", port=port, http_port=setup)
    assert a.start()
    page, wanted = MobilePage(b.state, Actions(), b), []
    page.join_wanted.connect(wanted.append)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.Yes)
    page.toggle()
    assert wanted == [f"https://127.0.0.1:{port}/"] and not b.running
    a.stop()
    block(port)
    page.toggle()
    assert b.running and page.port.value() == port + 1 and str(port + 1) in page.port_note.text()
    page.http_port.setValue(port + 1)
    page.apply_ports()
    assert "คนละเลข" in page.actions.errors[-1] and b.option("http_port") == setup
    b.service.pair(b.service.new_pair_code(minutes=5), "มือถือ", "store", "")
    page.http_port.setValue(setup)
    page.port.setValue(port + 4)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.No)
    page.apply_ports()
    assert b.server.port == port + 1  # the phones would have to open the new address: asked first
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.Yes)
    page.apply_ports()
    assert b.server.port == port + 4


# ---- the main PC and a joined one -------------------------------------------------------------------------------------------------------
def test_the_main_pc_opens_by_itself_and_stays_awake(app, hub, monkeypatch):
    on = []
    monkeypatch.setattr(awake.Awake, "set", lambda _self, value: on.append(bool(value)))
    h = hub(port=range_of_ports(37000), http_port=range_of_ports(39000))
    assert not h.option("autostart")
    assert h.start() and not any(on)  # one PC alone sleeps as before
    h.stop()
    h.state.start_sharing()
    until(lambda: h.running)
    assert h.option("autostart") and on[-1]
    h.stop()
    assert not on[-1]
    assert h.service.data.options["autostart"] is False  # what the person chose is back when it is alone again
    h.state.stop_sharing()
    assert not h.option("autostart")


def test_a_joined_pc_opens_nothing_and_shows_the_main_one(app, hub, monkeypatch):
    from partlist_studio.ui.pages.mobile import MobilePage

    h = hub(port=range_of_ports(41000), http_port=range_of_ports(43000))
    h.set_options(autostart=True, online_auto=True)
    assert h.start()
    page, before, changed = MobilePage(h.state, Actions(), h), h.service, []
    h.service_changed.connect(lambda: changed.append(h.service))
    joining.LinkInfo(lib_id="abc123", host="PC-OFFICE", addresses=["192.0.2.7"], port=8443, ca="x", token="y").save(h.state.base_dir())
    h.state.join("abc123")
    assert not h.running and changed == [h.service] and h.service is not before
    assert h.folder == h.state.data_dir() / "mobile" != h.state.base_dir() / "mobile"
    assert not h.option("autostart") and not h.option("online_auto")
    monkeypatch.setattr(servers.MobileServer, "start", lambda _s: pytest.fail("no port on a joined PC"))
    monkeypatch.setattr(tunnels.Tunnel, "start", lambda _s: pytest.fail("no tunnel on a joined PC"))
    assert not h.start() and not h.start_online() and "เครื่องหลัก" in h.error
    page.refresh()
    assert h.main_pc() == ("PC-OFFICE", "https://192.0.2.7:8443/") and page._link() == "https://192.0.2.7:8443/"
    assert "PC-OFFICE" in page.status.text() and "192.0.2.7:8443" in page.port_note.text() and not page.qr.pixmap().isNull()
    for w in (page.toggle_btn, page.port, page.http_port, page.apply_btn, page.autostart, page.online_btn, page.renew_btn):
        assert not w.isEnabled()
    h.state.leave()
    assert len(changed) == 2 and h.folder == h.state.base_dir() / "mobile" and h.option("autostart")
    assert page.port.isEnabled() and page.toggle_btn.isEnabled()


def test_awake_asks_the_system(monkeypatch):
    calls = []

    class Helper:
        def __init__(self, cmd, **_kw):
            calls.append(cmd)

        def terminate(self):
            calls.append("end")

        def wait(self, _s):
            pass

    monkeypatch.setattr(awake.sys, "platform", "darwin")
    monkeypatch.setattr(awake.subprocess, "Popen", Helper)
    a = awake.Awake()
    a.on()
    a.on()
    a.off()
    a.off()
    assert calls == [[awake.CAFFEINATE, "-i", "-w", str(os.getpid())], "end"]

    class Kernel:
        def SetThreadExecutionState(self, flags):  # noqa: N802
            calls.append(flags.value)
            return 1

    calls.clear()
    monkeypatch.setattr(awake.sys, "platform", "win32")
    monkeypatch.setattr(awake.ctypes, "windll", type("W", (), {"kernel32": Kernel()}), raising=False)
    a.set(True)
    a.set(False)
    assert calls == [0x80000001, 0x80000000]
