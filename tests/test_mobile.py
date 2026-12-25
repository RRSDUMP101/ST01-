"""The mobile app (มือถือ & AR): store map, spoiled pieces, the service the phones use, certificates and the HTTPS
server (TLS checked with the CA of the program, as a phone that installed it)."""

import json
import plistlib
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mobile_demo import DemoState, build_demo  # noqa: E402

from partlist_studio.core import certs, mobile, names  # noqa: E402
from partlist_studio.core.mobile import (  # noqa: E402
    CONFIRMED,
    OPEN,
    PENDING,
    REJECTED,
    MobileError,
    MobileService,
    simplify,
)
from partlist_studio.core.mobile_server import MobileServer  # noqa: E402
from partlist_studio.core.models import Part  # noqa: E402
from partlist_studio.core.production import Job, job_from_parts  # noqa: E402
from partlist_studio.core.qr import location_payload, parse_payload  # noqa: E402
from partlist_studio.core.store_map import Rack, direction, parse_location, racks_from_locations  # noqa: E402


# ---- store map -----------------------------------------------------------------------------------------
def test_locations_on_the_store_map():
    racks = [Rack("P-POST", "ชั้นเสา", 1, "L", 1, levels=3, slots=4),
             Rack("P-FIX", aisle=1, side="R", order=2, levels=2, slots=3, bottom_first=False, left_to_right=False)]
    s = parse_location("p-post-07", racks)
    assert (s.rack_code, s.number, s.level, s.column) == ("P-POST", 7, 2, 3)  # 4 slots per level: 7 = level 2, slot 3
    assert parse_location("P-POST-2-04", racks).level == 2  # the level written in the location
    top = parse_location("P-FIX-01", racks)  # numbers start at the top level, right to left
    assert (top.level, top.column) == (2, 3)
    loose = parse_location("K-SO6910-015")  # not on the map: the rack is the location without its number
    assert (loose.rack_code, loose.number, loose.rack) == ("K-SO6910", 15, None)
    assert parse_location("R-10-03").rack_code == "R-10"  # two digits are a rack, not a level

    seen, target = parse_location("P-POST-06", racks), parse_location("P-POST-01", racks)
    d = direction(seen, target)
    assert (d.same_rack, d.dx, d.dy) == (True, -1, -1)
    assert d.text == "ซ้าย 1 ช่อง · ลง 1 ชั้น"
    assert direction(target, target).here
    other = direction(parse_location("P-FIX-02", racks), target)
    assert not other.same_rack and "ไปชั้นวาง P-POST" in other.text and "ทางเดิน 1 ฝั่งซ้าย" in other.text

    found = racks_from_locations(["P-POST-01", "P-FL-03", "P-FL-07", "R-B-03"], racks)
    codes = {r.code: r for r in found}
    assert {"P-POST", "P-FIX", "P-FL", "R-B"} <= set(codes)
    assert codes["P-FL"].aisle == codes["P-POST"].aisle != codes["R-B"].aisle  # one aisle per zone


def test_location_label_qr():
    text = location_payload("P-POST-04", "ชั้นเสา")
    assert text == "RRS1|L|P-POST-04|ชั้นเสา"
    scan = parse_payload(text)
    assert (scan.kind, scan.location) == ("location", "P-POST-04")


# ---- spoiled pieces (เสีย) -----------------------------------------------------------------------------------
def test_scrap_sends_pieces_back_to_the_first_step():
    job = job_from_parts("SO-1", [Part(item_no="1", part_no="RRS-T-001", name="เฟรมบน", qty=6)], 1)
    p = job.parts[0]
    assert p.route == ["ตัด", "พับ", "เชื่อม"]
    job.record(p, "ตัด", 6)
    job.record(p, "พับ", 4)
    assert job.scrap(p, "เชื่อม", 1, "เชื่อมเสีย", "สมชาย") == 1  # had passed พับ
    assert (p.done_at("ตัด"), p.done_at("พับ"), p.scrapped) == (5, 3, {"เชื่อม": 1})
    assert p.waiting() == {"ตัด": 1, "พับ": 2, "เชื่อม": 3}  # one piece to cut again
    assert job.scrap(p, "พับ", 9, "พับผิด") == 2  # at most the pieces waiting there
    assert job.scrap(p, "ตัด", 1, "ตัดผิดขนาด") == 1  # at the first step: only kept as scrap
    assert p.scrapped_total == 4
    entry = job.log[-3]
    assert (entry.step, entry.qty, entry.note, entry.by) == ("เสีย (เชื่อม)", 1, "เชื่อมเสีย", "สมชาย")
    assert job.scrap(p, "ทำสี", 1, "x") == 0  # not on its route
    again = Job.from_dict(json.loads(json.dumps(job.to_dict())))
    assert again.parts[0].scrapped == p.scrapped and again.log[-3].by == "สมชาย"


