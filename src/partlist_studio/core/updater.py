"""The program updates itself: every build that passed its tests is a GitHub Release with an update.json; the program
reads it, downloads the new file for this computer, checks it, and puts it in its own place when it is closed.

How one update goes (Windows Portable and macOS):
  check()     update.json of the latest release: is there a higher version for this computer?
  download()  the file, straight to the disk, going on where it stopped; its size and sha256 must be right
  stage()     macOS: unpack the .app, check its signature. Then the new program is started once without a window
              (--self-check): a build that cannot run on this computer is never installed
  launch()    the program closes: the NEW program is started as a helper (--apply-update job.json)
  apply()     the helper: waits until the old program has really ended (it reads modules out of its own file for as long
              as it runs), keeps the old file, puts the new one in its place in one step, starts it and waits until its
              window is up. A new program that does not come up is taken out again and the old one is started.

The installed Windows program (Setup) is updated by its own installer, started silently.

No Qt in here: the helper has no window, and the tests run it without one."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .. import __version__
from . import tunnel
from .fileio import atomic_write_text

REPO = "rrsdump101/st01-"
FEED = f"https://github.com/{REPO}/releases/latest/download/update.json"
FILES = f"https://github.com/{REPO}/releases/download/"
PAGE = f"https://github.com/{REPO}/releases/latest"
SCHEMA = 1

PORTABLE, SETUP, MAC = "portable", "setup", "mac"
SELF_CHECK, APPLY = "--self-check", "--apply-update"
# tests/tools only: another update.json, which must be on this computer (http://127.0.0.1…), and what version we say we are
TEST_FEED, TEST_VERSION, TEST_GO, OFF = ("PARTLIST_UPDATE_TEST", "PARTLIST_UPDATE_TEST_VERSION", "PARTLIST_UPDATE_TEST_GO",
                                         "PARTLIST_NO_UPDATE")

CHECK_SECONDS = 240  # the new program unpacks itself and is looked at by the antivirus the first time
CLOSE_SECONDS = 300  # the old program may still finish a job after its window is gone
HEALTHY_SECONDS = 300
KEEP_DATA_COPIES = 3
SLOW_START = 120  # so long may a start take: another double-click meanwhile is no failed start
OPEN_ELSEWHERE = "โปรแกรมยังเปิดอยู่อีกหน้าต่างหนึ่ง – ปิดให้หมดก่อน แล้วลองอีกครั้ง"


class UpdateError(Exception):
    """Why an update did not go through, in words for the person at the computer."""


# ---- versions ----------------------------------------------------------------------------------------------
def version_key(text: str) -> tuple[int, ...]:
    """(0, 1, 361) of '0.1.361' or 'v0.1.361'; () when it is no version."""
    found = re.fullmatch(r"v?(\d+(?:\.\d+)*)", str(text or "").strip())
    return tuple(int(n) for n in found.group(1).split(".")) if found else ()


def test_feed() -> str:
    """The update.json of a test, only when it is on this computer."""
    url = os.environ.get(TEST_FEED, "")
    parts = urlsplit(url)
    return url if parts.scheme == "http" and parts.hostname == "127.0.0.1" else ""


def current_version() -> str:
    return (os.environ.get(TEST_VERSION) if test_feed() else "") or __version__


# ---- this copy of the program --------------------------------------------------------------------------------
@dataclass
class Install:
    kind: str  # PORTABLE / SETUP / MAC
    target: Path  # the .exe, or the .app folder
    platform: str  # its key in update.json

    @property
    def program(self) -> Path:
        return program_of(self.target)


def program_of(target: Path) -> Path:
    """The file to run: the .exe itself, or the program inside a .app folder."""
    folder = target / "Contents" / "MacOS"
    if not folder.is_dir():
        return target
    files = sorted(p for p in folder.iterdir() if p.is_file())
    named = [p for p in files if p.name == target.stem]
    return (named or files or [target])[0]


def this_install(executable: str | None = None, meipass: str | None = None, system: str | None = None) -> Install | None:
    """How this program is installed; None when it runs from the source code."""
    if executable is None:
        if not getattr(sys, "frozen", False):
            return None
        executable, meipass = sys.executable, getattr(sys, "_MEIPASS", "")
    system = system or sys.platform
    exe = Path(executable)
    if system == "darwin":
        app = next((p for p in exe.parents if p.suffix == ".app"), None)
        if app is None:
            return None
        arm = platform.machine().lower() in ("arm64", "aarch64")
        return Install(MAC, app, "macos-arm64" if arm else "macos-x64")
    onefile = Path(meipass or "").name.startswith("_MEI")
    if system.startswith("win"):
        return Install(PORTABLE, exe, "windows-portable") if onefile else Install(SETUP, exe, "windows-setup")
    return Install(PORTABLE, exe, "linux-portable") if onefile else None  # Linux: only our own tests


def why_not(install: Install) -> str:
    """Why this copy cannot replace itself ('' = it can)."""
    target = install.target
    if install.kind == MAC:
        if "/AppTranslocation/" in str(target) or _read_only_disk(target):
            return ("โปรแกรมเปิดจากที่ชั่วคราว (ไฟล์ .dmg หรือโฟลเดอร์ดาวน์โหลด) จึงอัปเดตเองไม่ได้ – "
                    "ปิดโปรแกรม ลากไปไว้ใน Applications แล้วเปิดจากที่นั่น")
        if not (os.access(target, os.W_OK) and os.access(target.parent, os.W_OK)):
            return "บัญชีผู้ใช้นี้แก้โปรแกรมใน Applications ไม่ได้ – ให้ผู้ดูแลเครื่องลงรุ่นใหม่ให้"
        return ""
    if install.kind == SETUP and not any(target.parent.glob("unins*.exe")):  # the plain folder: Setup would put a second one elsewhere
        return "โปรแกรมแบบโฟลเดอร์อัปเดตเองไม่ได้ – ใช้ไฟล์ Portable หรือ Setup จากหน้าดาวน์โหลดแทน"
    if install.kind == PORTABLE and _inside(target, Path(tempfile.gettempdir())) and not test_feed():
        return "โปรแกรมเปิดจากในไฟล์ zip จึงอัปเดตเองไม่ได้ – แตกไฟล์ .exe ออกมาไว้ในโฟลเดอร์ก่อน แล้วเปิดจากที่นั่น"
    if not _can_write(target.parent) or not target.stat().st_mode & stat.S_IWRITE:
        return f"โฟลเดอร์ของโปรแกรมเขียนไม่ได้ ({target.parent}) – ย้ายไฟล์โปรแกรมไปโฟลเดอร์อื่น หรือให้ผู้ดูแลเครื่องลงรุ่นใหม่ให้"
    return ""


def _inside(path: Path, folder: Path) -> bool:
    try:
        return Path(os.path.realpath(path)).is_relative_to(os.path.realpath(folder))
    except (OSError, ValueError):
        return False


def _read_only_disk(path: Path) -> bool:
    try:
        return bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    except (OSError, AttributeError):
        return False


def _can_write(folder: Path) -> bool:
    """Really tried: os.access() says yes to every folder on Windows."""
    try:
        fd, name = tempfile.mkstemp(prefix=".rrs-", dir=folder)
    except OSError:
        return False
    os.close(fd)
    with contextlib.suppress(OSError):
        os.unlink(name)
    return True


# ---- is there a new version? ---------------------------------------------------------------------------------
@dataclass
class Update:
    version: str
    url: str
    size: int
    sha256: str
    notes: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return urlsplit(self.url).path.rsplit("/", 1)[-1]


def check(platform_key: str, opener=None, current: str = "") -> Update | None:
    """The newer version for this computer, or None. UpdateError when it could not be asked."""
    feed = test_feed() or FEED
    try:
        with (opener or tunnel.url_opener())(feed, timeout=30) as resp:
            data = json.loads(resp.read(1_000_000).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # nothing published (or the repository was made private)
            return None
        raise UpdateError(tunnel.describe_error(e)) from e
    except ValueError as e:
        raise UpdateError("อ่านข้อมูลรุ่นใหม่ไม่ได้ – ลองอีกครั้งภายหลัง") from e
    except Exception as e:  # noqa: BLE001 - offline, blocked, a bad certificate …
        raise UpdateError(tunnel.describe_error(e)) from e
    return newer(data, platform_key, current or current_version())


def newer(data, platform_key: str, current: str) -> Update | None:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None  # written for another program version: people download that one themselves
    entry = (data.get("platforms") or {}).get(platform_key)
    if not isinstance(entry, dict) or version_key(entry.get("version", "")) <= version_key(current):
        return None  # never an older one
    url, sha = str(entry.get("url", "")), str(entry.get("sha256", "")).lower()
    try:
        size = int(entry.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if test_feed():
        ours = url.startswith(test_feed().rsplit("/", 1)[0] + "/")
    else:
        ours = url.lower().startswith(FILES)  # GitHub writes the owner in capitals
    if not ours or ".." in url or not re.fullmatch(r"[0-9a-f]{64}", sha) or size <= 0 \
            or not re.fullmatch(r"[\w.-]+", url.rsplit("/", 1)[-1], re.ASCII):
        raise UpdateError("ข้อมูลรุ่นใหม่ไม่ถูกต้อง จึงไม่ดาวน์โหลด")
    notes = data.get("notes")
    return Update(str(entry["version"]).lstrip("v"), url, size, sha,
                  [str(n) for n in notes if str(n).strip()][:20] if isinstance(notes, list) else [])


# ---- downloading ---------------------------------------------------------------------------------------------
def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _right(path: Path, update: Update) -> bool:
    return path.is_file() and path.stat().st_size == update.size and sha256_of(path) == update.sha256


def _open_from(url: str, start: int):
    req = urllib.request.Request(url, headers={"Range": f"bytes={start}-"} if start else {})
    return urllib.request.urlopen(req, timeout=60, context=tunnel.ssl_context())


def download(update: Update, folder: Path, progress=None, stopped=lambda: False, opener=None, tries: int = 4) -> Path:
    """The file of the new version in folder; progress(bytes, total). A stopped download goes on where it was."""
    folder.mkdir(parents=True, exist_ok=True)
    done = folder / update.name
    if _right(done, update):
        return done
    if shutil.disk_usage(folder).free < update.size * 4:  # the file, unpacked, next to the program, the old one
        raise UpdateError(f"ที่ว่างในเครื่องไม่พอ – ต้องการอย่างน้อย {update.size * 4 / 1e6:,.0f} MB")
    part = folder / (update.name + ".part")
    problem = ""
    for attempt in range(tries):
        if attempt:
            time.sleep(min(2 * attempt, 6) if opener is None else 0)
        start = part.stat().st_size if part.exists() else 0
        if start >= update.size:
            part.unlink()
            start = 0
        try:
            with (opener or _open_from)(update.url, start) as resp:
                if start and getattr(resp, "status", 200) != 206:
                    start = 0  # it began again from the first byte
                with open(part, "ab" if start else "wb") as fh:
                    while block := resp.read(256 * 1024):
                        if stopped():
                            raise UpdateError("หยุดดาวน์โหลดแล้ว")
                        fh.write(block)
                        if fh.tell() > update.size:
                            break
                        if progress:
                            progress(fh.tell(), update.size)
        except UpdateError:
            raise
        except Exception as e:  # noqa: BLE001 - the line was cut: go on from here
            problem = tunnel.describe_error(e)
            continue
        if part.stat().st_size < update.size:
            problem = "ดาวน์โหลดไม่ครบ"
            continue
        if _right(part, update):
            os.replace(part, done)
            return done
        part.unlink()  # not the file that was tested: from the start
        problem = "ไฟล์ที่ดาวน์โหลดไม่ตรงกับต้นฉบับ"
    raise UpdateError(f"ดาวน์โหลดรุ่นใหม่ไม่สำเร็จ: {problem}")


# ---- making it ready -------------------------------------------------------------------------------------------
def stage(update: Update, install: Install, file: Path) -> Path:
    """What will be put in place of the program: the .exe / Setup itself, or the unpacked .app."""
    if install.kind != MAC:
        file.chmod(0o755)
        return file
    folder = file.parent / "app"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    # ditto, not zipfile: the links and the "may run" marks inside the .app must stay
    _tool(["/usr/bin/ditto", "-x", "-k", str(file), str(folder)], "แตกไฟล์รุ่นใหม่ไม่ได้")
    app = next(iter(sorted(folder.glob("*.app"))), None)
    if app is None:
        raise UpdateError("ในไฟล์รุ่นใหม่ไม่มีโปรแกรม")
    subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", str(app)], capture_output=True, check=False)
    if Path("/usr/bin/codesign").exists():
        _tool(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], "ลายเซ็นของรุ่นใหม่ไม่ถูกต้อง")
    return app


def _tool(cmd: list[str], problem: str) -> None:
    try:
        done = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        raise UpdateError(f"{problem} ({e})") from e
    if done.returncode:
        raise UpdateError(f"{problem} ({done.stderr.decode('utf-8', 'replace').strip()[-200:]})")


def try_out(staged: Path, version: str, folder: Path, seconds: float = CHECK_SECONDS) -> None:
    """Start the new program once without a window; UpdateError when it does not say that it works."""
    answer = folder / "self-check.json"
    answer.unlink(missing_ok=True)
    proc = start([str(program_of(staged)), SELF_CHECK, str(answer)], keep_test=False)
    try:
        code = proc.wait(seconds)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
        raise UpdateError("รุ่นใหม่เปิดทดสอบบนเครื่องนี้ไม่ผ่าน (ไม่ตอบ) จึงไม่ติดตั้ง") from None
    said = read_json(answer)
    if code or not said.get("ok"):
        raise UpdateError(f"รุ่นใหม่เปิดทดสอบบนเครื่องนี้ไม่ผ่าน จึงไม่ติดตั้ง ({said.get('error') or code})")
    if said.get("version") != version:
        raise UpdateError(f"ไฟล์ที่ได้เป็นรุ่น {said.get('version')} ไม่ใช่ {version} จึงไม่ติดตั้ง")


# ---- starting programs from a packed program ---------------------------------------------------------------------
def clean_env(keep_test: bool = False) -> dict[str, str]:
    """The environment for a program that does not belong to this one: without what PyInstaller put there for us."""
    own = getattr(sys, "_MEIPASS", "") if getattr(sys, "frozen", False) else ""
    env = {}
    for k, v in os.environ.items():
        if k.startswith(("_PYI_", "_MEIPASS", "DYLD_")) or k.endswith("_ORIG") and k.startswith("LD_"):
            continue
        if not keep_test and k.startswith("PARTLIST_UPDATE_TEST"):
            continue
        if own and own in v:  # PATH, QT_PLUGIN_PATH …: our unpacked folder is gone in a moment
            v = os.pathsep.join(x for x in v.split(os.pathsep) if own not in x)
            if not v:
                continue
        env[k] = v
    if os.environ.get("LD_LIBRARY_PATH_ORIG"):
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH_ORIG"]
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


@contextlib.contextmanager
def _own_dlls_hidden():
    """Windows: a program started from here looks for its DLLs in our unpacked folder first; not while this lasts."""
    if not (sys.platform == "win32" and getattr(sys, "frozen", False)):
        yield
        return
    kernel = ctypes.windll.kernel32
    kernel.SetDllDirectoryW(None)
    try:
        yield
    finally:
        kernel.SetDllDirectoryW(ctypes.c_wchar_p(sys._MEIPASS))


def start(cmd: list[str], detached: bool = False, keep_test: bool = False, cwd: str | None = None) -> subprocess.Popen:
    """Start another program; detached: it goes on when this one ends."""
    kw: dict = {"env": clean_env(keep_test), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL, "close_fds": True, "cwd": cwd or str(Path(cmd[0]).parent)}
    with _own_dlls_hidden():
        if sys.platform != "win32":
            return subprocess.Popen(cmd, start_new_session=True, **kw)
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | (subprocess.DETACHED_PROCESS if detached else subprocess.CREATE_NO_WINDOW)
        if detached:
            with contextlib.suppress(OSError):  # not allowed in every job: then without
                return subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
        return subprocess.Popen(cmd, creationflags=flags, **kw)


def kill_tree(pid: int) -> None:
    """A packed .exe is two processes: both must go."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, stdin=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        return
    with contextlib.suppress(OSError):
        os.killpg(pid, 9)  # start() made it the first of its own group


