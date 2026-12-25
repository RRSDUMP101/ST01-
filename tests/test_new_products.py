"""สินค้าใหม่ แบบใหม่ รถรุ่นอื่น: what the program does with a body it has never seen, and with a new edition of one it has."""

import copy
import json
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from partlist_studio.core import assembly3d as a3
from partlist_studio.core import catalogue, drafts, revise, sequences
from partlist_studio.core import install_manual as im
from partlist_studio.core.library import Library, ReadBefore, owner_of


def _mesh(x, y, z, lx, ly, lz) -> list:
    corner = [(x + a * lx, y + b * ly, z + c * lz) for a in (0, 1) for b in (0, 1) for c in (0, 1)]
    out = []
    for a, b, c, d in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
        out += [[list(corner[a]), list(corner[b]), list(corner[c])], [list(corner[a]), list(corner[c]), list(corner[d])]]
    return out


def _cage(names: bool = True, along: str = "x") -> a3.AssemblyModel:
    """A fruit cage body nobody has steps for: 2600 × 1900 × 1500, its tailgate at the rear."""
    rows = [("คานแม่ ซ้าย", (0, 400, 0, 2600, 80, 100)), ("คานแม่ ขวา", (0, 1420, 0, 2600, 80, 100)),
            *((f"คานขวาง 0{n + 1}", (n * 600, 0, 100, 50, 1900, 50)) for n in range(5)),
            ("แผ่นพื้นตีนไก่", (0, 0, 150, 2600, 1900, 4)),
            *((f"เสาคอก {n}", (x, y, 154, 40, 40, 1300)) for n, (x, y) in enumerate(((0, 0), (0, 1860), (2560, 0), (2560, 1860)), 1)),
            ("แผงข้าง ซ้าย", (40, 0, 300, 2520, 3, 900)), ("แผงข้าง ขวา", (40, 1897, 300, 2520, 3, 900)),
            ("ฝาท้าย", (2590, 50, 160, 5, 1800, 900)), ("บานพับฝาท้าย 01", (2585, 200, 150, 40, 60, 20)), ("บานพับฝาท้าย 02", (2585, 1600, 150, 40, 60, 20)),
            ("ไฟท้าย LED ซ้าย", (2600, 20, 60, 30, 150, 80)), ("Hex bolt M8x20", (2590, 220, 150, 20, 13, 13))]
    parts = []
    for n, (name, (x, y, z, lx, ly, lz)) in enumerate(rows, 1):
        if along == "y":
            x, y, lx, ly = y, x, ly, lx
        parts.append(a3.Part3D(f"p{n}", name if names else f"Part{n:03d}", "ชุดประกอบ", "mesh", mesh=_mesh(x, y, z, lx, ly, lz), step=1, cull=True, color="#AAAAAA"))
    return a3.AssemblyModel("คอกผลไม้", parts, [a3.Step("1")], source="file")


# --------------------------------------------------------------------------- the catalogue
@pytest.fixture
def known(tmp_path):
    yield catalogue.Catalogue(tmp_path / "products.json")
    catalogue.Catalogue(tmp_path / "none.json")  # the products of the program again


def test_a_product_is_added_changed_and_taken_away(known, tmp_path):
    new = known.put(im.Product("", "กระบะคอกผลไม้", "tray", 2600, 1900, 1500, mass=420))
    assert catalogue.is_own(new.key) and im.PRODUCTS[new.key].name == "กระบะคอกผลไม้" and list(im.PRODUCTS)[:4] == list(catalogue.BUILT_IN)
    job = im.InstallJob(product=new.key)
    job.apply_product()
    assert (job.body_length, job.body_width, job.body_height, job.body_mass) == (2600, 1900, 1500, 420)
    assert im.check(job) and im.procedure(job)  # the checks work for it as for the four
    # the sizes of one the program came with are changed, and go back
    known.put(im.Product("flat_tray", "กระบะพื้นเรียบ 2.70 ม.", "tray", 2700, 1960, 1000))
    again = catalogue.Catalogue(tmp_path / "products.json")
    assert im.PRODUCTS["flat_tray"].length == 2700 and new.key in im.PRODUCTS
    assert again.remove("flat_tray") and im.PRODUCTS["flat_tray"] == catalogue.BUILT_IN["flat_tray"]
    # a job of it opens on a computer that has never heard of the product
    job.save(tmp_path / "a.rrsinst")
    assert again.remove(new.key) and new.key not in im.PRODUCTS
    assert again.take(im.product_in(tmp_path / "a.rrsinst")) and im.InstallJob.load(tmp_path / "a.rrsinst").product_spec.name == "กระบะคอกผลไม้"
    assert not again.take(im.product_in(tmp_path / "a.rrsinst"))  # it is known now


