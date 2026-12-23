"""Shapes of the parts on the frame (posts, gates, floor, rails, lugs, hinges, boxes), hardware and raw material - see
part_shapes. Sided parts are drawn as the left one."""

from __future__ import annotations

import math
import re

from .part_shapes import INCH, Ask, Built, both, rail, row, shape
from .solid import (Flange, Mesh, bolt, box_frame, box_tube, circle, corrugated, fold, lathe, nut, outline, plate,
                    polygon, profile, rect, slot, tray, tube, washer, weld_ring)


def bar(x: float, y: float, z: float, r: float = 0.0) -> Mesh:
    return plate([rect(x, y, r)], z)


# ---- posts ----------------------------------------------------------------------------------------------------------

@shape(r"ซองเสา", "ซองเสา เหล็กพับปิดหัว", sided=True)
def post_pocket(ask: Ask) -> Built:
    t = ask.t(2.5)
    ask.guess("ยาว × กว้าง × ลึก", 420, 72, 40)
    wide = 86.0 if "3ราว" in ask.text else 72.0
    mesh = tray(wide, 420, t, left=40, right=40, back=Flange(38, cuts=[circle(12)]), holes=[circle(7, 24, -180), circle(7, -24, 150)])
    return Built([(mesh.turned("z", 90), "mill")], t=t)


@shape(r"ซองรางรถไฟ", "ซองรางรถไฟ เหล็กพับรูปตัวยูครอบราง")
def rail_pocket(ask: Ask) -> Built:
    t = ask.t(4)
    length = 150.0 if "สั้น" in ask.text else 300.0
    ask.guess("ยาว × กว้าง × ลึก", length, 70, 50)
    return Built([(profile([18, 50, 70, 50, 18], 90, length, t, cuts=[(2, circle(13, x, 0)) for x in both(length * 0.32, float)]), "mill")], t=t)


@shape(r"เสาแขวนป้าย", "เสาแขวนป้าย เหล็กกล่องเชื่อมฉาก")
def sign_post(ask: Ask) -> Built:
    ask.guess("สูง × ยื่น", 300, 120)
    a = box_tube(300, 50, 25, 2)
    b = box_tube(120, 50, 25, 2).turned("y", -90).moved(dx=150 - 12.5, dz=60)
    return Built([(a, "steel"), (b, "steel")], t=2)


@shape(r"เสาห้อยไฟ", "เสาห้อยไฟท้าย เหล็กฉากพร้อมแผ่นยึดไฟ")
def lamp_post(ask: Ask) -> Built:
    t = ask.t(3)
    ask.guess("ยาว × กว้าง", 260, 60)
    ask.assumed.append("ตำแหน่งแผ่นยึดและรูไฟเป็นการประมาณ")
    post = profile([40, 60], 90, 260, t, cuts=[(1, circle(11, -105, 0)), (1, circle(11, -65, 0))])
    base = plate([rect(90, 120, 10), circle(11, 0, 42), circle(11, 0, -42), circle(26)], t).turned("y", 90)
    return Built([(post, "mill"), (base.moved(dx=130, dy=-6, dz=30), "mill")], t=t)


@shape(r"เสาปิดฝาท้าย", "เสาปิดฝาท้าย เหล็กฉากปลายตัดเฉียง", sided=True)
def gate_post(ask: Ask) -> Built:
    t = ask.t(4)
    ask.guess("ยาว × หน้าตัด", 420, 45, 45)
    return Built([(profile([45, 45], 90, 420, t, cuts=[(0, [(211, -23), (211, 23), (166, 23)])]), "mill")], t=t)


@shape(r"เสาโรบาร์", "เสาโรลบาร์ เหล็กพับรูปตัวยู")
def bar_post(ask: Ask) -> Built:
    t = ask.t(3)
    length = ask.size("ยาว", 900, 600, 1400)
    ask.guess("หน้าตัด", 80, 45)
    return Built([(rail(length, 80, 45, t, up=True), "mill")], t=t)


@shape(r"เสา(หน้า|หลัง).*พื้นเรียบ", "เสาหน้าพื้นเรียบ เหล็กพับพร้อมขาฉากยึด", sided=True)
def flat_bed_post(ask: Ask) -> Built:
    t = ask.t(3)
    height = ask.size("สูง", 1050, 700, 1300)
    ask.guess("หน้าตัด", 90, 45)
    x = height / 2
    # channel, its head leaning in, and a triangular foot welded to the lower end
    lower, upper = height * 0.72, height * 0.28
    post = profile([42, 90, 42], 90, lower, t, cuts=[(1, circle(12, lower / 2 - 60, 0))]).moved(dx=-(x - lower / 2))
    head = profile([42, 90, 42], 90, upper, t).moved(dx=upper / 2)
    head = head.turned("z", 8).moved(dx=-x + lower - 2)
    foot = plate([polygon([(0, 0), (52, 0), (70, 210), (0, 120)], [0, 4, 10, 4])], t).moved(dx=-x, dy=44)
    return Built([(post, "mill"), (head, "mill"), (foot, "mill")], t=t)


@shape(r"เสา(หน้า|หลัง)", "เสากระบะ เหล็กพับปิดหัว มีปีกพับใน", sided=True)
def post(ask: Ask) -> Built:
    t = ask.t(2.5)
    rear = "หลัง" in ask.text
    height = ask.size("สูง", 800, 300, 1300)
    wide = 215.0 if rear else 170.0
    ask.guess("กว้าง × ลึก", wide, 48)
    panel = height + 45  # the tongue that goes over the frame
    mesh = tray(wide, panel, t, left=Flange(48, 90, [(24, 90)], (45, 0)), right=Flange(48, 90, [(20, 90)], (45, 0)),
                back=Flange(44, 90), holes=[circle(13, wide * 0.3, panel * 0.08)])
    return Built([(mesh.turned("z", 90), "mill")], t=t)


