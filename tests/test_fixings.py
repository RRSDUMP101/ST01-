"""น็อต โบลต์ สกรู แต่ละจุด และภาพเสมือนจริง: holes → fastening points → the list to confirm → the pictures."""

import math
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from partlist_studio.core import assembly3d as a3  # noqa: E402
from partlist_studio.core import fixings, holes, pictures, places, studio  # noqa: E402
from partlist_studio.core import install_manual as im  # noqa: E402

from partlist_studio.ui import studio_view  # noqa: E402

HALF = 30.0  # the plates below: 60 mm square round their hole


def _outline(radius, slot=0.0, n=24):
    """The points of a round hole, or of a slot along the first way of its plate."""
    a = [2 * math.pi * k / n for k in range(n)]
    return [(radius * math.cos(t) + (slot / 2 if math.cos(t) > 1e-9 else -slot / 2 if math.cos(t) < -1e-9 else 0), radius * math.sin(t)) for t in a]


def _plate(centre, axis, thick, radius, slot=0.0, sink=0.0, side=1, half=HALF):
    """A square plate with a hole through its middle, as triangles. `sink`: the radius of the countersink at the end `side`."""
    n = 24
    low, high = _outline(radius, slot), _outline(sink or radius, slot)
    if side < 0:
        low, high = high, low
    rim = []
    for k in range(n):
        c, s = math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n)
        f = half / max(abs(c), abs(s))
        rim.append((c * f, s * f))
    k = "xyz".index(axis)
    u, v = (k + 1) % 3, (k + 2) % 3

    def at(p, h):
        q = [0.0, 0.0, 0.0]
        q[u], q[v], q[k] = centre[u] + p[0], centre[v] + p[1], centre[k] + h
        return tuple(q)

    out, t = [], thick / 2

    def quad(a, b, c, d):
        out.extend([[a, b, c], [a, c, d]])

    for i in range(n):
        j = (i + 1) % n
        quad(at(high[i], t), at(rim[i], t), at(rim[j], t), at(high[j], t))
        quad(at(low[j], -t), at(rim[j], -t), at(rim[i], -t), at(low[i], -t))
        quad(at(rim[i], -t), at(rim[j], -t), at(rim[j], t), at(rim[i], t))
        quad(at(low[j], -t), at(low[i], -t), at(high[i], t), at(high[j], t))
    return out


def _part(n, name, group, step, mesh, color="#8A94A6"):
    return a3.Part3D(f"c{n}", name, group, "mesh", mesh=mesh, step=step, cull=True, color=color)


def _model(*parts) -> a3.AssemblyModel:
    body, sub, lift, on = a3.DUMP_PHASES
    phases = [body] * 4 + [sub] + [lift] * 5 + [on] * 5
    return a3.AssemblyModel("กระบะทดสอบ", list(parts), [a3.Step(f"ขั้น {n}", phase=p) for n, p in enumerate(phases, 1)], source="file")


def _hinged(gap=0.0, off=0.0, door=4.5) -> a3.AssemblyModel:
    """A hinge with a countersunk hole on the outer side (−Y) of a side panel."""
    return _model(_part(1, "บานพับ ซ้าย 01", "บานพับหัวอัดจารบี", 11, _plate((0, 0, 500), "y", 2.0, 2.8, sink=5.8, side=-1, half=20)),
                  _part(2, "ฝาข้าง ซ้าย", "ฝาข้าง ฝาท้าย", 11, _plate((off, 2.0 + gap, 500), "y", 2.0, door)),
                  _part(3, "พื้น", "พื้น กระดูกพื้น", 3, _plate((0, 900, 100), "z", 3.0, 20.0, half=600)))


