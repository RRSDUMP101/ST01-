"""ภาพซูมตำแหน่งติดตั้ง แบบประจำผลิตภัณฑ์ และคู่มือ PDF: where a part goes, the model that is kept, the printed book."""

import json
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from partlist_studio.core import assembly3d as a3  # noqa: E402
from partlist_studio.core import fixings, pictures, places, sheetmetal, studio  # noqa: E402
from partlist_studio.core import install_manual as im  # noqa: E402
from partlist_studio.core.library import Library  # noqa: E402


def _job(product="flat_tray", **kw) -> im.InstallJob:
    job = im.InstallJob(product=product, **kw)
    job.apply_product()
    return job


def _box(n, name, pos, size, group="ตัวถัง", step=1) -> a3.Part3D:
    faces = [[p[i] for i in (0, k, k + 1)] for p, _e in a3.box_faces(*size) for k in (1, 2)]
    mesh = (np.asarray(faces, dtype=float) + np.asarray(pos, dtype=float)).tolist()
    return a3.Part3D(f"m{n}", name, group, "mesh", mesh=mesh, step=step, cull=True)


def _body(*more) -> a3.AssemblyModel:
    """A floor 2 m long with a side panel at −Y, a bracket on the outside of it, and later a cover right over the bracket."""
    parts = [_box(1, "พื้น", (0, -500, 0), (2000, 1000, 5)), _box(2, "ฝาข้าง ซ้าย", (0, -505, 5), (2000, 5, 400), step=2),
             _box(3, "ขายึด", (1500, -515, 150), (60, 10, 80), step=3), _box(4, "ฝาครอบ", (1400, -600, 50), (300, 5, 300), step=4), *more]
    return a3.AssemblyModel("ทดสอบ", parts, [a3.Step(f"ขั้น {n}", phase="งานบนรถ") for n in range(1, 5)], source="file")


# --------------------------------------------------------------------------- the place of a part
def test_the_camera_goes_to_the_side_where_the_part_can_be_seen():
    model = _body()
    scenery = places.Scenery(model)
    scene = scenery.of_part(model.parts[2])
    # the bracket is on the left (−Y) outside: from there, and without the cover that comes a step later
    assert places.toward(scene.yaw, scene.pitch)[1] < -0.3 and scene.hidden == [] and scene.through == []
    assert [s.look for s in scene.solids].count(places.HERE) == 1 and scene.cards is None
    assert "ด้านซ้าย" in scene.words and "ช่วงท้าย" in scene.words and "1,530 มม." in scene.words
    lo, hi = scene.frame
    assert all(lo[i] < c < hi[i] for i, c in enumerate(model.parts[2].centre())) and hi[0] - lo[0] < 400  # from close by
    # what is far away is not drawn, and the big sheets end where the picture does
    assert all(np.abs(s.tri[:, :, 0] - 1530).max() < 1200 for s in scene.solids)


def test_what_stands_before_a_part_is_taken_away_and_said():
    model = _body()
    model.parts[3].step = 1  # the cover is there from the start, on all sides of the bracket
    model.parts += [_box(5, "ฝาครอบบน", (1400, -600, 350), (300, 95, 5)), _box(6, "ฝาครอบล่าง", (1400, -600, 45), (300, 95, 5)),
                    _box(7, "ฝาครอบหน้า", (1395, -600, 50), (5, 95, 300)), _box(8, "ฝาครอบท้าย", (1700, -600, 50), (5, 95, 300))]
    scene = places.Scenery(model).of_part(model.parts[2])
    assert scene.hidden and all(h.startswith("ฝา") for h in scene.hidden)
    # a pin inside a block: the block tells where it is, so it stays, and the pin is drawn through it
    pin = a3.AssemblyModel("หมุด", [_box(1, "บล็อก", (20, 20, 20), (160, 160, 160)), _box(2, "หมุด", (90, 90, 60), (20, 20, 80), step=2)],
                           [a3.Step("1"), a3.Step("2")], source="file")
    scene = places.Scenery(pin).of_part(pin.parts[1])
    assert scene.hidden == [] and len(scene.through) == 1


