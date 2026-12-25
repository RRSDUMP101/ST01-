"""มือถือ & AR: the mobile app for phones and tablets on the factory Wi-Fi - turn it on, pair the phones with a QR,
the phones paired, what they sent (counts, picks, problems) to confirm, the store map for the AR guidance and the
location labels."""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core import certs
from ...core import tunnel as tunnels
from ...core.access import Perm
from ...core.mobile import KIND_NAMES, ROLES
from ...core.mobile_store import CONFIRM_ROLES
from ...core.pc_devices import PC_ROLE
from ...core.production import STEPS
from ...core.qr import location_payload
from ...core.store_map import Rack, parse_location, racks_from_locations
from .. import theme
from ..mobile_hub import MobileHub
from ..printing import open_document, qr_image, write_location_labels_pdf
from ..saving import denied, shown_again
from ..state import AppState
from ..widgets import Card, PageHeader, button, empty_hint, fill, selected_rows, table

ONLINE = "<online>"  # the address list item of the link from outside the factory

RACK_HEADERS = ["รหัสชั้นวาง", "ชื่อ", "ทางเดิน", "ฝั่ง", "ลำดับจากทางเข้า", "จำนวนชั้น", "ช่องต่อชั้น", "ชั้น 1 อยู่ล่าง",
                "เลขช่อง ซ้าย→ขวา"]
SIDE_TEXT = {"L": "ซ้าย", "R": "ขวา"}