# --------------------------------------------------------------------------- holes
def test_holes_are_read_from_the_shape_of_a_part():
    (h,) = holes.holes_of(_part(1, "แผ่น", "", 1, _plate((100, 50, 700), "x", 6.0, 6.5)))
    assert h.width == pytest.approx(13.0, abs=0.12) and h.depth == pytest.approx(6.0, abs=0.01) and not h.slot and not h.sink
    assert abs(h.axis[0]) == pytest.approx(1) and np.allclose(h.centre, (100, 50, 700), atol=0.05)
    (s,) = holes.holes_of(_part(1, "แผ่น", "", 1, _plate((0, 0, 0), "z", 5.0, 7.0, slot=12.0)))
    assert s.width == pytest.approx(14.0, abs=0.15) and s.slot == pytest.approx(12.0, abs=0.2) and abs(s.along[0]) == pytest.approx(1, abs=1e-3)
    (c,) = holes.holes_of(_part(1, "แผ่น", "", 1, _plate((0, 0, 0), "y", 2.0, 2.8, sink=5.8, side=-1)))
    assert c.width == pytest.approx(5.6, abs=0.1) and c.sink == pytest.approx(11.6, abs=0.15) and c.sink_side * c.axis[1] < 0
    assert holes.holes_of(_part(1, "กล่อง", "", 1, [[p[i] for i in (0, k, k + 1)] for p, _e in a3.box_faces(50, 50, 50) for k in (1, 2)])) == []


def test_where_a_hole_is_on_a_line_that_leans_a_little():
    """A quarter of a degree, a metre from the origin, is 4 mm: two sheets with air between them looked as if they met."""
    lean = np.array((0.0, 1.0, 0.0044))
    lean /= np.linalg.norm(lean)
    a = holes.Hole(_part(1, "ก", "", 11, []), np.array((0.0, 0.0, 1000.0)), lean, 5.6, start=float(lean[2] * 1000) - 1, end=float(lean[2] * 1000) + 1)
    b = holes.Hole(_part(2, "ข", "", 11, []), np.array((0.0, 6.5, 1000.0)), np.array((0.0, 1.0, 0.0)), 5.6, start=5.5, end=7.5)
    assert holes.joints([a, b]) == []  # 4.5 mm apart
    (joint,) = holes.joints([a, b], apart=8.0)
    assert joint.grip == pytest.approx(8.5, abs=0.02) and joint.apart == pytest.approx(4.5, abs=0.02)


# --------------------------------------------------------------------------- fastening points
def test_the_bolt_of_a_point_follows_from_its_holes():
    for size, wide in fixings.NORMAL.items():
        assert fixings.size_for(wide) == size
    assert fixings.size_for(13.0) == "M12" and fixings.size_for(3.9) == ""
    assert fixings.length_for("M12", 13.0, 10.0) == 45  # bracket 5 + pad 8, two washers of 5, the nut and two threads
    model = _hinged()
    assert fixings.find(model) == 1
    (p,) = fixings.fixings(model)
    f = p.fix
    assert (f["kind"], f["size"], f["length"], f["step"]) == (fixings.SUNK, "M5", 16, 11) and p.group == fixings.GROUP
    assert f["what"] == "บานพับ ↔ ฝาข้าง" and f["grip"] == pytest.approx(4.0, abs=0.01) and "ฝังหัว Ø11.6" in f["holes"]
    assert f["side"] * f["axis"][1] < 0 and p.explode[1] < -50  # the head lies in its seat, and goes in from outside
    assert p.size == fixings.WAITING and "ต่างกันมาก" in f["warn"]  # Ø5.6 in the hinge, Ø9 in the panel
    # its shape: the head in the face of the hinge, the nut behind the panel
    ys = np.array(p.mesh)[:, :, 1]
    assert ys.min() == pytest.approx(-1.0, abs=0.3) and ys.max() > 3.0 + 6
    # found again: as many
    assert fixings.find(model) == 1 and len(model.parts) == 4


def test_what_is_not_right_in_the_drawing_is_said():
    model = _hinged(gap=4.5)
    fixings.find(model)
    (p,) = fixings.fixings(model)
    assert "ห่างกันราว 4.5 มม." in p.fix["warn"] and p.fix["grip"] == pytest.approx(8.5, abs=0.01) and p.fix["length"] == 20
    model = _hinged(off=3.8)
    fixings.find(model)
    assert "เยื้องกันราว 4 มม." in fixings.fixings(model)[0].fix["warn"]
    # a hole in one of the two only: drilled at assembly
    model = _hinged()
    model.parts[1].mesh = _plate((0, 2.0, 500 + 60), "y", 2.0, 8.0, half=90)  # its own hole is somewhere else
    fixings.find(model)
    (p,) = fixings.fixings(model)
    assert "ยังไม่มีรู" in p.fix["holes"] and "เจาะตามตอนประกอบ" in p.fix["warn"]
    # the bolt is in the drawing already: nothing is proposed
    model = _hinged()
    model.parts.append(a3.Part3D("b", "Hex bolt M5x16", "สลัก", "rod", [14.0, 2.4, 12], "y", [0, -4, 500], step=11))
    assert fixings.find(model) == 0


