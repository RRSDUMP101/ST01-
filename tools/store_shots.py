"""Pictures of the store pages for the docs, on the made-up store of tools/mobile_demo.py:

    QT_QPA_PLATFORM=offscreen python tools/store_shots.py [folder] [--new-store]
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools")]

from mobile_demo import build_demo  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    app.setOrganizationName("RRS-screenshots")
    app.setApplicationName("StoreShots")
    from partlist_studio.core.purchasing import RequestLine
    from partlist_studio.ui import theme
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.orders_feed import OrdersFeed
    from partlist_studio.ui.request_dialog import RequestDialog
    from partlist_studio.ui.state import AppState

    app.setStyle("Fusion")
    app.setFont(theme.app_font())
    app.setStyleSheet(theme.STYLE_SHEET)
    OrdersFeed.folder = property(lambda self: "demo")  # the POs of the demo, not those of a folder
    OrdersFeed.refresh = lambda self, force=False: self.changed.emit()
    tmp = Path(tempfile.mkdtemp(prefix="rrs_store_shots_"))
    demo, _service = build_demo(tmp / "demo")
    state = AppState(data_dir=tmp / "data")
    state.settings.q.clear()
    state.add_stock_source("ไฟล์นับสต๊อค", demo.stock)
    state.catalog, state.jobs, state.requests, state.po_data = demo.catalog, demo.jobs, demo.requests, demo.po_data
    state.move_data = demo.move_data
    w = MainWindow(state)
    w.resize(1366, 768)
    w.show()

    def shot(widget, name: str) -> None:
        for _ in range(6):
            app.processEvents()
        widget.grab().save(str(out / name))
        print("saved", name)

    w.go("today")
    page = w.pages["today"]
    page.show_section("po")
    shot(w, "21_store_today.png")
    page.show_section("low")
    shot(w, "21b_store_low.png")
    dlg = page.count()
    dlg.table.item(0, 4).setText("38")
    dlg.table.item(1, 4).setText("12")
    shot(dlg, "21c_store_count.png")
    dlg.close()
    lines = [RequestLine("04-B00-012", "ท่อกลม 1.1/4 นิ้ว", 20, "เส้น"), RequestLine("RRS-A-127", "ปะกับ", 30, "ชิ้น")]
    ask = RequestDialog(state, lines, w.mobile_hub.service.on_order(), w)
    ask.show()
    shot(ask, "21d_store_request.png")
    ask.close()
    page.open_order("PO6912001")
    shot(w, "21e_store_orders.png")
    stock = w.pages["stock"]
    stock.tabs.setCurrentIndex(2)
    stock.replenish.run()
    shot(w, "15_minmax.png")
    stock.tabs.setCurrentIndex(0)
    stock.show_as("cards", save=False)
    stock.cards.setCurrentIndex(stock.stock_proxy.index(6, 0))

    def drawn() -> None:
        w.grab()  # asks for the pictures of what is on the screen; the simulated ones are drawn in the background
        end, still_for = time.time() + 60, 0
        while time.time() < end and still_for < 25:
            app.processEvents()
            time.sleep(0.02)
            still_for = 0 if stock.pictures.busy else still_for + 1

    drawn()
    shot(w, "24_store_cards.png")
    dlg = stock.panel.enlarge()
    end = time.time() + 20
    while time.time() < end and dlg.view.item.pixmap().width() < 1500:  # the finer picture
        app.processEvents()
        time.sleep(0.02)
    shot(dlg, "24a_store_picture.png")
    dlg.close()
    dlg = stock.act("out")
    shot(dlg, "24b_store_issue.png")
    dlg.close()
    w.go("board")
    shot(w, "23_store_board.png")
    if "--new-store" in sys.argv:  # a PC without the folder of Express and without a single issue
        state.move_data, state.ledger.docs, state.ledger.movements = None, [], []
        w.mobile_hub.service.bump()
        w.pages["board"].refresh()
        shot(w, "23b_store_board_new.png")
        w.pages["board"].cards_btn.click()
        drawn()
        shot(w, "23c_store_board_cards.png")
    state.dirty = False
    w.close()
    state.settings.q.clear()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
