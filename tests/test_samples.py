"""โมเดลละเอียดสมจริงของกระบะพื้นเรียบและหางลาก: the shapes (sheetmetal), the sample models (samples) and what every
imported model gets (sequences)."""

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from partlist_studio.core import assembly3d as a3  # noqa: E402
from partlist_studio.core import holes, samples, sequences, surface  # noqa: E402
from partlist_studio.core import install_manual as im  # noqa: E402
from partlist_studio.core import sheetmetal as sm  # noqa: E402
from partlist_studio.core.cad_import import _closed  # noqa: E402


def _job(product="flat_tray", **kw) -> im.InstallJob:
    job = im.InstallJob(product=product)
    job.apply_product()
    for k, v in kw.items():
        setattr(job, k, v)
    return job


def _mesh(n, name, tri, group="", step=1, color="#8A94A6") -> a3.Part3D:
    return a3.Part3D(f"m{n}", name, group, "mesh", mesh=np.asarray(tri, dtype=float).tolist(), color=color, step=step)


def _box(n, name, pos, size, group="", step=1, color="#8A94A6") -> a3.Part3D:
    faces = [[p[i] for i in (0, k, k + 1)] for p, _e in a3.box_faces(*size) for k in (1, 2)]
    return _mesh(n, name, np.asarray(faces, dtype=float) + np.asarray(pos, dtype=float), group, step, color)


# --------------------------------------------------------------------------- formed steel
@pytest.mark.parametrize("name, tri, steel", [
    ("channel", sm.channel(100, 50, 5, 2000), (100 + 2 * 45) * 5 * 2000),
    ("tube", sm.tube(50, 100, 3, 1500), (2 * 50 + 2 * 94) * 3 * 1500),
    ("angle", sm.angle(40, 40, 4, 300), (40 + 36) * 4 * 300),
    ("sheet", sm.sheet(800, 1200, 2, [sm.circle(100, 100, 13)]), (800 * 1200 - np.pi * 6.5**2) * 2),
    ("rod", sm.rod(20, 500), np.pi * 100 * 500),
    ("plate", sm.plate(sm.rounded(120, 80, 10), 6), (120 * 80 - (4 - np.pi) * 100) * 6),
])
def test_formed_steel_is_closed_and_as_heavy_as_it_should_be(name, tri, steel):
    closed, volume = _closed(np.asarray(tri, dtype=float))
    assert closed and volume == pytest.approx(steel, rel=0.06), name  # the bends take a little


def test_the_holes_of_a_formed_part_are_holes_for_the_program():
    tri = sm.channel(100, 50, 5, 900, {1: [sm.circle(45, 200, 13), sm.slot(45, 600, 15, 30)]})
    found = sorted(holes.holes_of(_mesh(1, "คาน", tri)), key=lambda h: h.width)
    assert _closed(tri)[0] and [round(h.width) for h in found] == [13, 15]
    # a hole that has no room is left out, whatever is typed: a rail of 68 mm behind the wheel arch
    short = sm.channel(100, 50, 5, 68, {1: [sm.circle(45, 100, 13)]})
    assert _closed(short)[0] and holes.holes_of(_mesh(1, "คาน", short)) == []


# --------------------------------------------------------------------------- the sample models
@pytest.mark.parametrize("product", ["flat_tray", "box_body", "trailer_box"])
@pytest.mark.parametrize("length, width, height", [(600, 800, 500), (1850, 1880, 1900), (7000, 3000, 4000)])
def test_a_sample_for_every_size(product, length, width, height):
    model = a3.build_for_job(_job(product, body_length=length, body_width=width, body_height=height))
    assert model.problems() == [] and all(p.shape == "mesh" and np.isfinite(np.asarray(p.mesh, dtype=float)).all() for p in model.parts)
    assert [n for n, s in enumerate(model.steps, 1) if s.no_parts] == [n for n in range(1, len(model.steps) + 1) if not model.parts_of_step(n)]