def test_a_damaged_catalogue_or_job_does_not_stop_the_program(tmp_path):
    for text in ("", "[]", '{"products": 3}', '{"products": [1, {"key": "../x", "name": "a", "kind": "tray"}, {"key": "a", "name": "", "kind": "tray"}, {"key": "b", "name": "b", "kind": "จรวด"}, '
                                             '{"key": "ok", "name": "ดี", "kind": "tray", "length": "ยาว", "mass": null}]}'):
        (tmp_path / "p.json").write_text(text, encoding="utf-8")
        known = catalogue.Catalogue(tmp_path / "p.json")
        assert set(known.own) <= {"ok"}
    assert im.PRODUCTS["ok"].length == 0
    job = im.InstallJob(product="ok", body_length=1234)
    job.apply_product()
    assert job.body_length == 1234  # a product without sizes leaves those of the job
    catalogue.Catalogue(tmp_path / "none.json")
    bad = {"job": {"cab": "rocket", "bolt_size": "M99", "body_length": "ยาว", "passengers": 2.7, "payload": "nan", "record": [1], "tow_hitch": "9T", "new_field": 1}}
    (tmp_path / "bad.rrsinst").write_text(json.dumps(bad), encoding="utf-8")
    job = im.InstallJob.load(tmp_path / "bad.rrsinst")
    assert (job.cab, job.bolt_size, job.body_length, job.passengers, job.payload, job.record) == ("single", "M14", 2600, 3, 1000, {})
    assert im.check(job) and im.render_html(job)
    (tmp_path / "bad.rrsinst").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        im.InstallJob.load(tmp_path / "bad.rrsinst")


def test_the_model_tells_the_sizes_and_the_mass():
    size = catalogue.measure(_cage())
    assert (size["length"], size["width"], size["height"]) == (2630, 1900, 1454)
    assert 800 < size["mass"] < 1000 and abs(size["cg_y"]) < 20  # solid bars here: 7.85 g/cm³ of what the faces close in
    new = catalogue.draft(_cage(), "งานประกอบ_คอกผลไม้-v2.stp", "tray")
    assert new.name == "งานประกอบ คอกผลไม้ v2" and new.key == "" and new.length == 2630 and "ตรวจ" in new.note
    assert catalogue.draft(_cage(), "model (2).stp", "tipper").name == "กระบะดั้มพ์ 1.90 × 2.63 ม."  # a file name that says nothing
    assert catalogue.measure(a3.AssemblyModel("ว่าง", [])) == {}


def test_a_product_for_another_make_brings_its_vehicle_to_the_job(known, tmp_path):
    make = catalogue.make_from
    assert make("คอกผลไม้ Isuzu NLR.stp") == "Isuzu NLR" and make("กระบะ_hino v2.stp") == "Hino" and make("งานประกอบ ford.stp") == "" and make("diagram.stp") == ""
    new = known.put(catalogue.draft(_cage(), "คอกผลไม้ Isuzu NLR.stp", "tray"))
    job = im.InstallJob(product=new.key)
    job.apply_product()
    assert not job.is_ford and job.vehicle_name == "Isuzu NLR" and "Isuzu NLR" in im.render_html(job)
    assert catalogue.Catalogue(tmp_path / "products.json").own[new.key].vehicle == "Isuzu NLR"
    job.product = "flat_tray"  # one that goes on any vehicle: the vehicle of the job stays
    job.apply_product()
    assert job.vehicle_name == "Isuzu NLR"


