"""The program updating itself: what is taken, what is refused, the file put in its place and going back (core/updater.py)."""

import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from partlist_studio.core import updater as up

posix = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are scripts")


@pytest.fixture
def feed(tmp_path, monkeypatch):
    """An update.json and its files on this computer, with Range like GitHub's."""
    root = tmp_path / "www"
    root.mkdir()
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        cut = 0

        def do_GET(self):  # noqa: N802
            seen.append((self.path, self.headers.get("Range")))
            file = root / self.path.lstrip("/")
            if not file.is_file():
                self.send_error(404)
                return
            data, start = file.read_bytes(), 0
            if self.headers.get("Range"):
                start = int(self.headers["Range"].split("=")[1].split("-")[0])
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            body = data[start:]
            if Handler.cut:
                body, Handler.cut = body[:Handler.cut], 0
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv(up.TEST_FEED, f"{base}/update.json")
    monkeypatch.setenv(up.TEST_VERSION, "0.1.5")

    class Feed:
        handler, requests = Handler, seen

        @staticmethod
        def publish(version, data: bytes, key="linux-portable", name="Prog.exe", **over):
            import hashlib

            (root / name).write_bytes(data)
            entry = {"version": version, "url": f"{base}/{name}", "size": len(data),
                     "sha256": hashlib.sha256(data).hexdigest(), **over}
            (root / "update.json").write_text(json.dumps(
                {"schema": 1, "version": version, "notes": ["ของใหม่"], "platforms": {key: entry}}), encoding="utf-8")

    yield Feed
    srv.shutdown()


def test_versions_are_compared_as_numbers():
    assert up.version_key("v0.1.361") == (0, 1, 361) > up.version_key("0.1.99")
    assert up.version_key("0.1.x") == () and up.version_key("") == ()


def test_only_a_higher_version_for_this_computer_is_offered(feed):
    feed.publish("0.1.6", b"x" * 10)
    found = up.check("linux-portable")
    assert found.version == "0.1.6" and found.notes == ["ของใหม่"] and found.name == "Prog.exe"
    assert up.check("macos-arm64") is None  # not built for that one
    for same_or_older in ("0.1.5", "0.1.4", "0.0.99", "nonsense"):
        feed.publish(same_or_older, b"x")
        assert up.check("linux-portable") is None


def test_nothing_published_is_no_error_and_a_broken_answer_is(feed, monkeypatch):
    assert up.check("linux-portable") is None  # 404
    feed.publish("0.1.6", b"x", sha256="short")
    with pytest.raises(up.UpdateError):
        up.check("linux-portable")
    monkeypatch.setenv(up.TEST_FEED, "http://127.0.0.1:9/update.json")
    with pytest.raises(up.UpdateError):
        up.check("linux-portable")


def test_files_from_another_address_are_refused(monkeypatch):
    monkeypatch.delenv(up.TEST_FEED, raising=False)
    good = {"version": "9.9.9", "size": 5, "sha256": "a" * 64, "url": up.FILES + "v9.9.9/RRS.exe"}
    data = {"schema": 1, "platforms": {"p": good}}
    assert up.newer(data, "p", "0.1.0").version == "9.9.9"
    for url in ("https://github.com/someone/else/releases/download/v9/RRS.exe", "http://github.com/x.exe",
                up.FILES + "../../../evil.exe", up.FILES + "v9/a b.exe", ""):
        with pytest.raises(up.UpdateError):
            up.newer({"schema": 1, "platforms": {"p": {**good, "url": url}}}, "p", "0.1.0")
    assert up.newer({**data, "schema": 2}, "p", "0.1.0") is None
    # a test address counts only on this computer
    monkeypatch.setenv(up.TEST_FEED, "http://evil.example/update.json")
    monkeypatch.setenv(up.TEST_VERSION, "0.0.1")
    assert up.test_feed() == "" and up.current_version() == up.__version__


