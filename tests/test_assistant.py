"""ผู้ช่วย: the answers to plain Thai questions, and that every step it teaches points at something that is really there."""

import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import ROOT  # noqa: E402

from partlist_studio.core import assistant as brain  # noqa: E402

MOBILE = Path(brain.__file__).parents[1] / "resources" / "mobile" / "js"


@pytest.fixture()
def service(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    from mobile_demo import build_demo

    return build_demo(tmp_path)[1]


@pytest.mark.parametrize("question, key", [
    ("เบิกของยังไง", "issue"), ("อยากเบิกเหล็กไปใช้", "issue"), ("ของมาส่งแล้วต้องทำอะไร", "receive_buy"), ("นับสต๊อก", "count"),
    ("ยอดไม่ตรงทำยังไง", "count"), ("ต่อมือถือยังไง", "phone"), ("เอาแบบ dwg เข้ายังไง", "drawing"), ("เปิดงานใหม่", "job"),
    ("พับเสร็จแล้วบันทึกตรงไหน", "record"), ("พิมพ์สติกเกอร์ qr", "labels"), ("คีย์เข้า express", "express"), ("เครื่องพับเสีย", "problem"),
    ("บันทึกผิดแก้ยังไง", "draft"), ("จัดของให้งาน", "pick"), ("ใครยืนยันใบเบิกได้", "confirm"), ("ให้สิทธิ์มือถือยืนยัน", "right"),
    ("สั่งซื้อเหล็ก", "minmax"), ("ตัดเลเซอร์กี่แผ่น", "laser"), ("ย้ายของไปช่องอื่น", "location"), ("ใช้ที่บ้านได้ไหม", "online"),
    ("ลืมรหัสผ่าน", "users"), ("รับของตาม po", "order"), ("ดูของค้างรับ", "order"), ("นับสต็อกวันนี้", "count"),
    ("ของไม่เคลื่อนไหวมีอะไรบ้าง", "board"), ("ยอดติดลบเกิดจากอะไร", "board"), ("เปิดแดชบอร์ด", "board"), ("ดูรูปชิ้นงาน", "cards"), ("ขยายรูปชิ้นส่วน", "cards"), ("ซูมรูปยังไง", "cards"), ("ค้นหาด้วยเสียง", "voice"),
    ("ใช้คอมหลายเครื่องยังไง", "many_pcs"), ("ตั้งเครื่องหลัก", "many_pcs"), ("เพิ่มคอมอีกเครื่อง", "many_pcs"), ("ข้อมูลสองเครื่องไม่ตรงกัน", "many_pcs"),
    ("ติดต่อเครื่องหลักไม่ได้", "main_pc_off"), ("เครื่องหลักเสียทำยังไง", "main_pc_off"), ("พอร์ต 8443 มีโปรแกรมอื่นใช้อยู่", "port"),
    ("ยกเลิกเอกสารแล้วยอดในใบงาน", "draft"),
])
def test_plain_questions_reach_their_topic(service, question, key):
    for phone in (False, True):
        assert brain.answer(service, question, phone=phone, role="store")["key"] == key


def test_a_request_is_made_on_the_pc(service):
    assert brain.answer(service, "ทำใบขอซื้อ")["key"] == "request" and brain.answer(service, "ทำใบขอซื้อ", phone=True)["say"].endswith("ทำที่คอม")


def test_answers_from_the_data_and_when_it_does_not_know(service):
    stock = brain.answer(service, "เสาหลังขวา 84 เหลือกี่ต้น")
    assert stock["kind"] == "data" and stock["lines"][0]["text"].startswith("RRS-T-022-R-84")
    assert stock["lines"][0]["open"] == {"page": "stock", "find": "RRS-T-022-R-84", "route": "stock/item/RRS-T-022-R-84"}
    assert brain.answer(service, "RRS-A-033 อยู่ไหน")["lines"][0]["text"].startswith("RRS-A-033")
    job = service.state.jobs[0].job_no
    assert brain.answer(service, f"{job} ถึงไหนแล้ว")["open"]["job"] == job
    po = brain.answer(service, "PO6912001 มาหรือยัง")
    assert po["open"]["order"] == "PO6912001" and "เลยกำหนด" in po["say"] and "ค้างรับ 12 จาก 20" in po["lines"][0]["text"]
    assert brain.answer(service, "PO6912001 มาหรือยัง", phone=True, role="store")["kind"] == "data"
    assert "ร้านเหล็กตัวอย่าง" not in str(brain.answer(service, "PO6912001 มาหรือยัง", phone=True, role="station"))  # not for every phone
    assert "สั่งแล้ว 100" in brain.answer(service, "RRS-A-033 เหลือเท่าไหร่")["lines"][0]["sub"]
    today = brain.answer(service, "วันนี้ต้องทำอะไรบ้าง")
    assert today["lines"] and today["lines"][0]["open"]["page"] == "today"
    assert brain.answer(service, "ใช้ไม่เป็นเลย")["kind"] == "start" == brain.answer(service, "")["kind"]
    lost = brain.answer(service, "asdf", page="movements")
    assert lost["kind"] == "none" and "issue" in [m["key"] for m in lost["more"]]


def test_every_component_of_a_screen_is_there():
    """There is no bundler to notice it: a component that is used but not imported leaves the screen empty."""
    for f in MOBILE.rglob("*.js"):
        text = f.read_text(encoding="utf-8")
        known = set(re.findall(r"(?:function|const|class)\s+([A-Z]\w*)", text)) | {"Fragment"}
        for names in re.findall(r"import\s*\{([^}]*)\}", text):
            known |= {n.split(" as ")[-1].strip() for n in names.split(",")}
        known |= {n for row in re.findall(r"const\s*[\[{]([^=]*)[\]}]\s*=", text) for n in re.findall(r"\b[A-Z]\w*", row)}
        used = set(re.findall(r"<\$\{([A-Z]\w*)\}", text))
        assert used <= known, (f.name, used - known)


def test_every_name_in_the_topics_exists():
    keys = set(brain.BY_KEY)
    assert len(keys) == len(brain.TOPICS)
    for t in brain.TOPICS:
        assert set(t.related) <= keys and (t.pc or t.phone)
    for group in (brain.PAGES, brain.PHONE_PAGES):
        assert all(set(topics) <= keys for _say, topics in group.values())
    assert all(set(topics) <= keys for _n, _w, topics in brain.JOBS.values())
    assert all(brain.BY_KEY[k].phone for topics in brain.PHONE_JOBS.values() for k in topics)
    source = "\n".join(p.read_text(encoding="utf-8") for p in MOBILE.rglob("*.js"))
    routes = set(re.findall(r"case '(\w+)'", (MOBILE / "main.js").read_text(encoding="utf-8"))) | {"home"}
    for t in brain.TOPICS:
        for s in t.phone:
            assert not s.route or re.split(r"[/?]", s.route)[0] in routes, (t.key, s.route)
            for name in re.findall(r"[.#]([a-z][\w-]+)", s.find) if s.find.startswith("css:") else [s.find]:
                name = 'td-${' if name.startswith('td-') else name  # one per kind of work
                assert name in source or f'size="{name[4:]}"' in source, (t.key, s.find)


def test_lessons_tick_themselves(service):
    state = service.state
    assert brain.done(service, "job") and brain.done(service, "stock_import")
    state.jobs.clear()
    todo = {t["key"]: t["done"] for t in brain.lessons(service, "plan", {"ticket"})}
    assert todo["ticket"] and not todo["job"] and not todo["drawing"]


@pytest.fixture()
def window(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "cfg"))
    from partlist_studio.ui.main_window import MainWindow
    from partlist_studio.ui.state import AppState

    w = MainWindow(AppState(data_dir=tmp_path / "data"))
    w.resize(1360, 840)
    w.show()
    app.processEvents()
    yield w
    w.state.dirty = False
    w.close()