# ---- boards, gates, floor -------------------------------------------------------------------------------------------

@shape(r"(ปิดฝา(ข้าง|ท้าย)|ปิดหัวฝา)", "เหล็กปิดหัวฝา บากตามลอน", sided=True)
def gate_cap(ask: Ask) -> Built:
    t = ask.t(2.5)
    length = 400.0
    ask.guess("ยาว × กว้าง", length, 62)
    wave = [(-130, 32), (-108, 4), (-62, 4), (-40, 32)]
    wave2 = [(40, 32), (62, 4), (108, 4), (130, 32)]
    cuts = [(1, [(x, y) for x, y in w]) for w in (wave, wave2)]
    mesh = profile([26, 62], 90, length, t, cuts=cuts, ends=((44, 0), (44, 0)))
    return Built([(mesh, "steel")], t=t)


@shape(r"ฉาก(ฝาข้าง)", "เหล็กฉากฝาข้าง")
def gate_angle(ask: Ask) -> Built:
    t = ask.t(2.5)
    length = ask.size("ยาว", 400, 300, 1100)
    ask.guess("หน้าตัด", 62, 25)
    return Built([(profile([25, 62], 90, length, t), "mill")], t=t)


@shape(r"หน้าโปร(?!พื้นเรียบ)", "หน้าโปร แผ่นพับลอนตามยาว")
def front_board(ask: Ask) -> Built:
    if "ประกอบ" in ask.text:
        return board_bar(ask)
    t = ask.t(2)
    usual = 800.0 if "คอกสูง" in ask.text else 400.0 if "คอกเตี้ย" in ask.text else 600.0
    height = ask.size("สูง", usual, 350, 1100)
    ask.guess("กว้าง", 1720)
    ribs = max(1, round(height / 200) - 1)
    ask.assumed.append(f"จำนวนลอน {ribs} ลอน")
    widths, angles = corrugated(height, ribs, 22, 62, t, 50, edge=[(25, 90)], edge2=[(40, 90), (15, 90)])
    return Built([(profile(widths, angles, 1720, t), "steel")], t=t)


@shape(r"ประกอบหน้าโปร", "เหล็กประกอบหน้าโปร เหล็กพับรูปตัวยู")
def board_bar(ask: Ask) -> Built:
    t = ask.t(2.5)
    ask.guess("ยาว × หน้าตัด", 1050, 80, 30)
    cuts = [(1, slot(16, 8, -505, y)) for y in (-20, 20)]
    return Built([(profile([30, 80, 30], 90, 1050, t, cuts=cuts, ends=(16, 0)), "steel")], t=t)


@shape(r"หน้าโปรพื้นเรียบ", "หน้าโปรพื้นเรียบ แผ่นเรียบพับขอบ")
def flat_board(ask: Ask) -> Built:
    t = ask.t(2)
    height = ask.size("สูง", 500, 350, 1100)
    ask.guess("กว้าง", 1830)
    return Built([(profile([30, height, 22], [90, 90], 1830, t), "steel")], t=t)


@shape(r"\d?ราว(บน)?(ฝา)?(ข้าง|ท้าย)|ราวบน\d|^\d\S*ราว(?!.*(ฉาก|เสา))|ราวติดป้าย", "โครงราวเหล็กกล่องเชื่อมมุม 45°")
def rails(ask: Ask) -> Built:
    if "ฉาก" in ask.text:
        return rail_angle(ask)
    count = int(m.group(1)) if (m := re.search(r"(\d)ราว", ask.text)) else 3
    gate = "ท้าย" in ask.text
    length = ask.size("ยาว", 1690 if gate else 2090, 1300, 2400)
    wide = {1: 75.0, 2: 215.0, 3: 380.0}.get(count, 480.0)
    ask.guess("กว้างรวม", wide)
    ask.assumed.append("เหล็กกล่อง 3 × 1½ นิ้ว หนา 2 มม.")
    mesh = box_frame(length, wide, 75, 38, 2, across=1 if count > 1 else 0, along=max(0, count - 2)) if count > 1 else box_tube(length, 75, 38, 2)
    return Built([(mesh, "steel")], t=2)


@shape(r"^(?!.*(ฉาก|ตะขอ|กรอบ|หู|กระดูก|กล่อง|เสา)).*ฝา(ข้าง|ท้าย)", "ฝากระบะ แผ่นพับลอนตามยาว ขอบพับกล่อง")
def gate(ask: Ask) -> Built:
    t = ask.t(2.5)
    side = "ฝาข้าง" in ask.text
    if ask.flat_bed:
        length = ask.size("ยาว", 2580 if side else 1860, 1400, 2700)
        ask.guess("สูง", 340)
        widths, angles = corrugated(340, 2, 24, 70, t, 55, edge=[(24, 90), (12, 90)])
        return Built([(profile(widths, angles, length, t), "steel")], "ฝากระบะพื้นเรียบ แผ่นพับลอน", t)
    length = ask.size("ยาว", 2090 if side else 1610, 1500, 2300)
    ask.guess("สูง", 400)
    widths, angles = corrugated(400, 2, 26, 60, t, 58, edge=[(38, 90), (26, 90)])
    return Built([(profile(widths, angles, length, t), "steel")], t=t)


@shape(r"^พื้น", "พื้นกระบะ เหล็กแผ่นเรียบ")
def floor(ask: Ask) -> Built:
    t = ask.t(3)
    length = ask.size("ยาว", 2300 if "champ" in ask.text else 2400, 1900, 2900)
    wide = 1830.0 if ask.flat_bed else 1500.0
    ask.guess("กว้าง", wide)
    return Built([(bar(length, wide, t), "mill")], t=t)


