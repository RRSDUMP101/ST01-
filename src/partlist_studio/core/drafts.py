"""ลำดับร่างของสินค้าที่โปรแกรมไม่เคยเห็น: a first order of assembly for a body that is none of those RRS has steps for.

Every body on a truck is put together in the same way: the frame, what lies across it, the floor, what stands on it, what
closes it, and then the doors, their hinges, the machinery, the lamps. What a part is, its name says (Thai says it first,
English last), or the unit it was drawn in, or - when the designer left 'Part12' - its shape and where it lies. The order is
a draft, and says so: RRS changes it once, and the program keeps it with the product.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from . import assembly3d as a3
from .assembly3d import AssemblyModel, Part3D, Step

JIG, UP, ON = "งานบนจิ๊ก", "ขึ้นรถ", "งานประกอบ"
DRAFT = "ร่างโดยโปรแกรมจากชื่อและรูปทรงของชิ้น – รอ RRS ยืนยันลำดับ"


@dataclass(frozen=True)
class Role:
    key: str
    group: str  # what the technician reads
    title: str
    detail: str
    check: str
    tools: str
    phase: str
    look: str  # of steel that nobody painted in the drawing
    words: tuple[str, ...]


ROLES = (
    Role("base", "โครงล่าง", "ประกอบโครงล่าง", "วางคานตามยาวและขายึดบนจิ๊ก ตรวจทแยงมุม แต้มเชื่อม แล้วเชื่อมจริง", "ระยะทแยงมุมสองแนวเท่ากัน · โครงได้ระดับ", "จิ๊ก ฉาก ตลับเมตร เครื่องเชื่อม", JIG, "ดำ",
         ("โครงล่าง", "โครงตัวล่าง", "ซับเฟรม", "แชสซี", "คานแม่", "คานตามยาว", "ขาเต้า", "ขาเต่า", "แท่นยึด", "คันลาก", "subframe", "sub-frame", "sub frame", "chassis", "main beam", "main rail", "long beam", "longitudinal", "drawbar", "mount", "base frame")),
    Role("cross", "คานและโครงพื้น", "ใส่คานและโครงรับพื้น", "วางคานขวางและโครงรับพื้นตามระยะในภาพ ให้หลังคานเสมอกัน แล้วเชื่อม", "หลังคานเสมอกันทุกตัว ระยะห่างตามแบบ", "ฉาก ปากกาจับ เครื่องเชื่อม", JIG, "ดำ",
         ("คาน", "กระดูก", "โครงพื้น", "โครงบน", "โครงตัวบน", "ไม้หมอน", "cross member", "crossmember", "cross-member", "beam", "joist", "bearer", "purlin")),
    Role("floor", "พื้น", "ปูพื้น", "วางแผ่นพื้นบนโครง กดให้แนบ ยึดหรือเชื่อมไล่จากกลางออกขอบ", "พื้นแนบโครง ไม่กระดก รอยต่อเรียบ", "ปากกาจับ เครื่องเชื่อม สว่าน", JIG, "ขาว",
         ("พื้น", "ตีนไก่", "floor", "deck", "checker plate", "tread plate")),
    Role("posts", "เสาและโครงข้าง", "ตั้งเสาและโครง", "ตั้งเสา โครงหัว และราวให้ได้ฉากกับพื้น ค้ำชั่วคราว แล้วยึด", "เสาได้ฉาก · ความสูงเท่ากันทุกมุม", "ฉาก ระดับน้ำ เครื่องเชื่อม", JIG, "ขาว",
         ("เสา", "โครงหัว", "กันหัว", "เขาบน", "คอก", "ราว", "โครงข้าง", "โครง", "ค้ำ", "แก๊ป", "post", "pillar", "headboard", "head board", "rail", "rack", "cage", "stake", "frame", "brace", "gusset", "support")),
    Role("walls", "ผนังและแผ่นปิด", "ใส่ผนังและแผ่นปิด", "วางแผ่นผนังทาบโครง เริ่มจากมุม ยึดให้แนบ แล้วเก็บซีลรอยต่อ", "แผ่นเรียบ รอยต่อปิดสนิท ซีลเต็ม", "ปืนรีเวต สว่าน ปืนยิงซีล", JIG, "ขาว",
         ("ผนัง", "แผง", "แผ่นปิด", "แผ่นข้าง", "ฝาครอบ", "บังอาย", "wall", "panel", "cladding", "sheet", "skin", "cover", "lining")),
    Role("roof", "หลังคา", "ประกอบหลังคา", "ยกโครงหลังคาวางบนเสา ยึด แล้วปิดแผ่นหลังคา", "น้ำไม่ขัง รอยต่อซีลเต็ม", "รอก ปืนรีเวต ปืนยิงซีล", ON, "ขาว", ("หลังคา", "ผ้าใบ", "roof", "canopy", "tarp")),
    Role("doors", "ประตูและฝา", "แขวนประตูและฝา", "แขวนบานตามตำแหน่งในภาพ ปรับร่องรอบบานให้เท่ากันก่อนยึดแน่น", "เปิด–ปิดคล่อง ร่องรอบบานเท่ากัน ล็อกได้", "ประแจ สว่าน ระดับน้ำ", ON, "ขาว",
         ("ประตู", "ฝา", "บาน", "door", "gate", "tailgate", "dropside", "drop side", "flap", "lid", "hatch", "shutter")),
    Role("hardware", "บานพับ กลอน มือจับ", "ใส่บานพับ กลอน และมือจับ", "ยึดบานพับ กลอน หู และตะขอตามรูในแบบ ทาจาระบีจุดหมุน", "กลอนเข้าล็อกสุดทุกตัว ไม่หลวม", "ประแจ สว่าน จาระบี", ON, "ชุบซิงค์",
         ("บานพับ", "กลอน", "มือจับ", "ตะขอ", "หูร้อย", "หูล็อก", "หูเกี่ยว", "ตัวล็อก", "โซ่", "สลัก", "hinge", "latch", "lock", "handle", "hook", "hasp", "chain", "catch", "clasp", "d-ring", "lashing")),
    Role("machine", "ชุดกลไกและเครื่อง", "ติดตั้งชุดกลไกและเครื่อง", "ยกชุดเครื่องเข้าตำแหน่ง ยึดให้ครบทุกจุด ต่อท่อและสาย ทดสอบโดยไม่มีโหลดก่อน", "ไม่รั่ว ไม่มีเสียงผิดปกติ จุดยึดครบ", "รอก ประแจ ประแจวัดแรงบิด", ON, "ดำ",
         ("กระบอก", "ไฮดรอลิก", "ปั๊ม", "มอเตอร์", "วินซ์", "เครน", "คอมเพรสเซอร์", "คอยล์", "เครื่องทำ", "ถังน้ำมัน", "ถังลม", "ถังน้ำ", "ชุดยก", "ลิฟต์", "เพลา", "cylinder", "hydraulic", "pump",
          "motor", "winch", "crane", "hoist", "compressor", "condenser", "evaporator", "reservoir", "tank", "lift", "shaft", "axle", "gear")),
    Role("fittings", "บังโคลน กันชน และอุปกรณ์", "ใส่บังโคลน กันชน และอุปกรณ์", "ยึดบังโคลน กันชน บันได และกล่องเครื่องมือตามตำแหน่งในภาพ", "ห่างยางพอเมื่อบรรทุกเต็ม · ไม่ยื่นเกินแนวตัวถัง", "ประแจ สว่าน", ON, "ดำ",
         ("บังโคลน", "บังโครน", "กันชน", "บันได", "กล่อง", "ล้อ", "ยางอะไหล่", "mudguard", "mud guard", "fender", "bumper", "toolbox", "tool box", "ladder", "step", "wheel", "tyre", "tire", "box")),
    Role("electric", "ไฟ ป้าย สายไฟ", "ติดตั้งไฟ ป้าย และสายไฟ", "ยึดโคมไฟและป้าย เดินสายในท่อ รัดทุก 300 มม. แล้วทดสอบทุกดวง", "ไฟทุกดวงทำงาน สายไม่เสียดสี", "ไขควง คีมย้ำสาย มัลติมิเตอร์", ON, "",
         ("ไฟ", "ป้าย", "สายไฟ", "กล้อง", "เซนเซอร์", "ปลั๊ก", "สะท้อนแสง", "lamp", "light", "license", "licence", "plate holder", "wire", "wiring", "harness", "cable", "camera", "sensor", "reflector", "connector", "sticker", "label")),
)
ORDER = {r.key: n for n, r in enumerate(ROLES)}
UNITS = ("roof", "doors", "machine", "fittings", "electric")  # drawn as a unit of their own: a beam in a door belongs to the door
LEAST_ROLES, LEAST_PARTS = 3, 8
NORM = re.compile(r"(?i)\b(uni|din|iso|jis|ansi|asme|en)[\s_-]*\d{3,5}")  # 'UNI 5931-8.8': a bolt, whatever it is called


def _bolt(name: str) -> bool:
    return bool(a3.FASTENER.search(name) or NORM.search(name))


def role_of_text(text: str) -> str:
    """The key of the role a name speaks of. Thai puts the thing first ('บานพับประตู' is a hinge), English last ('door
    hinge')."""
    low = text.lower()
    thai, latin = [], []
    for role in ROLES:
        for word in role.words:
            if word[0] > "\x7f":
                at = low.find(word)
                if at >= 0 and not (word == "ไฟ" and low[at:at + 4] == "ไฟฟ้") and not (word == "บาน" and low.startswith("บานพับ", at)) and not (word == "ล้อ" and "ล้อม" in low):
                    thai.append((at, -len(word), role.key))
            else:
                for m in re.finditer(rf"(?<![a-z]){re.escape(word)}(?:s|es)?(?![a-z])", low):
                    latin.append((-m.end(), -len(word), role.key))
    return min(thai)[2] if thai else min(latin)[2] if latin else ""


def _by_shape(size: np.ndarray, at: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> str:
    """What a part without a telling name is, by its box: '' when it is too small to say."""
    whole = np.maximum(hi - lo, 1.0)
    order = np.argsort(size)
    small, mid, long = size[order]
    up = (at[2] - lo[2]) / whole[2]  # 0 = at the bottom, 1 = on top
    if mid > 0.22 * min(whole[0], whole[1]) and small < 0.12 * mid:  # a sheet
        if order[0] == 2:
            return "roof" if up > 0.8 and whole[2] > 900 else "floor"
        return "walls"
    if long > 4 * max(mid, 1.0) and long > 0.22 * whole.max():  # a beam
        if order[2] == 2:
            return "posts"
        return "posts" if up > 0.45 and whole[2] > 600 else "base" if order[2] == 0 else "cross"
    return ""


def roles(model: AssemblyModel) -> dict[str, str]:
    """Part id → its role; the parts nothing is known of follow what they lie on."""
    real = [p for p in model.parts if p.group != a3.REF_GROUP and not p.fix]
    if not real:
        return {}
    boxes = {p.id: tuple(np.array(v) for v in p.bounds()) for p in real}
    lo, hi = np.min([b[0] for b in boxes.values()], axis=0), np.max([b[1] for b in boxes.values()], axis=0)
    groups = {p.group for p in real}
    of_group = {g: role_of_text(g) for g in groups} if len(groups) > 1 else {}
    out: dict[str, str] = {}
    loose: list[Part3D] = []
    for p in real:
        name = a3.file_name(p)
        if _bolt(name):
            loose.append(p)
            continue
        own, unit = role_of_text(name), of_group.get(p.group, "")
        if unit in UNITS and own != "hardware":
            own = unit
        a, b = boxes[p.id]
        role = own or unit or _by_shape(b - a, (a + b) / 2, lo, hi)
        if role:
            out[p.id] = role
        else:
            loose.append(p)
    known = [p for p in real if p.id in out]
    if not known:
        return {}
    low, high = np.array([boxes[p.id][0] for p in known]), np.array([boxes[p.id][1] for p in known])
    volume = np.prod(np.maximum(high - low, 1.0), axis=1)
    for p in loose:
        a, b = boxes[p.id]
        gap = np.linalg.norm(np.maximum(0.0, np.maximum(low - b, a - high)), axis=1)
        near = np.flatnonzero(gap <= gap.min() + 3.0)
        # of those it touches: a bolt goes with what is fitted last, a bracket with the smallest thing round it
        bolt = _bolt(a3.file_name(p))
        best = max(near, key=lambda k: ORDER[out[known[k].id]]) if bolt else min(near, key=lambda k: volume[k])
        out[p.id] = out[known[best].id]
    return out


def fits(model: AssemblyModel) -> bool:
    """Is there enough to tell an order from?"""
    real = [p for p in model.parts if p.group != a3.REF_GROUP and not p.fix]
    if len(real) < LEAST_PARTS:
        return False
    return len(set(roles(model).values())) >= LEAST_ROLES


def _rear(model: AssemblyModel, found: dict[str, str]) -> int:
    """Which way the rear is: +1 = at +X, −1 = at −X, 0 = the names do not say."""
    lo, hi = model.bounds([p for p in model.parts if p.id in found])
    mid, votes = (lo[0] + hi[0]) / 2, {}
    for p in model.parts:
        if p.id not in found:
            continue
        name = f"{a3.plain_words(a3.file_name(p))} | {p.group}".lower()  # nine copies of one part have one vote
        rear = bool(re.search(r"ท้าย|หลัง(?!คา)|(?<![a-z])(rear|tail|back)", name))
        front = bool(re.search(r"ด้านหน้า|กันหัว|โครงหัว|หัวเก๋ง|คันลาก|(?<![ก-๙])หน้า|หน้า$|(?<![a-z])(front|headboard|drawbar)", name))
        if rear != front:
            side = (p.centre()[0] - mid) / max(hi[0] - lo[0], 1.0)
            votes.setdefault(name, []).append(side if rear else -side)
    vote = sum(sum(v) / len(v) for v in votes.values())
    return 0 if abs(vote) < 0.3 else 1 if vote > 0 else -1


def apply(model: AssemblyModel, job=None, tidy: bool = True) -> int:
    """Steps, groups and colours by the roles of the parts; the body turned so that its length lies along the vehicle and
    its rear is at the rear. Returns how many parts neither their names nor their units told anything of."""
    from .sequences import look_of, turn_model

    model.parts = [p for p in model.parts if not p.fix]
    found = roles(model)
    real = [p for p in model.parts if p.id in found]
    lo, hi = model.bounds(real)
    if hi[1] - lo[1] > 1.25 * (hi[0] - lo[0]):
        turn_model(model, 1)
    rear = _rear(model, found)
    if rear < 0:
        turn_model(model, 2)
    lo, hi = model.bounds(real)
    used = [r for r in ROLES if r.key in set(found.values())]
    model.steps, step_of = [], {}
    truck = getattr(getattr(job, "product_spec", None), "kind", "tray") != "trailer" and hi[0] - lo[0] > 1200 and hi[1] - lo[1] > 1000
    lifted = False
    for role in used:
        if truck and not lifted and role.phase == ON and model.steps:
            model.steps.append(_lift())
            lifted = True
        model.steps.append(Step(role.title, f"{role.detail}\n({DRAFT})", check=role.check, tools=role.tools, phase=role.phase))
        step_of[role.key] = len(model.steps)
    if truck and not lifted:
        model.steps.append(_lift())
    groups = {p.group for p in real}
    many = len(groups) < 2 or len(groups) > 24 or len(groups) > 0.5 * len(real)  # every part a group of its own, or none at all
    unknown = 0
    names = {r.key: r for r in ROLES}
    for p in real:
        role = names[found[p.id]]
        unknown += not role_of_text(a3.file_name(p)) and not (len(groups) > 1 and role_of_text(p.group)) and not _bolt(a3.file_name(p))
        p.step = step_of[role.key]
        p.file_group = p.file_group or p.group
        if many or p.group in ("", a3.UNSORTED_GROUP):
            p.group = role.group
        p.auto_group = p.group
        p.look = look_of(p)
        if p.look in ("", "เหล็ก") and role.look and _grey(p.color):
            p.look = role.look
    if tidy:
        a3.tidy_names(model, rear=1.0 if rear else 0.0)
    a3.add_vehicle(model, [p for p in real if "ขาเต้า" in p.name and not p.name.startswith("รอง")])
    return unknown


def _lift() -> Step:
    return Step("ยกขึ้นรถ วางบนแท่นยึด และขันสลัก", "ทำความสะอาดหน้าแท่นยึด ยกตัวถังวางให้ตรงแท่นทุกจุดโดยไม่ต้องงัด ใส่สลักครบแล้วขันไล่จากกลางออกหัว–ท้าย\n"
                f"({DRAFT})", warning="ขนาดสลักและแรงขันตามคู่มือของรถรุ่นนั้น", check="นั่งเต็มหน้าแท่นทุกจุด · ช่องห่างหลังเก๋งพอ", tools="เครน/รอก ประแจวัดแรงบิด", phase=UP, no_parts=True)


def _grey(colour: str) -> bool:
    try:
        r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    except (ValueError, IndexError):
        return True
    return max(r, g, b) - min(r, g, b) < 16