def _when(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    return f"{d.day:02d}/{d.month:02d}/{d.year + 543} {d:%H:%M}"


class StoreMapView(QWidget):
    """The store from above: aisles from the entrance, the racks along them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.racks: list[Rack] = []
        self.setMinimumHeight(220)

    def set_racks(self, racks: list[Rack]) -> None:
        self.racks = list(racks)
        self.update()

    def paintEvent(self, _event):  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#F7F9FC"))
        if not self.racks:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, "ยังไม่มีผังสโตร์ – กด หาชั้นวางจากตำแหน่งเก็บ หรือ เพิ่มชั้นวาง")
            p.end()
            return
        aisles = sorted({r.aisle for r in self.racks})
        deep = max(r.order for r in self.racks)
        w, h = self.width(), self.height()
        col = min(200.0, (w - 20) / max(1, len(aisles)))
        row = min(84.0, (h - 50) / max(1, deep))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FDE7D2"))
        p.drawRect(0, h - 22, w, 22)
        p.setPen(QColor(theme.MUTED))
        p.drawText(0, h - 22, w, 22, Qt.AlignCenter, "ทางเข้าสโตร์")
        for i, aisle in enumerate(aisles):
            x = 10 + i * col
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#E4E9F1"))
            p.drawRoundedRect(int(x + col * 0.38), 6, int(col * 0.24), int(h - 34), 6, 6)
            p.setPen(QColor(theme.MUTED))
            p.drawText(int(x + col * 0.38), 8, int(col * 0.24), 18, Qt.AlignCenter, str(aisle))
            for r in (r for r in self.racks if r.aisle == aisle):
                y = h - 30 - r.order * row
                rx = x if r.side == "L" else x + col * 0.64
                box = (int(rx), int(y), int(col * 0.36), int(row - 8))
                p.setPen(QPen(QColor(theme.NAVY), 1.5))
                p.setBrush(QColor("#FFFFFF"))
                p.drawRoundedRect(*box, 5, 5)
                font = p.font()
                font.setPointSizeF(max(6.5, min(9.0, font.pointSizeF())))
                p.setFont(font)
                p.setPen(QColor(theme.TEXT))
                p.drawText(*box, Qt.AlignCenter | Qt.TextWordWrap, r.code.split("-", 1)[-1] + (f"\n{r.levels}×{r.slots}" if r.slots else ""))
        p.end()


class MobilePage(QWidget):
    join_wanted = Signal(str)  # use the data of the program at this address (the settings page has the way to do it)

    def __init__(self, state: AppState, actions, hub: MobileHub | None = None, parent=None):
        super().__init__(parent)
        self.state, self.actions = state, actions
        self.hub = hub or MobileHub(state)
        self._filling = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 16)
        lay.setSpacing(12)
        head = PageHeader("มือถือ & AR", "แอปบนมือถือ / แท็บเล็ต (Android · iPhone · iPad) ผ่าน Wi-Fi ในโรงงาน – "
                                          "ติดตามการผลิต · สแกน AR นับสต็อก · หยิบของนำทางด้วย AR")
        self.status = QLabel()
        self.status.setObjectName("StatusChip")
        head.add_action(self.status)
        self.toggle_btn = button("เปิดใช้งานมือถือ", "primary", "เปิด/ปิดการเชื่อมต่อของมือถือกับโปรแกรมนี้")
        self.toggle_btn.clicked.connect(self.toggle)
        head.add_action(self.toggle_btn)
        lay.addWidget(head)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._connect_tab(), "เชื่อมต่อมือถือ")
        self.tabs.addTab(self._devices_tab(), "อุปกรณ์")
        self.tabs.addTab(self._inbox_tab(), "งานจากมือถือ")
        self.tabs.addTab(self._map_tab(), "ผังสโตร์ (AR)")
        lay.addWidget(self.tabs, 1)
        self.hub.changed.connect(self.refresh)
        self.hub.event.connect(self._phone_event)
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self._tick)
        self.clock.start()
        self.refresh()

    # ---- เชื่อมต่อ ------------------------------------------------------------------------------------
    def _connect_tab(self) -> QWidget:
        w = QWidget()
        grid = QHBoxLayout(w)
        grid.setContentsMargins(0, 10, 0, 0)
        grid.setSpacing(14)
        qr = Card("สแกนด้วยกล้องมือถือ")
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setMinimumSize(280, 280)
        qr.body.addWidget(self.qr, 1)
        self.code = QLabel()
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setStyleSheet(f"font-size: 22pt; font-weight: 800; letter-spacing: 4px; color: {theme.NAVY};")
        qr.body.addWidget(self.code)
        self.code_left = QLabel()
        self.code_left.setAlignment(Qt.AlignCenter)
        self.code_left.setObjectName("PageSub")
        qr.body.addWidget(self.code_left)
        row = QHBoxLayout()
        self.new_code_btn = button("สร้างรหัสจับคู่ใหม่", tooltip="รหัสใช้ได้ 15 นาที จับคู่ได้หลายเครื่อง")
        self.new_code_btn.clicked.connect(self.new_code)
        row.addWidget(self.new_code_btn)
        self.copy_btn = button("คัดลอกลิงก์", tooltip="ส่งลิงก์ให้มือถือทาง LINE / อีเมล")
        self.copy_btn.clicked.connect(self.copy_link)
        row.addWidget(self.copy_btn)
        qr.body.addLayout(row)
        self.address = QComboBox()
        self.address.setToolTip("ถ้าคอมมีหลายเครือข่าย เลือกเครือข่ายเดียวกับ Wi-Fi ของมือถือ")
        self.address.currentIndexChanged.connect(self._show_qr)
        qr.body.addWidget(self.address)
        grid.addWidget(qr, 0)

        right = QVBoxLayout()
        steps = Card("ขั้นตอน (ครั้งแรกของแต่ละเครื่อง)")
        text = self.steps = QLabel(
            "<ol style='margin-left:-20px'>"
            "<li>ต่อมือถือ/แท็บเล็ตเข้า <b>Wi-Fi เดียวกับคอมเครื่องนี้</b></li>"
            "<li>เปิดกล้องมือถือ <b>สแกน QR</b> ทางซ้าย → หน้าติดตั้งจะเปิดขึ้น</li>"
            "<li>กด <b>ดาวน์โหลดใบรับรอง</b> แล้วติดตั้งตามขั้นตอนบนจอ (ครั้งเดียว – ให้แอปใช้กล้องได้)</li>"
            "<li>กด <b>เปิดแอปมือถือ</b> → ใส่ชื่อ เลือกบทบาท → <b>เริ่มใช้งาน</b></li>"
            "<li>เพิ่มลงหน้าจอหลัก: iPhone ปุ่มแชร์ → <i>เพิ่มไปยังหน้าจอโฮม</i> · Android ⋮ → <i>ติดตั้งแอป</i></li></ol>"
            "<p style='color:#6B7A90'>ข้อมูลทั้งหมดอยู่ในคอมเครื่องนี้ มือถือไม่เก็บสำเนา · คอมต้องเปิดโปรแกรมไว้ขณะใช้งาน · "
            "ถ้า Windows ถามเรื่องไฟร์วอลล์ ให้กด <b>อนุญาต</b> (เครือข่ายส่วนตัว)</p>")
        text.setWordWrap(True)
        text.setTextFormat(Qt.RichText)
        self._steps_here = text.text()
        steps.body.addWidget(text)
        right.addWidget(steps)
        right.addWidget(self._online_card())
        opts = Card("ตั้งค่า")
        form = QFormLayout()
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(int(self.hub.option("port")))
        form.addRow("พอร์ตแอป (https)", self.port)
        self.http_port = QSpinBox()
        self.http_port.setRange(1024, 65535)
        self.http_port.setValue(int(self.hub.option("http_port")))
        form.addRow("พอร์ตหน้าติดตั้ง (http)", self.http_port)
        self._ports_shown = (self.port.value(), self.http_port.value())
        self.port_note = QLabel()
        self.port_note.setWordWrap(True)
        self.port_note.setObjectName("Hint")
        form.addRow("", self.port_note)
        self.autostart = QCheckBox("เปิดใช้งานมือถือทุกครั้งที่เปิดโปรแกรม")
        self.autostart.setChecked(bool(self.hub.option("autostart")))
        self.autostart.toggled.connect(self._autostart_toggled)
        form.addRow("", self.autostart)
        self.count_direct = QCheckBox("ให้มือถือบันทึกยอดนับได้เลย เมื่อกดยืนยันบนมือถือ")
        self.count_direct.setToolTip("หน้า นับรายการนี้ ของมือถือ: ยอดเปลี่ยนทันทีและทำใบปรับยอด (AJ) พร้อมชื่อเครื่อง\n"
                                     "ปิด = ยอดนับรออยู่ที่ งานจากมือถือ ให้คนที่คอมยืนยันก่อน")
        self.count_direct.setChecked(bool(self.hub.option("count_direct")))
        self.count_direct.clicked.connect(self._count_direct_clicked)
        form.addRow("", self.count_direct)
        opts.body.addLayout(form)
        self.apply_btn = button("ใช้พอร์ตใหม่", tooltip="บันทึกพอร์ต แล้วเปิดการเชื่อมต่อใหม่")
        self.apply_btn.clicked.connect(self.apply_ports)
        opts.body.addWidget(self.apply_btn, 0, Qt.AlignLeft)
        right.addWidget(opts)
        cert = Card("ใบรับรองของเครื่องนี้")
        self.cert_info = QLabel()
        self.cert_info.setWordWrap(True)
        self.cert_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cert.body.addWidget(self.cert_info)
        self.renew_btn = button("สร้างใบรับรองใหม่…", tooltip="ใช้เมื่อคอมเปลี่ยนเครื่อง/ใบรับรองรั่วไหล – มือถือทุกเครื่องต้องติดตั้งใหม่")
        self.renew_btn.clicked.connect(self.renew_cert)
        cert.body.addWidget(self.renew_btn, 0, Qt.AlignLeft)
        right.addWidget(cert)
        right.addStretch(1)
        side = QWidget()
        side.setLayout(right)
        right.setContentsMargins(0, 0, 4, 0)
        scroll = QScrollArea()  # the three cards are taller than a 1366 x 768 screen
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(side)
        grid.addWidget(scroll, 1)
        return w

    def _online_card(self) -> Card:
        """ใช้จากนอกโรงงาน: a public https link through a tunnel this PC opens (core/tunnel.py)."""
        card = Card("ใช้จากนอกโรงงาน (ออนไลน์ – ทุกที่ที่มีอินเทอร์เน็ต)")
        hint = QLabel("มือถือเปิดแอปได้จาก 4G / Wi-Fi ที่ไหนก็ได้ ผ่านอุโมงค์ที่คอมเครื่องนี้เปิดออกไปเอง "
                      "(ไม่ต้องเปิดพอร์ตเราเตอร์ ข้อมูลยังอยู่ที่คอมนี้) · ใบรับรองของลิงก์ออนไลน์เป็นของ Cloudflare / Tailscale "
                      "มือถือจึงไม่ต้องติดตั้งใบรับรอง · คอมต้องเปิดโปรแกรมและต่ออินเทอร์เน็ตไว้")
        hint.setWordWrap(True)
        hint.setObjectName("Hint")
        card.body.addWidget(hint)
        form = QFormLayout()
        self.online_mode = QComboBox()
        for key, label in tunnels.MODES.items():
            self.online_mode.addItem(label, key)
        self.online_mode.setCurrentIndex(max(0, self.online_mode.findData(self.hub.option("online_mode"))))
        self.online_mode.currentIndexChanged.connect(self._online_mode_changed)
        form.addRow("วิธี", self.online_mode)
        self.online_token = QLineEdit(self.hub.option("online_token"))
        self.online_token.setEchoMode(QLineEdit.Password)
        self.online_token.setPlaceholderText("โทเคนของ tunnel (Cloudflare Zero Trust → Networks → Tunnels)")
        self.online_token.editingFinished.connect(self._online_fields)
        self.online_token_row = QLabel("โทเคน")
        form.addRow(self.online_token_row, self.online_token)
        self.online_url = QLineEdit(self.hub.option("online_url"))
        self.online_url.setPlaceholderText("https://rrs.example.com หรือ https://pc-office.tailnet-xxxx.ts.net")
        self.online_url.editingFinished.connect(self._online_fields)
        self.online_url_row = QLabel("ลิงก์")
        form.addRow(self.online_url_row, self.online_url)
        self.remote_pair = QCheckBox("ให้รหัสจับคู่บนจอใช้จากนอกโรงงานได้ด้วย")
        self.remote_pair.setToolTip("ปิด (แนะนำ) = เครื่องใหม่นอกโรงงานใช้ปุ่ม เชิญเครื่องใหม่ (ลิงก์ละ 1 เครื่อง) "
                                    "หรือจับคู่ใน Wi-Fi โรงงานก่อน แล้วกด ใช้นอกโรงงาน ในแอป")
        self.remote_pair.setChecked(bool(self.hub.option("remote_pair")))
        self.remote_pair.toggled.connect(self._remote_pair_toggled)
        form.addRow("", self.remote_pair)
        self.online_short = QCheckBox("ย่อลิงก์ชั่วคราวให้สั้น (is.gd) ไว้ส่งทาง LINE")
        self.online_short.setToolTip("ลิงก์ของ Cloudflare ยาวและสุ่มใหม่ทุกครั้ง (ตั้งชื่อเองไม่ได้) – ย่อเป็น https://is.gd/xxxxxx "
                                     "โดยส่งลิงก์ไปที่ is.gd · ลิงก์อย่างเดียวเข้าใช้ไม่ได้ ต้องเป็นเครื่องที่จับคู่แล้ว")
        self.online_short.setChecked(bool(self.hub.option("online_short")))
        self.online_short.toggled.connect(self._online_short_toggled)
        form.addRow("", self.online_short)
        self.online_auto = QCheckBox("เปิดออนไลน์ทุกครั้งที่เปิดโปรแกรม")
        self.online_auto.setChecked(bool(self.hub.option("online_auto")))
        self.online_auto.toggled.connect(self._online_auto_toggled)
        form.addRow("", self.online_auto)
        card.body.addLayout(form)
        row = QHBoxLayout()
        self.online_btn = button("เปิดออนไลน์", "primary", "เปิด / ปิดลิงก์ออนไลน์ของแอปมือถือ")
        self.online_btn.clicked.connect(self.toggle_online)
        row.addWidget(self.online_btn)
        self.invite_btn = button("เชิญเครื่องใหม่ (นอกโรงงาน)…", "primary",
                                 "ลิงก์เดียวส่งทาง LINE: แตะ → ใส่ชื่อ → ใช้งานได้ ใช้ได้ 1 เครื่อง บทบาทกำหนดจากคอม")
        self.invite_btn.clicked.connect(self.invite)
        row.addWidget(self.invite_btn)
        self.online_copy = button("คัดลอกลิงก์ออนไลน์", tooltip="ลิงก์ของแอป (ไม่มีรหัสจับคู่)")
        self.online_copy.clicked.connect(self.copy_online)
        row.addWidget(self.online_copy)
        self.online_pick = button("เลือกไฟล์ cloudflared…", tooltip="ใช้ cloudflared ที่ดาวน์โหลดเอง (โปรแกรม หรือไฟล์ .tgz ของ Mac)")
        self.online_pick.clicked.connect(self.pick_cloudflared)
        row.addWidget(self.online_pick)
        row.addStretch(1)
        card.body.addLayout(row)
        self.online_status = QLabel()
        self.online_status.setWordWrap(True)
        self.online_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.body.addWidget(self.online_status)
        self.hub.download_progress.connect(self._download_progress)
        self._online_mode_changed()
        return card

    def _online_mode_changed(self, *_args) -> None:
        mode = self.online_mode.currentData()
        for w in (self.online_token, self.online_token_row):
            w.setVisible(mode == tunnels.TOKEN)
        for w in (self.online_url, self.online_url_row):
            w.setVisible(mode in (tunnels.TOKEN, tunnels.OWN))
        if mode != self.hub.option("online_mode"):
            self._online_option(online_mode=mode)

    def _online_fields(self) -> None:
        self._online_option(online_token=self.online_token.text().strip(),
                            online_url=tunnels.clean_url(self.online_url.text()))

    def _remote_pair_toggled(self, on: bool) -> None:
        self._online_option(remote_pair=bool(on))

    def _online_short_toggled(self, on: bool) -> None:
        self._online_option(online_short=bool(on))
        self.hub.reshorten()

    def _online_auto_toggled(self, on: bool) -> None:
        self._online_option(online_auto=bool(on))

    def _online_option(self, **values) -> None:
        self.hub.set_options(**values)
        if "remote_pair" in values:
            self._show_qr()

    def toggle_online(self) -> None:
        if not self._allowed(Perm.ONLINE):
            return
        if self.hub.online_state in (tunnels.ON, tunnels.STARTING):
            self.hub.stop_online()
            self.state.notify("ปิดลิงก์ออนไลน์แล้ว – มือถือใช้ได้เฉพาะใน Wi-Fi โรงงาน")
            return
        self._online_fields()
        if self.hub.needs_download():
            self.online_status.setText("กำลังดาวน์โหลด cloudflared (ครั้งเดียว ประมาณ 20–40 MB) จาก github.com/cloudflare …")
        if not self.hub.start_online() and self.hub.online_error:
            self.actions.error("เปิดลิงก์ออนไลน์ไม่ได้", self.hub.online_error)
        self.refresh()

    def pick_cloudflared(self) -> None:
        if not self._allowed(Perm.ONLINE):
            return
        path, _ = QFileDialog.getOpenFileName(self, "เลือกไฟล์ cloudflared", str(Path.home() / "Downloads"),
                                              "cloudflared (cloudflared* *.tgz *.exe);;ทุกไฟล์ (*)")
        if not path:
            return
        try:
            tunnels.install_cloudflared(self.hub.folder, path)
        except OSError as e:
            self.actions.error("ใช้ไฟล์นี้ไม่ได้", str(e))
            return
        self.hub.online_error = ""
        self.state.notify("ติดตั้ง cloudflared แล้ว – กำลังเปิดลิงก์ออนไลน์")
        if self.hub.online_state not in (tunnels.ON, tunnels.STARTING):
            self.toggle_online()
        self.refresh()

    def invite(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        if not self.hub.online:
            self.actions.error("ยังไม่ได้เปิดออนไลน์", "กด เปิดออนไลน์ ก่อน แล้วค่อยเชิญเครื่องใหม่จากนอกโรงงาน")
            return
        from ..invite_dialog import InviteDialog

        InviteDialog(self.state, self.hub, self).exec()

    def copy_online(self) -> None:
        if self.hub.online:
            QGuiApplication.clipboard().setText(self.hub.share_url())
            self.state.notify(f"คัดลอกลิงก์ออนไลน์แล้ว ({self.hub.share_url()}) – เครื่องที่จับคู่แล้วกด ใช้นอกโรงงาน "
                              "ในหน้าตั้งค่าของแอปได้เลย")

    def _download_progress(self, done: int, total: int) -> None:
        mb = done / 1e6
        self.online_status.setText(f"กำลังดาวน์โหลด cloudflared {mb:.1f}" + (f" / {total / 1e6:.1f}" if total else "") + " MB …")

    def _show_online(self) -> None:
        state = self.hub.online_state
        on = state in (tunnels.ON, tunnels.STARTING)
        self.online_btn.setEnabled(not self.hub.joined)
        self.online_pick.setEnabled(not self.hub.joined)
        self.online_btn.setText("ปิดออนไลน์" if on else "เปิดออนไลน์")
        self.online_btn.setProperty("kind", "" if on else "primary")
        self.online_btn.style().unpolish(self.online_btn)
        self.online_btn.style().polish(self.online_btn)
        self.online_copy.setEnabled(self.hub.online)
        self.invite_btn.setEnabled(self.hub.online)
        for w in (self.online_mode, self.online_token, self.online_url):
            w.setEnabled(not on and not self.hub.joined)
        if self.hub.online:
            pair = ("เครื่องใหม่นอกโรงงาน: กด <b>เชิญเครื่องใหม่</b> แล้วส่งข้อความทาง LINE (ลิงก์ละ 1 เครื่อง) · "
                    "เครื่องที่จับคู่ในโรงงานแล้ว กด <b>ใช้นอกโรงงาน</b> ในหน้าตั้งค่าของแอป")
            quick = (" · ลิงก์ชั่วคราวเปลี่ยนทุกครั้งที่เปิดใหม่ – มือถือรับลิงก์ใหม่เองเมื่อเปิดแอปใน Wi-Fi โรงงาน"
                     if self.hub.option("online_mode") == tunnels.QUICK else "")
            short = self.hub.short_url
            link = (f"<b style='font-size:13pt'>{short}</b> <span style='color:#6B7A90'>(ลิงก์สั้น · เต็ม "
                    f"{self.hub.online_url()})</span>" if short else self.hub.online_url())
            text = (f"<b style='color:{theme.STATUS_COLORS['พร้อม']}'>● ออนไลน์</b> {link}<br>"
                    f"<span style='color:#6B7A90'>{pair}{quick} · เลือก ออนไลน์ ในช่องใต้ QR เพื่อให้ QR เป็นลิงก์ออนไลน์</span>")
        elif state == tunnels.STARTING:
            text = "กำลังเปิด…" if not self.hub.downloading else self.online_status.text() or "กำลังดาวน์โหลด cloudflared …"
        elif self.hub.online_error:
            text = f"<b style='color:{theme.STATUS_COLORS['ขาด']}'>เปิดไม่ได้</b> – {html.escape(self.hub.online_error)}"
        elif self.hub.joined:
            text = "เปิด / ปิดลิงก์ออนไลน์ที่เครื่องหลัก"
        else:
            text = "ปิดอยู่ – มือถือใช้ได้เฉพาะใน Wi-Fi โรงงาน"
        self.online_status.setText(text)

    # ---- อุปกรณ์ ----------------------------------------------------------------------------------------
    def _devices_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 10, 0, 0)
        row = QHBoxLayout()
        self.role_btn = button("เปลี่ยนบทบาท…", tooltip="หน้างานผลิต / สโตร์ / วางแผน / ดูอย่างเดียว")
        self.role_btn.clicked.connect(self.change_role)
        row.addWidget(self.role_btn)
        self.station_btn = button("ตั้งสถานี…", tooltip="สถานีที่คนนี้ทำงาน (คิวของฉันในหน้าแรกของแอป)")
        self.station_btn.clicked.connect(self.change_station)
        row.addWidget(self.station_btn)
        self.right_btn = button("ให้ / ถอนสิทธิ์ยืนยัน", tooltip="เครื่องที่มีสิทธิ์ยืนยันใบเบิก / รับ / หยิบ บนมือถือได้ (บทบาทสโตร์ / วางแผน) – "
                                "ใบปรับยอดจากการนับยังยืนยันที่คอมเท่านั้น")
        self.right_btn.clicked.connect(self.toggle_confirm)
        row.addWidget(self.right_btn)
        self.revoke_btn = button("ยกเลิกสิทธิ์ / คืนสิทธิ์", tooltip="เครื่องที่ถูกยกเลิกใช้แอปไม่ได้จนกว่าจะคืนสิทธิ์")
        self.revoke_btn.clicked.connect(self.toggle_revoke)
        row.addWidget(self.revoke_btn)
        self.remove_btn = button("ลบเครื่อง", "danger", "ลบออกจากรายการ (ต้องจับคู่ใหม่ถ้าจะใช้อีก)")
        self.remove_btn.clicked.connect(self.remove_device)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.devices = table(["ชื่อ", "บทบาท", "สถานี", "ใช้ล่าสุด", "IP", "จับคู่เมื่อ", "ยืนยันบนมือถือ", "สถานะ"],
                             [150, 125, 70, 130, 105, 130, 110])
        empty_hint(self.devices, "ยังไม่มีมือถือที่จับคู่ – สแกน QR ในแท็บ เชื่อมต่อมือถือ")
        self.devices.itemSelectionChanged.connect(self._device_buttons)
        lay.addWidget(self.devices, 1)
        self.devices_note = QLabel("มือถือจับคู่กับเครื่องหลัก – เปลี่ยนบทบาท สิทธิ์ และลบเครื่องได้ที่เครื่องหลักเท่านั้น")
        self.devices_note.setObjectName("Hint")
        self.devices_note.setWordWrap(True)
        lay.addWidget(self.devices_note)
        return w

    # ---- งานจากมือถือ ---------------------------------------------------------------------------------------
    def _inbox_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 10, 0, 0)
        row = QHBoxLayout()
        self.inbox_filter = QComboBox()
        self.inbox_filter.addItem("รอดำเนินการ", "open")
        self.inbox_filter.addItem("ทั้งหมด", "all")
        self.inbox_filter.currentIndexChanged.connect(self._fill_inbox)
        row.addWidget(self.inbox_filter)
        self.confirm_btn = button("ยืนยัน → บันทึกเอกสาร", "primary",
                                  "นับสต็อก → ใบปรับยอด AJ (เฉพาะส่วนต่าง) · หยิบของ → ใบ PD จ่ายชิ้นส่วนประกอบกระบะ – ยอดเปลี่ยนทันที")
        self.confirm_btn.clicked.connect(self.confirm_post)
        row.addWidget(self.confirm_btn)
        self.draft_btn = button("ยืนยันเป็นร่าง", tooltip="สร้างเอกสารร่างไว้ตรวจในหน้า เบิก / รับ สต็อก ก่อนบันทึก")
        self.draft_btn.clicked.connect(self.confirm_draft)
        row.addWidget(self.draft_btn)
        self.reject_btn = button("ไม่ใช้", tooltip="ปิดรายการโดยไม่ทำเอกสาร")
        self.reject_btn.clicked.connect(self.reject)
        row.addWidget(self.reject_btn)
        self.solve_btn = button("แก้แล้ว", tooltip="ปิดการแจ้งปัญหา")
        self.solve_btn.clicked.connect(self.solve)
        row.addWidget(self.solve_btn)
        row.addStretch(1)
        lay.addLayout(row)
        split = QSplitter(Qt.Vertical)
        self.inbox = table(["เวลา", "ประเภท", "จาก", "งาน / รายละเอียด", "สถานะ", "เอกสาร"], [140, 100, 140, 420, 100])
        empty_hint(self.inbox, "ยังไม่มีรายการจากมือถือ – ผลนับสต็อก การหยิบของ และการแจ้งปัญหาจะขึ้นที่นี่")
        self.inbox.itemSelectionChanged.connect(self._show_lines)
        split.addWidget(self.inbox)
        self.lines = table(["รหัส", "รายการ", "ตำแหน่ง", "นับได้ / หยิบ", "ในระบบตอนนับ", "ต่าง", "ยอดตอนนี้", "หมายเหตุ"],
                           [160, 240, 100, 100, 110, 80, 100])
        split.addWidget(self.lines)
        split.setSizes([300, 220])
        lay.addWidget(split, 1)
        return w

    # ---- ผังสโตร์ --------------------------------------------------------------------------------------------
    def _map_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 10, 0, 0)
        hint = QLabel("ตำแหน่งเก็บเขียนแบบ <b>โซน-ชั้นวาง-ช่อง</b> เช่น <b>P-POST-04</b> (ชั้นวาง P-POST ช่อง 4) · ตั้งชั้นวางที่นี่ให้ AR "
                      "ชี้ทางจากป้ายที่กล้องเห็นไปยังช่องของชิ้นที่ต้องหยิบ (ซ้าย/ขวา · ขึ้น/ลง) · เลขช่องเรียงตามชั้นล่างก่อน "
                      "เช่น 4 ช่องต่อชั้น: ช่อง 5 = ชั้นที่ 2 ช่องแรก")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout()
        auto = button("หาชั้นวางจากตำแหน่งเก็บ", tooltip="เพิ่มชั้นวางจากตำแหน่งเก็บที่ตั้งไว้แล้วในสโตร์ (ที่ยังไม่มีในผัง)")
        auto.clicked.connect(self.auto_racks)
        row.addWidget(auto)
        add = button("เพิ่มชั้นวาง")
        add.clicked.connect(self.add_rack)
        row.addWidget(add)
        self.del_rack_btn = button("ลบชั้นวางที่เลือก", "danger")
        self.del_rack_btn.clicked.connect(self.remove_racks)
        row.addWidget(self.del_rack_btn)
        row.addStretch(1)
        self.per_page = QComboBox()
        for n, text in ((4, "4 ป้าย/A4 (A6)"), (2, "2 ป้าย/A4 (A5)"), (1, "1 ป้าย/A4"), (8, "8 ป้าย/A4")):
            self.per_page.addItem(text, n)
        row.addWidget(self.per_page)
        labels = button("พิมพ์ป้ายตำแหน่ง (QR ใหญ่)…", "primary", "ป้ายทุกช่องของชั้นวางที่เลือก (ไม่เลือก = ทุกชั้นวาง) – ติดที่ช่องให้ AR อ่านได้จากระยะไกล")
        labels.clicked.connect(self.print_labels)
        row.addWidget(labels)
        lay.addLayout(row)
        split = QSplitter(Qt.Horizontal)
        self.racks = table(RACK_HEADERS, [110, 150, 70, 60, 110, 80, 80, 90, 110], editable=True)
        empty_hint(self.racks, "ยังไม่มีชั้นวางในผัง – กด หาชั้นวางจากตำแหน่งเก็บ")
        self.racks.itemChanged.connect(self._rack_edited)
        split.addWidget(self.racks)
        self.map_view = StoreMapView()
        split.addWidget(self.map_view)
        split.setSizes([760, 340])
        lay.addWidget(split, 1)
        return w

    # ---- show --------------------------------------------------------------------------------------------------
    def refresh(self) -> None:
        running = self.hub.running
        self.toggle_btn.setText("ปิดการเชื่อมต่อมือถือ" if running else "เปิดใช้งานมือถือ")
        self.toggle_btn.setProperty("kind", "" if running else "primary")
        self.toggle_btn.style().unpolish(self.toggle_btn)
        self.toggle_btn.style().polish(self.toggle_btn)
        if running:
            n = len(self._phones())
            self.status.setText(f"● เปิดอยู่ · {self.hub.app_url(self._ip())} · {n} เครื่อง")
            color = theme.STATUS_COLORS["พร้อม"]
        elif self.hub.joined:
            self.status.setText(f"ใช้ร่วมกับเครื่องหลัก {self.hub.main_pc()[0]}".strip())
            color = theme.STATUS_COLORS["พร้อม"]
        else:
            self.status.setText("ปิดอยู่" + (f" – {self.hub.error}" if self.hub.error else ""))
            color = theme.STATUS_COLORS["ขาด"] if self.hub.error else theme.MUTED
        self.status.setStyleSheet(f"QLabel#StatusChip {{ background: {color}; }}")
        self._show_ports()
        current = self._ip()
        self.address.blockSignals(True)
        self.address.clear()
        for ip in self.hub.addresses():
            self.address.addItem(f"คอมเครื่องนี้: {ip}", ip)
        if self.hub.online:
            self.address.addItem(f"ออนไลน์ (นอกโรงงาน): {self.hub.short_url or self.hub.online_url()}", ONLINE)
        if current:
            self.address.setCurrentIndex(max(0, self.address.findData(current)))
        self.address.setVisible(self.address.count() > 1)
        self.address.blockSignals(False)
        self.new_code_btn.setEnabled(running)
        self.copy_btn.setEnabled(running or bool(self.hub.main_pc()[1]))
        self._show_online()
        self._show_steps()
        self._show_qr()
        self._fill_devices()
        self._fill_inbox()
        self._fill_racks()
        info = certs.info(self.hub.folder / "certs")
        if info["ca"]:
            self.cert_info.setText(f"ใบรับรองหลัก ใช้ได้ถึง {info['ca_until']}<br>ใบรับรองเซิร์ฟเวอร์ ถึง {info['server_until']} "
                                   f"({', '.join(info['server_ips'])})<br><span style='color:#6B7A90'>ลายนิ้วมือ SHA-256: "
                                   f"{info['ca_fingerprint'][:47]}…</span>")
        else:
            self.cert_info.setText("ยังไม่มี – สร้างให้อัตโนมัติเมื่อเปิดใช้งานมือถือครั้งแรก")
        pending = self.hub.pending()
        self.tabs.setTabText(2, f"งานจากมือถือ ({pending})" if pending else "งานจากมือถือ")
        window = self.window()
        if hasattr(window, "set_nav_badge"):
            window.set_nav_badge("mobile", pending)

    def _show_ports(self) -> None:
        """The ports as they are set now, and whose they are: on a joined PC everything here belongs to the main one."""
        joined, main = self.hub.joined, self.state.role == "main"
        ports = (int(self.hub.option("port")), int(self.hub.option("http_port")))
        if ports != self._ports_shown:  # not what somebody is typing just now
            self._ports_shown = ports
            self.port.setValue(ports[0])
            self.http_port.setValue(ports[1])
        for w in (self.toggle_btn, self.port, self.http_port, self.apply_btn, self.renew_btn, self.count_direct,
                  self.remote_pair, self.online_short, self.online_auto):
            w.setEnabled(not joined)
        self.autostart.blockSignals(True)
        self.autostart.setChecked(bool(self.hub.option("autostart")))
        self.autostart.blockSignals(False)
        self.autostart.setEnabled(not joined and not main)
        self.autostart.setToolTip("เครื่องหลักเปิดการเชื่อมต่อทุกครั้ง เพราะคอมเครื่องอื่นและมือถือใช้ข้อมูลจากเครื่องนี้" if main else "")
        if joined:
            name, url = self.hub.main_pc()
            text = (f"มือถือและพอร์ตตั้งที่เครื่องหลัก <b>{html.escape(name)}</b> · ที่อยู่แอปมือถือ {html.escape(url)}"
                    f" · หน้าติดตั้ง {html.escape(self.hub.main_setup_url())}" if url
                    else "มือถือและพอร์ตตั้งที่เครื่องหลัก")
        else:
            text = html.escape(self.hub.notice)
        self.port_note.setText(text)
        self.port_note.setVisible(bool(text))

    def _ip(self) -> str:
        data = self.address.currentData() if self.address.count() else None
        if data == ONLINE and not self.hub.online:
            data = None
        return data or (self.hub.addresses()[0] if self.hub.addresses() else "")

    def _link(self) -> str:
        """The link of the QR: the setup page on the Wi-Fi, or the app itself online (with the pairing code only when
        pairing from outside is allowed - else the phones pair on the Wi-Fi first). On a joined PC: the main PC."""
        if self.hub.joined:
            return self.hub.main_pc()[1]
        if self._ip() == ONLINE:
            s = self.hub.service
            code = s.pair_code if s.pairing_open and self.hub.option("remote_pair") else ""
            if not code:
                return self.hub.share_url()  # the short link: a QR easier to read
            return self.hub.online_url() + "/" + f"#pair={code}"
        return self.hub.setup_url(self._ip())

    def _show_steps(self) -> None:
        """On a joined PC the data, the ports and new phones are at the main PC."""
        text = self._steps_here
        if self.hub.joined:
            name = html.escape(self.hub.main_pc()[0])
            text = (f"<p>ข้อมูลอยู่ที่เครื่องหลัก <b>{name}</b> มือถือต่อกับเครื่องนั้น ไม่ได้ต่อกับคอมเครื่องนี้</p>"
                    "<p><b>มือถือเครื่องใหม่:</b> จับคู่ที่หน้านี้ของเครื่องหลัก</p>"
                    "<p>QR ทางซ้ายใช้เปิดแอปบนมือถือที่ติดตั้งแล้วเท่านั้น</p>")
        if self.steps.text() != text:
            self.steps.setText(text)

    def _show_qr(self, *_args) -> None:
        if self.hub.joined:
            name, url = self.hub.main_pc()
            self.code.setText("")
            self.qr.setToolTip(url)
            if url:
                self.qr.setPixmap(QPixmap.fromImage(qr_image(url, 300)))
            else:
                self.qr.setPixmap(QPixmap())
                self.qr.setText("ยังไม่รู้ที่อยู่ของเครื่องหลัก")
            self.code_left.setText(f"แอปมือถือของเครื่องหลัก {name}\nจับคู่เครื่องใหม่: ใช้ QR ที่หน้านี้ของเครื่องหลัก")
            return
        if not self.hub.running:
            self.qr.setPixmap(QPixmap())
            self.qr.setText("กด เปิดใช้งานมือถือ ก่อน")
            self.code.setText("")
            self.code_left.setText("")
            return
        url = self._link()
        self.qr.setPixmap(QPixmap.fromImage(qr_image(url, 300)))
        self.qr.setToolTip(url)
        code = self.hub.service.pair_code if self.hub.service.pairing_open else ""
        self.code.setText(f"{code[:4]} {code[4:]}" if code else "")
        self._tick()

    def _tick(self) -> None:
        if not self.hub.running:
            return
        s = self.hub.service
        if s.pairing_open and s.pair_expires is not None:
            left = int((s.pair_expires - datetime.now()).total_seconds())
            self.code_left.setText(f"รหัสจับคู่ใช้ได้อีก {left // 60}:{left % 60:02d} นาที · {self._link()}")
        else:
            if self.code.text():
                self.code.setText("")
                self.qr.setPixmap(QPixmap.fromImage(qr_image(self._link(), 300)))
            self.code_left.setText("รหัสหมดเวลา – กด สร้างรหัสจับคู่ใหม่ (เครื่องที่จับคู่แล้วใช้ต่อได้)")

    def _phones(self) -> list:
        """The rows of the table. The other PCs are in the same list of the data, and on the page ตั้งค่า."""
        return [d for d in self.hub.service.data.devices if d.role != PC_ROLE]

    def _fill_devices(self) -> None:
        devices = self._phones()
        rows = [[d.name, ROLES.get(d.role, d.role), d.station or "-", _when(d.last_seen), d.last_ip, _when(d.created), "ได้" if d.may_confirm else "-",
                 "ยกเลิกสิทธิ์" if d.revoked else "ใช้งาน"] for d in devices]
        selected = {devices[r].id for r in selected_rows(self.devices) if r < len(devices)} if self.devices.rowCount() else set()
        fill(self.devices, rows, data=[d.id for d in devices])
        for r, d in enumerate(devices):
            if d.id in selected:
                self.devices.selectRow(r)
        self._device_buttons()

    def _device_buttons(self) -> None:
        joined = self.hub.joined  # the phones are looked after at the main PC
        self.devices_note.setVisible(joined)
        on = bool(selected_rows(self.devices)) and not joined
        for b in (self.role_btn, self.station_btn, self.revoke_btn, self.remove_btn):
            b.setEnabled(on)
        d = self._device()
        self.right_btn.setEnabled(on and d is not None and d.role in CONFIRM_ROLES and not d.revoked)

    def _subs(self) -> list:
        subs = list(reversed(self.hub.service.data.inbox))
        if self.inbox_filter.currentData() == "open":
            subs = [s for s in subs if s.is_open]
        return subs

    def _fill_inbox(self, *_args) -> None:
        subs = self._subs()
        rows = [[_when(s.created), KIND_NAMES.get(s.kind, s.kind), s.by, s.summary(), s.status, s.doc_no] for s in subs]
        fill(self.inbox, rows, status_col=4, data=[s.id for s in subs])
        self._show_lines()

    def _selected_sub(self):
        rows = selected_rows(self.inbox)
        subs = self._subs()
        return subs[rows[0]] if rows and rows[0] < len(subs) else None

    def _show_lines(self) -> None:
        sub = self._selected_sub()
        rows = []
        if sub is not None and sub.kind == "count":
            from ...core.catalog import code_finder

            find = code_finder(self.state.stock)
            for ln in sub.lines:
                item = find(ln["code"])
                rows.append([ln["code"], ln.get("name", ""), ln.get("location", ""), ln["counted"], ln["system"],
                             f"{ln['diff']:+g}" if ln.get("diff") else "ตรง", item.on_hand if item else "-", ln.get("note", "")])
        elif sub is not None and sub.kind == "doc":
            from ...core.catalog import code_finder

            find = code_finder(self.state.stock)
            out = sub.step in ("PD", "OU")
            for ln in sub.lines:
                item = find(ln["code"])
                short = out and item is not None and item.on_hand < ln["qty"]
                rows.append([ln["code"], ln.get("name", ""), ln.get("location", ""), ln["qty"], "", "",
                             item.on_hand if item else "-", ("คงเหลือไม่พอ · " if short else "") + ln.get("note", "")])
        elif sub is not None and sub.kind == "pick":
            for ln in sub.lines:
                rows.append([ln["code"], ln.get("name", ""), ln.get("location", ""), ln["qty"], "", "",
                             "", "สแกนยืนยันแล้ว" if ln.get("verified") else "ไม่ได้สแกนยืนยัน"])
        elif sub is not None:
            rows.append([sub.code, sub.name, sub.step, "", "", "", "", sub.text])
        fill(self.lines, rows)
        is_open = sub is not None and sub.is_open
        self.confirm_btn.setEnabled(is_open and sub.kind != "problem")
        self.draft_btn.setEnabled(is_open and sub.kind != "problem")
        self.reject_btn.setEnabled(is_open)
        self.solve_btn.setEnabled(is_open and sub.kind == "problem")

    def _fill_racks(self) -> None:
        self._filling = True
        racks = self.hub.service.data.store_map.racks
        self._racks_seen = [Rack.from_dict(r.to_dict()) for r in racks]  # as they are shown, whatever comes in meanwhile
        self.racks.setRowCount(len(racks))
        for r, rack in enumerate(racks):
            values = [rack.code, rack.name, rack.aisle, SIDE_TEXT.get(rack.side, "ซ้าย"), rack.order, rack.levels, rack.slots]
            for c, v in enumerate(values):
                self.racks.setItem(r, c, QTableWidgetItem(str(v)))
            for c, on in ((7, rack.bottom_first), (8, rack.left_to_right)):
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if on else Qt.Unchecked)
                self.racks.setItem(r, c, item)
        self.racks.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self._filling = False
        self.map_view.set_racks(racks)

    # ---- actions -----------------------------------------------------------------------------------------------
    def toggle(self) -> None:
        if self.hub.running:
            if self.state.role == "main" and QMessageBox.question(
                    self, "ปิดการเชื่อมต่อ", "เครื่องนี้เป็นเครื่องหลัก – ถ้าปิด คอมเครื่องอื่นและมือถือจะบันทึกข้อมูลไม่ได้\nปิดหรือไม่?") \
                    != QMessageBox.Yes:
                return
            self.hub.stop()
            self.state.notify("ปิดการเชื่อมต่อมือถือแล้ว")
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok = self.hub.start()
        finally:
            QGuiApplication.restoreOverrideCursor()
        if not ok:
            self._not_started()
            return
        self.tabs.setCurrentIndex(0)
        self.state.notify(f"เปิดใช้งานมือถือแล้ว – สแกน QR บนจอด้วยมือถือ ({self.hub.app_url(self._ip())})")

    def _not_started(self) -> None:
        """Why the connection does not open; when this program already runs here for somebody else: offer its data."""
        if not self.hub.other_program or self.state.role != "alone":
            self.actions.error("เปิดการเชื่อมต่อมือถือไม่ได้", self.hub.error)
            return
        if QMessageBox.question(self, "โปรแกรมนี้เปิดอยู่แล้วบนเครื่องนี้", f"{self.hub.error}\n\n"
                                "ไปที่หน้า ตั้งค่า เพื่อใช้ข้อมูลร่วมกับโปรแกรมที่เปิดอยู่แล้วหรือไม่?") == QMessageBox.Yes:
            if hasattr(self.window(), "go"):
                self.window().go("settings")
            self.join_wanted.emit(self.hub.other_program)

    def _autostart_toggled(self, on: bool) -> None:
        self.hub.set_options(autostart=bool(on))

    def _count_direct_clicked(self, on: bool) -> None:
        # turning it on gives phones a right of accounting: only a person who has it may
        if not self._allowed(Perm.DEVICE_ADMIN) or (on and not self._allowed(Perm.DOC_POST_AJ)):
            self.count_direct.setChecked(not on)
            return
        self.state.log("phone.count_direct", "option", "count_direct", {"on": not on}, {"on": on})
        self.hub.set_options(count_direct=bool(on))
        self.hub.service.bump("device")  # the phones read it again

    def _allowed(self, perm) -> bool:
        if self.state.can(perm):
            return True
        self.actions.error("ไม่มีสิทธิ์", denied(self.state, perm))
        return False

    def new_code(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        choices = ["ให้มือถือเลือก (หน้างานผลิต / สโตร์ / ดูอย่างเดียว)", *ROLES.values()]
        name, ok = QInputDialog.getItem(self, "รหัสจับคู่ใหม่", "บทบาทของเครื่องที่จะจับคู่ด้วยรหัสนี้", choices, 0, False)
        if not ok:
            return
        role = next((k for k, v in ROLES.items() if v == name), "")
        self.hub.service.new_pair_code(role=role)
        self.state.log("device.pair_code", "device", "", after={"role": role or "phone chooses"})
        self._show_qr()

    def copy_link(self) -> None:
        QGuiApplication.clipboard().setText(self._link())
        self.state.notify("คัดลอกลิงก์แล้ว – ส่งให้มือถือแล้วเปิดในเบราว์เซอร์")

    def apply_ports(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        port, http_port = self.port.value(), self.http_port.value()
        if port == http_port:
            self.actions.error("ใช้พอร์ตนี้ไม่ได้", "พอร์ตแอป กับ พอร์ตหน้าติดตั้ง ต้องเป็นคนละเลข")
            return
        paired = any(not d.revoked for d in self.hub.service.data.devices)
        if port != int(self.hub.option("port")) and paired and QMessageBox.question(
                self, "เปลี่ยนพอร์ต", f"เปลี่ยนพอร์ตแอปเป็น {port}?\n\nมือถือที่จับคู่แล้วต้องเปิดที่อยู่ใหม่" + self._pcs_after(
                    f"จะติดต่อเครื่องนี้ไม่ได้ จนกว่าจะกด ตั้งค่า › คอมหลายเครื่อง › เปลี่ยนที่อยู่ ที่คอมเครื่องนั้น แล้วใส่ :{port} ต่อท้ายที่อยู่ "
                    "(ไม่ต้องใช้รหัสใหม่)")) != QMessageBox.Yes:
            return
        self.hub.set_options(port=port, http_port=http_port)
        if self.hub.running and not self.hub.restart():
            self._not_started()
        self.refresh()

    def _pcs_after(self, what: str) -> str:
        """The joined PCs a change here cuts off, by name, and what a person has to do there."""
        names = [d.name for d in self.hub.service.pcs() if not d.revoked] if self.state.role == "main" else []
        return f"\n\nคอมที่เชื่อมอยู่ {len(names)} เครื่อง ({', '.join(names[:8])}) {what}" if names else ""

    def renew_cert(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        if QMessageBox.question(self, "สร้างใบรับรองใหม่", "มือถือทุกเครื่องจะต้องติดตั้งใบรับรองใหม่ก่อนใช้แอปต่อ" + self._pcs_after(
                "จะดูได้อย่างเดียว จนกว่าจะเชื่อมใหม่ด้วยรหัสใหม่ (ที่เครื่องนี้: ตั้งค่า › คอมหลายเครื่อง › + เพิ่มคอม แล้วที่คอมเครื่องนั้นกด เชื่อมใหม่)")
                + "\n\nสร้างใหม่หรือไม่?") != QMessageBox.Yes:
            return
        folder = self.hub.folder / "certs"
        for name in ("ca.pem", "ca.key", "server.pem", "server.key"):
            (folder / name).unlink(missing_ok=True)
        if self.hub.running:
            self.hub.restart()
        self.refresh()

    def _device(self):
        rows, devices = selected_rows(self.devices), self._phones()
        return devices[rows[0]] if rows and rows[0] < len(devices) else None

    def change_role(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        d = self._device()
        if d is None:
            return
        names = list(ROLES.values())
        name, ok = QInputDialog.getItem(self, "บทบาท", f"บทบาทของ {d.name}", names, names.index(ROLES.get(d.role, names[0])), False)
        if ok:
            role = next(k for k, v in ROLES.items() if v == name)
            self.state.log("device.role", "device", d.id, {"role": d.role}, {"role": role})
            self.hub.service.set_device(d.id, role=role)

    def change_station(self) -> None:
        d = self._device()
        if d is None:
            return
        options = ["(ไม่ระบุ)", *STEPS]
        name, ok = QInputDialog.getItem(self, "สถานี", f"สถานีของ {d.name}", options,
                                        options.index(d.station) if d.station in options else 0, False)
        if ok:
            self.hub.service.set_device(d.id, station="" if name == options[0] else name)

    def toggle_confirm(self) -> None:
        """This phone may confirm เบิก / รับ / หยิบ itself - given and taken here only."""
        d = self._device()
        if d is None or not self._allowed(Perm.DEVICE_ADMIN):
            return
        give = not d.can_confirm
        if give and QMessageBox.question(self, "ให้สิทธิ์ยืนยัน", f"ให้ {d.name} ยืนยันใบเบิก / รับ / หยิบ บนมือถือได้?\n\nยอดสต็อกเปลี่ยนทันทีที่กดยืนยัน "
                                         "และทุกครั้งบันทึกชื่อเครื่องไว้ในประวัติ (ใบปรับยอดยังให้บัญชียืนยันที่คอม)") != QMessageBox.Yes:
            return
        self.state.log("device.confirm_right", "device", d.id, {"can_confirm": d.can_confirm}, {"can_confirm": give})
        self.hub.service.set_device(d.id, can_confirm=give)

    def open_submission(self, sub_id: str) -> None:
        """Show one thing a phone sent (from another page)."""
        self.tabs.setCurrentIndex(2)
        if all(s.id != sub_id for s in self._subs()):
            self.inbox_filter.setCurrentIndex(1)
        for r, s in enumerate(self._subs()):
            if s.id == sub_id:
                self.inbox.selectRow(r)
                self.inbox.scrollToItem(self.inbox.item(r, 0))

    def toggle_revoke(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        d = self._device()
        if d is not None:
            self.state.log("device.revoke" if not d.revoked else "device.restore", "device", d.id)
            self.hub.service.set_device(d.id, revoked=not d.revoked)

    def remove_device(self) -> None:
        if not self._allowed(Perm.DEVICE_ADMIN):
            return
        d = self._device()
        if d is not None and QMessageBox.question(self, "ลบเครื่อง", f"ลบ {d.name}? เครื่องนี้จะใช้แอปไม่ได้จนกว่าจะจับคู่ใหม่") \
                == QMessageBox.Yes:
            self.hub.service.remove_device(d.id)

    def confirm_post(self) -> None:
        self.confirm(True)

    def confirm_draft(self) -> None:
        self.confirm(False)

    def confirm(self, post: bool) -> None:
        if not self._allowed(Perm.PHONE_CONFIRM):
            return
        sub = self._selected_sub()
        if sub is None:
            return
        try:
            doc = self.hub.service.confirm(sub.id, self.state.who() or "คอม", post=post, actor=self.state.actor)
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.actions.error("ยืนยันไม่ได้", str(e))
            return
        if doc is None:
            self.state.notify("ยืนยันแล้ว – ยอดนับตรงกับระบบทุกรายการ ไม่ต้องทำเอกสาร")
        elif post:
            self.state.notify(f"บันทึก {doc.doc_no} {doc.type_name} แล้ว – ส่งออกร่างเพื่อคีย์เข้า Express ได้ที่หน้า เบิก / รับ สต็อก")
        else:
            self.state.notify(f"ร่าง {doc.doc_no} แล้ว – ตรวจแล้วกด บันทึก ในหน้า เบิก / รับ สต็อก")
            self.state.ledger_changed.emit()

    def reject(self) -> None:
        if not self._allowed(Perm.PHONE_CONFIRM):
            return
        sub = self._selected_sub()
        if sub is not None:
            self.hub.service.reject(sub.id, self.state.who() or "คอม")
            if self.state.role != "joined":  # the main PC writes it down itself
                self.state.log("phone.reject", "submission", sub.id)

    def solve(self) -> None:
        sub = self._selected_sub()
        if sub is not None:
            self.hub.service.solve_problem(sub.id, self.state.who() or "คอม")

    def _phone_event(self, kind: str, payload) -> None:
        if kind == "problem":
            QApplication.beep()
            self.state.notify(f"⚠ แจ้งปัญหาจากมือถือ ({payload.by}): {payload.summary()}")
        elif kind in ("count", "pick", "doc") and payload is not None:
            self.state.notify(f"มือถือส่ง{KIND_NAMES[kind]}มา ({payload.by}) – ยืนยันที่หน้า งานวันนี้ หรือ มือถือ & AR")
        elif kind == "counted" and payload is not None and payload.lines:
            ln = payload.lines[0]
            self.state.notify(f"มือถือบันทึกยอดนับ ({payload.by}): {ln['code']} {ln['system']:g} → {ln['counted']:g}"
                              + (f" · {payload.doc_no}" if payload.doc_no else " · ตรงกับระบบ"))
        elif kind == "count_sample" and payload is not None:
            self.state.notify(f"มือถือส่งรูปนับอัตโนมัติมาตรวจ ({payload.get('by')}: ระบบนับ {payload.get('found')} · จริง "
                              f"{payload.get('real')}) – เก็บที่ {self.hub.folder / 'count_samples' / payload.get('file', '')}")
        elif kind == "device" and payload is not None:
            self.state.notify(f"จับคู่ / แก้ไขเครื่อง {payload.name} แล้ว")

    # ---- store map ---------------------------------------------------------------------------------------------
    def _cell(self, r: int, c: int) -> str:
        item = self.racks.item(r, c)
        return item.text().strip() if item else ""

    def _ticked(self, r: int, c: int) -> bool:
        item = self.racks.item(r, c)
        return item is not None and item.checkState() == Qt.Checked

    def _rack_in_table(self, r: int) -> Rack:
        side = self._cell(r, 3)
        return Rack.from_dict({"code": self._cell(r, 0), "name": self._cell(r, 1), "aisle": self._cell(r, 2) or 1,
                               "side": "R" if side.startswith(("ข", "R", "r")) else "L", "order": self._cell(r, 4) or 1,
                               "levels": self._cell(r, 5) or 1, "slots": self._cell(r, 6) or 0, "bottom_first": self._ticked(r, 7),
                               "left_to_right": self._ticked(r, 8)})

    def _change_racks(self, racks: list[Rack]) -> None:
        """What was done to the racks of the table, and nothing else: another PC may have changed others meanwhile."""
        with shown_again(self, self._fill_racks):
            self.hub.service.set_racks([r for r in racks if r.code], self._racks_seen)

    def _rack_edited(self, item) -> None:
        if self._filling or item.row() >= len(self._racks_seen):
            return
        racks = list(self._racks_seen)
        racks[item.row()] = self._rack_in_table(item.row())
        self._change_racks(racks)
        now = self.hub.service.data.store_map.racks
        if len(now) == self.racks.rowCount():
            self._racks_seen = [Rack.from_dict(r.to_dict()) for r in now]
            self.map_view.set_racks(now)
        else:  # a rack less, or others came meanwhile
            QTimer.singleShot(0, self, self._fill_racks)

    def auto_racks(self) -> None:
        before = len(self._racks_seen)
        racks = racks_from_locations(self.hub.service.all_locations(), self._racks_seen)
        self._change_racks(racks)
        self.refresh()
        added = len(racks) - before
        self.state.notify(f"เพิ่ม {added} ชั้นวางจากตำแหน่งเก็บ" if added else "ไม่มีชั้นวางใหม่จากตำแหน่งเก็บ (ตั้งตำแหน่งที่หน้า สโตร์ → ชิ้นส่วนพร้อมประกอบ)")

    def add_rack(self) -> None:
        code, ok = QInputDialog.getText(self, "เพิ่มชั้นวาง", "รหัสชั้นวาง (ตำแหน่งเก็บส่วนหน้า เช่น P-POST):")
        if ok and code.strip():
            racks = list(self._racks_seen)
            aisle = max((r.aisle for r in racks), default=1)
            racks.append(Rack.from_dict({"code": code, "aisle": aisle, "order": len([r for r in racks if r.aisle == aisle]) + 1}))
            self._change_racks(racks)
            self.refresh()

    def remove_racks(self) -> None:
        rows = set(selected_rows(self.racks))
        if rows:
            self._change_racks([r for i, r in enumerate(self._racks_seen) if i not in rows])
            self.refresh()

    def location_labels(self) -> list[tuple[str, str, str]]:
        """(QR text, location, line under it) of every slot of the chosen racks, else of every rack."""
        racks = self.hub.service.data.store_map.racks
        rows = selected_rows(self.racks)
        chosen = [racks[r] for r in rows if r < len(racks)] or list(racks)
        known = self.hub.service.all_locations()
        out: dict[str, tuple[str, str, str]] = {}
        for rack in chosen:
            slots = rack.levels * rack.slots if rack.slots else 0
            locs = [f"{rack.code}-{n:02d}" for n in range(1, slots + 1)] if slots else \
                [loc for loc in known if parse_location(loc, racks).rack_code == rack.code]
            for loc in locs:
                slot = parse_location(loc, racks)
                where = " · ".join(x for x in (rack.name, f"ชั้นที่ {slot.level}" if rack.levels > 1 and slot.level else "",
                                                 f"ช่อง {slot.column}" if slot.column else "") if x)
                out[loc] = (location_payload(loc, rack.name), loc, where or rack.where)
        return list(out.values())

    def print_labels(self) -> None:
        labels = self.location_labels()
        if not labels:
            self.actions.error("ยังไม่มีตำแหน่ง", "เพิ่มชั้นวางในผัง (ใส่จำนวนชั้นและช่องต่อชั้น) หรือ ตั้งตำแหน่งเก็บในสโตร์ก่อน")
            return
        path, _ = QFileDialog.getSaveFileName(self, "ป้ายตำแหน่ง (AR)", "ป้ายตำแหน่ง_AR.pdf", "PDF (*.pdf)")
        if not path:
            return
        n = write_location_labels_pdf(path, labels, self.per_page.currentData())
        self.state.notify(f"ป้ายตำแหน่ง {n} ป้าย → {path}")
        open_document(path)