def test_the_place_of_a_kind_of_bolt_and_the_small_picture_of_the_whole():
    model = a3.build_for_job(_job())
    fixings.find(model, _job())
    step = next(p.step for p in fixings.fixings(model))
    cards = pictures.cards_of_step(model, step, {p.id for p in model.parts})
    card = next(c for c in cards if c.what == "point" and len(c.ids) > 1)
    scene = places.Scenery(model).of_card(card)
    assert scene.title == fixings.text_of(model.part(card.ids[0]).fix) and scene.waiting
    assert scene.marks and all(m.ring >= 14 for m in scene.marks) and len(scene.map.spots) == len(card.ids)
    h, w = scene.map.rgb.shape[:2]
    assert (w, h) == places.MAP and 0 < scene.map.ring[0] < w and 0 < scene.map.ring[1] < h
    orange = (scene.map.rgb[:, :, 0].astype(int) - scene.map.rgb[:, :, 2]) > 90
    assert orange.sum() >= len(card.ids)  # every one of them is in it
    shot = studio.shoot(scene.solids, scene.yaw, scene.pitch, 160, 100, 6, margin=scene.fill, on_floor=False, frame=scene.frame, plain=True)
    assert ((shot.rgb[:, :, 0].astype(int) - shot.rgb[:, :, 2]) > 60).any() and shot.size(scene.marks[0].at, 10.0) > 0
    # the parts of the step are in the list too, those of one name once
    names = [c.words.split("\n")[0] for c in cards if c.what == "place"]
    assert names and len(names) == len(set(names))


def test_a_hole_with_a_pin_in_it_needs_no_bolt():
    """The corner pins of the flat tray have a ring on their end: their box does not tell that the shank fills the hole."""
    lug = [sheetmetal.placed(sheetmetal.sheet(40, 40, 10, [sheetmetal.circle(20, 20, 12)]), (0, 0, z), (1, 0, 0), (0, 1, 0), (0, 0, 1)) for z in (0, 30)]
    axis = tuple(np.round(lug[0].reshape(-1, 3).min(axis=0) + np.ptp(lug[0].reshape(-1, 3), axis=0) / 2, 3))
    k = int(np.argmin(np.ptp(lug[0].reshape(-1, 3), axis=0)))  # the way of the hole
    way = np.eye(3)[k]
    rod = sheetmetal.rod(12, 90)
    long = int(np.argmax(np.ptp(rod.reshape(-1, 3), axis=0)))
    rod = np.roll(rod, k - long, axis=2)
    rod = rod - (rod.reshape(-1, 3).min(axis=0) + rod.reshape(-1, 3).max(axis=0)) / 2 + np.array(axis) + way * 15
    ring = _box(9, "", tuple(np.array(axis) + way * 58 - (0 if k else 0)), (30, 30, 4)).mesh
    parts = [a3.Part3D(f"m{n}", f"หู {n}", "ฝา", "mesh", mesh=np.asarray(t).tolist(), step=1) for n, t in enumerate(lug, 1)]
    model = a3.AssemblyModel("หู", parts, [a3.Step("1", phase="งานบนรถ")], source="file")
    assert fixings._stuck_in(rod, np.array(axis) + way * 15, way, 6.0, 40.0)
    assert not fixings._stuck_in(np.concatenate(lug), np.array(axis) + way * 15, way, 6.0, 40.0)  # the rims themselves are no pin
    alone = fixings.find(model)
    model.parts.append(a3.Part3D("m3", "สลักมุมมีห่วง", "ฝา", "mesh", mesh=np.concatenate([rod, np.asarray(ring, dtype=float)]).tolist(), step=1))
    assert fixings.find(model) <= alone and not any({"m1", "m2"} <= set(p.fix["holds"]) for p in fixings.fixings(model))