def test_a_size_that_is_missing_is_said():
    assert a3.build_for_job(_job("trailer_box", body_width=0)) is None and "กว้าง 0" in a3.why_no_model(_job("trailer_box", body_width=0))
    assert a3.why_no_model(_job()) == "" and "ดั้มพ์" in a3.why_no_model(_job("dump_body"))


def test_what_the_parts_of_the_samples_are_made_of():
    tray, trailer = a3.build_for_job(_job()), a3.build_for_job(_job("trailer_box"))
    look = {p.name: p.look for p in (*tray.parts, *trailer.parts)}
    assert look["คานตามยาว ซ้าย"] == look["คานข้างแชสซี ซ้าย"] == "ดำ" and look["ฝาข้าง ซ้าย"] == look["แผ่นผิวประตู"] == "ขาว"
    assert next(v for k, v in look.items() if k.startswith("ก้านล็อกประตู")) == "ชุบซิงค์"
    assert next(v for k, v in look.items() if k.startswith("ล้อ – ยาง")) == "ยาง"
    assert set(look.values()) - {""} <= set(surface.MATERIALS)
    side = next(p for p in tray.parts if p.name == "ฝาข้าง ซ้าย")
    white, red = surface.material(side, side.group, ""), surface.material(side, side.group, "#A81C22")
    assert white != red and surface.material(tray.parts[0], tray.parts[0].group, "#A81C22") == surface.material(tray.parts[0], tray.parts[0].group, "")


def test_the_paint_of_the_body_is_saved(tmp_path):
    model = a3.build_for_job(_job())
    assert model.paint == ""
    model.paint = "#A81C22"
    model.save(tmp_path / "t.rrs3d")
    again = a3.AssemblyModel.load(tmp_path / "t.rrs3d")
    assert again.paint == "#A81C22" and [p.look for p in again.parts] == [p.look for p in model.parts]


# --------------------------------------------------------------------------- imported models
def _trailer(box: bool = True) -> a3.AssemblyModel:
    """A trailer as the drawing has it: the names only count the bodies, and its front is at −Y."""
    parts, n = [], 0

    def add(name, size, at, group=""):
        nonlocal n
        n += 1
        parts.append(_box(n, name, np.array(at) - np.array(size) / 2, size, group))

    for x in (-600, 600):
        add("4x5500 p2", (27, 1539, 120), (x, -2000, 500))
        add("4x5500 p2_Mirror", (27, 2116, 120), (x, 1700, 500))
        add("บน p3", (50, 5679, 100), (x * 1.4, 0, 650))
        add("ล่าง p2", (50, 648, 50), (x / 2, -3300, 520))
        add("ล้อ", (200, 650, 650), (x * 1.7, 700, 325))
    for y in (-2500, -1500, -500, 500, 1500, 2500):
        add("บน p4", (1754, 50, 50), (0, y, 650))
    add("ล่าง p3", (1722, 50, 100), (0, -2750, 560))
    add("ล่าง p4", (50, 2205, 100), (0, -3900, 560))
    add("ไฟหลังสีแดง", (90, 30, 90), (500, 2860, 640))
    add("พื้นตีนไก่", (1682, 1200, 6), (0, 0, 710))
    if box:
        for x in (-875, 875):
            for y in (-2800, 2800):
                add("ตู้ p1", (50, 100, 2254), (x, y, 1840))
            add("ตู้ p2", (50, 5700, 100), (x, 0, 3000))
            add("ประตูตู้ 1", (1, 1300, 2200), (x * 1.03, -1400, 1840), "ประตูตู้ 1")
            add("เสากลาง", (34, 34, 2254), (x * 1.06, -900, 1840))
    return a3.AssemblyModel("รวมหางลาก", parts, [a3.Step("ทั้งหมด")], source="file")