@shape(r"บังอาย", "บังอาย แผ่นพับมุมเฉียง", sided=True)
def side_guard(ask: Ask) -> Built:
    t = ask.t(2.5)
    height = ask.size("ยาว", 800, 350, 1000)
    ask.guess("กว้าง", 120)
    x, bend = height / 2, height * 0.24
    loop = polygon([(-x, -46), (-x + 40, -60), (x, -60), (x - 34, 60), (-x + 16, 38)], [18, 26, 0, 0, 14])
    return Built([(fold([loop], [((bend, -62), (bend + 22, 62))], t, 28), "steel")], t=t)


@shape(r"บังโคลน", "บังโคลน แผ่นพับโค้งครอบล้อ ปิดข้าง")
def mudguard(ask: Ask) -> Built:
    t = ask.t(2)
    ask.guess("ยาว × กว้าง × สูง", 433, 358, 312)
    cover = profile([200, 260, 200], [-68, -68], 358, t, radius=8).turned("z", 90)
    (x0, y0, z0), (x1, _y, z1) = cover.bbox()
    top = 122.0
    side = plate([polygon([(x0 + 3, z0), (x1 - 3, z0), (top, z1 - t), (-top, z1 - t)], [4, 4, 14, 14])], t).turned("x", 90)
    return Built([(cover, "paint"), (side.moved(dy=y0 + t), "paint")], t=t)


# ---- angles, lugs, hooks --------------------------------------------------------------------------------------------

@shape(r"ฉากราวล่าง", "เหล็กฉากรับราวล่าง", sided=True)
def low_rail_angle(ask: Ask) -> Built:
    t = ask.t(4)
    ask.guess("ยาว × กว้าง × สูง", 140, 50, 45)
    cuts = [(0, slot(20, 12, -48, -4)), (0, [(-71, -26), (-55, -26), (-71, -10)]), (0, [(71, -26), (55, -26), (71, -10)])]
    return Built([(profile([50, 45], 78, 140, t, cuts=cuts, base=0), "mill")], t=t)


@shape(r"ฉาก(ราว|โรบาร์|ไฟท้าย)|เหล็กฉาก(?!\s*[\d.]+\s*(นิ้ว|\"))", "เหล็กฉากพับ เจาะรูยึด", sided=True)
def rail_angle(ask: Ask) -> Built:
    text = ask.text
    t = ask.t(3)
    if "ไฟท้าย" in text:
        length, a, b, n = 340.0, 45.0, 30.0, 3
    elif "โรบาร์" in text:
        length, a, b, n = 1500.0, 62.0, 30.0, 6
    elif "ราวบน" in text:
        length, a, b, n = 1650.0, 40.0, 20.0, 4
    else:
        length, a, b, n = ask.size("ยาว", 2000, 300, 2600), 40.0, 40.0, 5
    ask.guess("หน้าตัด" if text and "ราวข้าง" in text else "ยาว × หน้าตัด", *((a, b) if "ราวข้าง" in text else (length, a, b)))
    cuts = [(1, circle(11, x, 0)) for x in row(-length * 0.43, length * 0.43, n)]
    return Built([(profile([b, a], 90, length, t, cuts=cuts), "mill")], t=t)


@shape(r"เต้า", "เต้ารับ เหล็กพับรูปตัวยูเจาะรู")
def bracket(ask: Ask) -> Built:
    t = ask.t(5)
    number = int(m.group(1)) if (m := re.search(r"(?:เบอร์|เต้า)(\d)", ask.text)) else 1
    high = 90.0 + 18 * (number - 1)
    ask.guess("กว้าง × สูง × ลึก", 90, high, 60)
    mesh = tray(90, 60, t, left=high, right=high, holes=[slot(30, 14)])
    return Built([(mesh, "mill")], t=t)


@shape(r"หูล็อค(ฝาท้าย|ราง)|หูบานพับ", "หูยึด เหล็กพับรูปตัวยูเจาะรูร้อยสลัก", sided=True)
def lock_ear(ask: Ask) -> Built:
    t = ask.t(4)
    ask.guess("กว้าง × ลึก × สูง", 62, 50, 55)
    mesh = profile([55, 62, 55], 90, 50, t, cuts=[(0, circle(18)), (2, circle(18))]).turned("z", 90)
    return Built([(mesh, "mill")], t=t)


@shape(r"หูล็อคตะขอ", "หูล็อคตะขอ แผ่นเหล็กเจาะรู")
def hook_ear(ask: Ask) -> Built:
    t = ask.t(6)
    ask.guess("กว้าง × สูง", 60, 60)
    base = bar(70, 40, t, 6)
    ear = plate([polygon([(-24, 0), (24, 0), (24, 34), (0, 58), (-24, 34)], [0, 0, 16, 22, 16]), circle(16, 0, 32)], t).turned("x", 90)
    return Built([(base, "mill"), (ear.moved(dy=t / 2, dz=t), "mill")], t=t)


@shape(r"ตัวยู", "ตัวยู เหล็กเพลาดัดปลายเกลียว")
def u_bolt(ask: Ask) -> Built:
    ask.guess("กว้าง × สูง", 60, 90)
    ask.assumed.append("เหล็กเพลา 12.7 มม. (½ นิ้ว)")
    body = tube([(-90, -24, 0), (0, -24, 0), (0, 24, 0), (-90, 24, 0)], 12.7, bend_radius=23)
    nuts = [nut(12).aimed((-78, y, 0), (-88, y, 0)) for y in (-24, 24)]
    return Built([(body, "steel"), *((n, "zinc") for n in nuts)])


