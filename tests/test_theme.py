"""ธีมสว่าง / มืด / ตามระบบ."""

import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QTableWidgetItem  # noqa: E402

from partlist_studio.ui import theme  # noqa: E402

HEX = re.compile("#[0-9A-Fa-f]{6}")


@pytest.fixture
def app(tmp_path):
    app = QApplication.instance() or QApplication([])
    sheet, palette = app.styleSheet(), app.palette()
    yield app
    theme.apply("light")
    app.setStyleSheet(sheet)
    app.setPalette(palette)


def _light(colour: str) -> float:
    def part(v: int) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (part(int(colour[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    a, b = sorted((_light(a), _light(b)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def test_every_colour_has_its_way_there_and_back():
    assert all(HEX.fullmatch(x) and x == x.upper() for pair in theme.DARK.items() for x in pair)
    assert len(set(theme.DARK.values())) == len(theme.DARK)


def test_words_can_be_read_in_the_dark(app):
    theme.apply("dark")
    for ground in (theme.BG, theme.CARD, theme.c("#F9FBFD")):
        for ink in (theme.TEXT, theme.TITLE, theme.TITLE_DEEP):
            assert _contrast(ink, ground) > 7
        assert _contrast(theme.MUTED, ground) > 4.5
        for status in theme.STATUS_COLORS:
            assert _contrast(theme.status_color(status).name(), ground) > 4.0, status
    for ground in (theme.ERROR_BG, theme.OK_BG, theme.WARN_BG):  # cells of a table
        assert _contrast(theme.TEXT, ground.name()) > 7


def test_the_theme_changes_while_the_program_runs(app):
    theme.apply("light")
    light = app.styleSheet()
    label = QLabel(f"<span style='color:{theme.c('#D64545')}'>ขาด</span>")
    label.setStyleSheet(f"background: {theme.CARD};")
    table = QTableWidget(1, 1)
    item = QTableWidgetItem("1")
    item.setForeground(QBrush(theme.status_color("ขาด")))
    item.setBackground(QBrush(theme.WARN_BG))
    table.setItem(0, 0, item)
    edits = []
    table.itemChanged.connect(edits.append)
    said = []
    theme.watch.changed.connect(lambda: said.append(theme.mode))
    theme.apply("dark")
    assert theme.dark and app.palette().color(QPalette.Base).name().upper() == theme.CARD == theme.DARK["#FFFFFE"]
    assert "#F07272" in label.text() and theme.CARD in label.styleSheet() and "check_dark.png" in app.styleSheet()
    assert item.foreground().color() == QColor("#F07272") and item.background().color() == theme.WARN_BG
    theme.apply("light")
    assert not theme.dark and app.styleSheet() == light and "#D64545" in label.text() and item.background().color() == theme.WARN_BG
    assert said == ["dark", "light"] and not edits  # a colour is not an edit
    assert item.foreground().color() == QColor("#D64545")


def test_as_the_system_has_it(app, monkeypatch):
    has = [True]
    monkeypatch.setattr(theme, "system_is_dark", lambda: has[0])
    theme.apply("system")
    assert theme.dark and theme.mode == "system"
    has[0] = False
    theme.apply("system")
    assert not theme.dark
    has[0] = True
    theme.apply("light")
    assert not theme.dark  # what was chosen counts
    theme.apply("อะไรก็ไม่รู้")
    assert theme.mode == "system"


def test_chosen_in_the_menu_or_the_settings_and_kept(app, tmp_path):
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    window = MainWindow(AppState(data_dir=tmp_path))
    look, before = window.pages["settings"].look, QSettings().value(theme.SETTING)
    try:
        acts = {a.data(): a for a in window.theme_acts.actions()}
        acts["dark"].trigger()
        assert theme.dark and look.currentData() == "dark" and QSettings().value(theme.SETTING) == "dark"
        assert any(c.title == "ธีมมืด" for c in window.commands())
        look.setCurrentIndex(look.findData("light"))
        assert not theme.dark and acts["light"].isChecked() and not acts["dark"].isChecked() and QSettings().value(theme.SETTING) == "light"
    finally:
        QSettings().remove(theme.SETTING) if before is None else QSettings().setValue(theme.SETTING, before)
        window.close()
        window.deleteLater()


def test_what_is_printed_stays_white(app):
    """The picture of the manual is the same in both themes; the one on the screen is not."""
    from partlist_studio.core import assembly3d as a3
    from partlist_studio.ui.assembly_view import Assembly3DView

    view = Assembly3DView()
    view.resize(420, 260)
    view.set_model(a3.AssemblyModel("ก", [a3.Part3D("a", "แผ่น", "ก", "box", [300, 200, 20], step=1)], [a3.Step("1")]))
    theme.apply("light")
    paper, screen = view.render_image(420, 260), view.grab().toImage()
    theme.apply("dark")
    assert view.render_image(420, 260) == paper and view.grab().toImage() != screen
    view.deleteLater()
