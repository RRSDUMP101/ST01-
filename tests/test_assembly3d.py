"""คู่มือประกอบ 3 มิติ: the model from the job, imported meshes, the order of drawing, the view and the tab."""

import os
import struct

import pytest

from partlist_studio.core import assembly3d as a3
from partlist_studio.core import install_manual as im


def _job(**kw) -> im.InstallJob:
    job = im.InstallJob(product=kw.pop("product", "flat_tray"))
    job.apply_product()
    for k, v in kw.items():
        setattr(job, k, v)
    return job


def test_tray_model_follows_the_job():
    model = a3.build_for_job(_job())
    assert "1.96 × 2.60" in model.name and model.source == "auto" and model.problems() == []
    # the factory's 13 steps: on the jig, onto the vehicle, on the vehicle
    assert len(model.steps) == 13
    assert [s.phase for s in model.steps] == ["งานบนจิ๊ก"] * 4 + ["ยกขึ้นรถ"] * 2 + ["งานบนรถ"] * 7
    assert [s.title for s in model.steps][:6] == [
        "วางและเชื่อมโครงตัวล่าง", "เชื่อมโครงตัวบนเข้ากับโครงตัวล่าง", "ปูและเชื่อมแผ่นพื้น", "ติดชิ้นเชื่อมย่อยใต้โครง",
        "ตรวจแท่นยึดบนแชสซี แล้วยกโครงวาง", "ขันสลักยึดกับแท่นยึด"]
    assert model.steps[12].title == "ตรวจขั้นสุดท้าย" and model.steps[12].no_parts
    assert [len(model.parts_of_step(n)) for n in range(1, 14)] == [8, 4, 2, 29, 6, 24, 9, 7, 3, 6, 2, 13, 0]
    assert [n for n, s in enumerate(model.steps, 1) if s.no_parts] == [13]  # work only: no part to show
    assert model.steps[5].torque == "M14 เกรด 10.9: 150–200 Nm" and "ขั้นต่ำ M12 เกรด 10.9" in model.steps[5].check
    assert model.steps[1].check == "ผิวบนอยู่ระนาบเดียวกัน กว้าง 1,960 มม." and "28 มม." in model.steps[4].check
    groups = model.groups()
    assert groups[0] == a3.REF_GROUP and {"ซับเฟรม", "สลักยึด", "คานขวาง", "พื้น", "โครงกันหัว", "ฝาข้าง", "ฝาท้าย"} <= set(groups)
    rails = [p for p in model.parts if p.group == "ซับเฟรม"]
    assert len(rails) == 2 and rails[0].dims[0] == 2600 and rails[0].size == "C100×50×5 L=2600" and rails[0].step == 1
    cross = [p for p in model.parts if p.name == "คานขวาง"]
    xs = sorted(p.pos[0] for p in cross)
    assert len(cross) == 6 and max(b - a for a, b in zip(xs, xs[1:])) <= 600  # BEMM 5.6.3: 600 mm at most
    assert [(b.no, b.name, b.qty) for b in model.bom(6)] == [(1, "แหวนรอง Ø50×5", 12), (2, "สลัก M14 เกรด 10.9 + น็อตล็อก", 12)]
    assert model.bom_no(next(p for p in model.parts if p.name.startswith("สลัก"))) == 2
    lo, hi = model.bounds([p for p in model.parts if p.step > 0 and p.id.startswith("p")])
    assert (hi[0] - lo[0], hi[1] - lo[1]) == pytest.approx((2600, 1960), abs=0.02)  # the body is as long and as wide as the job says …
    lo, hi = model.bounds([p for p in model.parts if p.step > 0])
    assert hi[1] - lo[1] < 1960 + 2 * 70  # … its hinges, hooks and latches stand out a little
    # every part has its real shape, closed and turned outwards: no boxes
    assert all(p.shape == "mesh" and len(p.mesh) >= 12 for p in model.parts)
    shorter = a3.build_for_job(_job(cab="double", body_length=1850, bolt_size="M12"))
    assert "Double Cab" in shorter.name and shorter.steps[5].torque == "M12 เกรด 10.9: 95–125 Nm"
    assert len([p for p in shorter.parts if p.name == "คานขวาง"]) == 4
    box = a3.build_for_job(_job(product="box_body"))
    assert any(p.name == "หลังคา" for p in box.parts) and "captive" in box.steps[2].warning and box.problems() == []
    assert all(p.shape == "mesh" for p in box.parts) and any(p.name.startswith("ก้านล็อกประตู") for p in box.parts)


def test_the_sample_trailer_follows_the_job():
    job = _job(product="trailer_box")
    model = a3.build_for_job(job)
    assert "1.80 × 5.70 × 2.35" in model.name and model.source == "auto" and model.problems() == []
    assert len(model.steps) == 19 and model.steps[13].brings == "ประตูข้าง" and model.steps[10].without == "ประตูข้าง"
    names = [p.name for p in model.parts]
    assert names.count("แผ่นผิวประตู") == 8 and sum(n.startswith("ล้อ – ยาง") for n in names) == 4 and sum(n.startswith("ก้านล็อกประตู") for n in names) == 16
    assert {p.note.split(" · ")[0] for p in model.parts if p.name == "แผ่นผิวประตู"} == {f"ประตูข้าง{s} บานที่ {n}" for s in ("ซ้าย", "ขวา") for n in range(1, 5)}
    lo, hi = model.bounds([p for p in model.parts if p.step > 0])
    assert lo[2] == pytest.approx(0, abs=1.5) and hi[2] == pytest.approx(705 + 2350 + 25, abs=8)  # it stands on the ground
    walls = model.bounds([p for p in model.parts if p.group in ("พื้นตู้", "โครงตู้")])
    assert walls[1][0] - walls[0][0] == pytest.approx(5700, abs=10) and walls[1][1] - walls[0][1] == pytest.approx(1800, abs=12)
    # the doors open outwards, the drawbar lies in front
    assert all(p.explode[1] * p.centre()[1] > 0 for p in model.parts if p.name == "แผ่นผิวประตู")
    assert max(p.bounds()[1][0] for p in model.parts if p.name.startswith("หัวลาก")) < 0
    job.body_length, job.body_height = 4200, 2000
    small = a3.build_for_job(job)
    assert "4.20" in small.name and small.bounds([p for p in small.parts if p.group == "โครงตู้"])[1][0] == pytest.approx(4200, abs=6)


def test_the_13_steps_on_an_imported_model():
    """Groups named like the levels of the customer's IGES go to the factory's steps; the rest waits in step 4."""
    def part(n, group, x, y, z):
        return a3.Part3D(f"m{n}", f"{group} {n:02d}", group, "mesh", mesh=[[[x, y, z], [x + 50, y, z], [x, y + 50, z]]])

    names = ["กล่องหลัง", "โครงตัวล่าง", "โครงตัวบน", "พิ้น", "Layer0000", "โรบาหลัง", "ฝาข้าง", "ตะแกรงมีลาย", "Layer0001",
             "บังโครน ใหม่", "ขาบ้ายะเบียน", "ฝาทังนำ้ม้น", "ไฟท้าย", "กรอบพื้น", "บานพับหลัง", "สลักยึดแท่น M12"]
    spots = {"โรบาหลัง": (1200, 0, 300), "ไฟท้าย": (1300, -800, -100), "กล่องหลัง": (1250, 0, -150)}
    parts = [part(n, g, *spots.get(g, (-1000 + 100 * n, (-1) ** n * 600, 10 * n))) for n, g in enumerate(names, 1)]
    parts.insert(2, part(40, "ฝาข้าง", 0, -950, 200))  # the right side gate
    model = a3.AssemblyModel("tray", parts, source="file")
    assert a3.tray_sequence_fits(model) == 11 and a3.tray_sequence_fits(a3.AssemblyModel("x", [part(1, "Layer0000", 0, 0, 0)])) == 0
    where = a3.apply_tray_sequence(model)
    assert where == {"กล่องหลัง": 12, "โครงตัวล่าง": 1, "โครงตัวบน": 2, "พิ้น": 3, "Layer0000": 4, "โรบาหลัง": 9, "ฝาข้าง": 8,
                     "ตะแกรงมีลาย": 7, "Layer0001": 4, "บังโครน ใหม่": 10, "ขาบ้ายะเบียน": 4, "ฝาทังนำ้ม้น": 11, "ไฟท้าย": 12,
                     "กรอบพื้น": 2, "บานพับหลัง": 4, "สลักยึดแท่น M12": 6}
    assert len(model.steps) == 13 and model.problems() == []
    assert [n for n, s in enumerate(model.steps, 1) if s.no_parts] == [5, 13]
    assert model.steps[5].torque == "M12 เกรด 10.9: 95–125 Nm"  # no job: the minimum of Ford's manual
    by_group = {p.group: p for p in model.parts}
    assert by_group["โครงตัวล่าง"].explode == [0.0, 0.0, 0.0] and by_group["พิ้น"].explode == [0.0, 0.0, 650.0]
    assert by_group["โรบาหลัง"].explode == [600.0, 0.0, 0.0] and by_group["ไฟท้าย"].explode == [600.0, 0.0, 0.0]
    assert model.part("m40").explode == [0.0, -550.0, 0.0]  # a side gate goes out to its own side
    mirrored = a3.AssemblyModel("m", [part(1, "โรบาหลัง", -1200, 0, 0), part(2, "โครงตัวล่าง", 0, 0, 0),
                                      part(3, "โครงตัวล่าง", 1300, 0, 0)])
    a3.apply_tray_sequence(mirrored)
    assert mirrored.parts[0].explode == [-600.0, 0.0, 0.0]  # a model drawn with its rear towards −X
    job = _job(bolt_size="M12", cab_gap=35, lamp_low=620)
    a3.apply_tray_sequence(model, job, explode=False)
    assert "งานนี้ 35 มม." in model.steps[4].check and "งานนี้ 620 มม." in model.steps[11].check
    assert by_group["พิ้น"].explode == [0.0, 0.0, 650.0]  # left as they were


def _solid(n, name, group, x, y, z, lx=50.0, ly=50.0, lz=50.0):
    """A part as it comes from a CAD file: a mesh that fills the box from (x, y, z)."""
    faces = [[[x, y, z], [x + lx, y, z], [x, y + ly, z]], [[x + lx, y + ly, z + lz], [x, y + ly, z + lz], [x + lx, y, z + lz]]]
    return a3.Part3D(f"s{n}", name, group, "mesh", mesh=faces)


def _step_tray() -> tuple[a3.AssemblyModel, a3.AssemblyModel]:
    """A tray as ZW3D writes it to STEP (names, a group per part or sub-assembly, the front at −X) and the same
    tray from IGES (no names, the designer's levels)."""
    rows = [  # name, group, box, level in the IGES
        ("ตะขอผ้าไบ 01", "ตะขอผ้าไบ", (0, -900, -60), "Layer0000"),
        ("เต่าที่1", "เต่าที่", (-600, -630, -180), "โครงตัวล่าง"),
        ("เต่าที่1_Mirror_1", "เต่าที่1_Mirror", (-600, 580, -180), "โครงตัวล่าง"),
        ("Part015", "Part", (300, -580, -180), "โครงตัวล่าง"),
        ("Part015_Mirror_1", "Part015_Mirror", (300, 530, -180), "โครงตัวล่าง"),
        ("โครงล่าง หน้า", "โครงล่าง หน้า", (-1300, 0, -100), "โครงตัวบน"),  # the name says lower, the level upper
        ("โครงล่าง หลัง", "โครงล่าง หลัง", (1200, 0, -200), ""),
        ("พื้น ซ้าย 01", "พื้น ซ้าย", (-100, -25, 0), "พิ้น"),
        ("รางข้างแบบพับ 01", "รางข้างแบบพับ", (0, -960, 250, 1200, 20, 300), "ฝาข้าง"),
        ("รางข้างแบบพับ_Mirror 01", "รางข้างแบบพับ_Mirror", (0, 940, 250, 1200, 20, 300), "ฝาข้าง"),
        ("Hex head screw ISO8676-M12x1.25x65-5.6", "Part004", (100, -990, 270, 18, 30, 20), "Layer0000"),
        ("Washer ISO 7090-12-200HV", "Part004", (100, -995, 270, 24, 3, 24), ""),
        ("Hexagon regular nut ISO8673-M12x1.25-0_4", "Hexagon regular nut ISO8673-M12x1.25-0", (1270, -940, 560, 18, 20, 11),
         "ฝาข้าง"),
        ("JNSPN5", "JNSPN", (1270, 910, 560, 23, 54, 3), "ฝาข้าง"),
        ("Hex head screw ISO8676-M8x1x16-5.6", "duratray ตะแกรงห้นา1", (-1370, 90, 355, 21, 15, 13), ""),
        ("Hex head screw ISO8676-M12x1.25x100-5.6", "เขาบน_Mirror", (-1370, 630, 860, 108, 21, 18), "Layer0001"),
        ("ตะแกรง 01", "duratray ตะแกรงห้นา1", (-1390, -25, 400), "ตะแกรงมีลาย"),
        ("ราวท่อด้านข้างตัวหน้า1_Mirror 01", "ราวท่อด้านข้างตัวหน้า1_Mirror", (-500, 900, -300), "Layer0000"),
        ("โรบาหลัง 01", "โรบาหลัง", (1130, -25, 0), "โรบาหลัง"),
        ("ขายึดบังโครน_Mirror", "บังโครน ใหม่_Mirror_1", (700, 800, -200), "Layer0000"),
        ("ฝาทังนำ้ม้น 2", "ฝาทังนำ้ม้น", (-700, -980, -150), "Layer0000"),
        ("N1WJ-19H391-A-1-RVC KIT ASSEMBLY (1) 01", "N1WJ-19H391-A-1-RVC KIT ASSEMBLY (1)", (1030, -30, -370), "กล่องหลัง"),
        ("W711213-S/2-NUT&WSHR M8 HX FL 10 01", "DI-P703-W711213-FBUGJ7_RH-002/2-NUT&WSHR M8 HX FL 10 (View)", (1210, -890, -230),
         "Layer0000"),
        ("Part009_Mirror", "Part009_Mirror", (500, 300, -400), "Layer0000"),
        ("Hexagon nut ISO4032-M10", "Part030", (500, 0, -700, 16, 16, 8), ""),  # a nut by itself, far from anything
        ("ท้าย2", "ท้าย", (-1280, -900, -110), ""),
    ]
    step = a3.AssemblyModel("step", [_solid(n, name, group, *box) for n, (name, group, box, _l) in enumerate(rows)], source="file")
    iges = a3.AssemblyModel("iges", [_solid(n, f"{level} {n:02d}", level, *box) for n, (_n, _g, box, level) in enumerate(rows)
                                     if level], source="file")
    return step, iges