@shape(r"ตะขอบานสวิง|ตะขอเกี่ยวผ้าใบ|ตะขอผ้าใบ", "ตะขอเหล็กเพลาดัด")
def rod_hook(ask: Ask) -> Built:
    if "ผ้าใบ" in ask.text:
        ask.guess("ขา", 95, 88)
        rod = tube([(0, 0, 0), (0, 95, 0), (88, 95, 0)], 16, bend_radius=28)
        ball = lathe([(13 * math.sin(math.pi * i / 16), -13 * math.cos(math.pi * i / 16)) for i in range(17)], 32)
        return Built([(rod.joined(ball.moved(96, 95, 0)), "steel")])
    ask.guess("ยาว", 220)
    ask.assumed.append("เหล็กเพลา 12.7 มม. (½ นิ้ว) ปลายหนึ่งเป็นห่วง อีกปลายเป็นตะขอ")
    eye = [(-110 + 20 * math.cos(a), 20 * math.sin(a), 0) for a in (math.tau * i / 28 for i in range(28))]
    hook = tube([(-90, 0, 0), (96, 0, 0), (96, 42, 0)], 12.7, bend_radius=16)
    return Built([(tube(eye, 12.7, bend_radius=0, closed=True), "steel"), (hook, "steel")])


@shape(r"ตะขอเกี่ยวฝาข้าง", "ตะขอเกี่ยวฝาข้าง แผ่นบากตะขอพับฉาก")
def side_hook(ask: Ask) -> Built:
    t = ask.t(5)
    ask.guess("ยาว × กว้าง", 150, 58)
    loop = polygon([(-60, -29), (0, -29), (90, -29), (90, 5), (60, 29), (-52, 29), (-60, 14)], [6, 0, 14, 10, 8, 5, 5])
    shape_ = outline([loop], [slot(46, 20, -58, -6), circle(20, -36, -2)])
    return Built([(fold(shape_, [((-8, -30), (-8, 30))], t, 75), "steel")], t=t)


@shape(r"ตะขอเกี่ยวฝาท้าย", "ตะขอเกี่ยวฝาท้าย แผ่นเหล็กบากร่อง")
def tail_hook(ask: Ask) -> Built:
    t = ask.t(9)
    ask.guess("กว้าง × สูง", 70, 85)
    loop = polygon([(-35, -42), (35, -42), (35, 42), (-12, 42), (-35, 18)], 4)
    return Built([(plate(outline([loop], [slot(60, 20, 28, 16)]), t), "mill")], t=t)


@shape(r"ปากนกแก้ว", "กรอบปากนกแก้ว แผ่นเหล็กบากครึ่งวงกลม", sided=True)
def latch_frame(ask: Ask) -> Built:
    t = ask.t(3)
    ask.guess("ยาว × กว้าง", 160, 30)
    cut = slot(34, 18, 0, 16, 90)
    if "เหลี่ยม" in ask.text:
        return Built([(profile([20, 130, 20], 90, 30, t, cuts=[(1, [(y, x) for x, y in cut])]).turned("z", 90), "steel")], t=t)
    return Built([(plate(outline([rect(160, 30, 1)], [cut]), t), "steel")], t=t)


@shape(r"หูบน.*ใน", "หูบนตัวใน แผ่นเหล็กเชื่อมบู๊ช")
def inner_ear(ask: Ask) -> Built:
    t = ask.t(9)
    ask.guess("กว้าง", 170)
    arm = polygon([(-30, 30), (30, 30), (95, -10), (110, -95), (84, -95), (62, -34), (0, -30), (-34, -6)], [24, 24, 40, 6, 6, 24, 12, 14])
    return _with_bush(outline([arm], [circle(40)]), t, 48, 26, 34)


@shape(r"หูบน", "หูบนตัวนอก แผ่นเหล็กเจาะรู", sided=True)
def outer_ear(ask: Ask) -> Built:
    t = ask.t(9)
    ask.guess("กว้าง × สูง", 170, 170)
    loop = polygon([(-85, 40), (-60, 80), (60, 85), (60, 62), (40, -20), (30, -85), (4, -60)], [30, 30, 4, 4, 0, 4, 10])
    return Built([(plate([loop, circle(40, -34, 40)], t), "mill")], t=t)


def _with_bush(loops: list, t: float, d: float, inner: float, high: float, x: float = 0.0, y: float = 0.0) -> Built:
    bush = lathe([(inner / 2, 0), (d / 2 - 1.5, 0), (d / 2, 1.5), (d / 2, high - 1.5), (d / 2 - 1.5, high), (inner / 2, high)], 48)
    return Built([(plate(loops, t), "mill"), (bush.moved(x, y, 0), "machined"), (weld_ring(d, 6, t).moved(x, y, 0), "weld")], t=t)


@shape(r"^หูช้าง", "หูช้าง แผ่นเหล็กเชื่อมบู๊ช", sided=True)
def elephant_ear(ask: Ask) -> Built:
    t = ask.t(9)
    ask.guess("กว้าง × สูง", 190, 170)
    loop = polygon([(-95, -20), (-20, -85), (60, -60), (95, 40), (30, 85), (-60, 70)], [10, 12, 8, 24, 30, 12])
    return _with_bush(outline([loop], [circle(50, 34, 34)]), t, 58, 38.5, 45, 34, 34)


@shape(r"บู๊ช", "บู๊ช เหล็กกลึง")
def bush(ask: Ask) -> Built:
    found = re.search(r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)", ask.name)
    if found:
        d, high = float(found.group(1)), float(found.group(2))
        ask.read.append(f"วัดนอก {d:g} ยาว {high:g} มม.")
    else:
        d, high = (48.0, 34.0) if "หูบน" in ask.text else (57.3, 45.0)
        ask.guess("วัดนอก × ยาว", d, high)
    inner = 26.0 if d < 50 else 38.5
    ask.guess("รูใน", inner)
    c = 1.5
    mesh = lathe([(inner / 2 + c, 0), (d / 2 - c, 0), (d / 2, c), (d / 2, high - c), (d / 2 - c, high), (inner / 2 + c, high),
                  (inner / 2, high - c), (inner / 2, c)], 64)
    return Built([(mesh, "machined")])


