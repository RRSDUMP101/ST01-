"""Colours, fonts and the Qt style sheet of the app, in light and in dark.

The program is written in its light colours. `c("#D64545")` gives the colour for the theme that is on (DARK: light → dark);
BG, CARD, BORDER, TEXT, MUTED, TITLE and TITLE_DEEP are looked up when they are used. `apply` changes the theme while the
program runs: also of what was coloured before. NAVY and ACCENT are the same in both. What is printed or saved as a
picture stays light: it uses the light colours directly (PAPER_…).
"""

from __future__ import annotations

import platform
import re
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QTableWidget, QTreeWidget, QTreeWidgetItemIterator

NAVY = "#1F4E79"
NAVY_DARK = "#16324F"
NAVY_DEEP = "#0F2238"
ACCENT = "#F28C28"
PAPER_BORDER, PAPER_MUTED = "#DDE3EC", "#6B7A90"

LIGHT_NAMES = {
    "BG": "#F4F6FA",
    "CARD": "#FFFFFE",  # white; not the same number as the white of the words on a blue button
    "BORDER": PAPER_BORDER,
    "TEXT": "#1E2A3A",
    "MUTED": PAPER_MUTED,
    "TITLE": "#1F4E7A",  # words in NAVY; not the same number as a surface in NAVY
    "TITLE_DEEP": "#0F2239",
}
BG, CARD, BORDER, TEXT, MUTED, TITLE, TITLE_DEEP = LIGHT_NAMES.values()

# light → dark; no two may become the same, or the way back is lost
DARK = {
    "#F4F6FA": "#12181F", "#FFFFFE": "#1B232D", "#DDE3EC": "#323E4C", "#1E2A3A": "#E3E9F1", "#6B7A90": "#9AA8BC", "#1F4E7A": "#8DBBEA",
    "#0F2239": "#EDF3FA",
    # words
    "#D64545": "#F07272", "#2E9D5B": "#4FC281", "#E08A1E": "#F0A347", "#B42318": "#FF8A7D", "#B4411B": "#FF9673", "#B4231B": "#FF857B",
    "#B4610F": "#F2A660", "#1F5FA8": "#84B9F2", "#15803D": "#5CCB8A", "#C46A00": "#F0A24E", "#7B5BD6": "#A78FF0", "#3A8DDE": "#6CB0F0",
    "#C9A227": "#DDBB4C", "#C98A27": "#E0A750", "#3AA6B9": "#5CC3D5", "#1C8C9E": "#45B5C7", "#2C7FB8": "#5AA9DE", "#8A96A8": "#A3AFC0",
    "#B0B8C4": "#8793A3", "#1E7B34": "#7AD694", "#A85B00": "#F5B45E", "#4B5A6B": "#B4C0CF", "#1B2430": "#E3E9F2", "#A9B3C1": "#66727F",
    "#F4F6FB": "#8C98A6", "#C23B3B": "#F38B8B", "#B02A2A": "#FFB0B0", "#D9B2B2": "#7D5558",
    # surfaces that say something
    "#FDECEC": "#4A2529", "#E8F6EE": "#1D3D2C", "#FFF6E5": "#46371C", "#FFF4F4": "#3C2326", "#F6F2FF": "#2E2845", "#FFF8E1": "#43381D",
    "#FFF4CE": "#463A1B", "#FFF6DE": "#433819", "#FFF7EE": "#3B2E1F", "#E2F3E5": "#1F412B", "#FFF1DC": "#4A3514", "#FBE3E1": "#4E2725",
    "#E9EDF2": "#2D3845", "#FDE7D2": "#4A3420",
    # surfaces and lines
    "#EEF2F7": "#26303C", "#EEF2F8": "#27313E", "#EEF1F6": "#2A3440", "#D6E4F5": "#2F4D70", "#F9FBFD": "#1F2832", "#F7F9FC": "#232D39",
    "#E3EAF3": "#314052", "#E9EEF6": "#2F3B49", "#E6EAF0": "#2F3A46", "#C9D2DE": "#3A4653", "#EBC4C4": "#6B3A3E", "#F0DEDE": "#46313A",
    "#F3C99B": "#7A5428", "#E0B84C": "#8A7330", "#F0D9A0": "#6E5C2B", "#F3F7FC": "#202B38", "#D5E2F2": "#3A4B60", "#8FA3BD": "#4B5D74",
    "#9FB0C6": "#5F7188", "#E6EBF2": "#2C3846", "#F1F6FC": "#1F2B39", "#C5D6EA": "#3B506A", "#D5DBE3": "#36424F", "#E4E6E9": "#2A333E",
    "#D6D8DB": "#2B343F", "#E4E9F1": "#303B48", "#F6F8FB": "#4A5563", "#C9D1DB": "#2A323C",
}

