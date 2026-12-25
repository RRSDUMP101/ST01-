"""Main window: sidebar navigation + pages."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QStackedWidget, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import APP_NAME, __version__
from ..core import access
from ..core import assistant as brain
from ..core.access import Perm
from ..core.movements import DOC_TYPES
from ..core.shelf import NotSaved
from . import theme
from .actions import Actions
from .alert_bar import AlertBar
from .assistant import AssistantPanel
from .palette import Command, CommandPalette
from .pc_link import Refresher, Typing, open_link, say, show_unsaved
from .pages.dashboard import DashboardPage
from .pages.drawings import DrawingsPage
from .mobile_hub import MobileHub
from .orders_feed import OrdersFeed
from .pages.board import BoardPage
from .pages.express import ExpressPage
from .pages.gsheets import GoogleSheetsPage
from .pages.mobile import MobilePage
from .pages.models import ModelsPage
from .pages.movements import MovementsPage
from .pages.nesting import NestingPage
from .pages.partlist import PartListPage
from .pages.production import ProductionPage
from .pages.settings import SettingsPage, SharingCard
from .pages.stock import StockPage
from .pages.today import TodayPage
from .saving import denied
from .sidebar import SideMenu
from .state import AppState
from .updates import READY, RESUME_KEY, UpdateBar, UpdateCard, Updates
from .widgets import StepBar, fit_to_screen
from .work_dialogs import CompareDialog
from .workflow import STEP_PAGES, next_action, workflow_steps

# The sidebar: the side of the production (who draws and cuts) and the side of the store (who keeps the Part Lists, the jobs and
# the goods) - divided as the company works. ① – ⑥ is the one work path through both: the bar on top of the pages and
# Ctrl+1 … Ctrl+6, so the numbers go on from one side to the other.  (heading, colour of the block, [(page, words)])
NAV_GROUPS = [
    ("", "", [("dashboard", "▦   ภาพรวม / เริ่มงาน")]),
    ("ฝั่งงานผลิต", "#5FA8E8", [
        ("drawings", "①   แบบ 2D (DWG/DXF)"),
        ("nesting", "④   ตัดเลเซอร์"),
    ]),
    ("ฝั่งงานสโตร์", "#4FBF8B", [
        ("today", "☑   งานวันนี้ของสโตร์"),
        ("parts", "②   Part List"),
        ("production", "③   งานผลิต (SO)"),
        ("models", "▣   แบบกระบะมาตรฐาน"),
        ("stock", "⑤   สโตร์ / พร้อมประกอบ"),
        ("movements", "⑥   เบิก / รับ สต็อก"),
        ("board", "◔   แดชบอร์ดสโตร์"),
    ]),
    ("เชื่อมต่อ & ตั้งค่า", "", [
        ("express", "₿   Express"),
        ("sheets", "⇅   Google Sheets"),
        ("mobile", "▯   มือถือ & AR"),
        ("settings", "⚙   ตั้งค่า"),
    ]),
]
NAV = [entry for _title, _side, entries in NAV_GROUPS for entry in entries]
STEP_KEYS = ["dashboard", "drawings", "parts", "production", "nesting", "stock", "movements"]  # Ctrl+0 … Ctrl+6
HELP_TEXT = """<h3>ทำงานตามขั้นตอน 1 → 6</h3>
<ol>
<li><b>แบบ 2D</b> – นำเข้าไฟล์ DWG/DXF (ลากไฟล์มาวางบนหน้าต่างก็ได้) ตรวจรายการแล้วกด <i>เพิ่มเข้า Part List</i></li>
<li><b>Part List</b> – ตรวจ/แก้รายการ ดับเบิลคลิกเพื่อแก้ แล้วกด <i>ตรวจวัตถุดิบเทียบสต็อก</i></li>
<li><b>งานผลิต (SO)</b> – เปิดงานจาก Part List หรือแบบกระบะ บันทึกจำนวนที่ผ่านแต่ละขั้น พิมพ์ใบงาน QR</li>
<li><b>ตัดเลเซอร์</b> – คำนวณแผนตัด เลือกแผ่นเหล็กในช่อง <i>แผ่นที่ใช้</i> สร้างโปรแกรมตัด บันทึกตัดเสร็จ</li>
<li><b>สโตร์</b> – สต็อก (ตาราง หรือการ์ดพร้อมรูป) ผลตรวจวัตถุดิบ Min/Max ชิ้นส่วนพร้อมประกอบ สต็อกเหล็ก</li>
<li><b>เบิก / รับ</b> – ตรวจใบร่าง PD / FR / RR / AJ แล้วกด <i>บันทึก</i> เพื่อตัด/รับสต็อก แล้วคีย์เข้า Express</li>
</ol>
<p>เมนูซ้ายแบ่งเป็น 2 ฝั่ง: <b>ฝั่งงานผลิต</b> (① แบบ 2D และ ④ ตัดเลเซอร์) กับ <b>ฝั่งงานสโตร์</b> (งานวันนี้ ② ③ แบบกระบะมาตรฐาน ⑤ ⑥ และแดชบอร์ด)</p>
<p>ปุ่ม <b>ขั้นต่อไป</b> (มุมขวาบน) พาไปทำสิ่งที่รออยู่ต่อทันที</p>
<p><b>มือถือ & AR</b> – เปิดใช้งาน แล้วสแกน QR บนจอด้วยมือถือ: ติดตามการผลิต บันทึกเสร็จ/เสีย แจ้งปัญหา
สแกน AR นับสต็อก หยิบของนำทางด้วย AR (Android · iPhone · iPad ผ่าน Wi-Fi)</p>
<h3>ปุ่มลัด</h3>
<table cellpadding="3">
<tr><td><b>Ctrl+K</b></td><td>ค้นหาคำสั่ง – พิมพ์ชื่อหน้า แท็บ หรือปุ่ม แล้วกด Enter</td></tr>
<tr><td><b>Ctrl+F</b></td><td>ไปที่ช่องค้นหาของหน้านี้</td></tr>
<tr><td><b>Ctrl+0</b></td><td>ภาพรวม / เริ่มงาน</td></tr>
<tr><td><b>Ctrl+1 … Ctrl+6</b></td><td>ขั้นตอนงาน ① – ⑥</td></tr>
<tr><td><b>Ctrl+Enter</b></td><td>ทำขั้นต่อไป</td></tr>
<tr><td><b>Ctrl+N / Ctrl+O / Ctrl+S</b></td><td>งานใหม่ / เปิด / บันทึก</td></tr>
<tr><td><b>F1</b></td><td>ผู้ช่วย – พิมพ์ถามวิธีใช้ หรือให้พาทำทีละขั้น</td></tr>
<tr><td><b>Shift+F1</b></td><td>หน้านี้</td></tr>
</table>
<p>ในตาราง: คลิก / Shift / Ctrl เลือกหลายแถว · ดับเบิลคลิกเพื่อแก้ · เอาเมาส์ชี้ปุ่มเพื่อดูคำอธิบาย</p>"""


class MainWindow(QMainWindow):
    def __init__(self, state: AppState | None = None):
        super().__init__()
        self.state = state or AppState()
        self.setMinimumSize(QSize(760, 480))  # pages scroll when the window is smaller than they want
        fit_to_screen(self, 1360, 840)
        self.setAcceptDrops(True)
        self._greet = False
        self.updates = Updates(self)
        show_unsaved(self)
        self._build()
        # opened again by an update: the phones that were connected find the program as it was
        self._resume = self.state.settings.get(RESUME_KEY)
        if self._resume:
            self.state.settings.set(RESUME_KEY, "")
        self._begin()

    def _begin(self) -> None:
        """What runs by itself once everything is there."""
        if self.mobile_hub.option("autostart") or self.mobile_hub.option("online_auto") or self._resume:
            QTimer.singleShot(800, self.mobile_hub, self._start_mobile)
        if self.link is not None:
            self.link.start()

    def _build(self) -> None:
        """Everything on the data of self.state (again when it became another one: change_data)."""
        self.link = open_link(self.state, self)  # a joined PC: before the pages, they ask who is signed in
        self.state.editing = Typing(lambda: self.keying)
        Refresher(self.state, self)
        self.actions = Actions(self.state, self)
        root = QWidget()
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(236)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 0, 0, 0)
        brand = QLabel("RRS Part List Studio")
        brand.setObjectName("Brand")
        sub = QLabel("แบบ ZWCAD ⇄ Part List ⇄ สโตร์ ⇄ Google Sheets")
        sub.setObjectName("BrandSub")
        sub.setWordWrap(True)
        sl.addWidget(brand)
        sl.addWidget(sub)
        self.brand_sub = sub
        sub.setVisible(self.height() >= 740)
        self.palette_btn = QPushButton("⌕   ค้นหาคำสั่ง…        Ctrl+K")
        self.palette_btn.setObjectName("PaletteButton")
        self.palette_btn.setCursor(Qt.PointingHandCursor)
        self.palette_btn.setToolTip("พิมพ์ชื่อหน้า แท็บ หรือปุ่มที่ต้องการ แล้วกด Enter – ไม่ต้องจำว่าอยู่เมนูไหน")
        self.palette_btn.clicked.connect(self.open_palette)
        sl.addWidget(self.palette_btn)
        self.help_btn = QPushButton("?   ผู้ช่วย · สอนใช้งาน        F1")
        self.help_btn.setObjectName("HelpButton")
        self.help_btn.setCursor(Qt.PointingHandCursor)
        self.help_btn.setToolTip("ถามวิธีใช้เป็นภาษาไทย หรือให้พาทำทีละขั้น")
        self.help_btn.clicked.connect(lambda: self.assistant.toggle())
        sl.addWidget(self.help_btn)
        self.nav = SideMenu(NAV_GROUPS)
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(Qt.UserRole) in STEP_KEYS:
                item.setToolTip(f"{item.text().split('   ', 1)[-1]}  (Ctrl+{STEP_KEYS.index(item.data(Qt.UserRole))})")
        sl.addWidget(self.nav, 1)
        self.foot = QLabel(f"v{__version__}")
        self.foot.setObjectName("SidebarFoot")
        self.foot.setWordWrap(True)
        sl.addWidget(self.foot)
        lay.addWidget(sidebar)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.steps = StepBar(self.go, self.run_next)
        rl.addWidget(self.steps)
        self.mobile_hub = MobileHub(self.state)
        self.state.mobile_changed.connect(self.mobile_hub.changed)  # a phone, the map … changed on another PC
        self.link_bar = QLabel()
        self.link_bar.setObjectName("LinkBar")
        self.link_bar.setWordWrap(True)
        self.link_bar.setStyleSheet("QLabel#LinkBar { background: #FDECEA; color: #912018; font-weight: 600; padding: 7px 16px; "
                                    "border-bottom: 1px solid #F3C4BE; }")
        rl.addWidget(self.link_bar)
        self.update_bar = UpdateBar(self.updates)
        self.updates.changed.connect(self._show_version)
        rl.addWidget(self.update_bar)
        self.alert_bar = AlertBar(self.state, self.mobile_hub.service)
        self.alert_bar.open.connect(self._open_alert)
        rl.addWidget(self.alert_bar)
        self.stack = QStackedWidget()
        self.stack.setObjectName("Content")
        rl.addWidget(self.stack, 1)
        lay.addWidget(right, 1)

        self.pages: dict[str, QWidget] = {}
        self.pages["dashboard"] = DashboardPage(self.state, self.actions, self.go)
        self.pages["drawings"] = DrawingsPage(self.state, self.actions)
        self.pages["parts"] = PartListPage(self.state, self.actions)
        self.pages["models"] = ModelsPage(self.state, self.actions)
        self.pages["models"].sharp = self.mobile_hub.service.sharp
        self.pages["models"].pictures_changed.connect(lambda: self.mobile_hub.service.bump("photo"))
        self.pages["production"] = ProductionPage(self.state, self.actions)
        self.pages["nesting"] = NestingPage(self.state, self.actions)
        self.pages["stock"] = StockPage(self.state, self.actions)
        self.pages["movements"] = MovementsPage(self.state, self.actions, self.pages["stock"])
        self.pages["sheets"] = GoogleSheetsPage(self.state, self.actions, self.pages["stock"])
        self.pages["express"] = ExpressPage(self.state, self.actions, self.pages["stock"], self.pages["sheets"])
        self.orders_feed = OrdersFeed(self.state, self)
        self.pages["stock"].orders.connect_to(self.mobile_hub, self.orders_feed)
        self.pages["stock"].connect_to(self.mobile_hub)
        self.pages["mobile"] = MobilePage(self.state, self.actions, self.mobile_hub)
        self.pages["today"] = TodayPage(self.state, self.actions, self.mobile_hub, self.pages)
        self.pages["board"] = BoardPage(self.state, self.actions, self.mobile_hub, self.orders_feed, self.pages)
        self.pages["settings"] = SettingsPage(self.state)
        self.pages["settings"].add_first(UpdateCard(self.updates))
        self.sharing = SharingCard(self.state, self.mobile_hub)
        self.sharing.join_wanted.connect(self.join_main)
        self.sharing.leave_wanted.connect(self.leave_main)
        self.sharing.take_over_wanted.connect(self.take_over)
        self.pages["settings"].add_after_first(self.sharing)
        self.pages["settings"].sharing = self.sharing  # the assistant points at its buttons
        self.pages["mobile"].join_wanted.connect(self.join_main)
        # each page in a scroll area: a page taller or wider than the window (a laptop at 125-150 %) scrolls,
        # instead of making the window bigger than the screen and its bottom buttons unreachable
        self._frames: dict[str, QScrollArea] = {}
        for key, _label in NAV:
            frame = QScrollArea()
            frame.setWidgetResizable(True)
            frame.setFrameShape(QFrame.NoFrame)
            frame.setObjectName("PageFrame")
            frame.setWidget(self.pages[key])
            self._frames[key] = frame
            self.stack.addWidget(frame)
        self.nav.currentItemChanged.connect(self._nav_changed)
        self.go("dashboard")

        self._build_menu()
        self._build_shortcuts()
        self.statusBar().showMessage("พร้อมใช้งาน · Ctrl+K ค้นหาคำสั่ง · F1 ผู้ช่วย ถามวิธีใช้ได้")
        self.state.message.connect(lambda m: self.statusBar().showMessage(m, 8000))
        self.state.partlist_changed.connect(self._update_title)
        self._update_title()
        self._steps_due = False
        for signal in (self.state.partlist_changed, self.state.jobs_changed, self.state.laser_changed,
                       self.state.ledger_changed, self.state.stock_changed):
            signal.connect(self._steps_changed)
        self.refresh_steps()
        self.pages["mobile"].refresh()  # the badges in the sidebar
        self.pages["today"].refreshed.connect(self.alert_bar.refresh)
        self.pages["today"].refresh()
        self.assistant = AssistantPanel(self)
        self._setup_users()
        self._setup_link()

    # ---- one set of data for several PCs -------------------------------------------------------------
    def _setup_link(self) -> None:
        self.link_label = QLabel()
        self.statusBar().insertPermanentWidget(0, self.link_label)
        self.state.link_changed.connect(self._show_link)
        self.mobile_hub.changed.connect(self._show_link)
        self._link_timer = QTimer(self)  # the time of the last news
        self._link_timer.timeout.connect(self._show_link)
        if self.link is not None:
            self._asked_name = False
            self.link.online_changed.connect(self._link_now)
            self.link.signed_out.connect(self._ask_name)
            self.link.news.connect(lambda text: say(self, "เครื่องหลัก", text))
            self.link.pictures_changed.connect(lambda: self.mobile_hub.service.bump("photo"))
            self.link.pictures_changed.connect(self.state.models_changed)
            self.state.actor_changed.connect(lambda: QTimer.singleShot(0, self.link, self.link.bring_over))
        if self.state.role == "joined":
            self._link_timer.start(5000)
        self._show_link()

    def _show_link(self) -> None:
        role, link = self.state.role, self.link
        self.link_label.setVisible(role != "alone")
        if role == "main":
            on = self.mobile_hub.running
            self.link_label.setText("● เครื่องหลัก" if on else "○ เครื่องหลัก – ยังไม่ได้เปิดการเชื่อมต่อ")
            self.link_label.setToolTip("คอมเครื่องอื่นและมือถือใช้ข้อมูลจากเครื่องนี้")
        elif role == "joined":
            online = link is not None and link.online
            self.link_label.setText(link.status if online else "○ ดูได้อย่างเดียว")
            self.link_label.setToolTip(link.status if link is not None else "")
        self.link_label.setStyleSheet("color:#2E7D4F;" if self.link_label.text().startswith("●") else "color:#B42318;")
        away = role == "joined" and (link is None or not link.online)
        self.link_bar.setVisible(away)
        if away:
            self.link_bar.setText("⚠  " + (link.status if link is not None else
                                           "ไม่พบข้อมูลการเชื่อมกับเครื่องหลัก – ดูได้อย่างเดียว เชื่อมใหม่ได้ที่หน้า ตั้งค่า"))

    def _link_now(self) -> None:
        """Connected, or not any more."""
        self._show_link()
        self._show_user()
        if self.link.online and self.state.signin_on and self.state.actor.id == "viewer" and not self._asked_name:
            self._ask_name()

    def _ask_name(self) -> None:
        self._asked_name = True
        if self.isVisible() and QApplication.activeModalWidget() is None:
            QTimer.singleShot(0, self.link, self.lock)

    def join_main(self, address: str = "") -> None:
        """ใช้ข้อมูลร่วมกับเครื่องหลัก: the dialog does it; then everything is shown again on the other data."""
        from .join_dialog import JoinDialog

        if not self._may_change_data():
            return
        dlg = JoinDialog(self.state, self, address)
        done = dlg.exec() == JoinDialog.Accepted
        if done or self.link is not None and self.link.closed:
            self.change_data()

    def leave_main(self) -> None:
        from .join_dialog import leave_now

        if self._may_change_data():
            self.change_data(leave_now)

    def take_over(self) -> None:
        from .join_dialog import take_over_now

        if self._may_change_data():
            self.change_data(take_over_now)

    def _may_change_data(self) -> bool:
        if self.keying:
            self.actions.error("คอมหลายเครื่อง", self.busy_with())
            return False
        return True

    def change_data(self, change=None) -> None:
        """The program goes on with other data: change(state) writes which one it is, then the state and all pages are
        made again, in the same window. The Part List that is open stays open."""
        old, page = self.state, self.current_page()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        failed = ""
        try:
            self._take_down()
            if change is not None:
                try:
                    change(old)
                except (NotSaved, OSError) as e:
                    failed = getattr(e, "text", "") or str(e)
            old._save = lambda *_a, **_kw: None  # something still running for the old pages must not write over the files
            self.state = AppState(old.base_dir())
            self.updates.state = self.state
            self.state.partlist, self.state.path, self.state.dirty = old.partlist, old.path, old.dirty
            self._resume = ""
            self._build()
            self.go(page)
            self.updates.changed.emit()
            self._begin()
            if self._greet:
                self._start_orders()
        finally:
            QApplication.restoreOverrideCursor()
        if failed:
            self.actions.error("คอมหลายเครื่อง", failed)
        if old.open_request:
            say(self, "รายการที่ยังไม่รู้ผล", "ก่อนเปลี่ยน มีรายการที่ส่งไปเครื่องหลักแล้วแต่ไม่ได้คำตอบ\n"
                + ("รายการนี้ไม่อยู่ในข้อมูลชุดนี้ – ตรวจแล้วทำใหม่ที่เครื่องนี้" if self.state.role == "main" else
                   "โปรแกรมไม่ได้ส่งซ้ำ – ให้ตรวจที่เครื่องหลักว่ามีแล้วหรือยัง ก่อนทำใหม่") + f"\n\n{old.open_request}")
            old.open_request = ""

    def _take_down(self) -> None:
        """Everything _build made goes away: nothing of it may write, listen or hear the old data any more."""
        self.mobile_hub.stop()
        self.orders_feed.stop()
        self._idle_timer.stop()
        self._link_timer.stop()
        self.mobile_hub.service.sharp.stop()
        if self.link is not None:
            self.link.close()
        self.state.blockSignals(True)
        self.mobile_hub.blockSignals(True)
        self.nav.blockSignals(True)
        self.pages = {}
        self.setStatusBar(None)
        self.menuBar().clear()
        self.takeCentralWidget().deleteLater()
        for part in (self.assistant.guide.ring, self.assistant.guide, self.assistant):  # they stand in the window itself
            part.hide()
            part.deleteLater()
        for child in self.findChildren(QObject, options=Qt.FindDirectChildrenOnly):
            if isinstance(child, (QAction, QShortcut, Refresher, OrdersFeed)) or child in (self.link, self._idle_timer, self._link_timer):
                child.deleteLater()
        self.mobile_hub.deleteLater()

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self.brand_sub.setVisible(self.height() >= 740)  # a laptop screen: the room goes to the menu

    def _open_alert(self, section: str) -> None:
        self.go("today")
        self.pages["today"].show_section(section)

    # ---- who is using the program ---------------------------------------------------------------
    def _setup_users(self) -> None:
        self.user_btn = QPushButton()
        self.user_btn.setFlat(True)
        self.user_btn.setCursor(Qt.PointingHandCursor)
        self.user_btn.clicked.connect(self.lock)
        self.statusBar().addPermanentWidget(self.user_btn)
        self.state.actor_changed.connect(self._show_user)
        self.state.actor_changed.connect(lambda *_a: QTimer.singleShot(400, self.assistant.welcome) if self._greet else None)
        self._show_user()
        self._last_input = time.monotonic()
        self._last_cursor = QCursor.pos()
        for signal in (self.state.ledger_changed, self.state.partlist_changed, self.state.stock_changed,
                       self.state.jobs_changed, self.state.message):  # work done = someone is here
            signal.connect(self._touched)
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._check_idle)
        self._idle_timer.start(30_000)
        problems = [p for p in (self.state.library_problem, self.state.users_problem) if p]
        if problems:
            QTimer.singleShot(300, lambda: QMessageBox.warning(self, "ข้อมูลของโปรแกรม", "\n\n".join(problems)))
        if self.state.signin_on and self.state.role != "joined":  # there: when the main PC answers (_link_now)
            QTimer.singleShot(200, self.mobile_hub, self.lock)

    def welcome(self) -> None:
        """Called once the window is up: starts reading the POs of Express, and greets a person who has not used the
        program before (also when they sign in later)."""
        self._greet = True
        self._start_orders()
        self.assistant.welcome()

    def _start_orders(self) -> None:
        if self.state.role != "joined":  # there the main PC reads Express for all
            self.orders_feed.start()

    def _show_user(self) -> None:
        a = self.state.actor
        if self.state.role == "joined" and not self.state.signin_on:
            self.user_btn.setText("👤 " + (a.label if a.id != "viewer" else "ดูอย่างเดียว"))
            self.user_btn.setToolTip("สิทธิ์ของคอมเครื่องนี้ตั้งที่เครื่องหลัก")
            return
        self.user_btn.setText(("👤 " + a.label) if self.state.signin_on else "👤 ยังไม่ได้ตั้งผู้ใช้ (ใช้ได้ทุกอย่าง)")
        self.user_btn.setToolTip("กดเพื่อสลับผู้ใช้ / ล็อกหน้าจอ" if self.state.signin_on else
                                 "ผู้ใช้ › ผู้ใช้และสิทธิ์ เพื่อเปิดการเข้าสู่ระบบ")

    @property
    def keying(self) -> bool:
        """Auto-key is typing into Express right now."""
        bot = self.findChild(QWidget, "ExpressBotDialog")
        return bot is not None and getattr(bot, "worker", None) is not None

    def busy_with(self) -> str:
        """What must be finished before the program is closed for an update ('' = nothing)."""
        if self.keying:
            return "กำลังคีย์เข้า Express อัตโนมัติ รอให้คีย์เสร็จก่อน"
        if QApplication.activeModalWidget() is not None:
            return "มีหน้าต่างเปิดค้างอยู่ ปิดหน้าต่างนั้นก่อน"
        if QApplication.overrideCursor() is not None:
            return "กำลังทำงานที่สั่งไว้ รอให้เสร็จก่อน"
        return ""

    @property
    def phones_now(self) -> str:
        """How phones reach this program now: "online" / "mobile" (the Wi-Fi) / ""."""
        return "" if not self.mobile_hub.running else "online" if self.mobile_hub.online else "mobile"

    def lock(self) -> None:
        from .login_dialog import LoginDialog

        if not self.state.signin_on:
            self.open_users()
            return
        if self.keying:
            return  # the keying bot is running: lock when it is done
        if self.link is not None:
            self.link.sign_out()
        self.state.set_actor(access.VIEWER)
        LoginDialog(self.state, self).exec()

    def open_users(self) -> None:
        from .login_dialog import UsersDialog

        if self.state.role == "joined":
            self.actions.error("ผู้ใช้และสิทธิ์", "ผู้ใช้ PIN และสิทธิ์ของทุกเครื่องตั้งที่เครื่องหลัก"
                               + (f" ({self.link.info.host})" if self.link is not None and self.link.info.host else ""))
            return
        if self.state.signin_on and not self.state.can(Perm.USERS):
            self.actions.error("ผู้ใช้และสิทธิ์", denied(self.state, Perm.USERS))
            return
        UsersDialog(self.state, self).exec()
        self._show_user()

    def _touched(self, *_args) -> None:
        self._last_input = time.monotonic()

    def _check_idle(self) -> None:
        """Every 30 s (no event filter: it would slow every event of the program): the mouse moved or work was done."""
        pos = QCursor.pos()
        if pos != self._last_cursor:
            self._last_cursor = pos
            self._last_input = time.monotonic()
        try:
            minutes = int(self.state.settings.get("auth/idle_minutes", "10") or 0)
        except ValueError:
            minutes = 10
        a = self.state.actor
        if not minutes or not self.state.signin_on or a.id in ("viewer", "open"):
            return
        if time.monotonic() - self._last_input > minutes * 60 and QApplication.activeModalWidget() is None:
            self.lock()

    def _start_mobile(self) -> None:
        if not self.mobile_hub.start():
            self.state.notify(f"เปิดการเชื่อมต่อมือถืออัตโนมัติไม่ได้: {self.mobile_hub.error}")
        elif self.mobile_hub.option("online_auto") or self._resume == "online":
            self.mobile_hub.start_online()

    def set_nav_badge(self, key: str, count: int) -> None:
        """'▯   มือถือ & AR  (3)': what waits on that page."""
        label = dict(NAV).get(key, "")
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(Qt.UserRole) == key:
                item.setText(f"{label}  ({count})" if count else label)
                if count:
                    item.setForeground(QColor(theme.ACCENT))
                else:
                    item.setData(Qt.ForegroundRole, None)
                return

    def _build_menu(self) -> None:
        a = self.actions
        file_menu = self.menuBar().addMenu("ไฟล์")
        for text, slot, key in (("งานใหม่", a.new, QKeySequence.New), ("เปิด…", lambda: a.open(), QKeySequence.Open),
                                ("บันทึก", lambda: a.save(), QKeySequence.Save),
                                ("บันทึกเป็น…", lambda: a.save(True), QKeySequence.SaveAs)):
            act = QAction(text, self)
            act.setShortcut(key)
            act.triggered.connect(slot)
            file_menu.addAction(act)
            if text == "เปิด…":
                self.recent_menu = file_menu.addMenu("เปิดไฟล์ล่าสุด")
                self.recent_menu.aboutToShow.connect(self._fill_recent)
        file_menu.addSeparator()
        imp = file_menu.addMenu("นำเข้า")
        imp.addAction("แบบ 2D ZWCAD (DWG/DXF)…", lambda: a.import_drawings())
        imp.addAction("ตาราง BOM ZWCAD / Excel / CSV…", a.import_table)
        imp.addAction("ไฟล์ Parts List All Model (แบบกระบะ + รูป)…", lambda: self.pages["models"].import_workbook())
        imp.addAction("สต็อก: ไฟล์นับสต๊อค / สต๊อกเหล็ก / อะไหล่กระบะ…", lambda: self.pages["stock"].import_stock())
        imp.addAction("ไฟล์จาก Express (ทะเบียนสินค้า / รายงาน)…", self.pages["express"].import_express)
        exp = file_menu.addMenu("ส่งออก")
        exp.addAction("ตาราง Part List สำหรับ ZWCAD (DXF)…", a.export_cad_dxf)
        exp.addAction("ตาราง Part List สำหรับ ZWCAD (DWG)…", a.export_cad_dwg)
        exp.addAction("BOM สำหรับ ZWCAD (CSV/Excel)…", a.export_cad_table)
        exp.addAction("Part List ภาษาไทย (Excel)…", a.export_excel_report)
        exp.addAction("Part List รูปแบบบริษัท (Parts List All Model พร้อมรูป)…", a.export_company_bom)
        exp.addAction("ทะเบียนแบบ (Excel)…", a.export_drawing_register)
        file_menu.addSeparator()
        ex = self.menuBar().addMenu("Express")
        ex.addAction("นำเข้าทะเบียนสินค้า / สินค้าคงเหลือ…", self.pages["express"].import_express)
        ex.addSeparator()
        ex.addAction("ร่าง PD จ่ายวัตถุดิบเพื่อผลิต…", self.pages["express"].export_pd)
        ex.addAction("ร่างใบขอซื้อ…", self.pages["express"].export_purchase)
        ex.addAction("สินค้าใหม่สำหรับเปิดรหัส…", self.pages["express"].export_new_items)
        ex.addSeparator()
        ex.addAction("Parts List All Model (รหัส Express)…", self.pages["express"].export_partlist_express)
        ex.addAction("ฟอร์มทะเบียนสินค้า…", self.pages["express"].export_item_form)
        ex.addAction("ใช้รหัส Express กับแบบกระบะ…", lambda: (self.go("express"),
                                                             self.pages["express"].apply_express_codes()))
        ex.addSeparator()
        ex.addAction("ตรวจรหัส Part List ↔ Express", lambda: (self.go("express"), self.pages["express"].check_codes()))
        ex.addAction("ตารางเทียบรหัส", lambda: (self.go("express"), self.pages["express"].tabs.setCurrentIndex(1)))
        ex.addSeparator()
        ex.addAction("ตรวจรูปแบบรหัส Express", lambda: (self.go("express"), self.pages["express"].audit_codes()))
        ex.addAction("ตั้งรหัสใหม่ตามกฎรหัส…", self.pages["express"].new_code)
        users = self.menuBar().addMenu("ผู้ใช้")
        users.addAction("สลับผู้ใช้ / ล็อกหน้าจอ", self.lock)
        users.addAction("ผู้ใช้และสิทธิ์…", self.open_users)
        work = self.menuBar().addMenu("ขั้นตอนงาน")
        act = QAction("ทำขั้นต่อไป ›", self)
        act.setShortcut(QKeySequence("Ctrl+Return"))
        act.triggered.connect(self.run_next)
        work.addAction(act)
        work.addSeparator()
        work.addAction("① นำเข้าแบบ DWG/DXF…", lambda: a.import_drawings())
        work.addAction("② Part List", lambda: self.go("parts"))
        work.addAction("③ เปิดงานผลิตจาก Part List…", lambda: (self.go("production"),
                                                              self.pages["production"].new_from_partlist()))
        work.addAction("③ เปิดงานผลิตจากแบบกระบะ (เลือกรุ่นย่อย)…", lambda: self.go("models"))
        work.addAction("④ วางแผนตัดเลเซอร์", lambda: (self.go("nesting"), self.pages["nesting"].tabs.setCurrentIndex(0),
                                                      self.pages["nesting"].run()))
        work.addAction("④ คิวเลเซอร์ / บันทึกตัดเสร็จ",
                       lambda: (self.go("nesting"), self.pages["nesting"].tabs.setCurrentIndex(2)))
        work.addAction("⑤ ชิ้นส่วนพร้อมประกอบ (แยกกลุ่ม)",
                       lambda: (self.go("stock"), self.pages["stock"].tabs.setCurrentWidget(self.pages["stock"].ready)))
        work.addAction("⑤ Min / Max & เตือนสั่งซื้อ", lambda: (self.go("stock"), self.pages["stock"].tabs.setCurrentIndex(2),
                                                             self.pages["stock"].replenish.run()))
        work.addAction("⑤ ใบสั่งซื้อ (PO) ค้างรับ", lambda: self.pages["today"].open_order(""))
        work.addAction("⑤ ใบขอซื้อใหม่…", lambda: (self.pages["today"].open_order(""), self.pages["stock"].orders.new_request()))
        work.addAction("⑤ นับสต็อกวันนี้…", lambda: (self._open_alert("count"), self.pages["today"].count()))
        docs = work.addMenu("⑥ ใบเบิก / รับใหม่")
        for code, (name, _s) in DOC_TYPES.items():
            docs.addAction(f"{code} – {name}", lambda c=code: (self.go("movements"), self.pages["movements"].new_doc(c)))
        work.addAction("⑥ ประวัติการเคลื่อนไหวสินค้า", lambda: (self.go("movements"),
                                                                self.pages["movements"].tabs.setCurrentIndex(1)))
        work.addSeparator()
        work.addAction("เทียบ Rev. แบบ / Part List…", self.compare_revisions)
        file_menu.addSeparator()
        quit_act = QAction("ออก", self)
        quit_act.setShortcut(QKeySequence.Quit)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)
        help_menu = self.menuBar().addMenu("ช่วยเหลือ")
        act = QAction("ผู้ช่วย · สอนใช้งานทีละขั้น", self)
        act.setShortcut(QKeySequence("F1"))
        act.triggered.connect(lambda: self.assistant.toggle())
        help_menu.addAction(act)
        act = QAction("วิธีใช้ย่อ และปุ่มลัด", self)
        act.setShortcut(QKeySequence("Shift+F1"))
        act.triggered.connect(self.show_help)
        help_menu.addAction(act)
        act = QAction("ค้นหาคำสั่ง…", self)
        act.setShortcut(QKeySequence("Ctrl+K"))
        act.triggered.connect(self.open_palette)
        help_menu.addAction(act)
        help_menu.addSeparator()
        help_menu.addAction("อัปเดตโปรแกรม…", self.show_updates)
        help_menu.addAction("เกี่ยวกับโปรแกรม", self._about)

    def _build_shortcuts(self) -> None:
        for n, key in enumerate(STEP_KEYS):
            QShortcut(QKeySequence(f"Ctrl+{n}"), self, activated=lambda k=key: self.go(k))
        QShortcut(QKeySequence.Find, self, activated=self.focus_search)

    # ---- finding things: the command palette, the search box of a page, recent files, help ------
    def commands(self) -> list[Command]:
        """Every page, tab, menu command and button of the pages, for the command palette."""
        out: list[Command] = []
        titles = {key: label.split("   ", 1)[-1] for key, label in NAV}
        for key, title in titles.items():
            n = STEP_KEYS.index(key) if key in STEP_KEYS else -1
            out.append(Command(f"ไปหน้า {title}", "หน้า", lambda k=key: self.go(k), f"Ctrl+{n}" if n >= 0 else ""))

        # as long as a command is there, so are the objects on the way to its action: PySide6 6.7 (macOS builds) drops the
        # action together with that of the menu it was read from
        kept: list = []

        def walk(menu, path):
            for act in menu.actions():
                sub = act.menu()
                kept.extend((act, sub))
                if act.isSeparator() or not act.text():
                    continue
                text = act.text().replace("&&", "&")
                if sub is not None:
                    walk(sub, f"{path} › {text}")
                elif menu is not self.recent_menu:
                    out.append(Command(text.rstrip("…").strip(), f"เมนู {path}", lambda a=act, _k=kept: a.trigger(),
                                       act.shortcut().toString(QKeySequence.NativeText)))

        for act in self.menuBar().actions():
            menu = act.menu()
            kept.extend((act, menu))
            if menu is not None:
                walk(menu, act.text())
        seen = {(c.title, c.where) for c in out}
        for key, page in self.pages.items():
            tabs = getattr(page, "tabs", None)
            tabs = tabs if isinstance(tabs, QTabWidget) else None
            if tabs is not None:
                for i in range(tabs.count()):
                    name = tabs.tabText(i).replace("&&", "&")
                    out.append(Command(name, f"แท็บในหน้า {titles[key]}",
                                       lambda k=key, t=tabs, i=i: (self.go(k), t.setCurrentIndex(i))))
            for btn in page.findChildren(QPushButton):
                text = btn.text().replace("&&", "&").strip()
                if not text or btn.objectName() in ("Step", "Stepper", "TodayTile", "HelpButton") or text.startswith("ไป ›") or len(text) < 3:
                    continue
                tab = next((i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(btn)), -1) if tabs else -1
                where = f"หน้า {titles[key]}" + (f" › {tabs.tabText(tab).replace('&&', '&')}" if tab >= 0 else "")
                if btn.menu() is not None:
                    kept.append(menu := btn.menu())
                    for act in menu.actions():
                        if act.text() and not act.isSeparator() and (act.text(), where) not in seen:
                            seen.add((act.text(), where))
                            out.append(Command(act.text().rstrip("…").strip(), f"{text.rstrip(' ▾')} · {where}",
                                               lambda k=key, t=tabs, i=tab, a=act, _k=kept: self._run_button(k, t, i, a)))
                    continue
                title = text.rstrip("…").strip()
                tip = btn.toolTip().split("\n", 1)[0]
                if (title, where) in seen:
                    continue
                seen.add((title, where))
                out.append(Command(title, where, lambda k=key, t=tabs, i=tab, b=btn: self._run_button(k, t, i, b),
                                   detail=tip))
        out += [Command(f"สอนวิธี: {t.title}", "ผู้ช่วย พาทำทีละขั้น", lambda k=t.key: self.assistant.lead(brain.topic(k)))
                for t in brain.TOPICS]
        return out

    def _run_button(self, key: str, tabs, index: int, target) -> None:
        self.go(key)
        if tabs is not None and index >= 0:
            tabs.setCurrentIndex(index)
        if isinstance(target, QAction):
            target.trigger()
        elif target.isEnabled():
            target.click()
        else:
            self.state.notify(f"“{target.text()}” ยังกดไม่ได้ – " + (target.toolTip() or "เลือกแถวหรือเตรียมข้อมูลก่อน"))

    def open_palette(self) -> None:
        palette = CommandPalette(self.commands(), self)
        if palette.exec() and palette.chosen is not None:
            QTimer.singleShot(0, palette.chosen.run)  # after the palette is closed: dialogs open on top of the window

    def focus_search(self) -> None:
        """Ctrl+F: the search box of the page (and tab) on screen."""
        page = self.pages.get(self.current_page())
        if page is None:
            return
        for edit in page.findChildren(QLineEdit):
            hint = edit.placeholderText()
            if edit.isVisible() and ("ค้นหา" in hint or "สแกน" in hint):
                edit.setFocus(Qt.ShortcutFocusReason)
                edit.selectAll()
                return
        self.state.notify("หน้านี้ไม่มีช่องค้นหา – กด Ctrl+K เพื่อค้นหาคำสั่ง")

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        files = self.actions.recent_files()
        for path in files:
            self.recent_menu.addAction(Path(path).name, lambda p=path: self.actions.open(p)).setToolTip(path)
        if not files:
            self.recent_menu.addAction("(ยังไม่มี)").setEnabled(False)

    def help_box(self) -> QMessageBox:
        box = QMessageBox(self)
        box.setWindowTitle("วิธีใช้ย่อ และปุ่มลัด")
        box.setTextFormat(Qt.RichText)
        box.setText(HELP_TEXT)
        box.setStyleSheet("QLabel { min-width: 640px; }")  # one line per step, not a narrow column
        return box

    def show_help(self) -> None:
        self.help_box().exec()

    # ---- the window as it was left: size, place, page -----------------------
    def restore_session(self) -> None:
        s = self.state.settings
        geometry = s.q.value("window/geometry")
        if geometry is None or not self.restoreGeometry(geometry):
            screen = QGuiApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            if avail is not None and (avail.width() < 1440 or avail.height() < 880):
                self.setWindowState(Qt.WindowMaximized)  # a laptop screen: use all of it
        page = s.get("window/page")
        if page in self.pages:
            self.go(page)

    def save_session(self) -> None:
        s = self.state.settings
        s.set("window/geometry", self.saveGeometry())
        s.set("window/page", self.current_page())

    def compare_revisions(self) -> None:
        CompareDialog(self.state, self.actions, self).exec()

    def go(self, key: str) -> None:
        for row in range(self.nav.count()):
            if self.nav.item(row).data(Qt.UserRole) == key:
                self.nav.setCurrentRow(row)
                return

    def current_page(self) -> str:
        item = self.nav.currentItem()
        return item.data(Qt.UserRole) if item else ""

    def _nav_changed(self, item, _previous=None) -> None:
        key = item.data(Qt.UserRole) if item else None
        if key in self.pages:
            self.stack.setCurrentWidget(self._frames[key])
            self.refresh_steps()

    # ---- the work path: the step bar and the next thing to do -------------
    def _steps_changed(self) -> None:
        if not self._steps_due:  # many signals in a row: one refresh
            self._steps_due = True
            QTimer.singleShot(0, self.refresh_steps)

    def refresh_steps(self) -> None:
        self._steps_due = False
        current = self.current_page()
        self.steps.setVisible(current in STEP_PAGES)
        if current in STEP_PAGES:
            self.steps.set_steps(workflow_steps(self.state), current, next_action(self.state).text)
        dash = self.pages.get("dashboard")
        if dash is not None and current == "dashboard":
            dash.refresh_flow()

    def run_next(self) -> None:
        """Open the page (and tab) of the next thing to do, and start it when it is one click."""
        nxt = next_action(self.state)
        self.go(nxt.key)
        page = self.pages[nxt.key]
        if nxt.tab >= 0 and hasattr(page, "tabs"):
            page.tabs.setCurrentIndex(nxt.tab)
        if nxt.action == "import_drawings":
            self.actions.import_drawings()
        elif nxt.action == "new_job":
            page.new_from_partlist()

    def _update_title(self) -> None:
        name = Path(self.state.path).name if self.state.path else "งานใหม่"
        self.setWindowTitle(f"{name}{' *' if self.state.dirty else ''} – {APP_NAME}")
        info = self.state.partlist.info
        job = " · ".join(x for x in (info.so_no, info.customer, info.vehicle_model) if x)
        self._job_line = job
        self._show_version()

    def _show_version(self) -> None:
        new = self.updates.update if self.updates.stage == READY else None
        version = f"v{__version__}" + (f"  ⬆ มีรุ่น {new.version}" if new else "")
        self.foot.setText("\n".join(x for x in (getattr(self, "_job_line", ""), version) if x))

    def show_updates(self) -> None:
        self.go("settings")
        self._frames["settings"].verticalScrollBar().setValue(0)
        self.updates.check()

    def _about(self) -> None:
        QMessageBox.about(self, APP_NAME, f"<b>{APP_NAME}</b> v{__version__}<br>"
                                          "จัดทำ Part List จากแบบ ZWCAD (DWG/DXF) เชื่อมกับสต็อกสโตร์และ Google Sheets")

    # ---- drag & drop drawings / project files ----------------------------
    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        drawings = [p for p in paths if Path(p).suffix.lower() in (".dwg", ".dxf")]
        projects = [p for p in paths if p.endswith(".rrspl")]
        if projects:
            QTimer.singleShot(0, lambda: self.actions.open(projects[0]))
        elif drawings:
            QTimer.singleShot(0, lambda: self.actions.import_drawings(drawings))

    def closeEvent(self, event):  # noqa: N802
        if self.keying:  # closing now would leave a document half typed in Express
            self.actions.error("ปิดโปรแกรม", f"ยังปิดไม่ได้ – {self.busy_with()}")
            event.ignore()
        elif self.actions.confirm_discard():
            self.save_session()
            self.updates.phones_were = self.phones_now
            self.mobile_hub.stop()
            self.orders_feed.stop()
            self._idle_timer.stop()
            if self.link is not None:
                self.link.close()
            self.updates.closing()
            event.accept()
        else:
            event.ignore()