@shape(r"บานพับ", "บานพับเหล็กสองใบพร้อมสลัก")
def hinge(ask: Ask) -> Built:
    long = "ยาว" in ask.text
    ask.guess("กว้าง × สูง", 100, 95)
    t, z = 4.0, 2.0
    far = 90.0 if long else 52.0
    a = plate([polygon([(-50, 4), (50, 4), (50, 52), (-50, 52)], [0, 0, 14, 14])], t).moved(dz=z)
    b = plate([polygon([(-50, -4), (-50, -far), (50, -far), (50, -4)], [0, 14, 14, 0])], t).moved(dz=z)

    def knuckle(x0: float, x1: float, side: int) -> Mesh:
        ring = lathe([(5, x0), (9.5, x0), (9.5, x1), (5, x1)], 36).turned("y", 90).moved(dz=9.5)
        tab = plate([rect(x1 - x0, 9, 0, (x0 + x1) / 2, side * 7)], t).moved(dz=z)
        return ring.joined(tab)

    pin = lathe([(0, -60), (4, -60), (4.8, -58), (4.8, 58), (3.5, 61), (0, 61)], 24).turned("y", 90).moved(dz=9.5)
    leaves = [a, b, knuckle(-50, -22, 1), knuckle(22, 50, 1), knuckle(-21.5, 21.5, -1)]
    return Built([*((m, "olive") for m in leaves), (pin, "zinc")], t=t)


@shape(r"ปะกับ", "ปะกับเพลา ประกบสองชิ้นพร้อมน็อต")
def clamp(ask: Ask) -> Built:
    ask.guess("กว้าง × สูง × หนา", 130, 75, 45)
    half = polygon([(-65, 0), (-19.5, 0), *[(-19.5 * math.cos(a), 19.5 * math.sin(a)) for a in (math.pi * i / 14 for i in range(1, 14))],
                    (19.5, 0), (65, 0), (65, 24), (34, 24), (20, 40), (-20, 40), (-34, 24), (-65, 24)])
    low = [(x, -y if y < 22 else -28) for x, y in half if not (y > 24)]
    top = plate([half], 45).turned("x", 90)
    bottom = plate([low], 45).turned("x", 90)
    screws = [bolt(12, 50).moved(x, -22.5, 24) for x in (-48.0, 48.0)]
    return Built([(top, "mill"), (bottom.moved(dz=-1), "primer"), *((s, "zinc") for s in screws)])


@shape(r"กรอบป้ายทะเบียน|แผ่นป้ายทะเบียน", "กรอบป้ายทะเบียน แผ่นเหล็กพร้อมหูยึด")
def number_plate(ask: Ask) -> Built:
    t = ask.t(2)
    ask.guess("กว้าง × สูง", 350, 160)
    holes = [slot(24, 7, x, 0) for x in (-75.0, 75.0)]
    tabs = [plate([rect(70, 34, 3, x, 100), slot(18, 9, x, 100), circle(6, x - 24, 100), circle(6, x + 24, 100)], 3) for x in (-120.0, 60.0)]
    return Built([(plate([rect(350, 160, 2), *holes], t), "mill"), *((m, "mill") for m in tabs)], t=t)


@shape(r"รับลูกยาง", "ตัวรับลูกยางรางรถไฟ เหล็กพับรูปตัวยูบากร่อง")
def rubber_seat(ask: Ask) -> Built:
    t = ask.t(4)
    ask.guess("ยาว × กว้าง", 220, 100)
    return Built([(rail(220, 100, 40, t, [rect(12, 62, 2, 40, 0), rect(46, 10, 2, 68, 0)]), "mill")], t=t)


@shape(r"แผ่นรองราง", "แผ่นรองราง แผ่นเหล็กเจาะรู")
def rail_plate(ask: Ask) -> Built:
    t = ask.t(5)
    ask.guess("ยาว × กว้าง", 150, 50)
    return Built([(plate([rect(150, 50, 2), circle(13, -52, 0), circle(13, 52, 0)], t), "mill")], t=t)


@shape(r"กล่องปิดท้าย|กล่องฝาท้าย", "เหล็กกล่องปิดท้าย ปลายตัดเฉียง มีช่องบานพับ")
def tail_box(ask: Ask) -> Built:
    t = ask.t(2.5)
    length, w, h = 1640.0, 76.0, 38.0
    ask.guess("ยาว × หน้าตัด", length, w, h)
    windows = [(2, rect(50, w + 4, 2, length * k, 0)) for k in (-0.36, 0.06)]
    # one strip folded round, its seam in the middle of the lower side
    widths = [w / 2, h, w, h, w / 2 - 0.4]
    ends = tuple(((w / 2, w), (w, w), (w, 0), (0, 0), (0, w / 2)) for _ in range(2))
    mesh = profile(widths, 90, length, t, radius=t * 0.8, cuts=windows, ends=ends)
    return Built([(mesh.turned("x", 180), "mill")], t=t)


@shape(r"ปิดเหล็กกล่อง", "แผ่นปิดปลายเหล็กกล่อง")
def box_cap(ask: Ask) -> Built:
    t = ask.t(3)
    length = 160.0 if "ยาว" in ask.text else 76.0
    ask.guess("ยาว × กว้าง", length, 38)
    return Built([(bar(length, 38, t, 1), "mill")], t=t)


