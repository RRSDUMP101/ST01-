"""รูปจริงของชิ้นส่วน (core/part_picture.py): which picture of the standard Part Lists is of which code. Made-up rows
and small generated pictures; each picture seed is another photo."""

import os
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mobile_demo import DemoState  # noqa: E402

from partlist_studio.core.company_files import ModelBOM, ModelRow, models_from_rows, models_to_rows  # noqa: E402
from partlist_studio.core.mobile import MobileService  # noqa: E402
from partlist_studio.core.part_picture import LIKE, OTHER, SAME, PhotoHashes, PictureFinder, compare, read_name  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402


@pytest.fixture
def photo(tmp_path):
    """photo('post') -> path of a picture; the same name gives the same photo, in another file and size each time."""
    count = iter(range(1000))

    def make(name: str, size=(240, 180)) -> str:
        rnd = random.Random(name)
        small = Image.new("L", (12, 9))
        small.putdata([rnd.randrange(256) for _ in range(108)])
        path = tmp_path / f"{next(count):03d}.jpg"
        small.resize(size, Image.BICUBIC).convert("RGB").save(path, quality=90)
        return str(path)

    return make


def finder(rows, stock, jobs=(), **models):
    boms = [ModelBOM("กระบะคอกสูง", rows=rows)] + [ModelBOM(n, rows=r) for n, r in models.items()]
    items = [StockItem(code=c, name=n, unit="ชิ้น") for c, n in stock]
    return PictureFinder(boms, list(jobs), StockList(items=items), lambda code: set())


def row(no, code, name, image, qty=1, remark=""):
    return ModelRow(item_no=str(no), codes=[code] if code else [], raw_code=code, name=name, image=image, qty=qty,
                    remark=remark)


def test_names():
    same = [("ท้ายเฟรมล่าง T", "ปิดหลังเฟรมล่าง"), ("ซองเสา 2ราว(ซ้าย)", "เหล็กซองเสา (ซ้าย)"), ("เสาหน้า(ซ้าย) 84", "เสาหน้า 80")]
    for a, b in same:
        assert compare(read_name(a), read_name(b)) >= LIKE, (a, b)
    for whole, member in [("เฟรมบน", "ข้างเฟรมบน 220"), ("ฝาท้าย", "เหล็กปิดฝาท้าย"), ("เสาหน้า", "เสาหลัง")]:
        assert compare(read_name(whole), read_name(member)) == OTHER, (whole, member)
    said = read_name("พื้น T-CHAMP 2.30")
    assert said.sizes == {230.0} and said.models == {"CHAMP"} and said.brand == "T"
    assert read_name("กระดูกกลางเบอร์ 1-5").numbers == {1, 2, 3, 4, 5}
    assert not read_name("เสริมท้ายเฟรมล่าง 85-5").numbers  # a size, not ชิ้นที่
    assert compare(read_name("พื้น"), read_name("พื้น")) == SAME


def test_same_code_with_another_wording(photo):
    f = finder([row(2, "RRS-T-015", "ปิดหลังเฟรมล่าง", photo("tail"))], [("RRS-T-015", "ท้ายเฟรมล่าง T")])
    assert f.find("RRS-T-015").source == "Part List มาตรฐาน กระบะคอกสูง ลำดับ 2"


def test_the_member_not_the_whole(photo):
    """The first row with the code is named (and shows) the whole frame: the row of the side member is taken."""
    whole, side = photo("frame"), photo("side")
    stock = [("RRS-A-001-220", "ข้างเฟรมบน 220")]
    f = finder([row(2, "RRS-A-001-220", "เฟรมบน", whole), row(9, "RRS-A-001-220", "ด้านข้างเฟรมบน", side)], stock)
    assert f.find("RRS-A-001-220").path == side
    found = finder([row(2, "RRS-A-001-220", "เฟรมบน", whole)], stock).find("RRS-A-001-220")
    assert not found.path and "ทั้งชุด" in found.note and "รูปทั้งชุด" in found.near["why"]