def test_the_brackets_on_the_chassis_follow_fords_rules():
    job = im.InstallJob(product="dump_body")
    job.apply_product()
    job.bolt_size, job.bolt_grade = "M14", "10.9"
    small, wide = (_model(_part(1, "ขาเต้า 1", "ขายึดแชสซี", 5, _plate((0, 400, 300), "z", 5.0, r))) for r in (6.5, 7.8))
    for model, size in ((small, "M12"), (wide, "M14")):
        assert fixings.find(model, job) == 1
        f = fixings.fixings(model)[0].fix
        assert (f["step"], f["size"], f["grade"], f["grip"]) == (7, size, "10.9", pytest.approx(13.0, abs=0.01)) and "Ford" in f["from"]
        assert ("ใส่ M14 (ที่ตั้งไว้ในงาน) ไม่ได้" in f["warn"]) == (size == "M12")
        assert fixings.torque_text(f)
        assert "แหวนหนา Ø50×5" in fixings.text_of(f) and np.ptp(np.array(fixings.fixings(model)[0].mesh)[:, :, 0]) == pytest.approx(50, abs=1.0)
        assert f["at"][2] == pytest.approx(296.0, abs=0.01)  # half way through the bracket and Ford's pad under it


def test_points_of_welded_parts_say_that_they_may_need_no_bolt():
    model = _model(_part(1, "โครง ก", "โครงล่าง (ซับเฟรม)", 5, _plate((0, 0, 0), "z", 4.0, 5.5)),
                   _part(2, "โครง ข", "โครงล่าง (ซับเฟรม)", 5, _plate((0, 0, 4), "z", 4.0, 5.5)))
    fixings.find(model)
    assert "ขั้นงานเชื่อม" in fixings.fixings(model)[0].fix["warn"]


def test_what_was_confirmed_is_kept_saved_and_listed(tmp_path):
    from openpyxl import load_workbook

    model = _hinged()
    fixings.find(model)
    p = fixings.fixings(model)[0]
    assert fixings.wrong("โบลต์", "M7", "20") and fixings.wrong("รีเวต", "M5", "10") and fixings.wrong("โบลต์", "M8", "ยาว")
    assert not fixings.wrong("โบลต์", "M8", "25") and not fixings.wrong("รีเวต", "Ø4.8", "12")
    assert fixings.change(model, p, "โบลต์", "M8", 25, "10.9", True) == 1
    assert p.size == fixings.CONFIRMED and "M8×25" in p.name
    fixings.find(model)  # worked out again: the word of a person stays
    p = fixings.fixings(model)[0]
    assert (p.fix["kind"], p.fix["size"], p.fix["length"], p.fix["confirmed"]) == ("โบลต์", "M8", 25, True)
    path = tmp_path / "m.rrsasm"
    model.save(path)
    back = a3.AssemblyModel.load(path)
    q = fixings.fixings(back)[0]
    assert q.fix == p.fix and np.allclose(q.mesh, p.mesh) and q.name == p.name
    # moved to another step: the list says so
    q.step = 12
    assert fixings.rows(back)[0]["step"] == 12
    n = fixings.to_xlsx(model, tmp_path / "x.xlsx")
    book = load_workbook(tmp_path / "x.xlsx")
    sheet = book["จุดยึด"]
    assert n == 1 and [c.value for c in sheet[5]][:8] == [1, 11, "บานพับ ↔ ฝาข้าง", 1, "โบลต์", "M8", 25, "10.9"] and sheet["P5"].value == fixings.CONFIRMED
    assert [c.value for c in book["สรุปจำนวนซื้อ"][5]][:3] == ["โบลต์", "M8", 25] and "SUMIFS" in book["สรุปจำนวนซื้อ"]["E5"].value
    # the printed manual has them step by step, and does not count them as parts
    html = a3.render_steps_html(model, {})
    assert "จุดยึดของขั้นนี้" in html and "M8×25" in html and "3 ชิ้น · จุดยึด 1 จุด" in html