def test_an_imported_trailer_is_sorted_named_and_turned():
    model = _trailer()
    assert sequences.kind_of(model) == sequences.TRAILER
    out = sequences.sort_model(model, _job("trailer_box"))
    assert out.kind == "trailer" and out.unsorted == 0 and len(model.steps) == 19 and "19" in out.title
    names = {a3.file_name(p): p.name for p in model.parts if p.step > 0 and not p.fix}
    assert names["บน p4"].startswith("คานขวางรับพื้น") and names["ตู้ p1"].startswith("เสามุมตู้") and names["เสากลาง"].startswith("ก้านล็อกประตู")
    # the front is at −X now, as with every model of the program
    bar = next(p for p in model.parts if p.name.startswith("ท่อกลางคันลาก"))
    assert bar.centre()[0] == pytest.approx(-3900, abs=1) and abs(bar.centre()[1]) < 1
    # the wheels were lumps: a tyre on a steel rim of the same size
    tyres = [p for p in model.parts if p.name.startswith("ล้อ – ยาง")]
    assert len(tyres) == 2 == sum(p.name.startswith("ล้อ – กระทะเหล็ก") for p in model.parts)
    lo, hi = tyres[0].bounds()
    assert hi[2] - lo[2] == pytest.approx(650, abs=8) and hi[1] - lo[1] == pytest.approx(200, abs=8) and tyres[0].look == "ยาง"
    assert next(p for p in model.parts if p.name.startswith("แผ่นพื้นตีนไก่")).look == "แผ่นตีนไก่"
    # the leaves are hung in step 14, not before
    assert [n for n, s in enumerate(model.steps, 1) if s.brings == "ประตูข้าง"] == [14]


def test_a_flat_trailer_has_no_steps_for_a_box():
    model = _trailer(box=False)
    sequences.sort_model(model, _job("trailer_box"))
    assert len(model.steps) == 11 and not any("ตู้" in s.title for s in model.steps) and model.problems() == []


def test_which_way_the_parts_go_in():
    """A floor on two beams with a door leaf at each side, and a screw in the floor."""
    parts = [_box(1, "คาน ซ้าย", (0, -500, 0), (2000, 60, 100)), _box(2, "คาน ขวา", (0, 440, 0), (2000, 60, 100)),
             _box(3, "แผ่นพื้น", (0, -500, 100), (2000, 1000, 4), step=2),
             _box(4, "แผ่นข้าง ซ้าย", (0, -506, 104), (2000, 3, 800), step=3), _box(5, "แผ่นข้าง ขวา", (0, 503, 104), (2000, 3, 800), step=3),
             _mesh(6, "Screw M6", samples.placed(samples.bolt(6, 20), (300, 0, 104)), step=4)]
    model = a3.AssemblyModel("t", parts, [a3.Step(str(n)) for n in range(4)], source="file")
    sequences.fit_ways(model)
    way = {p.name: tuple(np.sign(np.round(p.explode)).astype(int)) for p in parts}
    assert way["แผ่นพื้น"] == (0, 0, 1) and way["แผ่นข้าง ซ้าย"] == (0, -1, 0) and way["แผ่นข้าง ขวา"] == (0, 1, 0)
    assert way["Screw M6"][:2] == (0, 0) and parts[-1].turn == a3.LAST_TURN


def test_a_file_nobody_knows_gets_materials_and_clean_faces(tmp_path):
    """Any OBJ: closed bodies turned outwards, materials by their names, the colour of the drawing where nothing is known."""
    inside_out = np.asarray(_box(1, "", (0, 0, 0), (100, 50, 20)).mesh)[:, ::-1]
    parts = [_mesh(1, "ชิ้นงาน", inside_out, color="#9A9A9A"), _box(2, "บานพับ", (0, 0, 40), (50, 50, 3)), _box(3, "ยางรองกันกระแทก", (0, 0, 60), (50, 50, 30)),
             _box(4, "ไฟหรี่ สีแดง", (0, 0, 100), (50, 50, 30), color="#D01010"), _box(5, "กรวย", (0, 0, 150), (50, 50, 30), color="#20A040")]
    model = a3.AssemblyModel("x", parts, [], source="file")
    out = sequences.sort_model(model)
    assert out.kind == "" and out.title == "" and len(model.steps) >= 1
    assert [p.look for p in parts] == ["เหล็ก", "ชุบซิงค์", "ยาง", "เลนส์แดง", ""]
    assert all(p.cull and _closed(np.asarray(p.mesh))[1] > 0 for p in parts)