def test_left_and_right_codes_swapped(photo):
    left, right = photo("left"), photo("right")
    f = finder([row(7, "RRS-T-009-R", "กระดูกข้าง (ซ้าย)", left), row(8, "RRS-T-009-L", "กระดูกข้าง (ขวา)", right)],
               [("RRS-T-009-L", "กระดูกข้าง T(ซ้าย)"), ("RRS-T-009-R", "กระดูกข้าง T(ขวา)")])
    assert f.find("RRS-T-009-L").path == left and f.find("RRS-T-009-R").path == right
    assert {p["item_no"] for p in f.problems()} == {"7", "8"}


def test_a_pair_counts_for_both_sides_a_single_one_does_not(photo):
    stock = [("RRS-A-026-L", "หูบนตัวนอก(ซ้าย)"), ("RRS-A-026-R", "หูบนตัวนอก(ขวา)")]
    pair = finder([row(14, "RRS-A-026-L", "หูบน (ตัวล่าง)", photo("ears"), qty=2)], stock).find("RRS-A-026-R")
    assert pair.path and "รูปคู่" in pair.source
    one = finder([row(14, "RRS-A-026-L", "หูบนตัวนอก (ซ้าย)", photo("ear"))], stock).find("RRS-A-026-R")
    assert not one.path and one.near["code"] == "RRS-A-026-L"
    told = finder([row(14, "RRS-A-026-L", "หูบนตัวนอก (ซ้าย)", photo("ear"), remark="( ข้างซ้าย - ข้างขวา )")], stock)
    assert told.find("RRS-A-026-R").path


def test_a_row_for_several_numbers(photo):
    f = finder([row(7, "RRS-A-093-PR-1", "กระดูกกลางเบอร์ 1-5", photo("bones"), qty=15)],
               [("RRS-A-093-PR-1", "กระดูกกลางพื้นเรียบเบอร์ 1"), ("RRS-A-093-r-3", "กระดูกกลางพื้นเรียบเบอร์ 3"),
                ("RRS-A-093-7", "กระดูกกลางพื้นเรียบเบอร์ 7")])
    assert "เบอร์ 1-5" in f.find("RRS-A-093-r-3").source
    assert not f.find("RRS-A-093-7").path


def test_used_with_every_model_but_not_for_a_special_one(photo):
    f = finder([row(7, "RRS-T-115-R-CHAMP", "แผ่นปิดโครงคัตชี (ขวา)", photo("cover"), remark="ใช้ด้วยกันทุกรุ่น")],
               [("RRS-T-115-R-CHAMP", "แผ่นซัพท้ายเฟรมล่าง-Champ(ขวา)"), ("RRS-A-115-R", "แผ่นซัพท้ายเฟรมล่าง(ขวา)"),
                ("RRS-A-115-L", "แผ่นซัพท้ายเฟรมล่าง(ซ้าย)"), ("RRS-T-115-R-CRANE", "แผ่นซัพท้ายเฟรมล่าง-Tเครน(ขวา)")])
    assert f.find("RRS-A-115-R").path
    assert not f.find("RRS-A-115-L").path and not f.find("RRS-T-115-R-CRANE").path


def test_photo_of_another_part_on_a_row(photo):
    """The front board carries the photo of the floor sheets, saved to its own file in another size."""
    floors = [row(4, "RRS-A-018-240", "พื้น คอกสูง", photo("floor"))]
    f = finder([row(3, "RRS-T-017-H-84", "หน้าโปร คอกสูง", photo("floor", (160, 120))), *floors],
               [("RRS-T-017-H-84", "หน้าโปร CHAMP 84"), ("RRS-A-018-240", "พื้นยาว 240")],
               แบบสอง=[row(4, "RRS-A-018-240", "พื้น คอกสูง", photo("floor", (300, 225)))])
    found = f.find("RRS-T-017-H-84")
    assert not found.path and "พื้น" in found.note
    assert f.find("RRS-A-018-240").path


def test_one_photo_for_all_sizes_is_fine(photo):
    f = finder([row(7, "RRS-A-099-L-80", "เสาหน้า 80 (ซ้าย)", photo("post"))],
               [("RRS-A-099-L-80", "เสาหน้า(ซ้าย) 80"), ("RRS-A-099-L-40", "เสาหน้า(ซ้าย) 40"),
                ("RRS-A-099-L-50", "เสาหน้า(ซ้าย) 50")],
               คอกเตี้ย=[row(7, "RRS-A-099-L-40", "เสาหน้า 40 (ซ้าย)", photo("post", (200, 150)))])
    assert "40/80" in f.find("RRS-A-099-L-40").source
    other = f.find("RRS-A-099-L-50")  # no row of this size: not its picture, only the nearest one
    assert not other.path and other.near["code"].startswith("RRS-A-099-L-") and "คนละขนาด" in other.near["why"]


