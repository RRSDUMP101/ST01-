"""Colours, fonts and the Qt style sheet of the app."""

from __future__ import annotations

import platform
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase

NAVY = "#1F4E79"
NAVY_DARK = "#16324F"
NAVY_DEEP = "#0F2238"
ACCENT = "#F28C28"
BG = "#F4F6FA"
CARD = "#FFFFFF"
BORDER = "#DDE3EC"
TEXT = "#1E2A3A"
MUTED = "#6B7A90"

STATUS_COLORS = {
    "พร้อม": "#2E9D5B",
    "พอ": "#2E9D5B",
    "รอตรวจ": "#8A96A8",
    "ขาด": "#D64545",
    "รอสั่งซื้อ": "#E08A1E",
    "ต่ำกว่า Min": "#E08A1E",
    "ยอดติดลบ": "#D64545",
    "หมด": "#8A96A8",
    "ระหว่างผลิต": "#C9A227",
    "ไม่พบในสต็อก": "#7B5BD6",
    # production (รอ… = waiting for that step)
    "เสร็จ": "#2E9D5B",
    "ใช้จากสต็อก": "#3A8DDE",
    "รอตัด": "#8A96A8",
    "รอพับ": "#C9A227",
    "รอเหยียบปิด": "#C98A27",
    "รอเชื่อม": "#E08A1E",
    "รอกลึง": "#7B5BD6",
    "รอทำสี": "#3AA6B9",
    "รอรับเข้า": "#8A96A8",
    "เปิดงาน": "#8A96A8",
    "กำลังผลิต": "#E08A1E",
    "ผลิตเสร็จ": "#2E9D5B",
    "ส่งมอบแล้ว": "#1F4E79",
    "ยกเลิก": "#B0B8C4",
    # reorder
    "ต่ำกว่า Min – สั่งซื้อ": "#D64545",
    "ใกล้ Min": "#E08A1E",
    "สั่งแล้ว รอรับ": "#2F6FB5",
    "เกิน Max": "#3A8DDE",
    "ไม่มีข้อมูลการใช้": "#B0B8C4",
    # Express codes / code rules / revisions / documents
    "รหัสตรง": "#2E9D5B",
    "จับคู่อัตโนมัติ": "#2E9D5B",
    "ควรตรวจ": "#E08A1E",
    "ไม่พบใน Express": "#D64545",
    "ผิดรูปแบบ": "#D64545",
    "แจ้งเตือน": "#8A96A8",
    "เพิ่มใหม่": "#2E9D5B",
    "ตัดออก": "#D64545",
    "จำนวนเปลี่ยน": "#E08A1E",
    "แก้ไข": "#3A8DDE",
    "เหมือนเดิม": "#B0B8C4",
    "ร่าง": "#8A96A8",
    "บันทึกแล้ว": "#2E9D5B",
    # laser queue / checks before cutting
    "กำลังตัด": "#E08A1E",
    "ตัดแล้ว": "#2E9D5B",
    "ต้องแก้": "#D64545",
    "แก้แล้ว": "#2E9D5B",
    # what the phones sent (มือถือ & AR)
    "รอแก้": "#D64545",
    "ยืนยันแล้ว": "#2E9D5B",
    "ไม่ใช้": "#B0B8C4",
    # how a drawing part found its stock item (part_match)
    "รหัสสโตร์ใน Part List": "#2E9D5B",
    "ตารางเทียบรหัส": "#2E9D5B",
    "รหัสชิ้นส่วนเดียวกัน": "#2E9D5B",
    "รหัสเดียวกัน (ใกล้เคียง)": "#1C8C9E",
    "จับคู่จากชื่อ": "#3A8DDE",
    "ชื่อใกล้เคียง": "#1C8C9E",
    "ตารางเทียบรหัส (ใกล้เคียง)": "#1C8C9E",
    "ใกล้เคียงที่สุด": "#2C7FB8",
    "วัสดุ/ความหนา": "#8A96A8",
    "ไม่พบ": "#D64545",
}