@shape(r"กล่องเครื่องมือ", "กล่องเครื่องมือ ฝาเปิดหน้า พร้อมตัวล็อค")
def tool_box(ask: Ask) -> Built:
    bright = "สแตน" in ask.text
    skin = "stainless" if bright else "checker"
    t = ask.t(1.5)
    w, d, h = 600.0, 350.0, 350.0
    ask.guess("ยาว × ลึก × สูง", w, d, h)
    if not bright:
        ask.assumed.append("อลูมิเนียมลายตีนเป็ด")
    body = tray(w, h, t, left=d - 26, right=d - 26, front=d - 26, back=d - 26).turned("x", 90)
    (_x, _y0, _z), (_x1, y1, _z1) = body.bbox()
    lid = tray(w + 6, h + 6, t, left=24, right=24, front=24, back=24).turned("x", -90)
    lid = lid.moved(dz=0) if lid.bbox()[1][1] > 0 else lid
    front = body.bbox()[0][1]
    parts = [(body, skin), (lid.moved(dy=front - 24 - lid.bbox()[0][1] - 1), skin)]
    face = front - 25
    for x in (-w * 0.28, w * 0.28):  # latches below, hinges above
        parts.append((bar(38, 62, 3, 6).turned("x", 90).moved(x, face, -h / 2 + 34), "zinc"))
        parts.append((tube([(x - 13, face - 9, -h / 2 + 22), (x - 13, face - 9, -h / 2 + 54), (x + 13, face - 9, -h / 2 + 54),
                            (x + 13, face - 9, -h / 2 + 22)], 6, bend_radius=8), "zinc"))
        parts.append((tube([(x - 40, front - 10, h / 2 + 6), (x + 40, front - 10, h / 2 + 6)], 10), "zinc"))
    lock = lathe([(0, 0), (13, 0), (13, 5), (10, 8), (0, 8)], 36).turned("x", 90).moved(0, face, -h / 2 + 60)
    return Built([*parts, (lock, "zinc")], t=t, material="SUS304" if bright else "AL")


@shape(r"ราวล่าง", "ราวล่าง ท่อเหล็กดัด", sided=True)
def low_rail(ask: Ask) -> Built:
    ask.guess("ยาว × ยื่น", 900, 260)
    path = [(-320, -220, 0), (-450, 0, 0), (330, 0, 0), (450, -260, 0)]
    stub = [tube([(x, -2, 0), (x - 20, -230, 0)], 34, 2.3) for x in (-60.0,)]
    return Built([(tube(path, 34, 2.3, bend_radius=90), "steel"), *((m, "steel") for m in stub)], t=2.3)


@shape(r"ราวบน", "ราวบน ท่อเหล็กดัดปลาย พร้อมขาสั้น")
def top_rail(ask: Ask) -> Built:
    length = ask.size("ยาว", 1650, 1200, 2400)
    ask.assumed.append("ท่อเหล็ก 1½ นิ้ว หนา 2.3 มม.")
    x = length / 2
    body = tube([(-x + 60, -95, 0), (-x, 0, 0), (x, 0, 0), (x - 60, -95, 0)], 48, 2.3, bend_radius=90)
    stubs = [tube([(p, -20, 0), (p, -66, 0)], 34, 2.3) for p in (-length * 0.27, 0.0, length * 0.27)]
    return Built([(body, "steel"), *((s, "steel") for s in stubs)], t=2.3)


# ---- hardware -------------------------------------------------------------------------------------------------------

def _metric(ask: Ask, default: float = 12.0) -> tuple[float, float]:
    """(d, length) of M12x50, 1/2x2นิ้ว, 12x50."""
    m = re.search(r"m?\s*(\d+(?:\.\d+)?)\s*(?:มม\.?|mm)?\s*[x×*]\s*(\d+(?:\.\d+)?)", ask.name, re.I)
    if m and 3 <= float(m.group(1)) <= 36 and 6 <= float(m.group(2)) <= 300:
        ask.read.append(f"M{float(m.group(1)):g} × {float(m.group(2)):g} มม.")
        return float(m.group(1)), float(m.group(2))
    m = re.search(r"m\s*(\d+)", ask.name, re.I)
    if m and 3 <= int(m.group(1)) <= 36:
        ask.read.append(f"M{m.group(1)}")
        return float(m.group(1)), 4.0 * float(m.group(1))
    ask.guess("ขนาดเกลียว", default)
    return default, default * 4


@shape(r"แหวน(อีแปะ|สปริง|รอง|เรียบ)|^แหวน", "แหวนรอง")
def ring(ask: Ask) -> Built:
    d, _l = _metric(ask)
    return Built([(washer(d, spring="สปริง" in ask.text), "zinc")])


@shape(r"สกรู|โบลท์|โบลต์|bolt|น็อตตัวผู้|น็อตหัว", "สลักเกลียวหัวหกเหลี่ยม")
def screw(ask: Ask) -> Built:
    d, length = _metric(ask)
    return Built([(bolt(d, length).turned("x", 90), "zinc")])


@shape(r"น็อต|หัวน็อต", "น็อตหกเหลี่ยม")
def hex_nut(ask: Ask) -> Built:
    d, _l = _metric(ask)
    return Built([(nut(d), "zinc")])


# ---- raw material ---------------------------------------------------------------------------------------------------

_FRACTION = r"(\d+)[ .]?(\d)/(\d)|(\d+)/(\d+)|(\d+(?:\.\d+)?)"


def _inches(text: str) -> list[float]:
    """The numbers of a trade size: 1.1/2 = 1 1/2 = 1.5, 5/8, 2."""
    out = []
    for m in re.finditer(_FRACTION, text):
        if m.group(1):
            out.append(int(m.group(1)) + int(m.group(2)) / int(m.group(3)))
        elif m.group(4):
            out.append(int(m.group(4)) / max(1, int(m.group(5))))
        else:
            out.append(float(m.group(6)))
    return out


def _inch_and_eighths(name: str) -> float:
    """1นิ้ว 2 หุน = 31.75 mm, else 0."""
    m = re.search(r"(\d)\s*นิ้ว\s*(\d)\s*หุน", name)
    return (int(m.group(1)) + int(m.group(2)) / 8) * INCH if m else 0.0