def test_the_card_names_what_holds_a_part():
    model = _hinged()
    fixings.find(model)
    info = a3.part_details(model, model.parts[0])
    assert info["fixings"].startswith("1. สกรูหัวเตเปอร์ M5×16") and "ยึดกับ ฝาข้าง" in info["fixings"] and fixings.WAITING in info["fixings"]
    assert a3.part_details(model, model.parts[2])["fixings"] == ""
    rows = dict(a3.part_details(model, fixings.fixings(model)[0])["rows"])
    assert rows["ยึดอะไร"] == "บานพับ ↔ ฝาข้าง" and "รอยืนยัน" in rows["สถานะ"] and rows["หนารวมที่ยึด"] == "4 มม."


# --------------------------------------------------------------------------- pictures
def _area(tri) -> float:
    return float(np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum() / 2)


def _volume(tri) -> float:
    return float(np.abs(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6))


def test_a_piece_sawn_out_of_a_part_shows_its_steel():
    plate = np.array(_plate((0, 0, 0), "z", 6.0, 5.0))
    skin, cut = studio.saw(plate, (-20, -15, -10), (20, 15, 10))
    whole = np.concatenate([skin, cut])
    assert whole.reshape(-1, 3).min(axis=0) == pytest.approx((-20, -15, -3)) and whole.reshape(-1, 3).max(axis=0) == pytest.approx((20, 15, 3))
    assert _area(cut) == pytest.approx(2 * (40 + 30) * 6, rel=1e-6)  # the four cuts, nothing at the top and the bottom
    # right through the hole: two faces with the hole between them
    _skin, cut = studio.saw(plate, (-20, 0.001, -10), (20, 15, 10))
    front = cut[np.abs(cut[:, :, 1] - 0.001).max(axis=1) < 1e-6]
    assert _area(front) == pytest.approx((40 - 10) * 6, rel=1e-3)
    assert studio.saw(plate, (100, 100, 100), (120, 120, 120))[0].shape == (0, 3, 3)


def test_the_studio_takes_a_picture():
    said = []
    plate = np.array(_plate((0, 0, 0), "y", 6.0, 14.0))
    shot = studio.shoot([studio.Solid(plate, "ดำ")], -90, 10, 240, 160, lights=12, progress=said.append)
    assert shot.rgb.shape == (160, 240, 3) and shot.rgb.dtype == np.uint8 and said[-1] == 1.0
    pixel = lambda *p: shot.rgb[tuple(round(v) for v in reversed(shot.at(p)))].astype(int)  # noqa: E731
    assert pixel(20, -3, 20).max() < 90 < pixel(0, -3, 0).min()  # the black paint; through the hole the bright studio
    x, _y = shot.at((0, 0, 0))
    assert x == pytest.approx(120, abs=4) and shot.at((20, -3, 0))[0] > x + 20
    white = studio.shoot([studio.Solid(plate, "ขาว")], -90, 10, 240, 160, lights=12).rgb[tuple(round(v) for v in reversed(shot.at((20, -3, 20))))]
    assert white.min() > 150


def test_the_pictures_of_a_part_and_of_a_point():
    model = _hinged()
    fixings.find(model)
    point = fixings.fixings(model)[0]
    scene = pictures.of_part(model, model.parts[0])
    assert [m.text for m in scene.marks] == ["1"] and scene.lines[0][2] == point.id and scene.waiting
    assert len(scene.solids) == 3 and scene.solids[1].tri[:, :, 1].max() < -1.0 and scene.solids[2].tri[:, :, 1].min() > 3.0  # bolt out in front, nut behind
    assert math.sin(math.radians(scene.yaw)) < 0  # seen from where the heads are
    near = pictures.of_part(model, point)
    order = [float(np.mean(s.tri[:, :, 0])) for s in near.solids]
    assert [m.text for m in near.marks] == ["สกรูหัวเตเปอร์ M5×16", "บานพับ", "ฝาข้าง", "แหวน + น็อตล็อก M5"]
    assert order[4] > order[0] > order[2] > order[5]  # head, hinge, panel, nut – pulled apart in the order they go together
    assert any("⚠" in words for _n, words, _i in near.lines)
    fixings.change(model, point, "สลัก", "Ø12", 40, "", True)
    alone = pictures.of_part(model, point)
    assert not alone.waiting and len(alone.marks) == 3
    assert pictures.of_part(model, model.parts[2]).lines == []


# --------------------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _quiet(window) -> bool:
    """Everything that is in sight has been made."""
    return window.scene is not None and window.bar.isHidden() and not window.room.busy() and not window.small_room.busy()