STATUS_COLORS = {
    # checks of the installation manual (BEMM)
    "ผ่าน": "#2E9D5B",
    "ไม่ผ่าน": "#D64545",
    "ตรวจเพิ่ม": "#E08A1E",
    "ข้อมูล": "#6B7A90",
    "พร้อม": "#2E9D5B",
    "พอ": "#2E9D5B",
    "รอตรวจ": "#8A96A8",
    "ขาด": "#D64545",
    "รอสั่งซื้อ": "#E08A1E",
    "ต่ำกว่า Min": "#E08A1E",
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
    "ส่งมอบแล้ว": "#1F4E7A",
    "ยกเลิก": "#B0B8C4",
    # reorder
    "ต่ำกว่า Min – สั่งซื้อ": "#D64545",
    "ใกล้ Min": "#E08A1E",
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
    """For words. On a chip with white words: `chip_color`."""
    return QColor(c(chip_color(status)))


def chip_color(status: str) -> str:
    if status not in STATUS_COLORS and status.startswith("รอ"):  # 'รอพับ 5 · รอเชื่อม 2'
        status = status.split(" ")[0]
    return STATUS_COLORS.get(status, PAPER_MUTED)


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
#NavList::item {{ padding: 7px 12px; margin: 1px 10px; border-radius: 8px; }}
#NavList QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px; }}
#NavList QScrollBar::handle:vertical {{ background: #2A4566; border-radius: 3px; min-height: 30px; }}
#NavList QScrollBar::add-line, #NavList QScrollBar::sub-line {{ height: 0; }}
#NavList QScrollBar::add-page, #NavList QScrollBar::sub-page {{ background: transparent; }}
#NavList::item:hover {{ background: {NAVY_DARK}; color: white; }}
#NavList::item:selected {{ background: {NAVY}; color: white; font-weight: 600; }}
#SidebarFoot {{ color: #6F87A5; font-size: 11px; padding: 12px 18px; }}
QPushButton#PaletteButton {{ background: {NAVY_DARK}; color: #9FB3CC; border: 1px solid #22344C; border-radius: 8px;
    padding: 6px 12px; margin: 0 10px 8px 10px; text-align: left; font-size: 12px; }}
QPushButton#PaletteButton:hover {{ color: white; border-color: #3A5A80; }}
#StepBar {{ background: {CARD}; border-bottom: 1px solid {BORDER}; }}
QPushButton#Step {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px 12px;
    color: {MUTED}; text-align: left; font-size: 12px; }}
QPushButton#Step:hover {{ background: #EEF2F7; }}
QPushButton#Step[step="wait"] {{ color: #B4610F; border: 1px solid #F3C99B; background: #FFF7EE; }}
QPushButton#Step[step="current"] {{ color: white; background: {NAVY}; border: 1px solid {NAVY}; font-weight: 600; }}
#StepArrow {{ color: #B0B8C4; font-size: 16px; padding: 0 2px; }}

#PageTitle {{ font-size: 20px; font-weight: 700; color: {TITLE_DEEP}; }}
#PageSub {{ color: {MUTED}; }}

#Card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
#CardTitle {{ font-weight: 700; color: {TITLE}; font-size: 13px; }}
#KpiValue {{ font-size: 24px; font-weight: 700; color: {TITLE_DEEP}; }}
#KpiLabel {{ color: {MUTED}; }}
#Hint {{ color: {MUTED}; }}
#StatusChip {{ border-radius: 9px; padding: 2px 10px; color: white; font-weight: 600; }}