# ---- the service -------------------------------------------------------------------------------------------
@pytest.fixture
def demo(tmp_path):
    state, service = build_demo(tmp_path / "mobile")
    return state, service


def _pair(service, name="แอน 2", role="store", station=""):
    code = service.new_pair_code(role=role if role == "planner" else "")  # a planner is given on the PC
    return service.pair(code, name, role, station)


def test_pairing_devices_and_roles(demo):
    _state, s = demo
    with pytest.raises(MobileError):
        s.pair("WRONG123", "x")  # pairing not open
    code = s.new_pair_code()
    with pytest.raises(MobileError) as err:
        s.pair("ABCDEFGH" if code != "ABCDEFGH" else "HGFEDCBA", "x")
    assert err.value.status == 403
    with pytest.raises(MobileError):
        s.pair(code, "  ")  # a name is needed
    device, token = s.pair(code.lower(), "แอน 2", "store")
    assert device.role == "store" and len(token) > 30 and token not in json.dumps(s.data.to_dict())
    assert s.authenticate(token, "10.0.0.5") is device and device.last_ip == "10.0.0.5"
    assert s.authenticate("nope") is None
    s.set_device(device.id, revoked=True)
    assert s.authenticate(token) is None
    s.set_device(device.id, revoked=False, role="viewer", station="พับ")
    viewer = s.authenticate(token)
    with pytest.raises(MobileError) as err:
        s.record(viewer, "SO6910-016", 0, "พับ", 1)
    assert err.value.status == 403
    s.pair_expires = datetime.now() - timedelta(seconds=1)
    with pytest.raises(MobileError):
        s.pair(code, "late")
    again = MobileService(DemoState(), s.data_dir)  # kept in mobile.json
    assert [d.name for d in again.data.devices] == ["แอน 2"] and again.data.devices[0].role == "viewer"
    code = s.new_pair_code()
    asked, _t = s.pair(code, "อยากเป็นหัวหน้า", "planner")
    assert asked.role == "station"  # a phone cannot make itself a planner
    code = s.new_pair_code(role="planner")
    given, _t = s.pair(code, "แอม", "viewer")
    assert given.role == "planner" and not s.pairing_open  # the PC gave the role; the code is used up
    code = s.new_pair_code()
    with pytest.raises(MobileError):
        s.pair(code, "คอม")  # the name the PC uses for itself
    assert [r.code for r in again.data.store_map.racks][:2] == ["P-POST", "P-FRONT"]


def test_dashboard_queue_record_and_scrap(demo):
    state, s = demo
    device, _t = _pair(s, "สมชาย", "station", "พับ")
    d = s.dashboard(device)
    assert d["open_jobs"] == 3 and d["overdue"] == 1 and d["wip_total"] > 0
    assert d["my_queue"] and all(q["step"] == "พับ" for q in d["my_queue"])
    q = s.queue("พับ")
    assert q[0]["job_no"] == "SO6910-012" and q[0]["overdue"]  # late job first
    first = next(x for x in q if x["job_no"] == "SO6910-016")
    part = state.jobs[1].parts[first["index"]]
    with pytest.raises(MobileError):
        s.record(device, first["job_no"], first["index"], "ทำสี", 1)  # not on its route
    with pytest.raises(MobileError):
        s.scrap(device, first["job_no"], first["index"], "พับ", 1, "")  # a reason is needed
    cut = part.done_at("ตัด")
    s.scrap(device, first["job_no"], first["index"], "พับ", 1, "พับผิด")
    assert part.scrapped == {"พับ": 1} and part.done_at("ตัด") == cut - 1  # to be cut again
    before = part.done_at("พับ")
    ans = s.record(device, first["job_no"], first["index"], "พับ", 10_000, "ทดสอบ")
    assert ans["taken"] == first["waiting_here"] - 1  # no more than is waiting
    assert part.done_at("พับ") == before + ans["taken"] and state.jobs[1].log[-1].by == "สมชาย"
    with pytest.raises(MobileError):
        s.record(device, first["job_no"], first["index"], "พับ", 1)  # nothing waits any more
    stations = {x["step"]: x for x in s.stations()}
    assert stations["ตัด"]["pieces"] >= 1
    job = s.job("SO6910-016")
    assert job["groups"] and job["parts_list"][first["index"]]["scrapped"] == 1
    assert any(a["by"] == "สมชาย" for a in s.activity())