# --------------------------------------------------------------------------- the model that is kept for a product
def test_the_standard_model_of_a_product(tmp_path):
    kept = Library(tmp_path / "std")
    model = a3.build_for_job(_job())
    fixings.find(model, _job())
    model.source = "file"
    assert not kept.has("flat_tray") and kept.get("flat_tray") is None and kept.about("flat_tray") == {}
    kept.put("flat_tray", model, "พื้นเรียบ.stp")
    assert kept.has("flat_tray") and kept.about("flat_tray")["file"] == "พื้นเรียบ.stp" and kept.keep_words("flat_tray", model) == "same"
    # what a person changes is kept, without writing the triangles again
    shapes = (tmp_path / "std" / "flat_tray.npz").stat().st_mtime_ns
    model.parts[4].name, model.paint = "ชื่อใหม่", "#A81C22"
    point = fixings.fixings(model)[0]
    point.fix.update(confirmed=True, size="M10")
    fixings.refresh(point)
    assert kept.keep_words("flat_tray", model) == "kept" and (tmp_path / "std" / "flat_tray.npz").stat().st_mtime_ns == shapes
    again = Library(tmp_path / "std").get("flat_tray")
    assert again.parts[4].name == "ชื่อใหม่" and again.paint == "#A81C22" and len(again.parts) == len(model.parts) and again.problems() == model.problems()
    assert fixings.fixings(again)[0].fix["size"] == "M10" and len(fixings.fixings(again)[0].mesh) == len(point.mesh)
    for p, q in zip(model.parts, again.parts):
        assert np.allclose(p.bounds(), q.bounds(), atol=0.01), p.name
    # other shapes: they have to be written anew
    a3.swap_up_axis(model)
    assert kept.keep_words("flat_tray", model) == "shapes"
    kept.remove("flat_tray")
    assert not kept.has("flat_tray")


def test_confirmed_bolts_stay_when_the_drawing_is_read_again(tmp_path):
    kept = Library(tmp_path)
    model = a3.build_for_job(_job())
    fixings.find(model, _job())
    point = fixings.fixings(model)[0]
    point.fix.update(confirmed=True, size="M10", length=50)
    kept.put("flat_tray", model)
    new = a3.build_for_job(_job())
    fixings.find(new, _job(), kept.decided("flat_tray"))
    sure = [p.fix for p in fixings.fixings(new) if p.fix["confirmed"]]
    assert len(sure) == 1 and (sure[0]["size"], sure[0]["length"]) == ("M10", 50) and kept.decided("dump_body") == []