# --------------------------------------------------------------------------- another vehicle
def test_another_vehicle_is_not_judged_by_the_limits_of_the_ford():
    job = im.InstallJob(cab=im.OTHER, vehicle="Isuzu NLR 130", product="dump_body", body_width=2400)
    found = im.check(job)
    assert not [f for f in found if f.status in (im.PASS, im.FAIL)] and "Ford Ranger Super Duty เท่านั้น" in found[0].text
    assert {"ขนาดตัวถัง", "การยึด", "กระบะดั้มพ์"} <= {f.topic for f in found}
    steps = im.procedure(job)
    assert len(steps) >= 9 and not any("BEMM" in s.detail or s.ref[:1].isdigit() for s in steps)
    page = im.render_html(job)
    assert "Isuzu NLR 130" in page and "อ้างอิง Ford" not in page and "ผลตรวจตาม BEMM" not in page
    ford = im.InstallJob(product="dump_body")
    assert [f for f in im.check(ford) if f.status == im.PASS] and "ผลตรวจตาม BEMM" in im.render_html(ford)
    assert "รถทุกคู่" in a3.dump_sequence(job)[4].check  # no spacing of Ford's mounts


# --------------------------------------------------------------------------- a body nobody has steps for
def test_what_a_name_says_a_part_is():
    say = drafts.role_of_text
    assert say("บานพับประตูข้าง") == "hardware" and say("ประตูข้าง") == "doors" and say("คานรับพื้น") == "cross" and say("แผ่นพื้นตีนไก่") == "floor"
    assert say("Door hinge LH") == "hardware" and say("Floor beam") == "cross" and say("rear lamps") == "electric" and say("Main beam 02") == "base"
    assert say("Part012") == "" and say("ล้อมคอก") == "posts" and say("ขาเต่า 1") == "base"


@pytest.mark.parametrize("names", [True, False])
def test_an_unknown_body_gets_an_order_from_the_ground_up(names):
    model = _cage(names)
    made = sequences.sort_model(model, im.InstallJob())
    assert made.kind == "" and made.title.startswith("ลำดับร่าง")
    step = {p.id: p.step for p in model.parts}
    beam, cross, floor, post, wall = step["p1"], step["p3"], step["p8"], step["p9"], step["p13"]
    assert beam < cross < floor < post < wall
    titles = [s.title for s in model.steps]
    assert any(t.startswith("ยกขึ้นรถ") for t in titles) and not model.problems()
    assert all(p.step for p in model.parts) and all("ร่างโดยโปรแกรม" in s.detail for s in model.steps)
    if names:
        assert wall < step["p15"] < step["p16"] < step["p18"]  # tailgate, its hinges, the lamp
        assert step["p19"] >= step["p15"]  # a bolt goes with what it holds
        assert model.parts[0].look == "ดำ" and made.unsorted == 0


def test_a_body_that_was_drawn_across_or_backwards_is_turned():
    model = _cage(along="y")
    sequences.sort_model(model, im.InstallJob())
    lo, hi = model.bounds([p for p in model.parts if not p.fix])
    assert hi[0] - lo[0] > hi[1] - lo[1]
    gate = next(p for p in model.parts if p.name.startswith("ฝาท้าย"))
    assert gate.centre()[0] > (lo[0] + hi[0]) / 2  # +X is the rear


def test_a_small_unknown_thing_keeps_a_step_for_each_group():
    parts = [a3.Part3D(f"p{n}", f"x{n}", g, dims=[10, 10, 10], pos=[n * 20, 0, 0]) for n, g in enumerate("กกขข")]
    model = a3.AssemblyModel("เล็ก", parts)
    made = sequences.sort_model(model, im.InstallJob())
    assert made.title == "" and [s.title for s in model.steps] == ["ประกอบกลุ่ม ก", "ประกอบกลุ่ม ข"]