def test_resolve_labels_item_and_outline(demo):
    _state, s = demo
    res = s.resolve(["RRS1|I|RRS-T-022-L-84|P-POST-04", "RRS1|J|SO6910-016|1|RRS-T-001|32", "RRS1|L|P-POST-05",
                     "RRS-T-022-R-84", "P-FIX-02", "https://example.com"])
    kinds = [(r["kind"], r["found"]) for r in res]
    assert kinds == [("item", True), ("job", True), ("location", True), ("item", True), ("location", True),
                     ("text", False)]
    assert res[0]["slot"]["level"] == 1 and res[0]["slot"]["column"] == 4 and res[0]["slot"]["on_map"]
    assert res[1]["part"]["code"] == "RRS-T-001" and res[1]["job"]["job_no"] == "SO6910-016"
    assert res[2]["slot"]["level"] == 2  # P-POST: 4 slots per level
    assert [i["code"] for i in res[2]["items"]] == ["RRS-T-022-R-84"]
    item = s.item("RRS-T-022-L-84")
    assert item["on_hand"] == 6 and item["reserved"] + item["free"] == 6 and item["has_outline"]
    assert item["group"] == "POST" and item["side"] == "ซ้าย"
    with pytest.raises(MobileError):
        s.item("NO-SUCH-CODE")
    outline = s.outline("RRS-T-022-L-84")
    assert outline["thickness"] == 3 and outline["width"] == 840 and len(outline["loops"]) == 4
    found = s.search("เสาหลัง")
    assert {r["code"] for r in found} >= {"RRS-T-022-L-84", "RRS-T-022-R-84"}
    assert all(r["short"] or r["status"] in ("ขาด", "ต่ำกว่า Min", "หมด") for r in s.search(only="short"))


def test_simplify_keeps_corners():
    loop = [(x, 0) for x in range(101)] + [(100, y) for y in range(1, 51)] + [(x, 50) for x in range(99, -1, -1)]
    out = simplify(loop, 0.2)
    assert len(out) < 10 and (100, 50) in out and (100, 0) in out


def test_count_and_pick_wait_for_the_pc_then_make_documents(demo):
    state, s = demo
    device, _t = _pair(s)
    stock = {i.code: i for i in state.stock.items}
    sub = s.submit_count(device, [{"code": "RRS-T-022-L-84", "counted": 8}, {"code": "RRS-A-033", "counted": 40},
                                  {"code": "RRS-T-022-L-84", "counted": 7, "method": "tap"}])
    assert sub["status"] == PENDING and len(sub["lines"]) == 2  # a code counted twice: the last count
    assert stock["RRS-T-022-L-84"].on_hand == 6  # nothing changes before the PC confirms
    doc = s.confirm(sub["id"], "แอน 1")
    assert doc.doc_type == "AJ" and [(ln.code, ln.qty) for ln in doc.lines] == [("RRS-T-022-L-84", 1)]
    assert stock["RRS-T-022-L-84"].on_hand == 7 and s.data.inbox[-1].status == CONFIRMED
    with pytest.raises(MobileError):
        s.confirm(sub["id"])  # once
    same = s.submit_count(device, [{"code": "RRS-A-033", "counted": 40}])
    assert s.confirm(same["id"]) is None  # all lines match: no document

    lst = s.picklist("SO6910-015")
    ready = [ln for ln in lst["lines"] if ln["ready"]]
    assert ready and ready[0]["location"] == "P-POST-01"  # the walk starts at aisle 1, the first rack
    line = next(ln for ln in ready if ln["code"] == "RRS-T-022-L-84")
    pick = s.submit_pick(device, "SO6910-015", [{"index": line["index"], "qty": 99, "verified": True}])
    assert pick["lines"][0]["qty"] == line["need"]  # no more than the job still needs
    job = state.jobs[0]
    doc = s.confirm(pick["id"])
    assert doc.doc_type == "PD" and doc.job == "SO6910-015" and "ชิ้นส่วน" in doc.remark
    assert job.parts[line["index"]].issued == line["need"]
    assert stock["RRS-T-022-L-84"].on_hand == 7 - line["need"]
    draft = s.submit_pick(device, "SO6910-015", [{"index": ready[0]["index"], "qty": 1}])
    doc = s.confirm(draft["id"], post=False)  # a draft for the เบิก / รับ page
    assert doc.status == "ร่าง" and doc in state.ledger.docs and job.parts[ready[0]["index"]].issued == 0
    other = s.submit_count(device, [{"code": "RRS-T-001", "counted": 1}])
    s.reject(other["id"])
    assert s.data.inbox[-1].status == REJECTED


def test_problems_and_who_may_solve_them(demo):
    _state, s = demo
    station, _t = _pair(s, "สมชาย", "station")
    planner, _t = _pair(s, "แอม", "planner")
    sub = s.report_problem(station, "เครื่องพับเสีย", "SO6910-016", 0, "พับ")
    assert sub["status"] == OPEN and sub["code"] == "RRS-T-001"
    assert s.dashboard()["problems"][0]["id"] == sub["id"]
    with pytest.raises(MobileError):
        s.solve_problem(sub["id"], station.name, station)
    s.solve_problem(sub["id"], planner.name, planner)
    assert not s.dashboard()["problems"]