ERROR_BG = QColor("#FDECEC")
OK_BG = QColor("#E8F6EE")
WARN_BG = QColor("#FFF6E5")


def status_color(status: str) -> QColor:
    if status not in STATUS_COLORS and status.startswith("รอ"):  # 'รอพับ 5 · รอเชื่อม 2'
        status = status.split(" ")[0]
    return QColor(STATUS_COLORS.get(status, MUTED))


def app_font() -> QFont:
    """A font that renders Thai well on each OS."""
    preferred = {
        "Windows": ["Leelawadee UI", "Tahoma", "Segoe UI"],
        "Darwin": ["Thonburi", "Sukhumvit Set", "Helvetica Neue"],
    }.get(platform.system(), ["Noto Sans Thai", "Noto Sans", "DejaVu Sans"])
    families = set(QFontDatabase.families())
    font = QFont()
    for family in preferred:
        if family in families:
            font = QFont(family)
            break
    font.setPointSize(10 if platform.system() == "Windows" else 12 if platform.system() == "Darwin" else 10)
    return font


# the arrows of the spin boxes (a styled QSpinBox draws none of its own): images of the bundled resources
_RES = (Path(__file__).resolve().parents[1] / "resources").as_posix()

STYLE_SHEET = f"""
QWidget {{ color: {TEXT}; }}
QMainWindow, QDialog, #Content {{ background: {BG}; }}

#Sidebar {{ background: {NAVY_DEEP}; }}
#Brand {{ color: white; font-size: 17px; font-weight: 700; padding: 14px 16px 2px 18px; }}
#BrandSub {{ color: #8FA7C4; font-size: 11px; padding: 0 16px 10px 18px; }}
#NavList {{ background: transparent; border: none; outline: none; color: #C9D6E6; }}
#NavList QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px; }}
#NavList QScrollBar::handle:vertical {{ background: #2A4566; border-radius: 3px; min-height: 30px; }}
#NavList QScrollBar::add-line, #NavList QScrollBar::sub-line {{ height: 0; }}
#NavList QScrollBar::add-page, #NavList QScrollBar::sub-page {{ background: transparent; }}
#SidebarFoot {{ color: #6F87A5; font-size: 11px; padding: 12px 18px; }}
QPushButton#PaletteButton {{ background: {NAVY_DARK}; color: #9FB3CC; border: 1px solid #22344C; border-radius: 8px;
    padding: 6px 12px; margin: 0 10px 8px 10px; text-align: left; font-size: 12px; }}
QPushButton#PaletteButton:hover {{ color: white; border-color: #3A5A80; }}
QPushButton#HelpButton {{ background: {ACCENT}; color: white; border: none; border-radius: 8px; font-weight: 600;
    padding: 7px 12px; margin: 0 10px 8px 10px; text-align: left; font-size: 12px; }}
QPushButton#HelpButton:hover {{ background: #D9771A; color: white; }}
#AssistantPanel {{ background: {CARD}; border: none; border-left: 1px solid #C6D0DD; }}
#AssistantHead {{ background: {NAVY}; }}
#AssistantTitle {{ color: white; font-size: 16px; font-weight: 700; }}
QPushButton#AssistantHeadBtn {{ background: transparent; border: none; color: #DCE7F3; padding: 5px 9px; }}
QPushButton#AssistantHeadBtn:hover {{ color: white; background: {NAVY_DARK}; }}
#AssistantScroll, #AssistantBody {{ background: {CARD}; }}
#AssistantBig {{ font-size: 18px; font-weight: 700; color: {NAVY_DEEP}; }}
#AssistantSay {{ font-size: 13px; }}
#AssistantStep {{ font-size: 13px; padding: 3px 0; }}
#AssistantSmall {{ color: {MUTED}; font-size: 11px; }}
#AssistantHeading {{ font-weight: 700; color: {NAVY}; padding-top: 8px; }}
#AssistantAsked {{ background: #E7EEF7; border-radius: 10px; padding: 8px 12px; }}
QPushButton#AssistantChoice, QPushButton#AssistantDone {{ text-align: left; padding: 9px 12px; font-size: 13px; }}
QPushButton#AssistantChoice:hover {{ background: #F1F6FC; }}
QPushButton#AssistantDone {{ color: #20794A; background: #F0FAF4; border-color: #CFEBDA; }}
QPushButton#AssistantMain {{ background: {ACCENT}; color: white; border: none; font-weight: 700; padding: 10px 14px; font-size: 14px; }}
QPushButton#AssistantMain:hover {{ background: #D9771A; color: white; }}
QPushButton#AssistantLink {{ background: transparent; border: none; color: {NAVY}; text-align: left; padding: 4px 0; }}
QPushButton#AssistantLink:hover {{ color: {ACCENT}; }}
QProgressBar#AssistantBar {{ background: #E6EBF2; border: none; border-radius: 3px; }}
QProgressBar#AssistantBar::chunk {{ background: #2E9E5B; border-radius: 3px; }}
#GuideBubble {{ background: {CARD}; border: 2px solid {ACCENT}; border-radius: 12px; }}
#GuideCount {{ color: {MUTED}; font-size: 11px; }}
#GuideText {{ font-size: 14px; font-weight: 600; color: {NAVY_DEEP}; }}
#GuideNote {{ color: #B4610F; font-size: 12px; }}
QPushButton#GuideClose {{ border: none; background: transparent; color: {MUTED}; padding: 2px 8px; }}
#StepBar {{ background: white; border-bottom: 1px solid #DDE3EC; }}
QPushButton#Step {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px 12px;
    color: {MUTED}; text-align: left; font-size: 12px; }}
QPushButton#Step:hover {{ background: #EEF2F7; }}
QPushButton#Step[step="wait"] {{ color: #B4610F; border: 1px solid #F3C99B; background: #FFF7EE; }}
QPushButton#Step[step="current"] {{ color: white; background: {NAVY}; border: 1px solid {NAVY}; font-weight: 600; }}
QPushButton#TodayTile {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; padding: 10px 14px; text-align: left;
    font-size: 13px; font-weight: 600; min-width: 128px; color: {MUTED}; }}
QPushButton#TodayTile[tone="warn"] {{ color: #B4610F; background: #FFF7EE; }}
QPushButton#TodayTile[tone="bad"] {{ color: #C23030; background: #FDF1F1; }}
QPushButton#TodayTile[tone="info"], QPushButton#TodayTile[tone="muted"] {{ color: {NAVY}; }}
QPushButton#TodayTile[tone="ok"] {{ color: #20794A; background: #F0FAF4; }}
QPushButton#TodayTile:hover {{ border-color: {NAVY}; }}
QPushButton#TodayTile:checked {{ border: 2px solid {NAVY}; padding: 9px 13px; }}
QPushButton#SegBtn {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 12px; color: {MUTED}; }}
QPushButton#SegBtn:hover {{ border-color: {NAVY}; }}
QPushButton#SegBtn:checked {{ background: {NAVY}; border-color: {NAVY}; color: white; font-weight: 600; }}
QListView#Cards {{ background: {BG}; border: none; outline: 0; }}
#StepArrow {{ color: #B0B8C4; font-size: 16px; padding: 0 2px; }}

#PageTitle {{ font-size: 20px; font-weight: 700; color: {NAVY_DEEP}; }}
#PageSub {{ color: {MUTED}; }}

#Card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
#CardTitle {{ font-weight: 700; color: {NAVY}; font-size: 13px; }}
#KpiValue {{ font-size: 24px; font-weight: 700; color: {NAVY_DEEP}; }}
#KpiLabel {{ color: {MUTED}; }}
#Hint {{ color: {MUTED}; }}
QFrame#AlertBar {{ background: #FFF4E8; border: none; border-bottom: 1px solid #F2D3AE; }}
#AlertText {{ color: #8F4A08; font-weight: 600; }}
QFrame#UpdateBar {{ background: #EAF3FF; border: none; border-bottom: 1px solid #BFD8F7; }}
#UpdateText {{ color: #174A84; font-weight: 600; }}
#StatusChip {{ border-radius: 9px; padding: 2px 10px; color: white; font-weight: 600; }}

QPushButton {{
    background: white; border: 1px solid {BORDER}; border-radius: 7px; padding: 7px 14px;
}}
QPushButton:hover {{ border-color: {NAVY}; color: {NAVY}; }}
QPushButton:pressed {{ background: #E9EEF6; }}
QPushButton:disabled {{ color: #A9B3C1; border-color: #E6EAF0; }}
QPushButton[kind="primary"] {{ background: {NAVY}; color: white; border: 1px solid {NAVY}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {NAVY_DARK}; color: white; }}
QPushButton[kind="accent"] {{ background: {ACCENT}; color: white; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton[kind="accent"]:hover {{ background: #D9771A; color: white; }}
QPushButton[kind="primary"]:disabled, QPushButton[kind="accent"]:disabled {{ background: #C9D2DE; border-color: #C9D2DE; color: #F4F6FA; }}
QPushButton[kind="danger"] {{ color: #C23B3B; border-color: #EBC4C4; }}
QPushButton[kind="danger"]:hover {{ background: #FDECEC; color: #B02A2A; border-color: #D64545; }}
QPushButton[kind="danger"]:disabled {{ color: #D9B2B2; border-color: #F0DEDE; }}
QToolButton {{ border: none; padding: 4px; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
    background: white; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 8px;
}}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{_RES}/spin_down.png"); width: 9px; height: 6px; }}
QComboBox::down-arrow:disabled {{ image: url("{_RES}/spin_down_off.png"); }}
QAbstractSpinBox {{ padding-right: 22px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 20px;
    border: none; border-left: 1px solid {BORDER}; background: #F7F9FC; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: #E3EAF3; }}
QAbstractSpinBox::up-arrow {{ image: url("{_RES}/spin_up.png"); width: 9px; height: 6px; }}
QAbstractSpinBox::down-arrow {{ image: url("{_RES}/spin_down.png"); width: 9px; height: 6px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image: url("{_RES}/spin_up_off.png"); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{
    image: url("{_RES}/spin_down_off.png"); }}
QPushButton#Stepper {{ font-size: 16px; font-weight: 700; padding: 2px 0; min-height: 28px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border-color: {NAVY}; }}

QTableView, QTreeWidget, QListWidget#Plain {{
    background: white; border: 1px solid {BORDER}; border-radius: 8px;
    gridline-color: #EEF1F6; selection-background-color: #D6E4F5; selection-color: {TEXT};
    alternate-background-color: #F9FBFD;
}}
QHeaderView::section {{
    background: #EEF2F8; color: {NAVY_DEEP}; font-weight: 600; border: none;
    border-right: 1px solid {BORDER}; border-bottom: 1px solid {BORDER}; padding: 6px;
}}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: white; top: -1px; }}
QTabBar::tab {{ padding: 7px 16px; color: {MUTED}; border: none; }}
QTabBar::tab:selected {{ color: {NAVY}; border-bottom: 2px solid {NAVY}; font-weight: 600; }}
QStatusBar {{ background: white; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding: 12px 10px 10px 10px;
             background: white; font-weight: 600; color: {NAVY}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: #D6E4F5; }}

#Palette {{ background: white; border: 1px solid {BORDER}; border-radius: 12px; }}
#PaletteInput {{ font-size: 15px; padding: 9px 12px; border: 1px solid {NAVY}; border-radius: 8px; }}
#PaletteList {{ border: none; background: white; outline: none; }}
#PaletteList::item {{ padding: 7px 10px; border-radius: 6px; }}
#PaletteList::item:selected {{ background: #D6E4F5; color: {TEXT}; }}
#EmptyHint {{ color: {MUTED}; font-size: 13px; }}
"""