def test_levels_of_the_same_assembly_from_another_file():
    step, iges = _step_tray()
    iges.parts[0].mesh = [[[x + 0.4, y, z] for x, y, z in f] for f in iges.parts[0].mesh]  # the files differ by a hair
    floor = next(p for p in iges.parts if p.group == "พิ้น")  # … and the IGES has this solid sewn in two pieces
    lo, hi = floor.bounds()
    half = (lo[0] + hi[0]) / 2
    iges.parts.append(_solid(90, "พิ้น 90", "พิ้น", half, lo[1], lo[2], hi[0] - half, 50, 50))
    floor.mesh = _solid(0, "", "", lo[0], lo[1], lo[2], half - lo[0], 50, 50).mesh
    stray = _solid(91, "x", "ฝาข้าง", 300, -580, -180)  # two levels at the place of one part: no answer
    iges.parts.append(stray)
    levels = a3.adopt_groups(step, iges)
    by_name = {p.name: levels.get(p.id) for p in step.parts}
    assert by_name["ตะขอผ้าไบ 01"] == "Layer0000" and by_name["เต่าที่1"] == "โครงตัวล่าง" and by_name["พื้น ซ้าย 01"] == "พิ้น"
    assert by_name["Part015"] is None and by_name["โครงล่าง หลัง"] is None and by_name["Part015_Mirror_1"] == "โครงตัวล่าง"
    assert a3.adopt_groups(step, a3.AssemblyModel("far", [_solid(1, "a", "ฝาข้าง", 9000, 0, 0)])) == {}


def test_parts_of_a_real_tray_go_to_their_steps_by_name_level_and_what_they_fasten():
    step, iges = _step_tray()
    levels = a3.adopt_groups(step, iges)
    found = a3.tray_steps(step, levels)
    got = {p.name: found[p.id] for p in step.parts}
    assert got["ตะขอผ้าไบ 01"] == (4, "ตะขอผ้าใบ", "ชื่อ") and got["เต่าที่1"] == (4, "รองขาเต้า", "ชื่อ")  # a name beats the level
    assert got["Part015"] == (1, "โครงตัวล่าง", "เลเยอร์") and got["โครงล่าง หน้า"] == (2, "โครงตัวบน", "เลเยอร์")
    assert got["โครงล่าง หลัง"] == (1, "โครงตัวล่าง", "กลุ่ม")  # no level: its own group, called as the level of that step
    assert got["พื้น ซ้าย 01"] == (3, "พื้น", "เลเยอร์") and got["โรบาหลัง 01"] == (9, "โรบาหลัง", "เลเยอร์")
    assert got["รางข้างแบบพับ 01"] == got["JNSPN5"] == (8, "รางพับฝาข้าง", "ชื่อ")
    # bolts: M12 at the height of the gates are gate bolts – the size does not make them chassis bolts
    assert got["Hex head screw ISO8676-M12x1.25x65-5.6"] == (8, "สลักฝาข้าง / รางพับ", "ชิ้นข้างเคียง")
    assert got["Washer ISO 7090-12-200HV"] == (8, "สลักฝาข้าง / รางพับ", "ชิ้นข้างเคียง")
    assert got["Hexagon regular nut ISO8673-M12x1.25-0_4"] == (8, "สลักฝาข้าง / รางพับ", "เลเยอร์")
    assert got["Hex head screw ISO8676-M8x1x16-5.6"] == (7, "สลักตะแกรงกันหัว", "กลุ่ม")
    assert got["Hex head screw ISO8676-M12x1.25x100-5.6"] == (7, "สลักตะแกรงกันหัว", "กลุ่ม")  # in the headboard's horn
    assert got["Hexagon nut ISO4032-M10"] == (4, a3.UNSORTED_GROUP, "ไม่ทราบ")  # nothing near: not guessed
    assert got["ราวท่อด้านข้างตัวหน้า1_Mirror 01"] == (4, "ราวท่อข้าง", "ชื่อ")
    assert got["ขายึดบังโครน_Mirror"] == (10, "บังโคลน", "ชื่อ") and got["ฝาทังนำ้ม้น 2"] == (11, "คอเติมน้ำมัน", "ชื่อ")
    assert got["N1WJ-19H391-A-1-RVC KIT ASSEMBLY (1) 01"] == (12, "ชุดกล้องถอย", "ชื่อ")  # on the level 'กล่องหลัง'
    assert got["W711213-S/2-NUT&WSHR M8 HX FL 10 01"] == (12, a3.FORD_GROUP, "ชื่อ")  # Ford's nut, not a mount bolt
    assert got["Part009_Mirror"] == (4, a3.UNSORTED_GROUP, "ไม่ทราบ") and got["ท้าย2"] == (4, "ท้าย", "ไม่ทราบ")
    assert [p.name for p in a3.tray_unsorted(step, levels)] == ["Part009_Mirror", "Hexagon nut ISO4032-M10", "ท้าย2"]
    assert a3.tray_sequence_fits(step) >= 8

    a3.apply_tray_sequence(step, levels=levels, tidy=True)
    named = {p.id: (p.name, p.group, p.step) for p in step.parts}
    names = {name for name, _g, _s in named.values()}
    # misspellings corrected; '_Mirror' is the side the part is on (the front is at −X, so −Y is the left)
    assert {"ตะขอผ้าใบ 01", "ขาเต้า ซ้าย", "ขาเต้า ขวา", "Part015 ซ้าย", "Part015 ขวา", "รางข้างแบบพับ ซ้าย 01", "รางข้างแบบพับ ขวา 01",
            "ขายึดบังโคลน ขวา", "ฝาถังน้ำมัน 2", "Part009 ขวา", "ราวท่อด้านข้างตัวหน้า1 ขวา 01", "พื้น ซ้าย 01", "ท้าย2"} <= names
    kept = next(p for p in step.parts if p.name == "ขาเต้า ขวา")
    assert kept.note == "ชื่อในไฟล์: เต่าที่1_Mirror_1" and kept.group == "รองขาเต้า"
    assert not any("_Mirror" in p.name or "_Mirror" in p.group for p in step.parts)
    assert step.problems() == [] and [n for n, s in enumerate(step.steps, 1) if s.no_parts] == [5, 6, 13]
    a3.apply_tray_sequence(step, tidy=True)  # again, without the other file: the groups now say it all
    assert {p.id: (p.name, p.group, p.step) for p in step.parts} == named

    plain = a3.AssemblyModel("p", [_solid(1, "บานพับ_Mirror 02", "บานพับ_Mirror", 0, 0, 0), _solid(2, "บานพับ 01", "บานพับ", 0, 9, 0)])
    assert a3.tidy_names(plain) == 2  # the side is not known: a mirrored part is the right one, as RRS draws them
    assert [p.name for p in plain.parts] == ["บานพับ ขวา 02", "บานพับ ซ้าย 01"]
    assert a3.tidy_name("duratray ตะแกรงห้นา1") == "ตะแกรงหน้า (กันหัว)" and a3.tidy_name("รองขาเต่า4") == "รองขาเต้า4"


def test_faces_wind_outwards():
    np = pytest.importorskip("numpy")
    model = a3.build_for_job(_job())
    from partlist_studio.core.cad_import import _closed

    for part in model.parts:  # the shapes of the sample close, and hold a volume that is not negative
        closed, volume = _closed(np.array(part.mesh))
        assert (closed and volume > 0) or not part.cull, part.name
    simple = a3.build_tray(_job()).parts + [a3.Part3D("r", "rod", "g", "rod", [20, 6, 12]), a3.Part3D("a", "angle", "g", "angle", [500, 50, 100, 5])]
    for part in simple:
        for piece in part.chunks():
            pts = np.array([q for f, _e in piece for q in f])
            mid = (pts.min(0) + pts.max(0)) / 2
            for f, _e in piece:
                v = np.array(f)
                assert np.cross(v[1] - v[0], v[2] - v[1]) @ (v.mean(0) - mid) > 0, part.name
    flipped = a3.Part3D("x", "c", "g", "channel", [500, 50, 100, 5], "y", [0, 0, 0], True)
    assert flipped.bounds() == ((-50, 0, 0), (0, 500, 100)) and len(flipped.chunks()) == 3


def test_imported_models(tmp_path):
    obj = tmp_path / "frame.obj"
    obj.write_text("o RAIL_1\nv 0 0 0\nv 2 0 0\nv 2 0.1 0\nv 0 0.1 0\nf 1 2 3 4\n"
                   "o RAIL_2\nv 0 1 0\nv 2 1 0\nv 2 1.1 0\nf 5 6 7\n"
                   "g CROSS-01\nv 1 0 0.2\nv 1 1 0.2\nv 1.1 1 0.2\nf -3 -2 -1\n", encoding="utf-8")
    stl = tmp_path / "bracket_3.stl"
    tri = struct.pack("<12fH", 0, 0, 1, 0.5, 0.5, 0, 0.6, 0.5, 0, 0.6, 0.6, 0, 0)
    stl.write_bytes(b"\0" * 80 + struct.pack("<I", 1) + tri)
    model = a3.model_from_files([obj, stl])
    assert [p.name for p in model.parts] == ["RAIL_1", "RAIL_2", "CROSS-01", "bracket 3"]
    assert model.groups() == ["RAIL", "CROSS", "bracket"] and [p.step for p in model.parts] == [1, 1, 2, 3]
    assert "เมตร" in model.note and model.bounds()[1][0] == 2000  # 2 units long: metres, made mm
    assert len(model.steps) == 3 and model.problems() == [] and a3.face_count(model) == 4
    assert all(any(abs(x) > 1 for x in p.explode) for p in model.parts)  # every part has somewhere to wait
    text = tmp_path / "t.stl"
    text.write_text("solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 100 0 0\nvertex 0 100 0\nendloop\nendfacet\n",
                    encoding="utf-8")
    assert a3.load_stl(text).mesh == [[[0, 0, 0], [100, 0, 0], [0, 100, 0]]]
    a3.swap_up_axis(model)
    assert model.parts[1].mesh[0][0] == [0, -0.0, 1000]
    path = tmp_path / "m.rrsasm"
    model.save(path)
    back = a3.AssemblyModel.load(path)
    assert back.to_dict() == model.to_dict()
    model.parts[0].step = 7
    model.steps.append(a3.Step("ว่าง"))
    assert len(model.problems()) == 2
    (tmp_path / "empty.obj").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        a3.model_from_files([tmp_path / "empty.obj"])
    page = a3.render_steps_html(a3.build_for_job(_job()), {1: "a.png"}, "SO-1", {1})
    assert "งานบนจิ๊ก · ขั้นที่ 1 / 13" in page and "a.png" in page and "☑" in page and "150–200 Nm" in page
    assert "ไม่มีชิ้นส่วนใหม่" in page  # a step of work only says so in place of an empty table


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _boxes(*rows):
    """(name, x, y, z, length, width, height, colour, step) as closed imported meshes."""
    parts = []
    for name, *at, lx, ly, lz, colour, step in rows:
        faces = a3.Part3D("b", "b", "b", "box", [lx, ly, lz], pos=at).faces()
        tris = [[list(f[0]), list(f[j]), list(f[j + 1])] for f, _e in faces for j in range(1, len(f) - 1)]
        parts.append(a3.Part3D(name, name, name, "mesh", mesh=tris, color=colour, step=step, cull=True))
    return a3.AssemblyModel("กล่อง", parts, [a3.Step("งาน")], source="file")


def test_what_is_under_the_floor_never_shows_through_it(app):
    """The hoist and the beams of a dump body stand inside the folded edge of its floor, so the box round the floor
    runs through theirs: sorted part by part they were painted over the floor (video of RRS, 23 Dec 2026)."""
    from partlist_studio.ui.assembly_view import Assembly3DView

    floor = _boxes(("sheet", 0, 0, 80, 2000, 1800, 3, "#A0C8E0", 1), ("edge", 1990, 0, 0, 10, 1800, 80, "#A0C8E0", 1))
    tris = floor.parts[0].mesh + floor.parts[1].mesh  # one part: a sheet with its rear edge folded down
    model = _boxes(("hoist", 300, 700, 10, 900, 200, 69, "#FFD000", 1), ("beam", 1500, 100, 20, 60, 1600, 59, "#D04040", 1))
    model.parts.append(a3.Part3D("floor", "พื้น", "พื้น", "mesh", mesh=tris, color="#A0C8E0", step=1, cull=True))
    view = Assembly3DView()
    view.resize(600, 420)
    view.set_model(model)
    for yaw in range(0, 360, 45):
        for pitch in (15, 35, 60, 89):
            view.yaw, view.pitch = float(yaw), float(pitch)
            view.fit()
            image = view.render_image(600, 420)
            r, u, _d = view._basis()
            # over the sheet itself nothing but the floor
            for x in range(100, 1950, 150):
                for y in range(50, 1800, 150):
                    c = (x, y, 83.0) - view.target
                    px, py = float(c @ r) * view.zoom + 300, 210 - float(c @ u) * view.zoom
                    assert view.pick(px, py) == "floor", (yaw, pitch, x, y)
                    if px > 120 or py < 320:  # not under the three axes in the corner
                        red, _g, blue = image.pixelColor(int(px), int(py)).getRgb()[:3]
                        assert blue > red, (yaw, pitch, x, y)  # its colour too: not yellow, not red
            # … and no line of what is under it: the sheet is one even colour
            inner = {image.pixelColor(int(float(c @ r) * view.zoom + 300), int(210 - float(c @ u) * view.zoom)).getRgb()[:3]
                     for c in ((x, y, 83.0) - view.target for x in range(300, 1700, 9) for y in (400, 750, 1100, 1500))
                     if float(c @ r) * view.zoom > -180 or float(c @ u) * view.zoom > -110}
            assert max(abs(p[2] - q[2]) for p in inner for q in inner) < 12, (yaw, pitch)
    view.pitch = -40.0  # from below they are there
    view.fit()
    view.render_image(600, 420)
    assert {"hoist", "beam"} <= {view.pick(x, y) for x in range(0, 600, 10) for y in range(0, 420, 10)}


def test_parts_that_run_through_one_another_are_cut_where_they_meet(app):
    from partlist_studio.ui.assembly_view import Assembly3DView

    model = _boxes(("post", 450, 450, 0, 100, 100, 1000, "#D04040", 1), ("plate", 0, 0, 490, 1000, 1000, 20, "#4060D0", 1))
    view = Assembly3DView()
    view.resize(500, 500)
    view.set_model(model)
    view.set_view("iso")
    view.render_image(500, 500)

    def spot(x, y, z):
        r, u, _d = view._basis()
        c = (x, y, z) - view.target
        return float(c @ r) * view.zoom + 250, 250 - float(c @ u) * view.zoom

    def at(x, y, z):
        return view.pick(*spot(x, y, z))

    assert at(550, 500, 800) == "post" and at(550, 500, 560) == "post" and at(900, 500, 510) == "plate"
    assert at(550, 500, 400) == "plate"  # the foot of the post is under the plate
    model.parts[1].step = 0  # see-through, as the vehicle: the post is still there behind it
    view.set_model(model)
    view.set_view("iso")
    red, _g, blue = view.render_image(500, 500).pixelColor(*(int(v) for v in spot(550, 500, 400))).getRgb()[:3]
    assert red > 100 and blue > 100


