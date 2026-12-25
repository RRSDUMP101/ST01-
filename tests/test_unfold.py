"""รูปคลี่จากแบบ 3 มิติ แท็บรูปคลี่ในการ์ดชิ้นส่วน และโมเดลเต็มหน้าจอ."""

import math
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from partlist_studio import native  # noqa: E402
from partlist_studio.core import assembly3d as a3  # noqa: E402
from partlist_studio.core import sheetmetal as sm  # noqa: E402
from partlist_studio.core import unfold  # noqa: E402
from partlist_studio.core.laser import FlatPattern  # noqa: E402


def _turned(tri: np.ndarray, seed: int = 4) -> np.ndarray:
    """As it lies in a vehicle: turned any way, far from 0."""
    q, r = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    q = q * np.sign(np.diag(r))
    q = q if np.linalg.det(q) > 0 else q[:, ::-1]
    return tri @ q.T + (1200.0, -300.0, 800.0)


def test_a_channel_is_as_wide_as_the_formula_says():
    tri = _turned(sm.channel(100, 50, 4, 600, {1: [sm.circle(40, 100, 14), sm.slot(40, 300, 12, 30)]}))
    flat = unfold.unfold(tri)
    want = 2 * (50 - 10) + (100 - 20) + 2 * math.pi / 2 * (6 + unfold.K * 4)  # drawn with R = 1.5 t
    assert flat.size == (pytest.approx(600, abs=0.1), pytest.approx(want, abs=0.4)) and flat.thickness == 4
    assert [(round(b.angle), round(b.radius, 1), b.up) for b in flat.bends] == [(90, pytest.approx(6, abs=0.4), True)] * 2  # as it lies at the press
    assert flat.holes() == [("Ø14", 1), ("12×30", 1)] and not flat.warn
    assert all(abs(b.a[1] - b.b[1]) < 0.05 and math.dist(b.a, b.b) == pytest.approx(600, abs=0.1) for b in flat.bends)
    # another K factor: the bends take more or less
    more = unfold.unfold(tri, 0.5)
    assert more.size[1] - flat.size[1] == pytest.approx(2 * math.pi / 2 * 0.06 * 4, abs=0.05)
    # what the steel weighs is the same, folded or flat
    volume = abs(np.einsum("ij,ij->i", tri[:, 0] - tri[0, 0], np.cross(tri[:, 1] - tri[0, 0], tri[:, 2] - tri[0, 0])).sum()) / 6
    assert flat.area * flat.thickness == pytest.approx(volume, rel=0.01)


def test_the_pattern_is_not_mirrored():
    """A plate with one corner cut off and a hole beside it, seen from above or from below: turned over, never mirrored."""
    plate = sm.sheet(200, 100, 5, [sm.circle(30, 20, 10), sm.circle(150, 20, 16)])
    flat = unfold.unfold(_turned(plate))
    c = {unfold.hole_name(h): unfold.hole_circle(h)[0] for h in flat.outline[1:]}
    assert flat.size == (pytest.approx(200, abs=0.05), pytest.approx(100, abs=0.05)) and set(c) == {"Ø10", "Ø16"} and not flat.bends and flat.k == 0
    assert np.linalg.norm(np.subtract(c["Ø10"], c["Ø16"])) == pytest.approx(120, abs=0.1)
    # an angle, its bend upwards, is seen from inside: two holes and the bend stand to one another as they do in the model
    bracket = sm.angle(80, 60, 3, 200, {0: [sm.circle(20, 40, 12), sm.circle(20, 150, 8)]})  # its flat 0 lies at b = 0, from a = 80 to 0
    seen = unfold.unfold(bracket)
    p, q = (np.array(unfold.hole_circle(next(h for h in seen.outline[1:] if unfold.hole_name(h) == d))[0]) for d in ("Ø12", "Ø8"))
    bend, inwards = np.add(seen.bends[0].a, seen.bends[0].b) / 2, np.array([0, 1, 0])
    u, v = q - p, bend - p
    in_model = np.dot(np.cross(np.array([60, 0, 150.0]) - (60, 0, 40), np.array([0, 0, 100.0]) - (60, 0, 40)), inwards)
    assert seen.bends[0].up and np.sign(u[0] * v[1] - u[1] * v[0]) == np.sign(in_model)
    # a left part and its right twin give patterns that are each other's mirror image
    left = np.concatenate([sm.angle(80, 60, 3, 200, {0: [sm.circle(30, 40, 12)]})])
    right = left[:, ::-1] * (1, 1, -1)
    a, b = unfold.unfold(left), unfold.unfold(right)
    p, q = (np.array(unfold.hole_circle(f.outline[1])[0]) for f in (a, b))
    assert a.size == pytest.approx(b.size, abs=0.05) and not np.allclose(p, q, atol=1)
    w, h = a.size
    assert min(np.abs(p - m).max() for m in ((w - q[0], q[1]), (q[0], h - q[1]))) < 0.1