def test_requests_done_once_and_long_poll(demo):
    _state, s = demo
    calls = []
    assert s.once("a", lambda: calls.append(1) or {"n": 1}) == {"n": 1}
    assert s.once("a", lambda: calls.append(2) or {"n": 2}) == {"n": 1}
    assert calls == [1]
    v = s.version
    assert s.wait_version(v, timeout=0.05)["version"] == v  # nothing new: answers after the timeout
    threading.Timer(0.1, s.bump, args=("pc",)).start()
    t0 = time.monotonic()
    ans = s.wait_version(v, timeout=5)
    assert ans["version"] > v and "pc" in ans["kinds"] and time.monotonic() - t0 < 2


@pytest.mark.parametrize("name", ["sjc20-bb655-e294ee4f-df1c-4fd9-90db-8028a1b2c3d4.example.internal", "คอมห้องสโตร์ของโรงงานเครื่องที่สอง", ""])
def test_a_pc_with_a_long_or_thai_name_has_a_certificate(tmp_path, monkeypatch, name):
    from cryptography import x509
    monkeypatch.setattr(certs.socket, "gethostname", lambda: name)
    chain, _key = certs.ensure_server_cert(tmp_path, ["192.168.1.20"])
    ca = x509.load_pem_x509_certificate((tmp_path / "ca.pem").read_bytes())
    common = ca.subject.get_attributes_for_oid(x509.oid.NameOID.COMMON_NAME)[0].value
    assert common.startswith(f"{certs.CA_NAME} ({name[:5] or 'PC'}") and len(common.encode()) <= 64
    mtime = chain.stat().st_mtime_ns
    assert certs.ensure_server_cert(tmp_path, ["192.168.1.20"])[0].stat().st_mtime_ns == mtime  # kept


def test_a_slow_answer_about_the_name_of_the_pc_is_not_waited_for(monkeypatch):
    go, asked = threading.Event(), []

    def slow(name, *_a):
        asked.append(name)
        go.wait(20)
        return [(0, 0, 0, "", ("192.168.77.5", 0))]

    monkeypatch.setattr(names, "_asked", {})
    monkeypatch.setattr(names.socket, "getaddrinfo", slow)
    t0 = time.monotonic()
    assert "192.168.77.5" not in mobile.lan_addresses()
    waited = time.monotonic() - t0
    assert "192.168.77.5" not in mobile.lan_addresses()
    assert waited < 5 and time.monotonic() - t0 - waited < 1 and len(asked) == 1  # nobody waits for it twice
    go.set()
    next(iter(names._asked.values()))[0].join(5)
    assert "192.168.77.5" in mobile.lan_addresses() and len(asked) == 1 and not names._asked
    assert names.look_up(["a", "b"]) == {"a": ["192.168.77.5"], "b": ["192.168.77.5"]}


# ---- certificates -----------------------------------------------------------------------------------------------
def test_local_ca_and_server_certificate(tmp_path):
    from cryptography import x509

    chain, _key = certs.ensure_server_cert(tmp_path, ["192.168.1.20"], "Office-PC")
    pem = chain.read_bytes()
    server = x509.load_pem_x509_certificate(pem)
    ca = x509.load_pem_x509_certificate((tmp_path / "ca.pem").read_bytes())
    assert server.issuer == ca.subject and pem.count(b"BEGIN CERTIFICATE") == 2
    san = server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert {str(i) for i in san.get_values_for_type(x509.IPAddress)} == {"192.168.1.20", "127.0.0.1"}
    assert {"localhost", "office-pc", "office-pc.local"} <= set(san.get_values_for_type(x509.DNSName))
    eku = server.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert x509.oid.ExtendedKeyUsageOID.SERVER_AUTH in eku
    life = certs._not_after(server) - certs._now()
    assert timedelta(days=390) < life < timedelta(days=398)  # phones refuse longer
    mtime = chain.stat().st_mtime_ns
    assert certs.ensure_server_cert(tmp_path, ["192.168.1.20"], "Office-PC")[0].stat().st_mtime_ns == mtime  # kept
    certs.ensure_server_cert(tmp_path, ["192.168.1.20", "10.0.0.7"], "Office-PC")  # a new IP: made again
    server2 = x509.load_pem_x509_certificate(chain.read_bytes())
    assert "10.0.0.7" in {str(i) for i in server2.extensions.get_extension_for_class(x509.SubjectAlternativeName)
                          .value.get_values_for_type(x509.IPAddress)}
    assert x509.load_pem_x509_certificate((tmp_path / "ca.pem").read_bytes()).fingerprint(
        certs.hashes.SHA256()) == ca.fingerprint(certs.hashes.SHA256())  # the same CA: phones keep trusting
    profile = plistlib.loads(certs.mobileconfig(tmp_path))
    assert profile["PayloadContent"][0]["PayloadType"] == "com.apple.security.root"
    assert profile["PayloadContent"][0]["PayloadContent"] == certs.ca_der(tmp_path)
    assert certs.info(tmp_path)["server_ips"] == ["10.0.0.7", "127.0.0.1", "192.168.1.20"]