# --------------------------------------------------------------------------- the page
@pytest.fixture
def window(tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from partlist_studio.ui import theme
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    app.setStyleSheet(theme.STYLE_SHEET)
    w = MainWindow(AppState(data_dir=tmp_path / "data"))
    w.go("install")
    yield w
    w.state.dirty = False
    w.close()


def _until(done, seconds=40.0) -> bool:
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if done():
            return True
        time.sleep(0.01)
    return False


def _choose(page, product: str) -> None:
    page.inputs["product"].setCurrentIndex(page.inputs["product"].findData(product))
    page.apply_product()


def test_the_page_opens_the_standard_model_and_keeps_what_is_changed(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    page = window.pages["install"]
    tab = page.assembly
    assert tab.model.source == "auto" and any("ยังไม่มีแบบประจำ" in words for words, _f in tab.standard_actions())
    sample = tab.model
    tab.model.parts[4].name = "คานของ RRS"
    assert tab.use_as_standard("แบบจริง.stp") and tab.title.text().startswith("★")
    assert _until(lambda: not tab._putting) and tab.library.has("flat_tray")  # written on a worker
    tab.model.paint = "#1E3F7A"
    tab.keep_changes()
    # another product, and back: it is read again, with everything that was changed
    _choose(page, "trailer_box")
    assert tab.model is not None and tab._standard == "" and tab.model.source == "auto" and "หางลาก" in tab.title.text()
    _choose(page, "flat_tray")
    assert tab.model is None and "กำลังเปิดแบบประจำ" in tab.title.text()  # on a worker
    assert _until(lambda: tab._model is not None) and tab._standard == "flat_tray"
    assert tab.model is not sample and tab.model.paint == "#1E3F7A" and tab.model.parts[4].name == "คานของ RRS"
    page.inputs["body_length"].setValue(1850)  # the real model does not follow the sizes of a job
    assert tab._standard == "flat_tray" and "1.85" not in tab.model.name
    # the sample, for once; the standard one is still there
    tab.rebuild(force=True)
    assert tab.model.source == "auto" and tab._standard == "" and tab.library.has("flat_tray")
    page.job_changed = tab.job_changed()
    assert tab.model.source == "auto"
    does = dict(tab.standard_actions())
    next(f for words, f in does.items() if words.startswith("เปิดแบบประจำ"))()
    assert _until(lambda: tab._standard == "flat_tray")
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    tab.forget_standard()
    assert not tab.library.has("flat_tray") and tab.model.source == "auto"


def test_a_drawing_of_another_product_changes_the_job_when_wanted(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from partlist_studio.core import sequences
    from partlist_studio.core.library import owner_of

    page = window.pages["install"]
    tab = page.assembly
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **_k: asked.append(a[2]) or QMessageBox.Yes)
    model = a3.build_for_job(_job("trailer_box"))
    model.source = "file"
    tab.set_model(model)
    whose = owner_of(tab.library, sequences.TRAILER, "หาง.stp", model, "flat_tray")
    assert (whose.product, whose.sure) == ("trailer_box", True)  # the first of its kind: no question which product it is
    assert tab._settle(whose, sequences.TRAILER, "หาง.stp") == "trailer_box"
    assert "หางลาก" in asked[0] and page.job.product == "trailer_box" and tab._standard == "trailer_box" and tab.model is model
    assert _until(lambda: tab.library.has("trailer_box") and not tab._putting)


def test_the_name_of_the_page_its_form_and_how_far_the_job_is(window):
    from partlist_studio.ui.main_window import NAV

    assert dict(NAV)["install"].endswith("Assembly Manual")
    page = next(c for c in window.commands() if c.where == "หน้า" and "Assembly Manual" in c.title)
    assert "คู่มือการประกอบและติดตั้ง" in page.detail  # Ctrl+K finds it by its Thai name too
    page = window.pages["install"]
    shown = lambda: {t for t, b in page.boxes.items() if not b.isHidden()}  # noqa: E731
    assert "กระบะดั้มพ์" not in shown() and "การยึด" in shown()
    _choose(page, "dump_body")
    assert "กระบะดั้มพ์" in shown()
    _choose(page, "trailer_box")
    assert shown() == {"งาน & รถ", "ขนาดตัวถัง (มม.)", "ลากจูง"} and page.job.tow_hitch == "4.5T" and page.inputs["cab_gap"].isHidden()
    _choose(page, "flat_tray")
    assert page.job.tow_hitch == ""  # the hitch of the trailer went with it
    # the strip beside the tabs
    assert "ติดตั้ง 0/" in page.status["steps"].text() and page.status["points"].isHidden()
    tab = page.assembly
    fixings.find(tab.model, page.job)
    tab.progressed.emit()
    assert not page.status["points"].isHidden() and "ยืนยัน 0/" in page.status["points"].text() and "0/13" in page.status["asm"].text()
    tab.go(1, animate=False)
    tab.done.setChecked(True)
    assert "1/13" in page.status["asm"].text()
    page.status["asm"].click()
    assert page.tabs.currentWidget() is tab and tab.step == 2  # the first that is not done
    page.status["steps"].click()
    assert page.tabs.currentIndex() == 2 and page.stable.currentRow() == 0
    page.status["bemm"].click()
    assert page.tabs.currentIndex() == 1


def test_a_step_of_the_installation_leads_to_its_picture(window):
    page = window.pages["install"]
    for product, step_id, words in (("flat_tray", "mount_bolt", "ขันสลักยึด"), ("dump_body", "tip_hoist", "ชุดยก"), ("trailer_box", "tow_chains", "ต่อพ่วง")):
        _choose(page, product)
        row = next(r for r, s in enumerate(page.steps) if s.id == step_id)
        steps = page.assembly.step_list()
        n = im.shown_in_3d(step_id, [s.title for s in steps])
        assert words in steps[n - 1].title and page.stable.item(row, 9).text() == f"▶ ขั้น {n}"
    page._step_clicked(row, 9)
    assert page.tabs.currentWidget() is page.assembly and page.assembly.step == n
    assert {"tow_couple", "tow_chains", "tow_lights", "tow_run"} <= {s.id for s in page.steps if s.ref == im.GENERAL}  # not said to be Ford's
    assert im.shown_in_3d("rcv_doc", ["ไฟท้าย"]) == 0


# --------------------------------------------------------------------------- the printed manual
def test_the_manual_with_a_picture_of_every_fastening_point(window, tmp_path, monkeypatch):
    from partlist_studio.ui import manual_pdf

    monkeypatch.setattr(places, "THUMB", (120, 74))
    monkeypatch.setattr(manual_pdf, "COVER_SIZE", (150, 94))
    page = window.pages["install"]
    page.job.job_no = "SO-1"
    tab = page.assembly
    model = tab.model
    fixings.find(model, page.job)
    keep = {p.id for p in fixings.fixings(model)[:3]}
    model.parts = [p for p in model.parts if not p.fix or p.id in keep]
    quick = tmp_path / "เร็ว.pdf"
    assert tab.export_pdf(str(quick), quick=True) and quick.stat().st_size > 50_000 and tab._photographer is None
    full = tmp_path / "เต็ม.pdf"
    assert tab.export_pdf(str(full), quick=False) and tab._photographer is not None
    assert tab.export_pdf(str(tmp_path / "x.pdf")) == ""  # one at a time
    assert _until(lambda: tab._photographer is None) and full.stat().st_size > quick.stat().st_size
    # the pictures are there now, on the disk too: the next book takes no time, and nobody is asked
    maker = manual_pdf.Photographer(tab, model, type(tab.zooms)(tab.zooms.folder))
    assert maker.left == [] and maker.cover is not None and all(z[2] for z in maker.zooms.values())
    model.parts[0].step = 2  # something else stands there: they have to be made again
    assert manual_pdf.Photographer(tab, model, tab.zooms).left


def test_the_book_names_the_pages_of_its_steps(window, tmp_path):
    from partlist_studio.ui import manual_pdf

    model = window.pages["install"].assembly.model
    fixings.find(model, _job())
    book = manual_pdf._Book("เล่ม")
    m = manual_pdf.Manual(model, "กระบะ", cards=manual_pdf.cards_of(model), done={2})
    manual_pdf._cover(book, m)
    manual_pdf._contents(book, m)
    manual_pdf._to_fetch(book, m)
    before = len(book.pages)
    for n in range(1, len(model.steps) + 1):
        manual_pdf._step(book, m, n)
        assert book.y <= manual_pdf.BOTTOM + 60  # nothing runs off the page
    assert book.marks[1] == before + 1 and list(book.marks) == list(range(1, 14)) and sorted(book.marks.values()) == list(book.marks.values())
    assert manual_pdf.write_manual(m, tmp_path / "b.pdf") >= len(model.steps) + 4
    assert json.dumps([c.words for c in m.cards[next(iter(m.cards))]])


def test_the_program_writes_arabic_digits_on_a_thai_windows():
    from pathlib import Path

    from PySide6.QtCore import QLocale

    import partlist_studio.app as program

    assert "QLocale.setDefault(QLocale(QLocale.English" in Path(program.__file__).read_text(encoding="utf-8")
    assert QLocale(QLocale.English, QLocale.UnitedStates).toString(400) == "400"