def _until(app, done, seconds=40.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if done():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture()
def tab(app, tmp_path, monkeypatch):
    from partlist_studio.ui.pages.assembly3d import AssemblyTab
    from partlist_studio.ui.state import AppState

    monkeypatch.setattr(pictures, "SMALL", (170, 92))  # small pictures, or the test takes minutes
    monkeypatch.setattr(pictures, "LARGE", (240, 150))
    monkeypatch.setattr(places, "THUMB", (150, 93))
    monkeypatch.setattr(studio_view, "QUICK", (120, 75))
    job = im.InstallJob(product="dump_body")
    job.apply_product()
    tab = AssemblyTab(AppState(data_dir=tmp_path / "data"), lambda: job)
    tab.resize(1500, 850)
    tab.show()
    tab.set_model(_hinged())
    app.processEvents()
    yield tab
    tab._close_studio()
    tab.close()


def test_bolts_in_the_3d_page(app, tab, tmp_path):
    said = []
    tab.state.message.connect(said.append)
    assert tab.export_fixings(str(tmp_path / "น็อต.xlsx")) and (tmp_path / "น็อต.xlsx").stat().st_size > 5000  # found when first asked for
    assert len(fixings.fixings(tab.model)) == 1 and tab.parts.rowCount() == 4
    point = fixings.fixings(tab.model)[0]
    tab.go(11, animate=False)
    app.processEvents()
    shown = {p.id for p, _off in tab.view.shown_parts()}
    assert point.id in shown and {"c1", "c2", "c3"} <= shown
    tab.bolts.click()  # off
    assert point.id not in {p.id for p, _off in tab.view.shown_parts()} and tab.parts.rowCount() == 3
    tab.bolts.click()
    tab.groups.setCurrentIndex(tab.groups.findData("ฝาข้าง ฝาท้าย"))  # one group by itself: no bolts of the others
    assert {p.group for p, _off in tab.view.shown_parts()} <= {"ฝาข้าง ฝาท้าย", a3.REF_GROUP}
    tab.groups.setCurrentIndex(0)
    # the vehicle and the bolts come with the 15 steps: the view must have their shapes
    tab.use_dump_sequence(ask=False)
    tab.view.grab()
    assert set(tab.view._meshes) == {p.id for p in tab.model.parts}


def test_the_simulated_picture_in_the_card_and_the_big_window(app, tab):
    tab.find_fixings()
    hinge, point = tab.model.parts[0], fixings.fixings(tab.model)[0]
    tab.show_part_card(hinge)
    popup = tab.popup
    assert popup.media.currentIndex() == 0 and "M5×16" in popup.held.text() and popup.held.isVisibleTo(popup)
    popup.tab_studio.click()
    assert popup.media.currentIndex() == 2 and "กำลังสร้าง" in popup.studio.text()
    assert _until(app, lambda: not popup.studio.pixmap().isNull())
    first = popup.studio.pixmap().cacheKey()
    tab.show_part_card(tab.model.parts[1])  # the next part opens with the same tab
    assert popup.media.currentIndex() == 2 and _until(app, lambda: not popup.studio.pixmap().isNull())
    tab.show_part_card(hinge)
    assert popup.studio.pixmap().cacheKey() == first  # not made a second time
    # the big window: the list, a point from close by, confirming it
    popup.studio_btn.click()
    window = tab.studio
    assert _until(app, lambda: window.scene is not None and window.bar.isHidden())
    # beside it: where the hinge goes, and its bolt from close by, each with the whole body and the place in it
    assert [v.card.what for v in window.cards] == ["place", "point"] and window.form.isHidden() and not window.frame.full().isNull()
    assert _until(app, lambda: _quiet(window) and all(v.done for v in window.cards))
    where, bolt = window.cards
    assert not where.zoom.isNull() and not where.small.isNull() and "ตำแหน่งติดตั้ง" in where.text() and "จากหน้าสุด" in where.text()
    assert bolt.text().startswith("1.  สกรูหัวเตเปอร์ M5×16") and "แนวกลาง" in bolt.text()
    where.enlarged.emit(where)  # a click on the picture: that one big, the list stays
    assert _until(app, lambda: _quiet(window)) and window.scene.cards is None and len(window.cards) == 2 and window.form.isHidden()
    window.go_back()
    assert window.scene.cards is not None and not window.back_btn.isEnabled()  # kept: no waiting
    bolt = window.cards[1]
    assert bolt.done  # made once
    bolt.opened.emit(bolt)
    assert not window.form.isHidden() and window.form.size.currentText() == "M5" and window.back_btn.isEnabled()
    assert _until(app, lambda: len(window.scene.marks) == 4 and _quiet(window))
    window.form.size.setCurrentText("M7")
    window.form.save_btn.click()
    assert "M4 M5" in window.form.wrong.text() and not point.fix["confirmed"]
    window.form.size.setCurrentText("M6")
    window.form.confirmed.setChecked(True)
    window.form.save_btn.click()
    point = fixings.fixings(tab.model)[0]
    assert point.fix["confirmed"] and "M6×16" in point.name and "M6×16" in window.title.text()
    assert _until(app, lambda: window.bar.isHidden() and not window.scene.waiting)
    assert tab.view._meshes[point.id].source is point.mesh  # the 3D view shows the new bolt


def test_a_picture_of_the_view_and_its_file(app, tab, tmp_path):
    tab.find_fixings()
    assert tab.open_studio_view()
    window = tab.studio
    assert window.save(str(tmp_path / "x.png")) == ""  # nothing to save yet
    assert _until(app, lambda: window.scene is not None and window.bar.isHidden())
    assert len(window.scene.solids) >= 4 and window.scene.waiting
    path = window.save(str(tmp_path / "ภาพ"))
    from PySide6.QtGui import QImage

    assert _until(app, lambda: os.path.exists(path) and window.save_btn.isEnabled())
    image = QImage(path)
    assert path.endswith(".png") and image.width() == 240 and image.height() > 150  # with its title over it
    window.turn(35)
    assert _until(app, lambda: window.bar.isHidden())
    # beside the whole body: how many points; beside a step: its own bolts, each leads to its close-up
    assert len(window.cards) == 1 and "ทั้งคันมีจุดยึด" in window.cards[0].text()
    step = next(p.step for p in fixings.fixings(tab.model))
    tab.go(step, animate=False)
    assert tab.open_studio_view() and _until(app, lambda: window.bar.isHidden())
    points = [v for v in window.cards if v.card.what == "point"]
    assert len(points) == len(fixings.lines(tab.model, step=step)) and "ยึด" in points[0].text()
    assert {v.card.ids[0] for v in window.cards if v.card.what == "place"} == {"c1", "c2"}  # and the parts of the step
    small = window.save(str(tmp_path / "ขั้น.png"))  # with every zoomed picture, looked at or not
    assert _until(app, lambda: os.path.exists(small)) and all(v.done for v in window.cards) and QImage(small).height() > image.height()
    points[0].opened.emit(points[0])
    assert _until(app, lambda: window.bar.isHidden()) and window._point in {p.id for p in fixings.fixings(tab.model)}
    tab.set_model(_hinged())  # another model: the window of the old one closes
    assert tab.studio is None


def test_the_m12_bolts_are_as_long_as_rrs_uses_them():
    """35 mm as a rule, 50 mm on Ford's rearmost mounts; what a person decided stays; a model that was kept takes them over."""
    job = im.InstallJob(product="dump_body")
    job.apply_product()
    model = _model(*(_part(n, f"ขาเต้า {n}", "ขายึดแชสซี", 5, _plate((x, 400, 300), "z", 5.0, 6.5)) for n, x in ((1, 400), (2, 1200), (3, 2600))))
    assert fixings.find(model, job) == 3
    points = sorted(fixings.fixings(model), key=lambda p: p.fix["at"][0])
    assert [(p.fix["size"], p.fix["length"]) for p in points] == [("M12", 35), ("M12", 35), ("M12", 50)] and "M12×50" in points[2].name
    assert "ตามที่ RRS ใช้" in points[0].fix["warn"] and "ตามที่ RRS ใช้" not in points[2].fix["warn"]
    for p in points:  # as they were kept before
        p.fix["length"] = 45
        fixings.refresh(p)
    points[1].fix["confirmed"] = True
    model.steps[6].torque = "M14 เกรด 10.9: 150–200 Nm"
    assert fixings.settle(model, job) == 2 and model.steps[6].torque == "M12 เกรด 10.9: 95–125 Nm"
    assert [p.fix["length"] for p in points] == [35, 45, 50] and "M12×35" in points[0].name
    assert fixings.settle(model, job) == 0
    fixings.find(model, job)
    assert sorted(p.fix["length"] for p in fixings.fixings(model)) == [35, 45, 50]