# ---- the HTTPS server, as a phone ---------------------------------------------------------------------------------
@pytest.fixture
def server(tmp_path):
    _state, service = build_demo(tmp_path / "mobile")
    srv = MobileServer(service, tmp_path / "mobile" / "certs", port=0, http_port=0, host="127.0.0.1")
    srv.start()
    yield srv
    srv.stop()


def _call(srv, method, path, body=None, token="", headers=None):
    ctx = ssl.create_default_context(cafile=str(srv.cert_dir / "ca.pem"))  # a phone that installed the CA
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"https://127.0.0.1:{srv.port}{path}", data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=10) as res:
            raw = res.read()
            return res.status, dict(res.headers), raw
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def test_server_pairing_api_and_static_files(server):
    s = server.service
    st, hd, raw = _call(server, "GET", "/api/ping")
    assert st == 200 and hd["Access-Control-Allow-Origin"] == "*"
    st, _hd, raw = _call(server, "GET", "/api/dashboard")
    assert st == 401 and "จับคู่" in json.loads(raw)["error"]
    code = s.new_pair_code()
    st, _hd, raw = _call(server, "POST", "/api/pair", {"code": code, "name": "แท็บเล็ตพับ", "role": "station", "station": "พับ"})
    assert st == 200
    ans = json.loads(raw)
    token = ans["token"]
    assert ans["hello"]["device"]["station"] == "พับ" and "พับ" in ans["hello"]["steps"]
    st, _hd, raw = _call(server, "GET", "/api/queue?step=%E0%B8%9E%E0%B8%B1%E0%B8%9A", token=token)  # พับ
    queue = json.loads(raw)
    assert st == 200 and queue
    q = queue[0]
    body = {"job_no": q["job_no"], "index": q["index"], "step": "พับ", "qty": 1}
    st, _hd, raw = _call(server, "POST", "/api/record", body, token, {"X-Request-Id": "r-1"})
    assert st == 200 and json.loads(raw)["taken"] == 1
    st, _hd, raw2 = _call(server, "POST", "/api/record", body, token, {"X-Request-Id": "r-1"})  # sent again
    assert raw2 == raw
    job = next(j for j in s.state.jobs if j.job_no == q["job_no"])
    assert sum(1 for e in job.log if e.by == "แท็บเล็ตพับ") == 1  # recorded once
    st, _hd, raw = _call(server, "POST", "/api/record", {**body, "qty": -5}, token)
    assert st == 400 and "จำนวน" in json.loads(raw)["error"]
    st, hd, raw = _call(server, "GET", "/api/events?since=0", token=token)
    assert st == 200 and json.loads(raw)["version"] > 0
    st, hd, raw = _call(server, "GET", "/")
    assert st == 200 and "default-src 'self'" in hd["Content-Security-Policy"] and b'id="app"' in raw
    assert _call(server, "GET", "/app.css", headers={"Accept-Encoding": "gzip"})[1].get("Content-Encoding") == "gzip"
    st, hd, raw = _call(server, "GET", "/vendor/zxing_reader.wasm")
    assert st == 200 and hd["Content-Type"] == "application/wasm" and raw[:4] == b"\0asm"
    st, hd, raw = _call(server, "GET", "/sw.js")
    assert st == 200 and b"__BUILD__" not in raw and server.build_id().encode() in raw
    etag = _call(server, "GET", "/app.css")[1]["ETag"]
    assert _call(server, "GET", "/app.css", headers={"If-None-Match": etag})[0] == 304
    assert _call(server, "GET", "/../../pyproject.toml")[0] == 404
    assert _call(server, "GET", "/%2e%2e/%2e%2e/pyproject.toml")[0] == 404
    assert _call(server, "GET", "/#/prod/job/SO1")[0] == 200  # app routes start from index.html
    st, _hd, raw = _call(server, "GET", "/api/image?code=RRS-T-022-L-84", token=token)
    assert st == 404  # no picture in the demo


def test_setup_page_certificate_and_pair_limit(server):
    code = server.service.new_pair_code()
    with urllib.request.urlopen(server.setup_url("127.0.0.1", code), timeout=10) as res:
        page = res.read().decode()
    assert f"#pair={code}" in page and certs.info(server.cert_dir)["ca_fingerprint"] in page
    with urllib.request.urlopen(f"http://127.0.0.1:{server.http_port}/ca.crt", timeout=10) as res:
        assert res.headers["Content-Type"] == "application/x-x509-ca-cert" and res.read() == certs.ca_der(server.cert_dir)
    with urllib.request.urlopen(f"http://127.0.0.1:{server.http_port}/rrs.mobileconfig", timeout=10) as res:
        assert res.headers["Content-Type"] == "application/x-apple-aspen-config"
    statuses = [_call(server, "POST", "/api/pair", {"code": "WRONG000", "name": "x"})[0] for _ in range(13)]
    assert statuses[:12] == [403] * 12 and statuses[-1] == 429  # guessing the code is stopped
    # a browser that does not trust the certificate cannot talk to the app
    ctx = ssl.create_default_context()
    with pytest.raises((ssl.SSLError, urllib.error.URLError)):
        urllib.request.urlopen(f"https://127.0.0.1:{server.port}/api/ping", context=ctx, timeout=5)