def test_the_guide_finds_every_button_and_goes_on_when_it_is_pressed(window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton

    panel = window.assistant
    guide = panel.guide
    assert set(brain.PAGES) == set(window.pages)  # every page says what it is for
    lost = []
    for t in brain.TOPICS:
        for step in brain.topic(t.key)["steps"]:
            if step["page"]:
                window.go(step["page"])
            if step["target"] or step["tab"]:
                target, _rect = guide.find(step)
                if target is None:
                    lost.append((t.key, step))
    assert not lost

    panel.welcome()  # the first time
    assert panel.isVisible() and panel._now == "home"
    texts = [b.text() for b in panel.scroll.widget().findChildren(QPushButton)]
    assert any("สโตร์" in t for t in texts)
    panel.set_job("store")
    panel.input.setText("เปิดงานใหม่")
    panel.ask()
    a = panel._now[0]
    assert a["key"] == "job"
    panel.lead(a)
    QApplication.processEvents()
    assert not panel.isVisible() and guide.isVisible() and guide.ring.isVisible()
    assert window.current_page() == "production" and guide._target.text().startswith("+ เปิดงานผลิต")
    assert not guide.geometry().intersects(guide.ring.geometry())
    menu = guide._target.menu()
    monkeypatch.setattr(window.pages["production"], "new_from_partlist", lambda *a: None)
    menu.triggered.emit(menu.actions()[0])  # the button did its work: the next step by itself
    QApplication.processEvents()
    assert guide.at == 1 and "ขั้นที่ 2 จาก 3" in guide.count.text()
    window.go("stock")
    guide._follow()
    assert guide.back_btn.text() == "กลับมาขั้นนี้" and not guide.ring.isVisible()
    guide.back_btn.click()
    assert window.current_page() == "production" and guide.at == 1
    guide.next_btn.click()
    guide.next_btn.click()  # the last one
    assert not guide.isVisible() and panel.isVisible() and "job" in panel.lessons_done
    panel.hide()
    panel.welcome()  # only the first time
    assert not panel.isVisible()
    assert any(c.title == "สอนวิธี: เบิกของ" for c in window.commands())


def test_answers_open_the_place_they_speak_of(window, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    from mobile_demo import build_demo

    demo, _s = build_demo(tmp_path / "demo")
    st = window.state
    st.stock, st.jobs, st.catalog = demo.stock, demo.jobs, demo.catalog
    st.stock_changed.emit()
    st.jobs_changed.emit()
    panel = window.assistant
    panel.open()
    panel.open_place(brain.answer(panel.service, "RRS-A-033 เหลือเท่าไหร่")["lines"][0]["open"])
    assert window.current_page() == "stock" and window.pages["stock"].stock_search.text() == "RRS-A-033"
    job = st.jobs[1].job_no
    panel.open_place(brain.answer(panel.service, job)["open"])
    assert window.current_page() == "production" and window.pages["production"]._job().job_no == job
    monkeypatch.setattr(window.orders_feed, "refresh", lambda *a: None)  # no Express folder here: it would clear them
    st.requests, st.po_data = demo.requests, demo.po_data
    st.orders_changed.emit()
    panel.open_place(brain.answer(panel.service, "PO6912001 ถึงไหน")["open"])
    assert window.current_page() == "stock" and window.pages["stock"].orders.order().no == "PO6912001"
    panel.open_place({"page": "today", "section": "low"})
    assert window.pages["today"].key == "low"