def test_the_depth_buffer_fills_every_pixel_once(app):
    import numpy as np

    from partlist_studio.core import zbuffer

    # a square of two triangles: their common edge leaves no gap; the nearer one wins whatever the order
    near = np.array([[[10, 10, 5], [90, 12, 5], [88, 90, 5]], [[10, 10, 5], [88, 90, 5], [12, 88, 5]]], dtype=float)
    far = near + (0, 0, 40)
    for tris, wins in ((np.concatenate([near, far]), {0, 1}), (np.concatenate([far, near]), {2, 3})):
        buffer = zbuffer.new_buffer(100, 100)
        zbuffer.fill(buffer, 100, 100, tris)
        square = buffer.reshape(100, 100)[14:86, 14:86]
        assert (square != zbuffer.EMPTY).all() and set((square & zbuffer.INDEX_MASK).ravel().tolist()) == wins
        assert np.abs(zbuffer.depth_of(square) - 5).max() < 0.05
    clipped = zbuffer.new_buffer(100, 100)  # much bigger than the picture
    zbuffer.fill(clipped, 100, 100, np.array([[[-1e5, -1e5, 1], [1e5, -1e5, 1], [0, 2e5, 1]]], dtype=float))
    assert (clipped != zbuffer.EMPTY).all()
    pixels, depth, line = zbuffer.line_pixels(np.array([[[-1e6, 50, 7], [1e6, 50, 7]], [[-50, -9, 0], [-60, -9, 0]]], dtype=float), 100, 100)
    assert set(line.tolist()) == {0} and len(set(pixels.tolist())) == 100 and (depth == 7).all()


def _tube(radius=50.0, length=400.0, sides=16):
    import math

    ring = [(radius * math.cos(2 * math.pi * k / sides), radius * math.sin(2 * math.pi * k / sides)) for k in range(sides)]
    tris = []
    for k in range(sides):
        (y0, z0), (y1, z1) = ring[k], ring[(k + 1) % sides]
        tris += [[[0, y0, z0], [length, y1, z1], [length, y0, z0]], [[0, y0, z0], [0, y1, z1], [length, y1, z1]],
                 [[0, 0, 0], [0, y1, z1], [0, y0, z0]], [[length, 0, 0], [length, y0, z0], [length, y1, z1]]]
    return tris


def test_a_round_part_looks_round_and_a_sharp_edge_is_drawn(app):
    import numpy as np

    from partlist_studio.core import surface
    from partlist_studio.ui.assembly_view import Assembly3DView

    tris = np.array(_tube(), dtype=float)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.linalg.norm(n, axis=1)[:, None]
    which, corners = surface.corner_normals(tris, n)
    assert len(which) == 32  # the 16 flat strips of the wall; the two ends stay flat
    wall = tris[which].reshape(-1, 3)
    out = wall * (0, 1, 1) / np.linalg.norm(wall[:, 1:], axis=1)[:, None]
    assert (np.einsum("ij,ij->i", corners.reshape(-1, 3), out) > 0.999).all()  # straight out of the middle of the tube
    edges, _faces = surface.crease_edges(tris, n)
    assert len(edges) == 32 and set(np.unique(edges[:, :, 0])) == {0.0, 400.0}  # the rims of both ends, no line along the wall
    box = a3.Part3D("b", "b", "b", "box", [300, 200, 100]).faces()
    cube = np.array([(f[0], f[k], f[k + 1]) for f, _e in box for k in (1, 2)], dtype=float)
    m = np.cross(cube[:, 1] - cube[:, 0], cube[:, 2] - cube[:, 0])
    m /= np.linalg.norm(m, axis=1)[:, None]
    assert len(surface.corner_normals(cube, m)[0]) == 0 and len(surface.crease_edges(cube, m)[0]) == 12

    # on the screen: across the tube the light changes little by little, not in a few steps
    model = a3.AssemblyModel("ท่อ", [a3.Part3D("t", "ท่อ", "ท่อ", "mesh", mesh=tris.tolist(), color="#A0A0A0", step=1, cull=True)], [a3.Step("ท่อ")], source="file")
    view = Assembly3DView()
    view.resize(400, 300)
    view.set_model(model)
    view.set_view("side")
    image = view.render_image(400, 300)
    column = [image.pixelColor(200, y).red() for y in range(300) if view.pick(200, y) == "t"][6:-6]
    assert len(set(column)) > 14 and max(abs(p - q) for p, q in zip(column, column[1:])) < 25


def test_the_material_of_a_part_and_the_colours_of_the_drawing(app):
    from partlist_studio.core import surface
    from partlist_studio.ui.assembly_view import Assembly3DView

    def look(name, group):
        return surface.material(a3.Part3D("p", name, group, color="#123456"))

    white, black, zinc, chrome = (surface.MATERIALS[k] for k in ("ขาว", "ดำ", "ชุบซิงค์", "โครเมียม"))
    assert look("ฝาข้าง ซ้าย", "ฝาข้าง ฝาท้าย") == white and look("พื้น ขวา", "พื้น กระดูกพื้น") == white
    assert look("กระดูกพื้น หน้า", "พื้น กระดูกพื้น") == look("กระบอก ตัวนอก", "ชุดยกไฮดรอลิก") == black
    assert look("ก้านลูกสูบกระบอกดั้มพ์", "ชุดยกไฮดรอลิก") == chrome
    assert look("สกรูหัวจม M6×14 ยึดบานพับ", "บานพับหัวอัดจารบี") == look("คันกลอนข้าง ซ้าย", "คันกลอน") == zinc
    assert look("แผ่นอะไรก็ได้", "กลุ่มของผู้ใช้")[0] == "#123456"  # what is not known keeps its colour
    model = _boxes(("door", 0, 0, 0, 1000, 40, 400, "#FF0000", 1))
    model.parts[0].group = "ฝาข้าง ฝาท้าย"
    view = Assembly3DView()
    view.resize(400, 300)
    view.set_model(model)
    view.set_view("side")
    r, g, b = view.render_image(400, 300).pixelColor(200, 150).getRgb()[:3]
    assert abs(r - b) < 12 and r > 120
    view.real_colours = False
    r, g, b = view.render_image(400, 300).pixelColor(200, 150).getRgb()[:3]
    assert r > 100 and g < 70


def test_the_way_a_part_goes_in_is_the_way_that_is_free():
    from partlist_studio.core import fitting

    def part(name, *at):
        return _boxes((name, *at, "#808080", 1)).parts[0]

    # a slot open at the top and along x: a key in it comes out upwards or lengthwise, not through its walls
    there = [part("bottom", 0, 0, 0, 400, 100, 10), part("left", 0, 0, 10, 400, 20, 60), part("right", 0, 80, 10, 400, 20, 60)]
    key = part("key", 50, 21, 11, 200, 58, 40)
    shapes = fitting.Shapes()
    free = {w for w in fitting.AXES if fitting.in_the_way(shapes, [key], there, w, 300) < fitting.FREE}
    assert free == {"+z", "+x", "-x"}
    there.append(part("lid", 0, 0, 70, 400, 100, 10))
    assert fitting.in_the_way(shapes, [key], there, "+z", 300) > 0.9 and fitting.in_the_way(shapes, [key], there, "+z", 15) == 0  # as far as it goes
    axes = {"up": "+z", "out": "+y", "back": "+x"}
    assert fitting.way_out(shapes, [([key], axes)], there, ["up", "out", "back"], 300)[0] == "back"
    # a screw comes out on the side of its head, a plain pin either way, a washer has no say
    screw = part("screw", 0, 45, 45, 20, 6, 6)
    screw.mesh = screw.mesh + part("head", 20, 40, 40, 6, 16, 16).mesh
    assert fitting.along(shapes, screw) == ["+x"] and fitting.along(shapes, part("pin", 0, 0, 0, 4, 50, 4)) == ["+y", "-y"]
    assert fitting.along(shapes, part("washer", 0, 0, 0, 3, 30, 30)) == []


def test_view_steps_and_picking(app):
    from partlist_studio.ui.assembly_view import Assembly3DView

    model = a3.build_for_job(_job())
    view = Assembly3DView()
    view.resize(900, 600)
    view.set_model(model)
    image = view.render_image(900, 600)
    colors = {image.pixel(x, y) for x in range(0, 900, 30) for y in range(0, 600, 30)}
    assert len(colors) > 8  # something is drawn
    floor = next(p for p in model.parts if p.name == "แผ่นพื้น ขวา")  # the sheet at +Y
    picked = model.part(view.pick(450, 300))
    assert picked is not None and picked.step > 0
    view.set_step(2, animate=False)
    states = {p.name: view._state(p) for p in model.parts}
    assert states["คานข้าง ซ้าย"] == "current" and states["คานตามยาว ซ้าย"] == "done"
    assert states["แผ่นพื้น ซ้าย"] == "" and states["ผนังหลังเก๋ง"] == ""  # on the jig: no vehicle there
    view.set_step(6, animate=False)
    assert view._state(next(p for p in model.parts if p.name == "ผนังหลังเก๋ง")) == "ref"
    view.set_step(2, animate=False)
    view.ghost_later = True
    assert view._state(floor) == "ghost"
    view.set_explode(0.5)
    assert floor.explode[2] > 100 and list(view._offset(floor, "normal")) == [v / 2 for v in floor.explode] and not view._offset(model.parts[0], "ref").any()
    view.set_step(3)  # the floor flies in
    assert view._anim == 1 and view._timer.isActive() and list(view._offset(floor, "current")) == list(floor.explode)
    view.finish_animation()
    zoom = view.zoom
    view.zoom_to([floor.id])
    assert view.zoom != zoom and abs(view.target[2] - 177) < 1
    view.hidden_groups = {"พื้น"}
    assert view._state(floor) == ""


@pytest.fixture
def window(app, tmp_path):
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    w = MainWindow(AppState(data_dir=tmp_path / "data"))
    w.go("install")
    yield w
    w.state.dirty = False
    w.close()


def test_assembly_tab(window, tmp_path):
    from PySide6.QtCore import Qt

    page = window.pages["install"]
    tab = page.assembly
    assert tab._model is None and tab.title.text() == ""  # the program starts without waiting for a model nobody looks at
    assert tab.model.source == "auto" and "Single Cab" in tab.title.text() and tab.step == 0 and tab.bom.rowCount() > 10
    assert tab.groups.count() == len(tab.model.groups())  # 'ทุกกลุ่ม' in place of the vehicle
    tab.go(6, animate=False)
    assert tab.step_no.text() == "ขั้นที่ 6 / 13 · ยกขึ้นรถ" and tab.bom.rowCount() == 2
    assert "150–200 Nm" in tab.step_info.text() and "ไม่มีชิ้นส่วนใหม่" not in tab.step_info.text()
    tab.done.setChecked(True)
    assert page.job.record["asm:6"]["done"] and "1 / 13" in tab.progress.text()
    tab.go(99)
    assert tab.step == 13 and "ไม่มีชิ้นส่วนใหม่" in tab.step_info.text() and tab.bom.rowCount() == 0
    tab.go(-5)
    assert tab.step == 0 and tab.step_no.text().startswith("ภาพรวม")
    # one group alone
    tab.groups.setCurrentIndex(tab.groups.findData("คานขวาง"))
    assert "ซับเฟรม" in tab.view.hidden_groups and a3.REF_GROUP not in tab.view.hidden_groups
    tab.vehicle.setChecked(False)
    assert a3.REF_GROUP in tab.view.hidden_groups
    tab.groups.setCurrentIndex(0)
    # the job changes: the model follows (the 2.60 m tray on a double cab is still drawn - the BEMM tab says it fails)
    page.inputs["body_length"].setValue(1850)
    assert "2.60" in tab.title.text() and "1.85" in tab.model.name and "1.85" in tab.title.text() and len([p for p in tab.model.parts if p.name == "คานขวาง"]) == 4
    assert "asm:6" in page.job.record  # the marks stay with the job
    # a part moved to another step by hand: the model is no longer rebuilt from the job
    row = next(r for r in range(tab.parts.rowCount()) if tab.parts.item(r, 1).text() == "คานท้าย")
    tab.parts.item(row, 4).setText("3")
    tab.parts.item(row, 6).setText("RRS-F-900")
    assert tab.model.source == "file" and [b.name for b in tab.model.bom(3)][0] == "คานท้าย"
    page.inputs["body_length"].setValue(2000)
    assert "1.85" in tab.title.text()
    tab.go(3, animate=False)
    assert tab.bom.rowCount() == 3 and tab.bom.item(0, 5).text() == "RRS-F-900"
    tab.step_title.setText("ปูพื้น + คานท้าย")
    tab._step_text_edited()
    saved = tab.save_model(str(tmp_path / "m.rrsasm"))
    tab.rebuild(force=True)
    assert "2.00" in tab.title.text() and tab.model.source == "auto"
    tab.open_model(saved)
    assert tab.model.steps[2].title == "ปูพื้น + คานท้าย" and tab.model.source == "file"
    pdf = tab.export_pdf(str(tmp_path / "manual.pdf"), quick=True)
    assert (tmp_path / "manual.pdf").read_bytes()[:4] == b"%PDF" and pdf
    tab.export_pdf(str(tmp_path / "manual.html"))
    assert len(list((tmp_path / "manual").glob("step_*.png"))) == 13
    assert "งานบนรถ · ขั้นที่ 13 / 13" in (tmp_path / "manual.html").read_text("utf-8")
    # the demonstration
    tab.go(0)
    tab.toggle_play()
    assert tab._playing and tab.step == 1 and tab.play_btn.text() == "■ หยุด"
    tab.view.finish_animation()
    tab._play_next()
    assert tab.step == 2
    tab.toggle_play()
    assert not tab._playing
    # a dump body has no sample model, a trailer has one; an imported one takes its place
    page.inputs["product"].setCurrentIndex(page.inputs["product"].findData("dump_body"))
    tab.rebuild(force=True)
    assert tab.model is None and tab.bom.rowCount() == 0 and "นำเข้า" in tab.note.text()
    page.inputs["product"].setCurrentIndex(page.inputs["product"].findData("trailer_box"))
    page.inputs["body_length"].setValue(0)
    assert tab.model is None and "ยาว 0 (อย่างน้อย 600)" in tab.note.text()
    page.apply_product()
    assert len(tab.model.steps) == 19 and "ตัวอย่าง" in tab.note.text()
    obj = tmp_path / "t.obj"
    obj.write_text("o DRAWBAR\nv 0 0 0\nv 1500 0 0\nv 1500 100 0\nf 1 2 3\no AXLE_1\nv 0 0 300\nv 0 1800 300\nv 50 1800 300\nf 4 5 6\n",
                   encoding="utf-8")
    model = tab.import_files([str(obj)])
    assert model is tab.model and tab.parts.rowCount() == 2 and len(model.steps) == 2
    tab.view.resize(700, 500)
    assert not tab.view.render_image(700, 500, fit=True).isNull()
    tab.parts.selectRow(1)
    assert tab.view.selected == model.parts[1].id and "AXLE_1" in tab.part_info.text()
    assert tab.parts.item(0, 0).checkState() == Qt.Checked
    tab.parts.item(0, 0).setCheckState(Qt.Unchecked)
    assert model.parts[0].id in tab.view.hidden_parts