# ---- ใช้จากนอกโรงงาน (ออนไลน์) --------------------------------------------------------------------------------------
def test_requests_through_a_tunnel_are_from_outside(server):
    """cloudflared / Tailscale Funnel connect from this PC and say who the phone is: such a request is from outside -
    new phones pair only on the Wi-Fi (unless the PC allows it), a paired phone goes on with its token."""
    s = server.service
    code = s.new_pair_code()
    outside = {"Cf-Connecting-Ip": "203.0.113.7"}
    body = {"code": code, "name": "เบนซ์", "role": "viewer"}
    status, _h, raw = _call(server, "POST", "/api/pair", body, headers=outside)
    assert status == 403 and "Wi-Fi" in json.loads(raw)["error"] and not s.data.devices
    status, _h, raw = _call(server, "POST", "/api/pair", body)  # on the Wi-Fi (no proxy)
    assert status == 200
    token = json.loads(raw)["token"]
    s.online_url = "https://abc-def.trycloudflare.com"
    status, _h, raw = _call(server, "GET", "/api/hello", token=token, headers=outside)
    assert status == 200 and json.loads(raw)["online_url"] == s.online_url
    assert s.data.devices[0].last_ip == "203.0.113.7 (ออนไลน์)"
    s.data.options["remote_pair"] = True  # allowed by the PC: with the code, from outside too
    status, _h, _raw = _call(server, "POST", "/api/pair", {**body, "name": "แอม"},
                             headers={"X-Forwarded-For": "198.51.100.2, 10.0.0.1"})
    assert status == 200 and s.data.devices[-1].last_ip == "198.51.100.2 (ออนไลน์)"
    assert all(server.allow_pair_try("192.0.2.9", True) for _ in range(10))  # many addresses from outside: 30 in all
    assert not all(server.allow_pair_try(f"192.0.2.{n}", True) for n in range(30))


def test_an_invitation_pairs_one_phone_from_outside(server):
    """เชิญเครื่องใหม่: one link sent by LINE - from outside the factory, without the option of pairing from outside;
    the role and the name set on the PC (the phone cannot ask for another role); once only; cancelled or late: no."""
    s = server.service
    outside = {"Cf-Connecting-Ip": "203.0.113.8"}
    assert not s.data.options.get("remote_pair")
    code = s.new_invite("store", "แอน 2", minutes=30)
    status, _h, raw = _call(server, "GET", f"/api/paircode?code={code[:4]}-{code[4:].lower()}", headers=outside)
    info = json.loads(raw)
    assert status == 200 and info["ok"] and info["invite"] and info["role"] == "store" and info["name"] == "แอน 2"
    assert json.loads(_call(server, "GET", "/api/paircode?code=WRONG000", headers=outside)[2]) == {"ok": False}
    status, _h, raw = _call(server, "POST", "/api/pair", {"code": code, "name": "", "role": "planner"}, headers=outside)
    assert status == 200
    dev = s.data.devices[-1]
    assert dev.role == "store" and dev.name == "แอน 2" and dev.last_ip == "203.0.113.8 (ออนไลน์)"
    status, _h, raw = _call(server, "POST", "/api/pair", {"code": code, "name": "อีกเครื่อง"}, headers=outside)
    assert status == 403 and "ลิงก์เชิญ" in json.loads(raw)["error"]  # used: gone
    gone = s.new_invite("viewer")
    s.cancel_invite(gone)
    assert s.invite(gone) is None and s.code_info(gone) == {"ok": False}
    late = s.new_invite("viewer")
    s.invites[late]["expires"] = datetime.now() - timedelta(seconds=1)
    assert s.invite(late) is None and late not in s.invites
    with pytest.raises(MobileError):
        s.new_invite("boss")
    code = s.new_invite("viewer", minutes=120)
    text = s.invite_message(code, "https://is.gd/AbC123")
    assert "https://is.gd/AbC123" in text and "ดูอย่างเดียว" in text and "1 เครื่อง" in text and code[:4] in text
    assert s.invite_message("NOPE", "https://x") == ""