# --------------------------------------------------------------------------- a new edition of a drawing
def _edition() -> tuple[a3.AssemblyModel, a3.AssemblyModel]:
    old = _cage()
    sequences.sort_model(old, im.InstallJob())
    beam = next(p for p in old.parts if p.id == "p1")
    a3.rename_part(old, beam, "คานหลักของ RRS")
    beam.part_no, beam.note = "RRS-F-1", "ตัดเผื่อ 5 มม. · " + beam.note
    old.photos["คานหลักของ RRS"] = "รูป"
    old.steps[0].title, old.paint = "เชื่อมโครงแบบของเรา", "#1E3F7A"
    new = _cage()
    for p in new.parts:  # exported from another place, one post longer, the lamp gone, a gusset more
        for f in p.mesh:
            for c in f:
                c[0] += 900
    new.parts[8].mesh = _mesh(900, 0, 154, 40, 40, 1500)
    new.parts = [p for p in new.parts if p.id != "p18"]
    new.parts.append(a3.Part3D("p40", "ค้ำมุมคอก", "ชุดประกอบ", "mesh", mesh=_mesh(940, 40, 200, 100, 5, 100), step=1, cull=True))
    return old, new


def test_a_new_edition_takes_over_what_was_done_and_says_what_is_different():
    old, new = _edition()
    made = sequences.sort_model(new, im.InstallJob(), before=old)
    beam = next(p for p in new.parts if p.id == "p1")
    assert (beam.name, beam.part_no) == ("คานหลักของ RRS", "RRS-F-1") and "ตัดเผื่อ" in beam.note and new.photos["คานหลักของ RRS"] == "รูป"
    assert new.steps[0].title == "เชื่อมโครงแบบของเรา" and new.paint == "#1E3F7A"
    assert [p.name for p in made.changes.added] == ["ค้ำมุมคอก"] and [p.name for p in made.changes.gone] == ["ไฟท้าย LED ซ้าย"]
    assert len(made.changes.changed) == 1 and made.changes.changed[0][1].id == "p9"
    assert new.note.startswith("ต่างจากแบบก่อน: เพิ่ม 1 ชิ้น (ค้ำมุมคอก), หายไป 1 ชิ้น") and "เปลี่ยนขนาด 1 ชิ้น" in new.note
    assert all(1 <= p.step <= len(new.steps) for p in new.parts)
    # the same file once more: nothing differs
    twin = _cage()
    first = _cage()
    sequences.sort_model(first, im.InstallJob())
    made = sequences.sort_model(twin, im.InstallJob(), before=first)
    assert made.changes and not made.changes.any() and "ต่างจากแบบก่อน" not in twin.note


def test_another_product_takes_nothing_over():
    old = a3.build_for_job(im.InstallJob())
    new = _cage()
    sequences.sort_model(new, im.InstallJob())
    names = [p.name for p in new.parts]
    assert revise.carry(old, new) is None and [p.name for p in new.parts] == names and revise.likeness(old, new) < 0.3
    assert revise.carry(a3.AssemblyModel("ว่าง", []), new) is None


def test_whose_drawing_it_is(tmp_path, known):
    kept, model = Library(tmp_path / "models"), _cage()
    first = _cage()
    sequences.sort_model(first, im.InstallJob())
    ask = lambda kind, file, current: owner_of(kept, kind, file, model, current)  # noqa: E731
    # nothing is kept yet: a tray is the flat tray, and nobody knows whose an unknown body is
    assert (ask("tray", "a.stp", "flat_tray").product, ask("tray", "a.stp", "flat_tray").sure) == ("flat_tray", True)
    assert not ask("", "a.stp", "flat_tray").sure
    own = known.put(im.Product("", "คอกผลไม้", "tray", 0, 0, 0))
    assert ask("", "a.stp", own.key).sure  # the product was made first, then its file is read
    # another body has the place already: a second one of the kind is asked about …
    other = a3.build_for_job(im.InstallJob())
    kept.put("flat_tray", other, "เดิม.stp")
    assert not ask("tray", "a.stp", "flat_tray").sure and not ask("tray", "a.stp", "trailer_box").sure
    # … unless it is a new edition of a model that is kept, whatever the file is called now and whatever the job is
    kept.put(own.key, first, "คอก.stp")
    whose = ask("tray", "คอก แก้ไข.stp", "trailer_box")
    assert (whose.product, whose.sure) == (own.key, True) and whose.before is not None


