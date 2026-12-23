"""The store on the phone, part 2: the items to count today, receiving a PO, what to warn about."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mobile_demo import build_demo  # noqa: E402

from partlist_studio.core.mobile import MobileError  # noqa: E402
from partlist_studio.core.stock import _key  # noqa: E402


@pytest.fixture
def demo(tmp_path):
    return build_demo(tmp_path / "mobile")


def pair(s, name="แอน", role="store", confirm=False):
    device, _token = s.pair(s.new_pair_code(role=role), name)
    if confirm:
        s.set_device(device.id, can_confirm=True)
    return device


def section(s, key):
    return next(x for x in s.today(True)["sections"] if x["key"] == key)


# ---- ทยอยนับสต็อก -------------------------------------------------------------------------------------------------------
def test_counting_the_list_of_today(demo):
    state, s = demo
    phone = pair(s)
    t = s.count_today()
    assert (t["today"], t["done"], t["total"], t["per_day"]) == (12, 0, 15, 12) and len(t["rows"]) == 12
    assert [r["location"] for r in t["rows"]] == sorted(r["location"] for r in t["rows"])  # one walk
    needed = {_key(p.code) for j in state.jobs for p in j.parts if p.required > p.issued}
    assert {r["key"] for r in t["rows"]} <= needed  # what the open jobs use comes first
    first, second = t["rows"][0], t["rows"][1]
    s.count_now(phone, first["code"], first["on_hand"])  # right
    s.count_now(phone, second["code"], second["on_hand"] + 2)  # adjusted
    t = s.count_today()
    assert t["done"] == 2 and t["counted"] == 2 and (t["checked"], t["right"]) == (2, 1)
    row = next(r for r in t["rows"] if r["code"] == second["code"])
    assert row["done"] and row["diff"] == 2 and row["by"] == "แอน"
    assert section(s, "count")["count"] == 10 and [r["code"] for r in s.count_today()["rows"]] == [r["code"] for r in t["rows"]]
    assert s.item(first["code"])["last_count"]["by"] == "แอน"


def test_a_list_of_counts_is_remembered_when_it_is_confirmed(demo):
    _state, s = demo
    phone = pair(s)
    row = s.count_today()["rows"][0]
    sub = s.submit_count(phone, [{"code": row["code"], "counted": row["on_hand"]}])
    waiting = next(r for r in s.count_today()["rows"] if r["code"] == row["code"])
    assert waiting["waiting"] and not waiting["done"]
    s.confirm(sub["id"])  # all right: no document, but counted
    assert next(r for r in s.count_today()["rows"] if r["code"] == row["code"])["done"]
    assert s.count_today()["done"] == 1


def test_a_new_day_makes_a_new_list(demo):
    _state, s = demo
    codes = [r["code"] for r in s.count_today()["rows"]]
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    s.counts.day = yesterday
    s.counts.record(codes[0], 1, 1, "", yesterday + "T10:00:00")
    s._cache["day"] = yesterday  # the program stayed open over night
    rows = s.count_today()["rows"]
    assert codes[0] not in [r["code"] for r in rows] and sum(r["why"] == "ค้างจากวันก่อน" for r in rows) == 11
    assert s.set_per_day(5) == 5 and len(s.count_today()["rows"]) == 5


# ---- ใบสั่งซื้อ -----------------------------------------------------------------------------------------------------------
def test_receiving_a_po_on_the_phone(demo):
    state, s = demo
    phone, boss = pair(s), pair(s, "หัวหน้า", confirm=True)
    ans = s.phone_orders(phone)
    assert [o["no"] for o in ans["orders"]] == ["PO6912001", "PO6912004"] and (ans["late"], ans["old"], ans["asked"]) == (1, 1, 1)
    assert "price" not in str(ans) and [o["no"] for o in s.phone_orders(phone, old=True)["orders"]] == ["PO6905007"]
    assert [o["no"] for o in s.phone_orders(phone, "น็อต")["orders"]] == ["PO6912004"]
    po = s.phone_order(phone, "po6912001")
    assert [(x["code"], x["ordered"], x["received"], x["left"]) for x in po["items"]] == [("01-B00-030", 20, 8, 12), ("01-B00-040", 5, 5, 0)]
    assert "price" not in str(po)
    sub = s.receive_order(phone, "PO6912001", [{"index": 0, "code": "01-B00-030", "qty": 10}, {"index": 1, "code": "01-B00-040", "qty": 0}])
    assert "PO6912001" in sub["summary"] and s.phone_order(phone, "PO6912001")["waiting"] == ["มือถือ แอน"]
    done = s.confirm_from_phone(boss, sub["id"])
    doc = state.ledger.find(done["doc_no"])
    assert (doc.doc_type, doc.ref, doc.vendor) == ("RR", "PO6912001", "V-001") and doc.po_seen[_key("01-B00-030")] == 8
    assert next(i for i in state.stock.items if i.code == "01-B00-030").on_hand == 35
    left = s.phone_order(phone, "PO6912001")
    assert left["items"][0]["left"] == 2 and left["status"] == "รับบางส่วน"
    s.confirm_from_phone(boss, s.receive_order(phone, "PO6912001", [{"index": 0, "qty": 3}])["id"])  # one more than ordered
    assert "เกิน PO 1" in state.ledger.docs[-1].lines[0].remark
    assert s.phone_order(phone, "PO6912001")["status"] == "รับครบแล้ว"
    assert "PO6912001" not in [o["no"] for o in s.phone_orders(phone)["orders"]]
    with pytest.raises(MobileError) as e:
        s.receive_order(phone, "PO6912001", [{"index": 0, "qty": 1}])
    assert e.value.status == 409


def test_what_a_phone_may_not_do_with_a_po(demo):
    _state, s = demo
    phone = pair(s)
    for bad in ([], [{"index": 9, "qty": 1}], [{"index": -1, "qty": 1}], [{"index": 0, "code": "OTHER", "qty": 1}], [{"index": 0, "qty": 0}], [{"index": 0, "qty": -4}]):
        with pytest.raises(MobileError):
            s.receive_order(phone, "PO6912001", bad)
    with pytest.raises(MobileError):
        s.phone_order(phone, "PO1")
    for role in ("station", "viewer"):
        with pytest.raises(MobileError) as e:
            s.phone_orders(pair(s, "อื่น", role))
        assert e.value.status == 403
    assert not s.pending()


def test_an_item_says_what_is_ordered(demo):
    _state, s = demo
    assert s.item("RRS-A-033")["ordered"] == "สั่งแล้ว 100 · PO6912004"
    assert s.item("RRS-T-003")["ordered"].startswith("ขอซื้อแล้ว 10 · PR")
    assert s.item("RRS-A-127")["ordered"] == ""  # only a PO forgotten 200 days ago


# ---- เตือน ----------------------------------------------------------------------------------------------------------------
def test_alerts_of_the_phone_and_the_pc(demo):
    state, s = demo
    a = s.alerts()
    assert (a["short"], a["low"], a["late"]) == (0, 1, 1) and a["text"] == "ต่ำกว่า Min 1 รายการ · PO เพิ่งเลยกำหนด 1 ใบ"
    assert a["items"][0]["code"] == "04-B00-012" and a["late_orders"][0]["no"] == "PO6912001"
    hook = next(i for i in state.stock.items if i.code == "RRS-A-033")
    hook.on_hand = 3  # the jobs need 18, 100 are ordered
    pipe = next(i for i in state.stock.items if i.code == "RRS-A-127")
    pipe.on_hand = 1  # needed too, nothing ordered
    s.bump()
    a = s.alerts()
    assert a["short"] == 2 and "(สั่งแล้ว 1)" in a["text"]
    assert [bool(r["ordered"]) for r in a["items"]] == [False, False, True]  # what nobody ordered comes first
    assert s.dashboard(pair(s))["alerts"]["text"] == a["text"]
    assert s.dashboard(pair(s, "ช่าง", "station"))["alerts"] is None
    assert section(s, "po")["title"].endswith("เลยกำหนด 1") and section(s, "po")["tone"] == "bad"