# ---- รูปประกอบจริง ---------------------------------------------------------------------------------------------------
def test_real_photo_from_the_standard_part_list_only_when_it_is_this_part(demo, tmp_path):
    """The picture of the standard Part List shows on รูปประกอบจริง only for the part it is of: same code, same side,
    a name like it, one part per picture; else nothing (and why). A photo taken by a phone comes first."""
    import base64

    from partlist_studio.core.company_files import ModelBOM, ModelRow

    state, s = demo
    pics = {}
    for name in ("post_l", "shared", "wrong"):
        pics[name] = tmp_path / f"{name}.png"
        pics[name].write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 50)
    state.models = [ModelBOM("RRS-T-SET", rows=[
        ModelRow(item_no="1", codes=["RRS-T-022-L-84"], name="เสาหลัง(ซ้าย) 84", image=str(pics["post_l"])),
        ModelRow(item_no="2", codes=["RRS-T-022-R-84"], name="เสาหลัง(ซ้าย) 84", image=str(pics["wrong"])),  # other side
        ModelRow(item_no="3", codes=["RRS-T-019"], name="ฝาข้าง", image=str(pics["shared"])),
        ModelRow(item_no="4", codes=["RRS-T-020"], name="พื้นกระบะ", image=str(pics["shared"])),  # one picture, 2 parts
    ])]
    left = s.item_json("RRS-T-022-L-84")["photo"]
    assert left["has"] and left["kind"] == "standard" and "ลำดับ 1" in left["source"]
    assert s.image_path("RRS-T-022-L-84") == str(pics["post_l"])
    right = s.item_json("RRS-T-022-R-84")["photo"]
    assert not right["has"] and "ข้างซ้าย" in right["note"] and s.image_path("RRS-T-022-R-84") == ""
    assert "รูปรวม" in s.photo("RRS-T-019", "ฝาข้าง")["note"]
    assert "ชื่อไม่ตรง" in s.photo("RRS-T-022-L-84", "กันชนหลัง")["note"]

    store, _t = _pair(s, "แอน 2", "store")
    viewer, _t = _pair(s, "ผู้จัดการ", "viewer")
    jpeg = b"\xff\xd8\xff\xe0" + b"j" * 200
    data = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    with pytest.raises(MobileError):
        s.save_photo(viewer, "RRS-T-022-R-84", data)  # ดูอย่างเดียว
    with pytest.raises(MobileError):
        s.save_photo(store, "RRS-T-022-R-84", base64.b64encode(b"<html>").decode())  # not a picture
    ans = s.save_photo(store, "RRS-T-022-R-84", data)
    assert ans["photo"]["has"] and ans["photo"]["kind"] == "taken" and "แอน 2" in ans["photo"]["source"]
    first = Path(s.image_path("RRS-T-022-R-84"))
    assert first.read_bytes() == jpeg
    s.save_photo(store, "RRS-T-022-R-84", data)  # a new photo: the one before is removed
    assert not first.exists() and Path(s.image_path("RRS-T-022-R-84")).is_file()
    s.save_photo(store, "RRS-T-022-L-84", data)  # taken photos come before the Part List picture
    assert s.item_json("RRS-T-022-L-84")["photo"]["kind"] == "taken"
    again = MobileService(state, s.data_dir)  # kept in mobile.json
    assert again.photo("RRS-T-022-R-84")["kind"] == "taken"


def test_photo_upload_through_the_server(server):
    import base64

    s = server.service
    code = s.new_pair_code()
    status, _h, raw = _call(server, "POST", "/api/pair", {"code": code, "name": "แอน 2", "role": "store"})
    token = json.loads(raw)["token"]
    jpeg = b"\xff\xd8\xff\xe0" + b"p" * 5000
    status, _h, raw = _call(server, "POST", "/api/photo", {"code": "RRS-T-022-R-84",
                                                            "data": base64.b64encode(jpeg).decode()}, token)
    assert status == 200 and json.loads(raw)["photo"]["kind"] == "taken"
    status, headers, raw = _call(server, "GET", "/api/image?code=RRS-T-022-R-84&v=1", token=token)
    assert status == 200 and raw == jpeg and headers["Content-Type"] == "image/jpeg"
    status, _h, raw = _call(server, "GET", "/api/item?code=RRS-T-022-R-84", token=token)
    item = json.loads(raw)
    assert item["has_image"] and item["photo"]["version"]