def test_imported_mesh_is_filled_and_picked(app):
    """A thin plate seen from above: its top and bottom triangles overlap on the screen and turn opposite ways. The
    floor of the real tray once showed as a hole."""
    from partlist_studio.ui.assembly_view import Assembly3DView

    top = [[0, 0, 2], [1000, 0, 2], [1000, 800, 2]], [[0, 0, 2], [1000, 800, 2], [0, 800, 2]]
    bottom = [[0, 0, 0], [1000, 800, 0], [1000, 0, 0]], [[0, 0, 0], [0, 800, 0], [1000, 800, 0]]
    quad = [[0, 0, 0], [1000, 0, 0], [1000, 0, 2], [0, 0, 2]]  # a face with 4 corners: drawn as 2 triangles
    plate = a3.Part3D("m1", "แผ่นพื้น", "พื้น", "mesh", mesh=[*top, *bottom, quad], color="#A0A0A0", step=1)
    model = a3.AssemblyModel("plate", [plate], [a3.Step("พื้น")], source="file")
    view = Assembly3DView()
    view.resize(600, 400)
    view.set_model(model)
    assert view._meshes["m1"].faces == 6
    for moving in (False, True):
        view._moving = moving
        image = view.render_image(600, 400)
        r, g, b = image.pixelColor(300, 200).getRgb()[:3]
        assert abs(r - g) < 6 and abs(g - b) < 6 and 60 < r < 200, (moving, r, g, b)  # grey steel, not the background
    view._moving = False
    assert view.pick(300, 200) == "m1" and view.pick(5, 5) == ""
    view.selected = "m1"  # a selected mesh is tinted (it has no outline to thicken)
    r, g, b = view.render_image(600, 400).pixelColor(300, 200).getRgb()[:3]
    assert r > b + 15


def test_a_long_import_note_stays_short(window):
    tab = window.pages["install"].assembly
    assert tab.model and "ตัวอย่าง" in tab.note.text() and not tab.note.toolTip()  # the sample's own note fits
    model = a3.build_for_job(_job())
    model.source = "file"
    model.note = " · ".join(f"บันทึกข้อที่ {n} " + "ก" * 60 for n in range(1, 9))
    model.steps.append(a3.Step("ขั้นที่ไม่มีชิ้นส่วน"))
    tab.set_model(model)
    shown = tab.note.text()
    assert "ข้อที่ 2" in shown and "ข้อที่ 3" not in shown and "ชี้เมาส์" in shown
    assert "ไม่มีชิ้นส่วน" in shown  # what is wrong with the steps is never cut away
    assert "ข้อที่ 8" in tab.note.toolTip()


def test_steps_can_be_added_removed_and_moved():
    model = a3.build_for_job(_job())
    titles = [s.title for s in model.steps]
    floor = [p.id for p in model.parts_of_step(3)]
    assert a3.insert_step(model, 2, a3.Step("ตรวจระดับ")) == {n: n + 1 for n in range(2, 14)}
    assert [s.title for s in model.steps] == [titles[0], "ตรวจระดับ", *titles[1:]] and model.parts_of_step(2) == []
    assert [p.id for p in model.parts_of_step(4)] == floor
    assert model.problems() == ["ขั้นที่ 2 “ตรวจระดับ” ไม่มีชิ้นส่วน"]  # a new step is expected to get parts
    assert a3.move_step(model, 4, -1) == {4: 3, 3: 4}
    assert [p.id for p in model.parts_of_step(3)] == floor and model.steps[2].title == "ปูและเชื่อมแผ่นพื้น"
    assert a3.move_step(model, 1, -1) == {} and a3.move_step(model, 14, 1) == {} and a3.move_step(model, 2, 3) == {}
    assert a3.remove_step(model, 2)[2] is None and [s.title for s in model.steps][:2] == [titles[0], titles[2]]
    frame, plates = len(model.parts_of_step(1)), len(model.parts_of_step(2))
    moved = a3.remove_step(model, 2)  # the floor joins the lower frame
    assert moved == {2: None, **{n: n - 1 for n in range(3, 14)}} and len(model.parts_of_step(1)) == frame + plates
    upper = len(model.parts_of_step(2))
    a3.remove_step(model, 1)  # the first step: its parts join what is now the first
    assert len(model.parts_of_step(1)) == frame + plates + upper and model.problems() == [] and len(model.steps) == 11
    one = a3.AssemblyModel("x", [a3.Part3D("a", "a", "g", step=1)], [a3.Step("เดียว")])
    assert a3.remove_step(one, 1) == {} and len(one.steps) == 1  # the last step stays
    a3.set_explode(one.parts, "ไปทางซ้าย (−Y)", 250)
    assert one.parts[0].explode == [0.0, -250.0, 0.0]