def _thick(ask: Ask, usual: float) -> float:
    """The thickness of a bar or a sheet: หนา 3.2, 2.3มม., x2มม., #10."""
    if ask.thickness:
        return ask.t(usual)
    m = (re.search(r"หนา\s*(\d+(?:\.\d+)?)", ask.name) or re.search(r"(\d+(?:\.\d+)?)\s*(?:มม|มิล|mm)", ask.name, re.I)
         or re.search(r"(?:ตีนเป็ด|ตีนไก่)\s*(\d(?:\.\d)?)(?![\d]*\s*[xX*])", ask.name))
    if m and 0.3 <= float(m.group(1)) <= 60:
        ask.read.append(f"หนา {float(m.group(1)):g} มม.")
        return float(m.group(1))
    ask.assumed.append(f"ความหนา {usual:g} มม.")
    return usual


def _finish(ask: Ask, plain_steel: str = "mill") -> str:
    text = ask.text
    if "ตีน" in text or "ลาย" in text:
        return "checker"
    return ("stainless" if "สแตน" in text else "alu" if "อลู" in text else "zinc" if "ชุบ" in text or "ประปา" in text else plain_steel)


def _sample(ask: Ask, length: float) -> float:
    ask.assumed.append(f"แสดงท่อนตัวอย่างยาว {length / 10:g} ซม. (ของจริงเป็นเส้นยาว)")
    return length


@shape(r"^ตะแกรง|เจาะรู.*รู\d", "แผ่นตะแกรงเจาะรู", raw=True)
def mesh_sheet(ask: Ask) -> Built:
    m = re.search(r"รู\s*(\d+(?:\.\d+)?)", ask.name[max(0, ask.name.rfind("รู")):])
    d = float(m.group(1)) if m and 1 <= float(m.group(1)) <= 40 else 3.0
    t = 0.7 if "0.7" in ask.name else ask.t(1.2)
    pitch = d * 1.7
    n, k = 16, 13
    ask.assumed.append(f"แสดงชิ้นตัวอย่างขยายให้เห็นรู {d:g} มม. (แผ่นจริง 4 × 8 ฟุต)")
    holes = [circle(d, (i - (n - 1) / 2 + (j % 2) / 2 - 0.25) * pitch, (j - (k - 1) / 2) * pitch * 0.87) for i in range(n) for j in range(k)]
    return Built([(plate([rect(n * pitch + 6, k * pitch * 0.87 + 6), *holes], t), _finish(ask, "steel"))], t=t)


@shape(r"แผ่น(ดำ|อลู|สแตน|เหล็ก|ลาย|ตีน|ขาว|ซิ้งค์)|เหล็กแผ่น|เพลท", "โลหะแผ่น", raw=True)
def sheet(ask: Ask) -> Built:
    t = _thick(ask, 3)
    text = re.sub(r"\([^)]*\)$", "", ask.name)
    size = (2440.0, 1219.0)
    known = {4: 1219.0, 5: 1524.0, 8: 2440.0, 10: 3050.0}
    m = re.search(r"(\d{4})\s*[xX×*]\s*(\d{4})", ask.name) or re.search(r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)", text)
    if m:
        a, b = sorted(known.get(v, v if v > 300 else v * 304.8) for v in (float(m.group(1)), float(m.group(2))))
        if a >= 900 and b <= 6200:
            size = (b, a)
            ask.read.append(f"แผ่น {_mm(a)} × {_mm(b)}")
    if size == (2440.0, 1219.0) and not m:
        ask.guess("แผ่น", 1219, 2440)
    return Built([(bar(*size, t), _finish(ask))], t=t)


def _mm(v: float) -> str:
    return f"{v:g} มม."


@shape(r"แฟลตบาร์|เหล็กแบน(?!.*กล่อง)|flatbar", "เหล็กแบน (แฟลตบาร์)", raw=True)
def flat_bar(ask: Ask) -> Built:
    m = re.search(r"(?:" + _FRACTION + r")\s*นิ้ว\s*(1/2|1/4)?", ask.name)
    wide = (_inches(m.group(0))[0] if m else 2) * INCH
    if m and m.group(7):
        wide = (float(m.group(6) or 0) + _inches(m.group(7))[0]) * INCH
    if told := re.search(r"\((\d+)\s*มม", ask.name):
        wide = float(told.group(1))
    found = re.findall(r"(\d+(?:\.\d+)?)\s*มม", ask.name)
    t = ask.thickness or (float(found[-1]) if found else 6.0)
    ask.read.append(f"กว้าง {wide:.0f} หนา {t:g} มม.")
    return Built([(bar(_sample(ask, 500), wide, t, min(1.0, t / 4)), "mill")], t=t)


@shape(r"เพลา", "เหล็กเพลากลม", raw=True)
def shaft(ask: Ask) -> Built:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:มม|มิล)", ask.name)
    inch = re.search(r"เพลา\S*?\s*((?:" + _FRACTION + r"))", ask.name)
    if m and float(m.group(1)) > 5:
        d = float(m.group(1))
    elif eighths := _inch_and_eighths(ask.name):
        d = eighths
    elif "หุน" in ask.text and (h := re.search(r"(\d)\s*หุน", ask.name)) and "นิ้ว" not in ask.name[:h.start()]:
        d = int(h.group(1)) * INCH / 8
    else:
        d = (_inches(inch.group(1))[0] if inch else 1) * INCH
        extra = re.search(r"นิ้ว\s*(\d)/(\d)", ask.name) or re.search(r"(\d+)\s+1/4", ask.name)
        if extra and "นิ้ว" in extra.group(0):
            d += int(extra.group(1)) / int(extra.group(2)) * INCH
    ask.read.append(f"โต {d:.4g} มม.")
    c, length = min(1.5, d / 12), _sample(ask, 400)
    r = d / 2
    return Built([(lathe([(0, 0), (r - c, 0), (r, c), (r, length - c), (r - c, length), (0, length)], 56).turned("y", 90), "steel")])


_PIPE_OD = {0.5: 21.3, 0.75: 26.7, 1.0: 33.7, 1.25: 42.4, 1.5: 48.3, 2.0: 60.3, 2.5: 73.0, 3.0: 88.9, 4.0: 114.3}