def test_scanned_code_finds_its_drawing_and_picture_by_the_code_matching(demo, tmp_path):
    """The QR of a ticket or a shelf label carries the stock code (RRS-A-039-NO1-PR); the drawing and the standard
    Part List call the part RRS-T-039 เต้า1 - the automatic code matching (part_match) ties them: แบบ 2D and
    รูปประกอบจริง show for the stock code too."""
    from partlist_studio.core.company_files import ModelBOM, ModelRow
    from partlist_studio.core.stock import StockItem

    state, s = demo
    state.stock.items.append(StockItem(code="RRS-A-039-NO1-PR", name="เต้าพื้นเรียบเบอร์ 1", unit="ชิ้น", on_hand=3))
    square = [[(0.0, 0.0), (120.0, 0.0), (120.0, 80.0), (0.0, 80.0)]]
    state.flats.add_parts([Part(part_no="RRS-T-039", name="เต้า1", qty=1, thickness=3, material="SS400",
                                outline=square)])
    picture = tmp_path / "tao.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"t" * 40)
    state.models = [ModelBOM("RRS-T-SET", rows=[ModelRow(item_no="9", codes=["RRS-T-039"], name="เต้า1",
                                                        image=str(picture))])]
    s.bump("pc")
    item = s.item_json("RRS-A-039-NO1-PR")
    assert item["has_outline"] and item["size"].startswith("120")
    assert item["photo"]["has"] and item["photo"]["kind"] == "standard" and "ลำดับ 9" in item["photo"]["source"]
    assert s.outline("RRS-A-039-NO1-PR")
    found = s.resolve(["RRS1|I|RRS-A-039-NO1-PR|P-FIX-01"])[0]
    assert found["item"]["has_outline"] and found["item"]["photo"]["has"]


def test_issue_and_receive_from_a_phone_wait_for_the_pc(demo):
    """เบิก / รับ สต็อก: a phone asks for an issue or a receipt; nothing changes until the store confirms on the PC,
    which posts the document; the documents of the PC can be read on the phone."""
    state, s = demo
    device, _t = _pair(s)
    viewer, _t = _pair(s, "ผู้จัดการ", "viewer")
    stock = {i.code: i for i in state.stock.items}
    before = stock["RRS-T-022-L-84"].on_hand
    with pytest.raises(MobileError):
        s.submit_doc(device, "AJ", [{"code": "RRS-T-022-L-84", "qty": 1}])  # not a document a phone asks for
    with pytest.raises(MobileError):
        s.submit_doc(viewer, "PD", [{"code": "RRS-T-022-L-84", "qty": 1}])
    sub = s.submit_doc(device, "PD", [{"code": "RRS-T-022-L-84", "qty": 2}, {"code": "RRS-T-022-L-84", "qty": 1}],
                       "SO6910-015", "ใช้ประกอบคันที่ 1")
    assert sub["kind"] == "doc" and sub["lines"][0]["qty"] == 3 and len(sub["lines"]) == 1  # twice: one line
    assert "เบิกไปผลิต" in sub["summary"] and stock["RRS-T-022-L-84"].on_hand == before
    doc = s.confirm(sub["id"], "แอน 1")
    assert doc.doc_type == "PD" and doc.job == "SO6910-015" and doc.status == "บันทึกแล้ว"
    assert stock["RRS-T-022-L-84"].on_hand == before - 3
    rec = s.submit_doc(device, "RR", [{"code": "RRS-A-033", "qty": 10}])
    draft = s.confirm(rec["id"], post=False)
    assert draft.status == "ร่าง" and draft.doc_type == "RR"
    docs = s.docs()
    assert docs[0]["doc_no"] == draft.doc_no and docs[1]["doc_no"] == doc.doc_no
    one = s.doc(doc.doc_no)
    assert one["lines"][0]["code"] == "RRS-T-022-L-84" and one["lines"][0]["qty"] == 3
    assert "doc_types" in s.hello(device) and "PD" in s.hello(device)["doc_types"]


def test_part_tracking_step_by_step(demo):
    """ติดตามสถานะรายชิ้น: each step of one part of a job with done / waiting / spoilt, who recorded and when."""
    state, s = demo
    device, _t = _pair(s, "ช่างพับ", "station", "พับ")
    job = next(j for j in state.jobs if any(p.route for p in j.parts))
    i = next(k for k, p in enumerate(job.parts) if p.route and p.waiting())
    part = job.parts[i]
    step = next(iter(part.waiting()))
    s.record(device, job.job_no, i, step, 1, "ทดสอบ")
    track = s.part_track(job.job_no, i)
    first = track["steps"][0]
    assert first["step"] == part.route[0] and first["of"] == part.to_make
    assert track["history"][0]["by"] == "ช่างพับ" and track["history"][0]["step"] == step
    assert any(st["step"] == step and st["last"] for st in track["steps"])
    assert track["job_no"] == job.job_no and "photo" in track
    with pytest.raises(MobileError):
        s.part_track(job.job_no, 999)


def test_count_sample_kept_on_the_pc(demo):
    import base64
    _state, s = demo
    device, _t = _pair(s, "แอน", "store")
    jpg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"x" * 100).decode()
    out = s.save_count_sample(device, jpg, {"tap": [10, 20], "found": 12, "real": 3, "secret": "dropped"})
    folder = s.data_dir / "count_samples"
    assert (folder / out["file"]).is_file()
    info = json.loads((folder / out["file"].replace(".jpg", ".json")).read_text(encoding="utf-8"))
    assert info["found"] == 12 and info["real"] == 3 and info["by"] == "แอน" and "secret" not in info
    with pytest.raises(MobileError):
        s.save_count_sample(device, "data:image/png;base64,iVBORw0KGgo=")
