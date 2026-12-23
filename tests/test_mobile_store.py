"""The store on the phone: a slot for a part, confirming what other phones sent, the work of today."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mobile_demo import build_demo  # noqa: E402

from partlist_studio.core.access import Perm, can, phone_actor  # noqa: E402
from partlist_studio.core.mobile import MobileError, MobileService  # noqa: E402
from partlist_studio.core.qr import item_payload, location_payload  # noqa: E402
from partlist_studio.core.stock import StockItem  # noqa: E402


@pytest.fixture
def demo(tmp_path):
    return build_demo(tmp_path / "mobile")


def pair(s, name="แอน", role="store", confirm=False):
    device, _token = s.pair(s.new_pair_code(role=role), name)
    if confirm:
        s.set_device(device.id, can_confirm=True)
    return device


def item(state, code):
    return next(i for i in state.stock.items if i.code == code)


# ---- the search of the phone --------------------------------------------------------------------------------------
def test_the_phone_search_takes_words_in_any_order(demo):
    _state, s = demo
    assert [r["code"] for r in s.search("84 เสาหลังขวา")] == ["RRS-T-022-R-84"]
    assert s.search("rrsa033")[0]["code"] == "RRS-A-033"
    assert [r["code"] for r in s.search("ท่อ")] == ["04-B00-012"]
    assert {r["code"] for r in s.search("p-post")} == {f"RRS-T-02{n}-{x}-84" for n in (2, 3) for x in "LR"}
    assert len(s.search("", limit=300)) == len(state_codes(_state))


def state_codes(state):
    return {i.code for i in state.stock.items}


# ---- ตำแหน่งเก็บ ----------------------------------------------------------------------------------------------------
def test_a_location_is_set_from_the_phone_and_can_be_undone(demo):
    state, s = demo
    device = pair(s)
    ans = s.set_location(device, " p-post-07 ", ["RRS-A-033", "01-b00-030"])
    assert ans["location"] == "P-POST-07" and ans["slot"]["level"] == 2
    assert [(x["code"], x["before"], x["location"]) for x in ans["items"]] == [
        ("RRS-A-033", "P-FIX-01", "P-POST-07"), ("01-B00-030", "R-B-03", "P-POST-07")]
    here = s._resolve_one(location_payload("P-POST-07"))
    assert {i["code"] for i in here["items"]} == {"RRS-A-033", "01-B00-030"} and here["count"] == 2  # raw material too
    for x in ans["items"]:  # undo
        s.set_location(device, x["before"], [x["code"]])
    assert s.item("RRS-A-033")["location"] == "P-FIX-01" and s.item("01-B00-030")["location"] == "R-B-03"
    s.set_location(device, "", ["RRS-A-033"])
    assert s.item("RRS-A-033")["location"] == ""


def test_a_new_slot_asks_first_and_a_product_code_is_no_slot(demo):
    _state, s = demo
    device = pair(s)
    with pytest.raises(MobileError) as e:
        s.set_location(device, "Z-NEW-01", ["RRS-A-033"])
    assert e.value.status == 409
    with pytest.raises(MobileError) as e:
        s.set_location(device, "P-POST-99", ["RRS-A-033"])  # the rack has 3 levels of 4
    assert e.value.status == 409
    assert s.set_location(device, "Z-NEW-01", ["RRS-A-033"], new_ok=True)["location"] == "Z-NEW-01"
    assert s.set_location(device, "Z-NEW-01", ["RRS-A-127"])["location"] == "Z-NEW-01"  # in use now: known
    for bad in ("RRS-T-022-L-84", "a b;c", "-", "x" * 40, "<b>"):
        with pytest.raises(MobileError):
            s.set_location(device, bad, ["RRS-A-033"], new_ok=True) if bad != "-" else s.set_location(device, "P-POST-01", [])
    with pytest.raises(MobileError):
        s.set_location(device, "P-POST-01", ["RRS-A-033", "NOT-THERE"])
    assert s.item("RRS-A-033")["location"] == "Z-NEW-01"  # one unknown code: nothing was changed


@pytest.mark.parametrize("role, ok", [("store", True), ("planner", True), ("station", True), ("viewer", False)])
def test_who_may_set_a_location(demo, role, ok):
    _state, s = demo
    device = pair(s, role=role)
    assert device.to_json()["can_place"] is ok
    if ok:
        s.set_location(device, "P-POST-01", ["RRS-A-033"])
    else:
        with pytest.raises(MobileError) as e:
            s.set_location(device, "P-POST-01", ["RRS-A-033"])
        assert e.value.status == 403


def test_an_old_label_says_where_the_item_went(demo):
    _state, s = demo
    s.set_location(pair(s), "P-POST-08", ["RRS-A-033"])
    old = s._resolve_one(item_payload("RRS-A-033", "P-FIX-01"))
    assert old["location"] == "P-FIX-01" and old["item"]["moved_to"] == "P-POST-08"
    assert "moved_to" not in s._resolve_one(item_payload("RRS-A-033", "P-POST-08"))["item"]


def test_slots_to_choose_from(demo):
    _state, s = demo
    found = s.locations("post 4")
    assert found[0]["location"] == "P-POST-04" and found[0]["items"] == 1 and "ทางเดิน 1" in found[0]["where"]
    assert len([x for x in s.locations("P-POST", 300)]) == 12  # 3 levels of 4, used or not


# ---- ยืนยันบนมือถือ ---------------------------------------------------------------------------------------------------
def test_only_a_phone_given_the_right_confirms(demo):
    state, s = demo
    asks, plain, boss = pair(s, "สมชาย", "station"), pair(s, "แอน 2"), pair(s, "แอน 1", confirm=True)
    sub = s.submit_doc(asks, "PD", [{"code": "RRS-T-022-L-84", "qty": 2}], "SO6910-015")
    for device in (asks, plain):
        with pytest.raises(MobileError) as e:
            s.confirm_from_phone(device, sub["id"])
        assert e.value.status == 403
        with pytest.raises(MobileError):
            s.reject_from_phone(device, sub["id"])
    assert not any(s.inbox_item(d, sub["id"])["can_confirm"] for d in (asks, plain))  # to look at only
    assert item(state, "RRS-T-022-L-84").on_hand == 6
    seen = s.inbox_item(boss, sub["id"])
    assert seen["can_confirm"] and [(r["now"], r["qty"], r["after"], r["short"]) for r in seen["items"]] == [(6, 2, 4, False)]
    ans = s.confirm_from_phone(boss, sub["id"])
    doc = state.ledger.find(ans["doc_no"])
    assert doc.status == "บันทึกแล้ว" and item(state, "RRS-T-022-L-84").on_hand == 4
    assert s._submission(sub["id"]).closed_by == "แอน 1 (มือถือ)"
    with pytest.raises(MobileError) as e:
        s.confirm_from_phone(boss, sub["id"])  # a second tap, or another phone
    assert e.value.status == 409 and item(state, "RRS-T-022-L-84").on_hand == 4


def test_going_below_zero_needs_a_second_yes(demo):
    state, s = demo
    boss = pair(s, confirm=True)
    sub = s.submit_doc(boss, "OU", [{"code": "RRS-T-002", "qty": 5}])
    assert s.inbox_item(boss, sub["id"])["short"] == 1
    with pytest.raises(MobileError) as e:
        s.confirm_from_phone(boss, sub["id"])
    assert e.value.status == 409 and "RRS-T-002" in str(e.value) and item(state, "RRS-T-002").on_hand == 1
    s.confirm_from_phone(boss, sub["id"], short_ok=True)
    assert item(state, "RRS-T-002").on_hand == -4


def test_two_lines_of_one_item_are_added_up(demo):
    _state, s = demo
    device = pair(s, confirm=True)
    sub = s.submit_doc(device, "PD", [{"code": "RRS-T-022-L-84", "qty": 4}])
    s._submission(sub["id"]).lines.append({**sub["lines"][0], "qty": 4})  # as two lines of a pick can be
    assert [(r["now"], r["after"], r["short"]) for r in s.inbox_item(device, sub["id"])["items"]] == [
        (6, 2, False), (2, -2, True)]


# ---- นับรายการนี้ -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("role", ["station", "store", "planner"])
def test_a_count_confirmed_on_the_phone_changes_the_balance_at_once(demo, role):
    state, s = demo
    device, told = pair(s, role=role), []
    s.on_event = lambda kind, payload: told.append(kind)
    ans = s.count_now(device, "rrs-a-033", 38, seen=40, method="ar")
    assert ans["posted"] and (ans["before"], ans["after"], ans["diff"]) == (40, 38, -2)
    assert item(state, "RRS-A-033").on_hand == 38 == s.item("RRS-A-033")["on_hand"]
    doc = state.ledger.find(ans["doc_no"])
    assert doc.doc_type == "AJ" and [(ln.code, ln.qty) for ln in doc.lines] == [("RRS-A-033", -2)]
    assert not s.pending() and told == ["confirmed", "counted"]  # nobody is asked to confirm it
    assert not can(phone_actor(device), Perm.DOC_POST_AJ)  # the right was for this count only
    same = s.count_now(device, "RRS-A-033", 38, seen=38)
    assert same["posted"] and not same["doc_no"] and same["diff"] == 0


def test_a_count_is_not_saved_on_a_balance_nobody_saw(demo):
    state, s = demo
    device = pair(s)
    before = len(state.ledger.docs)
    for kw, status in (({"code": "RRS-A-033", "counted": 38, "seen": 41}, 409), ({"code": "NOPE", "counted": 1}, 404),
                       ({"code": "RRS-A-033", "counted": -1}, 400), ({"code": "RRS-A-033", "counted": "x"}, 400)):
        with pytest.raises(MobileError) as e:
            s.count_now(device, **kw)
        assert e.value.status == status
    with pytest.raises(MobileError):
        s.count_now(pair(s, "เจ้านาย", "viewer"), "RRS-A-033", 38)
    assert item(state, "RRS-A-033").on_hand == 40 and len(state.ledger.docs) == before and not s.pending()


def test_a_new_count_replaces_the_one_that_still_waits(demo):
    state, s = demo
    one, two = pair(s), pair(s, "บี")
    old = s.submit_count(one, [{"code": "RRS-A-033", "counted": 30}, {"code": "RRS-T-022-L-84", "counted": 5}])
    alone = s.submit_count(two, [{"code": "RRS-A-033", "counted": 31}])
    s.count_now(two, "RRS-A-033", 38, seen=40)
    assert not s._submission(alone["id"]).is_open and s._submission(old["id"]).is_open
    s.confirm(old["id"])  # the other line of the older list still counts, this one no more
    assert item(state, "RRS-A-033").on_hand == 38 and item(state, "RRS-T-022-L-84").on_hand == 5


def test_counts_wait_for_the_pc_when_that_is_set(demo):
    state, s = demo
    s.data.options["count_direct"] = False
    device = pair(s)
    assert s.hello(device)["count_direct"] is False
    ans = s.count_now(device, "RRS-A-033", 38, seen=40)
    ans = s.count_now(device, "RRS-A-033", 37, seen=40)  # counted again before anybody looked
    assert not ans["posted"] and [x.id for x in s.pending()] == [ans["id"]]
    assert item(state, "RRS-A-033").on_hand == 40
    s.confirm(ans["id"])
    assert item(state, "RRS-A-033").on_hand == 37


def test_a_count_and_an_unknown_code_stay_for_the_pc(demo):
    state, s = demo
    boss = pair(s, confirm=True)
    count = s.submit_count(boss, [{"code": "RRS-A-033", "counted": 30}])
    assert "บัญชี" in s.inbox_item(boss, count["id"])["blocked"]
    for fn in (s.confirm_from_phone, s.reject_from_phone):
        with pytest.raises(MobileError) as e:
            fn(boss, count["id"])
        assert e.value.status == 403
    assert item(state, "RRS-A-033").on_hand == 40
    new = s.submit_doc(boss, "RR", [{"code": "NEW-1", "qty": 3}])
    with pytest.raises(MobileError):
        s.confirm_from_phone(boss, new["id"])
    assert s._submission(new["id"]).is_open and not any(i.code == "NEW-1" for i in state.stock.items)


def test_refusing_tells_the_phone_why(demo):
    _state, s = demo
    asks, boss = pair(s, "สมชาย", "station"), pair(s, confirm=True)
    sub = s.submit_doc(asks, "PD", [{"code": "RRS-A-033", "qty": 2}])
    s.reject_from_phone(boss, sub["id"], " ส่งซ้ำ ")
    mine = s.my_submissions(asks)[0]
    assert mine["status"] == "ไม่ใช้" and mine["reason"] == "ส่งซ้ำ"


def test_the_right_ends_with_the_role_the_revoking_and_is_kept_on_disk(demo):
    _state, s = demo
    device = pair(s, confirm=True)
    assert can(phone_actor(device), Perm.DOC_POST) and not can(phone_actor(device), Perm.DOC_POST_AJ)
    assert MobileService(_state, s.data_dir).data.devices[-1].may_confirm
    s.set_device(device.id, revoked=True)
    assert not device.may_confirm and not can(phone_actor(device), Perm.DOC_POST)
    s.set_device(device.id, revoked=False, role="station")
    s.set_device(device.id, role="store")
    assert not device.may_confirm  # given again on the PC only
    station = pair(s, "สมชาย", "station", confirm=True)
    assert not station.can_confirm
    s.update_profile(device, name="ใหม่")  # what a phone may change of itself
    assert not device.can_confirm


def test_a_pick_confirmed_on_the_phone_goes_to_the_job(demo):
    state, s = demo
    boss = pair(s, confirm=True)
    line = next(ln for ln in s.picklist("SO6910-015")["lines"] if ln["code"] == "RRS-T-022-L-84")
    sub = s.submit_pick(boss, "SO6910-015", [{"index": line["index"], "qty": 1, "verified": True}])
    s.confirm_from_phone(boss, sub["id"])
    assert state.jobs[0].parts[line["index"]].issued == 1


# ---- งานวันนี้ ----------------------------------------------------------------------------------------------------------
def test_today_has_all_that_waits_and_it_goes_when_done(demo):
    state, s = demo
    boss = pair(s, confirm=True)
    t = {x["key"]: x for x in s.today()["sections"]}
    assert list(t) == ["confirm", "pick", "receive", "count", "draft", "low", "po", "place", "express"]
    assert t["confirm"]["count"] == 0 and t["pick"]["rows"][0]["job_no"] == "SO6910-015"
    assert t["place"]["count"] == 0
    low = {r["code"]: r["why"] for r in t["low"]["rows"]}
    assert low["04-B00-012"] == "ต่ำกว่า Min"
    state.stock.items.append(StockItem(code="X-1", name="ของใหม่", unit="ชิ้น", on_hand=5))
    line = next(ln for ln in s.picklist("SO6910-015")["lines"] if ln["ready"])
    sub = s.submit_pick(boss, "SO6910-015", [{"index": line["index"], "qty": 1}])
    t = {x["key"]: x for x in s.today()["sections"]}
    assert t["confirm"]["rows"][0]["id"] == sub["id"] and t["confirm"]["rows"][0]["phone_ok"]
    assert "SO6910-015" not in [r["job_no"] for r in t["pick"]["rows"]]  # picked: it waits to be confirmed
    assert [r["code"] for r in t["place"]["rows"]] == ["X-1"]
    s.confirm_from_phone(boss, sub["id"])
    s.set_location(boss, "P-POST-10", ["X-1"])
    t = {x["key"]: x for x in s.today()["sections"]}
    assert t["confirm"]["count"] == t["place"]["count"] == 0 and t["express"]["count"] == 1
    draft = s.submit_doc(boss, "RR", [{"code": "RRS-A-033", "qty": 1}])
    s.confirm(draft["id"], post=False)
    t = s.today()
    assert next(x for x in t["sections"] if x["key"] == "draft")["count"] == 1 and t["to_do"] >= 2


def test_today_of_an_empty_program(tmp_path):
    from mobile_demo import DemoState

    t = MobileService(DemoState(), tmp_path).today()
    assert t["to_do"] == 0 and not t["has_stock"] and all(x["count"] == 0 and x["empty"] for x in t["sections"])