@pytest.mark.parametrize("shape, why", [
    (sm.tube(50, 50, 2, 400), "ท่อ"), (sm.rod(20, 100), "แผ่น|ท่อ"), (np.zeros((0, 3, 3)), "ไม่มีรูปทรง"),
    (np.concatenate([sm.sheet(100, 100, 5), sm.sheet(100, 100, 5) @ np.array([[0, 1, 0], [1, 0, 0], [0, 0, -1.0]]) + (200, 0, 0)]), "หลายแผ่น")])
def test_what_is_no_folded_sheet_is_refused_in_words(shape, why):
    with pytest.raises(unfold.NotSheet, match=why):
        unfold.unfold(shape)


def test_a_sharp_corner_is_unfolded_with_a_warning():
    outline = [(0, 0), (60, 0), (60, 3), (3, 3), (3, 40), (0, 40)]  # an angle 60 × 40 × 3 without a radius
    lo, hi = [np.array([*p, 0.0]) for p in outline], [np.array([*p, 200.0]) for p in outline]
    tri = []
    for i in range(6):
        j = (i + 1) % 6
        tri += [[lo[i], lo[j], hi[j]], [lo[i], hi[j], hi[i]]]
    for a, b, c in ((0, 1, 2), (0, 2, 3), (0, 3, 5), (3, 4, 5)):
        tri += [[lo[a], lo[c], lo[b]], [hi[a], hi[b], hi[c]]]
    flat = unfold.unfold(np.array(tri))
    assert len(flat.bends) == 1 and round(flat.bends[0].angle) == 90 and flat.bends[0].radius == 0 and "มุมคม" in flat.warn
    assert flat.size == (pytest.approx(200, abs=0.1), pytest.approx(97, abs=1.0))


@pytest.mark.skipif(native.LIB is None, reason="no C library")
def test_without_the_library_it_is_the_same(monkeypatch):
    tri = _turned(sm.channel(80, 40, 3, 300, {1: [sm.circle(30, 100, 9)]}))
    a = unfold.unfold(tri)
    monkeypatch.setattr(native, "LIB", None)
    b = unfold.unfold(tri)
    assert a.size == pytest.approx(b.size, abs=0.01) and len(a.bends) == len(b.bends) and a.holes() == b.holes()


def test_the_pattern_as_a_dxf_file(tmp_path):
    import ezdxf

    flat = unfold.unfold(sm.channel(100, 50, 4, 600, {1: [sm.circle(40, 100, 14)]}))
    unfold.to_dxf(flat, str(tmp_path / "คาน.dxf"), "คาน")
    space = ezdxf.readfile(tmp_path / "คาน.dxf").modelspace()
    kinds = [(e.dxftype(), e.dxf.layer) for e in space]
    assert kinds.count(("LINE", "BEND")) == 2 and kinds.count(("CIRCLE", "CUT")) == 1 and kinds.count(("LWPOLYLINE", "CUT")) == 1
    assert next(e for e in space if e.dxftype() == "CIRCLE").dxf.radius == pytest.approx(7, abs=0.05)


