"""The mobile app in a real browser (headless Chromium with a fake camera showing a shelf with QR labels): the
screens open and the AR reads the labels, points to the slot, flags the wrong side and picks.
Needs Node.js with Playwright (`npm i -g playwright`); skipped where they are missing (the CI runners)."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def _playwright() -> str:
    node = shutil.which("node")
    if not node:
        return ""
    ok = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, timeout=60, check=False)
    return node if ok.returncode == 0 else ""


def test_mobile_app_and_ar_in_a_browser(tmp_path):
    node = _playwright()
    if not node:
        pytest.skip("Node.js + Playwright not installed")
    from mobile_demo import build_demo, demo_phones
    from mobile_fake_camera import write

    from partlist_studio.core.mobile_server import MobileServer

    state, service = build_demo(tmp_path / "mobile")
    server = MobileServer(service, tmp_path / "mobile" / "certs", port=0, http_port=0, host="127.0.0.1")
    server.start()
    try:
        token = demo_phones(service, service.new_pair_code(minutes=30, role="planner"))
        code = service.new_pair_code(minutes=30)
        info = tmp_path / "info.json"
        info.write_text(json.dumps({"app": server.app_url("127.0.0.1"), "token": token, "code": code}), encoding="utf-8")
        video = write(tmp_path / "shelf.mjpeg", "portrait")
        run = subprocess.run([node, str(ROOT / "tools" / "mobile_e2e.js"), "--info", str(info), "--video", str(video)],
                             capture_output=True, text=True, timeout=600, cwd=ROOT, check=False)
        assert run.returncode == 0, run.stdout[-4000:] + run.stderr[-2000:]
        assert "all passed" in run.stdout
        assert state.catalog.location_of("RRS-A-127") == "Z-NEW-09"  # what the phone did is in the program
        assert any(d.doc_type == "PD" and d.status == "บันทึกแล้ว" for d in state.ledger.docs)
    finally:
        server.stop()


def test_auto_count_on_synthetic_pictures():
    """นับอัตโนมัติ (resources/mobile/js/ar/autocount.js) on made-up pictures: a crate of pipe ends near and far,
    small pieces, L brackets turned every way, a dense dim crate out of focus - tapped on different pieces."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not installed")
    run = subprocess.run([node, str(ROOT / "tools" / "autocount_check.mjs")], capture_output=True, text=True,
                         timeout=600, cwd=ROOT, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "BAD" not in run.stdout


def test_auto_count_in_a_browser(tmp_path):
    """The fake camera shows a crate of 28 pipe ends: นับจากภาพ, one tap, the worker counts, ใช้จำนวน fills the sheet."""
    node = _playwright()
    if not node:
        pytest.skip("Node.js + Playwright not installed")
    from mobile_demo import build_demo
    from mobile_fake_camera import write

    from partlist_studio.core.mobile_server import MobileServer

    _state, service = build_demo(tmp_path / "mobile")
    server = MobileServer(service, tmp_path / "mobile" / "certs", port=0, http_port=0, host="127.0.0.1")
    server.start()
    try:
        code = service.new_pair_code(minutes=30)
        _device, token = service.pair(code, "ทดสอบนับ", "store", "")
        info = tmp_path / "info.json"
        info.write_text(json.dumps({"app": server.app_url("127.0.0.1"), "token": token}), encoding="utf-8")
        video = write(tmp_path / "pipes.mjpeg", "landscape", "pipes")
        run = subprocess.run([node, str(ROOT / "tools" / "autocount_e2e.js"), "--info", str(info), "--video", str(video)],
                             capture_output=True, text=True, timeout=300, cwd=ROOT, check=False)
        assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]
        # a picture taken upright on a short phone screen: the ring of the tapped piece is drawn under the finger
        # (the buttons below used to squeeze the frame and not the picture, and the ring was drawn 20 px away)
        video = write(tmp_path / "pipes-portrait.mjpeg", "portrait", "pipes")
        run = subprocess.run([node, str(ROOT / "tools" / "autocount_e2e.js"), "--info", str(info), "--video", str(video),
                              "--width", "390", "--height", "664", "--layout"],
                             capture_output=True, text=True, timeout=300, cwd=ROOT, check=False)
        assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]
    finally:
        server.stop()


def test_an_open_app_takes_the_new_files_after_an_update(tmp_path):
    node = _playwright()
    if not node:
        pytest.skip("Node.js + Playwright not installed")
    from mobile_demo import build_demo

    from partlist_studio.core.mobile_server import MobileServer

    _state, service = build_demo(tmp_path / "mobile")
    server = MobileServer(service, tmp_path / "mobile" / "certs", port=0, http_port=0, host="127.0.0.1")
    server.start()
    try:
        _device, token = service.pair(service.new_pair_code(minutes=30), "ทดสอบ", "store", "")
        info = tmp_path / "info.json"
        info.write_text(json.dumps({"app": server.app_url("127.0.0.1"), "token": token}), encoding="utf-8")
        run = subprocess.run([node, str(ROOT / "tools" / "app_reload_e2e.js"), str(info)],
                             capture_output=True, text=True, timeout=120, cwd=ROOT, check=False)
        assert run.returncode == 0 and "all passed" in run.stdout, run.stdout + run.stderr
    finally:
        server.stop()
