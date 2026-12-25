"""CI: the packed program really updates itself, on the computer it was built for.

    python tools/update_e2e.py <the .exe, or the .zip with the .app> <version>

1. an "old" copy of the program (the same one, told to say it is 0.0.1) finds the new version on a server of this script,
   downloads and tries it, closes, is replaced and is opened again
2. a file that is not what update.json says is not installed
3. a new version that does not open is taken out again, and the one before it is opened"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from partlist_studio.core import updater  # noqa: E402  (no Qt)

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
if WIN:
    BASE = Path(os.environ["LOCALAPPDATA"])
elif MAC:
    BASE = Path.home() / "Library" / "Application Support"
else:
    BASE = Path(os.environ.setdefault("XDG_DATA_HOME", tempfile.mkdtemp()))
FOLDER = updater.Folder(BASE / "RRS" / "RRS Part List Studio" / "updates")


def say(text: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


def fail(text: str) -> None:
    say(f"FAILED: {text}")
    for file in sorted(FOLDER.path.glob("*.*")):
        if file.is_file() and file.stat().st_size < 50_000:
            print(f"--- {file.name}\n{file.read_text(encoding='utf-8', errors='replace')}", flush=True)
    print("---", [str(p) for p in FOLDER.path.rglob("*")][:40], flush=True)
    if MAC:
        tell_about_mac()
    sys.exit(1)


def tell_about_mac() -> None:
    """Which program is there, where it stands, and what macOS said about it."""
    def show(*cmd: str, lines: int = 60) -> str:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=90, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            out = subprocess.CompletedProcess(cmd, 1, "", str(e))
        text = out.stdout + out.stderr
        print("--- " + " ".join(cmd)[:120], *text.splitlines()[-lines:], sep="\n", flush=True)
        return out.stdout

    for line in show("ps", "-axo", "pid=,ppid=,stat=,etime=,args=", lines=0).splitlines():
        if "RRS" in line:
            print(line, flush=True)
            show("sample", line.split()[0], "2", "-mayDie", lines=150)
    for file in (BASE / "RRS" / "RRS Part List Studio").glob("program.lock"):
        print("--- program.lock", file.read_bytes()[:300], flush=True)
    show("sh", "-c", "ls -t ~/Library/Logs/DiagnosticReports | head -5; "
                     "head -c 6000 \"$(ls -t ~/Library/Logs/DiagnosticReports/*RRS* | head -1)\"", lines=120)
    show("log", "show", "--last", "6m", "--style", "compact", "--predicate",
         'eventMessage CONTAINS "RRS Part List" AND NOT process CONTAINS "RRS"', lines=80)


def wait(what: str, test, seconds: float = 240) -> None:
    end = time.monotonic() + seconds
    while not test():
        if time.monotonic() > end:
            fail(f"waited {seconds:.0f} s for: {what}")
        time.sleep(0.5)
    say(what)


def finger(target: Path) -> str:
    """What the program is: the sha256 of the .exe, or of the program inside the .app and its Info.plist."""
    if target.is_file():
        return updater.sha256_of(target)
    return "".join(updater.sha256_of(p) for p in (updater.program_of(target), target / "Contents" / "Info.plist"))


def make_old(target: Path) -> None:
    """The same program with a difference that does not matter, so that one can see which of the two is there."""
    if target.is_file():
        with open(target, "ab") as fh:
            fh.write(b"OLD-COPY-OF-THE-TEST")
        return
    plist = target / "Contents" / "Info.plist"
    subprocess.run(["/usr/libexec/PlistBuddy", "-c", "Add :RRSTest string old", str(plist)], check=True)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(target)], check=True, capture_output=True)


def stop_all(target: Path) -> None:
    if WIN:
        subprocess.run(["taskkill", "/F", "/T", "/IM", target.name], capture_output=True, check=False)
    else:
        for pid in updater.running(target):
            subprocess.run(["kill", "-9", str(pid)], check=False)
    wait("the program is stopped", lambda: not updater.in_use(target, []), 60)
    time.sleep(1)


def main() -> None:
    built, version = Path(sys.argv[1]).resolve(), sys.argv[2]
    work = Path(tempfile.mkdtemp(prefix="update-e2e-"))
    www, place = work / "www", work / "โปรแกรม ของฉัน"
    www.mkdir()
    place.mkdir()
    if MAC:
        install = "macos-arm64" if os.uname().machine == "arm64" else "macos-x64"
    else:
        install = "windows-portable" if WIN else "linux-portable"
    if MAC:
        subprocess.run(["ditto", "-x", "-k", str(built), str(place)], check=True)
        target = next(place.glob("*.app"))
    else:
        target = place / f"RRS Part List Studio (1){built.suffix}"
        shutil.copyfile(built, target)
        target.chmod(0o755)
    new = finger(target)
    make_old(target)
    old = finger(target)
    assert old != new
    shutil.copyfile(built, www / built.name)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(http.server.SimpleHTTPRequestHandler, directory=str(www)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def publish(sha: str) -> None:
        (www / "update.json").write_text(json.dumps({"schema": 1, "version": version, "notes": ["test"], "platforms": {
            install: {"version": version, "url": f"{base}/{built.name}", "size": built.stat().st_size, "sha256": sha}}}))

    def open_old() -> None:
        env = {**os.environ, updater.TEST_FEED: f"{base}/update.json", updater.TEST_VERSION: "0.0.1", updater.TEST_GO: "1",
               updater.OFF: "1"}  # OFF: what is opened after the update does not ask GitHub
        for name in ("LANG", "LC_ALL", "LC_CTYPE") if MAC else ():  # as when it is opened from the Dock
            env.pop(name, None)
        proc = subprocess.Popen([str(updater.program_of(target))], env=env, cwd=place, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=not WIN)
        threading.Thread(target=proc.wait, daemon=True).start()  # so that it is really gone when it ends

    def log() -> str:
        return FOLDER.log_file.read_text(encoding="utf-8") if FOLDER.log_file.exists() else ""

    # 2 first: a wrong file is refused, the program stays as it is and goes on
    say("a file that is not the one update.json names")
    publish("0" * 64)
    open_old()
    wait("the program refused it", lambda: "ไม่ตรงกับต้นฉบับ" in log())
    if finger(target) != old:
        fail("the program was replaced by a wrong file")
    stop_all(target)

    say("the update")
    publish(hashlib.sha256(built.read_bytes()).hexdigest())
    FOLDER.healthy.unlink(missing_ok=True)
    open_old()
    wait("the new version is in place", lambda: finger(target) == new if target.exists() else False)
    wait("the new version is up", lambda: updater.read_json(FOLDER.healthy).get("version") == version)
    wait("the helper has ended", lambda: not FOLDER.lock.exists(), 60)
    if FOLDER.previous_program()[1] != "0.0.1":
        fail("the version before is not kept")
    if [p for p in place.iterdir() if p != target]:
        fail(f"left next to the program: {list(place.iterdir())}")
    if MAC:
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(target)], check=True)
        if "quarantine" in subprocess.run(["xattr", "-r", str(target)], capture_output=True, text=True).stdout:
            fail("the new program is quarantined")
    stop_all(target)

    say("a new version that does not open")
    if MAC:
        broken = work / "broken" / target.name
        (broken / "Contents" / "MacOS").mkdir(parents=True)
        shutil.copy(target / "Contents" / "Info.plist", broken / "Contents" / "Info.plist")
        program = broken / "Contents" / "MacOS" / target.stem
        program.write_text("#!/bin/sh\nexit 7\n")
        program.chmod(0o755)
    else:
        broken = work / f"broken{built.suffix}"
        shutil.copyfile(shutil.which("where.exe" if WIN else "false"), broken)
    FOLDER.healthy.unlink(missing_ok=True)
    FOLDER.write(FOLDER.job, {"kind": "mac" if MAC else "portable", "target": str(target), "staged": str(broken),
                              "version": "9.9.9", "from": version, "pids": [], "reopen": True, "folder": str(FOLDER.path)})
    helper = work / "helper"
    helper.mkdir()
    if MAC:
        subprocess.run(["ditto", str(target), str(helper / "h.app")], check=True)
        helper = helper / "h.app"
    else:
        helper = helper / f"h{built.suffix}"
        shutil.copyfile(built, helper)
        helper.chmod(0o755)
    env = {**os.environ, updater.OFF: "1"}
    code = subprocess.run([str(updater.program_of(helper)), updater.APPLY, str(FOLDER.job)], env=env, timeout=400,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    if code or finger(target) != new or not FOLDER.is_bad("9.9.9"):
        fail(f"the version before did not come back (code {code})")
    wait("the version before is up again", lambda: updater.read_json(FOLDER.healthy).get("version") == version)
    stop_all(target)
    print(log())
    server.shutdown()
    shutil.rmtree(work, ignore_errors=True)
    say("all three went as they should")


if __name__ == "__main__":
    main()