# --------------------------------------------------------------------------- on the screen
@pytest.fixture
def tab(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMainWindow

    from partlist_studio.core import install_manual as im
    from partlist_studio.ui.pages.assembly3d import AssemblyTab
    from partlist_studio.ui.state import AppState

    QApplication.instance() or QApplication([])
    window = QMainWindow()
    job = im.InstallJob(product="dump_body")
    job.apply_product()
    tab = AssemblyTab(AppState(data_dir=tmp_path / "data"), lambda: job)
    window.setCentralWidget(tab)
    window.resize(1500, 850)
    window.show()
    parts = [a3.Part3D("c", "คานข้าง", "โครงล่าง", "mesh", mesh=sm.channel(100, 50, 4, 600, {1: [sm.circle(40, 100, 14)]}).tolist(), step=1, cull=True),
             a3.Part3D("t", "ท่อขวาง", "โครงล่าง", "mesh", mesh=(sm.tube(50, 50, 2, 400) + (0, 300, 0)).tolist(), step=2, cull=True)]
    tab.set_model(a3.AssemblyModel("ก", parts, [a3.Step("วางคาน"), a3.Step("วางท่อ")], source="file"))
    before = QSettings().value("unfold/k")
    yield tab
    QSettings().remove("unfold/k") if before is None else QSettings().setValue("unfold/k", before)
    if tab.full:
        tab.full.close()
    window.close()


def _until(done) -> bool:
    from PySide6.QtWidgets import QApplication

    end = time.time() + 20
    while time.time() < end:
        QApplication.processEvents()
        if done():
            return True
        time.sleep(0.005)
    return False


def test_the_tab_in_the_card_and_the_big_window(tab, tmp_path):
    from partlist_studio.ui import part_popup as pp

    beam, pipe = tab.model.parts[:2]
    tab.show_part_card(beam)
    popup = tab.popup
    popup.tab_flat.click()
    assert popup.media.currentIndex() == pp.TAB_FLAT and _until(lambda: popup.flat.flat is not None)
    assert popup.flat.flat.size[0] == pytest.approx(600, abs=0.1) and not popup.grab().isNull()
    tab.show_part_card(pipe)  # the next part opens with the same tab, and says why there is none
    assert popup.media.currentIndex() == pp.TAB_FLAT and _until(lambda: "ท่อ" in popup.flat.text) and popup.flat.flat is None
    assert tab.open_flat("t") is None
    tab.show_part_card(beam)
    window = tab.open_flat("c")
    assert "พับ 2 รอย" in window.words.text() and window.bends.rowCount() == 2 and window.holes.item(0, 0).text() == "Ø14"
    wide = window.flat.size[1]
    window.k.setValue(0.33)  # that of the workshop: kept, and the card follows
    assert window.flat.size[1] < wide and tab.k_factor() == 0.33 and _until(lambda: popup.flat.flat is not None and popup.flat.flat.k == 0.33)
    for kind in ("dxf", "png"):
        assert (tmp_path / f"x.{kind}").name == os.path.basename(window.save(kind, str(tmp_path / f"x.{kind}"))) and (tmp_path / f"x.{kind}").stat().st_size > 1000
    window.close()


def test_the_2d_drawing_goes_first(tab):
    beam = tab.model.parts[0]
    beam.part_no = "RRS-T-900"
    tab.state.flats.flats[_key("RRS-T-900")] = FlatPattern("RRS-T-900", thickness=4, drawing_no="D-900", revision="B", outline=[[(10, 10), (610, 10), (610, 195), (10, 195)]],
                                                           bend_lines=[[(10, 50), (610, 50)]])
    flat = tab.drawn_flat(beam)
    assert flat.size == (600, 185) and flat.outline[0][0] == (0, 0) and "D-900 Rev.B" in flat.source and flat.bends[0].a == (0, 40)
    tab.show_part_card(beam)
    tab.popup.tab_flat.click()
    assert tab.popup.flat.flat.source == flat.source
    window = tab.open_flat("c")
    assert window.k_box.isHidden() and "แบบ 2 มิติ" in window.words.text()  # drawn: nothing is worked out
    window.close()


def _key(code: str) -> str:
    from partlist_studio.core.laser import _key as key

    return key(code)


def test_the_model_over_the_whole_screen(tab):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    view, panel = tab.view, tab.view_panel
    tab.full_btn.click()
    full = tab.full
    assert full is not None and full.isFullScreen() and view.window() is full and panel.isVisible() and "ย่อ" in tab.full_btn.text()
    tab.go(2, animate=False)
    assert "ขั้นที่ 2 / 2" in full.words.text() and "วางท่อ" in full.words.text()
    tab.show_part_card(tab.model.parts[0])
    assert tab.popup.window() is full  # the card floats over the picture there too
    window = tab.open_flat("c")
    assert window.parent() is full
    QTest.keyClick(tab.popup, Qt.Key_Escape)  # first the card …
    assert tab.popup.isHidden() and tab.full is full
    QTest.keyClick(view, Qt.Key_Escape)  # … then the screen
    assert tab.full is None and view.window() is tab.window() and tab.split.indexOf(panel) == 1 and panel.isVisible()
    assert _until(lambda: True) and window.isVisible() and window.parent() is tab.window()  # what was open stays open
    window.close()
    tab.show_part_card(tab.model.parts[0])
    assert tab.popup.window() is tab.window() and tab.popup.isVisible()
    tab.toggle_full()
    tab.toggle_play()
    assert "หยุด" in tab.full.play.text()
    tab.stop_play()
    tab.toggle_full()
    assert tab.full is None and "เต็มจอ" in tab.full_btn.text()


def test_the_words_at_the_bends_stay_in_the_picture(tab):
    from PySide6.QtCore import QPointF, QRectF

    from partlist_studio.ui.flat_view import FlatView

    long = [(0, 0), (5700, 0), (5700, 180), (0, 180)]  # a long rail whose ends are folded up
    ends = [unfold.Bend((x, 0), (x, 180), 90, 5, True) for x in (20, 5680)]
    view = FlatView()
    view.resize(560, 420)  # a narrow window
    view.show_flat(unfold.Flat([long], ends, 3))
    view.grab()
    assert min(r.left() for r in view.labels) > 20  # clear of the number at the left
    assert len(view.labels) == 2 and all(QRectF(view.rect()).contains(r) for r in view.labels) and not view.labels[0].intersects(view.labels[1])
    view.zoom, view.move_by = 8.0, QPointF(0, 0)  # the middle from close by: the ends are out of sight, and so are their words
    view.grab()
    assert not view.labels


def test_an_empty_view_says_what_it_opens():
    from partlist_studio.ui.assembly_view import NO_MODEL

    assert all(kind in NO_MODEL for kind in ("STEP", "IGES", "ZW3D", "OBJ", "STL", "ZIP"))