def test_the_model_before_can_be_brought_back(tmp_path):
    kept = Library(tmp_path)
    a, b = _cage(), _cage()
    a.name, b.name = "แบบเก่า", "แบบใหม่"
    kept.put("x", a, "a.stp")
    assert not kept.bring_back("x") and kept.put_aside("x") and not kept.has("x")
    kept.put("x", b, "b.stp")
    assert kept.about("x~1")["file"] == "a.stp"
    assert kept.bring_back("x") and kept.get("x").name == "แบบเก่า" and kept.about("x~1")["file"] == "b.stp"
    assert kept.bring_back("x") and kept.get("x").name == "แบบใหม่"


def test_a_file_that_was_read_before_is_not_read_again(tmp_path):
    store, file = ReadBefore(tmp_path / "store"), tmp_path / "a.stp"
    file.write_bytes(b"ISO-10303-21; one")
    key = store.key(file)
    assert store.get(key) is None
    model = _cage()
    model.parts[0].mesh[0][0][0] = 1234.56789012  # to the last digit
    store.put(key, model, "a.stp")
    (tmp_path / "b.stp").write_bytes(file.read_bytes())
    back = ReadBefore(tmp_path / "store").get(store.key(tmp_path / "b.stp"))  # the same file under another name
    assert [p.name for p in back.parts] == [p.name for p in model.parts] and back.parts[0].mesh[0][0][0] == 1234.56789012
    file.write_bytes(b"ISO-10303-21; two")
    assert store.get(store.key(file)) is None
    (tmp_path / "store" / f"{key}.npz").write_bytes(b"broken")
    assert store.get(key) is None and not store.store.has(key)  # damaged: read from the CAD file again
    import partlist_studio.core.library as lib

    for n in range(lib.KEEP_FILES + 3):
        store.put(f"cad_{n:040x}", model, "x")
    assert len(list((tmp_path / "store").glob("cad_*.npz"))) == lib.KEEP_FILES


# --------------------------------------------------------------------------- in the program
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    window = MainWindow(AppState(data_dir=tmp_path / "data"))
    window.resize(1500, 800)
    window.go("install")
    window.show()
    window.pages["install"].tabs.setCurrentWidget(window.pages["install"].assembly)
    yield window
    window.pages["install"].assembly._close_studio()
    window.close()
    catalogue.Catalogue(tmp_path / "none.json")


def _until(done, seconds: float = 20.0) -> bool:
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if done():
            return True
        time.sleep(0.01)
    return False


def _read(tab, monkeypatch, model, file) -> None:
    """As if this model came out of that CAD file."""
    from partlist_studio.core import cad_import

    file.write_bytes(f"{file.name}{len(model.parts)}{time.time()}".encode())
    monkeypatch.setattr(cad_import, "have_ocp", lambda: True)
    monkeypatch.setattr(cad_import, "read_cad_isolated", lambda path, progress=None, **_k: copy.deepcopy(model))
    tab.import_files([str(file)])
    assert _until(lambda: not tab._cad_busy and tab._model is not None and not tab._putting), tab.note.text()


def test_an_unknown_body_becomes_a_product_of_its_own_and_its_next_edition_finds_it(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    from partlist_studio.ui.products_dialog import NEW, WhoseDialog

    page = window.pages["install"]
    tab = page.assembly
    seen = []

    def answer(dialog):
        seen.append((dialog.radios, dialog.form.product()))
        assert dialog.radios[NEW].isChecked()
        dialog.form.name.setText("กระบะคอกผลไม้ RRS")
        dialog._go()
        return 1

    monkeypatch.setattr(WhoseDialog, "exec", answer)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: pytest.fail("no question is needed here"))
    _read(tab, monkeypatch, _cage(), tmp_path / "คอกผลไม้ v1.stp")
    key = page.job.product
    assert catalogue.is_own(key) and im.PRODUCTS[key].name == "กระบะคอกผลไม้ RRS" and im.PRODUCTS[key].length == 2630
    assert page.inputs["product"].currentData() == key and page.job.body_width == 1900 and tab._standard == key and tab.library.has(key)
    assert "ลำดับร่าง" not in tab.title.text() and tab.title.text().startswith("★")
    # work on it, then the designer sends the next edition: no question, the work is there, the new part is chosen in the table
    part = next(p for p in tab.model.parts if p.id == "p1")
    tab.model.steps[0].title = "งานแรกของเรา"
    part.part_no = "RRS-9"
    new = _cage()
    new.parts.append(a3.Part3D("p40", "ค้ำมุมคอก", "ชุดประกอบ", "mesh", mesh=_mesh(40, 40, 200, 100, 5, 100), step=1))
    _read(tab, monkeypatch, new, tmp_path / "ชื่อไฟล์อื่น.stp")
    assert len(seen) == 1 and page.job.product == key and tab._standard == key
    assert tab.model.steps[0].title == "งานแรกของเรา" and next(p for p in tab.model.parts if p.id == "p1").part_no == "RRS-9"
    assert "ค้ำมุมคอก" in tab.note.text() and [p.name for p in tab.selected_parts()] == ["ค้ำมุมคอก"]
    # and the edition before can be had back
    tab.keep_changes()
    back = next(f for words, f in tab.standard_actions() if words.startswith("↩"))
    back()
    assert _until(lambda: tab._model is not None and tab._standard == key)
    assert not any(p.name == "ค้ำมุมคอก" for p in tab.model.parts)