def test_download_goes_on_where_it_was_cut_and_checks_the_file(feed, tmp_path):
    data = os.urandom(900_000)
    feed.publish("0.1.6", data)
    update = up.check("linux-portable")
    feed.handler.cut = 300_000
    seen = []
    file = up.download(update, tmp_path / "dl", lambda a, b: seen.append((a, b)), opener=up._open_from)
    assert file.read_bytes() == data and seen[-1] == (900_000, 900_000)
    assert ("/Prog.exe", "bytes=300000-") in feed.requests
    n = len(feed.requests)
    assert up.download(update, tmp_path / "dl", opener=up._open_from) == file and len(feed.requests) == n  # kept
    wrong = up.Update("0.1.7", update.url, update.size, "0" * 64)
    with pytest.raises(up.UpdateError, match="ไม่ตรง"):
        up.download(wrong, tmp_path / "dl2", opener=up._open_from, tries=2)
    assert not list((tmp_path / "dl2").iterdir())


def test_what_kind_of_program_this_is(tmp_path):
    assert up.this_install() is None  # the source code
    f = lambda *a: up.this_install(*a)  # noqa: E731
    assert f("/x/RRS.exe", "/tmp/_MEI123", "win32").platform == "windows-portable"
    assert f("/x/RRS/RRS.exe", "/x/RRS/_internal", "win32").kind == up.SETUP
    (tmp_path / "RRS.exe").write_bytes(b"x")
    folder = up.Install(up.SETUP, tmp_path / "RRS.exe", "windows-setup")
    assert "Portable" in up.why_not(folder)  # unpacked by hand, not installed by Setup
    (tmp_path / "unins000.exe").write_bytes(b"x")
    assert up.why_not(folder) == ""
    mac = f("/Applications/RRS Part List Studio.app/Contents/MacOS/RRS Part List Studio", "", "darwin")
    assert mac.kind == up.MAC and mac.target == Path("/Applications/RRS Part List Studio.app")
    assert "Applications" in up.why_not(up.Install(up.MAC, Path("/private/var/AppTranslocation/1/d/R.app"), "macos-x64"))


@posix
def test_a_folder_that_cannot_be_written_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(up.tempfile, "gettempdir", lambda: str(tmp_path / "Temp"))
    exe = tmp_path / "app" / "p.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"x")
    here = up.Install(up.PORTABLE, exe, "windows-portable")
    assert up.why_not(here) == ""
    monkeypatch.setattr(up, "_can_write", lambda folder: False)
    assert "เขียนไม่ได้" in up.why_not(here)
    zipped = tmp_path / "Temp" / "Temp1_a.zip" / "p.exe"
    zipped.parent.mkdir(parents=True)
    zipped.write_bytes(b"x")
    assert "zip" in up.why_not(up.Install(up.PORTABLE, zipped, "windows-portable"))