def test_tab_tools_for_many_parts_and_steps(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    page = window.pages["install"]
    tab = page.assembly
    model = tab.model
    rows = [r for r in range(tab.parts.rowCount()) if tab.parts.item(r, 1).text() == "คานขวาง"]
    for r in rows:
        tab.select_part_row(r, more=True)
    assert tab.chosen.text() == "เลือก 6 ชิ้น" and len(tab.view.marked) == 6
    assert tab.move_selected_to_step() == 0  # the overview is no step
    tab.go(5, animate=False)
    assert tab.move_selected_to_step() == 6 and tab.model.source == "file"
    assert sum(1 for p in model.parts_of_step(5) if p.name == "คานขวาง") == 6 and len(model.parts_of_step(1)) == 2
    assert len(tab.selected_parts()) == 6  # the selection stays for the next action
    assert tab.set_group_selected("กรอบพื้น") == 6 and "คานขวาง" not in model.groups()
    tab.explode_dir.setCurrentText("ลง (−Z)")
    tab.explode_dist.setValue(300)
    assert tab.set_explode_selected() == 6 and tab.selected_parts()[0].explode == [0.0, 0.0, -300.0]
    assert tab.explode.value() == 100
    # the fields of a step
    tab.edit_btn.setChecked(True)
    assert tab.editor.isVisibleTo(tab) and not tab.step_info.isVisibleTo(tab)
    tab.step_fields["torque"].setText("M10 เกรด 8.8: 41–55 Nm")
    tab.step_fields["check"].setText("ระยะทแยงมุมเท่ากัน ±2 มม.")
    tab._step_fields_edited()
    assert model.steps[4].torque == "M10 เกรด 8.8: 41–55 Nm" and model.steps[4].check.startswith("ระยะทแยงมุม")
    # steps added, moved, removed; the done marks follow their steps
    tab.done.setChecked(True)
    assert page.job.record["asm:5"]["done"]
    assert tab.shift_step(-1) and tab.step == 4 and model.steps[3].torque.startswith("M10")
    assert page.job.record["asm:4"]["done"] and "asm:5" not in page.job.record
    assert tab.add_step(after=False) == 4 and model.steps[3].title == "ขั้นตอนใหม่" and len(model.steps) == 14
    assert "ขั้นที่ 4 “ขั้นตอนใหม่” ไม่มีชิ้นส่วน" in tab.note.text()
    assert page.job.record["asm:5"]["done"] and tab.bom.rowCount() == 0
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    assert tab.delete_step() and len(model.steps) == 13 and page.job.record["asm:4"]["done"]
    tab.go(4, animate=False)
    assert tab.done.isChecked() and tab.step_fields["torque"].text().startswith("M10")
    assert not tab.shift_step(9)
    pdf_note = a3.render_steps_html(model, {}, "SO-9", tab.done_steps())
    assert "41–55 Nm" in pdf_note and "ระยะทแยงมุม" in pdf_note


def test_tab_puts_the_13_steps_on_an_imported_model(window, tmp_path):
    page = window.pages["install"]
    tab = page.assembly
    obj = tmp_path / "tray.obj"
    obj.write_text("".join(f"o {name}\nv {x} 0 {z}\nv {x + 100} 0 {z}\nv {x} 100 {z}\nf -3 -2 -1\n" for name, x, z in (
        ("โครงตัวล่าง_1", 0, 0), ("โครงตัวล่าง_2", 500, 0), ("โครงตัวบน_1", 0, 100), ("พิ้น_1", 0, 180),
        ("Layer0000_1", 200, 50), ("ฝาข้าง_1", 0, 300), ("โรบาหลัง_1", 2500, 300), ("กล่องหลัง_1", 2550, -100))), encoding="utf-8")
    model = tab.import_files([str(obj)])
    assert len(model.steps) == 13 and a3.tray_sequence_fits(model) == 6  # an OBJ is sorted like a STEP file
    tab.go(2, animate=False)
    tab.done.setChecked(True)
    where = tab.use_tray_sequence(ask=False)
    assert where[a3.UNSORTED_GROUP] == 4 and where["โรบาหลัง"] == 9 and len(tab.model.steps) == 13 and tab.step == 0
    assert where["พื้น"] == 3 and "ยังไม่ได้จัด 1 ชิ้น" in window.statusBar().currentMessage()  # 'พิ้น' as the file spells it
    assert not any(k.startswith("asm:") for k in page.job.record)  # the marks were of the old steps
    assert "ขั้น 4" in window.statusBar().currentMessage() or tab.model.problems() == []
    tab.go(1, animate=False)
    assert tab.step_no.text() == "ขั้นที่ 1 / 13 · งานบนจิ๊ก" and tab.bom.rowCount() == 2
    tab.go(5, animate=False)
    assert "28 มม." in tab.step_info.text() and "ไม่มีชิ้นส่วนใหม่" in tab.step_info.text()


def test_tab_takes_the_groups_of_the_same_assembly_from_another_file(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    tab = window.pages["install"].assembly
    step, iges = _step_tray()
    tab.set_model(step)
    other = tmp_path / "iges.rrsasm"
    iges.save(other)
    assert tab.adopt_levels(str(other))
    message = window.statusBar().currentMessage()
    assert "ตรงกัน 21 จาก 26 ชิ้น" in message and "ยังไม่ได้จัด 3 ชิ้น" in message, message
    part = tab.model.part("s3")  # 'Part015': a name that says nothing, on the designer's level of the lower frame
    assert len(tab.model.steps) == 13 and (part.name, part.group, part.step) == ("Part015 ซ้าย", "โครงตัวล่าง", 1)
    assert part.note == "ชื่อในไฟล์: Part015"
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    far = tmp_path / "far.rrsasm"
    a3.AssemblyModel("far", [_solid(1, "a", "ฝาข้าง", 9000, 0, 0)]).save(far)
    assert not tab.adopt_levels(str(far)) and "ไม่พบชิ้นของ far.rrsasm" in warned[0]
    assert not tab.adopt_levels(str(tmp_path / "none.rrsasm")) and "อ่านไฟล์ไม่ได้" in warned[1]


def test_what_the_name_of_a_fastener_says():
    spec = a3.fastener_spec
    assert spec("Hex head screw ISO8676-M12x1.25x65-5.6") == {
        "kind": "สลักเกลียว", "standard": "ISO 8676", "thread": "M12", "pitch": "1.25", "length": "65", "grade": "5.6"}
    assert spec("Hex head screw ISO4017-M8x25-5.6")["length"] == "25" and "pitch" not in spec("Hex head screw ISO4017-M8x25-5.6")
    assert spec("Hexagon high nut ISO8674-M8x1-8_1") == {"kind": "น็อต", "standard": "ISO 8674", "thread": "M8", "pitch": "1", "grade": "8"}
    assert "grade" not in spec("Hexagon regular nut ISO8673-M12x1.25-0_4")  # '-0_4' is the CAD's copy number
    assert spec("Washer ISO 7090-12-200HV") == {"kind": "แหวนรอง", "standard": "ISO 7090", "thread": "M12"}
    assert spec("สลัก M14 เกรด 10.9 + น็อตล็อก") == {"kind": "สลักเกลียว", "thread": "M14", "grade": "10.9"}  # a bolt with its nut
    assert spec("คานตามยาว ซ้าย") == {} and spec("แหวนรอง Ø50×5") == {"kind": "แหวนรอง"}


def test_details_of_a_part_for_its_card(tmp_path):
    job = _job()
    model = a3.build_for_job(job)
    bolt = next(p for p in model.parts if p.name.startswith("สลัก"))
    info = a3.part_details(model, bolt, job)
    rows = dict(info["rows"])
    assert info["title"] == bolt.name and info["step"] == 6 and info["count"] == 12 and info["photo"] == ""
    assert info["subtitle"] == "สลักยึด · ขั้นที่ 6" and "ขันแรงบิด" in info["description"]
    assert rows["ขั้นประกอบ"] == "ขั้นที่ 6 / 13 · ยกขึ้นรถ – ขันสลักยึดกับแท่นยึด" and rows["จำนวนในโมเดล"] == "12 ชิ้น"
    assert rows["ชนิด"] == "สลักเกลียว M14" and rows["เกรด"] == "10.9" and rows["แรงขันของขั้นนี้"] == "M14 เกรด 10.9: 150–200 Nm"
    assert "แรงขันตามคู่มือ Ford" not in rows  # the step says it already
    assert {"เครื่องมือ", "จุดตรวจ", "คำเตือน", "อ้างอิง BEMM", "ขนาดกรอบชิ้น", "ตำแหน่งกลางชิ้น"} <= set(rows)
    loose = a3.Part3D("x", "Hex head screw ISO8676-M12x1.25x65-10.9", "ยังไม่จัดกลุ่ม", "mesh", mesh=[[[0, 0, 0], [65, 0, 0], [0, 18, 21]]])
    rows = dict(a3.part_details(a3.AssemblyModel("m", [loose]), loose)["rows"])
    assert rows["ขั้นประกอบ"] == "ยังไม่ได้จัดเข้าขั้น" and rows["ชนิด"] == "สลักเกลียว M12 × 1.25 ยาว 65 มม."
    assert rows["แรงขันตามคู่มือ Ford"] == "95–125 Nm (M12 เกรด 10.9)" and rows["มาตรฐาน"] == "ISO 8676"
    chassis = next(p for p in model.parts if p.group == a3.REF_GROUP)
    assert dict(a3.part_details(model, chassis)["rows"])["ขั้นประกอบ"].startswith("ของรถ")
    model.photos[bolt.name] = "QUJD"  # a photo of the real part goes with the model file
    path = tmp_path / "m.rrsasm"
    model.save(path)
    again = a3.AssemblyModel.load(path)
    assert again.photos == {bolt.name: "QUJD"} and a3.part_details(again, again.part(bolt.id))["photo"] == "QUJD"
    assert "photos" not in a3.AssemblyModel("m", [loose]).to_dict()


def test_a_tap_on_a_part_opens_its_detail_card(window, tmp_path):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    tab = window.pages["install"].assembly
    window.resize(1500, 950)
    window.show()
    window.go("install")
    window.pages["install"].tabs.setCurrentWidget(tab)
    popup, model = tab.popup, tab.model
    bolts = [p for p in model.parts if p.name.startswith("สลัก")]
    bolt = bolts[0]
    assert not popup.isVisible()
    tab.view.last_click = QPointF(60, 80)
    tab.view.part_clicked.emit(bolt.id)  # what a click on the part in the picture sends
    assert popup.isVisible() and popup.part_id == bolt.id and popup.title.text() == bolt.name
    assert popup.subtitle.text() == "สลักยึด · ขั้นที่ 6" and popup.step_btn.text() == "ไปขั้นที่ 6"
    assert popup.all_same.text() == "ใช้ที่แก้กับชิ้นชื่อเดียวกันทั้ง 12 ชิ้น" and popup.form.rowCount() >= 10
    assert popup.mini.model.parts[0].name == bolt.name and len(popup.mini.model.parts) == 1  # the part alone, to turn
    assert popup.media.currentIndex() == 0 and "ยังไม่มีรูปจริง" in popup.photo.text() and not popup.has_photo()
    # it opens over the picture and floats over the whole window: on a low screen it is higher than the picture, with all
    # its buttons in the window
    assert popup.parentWidget() is window and window.rect().contains(popup.geometry())
    assert 0 <= tab.view.mapFrom(window, popup.pos()).x() < tab.view.width() and popup.height() > min(tab.view.height(), 600) - 20
    assert popup.width() <= popup.WIDTH
    # a tap on the card is not a tap on the picture under it
    QTest.qWait(QApplication.doubleClickInterval() + 80)  # for that long the card lets a second click through
    tab.view.selected = bolt.id
    QTest.mouseClick(popup, Qt.LeftButton, Qt.NoModifier, QPoint(8, 8))
    assert tab.view.selected == bolt.id and popup.isVisible()
    # save: Part No. and note for every part of that name
    popup.part_no.setText("RRS-BOLT-M14")
    popup.note.setText("ทาเครื่องหมายสีหลังขัน")
    popup.save_btn.click()
    assert not popup.isVisible() and all(p.part_no == "RRS-BOLT-M14" and p.note == "ทาเครื่องหมายสีหลังขัน" for p in bolts)
    assert tab.model.source == "file" and "12 ชิ้น" in window.statusBar().currentMessage()
    # … or for this one only
    tab.view.part_clicked.emit(bolt.id)
    assert popup.part_no.text() == "RRS-BOLT-M14"
    popup.all_same.setChecked(False)
    popup.part_no.setText("RRS-BOLT-M14-A")
    popup.save_btn.click()
    assert bolt.part_no == "RRS-BOLT-M14-A" and bolts[1].part_no == "RRS-BOLT-M14"
    # a photo of the real part
    picture = tmp_path / "bolt.png"
    image = QImage(1800, 1200, QImage.Format_RGB888)
    image.fill(QColor("#8a8f96"))
    image.save(str(picture))
    tab.view.part_clicked.emit(bolts[1].id)
    assert tab.attach_photo(bolts[1].id, str(picture))
    assert popup.isVisible() and popup.has_photo() and popup.media.currentIndex() == 1 and not popup.photo.pixmap().isNull()
    stored = QImage.fromData(__import__("base64").b64decode(tab.model.photos[bolts[1].name]))
    assert max(stored.width(), stored.height()) == 900  # kept small in the model file
    popup.cancel_btn.click()
    tab.view.part_clicked.emit(bolt.id)  # the other bolt of the same name shows the photo too
    assert popup.has_photo() and popup.media.currentIndex() == 1
    popup.remove_btn.click()
    assert tab.model.photos == {} and not popup.has_photo() and popup.isVisible()
    # the buttons that go somewhere
    zoom = tab.view.zoom
    popup.zoom_btn.click()
    assert tab.view.zoom != zoom and popup.isVisible()
    popup.step_btn.click()
    assert tab.step == 6 and not popup.isVisible()
    # put away: ✕ · a tap beside the model · the option off
    tab.view.part_clicked.emit(bolt.id)
    popup.close_btn.click()
    assert not popup.isVisible()
    tab.view.part_clicked.emit(bolt.id)
    tab.view.part_clicked.emit("")
    assert not popup.isVisible()
    tab.detail_on.setChecked(False)
    tab.view.part_clicked.emit(bolt.id)
    assert not popup.isVisible() and tab.view.selected == bolt.id
    tab.detail_on.setChecked(True)
    chassis = next(p for p in tab.model.parts if p.group == a3.REF_GROUP)
    tab.view.part_clicked.emit(chassis.id)
    assert popup.isVisible() and not popup.step_btn.isEnabled() and popup.step_btn.text() == "ไปขั้นประกอบ"
    tab.go(2, animate=False)
    assert not popup.isVisible()  # another step: the card goes
    window.state.dirty = False


def test_card_keeps_what_differs_and_follows_the_model(window, tmp_path):
    """What a review of the card found: only the changed field goes to the other parts of that name, typed text
    survives a new photo, the card goes when the model is edited elsewhere, and a photo follows a new name."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage

    tab = window.pages["install"].assembly
    window.resize(1500, 950)
    window.show()
    window.go("install")
    window.pages["install"].tabs.setCurrentWidget(tab)
    tab.rebuild(force=True)
    popup = tab.popup
    bolts = [p for p in tab.model.parts if p.name.startswith("สลัก")]
    a, b = bolts[0], bolts[1]
    a.part_no, b.part_no, b.note = "RRS-A", "RRS-B", "ตัวหน้าซ้าย"  # different on purpose
    tab.view.last_click = QPointF(60, 80)
    tab.view.part_clicked.emit(a.id)
    popup.note.setText("ทาเครื่องหมายสี")  # the note only; 'all of that name' is ticked
    popup.save_btn.click()
    assert (a.part_no, a.note) == ("RRS-A", "ทาเครื่องหมายสี") and (b.part_no, b.note) == ("RRS-B", "ทาเครื่องหมายสี")
    tab.view.part_clicked.emit(a.id)
    popup.save_btn.click()  # nothing changed: nothing written
    assert b.part_no == "RRS-B"
    # typed text stays when a photo is attached
    picture = tmp_path / "bolt.png"
    image = QImage(64, 48, QImage.Format_RGB888)
    image.fill(QColor("#8a8f96"))
    image.save(str(picture))
    tab.view.part_clicked.emit(a.id)
    popup.part_no.setText("RRS-TYPED")
    popup.all_same.setChecked(False)
    assert tab.attach_photo(a.id, str(picture))
    assert not popup.isHidden() and popup.part_no.text() == "RRS-TYPED" and not popup.all_same.isChecked() and popup.has_photo()
    popup.save_btn.click()
    assert a.part_no == "RRS-TYPED" and b.part_no == "RRS-B"
    # the photo goes with a new name (the name column of the table)
    old = a.name
    for row in range(tab.parts.rowCount()):
        if tab.parts.item(row, 0).data(0x0100) in {p.id for p in bolts}:
            tab.parts.item(row, 1).setText("สลักยึดแท่น M14")
    assert tab.model.photos.keys() == {"สลักยึดแท่น M14"} and old not in tab.model.photos
    # the card goes when the model is changed elsewhere
    tab.go(3, animate=False)
    tab.view.part_clicked.emit(a.id)
    assert not popup.isHidden() and popup.has_photo()
    assert tab.delete_step(ask=False) and popup.isHidden()
    tab.view.part_clicked.emit(a.id)
    tab.parts.item(0, 4).setText("2")  # a step typed in the table
    assert popup.isHidden()
    window.state.dirty = False


def test_double_click_and_escape_with_the_card(window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    tab = window.pages["install"].assembly
    window.resize(1500, 950)  # the picture is narrower than twice the card: the card lies over the tapped point
    window.show()
    window.activateWindow()
    window.go("install")
    window.pages["install"].tabs.setCurrentWidget(tab)
    tab.rebuild(force=True)
    QApplication.processEvents()
    view, popup = tab.view, tab.popup
    view.fit()
    view.repaint()
    spot = next(QPoint(x, y) for y in range(60, view.height() - 60, 6) for x in range(60, view.width() - 60, 6)
                if (pid := view.pick(x, y)) and tab.model.part(pid).step > 0)
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, spot)
    assert not popup.isHidden() and popup.part_id == view.selected
    if QApplication.focusWidget() is not None:  # the offscreen platform may give no focus at all
        assert QApplication.focusWidget() is popup
    QTest.keyClick(QApplication.focusWidget() or popup, Qt.Key_Escape)
    assert popup.isHidden()
    zoom = view.zoom
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, spot)  # … and the second click of a double click
    assert not popup.isHidden()
    QTest.mouseDClick(view, Qt.LeftButton, Qt.NoModifier, spot)
    assert popup.isHidden() and view.zoom != zoom  # the picture zoomed to the part, the card is out of the way
    window.state.dirty = False


def test_sorting_holds_for_what_a_review_found():
    # 'ขวา' inside 'คานขวาง' is not a side
    assert a3._with_side("คานขวาง_Mirror 02", "ซ้าย") == "คานขวาง ซ้าย 02" and a3._with_side("คานขวาง 01", "ขวา") == "คานขวาง ขวา 01"
    assert a3._with_side("พื้น ซ้าย2_Mirror", "ขวา") == "พื้น ขวา2" and a3._with_side("ขาคานขวาง ขวา", "ซ้าย") == "ขาคานขวาง ซ้าย"
    # bolts on a level do not give their group to the gates of that step
    step, iges = _step_tray()
    step.parts.append(_solid(60, "delux steel ฝาข้าง 01", "delux steel ฝาข้าง", 0, -970, 300, 1200, 20, 300))
    found = a3.tray_steps(step, a3.adopt_groups(step, iges))
    assert found["s60"] == (8, "delux steel ฝาข้าง", "กลุ่ม") or found["s60"][1] == "ฝาข้าง", found["s60"]
    assert found["s60"][1] not in a3.FASTENER_GROUPS.values()
    # a bolt through two parts goes with the later one, whichever is listed first
    beam = _solid(1, "โครงตัวบน ข้าง 01", "โครงตัวบน", 0, -960, 0, 2400, 50, 50)
    rail = _solid(2, "รางข้างแบบพับ 01", "รางข้างแบบพับ", 0, -960, 50, 2400, 20, 300)
    screw = _solid(3, "Hex head screw ISO8676-M12x1.25x65-5.6", "Part004", 100, -990, 30, 18, 60, 40)
    for order in ([beam, rail, screw], [rail, beam, screw], [screw, beam, rail]):
        assert a3.tray_steps(a3.AssemblyModel("m", list(order)))["s3"] == (8, "สลักฝาข้าง / รางพับ", "ชิ้นข้างเคียง")
    # the program's own order - import (the steps at once), then the levels - gives what the levels at once give
    at_once, iges = _step_tray()
    a3.apply_tray_sequence(at_once, levels=a3.adopt_groups(at_once, iges), tidy=True)
    later, _ = _step_tray()
    a3.apply_tray_sequence(later, tidy=True)
    assert next(p for p in later.parts if p.id == "s3").step == 4  # 'Part015': nothing says what it is yet
    a3.apply_tray_sequence(later, levels=a3.adopt_groups(later, iges), tidy=True)
    assert [(p.name, p.group, p.step) for p in later.parts] == [(p.name, p.group, p.step) for p in at_once.parts]
    a3.apply_tray_sequence(later, tidy=True)  # … and the levels are remembered without the other file
    assert [(p.name, p.group, p.step) for p in later.parts] == [(p.name, p.group, p.step) for p in at_once.parts]
    moved = next(p for p in later.parts if p.id == "s3")
    moved.group = "บังโคลน"  # a group set by hand counts as what the file says
    a3.apply_tray_sequence(later, tidy=True)
    assert (moved.group, moved.step) == ("บังโคลน", 10)
    # sides: not for bolts, and by the sub-assembly of the file, not by the group the part ends up in
    hinges = a3.AssemblyModel("h", [
        _solid(1, "บานพับ 01", "บานพับ", 0, -900, 0), _solid(2, "บานพับ_Mirror 01", "บานพับ_Mirror", 0, 850, 0),
        _solid(3, "Hex head screw ISO8676-M8x1x16-5.6", "บานพับ", 10, -900, 0, 16, 8, 8),
        _solid(4, "Hex head screw ISO8676-M8x1x16-5.6", "บานพับ_Mirror", 10, 850, 0, 16, 8, 8),
        _solid(5, "โรบาหลัง 01", "โรบาหลัง", 1200, -25, 0)])
    hinges.photos["บานพับ_Mirror 01"] = "QUJD"
    a3.apply_tray_sequence(hinges, tidy=True)
    assert [p.name for p in hinges.parts[:4]] == ["บานพับ ซ้าย 01", "บานพับ ขวา 01", "Hex head screw ISO8676-M8x1x16-5.6",
                                                  "Hex head screw ISO8676-M8x1x16-5.6"]
    assert a3.fastener_spec(hinges.parts[2].name)["grade"] == "5.6" and len(hinges.bom()) == 4
    assert hinges.photos == {"บานพับ ขวา 01": "QUJD"}  # the photo went with the name


def test_the_card_can_be_dragged_out_of_the_way(window):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    page = window.pages["install"]
    tab = page.assembly
    window.resize(1500, 950)
    window.show()
    window.go("install")
    page.tabs.setCurrentWidget(tab)
    tab.rebuild(force=True)
    QApplication.processEvents()
    popup, view = tab.popup, tab.view
    bolts = [p for p in tab.model.parts if p.name.startswith("สลัก")]
    view.last_click = QPointF(200, 250)
    view.part_clicked.emit(bolts[0].id)
    QTest.qWait(QApplication.doubleClickInterval() + 80)
    start = popup.pos()
    assert not popup.is_pinned() and popup.grip.text() == "⋮⋮"
    # dragged by its head, to the left, over the table of parts: out of the picture
    QTest.mousePress(popup, Qt.LeftButton, Qt.NoModifier, QPoint(60, 18))
    QTest.mouseMove(popup, QPoint(60 - 380, 18 - 90))
    QTest.mouseRelease(popup, Qt.LeftButton, Qt.NoModifier, QPoint(60 - 380, 18 - 90))
    if popup.pos() == start:  # this Qt sends the move without the button held: move it the way the drag does
        popup.move_card(start + QPoint(-380, -90))
    moved = popup.pos()
    assert popup.is_pinned() and moved == start + QPoint(-380, -90)
    assert moved.x() + popup.width() < view.mapTo(window, QPoint(0, 0)).x() + 120  # mostly beside the picture now
    assert not popup.isHidden() and view.selected == bolts[0].id  # the drag did not click what lies under the card
    # the next part: the card stays where it was put
    view.last_click = QPointF(380, 120)
    view.part_clicked.emit(bolts[1].id)
    assert popup.pos() == moved and popup.part_id == bolts[1].id
    # the keys of the picture still work while the card has the focus
    zoom = view.zoom
    QTest.keyClick(popup, Qt.Key_Plus)
    assert view.zoom > zoom
    # never so far out that its head (and the close button) is lost
    popup.move_card(QPoint(-5000, -5000))
    assert popup.pos().y() >= 0 and popup.pos().x() + popup.width() >= 120
    popup.move_card(QPoint(5000, 5000))
    assert popup.pos().x() <= window.width() - 120 and popup.pos().y() <= window.height() - 48
    # a double click on its head: back to opening beside the part
    QTest.mouseDClick(popup, Qt.LeftButton, Qt.NoModifier, QPoint(60, 18))
    assert not popup.is_pinned() and 0 <= view.mapFrom(window, popup.pos()).x() < view.width() and window.rect().contains(popup.geometry())
    # it floats over the window: it goes when another tab or page is shown
    page.tabs.setCurrentIndex(0)
    assert popup.isHidden()
    page.tabs.setCurrentWidget(tab)
    view.part_clicked.emit(bolts[0].id)
    window.go("parts")
    assert popup.isHidden()
    window.go("install")
    window.state.dirty = False


def test_a_part_drawn_as_a_box_shows_its_real_shape_when_it_is_picked(window):
    from PySide6.QtCore import QPointF

    tab = window.pages["install"].assembly
    window.resize(1500, 950)
    window.show()
    window.go("install")
    window.pages["install"].tabs.setCurrentWidget(tab)
    wedge = [[[0, 0, 0], [30, 0, 0], [0, 20, 0]], [[0, 0, 0], [0, 20, 0], [0, 0, 25]], [[0, 0, 0], [0, 0, 25], [30, 0, 0]],
             [[30, 0, 0], [0, 0, 25], [0, 20, 0]]]
    lock = a3.Part3D("k1", "กลอน", "ฝาข้าง", "box", dims=[30, 20, 25], pos=[0, 0, 0], step=1, detail=wedge)
    plain = a3.Part3D("k2", "แผ่นพื้น", "ฝาข้าง", "box", dims=[5200, 3800, 5], pos=[100, 0, 0], step=1)  # bigger than a tray
    assert plain.detailed() is plain and lock.detailed().shape == "mesh" and lock.detailed().mesh == wedge
    tab.set_model(a3.AssemblyModel("m", [lock, plain], [a3.Step("ติด")], source="file"))
    view = tab.view
    view.fit()
    view.grab()
    assert 30 * view.zoom < 8 and view.detailed == set() and view._details == {}  # the whole tray: the box, as cheap as before
    # zoomed in on it (a row of bolts seen from near): its real shape, without picking it …
    zoom, target = view.zoom, view.target.copy()
    view.zoom_to([lock.id])
    view.grab()
    assert 30 * view.zoom >= 8 and view.detailed == {lock.id} and view._details[lock.id].faces == 4
    view.target = view.target + 5000.0  # … but not while it is far outside the picture
    view.grab()
    assert view.detailed == set()
    view.zoom, view.target = zoom, target
    view.grab()
    assert view.detailed == set()  # zoomed out again: the box
    # picked: its real shape whatever the zoom, and in its card
    view.last_click = QPointF(60, 80)
    view.part_clicked.emit(lock.id)
    view.selected = lock.id
    view.grab()
    assert view.detailed == {lock.id}
    alone = tab.popup.mini.model.parts[0]
    assert alone.shape == "mesh" and alone.mesh == wedge
    tab.set_model(a3.AssemblyModel("m", [plain], [a3.Step("ติด")], source="file"))
    assert view._details == {}
    tab.rebuild(force=True)
    window.state.dirty = False


def _crowded_model() -> a3.AssemblyModel:
    """Step 1: a floor and three beams (a step as most are). Step 2: 90 small parts in three groups (crowded)."""
    parts = [a3.Part3D("f", "แผ่นพื้น", "พื้น", "box", dims=[2000, 1500, 5], pos=[0, 0, 100], step=1)]
    parts += [a3.Part3D(f"b{i}", "คาน", "โครง", "box", dims=[2000, 50, 100], pos=[0, 100 + 600 * i, 0], step=1) for i in range(3)]
    n = 0
    for group, names, count in (("บานพับ", ("บานพับ ซ้าย", "บานพับ ขวา", "บานพับ กลาง"), 30), ("ตะขอผ้าใบ", ("ตะขอ",), 40),
                                ("ขาป้าย", ("ขา 01", "ขา 02"), 20)):
        for i in range(count):
            n += 1
            parts.append(a3.Part3D(f"s{n}", names[i % len(names)], group, "box", dims=[40, 30, 20],
                                   pos=[20 + 215 * (n % 9), 20 + 145 * (n // 9), 105], step=2))
    # a part of another group with a name of the first: in a crowded step it is a line of its own
    parts.append(a3.Part3D("x", "ตะขอ", "ขาป้าย", "box", dims=[40, 30, 20], pos=[1900, 1450, 105], step=2))
    return a3.AssemblyModel("m", parts, [a3.Step("พื้น"), a3.Step("ชิ้นเชื่อมย่อย")], source="file")


def test_a_crowded_step_is_listed_and_printed_by_group():
    model = _crowded_model()
    assert a3.CROWDED_PARTS == 80 and not model.crowded(1) and model.crowded(2) and not model.crowded(0) and not model.crowded(None)
    assert a3.step_plan(model, 1) is None  # a step as most are: nothing changes
    assert [(b.no, b.name, b.qty) for b in model.bom(1)] == [(1, "แผ่นพื้น", 1), (2, "คาน", 3)]
    plan = a3.step_plan(model, 2)
    assert plan.groups == ["บานพับ", "ตะขอผ้าใบ", "ขาป้าย"] and plan.pieces == {"บานพับ": 30, "ตะขอผ้าใบ": 40, "ขาป้าย": 21}
    # the lines of a group follow one another and are one run of numbers; a line never holds parts of two groups
    assert [(b.no, b.group, b.name, b.qty) for b in plan.lines] == [
        (1, "บานพับ", "บานพับ ซ้าย", 10), (2, "บานพับ", "บานพับ ขวา", 10), (3, "บานพับ", "บานพับ กลาง", 10),
        (4, "ตะขอผ้าใบ", "ตะขอ", 40), (5, "ขาป้าย", "ขา 01", 10), (6, "ขาป้าย", "ขา 02", 10), (7, "ขาป้าย", "ตะขอ", 1)]
    assert [plan.span(g) for g in plan.groups] == ["№ 1–3", "№ 4", "№ 5–7"]
    assert model.bom(2) == plan.lines and [b.no for b in model.bom(2, "ขาป้าย")] == [5, 6, 7]
    assert model.bom_no(model.part("x")) == 7 and model.bom_no(model.part("s31")) == 4 and model.bom_no(model.part("f")) == 1
    assert plan.no_of["x"] == 7 and plan.no_of["s2"] == 2 and len(plan.no_of) == 91
    assert plan.colour["บานพับ"] == a3.GROUP_COLOURS[0] and len(set(plan.colour.values())) == 3
    assert sum(b.qty for b in model.bom()) == 95  # the list of the whole assembly is as it was
    fewer = a3.AssemblyModel("m", [p for p in model.parts if p.group != "ตะขอผ้าใบ"], model.steps)
    assert not fewer.crowded(2) and len(fewer.bom(2)) == 6  # 51 parts: listed as always
    one_group = a3.AssemblyModel("m", [a3.Part3D(f"p{i}", "ตะขอ", "ตะขอผ้าใบ", step=1) for i in range(200)], [a3.Step("x")])
    assert not one_group.crowded(1)  # nothing to show group by group
    # the printed manual: groups packed into detail pictures of at most 14 lines
    assert a3.pdf_pictures(plan) == [["บานพับ", "ตะขอผ้าใบ", "ขาป้าย"]]
    big = a3.StepPlan(2, groups=["ก", "ข", "ค", "ง"], of_group={"ก": [0] * 6, "ข": [0] * 9, "ค": [0] * 20, "ง": [0] * 3})
    assert a3.pdf_pictures(big) == [["ก"], ["ข"], ["ค"], ["ง"]] and a3.PDF_LINES == 14
    doc = a3.render_steps_html(model, {1: "one.png", 2: [("all.png", []), ("detail.png", ["บานพับ", "ตะขอผ้าใบ", "ขาป้าย"])]})
    for word in ("src='one.png'", "src='all.png'", "src='detail.png'", "ขั้นนี้มี 3 กลุ่ม · 7 รายการ · 91 ชิ้น", "ภาพย่อย 1 / 1",
                 f"bgcolor='{a3.GROUP_COLOURS[1]}'", "<b>ตะขอผ้าใบ</b> – 1 รายการ · 40 ชิ้น", "<td align='center'>5–7</td>"):
        assert word in doc, word
    assert doc.count("<td>คาน</td>") == 1 and "ภาพย่อย" in a3.render_steps_html(model, {})  # without pictures: the lists


def test_labels_of_a_crowded_step_do_not_overlap():
    from PySide6.QtCore import QRectF

    from partlist_studio.ui import step_callouts as sc

    items = [(("l", n), [(200.0 + 3 * n, 200.0 + 2 * n, 0.0, False)], 40.0, 22.0) for n in range(25)]  # 25 parts in one spot
    placed = sc.layout(items, 500, 400, 1.0, [QRectF(0, 322, 150, 78)], [(a[1][0][0], a[1][0][1]) for a in items])
    rects = [r for r, _x, _y in placed.values()]
    assert len(placed) >= 20 and all(not a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    assert all(r.left() >= 4 and r.top() >= 4 and r.right() <= 496 and r.bottom() <= 396 for r in rects)
    assert not any(r.intersects(QRectF(0, 322, 150, 78)) for r in rects)  # … nor the corner with the axes
    assert sc.layout(items[:1], 30, 20, 1.0, [], []) == {}  # no room at all: left out, and the picture says so


def test_view_shows_a_crowded_step_group_by_group(window, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    tab = window.pages["install"].assembly
    window.resize(1500, 950)
    window.show()
    window.go("install")
    window.pages["install"].tabs.setCurrentWidget(tab)
    tab.set_model(_crowded_model())
    tab.detail_on.setChecked(False)
    view = tab.view

    def kinds(kind):
        return [h for h in view._hits if h[1] == kind]

    # a step as most are: a number on every part, the list line by line - nothing of the new
    tab.go(1, animate=False)
    view.grab()
    assert view.plan() is None and view._hits == [] and tab.bom.rowCount() == 2 and tab.bom.columnSpan(0, 0) == 1
    assert tab.bom.item(1, 1).text() == "คาน"
    # the crowded step: a callout per group, the parts in the colour of their group, the list a row per group
    tab.go(2, animate=False)
    view.finish_animation()
    view.grab()
    assert [h[2] for h in kinds("group")] and {h[2] for h in kinds("group")} == {"บานพับ", "ตะขอผ้าใบ", "ขาป้าย"}
    assert kinds("line") == [] and view.focus == set()
    rects = [h[0] for h in kinds("group")]
    assert all(not a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    assert tab.bom.rowCount() == 3 and tab.bom.columnSpan(0, 0) == tab.bom.columnCount()
    assert tab.bom.item(0, 0).text() == "▸  บานพับ  ×30   ·   3 รายการ  № 1–3"
    assert tab.bom.item(0, 0).background().color().rgb() == QColor(a3.GROUP_COLOURS[0]).rgb()
    # a tap on a callout: that group's numbers, one per list line with how many pieces; the list opens the group
    hinge = next(h for h in kinds("group") if h[2] == "บานพับ")
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, hinge[0].center().toPoint())
    view.grab()
    assert view.focus == {"บานพับ"} and sorted(h[2] for h in kinds("line")) == [1, 2, 3] and kinds("group") == []
    assert {h[1] for h in view._hits} == {"all", "step", "line"} and view.selected == ""  # the tap did not pick the part under it
    assert tab.bom.rowCount() == 6 and tab.bom.item(0, 0).text().startswith("▾  บานพับ") and tab.bom.item(2, 1).text() == "บานพับ ขวา"
    # › the next group, ‹ back, round and round
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, next(h for h in kinds("step") if h[2] == 1)[0].center().toPoint())
    assert view.focus == {"ตะขอผ้าใบ"}
    view.grab()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, next(h for h in kinds("step") if h[2] == -1)[0].center().toPoint())
    view.grab()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, next(h for h in kinds("step") if h[2] == -1)[0].center().toPoint())
    assert view.focus == {"ขาป้าย"}
    # a tap on a number picks that line (orange, a ring round each of its parts), the row in the list too; again: unpicks
    view.grab()
    number = next(h for h in kinds("line") if h[2] == 6)
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, number[0].center().toPoint())
    assert view.picked_line == 6 and tab.bom.item(tab.bom.currentRow() if tab.bom.selectedItems() else 0, 0) is not None
    assert [tab.bom.item(i.row(), 0).text() for i in tab.bom.selectedIndexes()][:1] == ["6"]
    view.grab()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, next(h for h in kinds("line") if h[2] == 6)[0].center().toPoint())
    assert view.picked_line == 0
    # ◂ all groups
    view.grab()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, kinds("all")[0][0].center().toPoint())
    assert view.focus == set()
    # the list drives the picture too: a group row opens / closes it, a line row picks the line
    tab._step_list_clicked(1)
    assert view.focus == {"ตะขอผ้าใบ"} and tab.bom.rowCount() == 4
    tab._step_list_clicked(2)
    assert view.picked_line == 4
    tab._step_list_clicked(1)
    assert view.focus == set() and tab.bom.rowCount() == 3
    # a tap on a part of the step: its group and its line
    view.grab()
    spot = next((QPoint_ for QPoint_ in _points(view) if (pid := view.pick(QPoint_.x(), QPoint_.y())) and view.model.part(pid).step == 2
                 and not any(h[0].adjusted(-8, -8, 8, 8).contains(QPoint_) for h in view._hits)), None)
    assert spot is not None
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, spot)
    part = view.model.part(view.selected)
    assert view.focus == {part.group} and view.picked_line == a3.step_plan(view.model, 2).no_of[part.id]
    # while the model is turned the labels ride with their parts: no new layout
    view.grab()
    kept = dict(view._kept)
    view._moving = True
    view.yaw += 5
    view.grab()
    assert view._kept == kept and len(kinds("line")) == len(kept)
    view._moving = False
    # the labels off: none; a picture for the manual: nothing in it can be tapped afterwards; another step: all groups again
    tab.labels.setChecked(False)
    view.grab()
    assert view._hits == []
    tab.labels.setChecked(True)
    view.render_image(640, 400, fit=True)
    assert view._hits == [] and not view._static
    tab.go(1, animate=False)
    tab.go(2, animate=False)
    assert view.focus == set() and view.picked_line == 0
    # the printed manual: the picture of all groups and a detail picture, each part in its place
    view.set_focus({"บานพับ"}, 2)
    out = tab.export_pdf(str(tmp_path / "manual.html"))
    doc = (tmp_path / "manual.html").read_text(encoding="utf-8")
    assert out and sorted(f.name for f in (tmp_path / "manual").iterdir()) == ["step_01.png", "step_02.png", "step_02_1.png"]
    assert "manual/step_02_1.png" in doc and "ภาพย่อย 1 / 1 – บานพับ · ตะขอผ้าใบ · ขาป้าย" in doc
    assert view.focus == {"บานพับ"} and view.picked_line == 2 and tab.step == 2  # what was looked at is back
    tab.detail_on.setChecked(True)
    tab.rebuild(force=True)
    QApplication.processEvents()
    window.state.dirty = False


def _points(view):
    from PySide6.QtCore import QPoint

    return (QPoint(x, y) for y in range(30, view.height() - 30, 5) for x in range(30, view.width() - 30, 5))


def test_one_part_played_by_itself_shows_its_way_and_its_place(window):
    import numpy as np
    from PySide6.QtCore import QPointF

    tab = window.pages["install"].assembly
    window.resize(1500, 950)
    window.show()
    window.go("install")
    window.pages["install"].tabs.setCurrentWidget(tab)
    tab.rebuild(force=True)
    view, model = tab.view, tab.model
    gate = next(p for p in model.parts if p.name.startswith("ฝาข้าง"))
    chassis = next(p for p in model.parts if p.group == a3.REF_GROUP)
    played = []
    view.part_played.connect(played.append)
    assert not view.play_part("no such part") and not view.play_part(chassis.id) and view._solo == ""
    # words for where a part comes from (X towards the rear, +Y the right, Z up)
    assert [view.way_in(np.array(v, dtype=float)) for v in ([0, 0, 650], [0, -550, 10], [0, 550, 0], [600, 0, 0], [-600, 5, 0],
                                                            [0, 0, -300])] == [
        "วางลงจากด้านบน", "เข้าจากด้านซ้าย", "เข้าจากด้านขวา", "เข้าจากท้ายรถ", "เข้าจากหน้ารถ", "ยกขึ้นจากด้านล่าง"]
    tab.go(1, animate=False)  # the gate is of a later step: not in the picture
    assert view._state(gate) == ""
    assert view.play_part(gate.id) and view._solo == gate.id and view._solo_timer.isActive() and view.selected == gate.id
    assert view._state(gate) == "solo"  # … but it is shown while it is played
    travel = view.travel_of(gate)
    assert list(travel) == list(gate.explode) and list(view._offset(gate, "solo")) == list(travel)  # it starts where it waits
    view.grab()
    part_id, start, home, now = view.way
    assert part_id == gate.id and (now.x(), now.y()) == (start.x(), start.y()) and (start.x(), start.y()) != (home.x(), home.y())
    assert all(0 <= p.x() <= view.width() and 0 <= p.y() <= view.height() for p in (start, home))  # both ends in the picture
    for _ in range(25):
        view._solo_tick()
    view.grab()
    half = view.way[3]
    assert 0 < view._solo_anim < 1 and min(start.x(), home.x()) <= half.x() <= max(start.x(), home.x())
    assert abs(view.way[1].x() - start.x()) < 0.01 and abs(view.way[2].x() - home.x()) < 0.01  # the way stays, the part moves
    for _ in range(25):
        view._solo_tick()
    assert view._solo_anim == 0 and view._solo == gate.id and not view._offset(gate, "solo").any() and played == []
    for _ in range(60):  # its place stays marked for a moment, then the picture is as it was
        view._solo_tick()
    assert view._solo == "" and played == [gate.id] and not view._solo_timer.isActive() and view._state(gate) == ""
    # a part that was never given a place to wait at (an imported model): 350 mm out from the middle of the model
    loose = a3.Part3D("z", "ชิ้น", "กลุ่ม", "box", dims=[50, 50, 50], pos=[900, 900, 500], step=1)
    model.parts.append(loose)
    view.set_model(model)
    out = view.travel_of(loose)
    assert abs(float(np.linalg.norm(out)) - 350) < 0.01 and out[1] > 0
    model.parts.remove(loose)
    tab.rebuild(force=True)
    view, model = tab.view, tab.model
    # another step, another model: the play ends
    gate = next(p for p in model.parts if p.name.startswith("ฝาข้าง"))
    view.play_part(gate.id)
    tab.go(2, animate=False)
    assert view._solo == ""
    # the buttons: in the card (again = from the start) and for the part selected in the picture or the table
    tab.go(gate.step, animate=False)
    view.finish_animation()
    view.last_click = QPointF(200, 200)
    view.selected = gate.id
    view.part_clicked.emit(gate.id)
    popup = tab.popup
    assert not popup.isHidden() and popup.play_btn.isEnabled() and popup.play_btn.text() == "▶ เล่นชิ้นนี้"
    popup.play_btn.click()
    assert view._solo == gate.id and popup.play_btn.text() == "↻ เล่นซ้ำ" and "ตำแหน่งติดตั้ง" in window.statusBar().currentMessage()
    card, way = popup.geometry(), view.way
    top_left = view.mapTo(window, view.rect().topLeft())
    for point in way[1:3]:  # the card does not lie on the way of the part
        assert not card.contains(int(point.x()) + top_left.x(), int(point.y()) + top_left.y())
    view._solo_anim = 0.3
    popup.play_btn.click()
    assert view._solo_anim == 1.0  # again: from the start
    view.grab()
    assert view._hits == [] and view.way[0] == gate.id
    view.stop_part()
    popup.put_away()
    view.selected = ""
    tab.parts.clearSelection()
    assert not tab.play_part() and "เลือกชิ้นส่วนก่อน" in window.statusBar().currentMessage()
    view.selected = chassis.id
    assert not tab.play_part() and "ไม่ต้องประกอบ" in window.statusBar().currentMessage()
    view.selected = gate.id
    tab.part_btn.click()
    assert view._solo == gate.id
    view.stop_part()
    window.state.dirty = False


def _dump_body() -> a3.AssemblyModel:
    """A dump body as ZW3D writes it to STEP ("งานประกอบ ford", 22 Dec 2026): the rear at +X, the names of the file."""
    rows = [  # name, group, (x, y, z), (lx, ly, lz)
        ("7.โครงชิ้นบน เหล็กตัว C 1 ตัว ขนาด 4 นิ้ว 10 cm(ชิ้นข้างซ้าย 1 ชิ้น )2495.00mm HILUX  REVO  NEW 2020",
         "7.โครงชิ้นบน เหล็กตัว C", (367, -416, 197), (2504, 50, 100)),
        ("mo10  new", "mo10  new", (848, -804, 212), (100, 392, 85)),
        ("mo10  new_1_Mirror", "mo10  new_1_Mirror", (848, 700, 212), (100, 392, 85)),
        ("พื้น  ขวา", "พื้น  ขวา", (367, 145, 218), (2500, 949, 82)),
        ("กระดูกพื้น หน้า", "กระดูกพื้น หน้า", (1444, -138, 264), (672, 564, 33)),
        ("เสา 80 แก้ไขแบบใหม่ เสาหน้า", "เสา 80 แก้ไขแบบใหม่ เสาหน้า", (366, -805, 300), (195, 102, 803)),
        ("บังอาย", "บังอาย", (30, -763, 797), (576, 161, 398)),
        ("หูข้าง ฝา", "หูข้าง ฝา", (2641, -818, 646), (314, 50, 60)),
        ("6.โครงชิ้นล่าง เหล็กตัว C 1 ตัว ขนาด 4 นิ้ว 10 cm(ชิ้นข้าง ซ้าย 1 ชิ้น ) HILUX  REVO  NEW 2020",
         "6.โครงชิ้นล่าง เหล็กตัว C", (367, -416, 88), (2242, 50, 100)),
        ("ford 1-3  ขวา", "ford 1-3  ขวา", (367, -498, -7), (75, 130, 99)),
        ("ขาเตา 4  แบบใหม่", "ขาเตา 4  แบบใหม่", (2532, -501, -13), (75, 135, 105)),
        ("ขาเตา 4  แบบใหม่_1_Mirror", "ขาเตา 4  แบบใหม่_1_Mirror", (2532, 655, -13), (75, 135, 105)),
        ("กระบอก ตัวนอก 01", "ข้างกระบอกดั้มพ์", (515, -100, 44), (800, 120, 120)),
        ("มือเสือ 01", "ข้างกระบอกดั้มพ์", (600, 0, 100), (600, 40, 200)),
        ("Hex bolt M10", "ข้างกระบอกดั้มพ์", (900, 0, 150), (20, 20, 80)),
        ("หูช้าง_1_Mirror", "หูช้าง_1_Mirror", (2401, -425, 86), (154, 9, 208)),
        ("ฝาข้าง  แบบปรับใหม่", "ฝาข้าง  แบบปรับใหม่", (574, -810, 302), (2085, 50, 400)),
        ("ฝาท้าย  แบบปรับใหม่1", "ฝาท้าย  แบบปรับใหม่", (2859, -728, 306), (50, 1745, 400)),
        ("ฝาท้าย ตะแกง", "ฝาท้าย ตะแกง", (2871, -725, 723), (36, 1740, 380)),
        ("บังโคลนแก้ไขใหญ่ขึ้น", "บังโคลนแก้ไขใหญ่ขึ้น", (1158, -889, -132), (939, 309, 320)),
        ("ราวข้าง", "ราวข้าง", (373, -802, -140), (960, 49, 379)),
        ("ฝาทังนำ้ม้น", "ฝาทังนำ้ม้น", (1008, -812, 89), (209, 38.6, 129)),
        ("ฝาทังนำ้ม้น 2", "ฝาทังนำ้ม้น 2", (1035, -812, 96), (164, 2, 118)),
        ("กล่องท้าย คอกสูง 02", "กล่องท้าย คอกสูง", (2871, -806, 227), (38, 75, 875)),
        # names that say nothing: known by the name in the file and the size
        ("Part022 01", "Part022", (1577, -828, 256), (90, 19, 90)),
        ("Part022_1_Mirror1 01", "Part022_1_Mirror1", (1577, 1098, 256), (90, 19, 90)),
        ("Part022_1_Mirror1 02", "Part022_1_Mirror1", (1592, 1097, 227), (60, 21.2, 44.7)),
        ("UNI 5931-8.8_5_1_Mirror_2", "Part022_1_Mirror1", (1618, 1088, 311), (9.9, 20, 9.8)),
        ("Part013 01", "Part013", (2734, -803, 1099), (120, 36.4, 40)),
        ("Part013 02", "Part013", (2734, -803, 1139), (120, 36.4, 39)),
        ("ANSIB18236MVB_M16L80", "Part013", (2735, -800, 1079), (27, 31.2, 90.8)),
        ("Part009", "Part", (529, -888, 545), (15.7, 154.6, 156.7)),
        ("Part009_1_Mirror_1", "Part009_1_Mirror", (529, 1021, 545), (15.7, 154.6, 156.7)),
        ("Part004_2.Ptn.0.2.1_Mirror_3", "Part004_2.Ptn.0.2.1_Mirror", (584, 1058, 766), (65, 21.9, 127.1)),
        ("Part009_2_Mirror", "Part009_2_Mirror", (1500, 900, 600), (300, 200, 90)),  # the same number, another part
    ]
    return a3.AssemblyModel("งานประกอบ ford", [_solid(n, name, group, *xyz, *size)
                                               for n, (name, group, xyz, size) in enumerate(rows, 1)])


def test_a_dump_body_gets_its_own_15_steps():
    model = _dump_body()
    assert a3.dump_sequence_fits(model) >= 3 and a3.dump_sequence_fits(_step_tray()[0]) == 0  # a tray is not a dump body
    found = a3.tray_steps(model, sorting=a3.DUMP_SORTING)
    got = {p.name: found[p.id][:2] for p in model.parts}
    assert got["7.โครงชิ้นบน เหล็กตัว C 1 ตัว ขนาด 4 นิ้ว 10 cm(ชิ้นข้างซ้าย 1 ชิ้น )2495.00mm HILUX  REVO  NEW 2020"] == (1, "โครงบน (คานกระบะ)")
    assert got["6.โครงชิ้นล่าง เหล็กตัว C 1 ตัว ขนาด 4 นิ้ว 10 cm(ชิ้นข้าง ซ้าย 1 ชิ้น ) HILUX  REVO  NEW 2020"] == (5, "โครงล่าง (ซับเฟรม)")
    assert got["ford 1-3  ขวา"] == got["ขาเตา 4  แบบใหม่"] == (5, "ขายึดแชสซี")
    assert got["กระบอก ตัวนอก 01"] == got["มือเสือ 01"] == (8, "ชุดยกไฮดรอลิก")
    assert got["Hex bolt M10"][0] == 8  # a bolt of the hoist goes with the hoist
    assert got["หูช้าง_1_Mirror"] == (10, "จุดหมุนท้าย")
    assert got["ฝาท้าย ตะแกง"][0] == got["ฝาข้าง  แบบปรับใหม่"][0] == got["ฝาท้าย  แบบปรับใหม่1"][0] == 11
    assert got["บังโคลนแก้ไขใหญ่ขึ้น"] == (12, "บังโคลน") and got["ราวข้าง"][0] == 12
    assert got["ฝาทังนำ้ม้น"] == (4, "กรอบฝาถังน้ำมัน") and got["ฝาทังนำ้ม้น 2"] == (13, "คอเติมน้ำมัน")  # its frame, and the lid
    assert got["บังอาย"][0] == got["เสา 80 แก้ไขแบบใหม่ เสาหน้า"][0] == 3
    assert got["พื้น  ขวา"][0] == got["กระดูกพื้น หน้า"][0] == 2 and got["หูข้าง ฝา"] == (11, "คันกลอน")
    assert got["กล่องท้าย คอกสูง 02"] == (11, "บานสวิง")  # the frame that swings, not a post
    # parts without a telling name are known by that name AND the size; another Part009 is not guessed
    assert got["Part022 01"] == got["UNI 5931-8.8_5_1_Mirror_2"] == (11, "บานพับหัวอัดจารบี")
    assert got["Part009"] == got["Part009_1_Mirror_1"] == (11, "คันกลอน") and got["Part013 01"] == (11, "จุดหมุนบานสวิง")
    assert [p.name for p in a3.dump_unsorted(model)] == ["Part009_2_Mirror"]

    job = _job(product="dump_body")
    a3.apply_dump_sequence(model, job, tidy=True)
    assert len(model.steps) == 15 and [s.phase for s in model.steps[:1] + model.steps[-1:]] == ["จิ๊ก – ตัวกระบะ", "งานบนรถ"]
    assert [n for n, s in enumerate(model.steps, 1) if s.no_parts] == [6, 7, 9, 14, 15]  # steps of work, and bought-in kit
    told = {p.name: p.note for p in model.parts}
    assert {"บานพับหัวอัดจารบี ตัวบน ซ้าย", "บานพับหัวอัดจารบี ตัวบน ขวา", "บานพับหัวอัดจารบี ตัวล่าง ขวา", "สกรูหัวจม M6×14 ยึดบานพับ",
            "คันกลอนข้าง ซ้าย", "คันกลอนข้าง ขวา", "เหล็กคั่นราวบน ขวา", "ประกับจุดหมุนบานสวิง ตัวล่าง", "ประกับจุดหมุนบานสวิง ตัวบน"} <= set(told)
    assert told["คันกลอนข้าง ขวา"] == "ชื่อในไฟล์: Part009_1_Mirror_1"  # the designer finds it again
    assert "768 / 891 / 506" in model.steps[4].check and model.steps[8].items  # the chassis mounts of a single cab
    names = {p.name for p in model.parts}
    assert {"ขาเต้า 4 (ตัวท้าย) ซ้าย", "ขาเต้า 4 (ตัวท้าย) ขวา", "ฝาท้าย ตะแกรง", "Part009 ขวา"} <= names  # spelling, sides
    assert not any("_Mirror" in p.name or "_Mirror" in p.group or p.group.endswith("_1") for p in model.parts)
    once = {p.id: (p.name, p.group, p.step) for p in model.parts}
    renamed = next(p for p in model.parts if p.name == "คันกลอนข้าง ขวา")
    renamed.name = "มือล็อก"  # a name the user gives stays when the steps are put on again
    a3.apply_dump_sequence(model, job, tidy=True)
    assert {p.id: (p.name, p.group, p.step) for p in model.parts} == {**once, renamed.id: ("มือล็อก", "คันกลอน", 11)}
    hoist = next(p for p in model.parts if p.name == "มือเสือ 01")
    assert hoist.explode[2] > 0 and model.problems() == []
    assert "891" not in a3.dump_sequence(_job(product="dump_body", cab="double"))[4].check  # the double cab: 890 / 506


def test_the_body_is_not_in_the_way_while_the_sub_frame_is_made(app):
    """Steps 5-9 are work on the sub-frame, with the body still on its jig: the frame and the hoist must not come down
    through a floor that is not there yet. Step 10 lowers the body in one piece."""
    from partlist_studio.ui.assembly_view import Assembly3DView

    model = _dump_body()
    a3.apply_dump_sequence(model, _job(product="dump_body"), tidy=True)
    assert [s.without for s in model.steps] == [""] * 4 + [a3.DUMP_PHASES[0]] * 5 + [""] * 6 and model.steps[9].brings == a3.DUMP_PHASES[0]
    view = Assembly3DView()
    view.set_model(model)
    floor = next(p for p in model.parts if p.name == "พื้น ขวา")
    seen = {}
    for n in range(1, 16):
        view.set_step(n, animate=False)
        seen[n] = view._state(floor)
    assert seen == {1: "", 2: "current", 3: "done", 4: "done", **dict.fromkeys(range(5, 10), ""), **dict.fromkeys(range(10, 16), "done")}
    view.ghost_later = True
    view.set_step(8, animate=False)
    assert view._state(floor) == "ghost"
    view.set_step(10)
    assert view._state(floor) == "brought" and list(view._offset(floor, "brought")) == [0, 0, a3.BRING]
    view.render_image(400, 300)
    view.finish_animation()
    assert view._state(floor) == "done"
    again = a3.AssemblyModel.from_dict(model.to_dict())  # kept in the file
    assert again.steps[7].without == a3.DUMP_PHASES[0]
    # what hangs under the floor comes from outside or from below, the filler from its side
    assert all(p.explode[2] <= 0 for p in model.parts if p.step in (4, 13))
    assert all(p.explode[1] < 0 for p in model.parts if p.step == 13)


def test_the_parts_of_a_step_come_one_after_the_other(app):
    from partlist_studio.ui.assembly_view import Assembly3DView

    model = _dump_body()
    a3.apply_dump_sequence(model, _job(product="dump_body"), tidy=True)
    by_name = {p.name: p for p in model.parts}
    low, frame, door = by_name["ประกับจุดหมุนบานสวิง ตัวล่าง"], by_name["เสากล่องท้าย คอกสูง"], by_name["ฝาข้าง แบบปรับใหม่"]
    screw = by_name["สกรูหัวจม M6×14 ยึดบานพับ"]
    assert low.turn < frame.turn < door.turn < screw.turn == a3.LAST_TURN
    assert door.explode[1] < 0 and door.explode[0] == door.explode[2] == 0  # the left side panel comes from the left
    view = Assembly3DView()
    view.set_model(model)
    view.set_step(11)
    assert all(view._turn(p) == 1 for p in (low, door, screw))
    view._anim = 0.5  # half way: the first is in place, the screws still wait
    assert view._turn(low) == 0 and view._turn(screw) == 1
    view.finish_animation()
    assert not view._offset(screw, "current").any()


def test_the_chassis_under_a_dump_body_is_put_where_its_brackets_are():
    rows = [("ford 1-3  ขวา", x) for x in (367, 1135, 2025)] + [("ขาเตา 4  แบบใหม่", 2532)]
    parts = [_solid(n, name, name, x, y, -7 if x < 2500 else -13, 75, 130, 99)
             for n, (name, x, y) in enumerate(((name, x, y) for name, x in rows for y in (-498, 657)), 1)]
    model = a3.AssemblyModel("ford", parts, source="file")
    for _again in range(2):  # put on again: not twice
        a3.apply_dump_sequence(model, _job(product="dump_body"), tidy=True)
        ref = [p for p in model.parts if p.group == a3.REF_GROUP]
        assert len(ref) == 16 and all(p.step == 0 for p in ref)
    rail = next(p for p in ref if "ราง" in p.name).bounds()
    assert rail[1][2] == -19  # the top of the frame of BEMM, 12 mm under the first brackets
    tyres = [p.bounds() for p in ref if p.name == "ล้อหลัง – ยาง LT275/70R18"]  # the tyre of BEMM 5.1.3
    for lo, hi in tyres:
        assert (lo[0] + hi[0]) / 2 == pytest.approx(1630, abs=5) and hi[0] - lo[0] == pytest.approx(842, abs=2)
        assert hi[1] - lo[1] == pytest.approx(275, abs=1)
        assert lo[2] == pytest.approx(-19 + 12 - 850) and hi[2] - lo[2] == pytest.approx(821, abs=1)  # on the ground, pressed flat there
    middle = sorted((lo[1] + hi[1]) / 2 for lo, hi in tyres)
    assert middle[1] - middle[0] == pytest.approx(1710)  # the track
    rims = [p.bounds() for p in ref if "กระทะ" in p.name]
    assert all(hi[0] - lo[0] == pytest.approx(458, abs=2) for lo, hi in rims)
    pads = [p.bounds() for p in ref if "แท่น" in p.name]
    assert {round(b[1][2]) for b in pads} == {-7, -13}  # each right under its bracket
    model.parts = [p for p in model.parts if p.centre()[0] < 2000 or p.centre()[0] > 2500]  # one pair missing: not a guess
    a3.apply_dump_sequence(model, _job(product="dump_body"), tidy=True)
    assert not [p for p in model.parts if p.group == a3.REF_GROUP]


def test_a_dump_body_behind_a_crane_is_sorted_too():
    """"ford cran": the names of that drawing, with the places from the file."""
    rows = [("ขาเครน 01", 5), ("ราว เครน 01", 3), ("เสริมเครนหน้า", 5), ("ประกบขาเครน1", 5), ("ปิดหัวเครน", 5), ("ขา ที่ 3", 5),
            ("กล่องหลัง", 11), ("หน้าโปร40", 3), ("ฉากข้าง", 11), ("ราวหน้า 01", 12), ("ราวข้าง 01", 12), ("ขาไฟ", 4), ("ตะขอผ้าใบ 01", 4),
            ("ขาบังโครน", 12), ("หูช้าง 01", 10), ("ข้างกระบอกดั้มพ์ 04", 8), ("โครงล่าง ชิ้นที่ 7 100x50 5 มิล", 5)]
    model = a3.AssemblyModel("ford cran", [_solid(n, name, name, 0, n * 50, 0, 40, 40, 40) for n, (name, _s) in enumerate(rows, 1)])
    model.parts += [_solid(90, "Part002_1_Mirror", "Part002_1_Mirror", 243, 484, 555, 131, 109, 168),
                    _solid(91, "Part004", "Part004", 1704, -21, 1046, 394, 45, 33), _solid(92, "Part005", "Part005", 2094, -22, 1045, 542, 45.6, 33)]
    found = a3.tray_steps(model, sorting=a3.DUMP_SORTING)
    assert [(p.name, found[p.id][0]) for p in model.parts[:len(rows)]] == rows and a3.dump_unsorted(model) == []
    assert [found[p.id][:2] for p in model.parts[-3:]] == [(5, "ฐานเครน"), (2, "พื้น กระดูกพื้น"), (2, "พื้น กระดูกพื้น")]


def test_the_names_given_to_a_dump_body_say_the_same_step_by_themselves():
    """The designer can put the names into the drawing: a file with them is sorted by its words alone."""
    for k in a3.DUMP_KNOWN:
        assert a3._rule(a3.DUMP_RULES, k.name, None) == (k.group, k.step), k.name
        assert "เต่า" not in k.name and list(k.size) == sorted(k.size)
    # the STEP RRS got back has one name for a product of several bodies: size tells the bodies, as in the first file
    unit, copy = "บานพับหัวอัดจารบี (ชุด)", "เหล็กคั่นราวบน_2.Ptn.0.2.1_Mirror_3"
    model = a3.AssemblyModel("ชื่อใหม่", [
        _solid(1, unit + "_1_Mirror1 01", unit + "_1_Mirror1", 1577, 1098, 256, 90, 19, 90),
        _solid(2, unit + "_1_Mirror1 02", unit + "_1_Mirror1", 1592, 1097, 227, 60, 21.2, 44.7),
        _solid(3, copy, copy, 584, 1058, 766, 65, 21.9, 127.1),
        _solid(4, "ฝาข้าง  แบบปรับใหม่", "ฝาข้าง  แบบปรับใหม่", 574, -810, 302, 2085, 50, 400),
        _solid(5, "หูช้าง", "หูช้าง", 2401, 140, 86, 154, 9, 208)])
    a3.apply_dump_sequence(model, _job(product="dump_body"), tidy=True)
    assert [p.name for p in model.parts[:3]] == ["บานพับหัวอัดจารบี ตัวบน ขวา", "บานพับหัวอัดจารบี ตัวล่าง ขวา", "เหล็กคั่นราวบน ขวา"]
    assert {p.step for p in model.parts[:4]} == {11}
    assert a3._with_side("5.โครงชิ้นล่าง( พาดกลางหลังซ้าย+ขวา )_1_Mirror", "ขวา") == "5.โครงชิ้นล่าง( พาดกลางหลังขวา )"


def test_the_paint_of_the_body_is_picked_on_the_page(window):
    tab = window.pages["install"].assembly
    side = next(p for p in tab.model.parts if p.name == "ฝาข้าง ซ้าย")
    tab.view.resize(700, 500)
    tab.view.set_view("iso")

    def seen() -> tuple:
        image = tab.view.render_image(700, 500, fit=True)
        x, y = next((x, y) for x in range(0, 700, 7) for y in range(0, 500, 7) if tab.view.pick(x, y) == side.id)
        return image.pixelColor(x, y).getRgb()[:3]

    white = seen()
    assert max(white) - min(white) < 25 and tab.paint.currentText() == "ขาว"
    tab.paint.setCurrentIndex(tab.paint.findText("แดง"))
    tab.set_paint(tab.paint.currentData())
    red = seen()
    assert tab.model.paint == "#A81C22" and red[0] > 2 * red[1]
    # a colour of the user's own stands in the list, and another model starts white
    tab.set_paint("#12AB34")
    assert tab.paint.currentText() == "สี #12AB34"
    tab.rebuild(force=True)
    assert tab.model.paint == "" and tab.paint.currentText() == "ขาว"


def test_the_page_fits_a_laptop_and_shows_the_whole_model_at_first(window, app):
    """1920 × 1080 at 125 %: no scrolling to reach the step buttons, whatever a step has to say; the first picture is of
    the whole model, and so is that of another product."""
    import numpy as np
    from PySide6.QtWidgets import QScrollArea

    page = window.pages["install"]
    tab = page.assembly
    window.resize(1536, 800)
    window.show()
    page.tabs.setCurrentWidget(tab)
    app.processEvents()
    scroll = next(x for x in window.findChildren(QScrollArea) if x.widget() is not None and x.widget().isAncestorOf(tab))
    for product in ("flat_tray", "trailer_box"):
        page.inputs["product"].setCurrentIndex(page.inputs["product"].findData(product))
        page.apply_product()
        view = tab.view
        r, u, _d = view._basis()
        lo, hi = tab.model.bounds([p for p in tab.model.parts if p.step])
        half = (np.array(hi) - np.array(lo)) / 2
        assert 2 * view.zoom * float(np.abs(r) @ half) <= view.width() and 0.5 < 2 * view.zoom * float(np.abs(u) @ half) / view.height() <= 1.0
        for n in range(1, len(tab.model.steps) + 1):
            tab.go(n, animate=False)
            app.processEvents()
            assert scroll.verticalScrollBar().maximum() == 0, (product, n)
            low = view.mapTo(tab, view.rect().bottomLeft()).y()
            assert low < tab.explode.mapTo(tab, tab.explode.rect().topLeft()).y() + 8, (product, n)  # nothing lies over the picture


def test_a_model_prepared_by_a_worker_is_the_same(app):
    from partlist_studio.ui.assembly_view import Assembly3DView, prepare

    model = a3.build_for_job(_job())
    ready = prepare(model)
    model.parts[3].mesh = [list(f) for f in model.parts[3].mesh]  # changed since: made again
    view = Assembly3DView()
    view.set_model(model, ready=ready)
    assert view._meshes[model.parts[0].id] is ready[model.parts[0].id] and view._meshes[model.parts[3].id] is not ready[model.parts[3].id]