def test_a_file_that_is_only_looked_at_changes_nothing(window, monkeypatch, tmp_path):
    from partlist_studio.ui.products_dialog import LOOK, WhoseDialog

    page = window.pages["install"]
    tab = page.assembly

    def answer(dialog):
        dialog.radios[LOOK].setChecked(True)
        dialog._go()
        return 1

    monkeypatch.setattr(WhoseDialog, "exec", answer)
    _read(tab, monkeypatch, _cage(), tmp_path / "a.stp")
    assert page.job.product == "flat_tray" and tab._standard == "" and not tab.library.has("flat_tray") and "คอกผลไม้" in tab.title.text()
    # it can still be made a product later, from the menu
    assert any("สินค้าใหม่" in words for words, _f in tab.standard_actions())
    key = tab.save_as_new(catalogue.draft(tab.model, "คอก.stp"))
    assert page.job.product == key and tab._standard == key and _until(lambda: tab.library.has(key) and not tab._putting)
    assert tab.model.name == "คอกผลไม้"


def test_a_product_is_made_by_hand_and_taken_away(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from partlist_studio.ui.products_dialog import ProductDialog

    page = window.pages["install"]

    def make(dialog):
        dialog.save()
        assert "ชื่อ" in dialog.say.text()  # not without a name
        dialog.form.name.setText(im.PRODUCTS["flat_tray"].name)
        dialog.save()
        assert "แล้ว" in dialog.say.text()  # nor with the name of another
        dialog.form.name.setText("ตู้เย็น 1.9 × 2.4 ม.")
        dialog.form.kind.setCurrentIndex(dialog.form.kind.findData("box"))
        dialog.form.numbers["length"].setValue(2400)
        dialog.form.numbers["width"].setValue(1900)
        dialog.form.numbers["height"].setValue(1800)
        dialog.save()
        return dialog.result()

    monkeypatch.setattr(ProductDialog, "exec", make)
    assert page.edit_product(new=True)
    key = page.job.product
    assert catalogue.is_own(key) and page.job.body_length == 2400 and page.job.rigid_subframe and page.assembly.model is not None
    monkeypatch.setattr(ProductDialog, "exec", lambda dialog: (dialog.remove(), dialog.result())[1])
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    assert page.edit_product() and key not in im.PRODUCTS and page.job.product == "flat_tray"
    assert page.inputs["product"].findData(key) < 0


def test_the_form_for_another_vehicle(window):
    from PySide6.QtWidgets import QLabel

    page = window.pages["install"]
    title = next(x for x in page.findChildren(QLabel) if x.objectName() == "PageTitle")
    assert title.text() == "Assembly & Installation Manual"  # no make of vehicle in the head of the page: the job says which it is
    box = page.inputs["cab"]
    assert page.inputs["vehicle"].isHidden()
    box.setCurrentIndex(box.findData(im.OTHER))
    page.inputs["vehicle"].setText("Isuzu NLR")
    assert not page.inputs["vehicle"].isHidden() and "Isuzu NLR" in page.verdict.text() and "คู่มือผู้ผลิต" in page.status["bemm"].text()
    assert page.stable.rowCount() == len(im.procedure(page.job)) and page.assembly.model is not None
    box.setCurrentIndex(0)
    assert page.inputs["vehicle"].isHidden() and "BEMM" in page.status["bemm"].text()


def test_files_dropped_on_the_window_go_where_they_belong(window, monkeypatch, tmp_path):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QMessageBox

    page, said, got = window.pages["install"], [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: said.append(a[2]))
    monkeypatch.setattr(page.assembly, "import_files", got.append)
    window.state.message.connect(said.append)

    def drop(name: str) -> None:
        (tmp_path / name).write_bytes(b"x")
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(tmp_path / name))])
        window.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        for _ in range(20):
            window.pages["install"].repaint()
            _until(lambda: True)

    window.go("dashboard")
    drop("กระบะใหม่.STEP")
    assert _until(lambda: got) and got[0][0].endswith("กระบะใหม่.STEP") and page.tabs.currentWidget() is page.assembly and page.isVisible()
    drop("จดหมาย.docx")
    assert any("จดหมาย.docx" in s for s in said) and len(got) == 1