def test_damaged_missing_and_replaced_pictures(photo, tmp_path):
    good, bad = photo("a"), tmp_path / "bad.jpg"
    bad.write_bytes(b"\xff\xd8\xff" + b"x" * 40)
    rows = [row(1, "RRS-T-002", "หน้าเฟรมบน", good), row(2, "RRS-T-006", "รองท้ายเฟรมบน", str(bad)),
            row(3, "RRS-T-011", "หน้าเฟรมล่าง", str(tmp_path / "gone.jpg"))]
    f = finder(rows, [("RRS-T-002", "หน้าเฟรมบน T"), ("RRS-T-006", "รองท้ายเฟรมบน T"), ("RRS-T-011", "หน้าเฟรมล่าง T")])
    assert f.find("RRS-T-002").path and f.find("RRS-T-006").path == str(bad) and not f.find("RRS-T-011").path
    os.unlink(good)
    assert not f.find("RRS-T-002").path  # not remembered when the file is gone

    kept = PhotoHashes(tmp_path / "hashes.json")
    first = kept.read([(str(bad), ""), (rows[0].image, "")])
    assert list(first) == [str(bad)]
    (tmp_path / "hashes.json").write_text("{damaged", encoding="utf-8")
    assert PhotoHashes(tmp_path / "hashes.json").read([(str(bad), "")])


def test_through_the_service(photo, tmp_path):
    """photo_json says near only without a real picture; a corrected Part List is read again."""
    state = DemoState()
    state.stock = StockList(items=[StockItem(code="RRS-A-099-L-80", name="เสาหน้า(ซ้าย) 80", unit="ชิ้น"),
                                   StockItem(code="RRS-A-099-L-50", name="เสาหน้า(ซ้าย) 50", unit="ชิ้น")])
    state.models = [ModelBOM("ก", rows=[row(7, "RRS-A-099-L-80", "เสาหน้า 80 (ซ้าย)", photo("post"))])]
    s = MobileService(state, tmp_path / "mobile")
    while not s.warm_pictures(0.0):
        s.warm_pictures(0.05)
    assert s.photo_json("RRS-A-099-L-80")["has"] and s.photo_json("RRS-A-099-L-80")["near"] is None
    other = s.photo_json("RRS-A-099-L-50")
    assert not other["has"] and other["near"]["code"] == "RRS-A-099-L-80" and "path" not in other["near"]
    assert s.near_path("RRS-A-099-L-50") and not s.image_path("RRS-A-099-L-50") and not s.near_path("RRS-A-099-L-80")
    state.models[0].rows.append(row(8, "RRS-A-099-L-50", "เสาหน้า 50 (ซ้าย)", photo("post50")))
    assert s.photo_json("RRS-A-099-L-50")["has"]


def test_pictures_stay_when_a_name_is_corrected_in_google_sheets(photo):
    models = [ModelBOM("ก", rows=[row(1, "RRS-T-002", "หน้าเฟรม", photo("a")), row(2, "", "ปะกับ", photo("b"))])]
    table = models_to_rows(models)
    names = [[("หน้าเฟรมบน" if c == "หน้าเฟรม" else "ปะกับ 2 รู" if c == "ปะกับ" else c) for c in r] for r in table]
    again = models_from_rows(names, images_from=models)[0].rows
    assert again[0].image == models[0].rows[0].image and again[0].name == "หน้าเฟรมบน"
    assert again[1].image == ""  # no code: nothing says it is the same part


def test_a_part_of_a_job_with_its_own_picture(photo):
    job = SimpleNamespace(job_no="SO-1", parts=[SimpleNamespace(image=photo("job"), code="RRS-T-002", drawing_code="",
                                                                name="หน้าเฟรมบน", qty_per_set=1)])
    f = finder([], [("RRS-T-002", "หน้าเฟรมบน T")], jobs=[job])
    assert "SO-1" in f.find("RRS-T-002").source and not f.find("").path