@shape(r"(?!.*(เหลี่ยม|กล่อง|แบน))(ท่อ|แป๊บ)", "ท่อกลม", raw=True)
def pipe(ask: Ask) -> Built:
    od = re.search(r"(?:od|วัดนอก)\s*(\d+(?:\.\d+)?)", ask.name, re.I)
    if od:
        d = float(od.group(1))
    else:
        text = re.sub(r"\D*304", "", ask.name)
        numbers = [v for v in _inches(text) if v in _PIPE_OD]
        d = _inch_and_eighths(ask.name) or (_PIPE_OD[numbers[0]] if numbers else 48.3)
        if "สแตน" in ask.text and numbers:
            d = numbers[0] * INCH
    ask.read.append(f"วัดนอก {d:g} มม.")
    m = re.search(r"หนา\s*(\d+(?:\.\d+)?)", ask.name) or re.search(r"(\d+(?:\.\d+)?)\s*(?:มม|mm)", ask.name, re.I)
    inner = re.search(r"(?:id|รูใน)\s*(\d+(?:\.\d+)?)", ask.name, re.I)
    if inner and 0.4 * d < float(inner.group(1)) < d - 1:
        m = None
        ask.thickness = round((d - float(inner.group(1))) / 2, 2)
    wall = ask.thickness or (float(m.group(1)) if m and 0.8 <= float(m.group(1)) <= 8 else 3.2 if "หนา" in ask.text else 2.3)
    ask.read.append(f"ผนังหนา {wall:g} มม.")
    return Built([(tube([(0, 0, 0), (_sample(ask, 500), 0, 0)], d, wall), _finish(ask))], t=wall)


@shape(r"เหล็กกล่อง|กล่องท่อ|ท่อเหลี่ยม|ท่อแบน", "เหล็กกล่อง", raw=True)
def raw_box(ask: Ask) -> Built:
    mm = re.search(r"(\d+)\s*mm\s*\*\s*(\d+)\s*mm", ask.name)
    size = re.search(r"(" + _FRACTION + r")[\"นิ้่ว\s]*[xX*×][ ]?(\d+(?:[ .-]?\d/\d)?)", ask.name)
    if mm:
        a, b = float(mm.group(1)), float(mm.group(2))
    elif size:
        a = _inches(size.group(1))[0] * INCH
        b = _inches(size.group(size.lastindex).replace("-", " "))[0] * INCH
    else:
        a, b = 50.0, 25.0
        ask.guess("หน้าตัด", a, b)
    b, a = sorted((a, b))
    ask.read.append(f"หน้าตัด {a:.0f} × {b:.0f} มม.")
    walls = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", ask.name[size.end() if size else 0:])]
    wall = ask.thickness or next((v for v in walls if 1 <= v <= 9), 2.0)
    ask.read.append(f"หนา {wall:g} มม.")
    return Built([(box_tube(_sample(ask, 500), a, b, wall), _finish(ask))], t=wall)


@shape(r"เหล็กสี่เหลี่ยม", "เหล็กเส้นสี่เหลี่ยมตัน", raw=True)
def square_bar(ask: Ask) -> Built:
    found = re.search(r"\((\d+)\s*x\s*(\d+)\)", ask.name) or re.search(r"(\d+)\s*(?:มม\.?)?\s*x\s*(\d+)\s*มม", ask.name)
    a, b = (float(found.group(1)), float(found.group(2))) if found else (15.9, 15.9)
    ask.read.append(f"หน้าตัด {a:g} × {b:g} มม.")
    return Built([(plate([rect(_sample(ask, 300), a)], b), "mill")])


@shape(r"รางรถไฟ", "เหล็กรางรถไฟ", raw=True)
def rail_bar(ask: Ask) -> Built:
    s = [(-25, 0), (25, 0), (25, 4), (6, 8), (6, 17), (12, 20), (12, 25), (-12, 25), (-12, 20), (-6, 17), (-6, 8), (-25, 4)]
    return Built([(plate([s], _sample(ask, 400)).turned("x", 90).turned("z", 90), "mill")])


@shape(r"รางพับ|รางน้ำ|รางwf|รางซี", "เหล็กรางรูปตัวยู", raw=True)
def raw_channel(ask: Ask) -> Built:
    if "wf" in ask.text:
        h, b, tw, tf = 100.0, 50.0, 5.0, 7.0
        i = [(-b / 2, 0), (b / 2, 0), (b / 2, tf), (tw / 2, tf), (tw / 2, h - tf), (b / 2, h - tf), (b / 2, h), (-b / 2, h),
             (-b / 2, h - tf), (-tw / 2, h - tf), (-tw / 2, tf), (-b / 2, tf)]
        return Built([(plate([i], _sample(ask, 500)).turned("x", 90).turned("z", 90), "mill")], "เหล็กไวด์แฟรงก์ (WF)", tw)
    m = re.search(r"(\d)\s*(?:\"|นิ้ว)", ask.name)
    web = (int(m.group(1)) if m else 4) * INCH
    t = _thick(ask, 4.5)
    ask.read.append(f"กว้าง {web:.0f} มม.")
    return Built([(rail(_sample(ask, 500), web, web * 0.45, t, up=True), "mill")], t=t)


@shape(r"เหล็กฉาก", "เหล็กฉาก", raw=True)
def raw_angle(ask: Ask) -> Built:
    m = re.search(r"(\d(?:\.\d+)?)\s*(?:\"|นิ้ว)", ask.name)
    leg = (float(m.group(1)) if m else 2) * INCH
    t = _thick(ask, 5)
    ask.read.append(f"ขา {leg:.0f} × {leg:.0f} มม.")
    return Built([(profile([leg, leg], 90, _sample(ask, 500), t), "mill")], t=t)