def own_pids() -> list[int]:
    """This program: itself, and the starter of a one-file program (it ends last)."""
    pids = [os.getpid()]
    if getattr(sys, "frozen", False) and Path(getattr(sys, "_MEIPASS", "")).name.startswith("_MEI"):
        pids.append(os.getppid())
    return pids


# ---- the small files the old program, the helper and the new program leave for each other -----------------------------
def read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class Folder:
    """The updates/ folder of this computer."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.job = self.path / "job.json"
        self.healthy = self.path / "healthy.json"  # written by a program whose window is up
        self.result = self.path / "result.json"  # what became of the last update, shown once
        self.trying = self.path / "trying.json"  # a new version that has not shown its window yet
        self.bad = self.path / "bad.json"  # versions that did not work here
        self.previous = self.path / "previous"  # the version before this one
        self.lock = self.path / "apply.lock"
        self.log_file = self.path / "update.log"

    def of(self, update: Update) -> Path:
        return self.path / update.version

    def write(self, file: Path, data: dict) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        atomic_write_text(file, json.dumps(data, ensure_ascii=False, indent=1))

    def log(self, text: str) -> None:
        with contextlib.suppress(OSError):
            self.path.mkdir(parents=True, exist_ok=True)
            if self.log_file.exists() and self.log_file.stat().st_size > 200_000:
                os.replace(self.log_file, self.log_file.with_suffix(".old.log"))
            with open(self.log_file, "a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")

    def is_bad(self, version: str) -> bool:
        return version in (read_json(self.bad).get("versions") or [])

    def mark_bad(self, version: str) -> None:
        versions = [v for v in read_json(self.bad).get("versions") or [] if v != version]
        self.write(self.bad, {"versions": [*versions, version][-20:]})

    def previous_program(self) -> tuple[Path, str] | None:
        """(the program before this one, its version) - to go back to."""
        info = read_json(self.previous / "about.json")
        file = self.previous / str(info.get("file") or "?")
        return (file, str(info.get("version", ""))) if info.get("file") and file.exists() else None

    def hold(self):
        """The lock of the one helper that may work here: an open file, None when another helper has it. The system lets go
        of it when a helper is killed or the power fails; the file that is left behind then counts for nothing."""
        self.path.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock, "a+b")  # noqa: SIM115 - kept open for as long as the helper works
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return None
        return fh

    def let_go(self, fh) -> None:
        fh.close()
        with contextlib.suppress(OSError):
            self.lock.unlink()

    def helper_at_work(self) -> bool:
        if not self.lock.exists():
            return False
        try:
            fh = self.hold()
        except OSError:
            return True
        if fh is None:
            return True
        self.let_go(fh)
        return False

    def tidy(self, keep: str = "") -> None:
        """Remove the downloads of versions that are in place or no longer wanted."""
        if self.helper_at_work():
            return
        for p in self.path.iterdir() if self.path.is_dir() else ():
            if p.is_dir() and version_key(p.name) and p.name != keep:
                shutil.rmtree(p, ignore_errors=True)


def backup_data(data_dir: Path, version: str) -> Path | None:
    """The company data as it is before the new version opens it: backups/before-<version>/."""
    wanted = [data_dir / "library.json", data_dir / "users.json", data_dir / "google_token.json",
              data_dir / "mobile" / "mobile.json"]
    certs = data_dir / "mobile" / "certs"
    if not any(p.is_file() for p in wanted):
        return None
    root = data_dir / "backups"
    target = root / f"before-{version}"
    for src in [*wanted, *(certs.iterdir() if certs.is_dir() else ())]:
        if src.is_file():
            to = target / src.relative_to(data_dir)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, to)
    copies = sorted((p for p in root.glob("before-*") if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in copies[:-KEEP_DATA_COPIES]:
        if old != target:
            shutil.rmtree(old, ignore_errors=True)
    return target


# ---- handing over to the helper ----------------------------------------------------------------------------------------
def launch(folder: Folder, install: Install, staged: Path, version: str, reopen: bool, args: list[str] | None = None,
           sha256: str = "") -> None:
    """Called as the last thing the closing program does: the helper takes over once it has ended."""
    if install.kind == SETUP:
        # it waits for this process and for every other window of the program (TARGET), and closes none by itself
        cmd = [str(staged), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/NOCLOSEAPPLICATIONS",
               f"/WAITPID={os.getpid()}", f"/TARGET={install.target}", f"/REOPEN={int(reopen)}", f"/LOG={folder.path / 'setup.log'}"]
        folder.write(folder.trying, {"version": version, "from": current_version(), "starts": 0, "setup": True})
        folder.log(f"setup {version} reopen={reopen}")
        start(cmd, detached=True)
        return
    job = {"kind": install.kind, "target": str(install.target), "staged": str(staged), "version": version,
           "from": current_version(), "sha256": sha256, "pids": own_pids(), "reopen": reopen, "args": args or [],
           "folder": str(folder.path)}
    folder.write(folder.job, job)
    folder.log(f"handing over to {version} reopen={reopen}")
    start([str(program_of(staged)), APPLY, str(folder.job)], detached=True)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def session_ending() -> bool:
    """Windows is being shut down: nothing is started any more, it would be killed half way."""
    try:
        return sys.platform == "win32" and bool(ctypes.windll.user32.GetSystemMetrics(0x2000))
    except (AttributeError, OSError):
        return False


def in_use(target: Path, pids: list[int]) -> bool:
    """A copy of the program is still running from there."""
    if sys.platform == "win32":  # the file of a running program cannot be opened for writing (a rename would work!)
        try:
            with open(target, "r+b"):
                return False
        except FileNotFoundError:
            return False
        except OSError:
            return True
    return any(alive(p) for p in pids) or bool(running(target))


def running(target: Path) -> list[int]:
    """macOS / Linux: the processes started from target, without this one."""
    # 'open' starts it under the real path: /private/var/... for /var/..., the folder behind a link
    program = program_of(target)
    names = {unicodedata.normalize("NFC", str(p)) for p in (program, os.path.realpath(program))}
    # a program opened from the Dock has no language set, and ps then writes Thai letters as codes
    env = {**os.environ, "LC_ALL": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"}
    try:
        out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, timeout=20, env=env).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in unicodedata.normalize("NFC", out).splitlines():
        pid, _, args = line.strip().partition(" ")
        if pid.isdigit() and int(pid) not in (os.getpid(), os.getppid()) \
                and any(args.strip() == name or args.strip().startswith(name + " ") for name in names):
            found.append(int(pid))
    return found


def _again(action, seconds: float = 30.0):
    """Do it, and again for a while when the file is held for a moment (antivirus)."""
    end = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() > end:
                raise
            time.sleep(0.4)


# ---- the helper: putting the new program in its place ----------------------------------------------------------------------
def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink()


def _swap_folders(new: Path, target: Path) -> None:
    """macOS: new and target change places in one step; where the disk cannot, in two."""
    if sys.platform == "darwin":
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes, rename.restype = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint], ctypes.c_int
        if rename(os.fsencode(new), os.fsencode(target), 2) == 0:  # RENAME_SWAP
            return
        code = ctypes.get_errno()
        if code in (1, 13):  # App Management / no right to this folder
            raise PermissionError(code, os.strerror(code), str(target))
    aside = new.with_name(new.name + ".old")
    _remove(aside)
    os.rename(target, aside)
    try:
        os.rename(new, target)
    except OSError:
        os.rename(aside, target)
        raise
    os.rename(aside, new)


class StillRunning(UpdateError):
    """Somebody opened the program again meanwhile."""


def _to_disk(path: Path) -> None:
    """Really written, before it takes the place of something: a power cut must not leave a file full of nothing."""
    with open(path, "r+b") as fh:
        os.fsync(fh.fileno())


def replace(folder: Folder, target: Path, staged: Path, old_version: str, sha256: str = "", free=None) -> None:
    """staged is copied next to target and takes its place in one step; the old program goes to updates/previous/.
    free() is asked again right before the step: macOS would let us take a program away under a person who works in it."""
    near = target.with_name(f".{target.stem}.new{target.suffix}")
    folder.previous.mkdir(parents=True, exist_ok=True)
    about = folder.previous / "about.json"
    _remove(near)
    if staged.is_dir():
        try:
            _copy_folder(staged, near)
            os.utime(near)  # Finder and the Dock look again
            os.sync()
            if free is not None and not free():
                raise StillRunning(OPEN_ELSEWHERE)
            _swap_folders(near, target)
            keep = folder.previous / f"{target.stem}.old"  # not .app: macOS must not offer it as a second program
            _remove(about)
            _remove(keep)  # also when it is where staged came from (going back): it has been copied
            try:
                os.rename(near, keep)
            except OSError:  # another disk
                _copy_folder(near, keep)
            folder.write(about, {"file": keep.name, "version": old_version})
        finally:
            _remove(near)
        return
    keep = folder.previous / f"program{target.suffix}"
    coming = folder.previous / f"program.new{target.suffix}"  # until the step is done, previous/ stays as it was
    try:
        shutil.copyfile(staged, near)
        near.chmod(0o755)
        if sha256 and sha256_of(near) != sha256:
            raise UpdateError("ไฟล์รุ่นใหม่เสียหายระหว่างคัดลอก")
        _to_disk(near)
        there = target.exists()  # not when the antivirus has taken it away
        if there:
            _again(lambda: shutil.copyfile(target, coming))
            coming.chmod(0o755)
            _to_disk(coming)
        _again(lambda: os.replace(near, target))
        if there:
            _remove(about)
            _again(lambda: os.replace(coming, keep))
            folder.write(about, {"file": keep.name, "version": old_version})
    finally:
        _remove(near)
        _remove(coming)


def _copy_folder(src: Path, dst: Path) -> None:
    if sys.platform == "darwin":
        _tool(["/usr/bin/ditto", str(src), str(dst)], "คัดลอกโปรแกรมไม่ได้")
    else:
        shutil.copytree(src, dst, symlinks=True)


def open_program(target: Path, args: list[str]) -> subprocess.Popen | None:
    """Start the program for the person. macOS: through 'open', so that it is its own program for the questions of macOS."""
    if sys.platform == "darwin" and target.suffix == ".app":
        done = subprocess.run(["/usr/bin/open", "-n", str(target), *(["--args", *args] if args else [])],
                              env=clean_env(), capture_output=True, check=False)
        if done.returncode == 0:
            return None
    return start([str(program_of(target)), *args], detached=True)


def wait_healthy(folder: Folder, target: Path, version: str, proc: subprocess.Popen | None, seconds: float) -> bool:
    """The new program wrote that its window is up."""
    end = time.monotonic() + seconds
    grace = time.monotonic() + 20  # 'open' needs a moment before the program is there
    while time.monotonic() < end:
        if read_json(folder.healthy).get("version") == version:
            return True
        if proc is not None and proc.poll() is not None:
            time.sleep(1)  # 0: it was opened and closed again by the person
            return proc.poll() == 0 or read_json(folder.healthy).get("version") == version
        if proc is None and time.monotonic() > grace and not running(target):
            return False
        time.sleep(0.5)
    return False


def _stop(target: Path, proc: subprocess.Popen | None) -> None:
    if proc is not None:
        kill_tree(proc.pid)
    if sys.platform != "win32":
        for pid in running(target):
            with contextlib.suppress(OSError):
                os.kill(pid, 9)
    end = time.monotonic() + 30
    while in_use(target, []) and time.monotonic() < end:
        time.sleep(0.5)


def apply(job_file: str | Path, close_seconds: float = CLOSE_SECONDS, healthy_seconds: float = HEALTHY_SECONDS) -> int:
    """--apply-update: runs in the NEW program, from the updates/ folder. 0 = the new version is in place."""
    job = read_json(Path(job_file))
    if not job.get("target") or not job.get("staged") or not job.get("folder"):
        return 2
    folder = Folder(job["folder"])
    target, staged = Path(job["target"]), Path(job["staged"])
    version, old = str(job.get("version", "")), str(job.get("from", ""))
    reopen, args = bool(job.get("reopen")), [str(a) for a in job.get("args") or []]

    def not_done(why: str) -> None:  # the program stays as it is; whoever waits for it gets it back, and is told
        with contextlib.suppress(OSError):
            folder.write(folder.result, {"ok": False, "version": version, "from": old, "why": why})
        _open(folder, target, args)

    try:
        lock = folder.hold()
    except OSError as e:
        folder.log(f"no lock: {e}")
        if reopen:
            not_done(_why(e))
        return 5
    if lock is None:
        folder.log("another helper is at work")
        return 5

    def free(pids=()) -> bool:
        end = time.monotonic() + close_seconds
        while in_use(target, list(pids)):
            if time.monotonic() > end:
                return False
            time.sleep(0.4)
        return True

    try:
        if not free(job.get("pids") or []):
            folder.log("the old program is still running: at the next closing")
            if reopen:
                not_done(OPEN_ELSEWHERE)
            return 4
        try:
            replace(folder, target, staged, old, str(job.get("sha256") or ""), free)
        except StillRunning:
            folder.log("the program was opened again: at the next closing")
            return 4
        except (OSError, UpdateError, shutil.Error) as e:
            folder.log(f"not replaced: {type(e).__name__} {e}")
            folder.write(folder.result, {"ok": False, "version": version, "from": old, "why": _why(e)})
            if reopen:
                _open(folder, target, args)
            return 3
        folder.log(f"{version} is in place")
        folder.healthy.unlink(missing_ok=True)
        folder.write(folder.result, {"ok": True, "version": version, "from": old})
        folder.write(folder.trying, {"version": version, "from": old, "starts": 0})
        if not reopen:
            return 0
        proc = None
        try:  # the antivirus may take the new file away now, or not let it start
            proc = open_program(target, args)
            came = wait_healthy(folder, target, version, proc, healthy_seconds)
        except OSError as e:
            folder.log(f"{version} cannot be started: {type(e).__name__} {e}")
            came = False
        if came:
            folder.log(f"{version} is up")
            return 0
        folder.log(f"{version} did not come up: back to {old}")
        _stop(target, proc)
        return 0 if _go_back(folder, target, version, old, args, free) else 6
    finally:
        folder.let_go(lock)


def _open(folder: Folder, target: Path, args: list[str]) -> None:
    try:
        open_program(target, args)
    except OSError as e:
        folder.log(f"cannot be started: {type(e).__name__} {e}")


def _go_back(folder: Folder, target: Path, version: str, old: str, args: list[str], free=None) -> bool:
    before = folder.previous_program()
    folder.mark_bad(version)
    folder.trying.unlink(missing_ok=True)
    if before is None:
        return False
    try:
        replace(folder, target, before[0], version, free=free)
    except (OSError, UpdateError, shutil.Error) as e:
        folder.log(f"could not go back: {type(e).__name__} {e}")
        folder.write(folder.result, {"ok": False, "version": version, "from": old, "why": _why(e)})
        return False
    _remove(folder.previous)  # what is there now is the version that does not work
    folder.write(folder.result, {"ok": False, "version": version, "from": old, "back": True,
                                 "why": "รุ่นใหม่เปิดบนเครื่องนี้ไม่ขึ้น จึงกลับมาใช้รุ่นเดิมให้แล้ว"})
    _open(folder, target, args)
    return True


def _why(e: BaseException) -> str:
    if isinstance(e, UpdateError):
        return str(e)
    if isinstance(e, PermissionError):
        if sys.platform == "darwin":
            return ("macOS ไม่ให้แทนที่โปรแกรม – เปิด System Settings › Privacy & Security › App Management "
                    "หรือดาวน์โหลดไฟล์ .dmg แล้วลากทับใน Applications")
        return "เขียนทับไฟล์โปรแกรมไม่ได้ – อาจถูกโปรแกรมป้องกันไวรัสกันไว้"
    return f"{type(e).__name__}: {e}"


# ---- the new program at its first starts ------------------------------------------------------------------------------------
def starting(folder: Folder, install: Install | None) -> bool:
    """Called first thing at every start. True: this version failed to open twice, the one before it is being put back -
    end now."""
    trying = read_json(folder.trying)
    if not trying or trying.get("version") != current_version():
        return False
    now = time.time()
    if 0 <= now - float(trying.get("at") or 0) < SLOW_START:
        return False  # the start before this one may still be unpacking: an impatient double-click
    starts = int(trying.get("starts") or 0) + 1
    before = folder.previous_program()
    if starts > 2 and before is not None and install is not None and install.kind != SETUP \
            and not folder.helper_at_work() and before[1] != current_version():
        folder.log(f"{current_version()} never came up: back to {before[1]}")
        folder.mark_bad(current_version())
        folder.trying.unlink(missing_ok=True)
        launch(folder, install, before[0], before[1], True)
        return True
    folder.write(folder.trying, {**trying, "starts": starts, "at": now})
    return False


def up(folder: Folder) -> None:
    """The window of the program is there: this version works."""
    folder.write(folder.healthy, {"version": current_version(), "pid": os.getpid()})
    folder.trying.unlink(missing_ok=True)


def take_result(folder: Folder) -> dict:
    """What became of the last update - once. (Before up().)"""
    result = read_json(folder.result)
    with contextlib.suppress(OSError):
        folder.result.unlink()
    trying = read_json(folder.trying)
    if result or not trying.get("setup"):
        return result
    if trying["version"] == current_version():  # by its installer, which leaves no result
        return {"ok": True, "version": trying["version"], "from": str(trying.get("from", ""))}
    with contextlib.suppress(OSError):
        folder.trying.unlink()
    return {"ok": False, "version": trying["version"], "from": str(trying.get("from", "")),
            "why": "ตัวติดตั้งรุ่นใหม่ยังทำไม่เสร็จ (อาจมีโปรแกรมเปิดอยู่อีกหน้าต่าง) จะลองให้อีกครั้งตอนปิดโปรแกรม"}
