"""โมเดล 3D จากชื่อชิ้นงาน (core/part_shapes.py): the shape follows the words, the sizes in the name are used, right is the
mirror of left, and every body is closed. The names are the general words of the trade, no register."""

import pytest

from partlist_studio.core import part_shapes
from partlist_studio.core.part_shapes import Ask, build, find_shape


def made(name, code="X-A-900", **kw):
    ask = Ask(code, name, **kw)
    return build(ask), ask


def size(built):
    boxes = [m.bbox() for m, _f in built.parts]
    return [max(b[1][k] for b in boxes) - min(b[0][k] for b in boxes) for k in range(3)]


NAMES = ["เสาหน้า(ซ้าย) 60", "เสาหลัง(ขวา) 84", "บังอาย(ซ้าย) 84", "เฟรมบน", "เฟรมล่าง", "คานเฟรมล่าง", "พื้นกระบะ 2.30", "ฝาข้าง", "ฝาท้าย", "บังโคลน",
         "ปะกับ", "ตะขอเกี่ยวฝาท้าย", "บานพับ", "กล่องเครื่องมือ", "บู๊ช", "สกรู M12", "แป๊ปกลม 1นิ้ว", "เหล็กฉาก 50x50x5",
         "เหล็กแผ่นดำ 3 มม. 4x8 ฟุต", "เหล็กกล่อง 2x4 นิ้ว", "แผ่นซัพท้ายเฟรมล่าง(ซ้าย)"]


@pytest.mark.parametrize("name", NAMES)
def test_every_body_is_closed_and_on_the_floor(name):
    built, _ask = made(name)
    assert built is not None and built.parts, name
    for mesh, finish in built.parts:
        assert mesh.is_closed(), name
        assert finish
    assert abs(min(m.bbox()[0][2] for m, _f in built.parts)) < 0.2
    assert all(1 < x < 7000 for x in size(built)), (name, size(built))


def test_the_size_in_the_name_is_used():
    low, high = size(made("เสาหน้า(ซ้าย) 60")[0]), size(made("เสาหน้า(ซ้าย) 84")[0])
    assert max(low) == pytest.approx(645, abs=5) and max(high) == pytest.approx(885, abs=5)  # + the tongue over the frame
    built, ask = made("เหล็กแผ่นดำ 3 มม. 4x8 ฟุต")
    assert built.t == 3 and sorted(size(built))[1:] == pytest.approx([1219, 2438], abs=8)


def test_what_is_not_known_is_told():
    _built, ask = made("เสาหน้า(ซ้าย)")
    assert ask.assumed  # no size in the name: the usual ones, each told
    assert any("ความหนา" in x for x in ask.assumed)
    _built, ask = made("เสาหน้า(ซ้าย)", thickness=3.0)
    assert not any("ความหนา" in x for x in ask.assumed)


def test_right_is_the_mirror_of_left():
    left, right = made("เสาหลัง(ซ้าย) 84")[0], made("เสาหลัง(ขวา) 84")[0]
    a = sorted((round(-v[0]), round(v[1]), round(v[2])) for m, _f in left.parts for v in m.v)
    b = sorted((round(v[0]), round(v[1]), round(v[2])) for m, _f in right.parts for v in m.v)
    shift = a[0][0] - b[0][0]
    assert len(a) == len(b) and abs(sum(x[0] for x in a) - sum(x[0] for x in b) - shift * len(a)) <= 2 * len(a)
    assert [round(x) for x in size(left)] == [round(x) for x in size(right)]


def test_a_cover_of_the_frame_is_not_the_frame():
    assert find_shape("แผ่นซัพท้ายเฟรมล่าง(ซ้าย)") is not find_shape("คานเฟรมล่าง")
    assert find_shape("แผ่นซัพท้ายเฟรมล่าง(ซ้าย)") is not find_shape("เฟรมล่าง")


@pytest.mark.parametrize("name", ["", "กันระเบิด", "ของแถม", "ABC"])
def test_a_name_that_tells_no_shape_gives_none(name):
    assert find_shape(name) is None
    assert build(Ask("X-A-901", name)) is None


def test_shapes_have_a_thai_title():
    assert all(s.title for s in part_shapes.SHAPES)