# ---- the helper, with small scripts as programs -------------------------------------------------------------------
def program(path: Path, version: str, folder: Path, works: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    healthy = json.dumps({"version": version})
    path.write_text(f"#!/bin/sh\n# {version}\necho {version} >> '{folder}/started.txt'\n"
                    + (f"echo '{healthy}' > '{folder}/healthy.json'\n" if works else "exit 7\n"), encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def swap(tmp_path):
    folder = up.Folder(tmp_path / "updates")
    folder.path.mkdir()
    target = program(tmp_path / "โปรแกรม ของฉัน" / "RRS (1).exe", "0.1.5", folder.path)

    def run(new: Path, reopen=True, pids=(), **kw):
        folder.write(folder.job, {"kind": up.PORTABLE, "target": str(target), "staged": str(new), "version": "0.1.6",
                                  "from": "0.1.5", "pids": list(pids), "reopen": reopen, "folder": str(folder.path), **kw})
        return up.apply(folder.job, close_seconds=3, healthy_seconds=8)

    return folder, target, run


@posix
def test_the_new_program_takes_the_place_and_is_opened(swap):
    folder, target, run = swap
    new = program(folder.path / "0.1.6" / "Prog.exe", "0.1.6", folder.path)
    old = target.read_bytes()
    assert run(new, sha256=up.sha256_of(new)) == 0
    assert target.read_bytes() == new.read_bytes() and os.access(target, os.X_OK)
    assert (folder.path / "started.txt").read_text().split() == ["0.1.6"]
    before, version = folder.previous_program()
    assert before.read_bytes() == old and version == "0.1.5"
    assert [p.name for p in target.parent.iterdir()] == [target.name]  # nothing left lying about
    assert up.take_result(folder)["ok"] and up.take_result(folder) == {}  # said once
    assert not folder.lock.exists()


@posix
def test_a_program_that_does_not_come_up_is_taken_out_again(swap):
    folder, target, run = swap
    old = target.read_bytes()
    assert run(program(folder.path / "0.1.6" / "Prog.exe", "0.1.6", folder.path, works=False)) == 0
    assert target.read_bytes() == old
    time.sleep(0.5)
    assert (folder.path / "started.txt").read_text().split() == ["0.1.6", "0.1.5"]
    result = up.take_result(folder)
    assert result["back"] and not result["ok"] and folder.is_bad("0.1.6") and not folder.is_bad("0.1.7")


@posix
def test_the_program_is_not_touched_while_it_runs(swap):
    folder, target, run = swap
    new = program(folder.path / "0.1.6" / "Prog.exe", "0.1.6", folder.path)
    old = target.read_bytes()
    running = subprocess.Popen(["sleep", "30"])
    try:
        assert run(new, reopen=False, pids=[running.pid]) == 4
        assert not folder.result.exists()  # at the next closing
        assert run(new, pids=[running.pid]) == 4
    finally:
        running.kill()
        running.wait()
    assert target.read_bytes() == old and not folder.lock.exists()
    assert "หน้าต่าง" in up.take_result(folder)["why"]  # who waited for it gets the program back, and is told
    started = folder.path / "started.txt"
    until(started.exists)
    started.unlink()
    assert run(new, reopen=False) == 0  # closed for the day: put in place, not opened
    assert target.read_bytes() == new.read_bytes() and not (folder.path / "started.txt").exists()


@posix
def test_a_damaged_copy_changes_nothing_and_two_helpers_do_not_meet(swap):
    folder, target, run = swap
    old = target.read_bytes()
    new = program(folder.path / "0.1.6" / "Prog.exe", "0.1.6", folder.path)
    assert run(new, sha256="0" * 64) == 3
    assert target.read_bytes() == old and "เสียหาย" in up.take_result(folder)["why"]
    other = folder.hold()
    assert folder.helper_at_work() and run(new) == 5 and target.read_bytes() == old
    other.close()  # killed: its file is still there, and counts for nothing
    assert folder.lock.exists() and not folder.helper_at_work() and run(new) == 0


@posix
@pytest.mark.parametrize("gone", [False, True])
def test_a_new_file_that_cannot_even_be_started_is_taken_out(swap, monkeypatch, gone):
    """The antivirus blocks it, or takes it away."""
    folder, target, run = swap
    old = target.read_bytes()
    real = up.open_program

    def blocked(at, args):
        if at.read_bytes() != old:
            if gone:
                at.unlink()
            raise PermissionError(13, "blocked")
        return real(at, args)

    monkeypatch.setattr(up, "open_program", blocked)
    assert run(program(folder.path / "0.1.6" / "Prog.exe", "0.1.6", folder.path)) == 0
    assert target.read_bytes() == old and folder.is_bad("0.1.6") and up.take_result(folder)["back"]


@posix
def test_the_version_before_is_kept_when_the_step_fails(swap, monkeypatch):
    folder, target, run = swap
    folder.previous.mkdir()
    (folder.previous / "program.exe").write_text("0.1.4")
    folder.write(folder.previous / "about.json", {"file": "program.exe", "version": "0.1.4"})
    real = os.replace

    def held(a, b):
        if Path(b) == target:
            raise PermissionError(13, "held")
        real(a, b)

    monkeypatch.setattr(up.os, "replace", held)
    assert run(program(folder.path / "0.1.6" / "Prog.exe", "0.1.6", folder.path), reopen=False) == 3
    before, version = folder.previous_program()
    assert version == "0.1.4" and before.read_text() == "0.1.4"
    assert sorted(p.name for p in folder.previous.iterdir()) == ["about.json", "program.exe"]


@posix
def test_opened_and_closed_again_at_once_is_no_failure(swap):
    folder, target, run = swap
    new = folder.path / "0.1.6" / "Prog.exe"
    new.parent.mkdir()
    new.write_text("#!/bin/sh\nexit 0\n")
    new.chmod(0o755)
    assert run(new) == 0 and target.read_bytes() == new.read_bytes() and not folder.is_bad("0.1.6")


@posix
def test_a_folder_program_like_a_mac_app_changes_places(tmp_path):
    folder = up.Folder(tmp_path / "updates")
    folder.path.mkdir()

    def app(at, version):
        program(at / "Contents" / "MacOS" / "RRS", version, folder.path)
        (at / "Contents" / "link").symlink_to("MacOS/RRS")
        return at

    target, new = app(tmp_path / "Applications" / "RRS.app", "0.1.5"), app(folder.path / "0.1.6" / "app" / "RRS.app", "0.1.6")
    assert up.program_of(target).name == "RRS"
    up.replace(folder, target, new, "0.1.5")
    assert "0.1.6" in up.program_of(target).read_text() and (target / "Contents" / "link").is_symlink()
    before, version = folder.previous_program()
    assert before.suffix != ".app" and version == "0.1.5" and "0.1.5" in up.program_of(before).read_text()
    assert [p.name for p in target.parent.iterdir()] == ["RRS.app"]
    up.replace(folder, target, before, "0.1.6")  # and back
    assert "0.1.5" in up.program_of(target).read_text()
    assert folder.previous_program()[1] == "0.1.6"


@posix
def test_a_version_that_never_shows_its_window_goes_back_at_the_third_start(tmp_path, monkeypatch):
    folder = up.Folder(tmp_path / "updates")
    here = up.Install(up.PORTABLE, tmp_path / "p.exe", "linux-portable")
    folder.write(folder.trying, {"version": up.current_version(), "from": "0.0.9", "starts": 0})
    program(folder.previous / "program.exe", "0.0.9", folder.path)
    folder.write(folder.previous / "about.json", {"file": "program.exe", "version": "0.0.9"})
    calls = []
    monkeypatch.setattr(up, "launch", lambda *a, **k: calls.append(a))
    assert not up.starting(folder, here) and not up.starting(folder, here) and not up.starting(folder, here)
    assert up.read_json(folder.trying)["starts"] == 1  # double-clicks while it is still unpacking
    monkeypatch.setattr(up, "SLOW_START", 0)
    assert not up.starting(folder, here)
    assert up.starting(folder, here) and calls[0][3] == "0.0.9" and folder.is_bad(up.current_version())
    folder.write(folder.trying, {"version": up.current_version(), "starts": 1})
    up.up(folder)  # its window is there
    assert not folder.trying.exists() and not up.starting(folder, here)


def test_the_installer_is_started_silently(tmp_path, monkeypatch):
    folder = up.Folder(tmp_path / "updates")
    calls = []
    monkeypatch.setattr(up, "start", lambda cmd, **k: calls.append(cmd))
    up.launch(folder, up.Install(up.SETUP, tmp_path / "RRS.exe", "windows-setup"), tmp_path / "Setup.exe", "0.1.6", True)
    assert f"/TARGET={tmp_path / 'RRS.exe'}" in calls[0] and "/NOCLOSEAPPLICATIONS" in calls[0]
    assert "/VERYSILENT" in calls[0] and f"/WAITPID={os.getpid()}" in calls[0] and "/REOPEN=1" in calls[0]
    result = up.take_result(folder)  # still the old version afterwards: it was not installed
    assert result["version"] == "0.1.6" and not result["ok"]


def test_the_company_data_is_copied_before_an_update(tmp_path):
    assert up.backup_data(tmp_path, "0.1.6") is None
    (tmp_path / "mobile" / "certs").mkdir(parents=True)
    (tmp_path / "library.json").write_text("{}")
    (tmp_path / "mobile" / "mobile.json").write_text("{}")
    (tmp_path / "mobile" / "certs" / "ca.pem").write_text("x")
    for n in range(6, 11):
        kept = up.backup_data(tmp_path, f"0.1.{n}")
        os.utime(kept, (n, n))
    assert (kept / "library.json").exists() and (kept / "mobile" / "certs" / "ca.pem").exists()
    assert len(list((tmp_path / "backups").iterdir())) == up.KEEP_DATA_COPIES


def test_the_environment_of_the_packed_program_is_not_handed_on(monkeypatch, tmp_path):
    own = str(tmp_path / "_MEI1")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", own, raising=False)
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", "x")
    monkeypatch.setenv("PATH", os.pathsep.join([own, "/bin"]))
    monkeypatch.setenv("QT_PLUGIN_PATH", own + "/plugins")
    monkeypatch.setenv(up.TEST_FEED, "http://127.0.0.1:1/update.json")
    env = up.clean_env()
    assert env["PATH"] == "/bin" and "QT_PLUGIN_PATH" not in env and "_PYI_ARCHIVE_FILE" not in env
    assert up.TEST_FEED not in env and env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_self_check_makes_the_whole_program_without_touching_the_data(tmp_path):
    answer = tmp_path / "answer.json"
    env = {**os.environ, "PYTHONPATH": str(Path(up.__file__).parents[2]), "XDG_DATA_HOME": str(tmp_path / "data"),
           "XDG_CONFIG_HOME": str(tmp_path / "config")}
    done = subprocess.run([sys.executable, "-m", "partlist_studio", up.SELF_CHECK, str(answer)], env=env, timeout=120)
    assert done.returncode == 0 and json.loads(answer.read_text()) == {"ok": True, "version": up.__version__, "error": ""}
    assert not (tmp_path / "data").exists() and not (tmp_path / "config").exists()


# ---- the tools of the release ------------------------------------------------------------------------------------
def test_the_release_is_complete_also_when_a_mac_was_not_built(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import release_feed
    import stamp_version

    text = Path(up.__file__).parents[1].joinpath("__init__.py").read_text(encoding="utf-8")
    assert stamp_version.stamp(text, 361)[1] == "0.1.361" and '__version__ = "0.1.361"' in stamp_version.stamp(text, 361)[0]

    def build(run, version, platforms):
        folder = tmp_path / run
        for p in platforms:
            (folder / p).mkdir(parents=True)
            (folder / p / f"{p}.bin").write_bytes(f"{p} {version}".encode())
            release_feed.part(p, version, [folder / p / f"{p}.bin"], folder / p)
        return folder

    def feed(folder, tag, previous=None, get=None):
        return release_feed.feed(folder, tmp_path / f"out-{tag}", "RRSDUMP101/ST01-", tag, "c", "d", ["ก"], previous, get or release_feed.fetch)

    one = feed(build("1", "0.1.9", ["windows-portable", "macos-arm64"]), "v0.1.9")
    assert up.newer(one, "macos-arm64", "0.1.8").version == "0.1.9"

    def get(url, to):
        to.write_bytes((tmp_path / "out-v0.1.9" / url.rsplit("/", 1)[1]).read_bytes())

    two = feed(build("2", "0.1.10", ["windows-portable"]), "v0.1.10", one, get)
    assert two["version"] == "0.1.10" and up.newer(two, "windows-portable", "0.1.9").version == "0.1.10"
    assert up.newer(two, "macos-arm64", "0.1.9") is None  # nothing new for that one …
    assert two["platforms"]["macos-arm64"]["url"].endswith("/v0.1.10/macos-arm64.bin")  # … and its file is there
    assert (tmp_path / "out-v0.1.10" / "macos-arm64.bin").read_bytes() == b"macos-arm64 0.1.9"
    assert feed(tmp_path / "1", "v0.1.9x", two) is None  # an older run that ended later publishes nothing
    (tmp_path / "2" / "windows-portable" / "windows-portable.bin").write_bytes(b"changed")
    with pytest.raises(SystemExit):
        feed(tmp_path / "2", "v0.1.10y", one, get)
    notes = release_feed.notes_of((Path(__file__).resolve().parents[1] / "docs" / "WHATS_NEW.md").read_text(encoding="utf-8"))
    assert notes and all(notes)


# ---- the screens -----------------------------------------------------------------------------------------------------
@pytest.fixture
def window(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("RRS-Test")
    app.setApplicationName("UpdaterTest")
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    state = AppState(data_dir=tmp_path / "data")
    state.settings.q.clear()
    win = MainWindow(state)
    win.show()
    yield win
    win.state.dirty = False
    win.updates.stage = "source"
    win.close()
    state.settings.q.clear()


def until(test, seconds=20):
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, "waited too long"
        QApplication.processEvents()
        time.sleep(0.01)


@posix
def test_a_new_version_is_made_ready_and_installed_at_closing(window, feed, tmp_path, monkeypatch):
    u, bar = window.updates, window.update_bar
    assert not bar.isVisible() and "ซอร์สโค้ด" in u.text()
    exe = tmp_path / "app" / "p.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    folder = up.Folder(tmp_path / "updates")
    feed.publish("0.1.6", b"new program")
    tried, handed = [], []
    monkeypatch.setattr(up, "try_out", lambda staged, version, f: tried.append((staged.read_bytes(), version)))
    monkeypatch.setattr(up, "launch", lambda *a, **k: handed.append(a))
    u.use(folder, up.Install(up.PORTABLE, exe, "linux-portable"))
    u.check()
    until(lambda: u.stage == "ready" or u.stage == "error")
    assert tried == [(b"new program", "0.1.6")] and bar.isVisible() and "0.1.6" in bar.label.text(), u.text()
    assert "0.1.6" in window.foot.text() and not bar.page.isVisible() and bar.news.isVisible()
    card = window.pages["settings"]
    assert "0.1.6" in "".join(w.text() for w in card.findChildren(type(bar.label)))
    # Auto-key is typing: neither the button nor the close button of the window ends the program
    from PySide6.QtWidgets import QMessageBox, QWidget

    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))
    bot = QWidget(window)
    bot.setObjectName("ExpressBotDialog")
    bot.worker = object()
    u.go()
    assert not window.close() and window.isVisible() and len(said) == 2 and "Express" in said[0] and not handed
    bot.worker = None
    window.state.dirty = True  # unsaved work: the person keeps the program open
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
    u.go()
    assert window.isVisible() and not handed and not u._reopen
    window.state.dirty = False
    window.state.save_library()
    u.go()
    assert not window.isVisible() and handed[0][3:5] == ("0.1.6", True)
    assert (tmp_path / "data" / "backups" / "before-0.1.6" / "library.json").exists()


@posix
def test_switched_off_it_only_tells(window, feed, tmp_path, monkeypatch):
    u = window.updates
    exe = tmp_path / "app" / "p.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    feed.publish("0.1.6", b"new program")
    handed = []
    monkeypatch.setattr(up, "try_out", lambda *a: None)
    monkeypatch.setattr(up, "launch", lambda *a, **k: handed.append(a))
    u.use(up.Folder(tmp_path / "updates"), up.Install(up.PORTABLE, exe, "linux-portable"))
    u.set_auto(False)
    u.check()
    until(lambda: u.stage == "found")
    assert window.update_bar.isVisible() and not (tmp_path / "updates" / "0.1.6").exists()
    window.update_bar.away.click()
    assert not window.update_bar.isVisible()
    monkeypatch.setattr(up, "why_not", lambda install: "เขียนไม่ได้")
    window.update_bar._away = ""
    window.update_bar.refresh()
    assert window.update_bar.page.isVisible() and not window.update_bar.now.isVisible()
    window.close()
    assert not handed


def test_what_became_of_an_update_is_said_once(window, tmp_path):
    folder = up.Folder(tmp_path / "updates")
    folder.write(folder.result, {"ok": False, "version": "0.1.6", "from": "0.1.5", "back": True, "why": "เปิดไม่ขึ้น"})
    u = window.updates
    u.folder, u.install = folder, up.Install(up.PORTABLE, tmp_path / "p.exe", "linux-portable")
    u._came_up()
    window.update_bar.refresh()
    assert window.update_bar.isVisible() and "เปิดไม่ขึ้น" in window.update_bar.label.text()
    until(lambda: folder.healthy.exists())
    assert not folder.result.exists()


@posix
def test_only_looking_installs_nothing(window, feed, tmp_path, monkeypatch):
    """A version that did not work here, or automatic updates switched off: the menu and the button only show it."""
    exe = tmp_path / "app" / "p.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    feed.publish("0.1.6", b"new program")
    monkeypatch.setattr(up, "try_out", lambda *a: None)
    folder, u = up.Folder(tmp_path / "updates"), window.updates
    folder.mark_bad("0.1.6")
    u.use(folder, up.Install(up.PORTABLE, exe, "linux-portable"))
    window.show_updates()
    until(lambda: not u.busy)
    assert u.stage == "latest"
    u.check(True)
    until(lambda: not u.busy)
    assert u.stage == "found" and "มีปัญหา" in u.text()
    u.set_auto(False)
    u.set_auto(True)
    assert u.stage == "found"
    u.set_auto(False)
    folder.bad.unlink()
    u.check(True)
    until(lambda: not u.busy)
    assert u.stage == "found"
    monkeypatch.setattr(up, "download", lambda *a, **k: (_ for _ in ()).throw(up.UpdateError("เน็ตหลุด")))
    window.update_bar.now.click()  # wanted: from now on the bar says how it goes, also when it fails
    assert window.update_bar.isVisible()
    until(lambda: u.stage == "error")
    assert "เน็ตหลุด" in window.update_bar.label.text() and window.update_bar.now.isVisible()


@posix
def test_the_program_comes_back_when_the_hand_over_fails(window, feed, tmp_path, monkeypatch):
    exe = tmp_path / "app" / "p.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    feed.publish("0.1.6", b"new program")
    monkeypatch.setattr(up, "try_out", lambda *a: None)
    opened = []
    monkeypatch.setattr(up, "open_program", lambda target, args: opened.append(target))
    monkeypatch.setattr(up, "backup_data", lambda *a: (_ for _ in ()).throw(OSError(28, "disk full")))
    folder, u = up.Folder(tmp_path / "updates"), window.updates
    u.use(folder, up.Install(up.PORTABLE, exe, "linux-portable"))
    u.check()
    until(lambda: u.stage == "ready")
    u.go()
    assert opened == [exe] and "disk full" in up.take_result(folder)["why"]
    assert up.read_json(folder.healthy)["version"] == "0.1.5"  # closed before the 3 seconds: its window was there all the same


@posix
def test_a_program_that_was_opened_under_its_real_path_is_found(tmp_path):
    """macOS 'open' starts /var/x as /private/var/x: it was taken for closed, and stayed open beside the new one."""
    real, link = tmp_path / "จริง ๆ", tmp_path / "link"
    real.mkdir()
    link.symlink_to(real)
    (real / "Program A").touch()
    # a shell under that name (a copy of 'sleep' does not run everywhere: it may be one program for many commands)
    proc = subprocess.Popen([str(real / "Program A"), "-c", "read x"], executable="/bin/sh", stdin=subprocess.PIPE)
    try:
        for target in (link / "Program A", real / "Program A"):
            assert up.running(target) == [proc.pid] and up.in_use(target, [])
        assert up.running(link / "Another program") == []
    finally:
        proc.kill()
        proc.communicate()
    assert up.running(link / "Program A") == []
