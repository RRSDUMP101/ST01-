"""โมเดล 3D ชั่วคราว (core/part_sim.py) and what the phone gets of it: the drawing first, then the other side, then a
relative, then the name - always told what it is; and never for the picture of a part that has a real one."""

import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mobile_demo import DemoState, _post, build_demo  # noqa: E402

from partlist_studio.core.company_files import ModelBOM, ModelRow  # noqa: E402
from partlist_studio.core.laser import FlatPattern  # noqa: E402
from partlist_studio.core.mobile import MobileError, MobileService  # noqa: E402
from partlist_studio.core.part_sim import DRAWING, GUESS, MIRROR, SIBLING, analyse  # noqa: E402
from partlist_studio.core.stock import StockItem  # noqa: E402


def flat(code, name, length=840, mirror=False, bends=True, **kw):
    return FlatPattern(code=code, name=name, material=kw.pop("material", "SS400"), thickness=3, outline=_post(length, 140, mirror),
                       bend_lines=[[(0, 50), (length, 50)]] if bends else [], **kw)


def points(answer):
    v = [x for p in answer["parts"] for x in p["v"]]
    return [tuple(v[k:k + 3]) for k in range(0, len(v), 3)]


def test_own_drawing_without_bends_is_confirmed():
    m = analyse("RRS-T-900", "แผ่นเสริม", flat=flat("RRS-T-900", "แผ่นเสริม", bends=False))
    out = m.to_json()
    assert (m.kind, m.confirmed, out["title"]) == (DRAWING, True, "จากแบบ DWG จริง")
    assert out["dims"] == {"l": 840, "w": 140, "h": 3, "t": 3} and not out["assumed"] and out["from"] == ""


def test_own_drawing_with_bends_tells_what_is_assumed():
    out = analyse("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84", flat=flat("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84")).to_json()
    assert out["kind"] == DRAWING and not out["confirmed"] and "ชั่วคราว" in out["title"]
    assert any("พับ" in x for x in out["assumed"])
    assert out["dims"]["h"] > 40  # it is bent


def test_the_other_side_is_mirrored():
    left = flat("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84")
    m = analyse("RRS-T-022-R-84", "เสาหลัง(ขวา) 84", flats=[left])
    assert m.kind == MIRROR and "RRS-T-022-L-84" in m.basis and "กลับด้าน" in m.basis
    own = analyse("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84", flat=left).to_json()
    other = m.to_json()
    assert other["from"] == "RRS-T-022-L-84" and own["dims"] == other["dims"]
    a, b = points(own), points(other)
    ends = min(p[0] for p in a) + max(p[0] for p in a)
    mirrored = sorted((ends - x, y, z) for x, y, z in a)
    shift = mirrored[0][0] - sorted(b)[0][0]

    def near(points_, x0=0):  # to 1 mm: the numbers are tenths
        return {(round((x - x0) / 10), round(y / 10), round(z / 10)) for x, y, z in points_}

    assert near(mirrored, shift) == near(b) != near(a, sorted(a)[0][0] - sorted(b)[0][0])


def test_a_relative_of_another_length_keeps_its_holes():
    out = analyse("RRS-T-022-L-60", "เสาหลัง(ซ้าย) 60", flats=[flat("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84")]).to_json()
    assert out["kind"] == SIBLING and out["dims"]["l"] == pytest.approx(600, abs=1)
    assert any("240" in x for x in out["assumed"])
    same = analyse("RRS-I-022-L-84", "เสาหลัง(ซ้าย) 84", flats=[flat("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84")])
    assert same.kind == SIBLING and same.longer == 0 and same.assumed


def test_another_part_with_the_same_number_is_not_used():
    m = analyse("RRS-A-022", "บานพับ", flats=[flat("RRS-T-022-L-84", "เสาหลัง(ซ้าย) 84")])
    assert m.kind == GUESS


def test_from_the_name_or_nothing():
    m = analyse("RRS-T-023-L-84", "เสาหน้า(ซ้าย) 84")
    assert m.kind == GUESS and not m.confirmed and m.flag()["has"]
    assert "เสาหน้า(ซ้าย) 84" in m.to_json()["basis"]
    assert analyse("RRS-A-069", "กันระเบิด") is None and analyse("X", "") is None


@pytest.fixture
def demo(tmp_path):
    return build_demo(tmp_path)


def test_flags_and_model_of_the_service(demo):
    state, s = demo
    item = s.item_json("RRS-T-023-L-84")
    assert item["sim"]["kind"] == GUESS and not item["photo"]["has"]
    out = s.model3d("RRS-T-023-L-84")
    assert out["version"] == item["sim"]["version"] and out["tris"] > 0 and s.model3d("RRS-T-023-L-84") is out
    # a drawing is imported: another model with another version
    state.flats.flats["RRST023L84"] = flat("RRS-T-023-L-84", "เสาหน้า(ซ้าย) 84", bends=False)
    now = s.item_json("RRS-T-023-L-84")["sim"]
    assert now["confirmed"] and now["version"] != item["sim"]["version"]
    assert s.model3d("RRS-T-023-L-84")["title"] == "จากแบบ DWG จริง"
    assert all(ln["sim"] for ln in s.picklist("SO6910-015")["lines"])
    assert s.part_json(state.jobs[0], 0)["sim"]["has"]


def test_a_code_not_in_the_stock_shows_the_shape_of_its_number(demo):
    _state, s = demo
    res = s.resolve(["RRS-T-023-R-60"])[0]
    assert not res["found"] and res["sim"]["kind"] in (GUESS, SIBLING, MIRROR) and "เสาหน้า" in res["near_name"]
    out = s.model3d("RRS-T-023-R-60")
    assert "ไม่พบรหัสนี้ในสต็อก" in out["assumed"][0] and out["dims"]["l"] == pytest.approx(645, abs=5)
    assert s.resolve(["ZZZ"])[0]["sim"] is None
    with pytest.raises(MobileError) as e:
        s.model3d("ZZZ")
    assert e.value.status == 404


def test_a_real_picture_goes_first(tmp_path):
    """A code with a real picture in the standard Part List says so; the phone then never draws a simulated one."""
    pic = tmp_path / "p.png"
    Image.linear_gradient("L").resize((200, 150)).convert("RGB").save(pic)
    state = DemoState()
    state.stock.items = [StockItem(code="RRS-T-905", name="ฝาข้าง", unit="ชิ้น"), StockItem(code="RRS-T-906", name="ฝาท้าย", unit="ชิ้น")]
    state.models = [ModelBOM("กระบะตัวอย่าง", rows=[ModelRow(item_no="1", codes=["RRS-T-905"], raw_code="RRS-T-905", name="ฝาข้าง",
                                                             image=str(pic), qty=2)])]
    s = MobileService(state, tmp_path / "m")
    with_picture, without = s.item_json("RRS-T-905"), s.item_json("RRS-T-906")
    assert with_picture["photo"]["has"] and with_picture["has_image"] and with_picture["sim"]["title"]
    assert not without["photo"]["has"] and without["sim"]["has"]