def test_a_file_that_cannot_be_opened_is_answered(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    said, tab = [], window.pages["install"].assembly
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: said.append(a[2]))
    model = tab.model
    for name, data, word in (("กระบะ.sldasm", b"x", "SolidWorks"), ("ว่าง.stp", b"", "0 ไบต์"), ("เสีย.zip", b"PK", "เปิดไม่ได้"), ("เสีย.stl", b"solid", "ไม่พบชิ้นส่วน"), ("เสีย.glb", b"glTF", "GLB"), ("เสีย.obj", b"v 1 a", "อ่านไฟล์ไม่ได้")):
        (tmp_path / name).write_bytes(data)
        before = len(said)
        tab.import_files([str(tmp_path / name)])
        assert _until(lambda: len(said) > before) and word in said[-1], (name, said)
        assert tab.model is model and not tab._cad_busy


# --------------------------------------------------------------------------- when something goes wrong all the same
def test_an_error_nobody_expected_is_written_down_and_said(app, tmp_path):
    import threading

    from PySide6.QtWidgets import QPushButton

    from partlist_studio.ui.trouble import Trouble

    before = sys.excepthook, threading.excepthook
    trouble = Trouble(tmp_path / "logs").install()
    try:
        button = QPushButton()
        button.clicked.connect(lambda: 1 / 0)
        button.click()
        assert _until(lambda: trouble.window is not None) and "งานที่เปิดอยู่ยังอยู่ครบ" in trouble.window.text()
        text = (tmp_path / "logs" / "errors.log").read_text(encoding="utf-8")
        assert "ZeroDivisionError" in text and "RRS Part List Studio" in text
        button.click()  # the same again: written down, no second window
        assert trouble.count == 2 and (tmp_path / "logs" / "errors.log").read_text(encoding="utf-8").count("==== ") == 2
        trouble.window.close()
        assert _until(lambda: trouble.window is None)
        thread = threading.Thread(target=lambda: [][1])
        thread.start()
        thread.join()
        assert "IndexError" in (tmp_path / "logs" / "errors.log").read_text(encoding="utf-8") and _until(lambda: trouble.window is not None)
        trouble.window.close()
    finally:
        trouble.remove()
    assert (sys.excepthook, threading.excepthook) == before


def test_garbage_is_collected_on_the_thread_of_the_windows_only(app):
    """While a worker runs nothing is collected; it is the UI thread that starts it again - never the worker, which would free
    windows that belong to the other thread."""
    import gc
    import threading

    from partlist_studio.ui.widgets import run_async

    assert _until(gc.isenabled, 5)
    seen, over, who = [], [], []

    def heard(phase, _info):
        if phase == "start":
            who.append(threading.current_thread())

    gc.callbacks.append(heard)
    try:
        for quiet in (False, True):
            over.clear()
            run_async(lambda: (seen.append(gc.isenabled()), [[n] for n in range(200_000)])[0], over.append, over.append, quiet=quiet)
            assert _until(lambda: over, 10) and seen[-1] is False
            assert _until(gc.isenabled, 5)
    finally:
        gc.callbacks.remove(heard)
    assert set(who) <= {threading.main_thread()}