QPushButton {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 7px; padding: 7px 14px;
}}
QPushButton:hover {{ border-color: {TITLE}; color: {TITLE}; }}
QPushButton:pressed {{ background: #E9EEF6; }}
QPushButton:disabled {{ color: #A9B3C1; border-color: #E6EAF0; }}
QPushButton[kind="primary"] {{ background: {NAVY}; color: white; border: 1px solid {NAVY}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {NAVY_DARK}; color: white; }}
QPushButton[kind="accent"] {{ background: {ACCENT}; color: white; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton[kind="accent"]:hover {{ background: #D9771A; color: white; }}
QPushButton[kind="primary"]:disabled, QPushButton[kind="accent"]:disabled {{ background: #C9D2DE; border-color: #C9D2DE; color: #F4F6FB; }}
QPushButton[kind="danger"] {{ color: #C23B3B; border-color: #EBC4C4; }}
QPushButton[kind="danger"]:hover {{ background: #FDECEC; color: #B02A2A; border-color: #D64545; }}
QPushButton[kind="danger"]:disabled {{ color: #D9B2B2; border-color: #F0DEDE; }}
QToolButton {{ border: none; padding: 4px; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 8px;
}}
QComboBox::drop-down {{ border: none; width: 22px; }}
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
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border-color: {TITLE}; }}

QTableView, QTreeWidget, QListWidget#Plain {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px;
    gridline-color: #EEF1F6; selection-background-color: #D6E4F5; selection-color: {TEXT};
    alternate-background-color: #F9FBFD;
}}
QHeaderView::section {{
    background: #EEF2F8; color: {TITLE_DEEP}; font-weight: 600; border: none;
    border-right: 1px solid {BORDER}; border-bottom: 1px solid {BORDER}; padding: 6px;
}}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: {CARD}; top: -1px; }}
QTabBar::tab {{ padding: 7px 16px; color: {MUTED}; border: none; }}
QTabBar::tab:selected {{ color: {TITLE}; border-bottom: 2px solid {TITLE}; font-weight: 600; }}
QStatusBar {{ background: {CARD}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding: 12px 10px 10px 10px;
             background: {CARD}; font-weight: 600; color: {TITLE}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: #D6E4F5; }}

#Palette {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}
#PaletteInput {{ font-size: 15px; padding: 9px 12px; border: 1px solid {TITLE}; border-radius: 8px; }}
#PaletteList {{ border: none; background: {CARD}; outline: none; }}
#PaletteList::item {{ padding: 7px 10px; border-radius: 6px; }}
#PaletteList::item:selected {{ background: #D6E4F5; color: {TEXT}; }}
#EmptyHint {{ color: {MUTED}; font-size: 13px; }}
"""


# --------------------------------------------------------------------------- light, dark, or as the system
SETTING = "ui/theme"
MODES = {"system": "ตามระบบ", "light": "สว่าง", "dark": "มืด"}
_HEX = re.compile("#[0-9A-Fa-f]{6}")


class _Watch(QObject):
    changed = Signal()  # another theme is on, or another choice was made


watch = _Watch()
mode = "light"  # what was chosen; `apply` sets it
dark = False  # what is on


def c(colour: str) -> str:
    """A colour of the light theme → what it is in the theme that is on."""
    return DARK.get(colour.upper(), colour) if dark else colour


# the frame of an empty tick box can hardly be seen on a dark ground
_TICKS = f"""
QCheckBox::indicator, QAbstractItemView::indicator, QMenu::indicator:non-exclusive, QGroupBox::indicator {{
    width: 13px; height: 13px; border: 1px solid #7C8B9E; border-radius: 3px; background: #12181F; }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked, QMenu::indicator:non-exclusive:checked, QGroupBox::indicator:checked {{
    background: #3A7DBD; border-color: #3A7DBD; image: url("{_RES}/check_dark.png"); }}
QCheckBox::indicator:disabled {{ border-color: #46525F; }}
"""


def style_sheet() -> str:
    if not dark:
        return STYLE_SHEET
    sheet = _HEX.sub(lambda m: c(m[0]), STYLE_SHEET)
    return sheet.replace("/spin_up.png", "/spin_up_dark.png").replace("/spin_down.png", "/spin_down_dark.png") + _TICKS


def _palette() -> QPalette:
    """For what the style sheet says nothing about: menus, ticks, scroll bars, tool tips."""
    p = QPalette(QColor("#1F2832" if dark else "#EFEFEF"))
    roles = {QPalette.Window: BG, QPalette.Base: CARD, QPalette.AlternateBase: c("#F9FBFD"), QPalette.Text: TEXT, QPalette.WindowText: TEXT,
             QPalette.ButtonText: TEXT, QPalette.Button: c("#EEF2F8"), QPalette.ToolTipBase: CARD, QPalette.ToolTipText: TEXT,
             QPalette.PlaceholderText: MUTED, QPalette.Link: c("#1F5FA8"), QPalette.Highlight: "#3A6EA5" if dark else "#308CC6",
             QPalette.HighlightedText: "#FFFFFF"}
    for role, colour in roles.items():
        p.setColor(role, QColor(colour))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(c("#A9B3C1")))
    return p


def system_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply(choice: str) -> None:
    """Puts a theme on (a key of MODES), also while the program runs."""
    global mode, dark, ERROR_BG, OK_BG, WARN_BG
    app = QApplication.instance()
    mode = choice if choice in MODES else "system"
    hints = QGuiApplication.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8: the title bars too; Unknown = as the system has it
        hints.setColorScheme({"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(mode, Qt.ColorScheme.Unknown))
    was, dark = dark, system_is_dark() if mode == "system" else mode == "dark"
    globals().update({name: c(colour) for name, colour in LIGHT_NAMES.items()})
    ERROR_BG, OK_BG, WARN_BG = (QColor(c(colour)) for colour in ("#FDECEC", "#E8F6EE", "#FFF6E5"))
    app.setPalette(_palette())
    app.setStyleSheet(style_sheet())
    if was != dark:
        _repaint(DARK if dark else {v: k for k, v in DARK.items()})
    watch.changed.emit()


def follow_system() -> None:
    """Called once, at the start: the system goes dark in the evening, and the program with it."""
    QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _scheme: apply(mode) if mode == "system" and system_is_dark() != dark else None)


def _repaint(to: dict[str, str]) -> None:
    """What was given its colour before the theme changed: words, style sheets, the cells of tables."""
    def turn(text: str) -> str:
        return _HEX.sub(lambda m: to.get(m[0].upper(), m[0]), text)

    def brush(old: QBrush) -> QBrush | None:
        new = to.get(old.color().name().upper()) if old.style() != Qt.NoBrush else None
        return QBrush(QColor(new)) if new else None

    def cell(item, *column) -> None:
        for get, put in ((item.foreground, item.setForeground), (item.background, item.setBackground)):
            new = brush(get(*column))
            if new is not None:
                put(*column, new)

    for w in QApplication.allWidgets():
        sheet = w.styleSheet()
        if "#" in sheet and w.objectName() != "StatusChip" and (new := turn(sheet)) != sheet:
            w.setStyleSheet(new)
        if isinstance(w, QLabel):
            text = w.text()
            if "#" in text and (new := turn(text)) != text:
                w.setText(new)
            continue
        if isinstance(w, (QTableWidget, QListWidget, QTreeWidget)):
            quiet = w.blockSignals(True)  # a colour is not an edit
            if isinstance(w, QTableWidget):
                for r in range(w.rowCount()):
                    for k in range(w.columnCount()):
                        if (item := w.item(r, k)) is not None:
                            cell(item)
            elif isinstance(w, QListWidget):
                for r in range(w.count()):
                    cell(w.item(r))
            else:
                at = QTreeWidgetItemIterator(w)
                while at.value():
                    for k in range(w.columnCount()):
                        cell(at.value(), k)
                    at += 1
            w.blockSignals(quiet)
            w.viewport().update()
