"""How fast the simulated pictures of the cards are drawn on this computer, and whether the program gets to rest afterwards:

    python tools/picture_speed.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools")]

from mobile_demo import build_demo  # noqa: E402
from PySide6.QtCore import QThread  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partlist_studio.core import still, still_room  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv[:1])
    app.setOrganizationName("RRS-tests")
    app.setApplicationName("PictureSpeed")
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    folder = Path(tempfile.mkdtemp())
    state = AppState(data_dir=folder / "data")
    state.settings.q.clear()
    demo, _s = build_demo(folder / "demo")
    w = MainWindow(state)
    w.orders_feed.refresh = lambda *a: None
    state.add_stock_source("demo", demo.stock)
    state.catalog = demo.catalog
    w.resize(1366, 768)
    w.show()
    print(f"cores {QThread.idealThreadCount()} · pixels per point {w.devicePixelRatioF():g} · platform {app.platformName()}")
    stock = w.pages["stock"]
    models = [f for i in state.stock.items if (f := stock.pictures.service.still(i)) is not None]
    t = time.perf_counter()
    still_room.prepare()
    print(f"steel and floor, once on a computer: {time.perf_counter() - t:.1f} s")
    for made in (still_room._metal, still_room._grain, still_room._floor):
        made.cache_clear()  # as after the next start of the program
    t = time.perf_counter()
    still_room.metal(), still_room.grain(), still_room.floor(900)
    print(f"read again: {time.perf_counter() - t:.2f} s")
    for size, name in ((still.SIZE, "card"), (still.BIG, "big")):
        times = []
        for _path, model in models[:3]:
            t = time.perf_counter()
            still.picture(model, size)
            times.append(time.perf_counter() - t)
        print(f"one {name} picture alone: " + " ".join(f"{t:.2f}" for t in times) + " s")
    w.go("stock")
    stock.show_as("cards", save=False)
    pics, start, last, longest = stock.pictures, time.perf_counter(), -1, 0.0
    rest = 0
    while time.perf_counter() - start < 150 and rest < 20:
        t = time.perf_counter()
        app.processEvents()
        longest = max(longest, time.perf_counter() - t)
        time.sleep(0.01)
        there = len(list((w.mobile_hub.service.data_dir / "stills").glob("*.jpg")))
        if there != last:
            last = there
            print(f"{time.perf_counter() - start:6.1f} s  {there} of {len(models)} pictures")
        rest = 0 if pics.busy else rest + 1
    print(f"at rest after {time.perf_counter() - start:.1f} s: {not pics.busy} (threads {pics._threads}, asked {len(pics._want)}, to draw "
          f"{len(pics._to_draw)}, later {len(pics._later)}, timer {pics._timer.isActive()}) · longest stop of the window {longest * 1000:.0f} ms")
    ok = not pics.busy
    state.dirty = False
    w.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
