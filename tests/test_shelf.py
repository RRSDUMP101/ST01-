"""One set of data on several PCs: the records (core/shelf.py) and what AppState does with them - two or three programs in one
process, joined by a small link that sends everything as text, as the network does."""

import importlib
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
import time
from dataclasses import MISSING, fields

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import ROOT  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from partlist_studio.core import access, fileio, shelf  # noqa: E402
from partlist_studio.core.access import Perm  # noqa: E402
from partlist_studio.core.company_files import ModelBOM, ModelRow  # noqa: E402
from partlist_studio.core.laser import CutProgram, FlatPattern  # noqa: E402
from partlist_studio.core.mobile import Device, MobileService, Submission  # noqa: E402
from partlist_studio.core.movements import ST_CANCELLED, ST_DRAFT, ST_POSTED, DocLine, StockDoc  # noqa: E402
from partlist_studio.core.production import DONE, Job, JobPart, RawUse, cancelled_counts, mark_document  # noqa: E402
from partlist_studio.core.purchasing import RequestLine  # noqa: E402
from partlist_studio.core.shelf import AlreadyDone, NotSaved, key_of, kind_of  # noqa: E402
from partlist_studio.core.stock import StockItem, StockList  # noqa: E402
from partlist_studio.core.store_map import Rack  # noqa: E402
from partlist_studio.core.xref import XrefEntry  # noqa: E402
from partlist_studio.ui import state as state_mod  # noqa: E402
from partlist_studio.ui.state import AppState  # noqa: E402

SRC = "คลังทดสอบ"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _own_settings(app):
    app.setOrganizationName("RRS-tests")
    app.setApplicationName("ShelfTests")
    state_mod.Settings().q.clear()
    yield
    state_mod.Settings().q.clear()


class Link:
    """What ui/pc_link.PcLink is to the state: everything goes as text to the main PC and back."""

    def __init__(self, joined, main, actor=access.OPEN, host="PC-2"):
        self.state, self.main, self.actor, self.host = joined, main, actor, host
        self.online, self.why_not, self.lost, self.asked, self.n = True, "", 0, [], 0
        joined.link = self
        joined.set_actor(actor)
        self.feed()

    def _answer(self, answer):
        answer = json.loads(json.dumps(answer))
        if self.lost:
            self.lost -= 1
            raise NotSaved("สัญญาณหลุด")
        if answer.get("snapshot"):
            self.state.take_snapshot(*json.loads(json.dumps(self.main.snapshot())))
        else:
            self.state.take(answer["rev"], answer["records"])
        return answer.get("answer")

    def _send(self, fn, op=""):
        if not self.online:
            raise NotSaved(state_mod.OFFLINE)
        self.n += 1
        self.op = op or f"{self.host}:{self.n}"
        try:
            return self._answer(fn(self.op))
        except access.AccessDenied as e:
            raise NotSaved(str(e)) from e
        except NotSaved as e:
            self.feed()  # the newest values are on the screen before the person reads why
            raise NotSaved.from_json(json.loads(json.dumps(e.to_json()))) from None

    def commit(self, changes, log, strict=()):
        self.asked.append(("commit", changes))
        changes, log = json.loads(json.dumps([changes, log]))
        self._send(lambda op: self.main.commit_remote(op, self.state.rev, changes, list(strict), log, self.actor, self.host))

    def do(self, name, op="", **args):
        if name not in state_mod.FREE_COMMANDS:
            self.state.save_now()
        self.asked.append((name, args))
        args = json.loads(json.dumps(args))
        return self._send(lambda x: self.main.remote_do(x, self.state.rev, name, args, self.actor, self.host), op)

    def feed(self):
        lost, self.lost = self.lost, 0
        self._answer(self.main.changes_since(self.state.rev))
        self.lost = lost


def fill(s, folder=None) -> None:
    """A little of every kind of record."""
    root = s.data_dir()
    (root / "images" / "M").mkdir(parents=True, exist_ok=True)
    picture = str(root / "images" / "M" / "ฝา 1.png")
    s.stock_sources = {
        SRC: StockList(
            items=[
                StockItem(code="T-001", name="ฝา", on_hand=10, min_qty=2, unit="ชิ้น", extra={"x": 1, "y": "ก"}),
                StockItem(code="T-002", name="เสา", on_hand=5),
                StockItem(code="T-003", name="แผ่น", on_hand=100, unit="แผ่น"),
            ]
        ),
        "รายการ": StockList(items=[StockItem(code="T-001", name="ฝา", material="SS400")], has_quantities=False),
    }
    s.active_sources = [SRC, "รายการ"]
    s._merge_stock()
    s.models = [ModelBOM("M1", "แบบ 1", [ModelRow("1", codes=["T-001"], name="ฝา", image=picture)], "f.xlsx")]
    s.xref.entries = [XrefEntry("T-001", "01-0001", "ฝา", confirmed=True)]
    s.raw_uses = [RawUse("T-001", "T-003", "แผ่น", 0.25, "แผ่น")]
    job = Job(
        "SO-1/2",
        "M1",
        parts=[
            JobPart("1", "T-001", "ฝา", 2, 4, image=picture, route=["ตัด", "พับ"]),
            JobPart("2", "T-002", "เสา", 1, 3, route=["ตัด"]),
        ],
    )
    s.jobs = [job]
    job.record(job.parts[0], "ตัด", 3)
    s.flats.flats["T001"] = FlatPattern("T-001", outline=[[(0.0, 0.0), (10.0, 0.0), (10.0, 5.0)]])
    s.cut_queue.programs = [
        CutProgram(
            "LC6901-0001",
            "SS400",
            "STEEL",
            3,
            1219,
            2438,
            items={
                "a": {
                    "code": "T-001",
                    "width": 10.0,
                    "height": 5.0,
                    "outline": [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]],
                    "bends": [],
                }
            },
            placements=[{"key": "a", "x": 0, "y": 0, "w": 10, "h": 5, "rotated": False}],
        )
    ]
    s.cut_queue.counters = {"LC6901": 1}
    s.catalog.groups, s.catalog.locations = {"T001": "SIDE"}, {"T001": "P-01"}
    s.counts.record("T-002", 5, 5, "ผู้นับ", "2026-01-02T08:00:00")
    s.counts.day, s.counts.keys, s.counts.why = "2026-01-02", ["T002"], {"T002": "never"}
    s.requests.new([RequestLine("T-002", "เสา", 4)], "2026-01-02")
    s.post_doc(s.ledger.new_doc("RR", [DocLine("T-002", "เสา", 1)], date="2026-01-02"))
    s.ledger.new_doc("PD", [DocLine("T-001", "ฝา", 2)], job="SO-1/2", remark="จ่ายชิ้นส่วนประกอบกระบะ", date="2026-01-02")


def phones(s) -> MobileService:
    m = MobileService(s, s.data_dir() / "mobile")
    if s.mobile is not m:
        s.attach_mobile(m)
    return m


@pytest.fixture()
def main(app, tmp_path):
    s = AppState(data_dir=tmp_path / "main")
    m = phones(s)
    fill(s)
    m.data.inbox.append(Submission("a1", "doc", "มือถือ 1", lines=[{"code": "T-001", "qty": 1}], step="OU"))
    m.data.devices.append(Device("d1", "มือถือ 1", token_hash="SECRET-HASH", last_ip="10.0.0.9"))
    m.data.store_map.racks.append(Rack("P", "ชั้น", slots=5))
    m.data.photos["T001"] = {"file": "T001-1.jpg", "code": "T-001", "by": "มือถือ 1", "when": "2026-01-02"}
    m.data.options["online_token"] = "SECRET-TOKEN"
    s.settings.set("express/warehouse", "ST01")
    s.start_sharing()
    s.save_mobile()
    s.save_library()
    return s


def joined(tmp_path, main, name="PC-2", actor=access.OPEN):
    s = AppState(data_dir=tmp_path / name)
    s.join(main.lib_id)
    phones(s)
    Link(s, main, actor, name)
    return s


def texts(s) -> dict:
    """All records of a program as they are in its memory, without their places."""
    return (
        {k: json.loads(shelf.cut_place(t)[0]) for k, t, _s in shelf.Shelf(s).records()}
        if s.shelf is None
        else {k: json.loads(shelf.cut_place(t)[0]) for k, t, _s in s.shelf.records()}
    )


def equal(*states) -> None:
    first = texts(states[0])
    for other in states[1:]:
        assert texts(other) == first
    for s in states:
        assert not s.shelf.diff(), "nothing is left unsaved"


def item(s, code):
    return next(i for i in s.stock_sources[SRC].items if i.code == code)


# ---- the records ---------------------------------------------------------------------------------------------------------
def test_records_put_on_an_empty_state_give_the_same_program(app, tmp_path, main):
    for f in (main.settings.shared_values(),):
        assert f["express/warehouse"] == "ST01"
    rev, records = main.snapshot()
    kinds = {kind_of(k) for k in records}
    assert kinds == set(state_mod.KIND_SECTIONS), "a little of every kind"
    b = joined(tmp_path, main)
    assert b.rev == main.rev
    equal(main, b)
    assert b.settings.get("express/warehouse", "01") == "ST01" and [i.code for i in b.stock.items] == [
        i.code for i in main.stock.items
    ]
    assert "SECRET" not in json.dumps(records) and not b.mobile.data.devices[0].token_hash
    # pictures: another folder on every PC, the file keeps ordinary paths
    assert "@data/images/M/ฝา 1.png" in records[key_of("model", "M1")]
    assert b.models[0].rows[0].image == str(b.data_dir() / "images" / "M" / "ฝา 1.png") == b.jobs[0].parts[0].image
    main.save_library()
    assert "@data" not in (main.data_dir() / "library.json").read_text("utf-8")
    again = json.loads((main.data_dir() / "library.json").read_text("utf-8"))
    assert again["models"][0]["rows"][0]["image"] == main.models[0].rows[0].image
    for bad in ("@data/../x.png", "@data/a/../../x", "@data//etc/x", "@data/C:/x"):
        assert shelf.local_path(bad, tmp_path) == bad  # leads nowhere


def test_every_field_is_in_the_records(app, main):
    """A field added later is shared (or named here), or this test says so."""
    not_shared = {"Device": set(shelf.SECRET_DEVICE), "Job": {"parts", "log"}, "StockList": {"items"}}
    records = {k: json.loads(t) for k, t in main.snapshot()[1].items()}
    where = {
        "StockItem": "item",
        "StockList": "source",
        "StockDoc": "doc",
        "Movement": "move",
        "Job": "job",
        "JobPart": "part",
        "LogEntry": "log",
        "ModelBOM": "model",
        "XrefEntry": "xref",
        "RawUse": "raw",
        "FlatPattern": "flat",
        "CutProgram": "cut",
        "LastCount": "count",
        "Request": "req",
        "Device": "device",
        "Submission": "inbox",
        "Rack": "rack",
    }
    inside = {"DocLine": ("doc", "lines"), "ModelRow": ("model", "rows"), "RequestLine": ("req", "lines")}
    for cls in shelf.record_classes():
        names = {f.name for f in fields(cls)}
        if cls.__name__ in inside:
            kind, table = inside[cls.__name__]
            row = next(r for k, r in records.items() if kind_of(k) == kind)[table][0]
            assert set(row) == names, cls.__name__
            continue
        record = next(r for k, r in records.items() if kind_of(k) == where[cls.__name__])
        assert set(record) - {"#"} == names - not_shared.get(cls.__name__, set()), cls.__name__
        for f in fields(cls):
            if f.name == "uid":
                assert not f.compare
    plan = {k.split(shelf.SEP)[1] for k in records if kind_of(k) == "plan"}
    assert plan | {"last"} == {f.name for f in fields(type(main.counts))}
    main.stop_sharing()
    main.save_library()
    alone = json.loads((main.data_dir() / "library.json").read_text("utf-8"))
    shared = json.loads(shelf.library_text({}, main.data_dir()))
    assert set(alone) - {"shared"} == set(shared)
    assert set(main.mobile.data.to_dict()) - {"options"} == set(json.loads(shelf.mobile_text({})))
    assert MISSING is not None and len(shelf.schema_id()) == 12


def test_a_pc_alone_saves_as_before(app, tmp_path):
    s = AppState(data_dir=tmp_path / "one")
    fill(s)
    assert s.role == "alone" and s.shelf is None and s.link is None and not (tmp_path / "one" / "sharing.json").exists()
    s.save_library()
    text = (tmp_path / "one" / "library.json").read_text("utf-8")
    assert '"uid"' not in text and '"shared"' not in text
    s.save_library()
    assert (tmp_path / "one" / "library.json").read_text("utf-8") == text
    with s.one_save():
        s.catalog.set_location("T-002", "P-09")
        s.save_catalog()
        assert (tmp_path / "one" / "library.json").read_text("utf-8") == text  # one write, at the end
    assert "P-09" in (tmp_path / "one" / "library.json").read_text("utf-8")


OLD_READER = """
import json, sys
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
from partlist_studio.ui.state import AppState
from partlist_studio.core.mobile import MobileData
import partlist_studio, pathlib
assert pathlib.Path(partlist_studio.__file__).is_relative_to(sys.argv[1])
s = AppState(data_dir=sys.argv[2])
assert not s.library_problem, s.library_problem
m = MobileData.load(pathlib.Path(sys.argv[2]) / "mobile" / "mobile.json")
print(json.dumps({"items": [[i.code, i.on_hand] for i in s.stock.items], "docs": [[d.doc_no, d.status, len(d.lines)] for d in s.ledger.docs],
  "moves": len(s.ledger.movements), "counters": s.ledger.counters, "jobs": [[j.job_no, [[p.code, p.done, p.issued] for p in j.parts], len(j.log)] for j in s.jobs],
  "models": [[m.name, m.rows[0].image] for m in s.models], "xref": [e.code_b for e in s.xref.entries], "raw": [r.qty for r in s.raw_uses],
  "flats": list(s.flats.flats), "cuts": [p.no for p in s.cut_queue.programs], "places": s.catalog.locations, "groups": s.catalog.groups,
  "counted": list(s.counts.last), "reqs": [r.no for r in s.requests.requests], "inbox": [x.id for x in m.inbox],
  "hashes": [d.token_hash for d in m.devices]}))
s.save_library()
"""


def _summary(s) -> dict:
    return json.loads(
        json.dumps(
            {
                "items": [[i.code, i.on_hand] for i in s.stock.items],
                "docs": [[d.doc_no, d.status, len(d.lines)] for d in s.ledger.docs],
                "moves": len(s.ledger.movements),
                "counters": s.ledger.counters,
                "jobs": [[j.job_no, [[p.code, p.done, p.issued] for p in j.parts], len(j.log)] for j in s.jobs],
                "models": [[m.name, m.rows[0].image] for m in s.models],
                "xref": [e.code_b for e in s.xref.entries],
                "raw": [r.qty for r in s.raw_uses],
                "flats": list(s.flats.flats),
                "cuts": [p.no for p in s.cut_queue.programs],
                "places": s.catalog.locations,
                "groups": s.catalog.groups,
                "counted": list(s.counts.last),
                "reqs": [r.no for r in s.requests.requests],
                "inbox": [x.id for x in s.mobile.data.inbox],
                "hashes": [d.token_hash for d in s.mobile.data.devices],
            }
        )
    )


def test_the_version_before_opens_the_new_file_and_the_other_way(app, tmp_path, main):
    """The updater can go back to the version before: it must read what this one wrote."""
    try:  # the last version whose AppState knew nothing of sharing
        log = subprocess.run(
            ["git", "log", "--format=%H", "--diff-filter=A", "--", "src/partlist_studio/core/shelf.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.split()
        packed = subprocess.run(
            ["git", "archive", f"{log[-1]}^" if log else "HEAD", "src/partlist_studio"],
            cwd=ROOT,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("no history of the program here (a copy without git, or a shallow one)")
    with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        tar.extractall(tmp_path / "old", filter="data")
    assert not (tmp_path / "old" / "src" / "partlist_studio" / "core" / "shelf.py").exists()
    main.run_remote("d1:1", None, lambda: main.save_catalog() or main.catalog.set_location("T-003", "P-03") or {"ok": True})
    want = _summary(main)
    assert "shared" in json.loads((main.data_dir() / "library.json").read_text("utf-8"))
    out = subprocess.run(
        [sys.executable, "-c", OLD_READER, str(tmp_path / "old" / "src"), str(main.data_dir())],
        capture_output=True,
        text=True,
        timeout=100,
        env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "cfg")},
    )
    assert out.returncode == 0, out.stderr[-1500:]
    assert json.loads(out.stdout) == want
    text = (main.data_dir() / "library.json").read_text("utf-8")
    assert '"uid": "' not in text  # written by the old version, without the names of records
    new = AppState(data_dir=main.data_dir())
    phones(new)
    assert _summary(new) == want and new.role == "main" and new.lib_id == main.lib_id and new.rev != main.rev
    assert all(i.uid for i in new.stock_sources[SRC].items)


# ---- saving on the main PC -------------------------------------------------------------------------------------------------
def test_no_change_is_no_write(app, main, monkeypatch):
    written = []
    real = fileio.atomic_write_text
    monkeypatch.setattr(
        fileio, "atomic_write_text", lambda path, *a, **k: written.append(os.path.basename(path)) or real(path, *a, **k)
    )
    rev = main.rev
    main.save_library()
    main.save_mobile()
    assert not written and main.rev == rev
    item(main, "T-001").on_hand = 10.0  # the same number
    main.stock_sources[SRC].items[0].extra = {"y": "ก", "x": 1.0}
    main.save_library()
    assert not written and main.rev == rev
    item(main, "T-002").remark = "ใหม่"
    main.save_library()
    assert written == ["library.json"] and main.rev != rev  # mobile.json is not touched
    written.clear()
    main.mobile.data.inbox[0].text = "แก้"
    main.save_mobile()
    assert written == ["mobile.json"]
    written.clear()
    (main.data_dir() / "library.json").unlink()
    main.save_library()
    assert written == ["library.json"]
    main.settings.set("match/nearest", "0")
    assert written == ["library.json"] and main.changes_since(rev)["records"][key_of("set", "match/nearest")]


def test_a_change_is_small(app, main):
    before = main.rev
    main.record_parts(main.jobs[0], [(main.jobs[0].parts[0], "พับ", 2)])
    changed = main.changes_since(before)["records"]
    assert sorted(kind_of(k) for k in changed) == ["log", "part"]
    before = main.rev
    main.stock_sources[SRC].items.insert(1, StockItem(code="T-0015"))  # between two others: only it is sent
    main.save_library()
    assert [json.loads(t)["code"] for t in main.changes_since(before)["records"].values()] == ["T-0015"]


@pytest.mark.parametrize("which", ["library", "mobile", "both"])
def test_a_failed_write_takes_everything_back(app, main, monkeypatch, which):
    before, files = texts(main), {n: (main.data_dir() / n).read_bytes() for n in ("library.json", "mobile/mobile.json")}
    rev, it, doc = main.rev, item(main, "T-001"), main.ledger.docs[-1]

    def full(*_a, **_k):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(fileio, "atomic_write_text", full)
        m.setattr(fileio.os, "fsync", full)
        with pytest.raises(NotSaved) as e:
            with main.one_save("op-1"):
                if which != "mobile":
                    main.post_job_doc(doc)
                    main.jobs[0].parts.pop()
                if which != "library":
                    main.mobile.data.inbox[0].status = "ยืนยันแล้ว"
                    main.mobile.data.photos.clear()
                    main.save_mobile()
        assert "ดิสก์" in e.value.text
    assert texts(main) == before and main.rev == rev and not main.shelf.diff()
    assert (
        item(main, "T-001") is it and it.on_hand == 10 and main.ledger.docs[-1] is doc and doc.status == ST_DRAFT
    )  # the same objects
    assert files == {n: (main.data_dir() / n).read_bytes() for n in files} and not list(main.data_dir().rglob("*.tmp"))
    assert not main.op_answer("op-1")[0] and not [r for r in main.audit.records() if r["obj"]["id"] == doc.doc_no]
    assert main.post_job_doc(doc) == [] and it.on_hand == 8  # and then it goes


def test_an_error_in_the_middle_keeps_nothing(app, main):
    before = texts(main)
    with pytest.raises(ZeroDivisionError), main.one_save():
        main.post_job_doc(main.ledger.docs[-1])
        main.requests.new([RequestLine("T-001", "ฝา", 1)])
        1 / 0  # noqa: B018
    assert texts(main) == before and not main.shelf.diff()


def test_the_pages_are_told_once(app, main):
    app.processEvents()
    heard = []
    for name in (
        "stock_changed",
        "ledger_changed",
        "jobs_changed",
        "raw_changed",
        "settings_changed",
        "mobile_changed",
        "catalog_changed",
    ):
        getattr(main, name).connect(lambda *_a, n=name: heard.append(n))
    main.raw_uses[0].qty = 0.5
    main.save_library()  # a page that saves and tells nobody
    app.processEvents()
    assert heard == ["raw_changed"]
    heard.clear()
    main.catalog.set_location("T-002", "P-07")
    main.save_catalog()
    app.processEvents()
    assert heard == ["catalog_changed"]
    heard.clear()
    main.post_job_doc(main.ledger.docs[-1])
    app.processEvents()
    assert sorted(heard) == ["jobs_changed", "ledger_changed", "stock_changed"]
    heard.clear()
    main.emit_sections({"raw", "settings"})
    assert heard == ["raw_changed", "settings_changed"]


def test_finding_and_writing_is_faster_than_writing_everything(app, tmp_path):
    s = AppState(data_dir=tmp_path / "big")
    s.stock_sources[SRC] = StockList(
        items=[StockItem(code=f"T-{n:05d}", name=f"ชิ้น {n}", on_hand=n, extra={"a": n}) for n in range(5000)]
    )
    s.active_sources = [SRC]
    s.ledger.docs = [StockDoc("PD", f"PD-{n}", lines=[DocLine(f"T-{n:05d}", "ชิ้น", 1) for _x in range(8)]) for n in range(1500)]
    s.jobs = [
        Job(f"SO-{n}", parts=[JobPart(f"{x}", f"T-{x:05d}", "ชิ้น", 1, 2, route=["ตัด", "พับ"], done={"ตัด": 1.0}) for x in range(40)])
        for n in range(100)
    ]
    s.flats.flats = {f"T{n}": FlatPattern(f"T-{n}", outline=[[(float(x), 0.5) for x in range(60)]]) for n in range(400)}
    s._merge_stock()

    def best(fn, times=4):
        took = []
        for n in range(times):
            s.stock_sources[SRC].items[n].on_hand += 1
            at = time.perf_counter()
            fn()
            took.append(time.perf_counter() - at)
        return min(took)

    today = best(s._write_alone)
    s.start_sharing()
    now = best(s.save_library)
    print(f"{today * 1000:.0f} ms -> {now * 1000:.0f} ms")
    assert now < today


# ---- several PCs ---------------------------------------------------------------------------------------------------------
def test_changes_of_two_pcs_are_both_kept(app, tmp_path, main):
    b, c = joined(tmp_path, main), joined(tmp_path, main, "PC-3")
    seen = item(b, "T-001"), b.jobs[0].parts[0]
    item(b, "T-001").min_qty = 7
    b.save_library()
    item(c, "T-001").max_qty = 90  # another field of the same item, not knowing of the first
    c.save_library()
    b.jobs[0].parts[0].done["ตัด"] = 2.0  # another step of the same part
    b.save_jobs()
    c.jobs[0].parts[0].done["พับ"] = 1.0
    c.save_jobs()
    item(main, "T-001").remark = "หลัก"
    main.save_library()
    b.link.feed()
    c.link.feed()
    equal(main, b, c)
    assert (seen[0].min_qty, seen[0].max_qty, seen[0].remark, seen[1].done) == (7, 90, "หลัก", {"ตัด": 2.0, "พับ": 1.0})
    assert item(b, "T-001") is seen[0] and b.jobs[0].parts[0] is seen[1], "an open window keeps its object"


def test_the_same_field_twice_is_refused_as_a_whole(app, tmp_path, main):
    b, c = joined(tmp_path, main), joined(tmp_path, main, "PC-3")
    item(b, "T-001").min_qty = 7
    b.save_library()
    item(c, "T-001").min_qty = 9
    item(c, "T-002").min_qty = 9
    with pytest.raises(NotSaved) as e:
        c.save_library()
    clash = e.value.clashes[0]
    assert (
        (clash.why, clash.field, clash.yours, clash.now) == ("moved", "min_qty", 9, 7)
        and "PC-2" in clash.by
        and len(clash.when) == 19
    )
    assert "T-001 · Min ถูกแก้เป็น 7" in e.value.text and "ที่คุณใส่: 9" in e.value.text
    assert item(c, "T-001").min_qty == 7 and item(c, "T-002").min_qty == 0 == item(main, "T-002").min_qty
    equal(main, b, c)


def test_what_is_typed_and_not_saved_stays_and_clashes_later(app, tmp_path, main):
    b = joined(tmp_path, main)
    doc = b.ledger.docs[-1]
    doc.remark, doc.department = "พิมพ์ค้าง", "ก"
    other = main.ledger.docs[-1]
    other.remark, other.vendor = "จากเครื่องหลัก", "V"
    main.save_library()
    b.link.feed()
    assert (doc.remark, doc.department, doc.vendor) == ("พิมพ์ค้าง", "ก", "V")
    with pytest.raises(NotSaved) as e:
        b.save_library()
    assert e.value.clashes[0].field == "remark" and doc.remark == "จากเครื่องหลัก" and not doc.department
    equal(main, b)
    doc.remark = "แก้ใหม่"
    b.save_library()
    assert other.remark == "แก้ใหม่"


def test_deleted_edited_and_new_with_the_same_name(app, tmp_path, main):
    b, c = joined(tmp_path, main), joined(tmp_path, main, "PC-3")
    b.stock_sources[SRC].items = [i for i in b.stock_sources[SRC].items if i.code != "T-002"]
    b.rebuild_stock()
    item(c, "T-002").min_qty = 3
    with pytest.raises(NotSaved) as e:
        c.save_library()
    assert e.value.clashes[0].why == "gone" and [i.code for i in c.stock_sources[SRC].items] == ["T-001", "T-003"]
    item(c, "T-003").remark = "x"
    c.save_library()
    b.remove_items([item(b, "T-003")] if item(b, "T-003").remark else [])  # it did not hear of the change yet
    b.stock_sources[SRC].items.pop()
    with pytest.raises(NotSaved) as e:
        b.save_library()
    assert e.value.clashes[0].why == "moved" and item(b, "T-003").remark == "x"
    for s in (b, c):
        s.jobs.append(Job("SO-9", parts=[JobPart("1", "T-001", "ฝา", 1, 1)]))
    b.save_jobs()
    with pytest.raises(NotSaved) as e:
        c.save_jobs()
    assert e.value.clashes[0].why == "exists" and len(c.jobs) == 2
    # a job goes only with everything that is in it now
    c.link.feed()
    b.record_parts(b.jobs[0], [(b.jobs[0].parts[1], "ตัด", 1)])
    c.jobs.pop(0)
    with pytest.raises(NotSaved):
        c.save_jobs()
    c.jobs = [j for j in c.jobs if j.job_no != "SO-1/2"]
    c.save_jobs()
    b.link.feed()
    equal(main, b, c)
    assert [j.job_no for j in b.jobs] == ["SO-9"]


def test_an_import_never_wipes_out_a_document_saved_meanwhile(app, tmp_path, main):
    b = joined(tmp_path, main)
    main.post_job_doc(main.ledger.docs[-1])
    fresh = StockList(items=[StockItem(code=f"T-00{n}", name="ใหม่", on_hand=50) for n in range(1, 4)])
    with pytest.raises(NotSaved):
        b.add_stock_source(SRC, fresh)
    assert item(b, "T-001").on_hand == 8 == item(main, "T-001").on_hand
    equal(main, b)
    b.add_stock_source(
        SRC, StockList(items=[StockItem(code=c, name="ใหม่", on_hand=50) for c in ("T-003", "T-001", "T-001", "T-002")])
    )
    equal(main, b)
    assert (
        [i.code for i in main.stock_sources[SRC].items]
        == ["T-003", "T-001", "T-001", "T-002"]
        == [i.code for i in b.stock_sources[SRC].items]
    )


def test_offline_everything_can_be_seen_and_nothing_changed(app, tmp_path, main):
    b = joined(tmp_path, main)
    b.link.online = False
    assert b.can(Perm.VIEW) and b.can(Perm.EXPORT_COST) and not b.can(Perm.DOC_DRAFT) and not b.can(Perm.SETTINGS_ADMIN)
    b.save_library()  # nothing to save: no complaint
    item(b, "T-001").min_qty = 9
    b.log("item.edit", "item", "T-001")
    with pytest.raises(NotSaved):
        b.save_library()
    assert item(b, "T-001").min_qty == 2 and not b._logs
    for work in (
        lambda: b.post_job_doc(b.ledger.docs[-1]),
        lambda: b.settings.set("match/nearest", "0"),
        lambda: b.ledger.next_no("PD"),
        lambda: b.record_parts(b.jobs[0], [(b.jobs[0].parts[0], "พับ", 1)]),
    ):
        with pytest.raises(NotSaved):
            work()
    assert b.settings.get("match/nearest", "1") == "1"
    b.link.online = True
    equal(main, b)


def test_the_copy_of_a_joined_pc_and_going_back(app, tmp_path, main):
    own = AppState(data_dir=tmp_path / "PC-2")
    own.stock_sources["เดิม"] = StockList(items=[StockItem(code="OWN-1")])
    own.save_library()
    old = (tmp_path / "PC-2" / "library.json").read_bytes()
    b = joined(tmp_path, main)
    assert b.base_dir() == tmp_path / "PC-2" and b.data_dir() == tmp_path / "PC-2" / "shared" / main.lib_id
    write = b.copy_job()
    t = threading.Thread(target=write)
    t.start()
    t.join(5)
    text = (b.data_dir() / "library.json").read_text("utf-8")
    assert "SECRET" not in text + (b.data_dir() / "mobile" / "mobile.json").read_text("utf-8")
    again = AppState(data_dir=tmp_path / "PC-2")  # the main PC is off: the last copy
    phones(again)
    assert again.role == "joined" and again.settings.get("express/warehouse") == "ST01" and not again.can(Perm.DOC_DRAFT)
    assert texts(again) == texts(main) and again.jobs[0].parts[0].image.startswith(str(b.data_dir()))
    Link(again, main)
    equal(main, again)
    assert (tmp_path / "PC-2" / "library.json").read_bytes() == old
    again.leave()
    assert again.role == "alone" and [i.code for i in again.stock_sources["เดิม"].items] == ["OWN-1"] and not again.jobs
    assert AppState(data_dir=tmp_path / "PC-2").role == "alone"


def test_the_copy_becomes_the_data_of_all(app, tmp_path, main):
    b = joined(tmp_path, main)
    (b.data_dir() / "images" / "M").mkdir(parents=True, exist_ok=True)
    (b.data_dir() / "images" / "M" / "ฝา 1.png").write_bytes(b"png")
    b.copy_job()()
    (b.base_dir() / "library.json").write_text('{"models": []}', "utf-8")
    want, old = _summary(b), main.lib_id
    b.take_over()
    phones(b)
    assert b.role == "main" and b.lib_id not in ("", old) and b.link is None and b.data_dir() == b.base_dir()
    now = _summary(b)
    assert now.pop("hashes") == [] and now.pop("models") == [["M1", str(b.base_dir() / "images" / "M" / "ฝา 1.png")]]
    want.pop("hashes"), want.pop("models")
    assert now == want and os.path.isfile(b.models[0].rows[0].image)
    assert next((b.base_dir() / "backups").glob("before-takeover-*/library.json")).read_text("utf-8") == '{"models": []}'
    assert b.snapshot()[0] == b.rev


def test_the_ring_and_a_restart(app, tmp_path, main, monkeypatch):
    b = joined(tmp_path, main)
    old = main.rev
    got = []
    t = threading.Thread(target=lambda: got.append(main.wait_changes(old, 5)))
    t.start()
    main.catalog.set_location("T-003", "P-11")
    main.save_catalog()
    t.join(5)
    assert got[0]["rev"] == main.rev and list(got[0]["records"]) == [key_of("slot", "T003")] and got[0]["sections"] == ["catalog"]
    assert main.wait_changes(main.rev, 0.05) == {"rev": main.rev, "records": {}, "by": "", "sections": []}
    assert b.take(got[0]["rev"], got[0]["records"]) and not b.take(got[0]["rev"], {key_of("slot", "T003"): None})  # not newer
    assert b.catalog.locations["T003"] == "P-11"
    for bad in ("", "x", "zz:1", f"{main._boot}:999", f"{main._boot}:-1"):
        assert main.changes_since(bad) == {"snapshot": True}
    monkeypatch.setattr(state_mod, "RING_BYTES", 400)
    for n in range(6):
        item(main, "T-001").remark = f"{n}"
        main.save_library()
    assert main.changes_since(old) == {"snapshot": True} and len(main._ring) < 3
    main.jobs.clear()
    main.save_jobs()
    b.link.feed()
    equal(main, b)
    again = AppState(data_dir=main.base_dir())  # started again, with a file changed by an older version meanwhile
    phones(again)
    again.catalog.set_location("T-003", "P-12")
    again.save_catalog()
    b.link.main = again
    b.link.feed()
    equal(again, b)


def test_things_deleted_while_a_window_is_open(app, tmp_path, main):
    b = joined(tmp_path, main)
    open_ = [True]
    b.editing = lambda: open_[0]
    gone = item(b, "T-002")
    main.stock_sources[SRC].items = [i for i in main.stock_sources[SRC].items if i.code != "T-002"]
    item(main, "T-001").on_hand = 3
    main.rebuild_stock()
    b.link.feed()
    assert item(b, "T-002") is gone and item(b, "T-001").on_hand == 3  # numbers at once, the row a little later
    b.save_library()  # it is not sent as new
    assert main.rev == b.rev
    gone.min_qty = 4
    with pytest.raises(NotSaved) as e:
        b.save_library()
    assert e.value.clashes[0].why == "gone"
    open_[0] = False
    b.drop_held()
    equal(main, b)
    # and the other way round: not under the hands of the person at the main PC
    main.editing = lambda: True
    b.stock_sources[SRC].items = [i for i in b.stock_sources[SRC].items if i.code != "T-003"]
    with pytest.raises(NotSaved) as e:
        b.rebuild_stock()
    assert e.value.clashes[0].why == "busy_editing" and item(b, "T-003")
    main.editing = None


def test_the_refresher_gets_what_others_changed(app, tmp_path, main):
    b = joined(tmp_path, main)
    app.processEvents()

    class Wait:
        got = []

        def emit(self, sections):
            self.got.append(set(sections))

    main.refresher = Wait()
    b.post_job_doc(b.ledger.docs[-1])
    app.processEvents()
    assert set().union(*Wait.got) == {"stock", "ledger", "jobs"}


# ---- who may what -----------------------------------------------------------------------------------------------------------
def _user(role, name="สมมติ"):
    return access.user_actor("u1", name, [role])


@pytest.mark.parametrize(
    ("role", "ok", "no"),
    [
        ("viewer", [], ["item", "param", "doc", "job", "step", "model", "place", "setting", "request"]),
        ("production", ["doc", "step", "cut", "place", "request"], ["item", "param", "job", "model", "setting"]),
        ("store", ["item", "param", "doc", "step", "place", "request"], ["job", "model", "setting"]),
        ("planner", ["doc", "job", "step", "cut", "model", "place", "setting"], ["item", "param"]),
        ("purchasing", ["param", "model", "xref", "request"], ["item", "job", "setting"]),
        ("admin", ["item", "param", "doc", "job", "step", "cut", "model", "xref", "place", "setting", "request"], []),
    ],
)
def test_rights_of_a_joined_pc(app, tmp_path, main, role, ok, no):
    b = joined(tmp_path, main, actor=_user(role))

    def do(what):
        n = str(time.perf_counter_ns())
        if what == "item":
            item(b, "T-001").name += n
        elif what == "param":
            item(b, "T-001").min_qty += 1
        elif what == "doc":
            b.ledger.docs[-1].remark += n
        elif what == "job":
            b.jobs[0].customer += n
        elif what == "step":
            b.jobs[0].parts[0].done["ตัด"] = b.jobs[0].parts[0].done["ตัด"] % 3 + 1
        elif what == "cut":
            b.cut_queue.programs[0].cut_sheets += 1
        elif what == "model":
            b.models[0].title += n
        elif what == "xref":
            b.xref.entries[0].confirmed = not b.xref.entries[0].confirmed
        elif what == "place":
            b.catalog.set_location("T-003", n)
        elif what == "setting":
            b.settings.set("express/department", n)
        elif what == "request":
            b.requests.requests[0].remark += n
        b.save_library()

    for what in ok:
        do(what)
    for what in no:
        with pytest.raises(NotSaved) as e:
            do(what)
        assert e.value.clashes[0].why == "not_allowed", what
    equal(main, b)


def test_only_the_main_pc_writes_movements_numbers_and_what_saving_a_document_writes(app, main):
    draft, posted = main.ledger.docs[-1], main.ledger.docs[0]
    truth = main.shelf.truth
    move = next(k for k in truth if kind_of(k) == "move")
    part = next(k for k in truth if kind_of(k) == "part")
    log = next(k for k in truth if kind_of(k) == "log")
    d = key_of("doc", draft.doc_no)
    new = {**StockDoc("PD", "PD9999-0001").to_dict()}
    one = json.loads(truth[key_of("item", SRC, item(main, "T-001").uid)])
    bad = [
        {"k": move, "f": [["qty", None, 1, 5]]},
        {"k": move, "del": shelf.record_hash(truth[move])},
        {"k": key_of("move", "zz"), "new": {**json.loads(truth[move]), "uid": "zz"}},
        {"k": key_of("no", "PD6901"), "f": [["v", None, 1, 99]]},
        {"k": key_of("no", "PD7001"), "new": {"v": 5}},
        {"k": d, "f": [["status", None, ST_DRAFT, ST_POSTED]]},
        {"k": d, "f": [["express_no", None, "", "1"]]},
        {"k": d, "f": [["keyed_at", None, "", "x"]]},
        {"k": d, "f": [["marked", None, None, []]]},
        {"k": d, "f": [["doc_no", None, draft.doc_no, "Z"]]},
        {"k": key_of("doc", posted.doc_no), "f": [["remark", None, "", "x"]]},
        {"k": key_of("doc", posted.doc_no), "del": shelf.record_hash(truth[key_of("doc", posted.doc_no)])},
        {"k": key_of("doc", "PD9999-0001"), "new": {**new, "status": ST_POSTED}},
        {"k": key_of("doc", "PD9999-0002"), "new": new},
        {"k": part, "f": [["issued", None, 0, 5]]},
        {"k": log, "f": [["qty", None, 3, 5]]},
        {"k": log, "f": [["note", None, "", "x"]]},
        {"k": key_of("count", "T002"), "f": [["counted", None, 5, 1]]},
        {"k": key_of("plan", "per_day"), "f": [["v", None, 12, 30]]},
        {"k": key_of("inbox", "a1"), "f": [["status", None, "รอตรวจ", "x"]]},
        {"k": key_of("device", "d1"), "f": [["role", None, "station", "planner"]]},
        {"k": key_of("rack", "P"), "del": "x"},
        {"k": key_of("photo", "T001"), "del": "x"},
        {"k": key_of("user", "x"), "new": {"v": 1}},
        {"k": key_of("stock", "other"), "new": {"v": []}},
        {"k": key_of("item", SRC, "u9"), "new": {**one, "uid": "u9", "hack": 1}},
        {"k": key_of("item", SRC, "u9"), "new": {**one, "uid": "u9", "on_hand": "มาก"}},
        {"k": key_of("item", SRC, "u9"), "new": {**one, "uid": "u8"}},
        {"k": key_of("item", SRC, one["uid"]), "f": [["on_hand", None, 10, float("nan")]]},
        {"k": key_of("item", SRC, one["uid"]), "f": [["on_hand", "x", 10, 1]]},
        {"k": d, "f": [["lines", None, draft.to_dict()["lines"], [{"code": "T-001", "name": "", "qty": "x"}]]]},
        {"k": d, "f": "x"},
        {"k": d},
        {"k": 5},
        "x",
        {"k": d, "f": [["remark", None]]},
        {"k": "doc", "new": new},
        {"k": key_of("item", "ไม่มี", "u9"), "new": {**one, "uid": "u9"}},
    ]
    before, rev = texts(main), main.rev
    for n, change in enumerate(bad):
        fine = {"k": key_of("group", f"G{n}"), "new": {"v": "body"}}
        with pytest.raises(NotSaved) as e:
            main.commit_remote(f"op{n}", rev, [fine, change], [], [], access.OPEN, "PC-2")
        assert e.value.clashes[0].why == ("gone" if "ไม่มี" in str(change) else "not_allowed"), change
    assert texts(main) == before and main.rev == rev and not main._ops


def test_the_main_pc_writes_who_it_was(app, tmp_path, main):
    b = joined(tmp_path, main, actor=_user("store", "ผู้ใช้ ก"))
    doc = b.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)], created_by="คนอื่น")
    b.log("pr.close", "pr", "PR-1", {"x": 1}, {"x": 2})
    b.log("doc.post", "doc", "ปลอม")
    b.log("user.sign_in", "user", "ปลอม")
    b.save_library()
    assert main.ledger.docs[-1].created_by == "ผู้ใช้ ก" == doc.created_by
    b.post_job_doc(doc)
    assert doc.posted_by == "ผู้ใช้ ก" == main.ledger.find(doc.doc_no).posted_by
    rows = [r for r in main.audit.records() if r["host"] == "PC-2"]
    assert [r["action"] for r in rows] == ["pr.close", "doc.post"] and {r["actor"]["name"] for r in rows} == {"ผู้ใช้ ก"}
    assert not main.audit.verify() and not (b.base_dir() / "audit").exists()
    b.log("pr.po", "pr", "PR-1")  # nothing is saved after it: it goes by itself
    app.processEvents()
    assert main.audit.records()[-1]["action"] == "pr.po"
    b.log("doc.rekey", "doc", "x")  # a storekeeper does not key into Express: the main PC writes no such line
    app.processEvents()
    assert main.audit.records()[-1]["action"] == "pr.po"


# ---- once per request -------------------------------------------------------------------------------------------------------
def test_a_request_is_done_once_also_after_a_restart(app, main):
    calls = []

    def work():
        calls.append(1)
        item(main, "T-001").on_hand -= 1
        main.save_library()
        return {"left": item(main, "T-001").on_hand}

    assert main.run_remote("d1:77", None, work) == {"left": 9} == main.run_remote("d1:77", None, work)
    assert len(calls) == 1 and main.op_answer("d1:77") == (True, {"left": 9}) and main.op_answer("x") == (False, None)
    assert json.loads((main.data_dir() / "library.json").read_text("utf-8"))["shared"]["ops"][-1][0] == "d1:77"  # with its effect
    # only the phones' file changes: the id is in that one
    main.run_remote(
        "d1:78", None, lambda: main.mobile.data.inbox.append(Submission("b2", "problem", "x")) or main.save_mobile() or {"n": 1}
    )
    big = {"text": "ก" * 9000}
    main.run_remote("d1:79", None, lambda: item(main, "T-002").set("remark", "z") or main.save_library() or big)
    again = AppState(data_dir=main.base_dir())
    phones(again)
    assert again.run_remote("d1:77", None, work) == {"left": 9} and len(calls) == 1
    assert again.run_remote("d1:78", None, work) == {"n": 1} and again.run_remote("d1:79", None, work) == {"ok": True}
    assert item(again, "T-001").on_hand == 9 and sum(s.id == "b2" for s in again.mobile.data.inbox) == 1

    def wrong():
        item(again, "T-001").on_hand = 0
        again.save_library()
        raise ValueError("x")

    with pytest.raises(ValueError):
        again.run_remote("d1:80", None, wrong)
    assert item(again, "T-001").on_hand == 9 and not again.op_answer("d1:80")[0]
    for n in range(state_mod.KEEP_OPS + 5):
        again._remember(f"o{n}", {"n": n})
    assert len(again._ops) == state_mod.KEEP_OPS and sum(k is not None for _t, k in again._ops.values()) == state_mod.KEEP_ANSWERS


def test_a_phone_on_a_pc_alone_is_not_heard_twice_after_a_restart(app, tmp_path):
    s = AppState(data_dir=tmp_path / "one")
    fill(s)
    s.save_library()
    s.run_remote("d1:5", None, lambda: s.catalog.set_location("T-002", "P-1") or s.save_catalog() or {"ok": 1})
    again = AppState(data_dir=tmp_path / "one")
    assert again.role == "alone" and again.run_remote("d1:5", None, lambda: pytest.fail("twice")) == {"ok": 1}


def test_an_answer_that_got_lost(app, tmp_path, main):
    """The main PC saved it and the answer never came: the same request again gives the same answer, once."""
    b = joined(tmp_path, main)
    doc = b.ledger.docs[-1]
    b.link.lost = 1
    with pytest.raises(NotSaved):
        b.post_job_doc(doc)
    assert main.ledger.docs[-1].status == ST_POSTED
    answer = b.link.do("doc.post", op=b.link.op, doc=doc.doc_no, expect={})
    assert answer["doc_no"] == doc.doc_no and doc.status == ST_POSTED and item(main, "T-001").on_hand == 8
    equal(main, b)
    b.link.lost = 1
    item(b, "T-001").min_qty = 8
    with pytest.raises(NotSaved):
        b.save_library()
    changes = b.link.asked[-1][1]
    rev = main.rev
    b.link._send(lambda op: main.commit_remote(op, b.rev, changes, [], [], access.OPEN, "PC-2"), b.link.op)
    assert main.rev == rev and item(b, "T-001").min_qty == 8
    equal(main, b)


# ---- stock documents ---------------------------------------------------------------------------------------------------------
def test_two_people_take_from_the_same_shelf(app, tmp_path, main):
    b, c = joined(tmp_path, main), joined(tmp_path, main, "PC-3")
    for s, qty in ((b, 3), (c, 4)):  # c looked at 10 too
        s.post_job_doc(StockDoc("OU", lines=[DocLine("T-001", "ฝา", qty)]))
    b.link.feed()
    equal(main, b, c)
    new = main.ledger.docs[-2:]
    assert item(main, "T-001").on_hand == 3 == item(b, "T-001").on_hand and len({d.doc_no for d in new}) == 2
    assert [m.balance for m in main.ledger.movements[-2:]] == [7, 3]
    # there was enough when c looked, and there is not now
    b.post_job_doc(StockDoc("OU", lines=[DocLine("T-001", "ฝา", 2)]))
    n = len(main.ledger.docs)
    with pytest.raises(NotSaved) as e:
        c.post_job_doc(StockDoc("OU", lines=[DocLine("T-001", "ฝา", 3)]))
    assert "ยอด T-001 เพิ่งเปลี่ยนเป็น 1" in e.value.text and len(main.ledger.docs) == n == len(c.ledger.docs)
    equal(main, b, c)


def test_the_same_document_saved_twice(app, tmp_path, main):
    b = joined(tmp_path, main)
    mine, theirs = b.ledger.docs[-1], main.ledger.docs[-1]
    low = []
    b.went_low.connect(low.extend)
    item(main, "T-001").min_qty = 9
    main.save_library()
    b.link.feed()
    warnings = b.post_job_doc(mine)
    assert warnings == [] and low == ["T-001"] and mine.status == ST_POSTED and b.ledger.docs[-1] is mine
    part = main.jobs[0].parts[0]
    assert (
        part.issued == 2
        and item(main, "T-001").on_hand == 8
        and theirs.marked == [{"job": "SO-1/2", "at": 0, "uid": part.uid, "key": "T001", "field": "issued", "qty": 2}]
    )
    with pytest.raises(AlreadyDone):
        main.post_job_doc(theirs)
    mine.__dict__.update(status=ST_DRAFT)  # a screen that did not hear of it
    with pytest.raises(AlreadyDone) as e:
        b.link._send(lambda op: main.remote_do(op, b.rev, "doc.post", {"doc": mine.doc_no}, access.OPEN, "PC-2"))
    assert "ไม่ได้ตัดยอดซ้ำ" in e.value.text and "PC-2" not in mine.doc_no
    assert part.issued == 2 and item(main, "T-001").on_hand == 8
    mark_document(main.jobs[0], theirs)  # an old page that marks by itself
    assert part.issued == 2
    b.shelf.apply({k: main.shelf.truth[k] for k in b.shelf.truth}, whole=True)
    equal(main, b)


def test_a_new_document_of_a_window_keeps_its_object(app, tmp_path, main):
    b = joined(tmp_path, main)
    doc = StockDoc("PD", job="SO-1/2", remark="จ่ายชิ้นส่วน", lines=[DocLine("T-002", "เสา", 1)])
    b.post_job_doc(doc)
    assert (
        doc in b.ledger.docs
        and doc is b.ledger.docs[-1]
        and doc.status == ST_POSTED
        and doc.doc_no == main.ledger.docs[-1].doc_no
    )
    assert b.jobs[0].parts[1].issued == 1 and item(b, "T-002").on_hand == 5
    equal(main, b)
    with pytest.raises(access.AccessDenied):
        main.post_job_doc(StockDoc("AJ", lines=[DocLine("T-002", "เสา", 1)]), _user("store"))
    assert len(main.ledger.docs) == len(b.ledger.docs)


def test_cancelling_takes_back_the_stock_and_the_job(app, tmp_path, main):
    b = joined(tmp_path, main)
    part = main.jobs[0].parts[0]
    for n, qty in enumerate((3, 3)):  # 4 are needed: the second one counts 1 only
        b.post_job_doc(StockDoc("PD", job="SO-1/2", remark="จ่ายชิ้นส่วน", lines=[DocLine("T-001", "ฝา", qty)]))
        assert part.issued == (3, 4)[n]
    first, second = main.ledger.docs[-2:]
    rows = b.cancel_doc(b.ledger.find(second.doc_no), "ทดสอบ")
    assert [(r.code, r.field, r.now, r.after, r.doc_no) for r in rows] == [("T-001", "issued", 4, 3, second.doc_no)]
    assert part.issued == 3 == b.jobs[0].parts[0].issued and item(b, "T-001").on_hand == 7 and second.marked == []
    with pytest.raises(AlreadyDone):
        main.cancel_doc(second)
    main.cancel_doc(first, "ทดสอบ")
    assert part.issued == 0 and item(main, "T-001").on_hand == 10 and not main.cancelled_counts()
    job = main.jobs[0]
    main.record_parts(job, [(part, DONE, 0)])
    fr = StockDoc("FR", job="SO-1/2", lines=[DocLine("T-001", "ฝา", 4)])
    main.post_job_doc(fr)
    assert part.received == 4
    main.cancel_doc(fr, "ทดสอบ")
    assert part.received == 0 and main.audit.records()[-1]["after"]["taken_back"] == [
        {"code": "T-001", "field": "received", "qty": 4}
    ]
    draft = main.ledger.new_doc("OU", [DocLine("T-001", "ฝา", 1)])
    main.cancel_doc(draft)
    assert draft.status == ST_CANCELLED and item(main, "T-001").on_hand == 10
    b.link.feed()
    equal(main, b)


def test_documents_cancelled_by_an_older_version(app, tmp_path, main):
    """They still count on the job: shown first, and changed only when a person says so."""
    b = joined(tmp_path, main)
    job, part = main.jobs[0], main.jobs[0].parts[0]
    job.parts.append(JobPart("3", "T-001", "ฝา", 2, 4, route=["ตัด"]))  # the same code twice in the job
    main.save_jobs()

    def old(qty, cancelled=True):
        doc = main.ledger.new_doc("PD", [DocLine("T-001", "ฝา", qty)], job="SO-1/2", remark="จ่ายชิ้นส่วน")
        main.post_job_doc(doc)
        doc.marked = None
        if cancelled:
            main.ledger.cancel(doc, main.stock)
        main.save_library()
        return doc

    kept, first, second = old(1, False), old(2), old(4)
    assert (part.issued, job.parts[2].issued) == (4, 3)
    b.link.feed()
    rows = b.cancelled_counts()
    assert rows == main.cancelled_counts()
    assert [(r.doc_no, r.at, r.now, r.after) for r in rows] == [
        (first.doc_no, 2, 3, 1),
        (second.doc_no, 2, 1, 0),
        (second.doc_no, 0, 4, 1),
    ]
    assert part.issued == 4, "only shown"
    with pytest.raises(NotSaved):
        b.undo_cancelled([*rows[:2], type(rows[2])(**{**rows[2].__dict__, "now": 3})])
    assert part.issued == 4 and b.undo_cancelled(rows[1:2]) == 1  # one row of them, and the rest later
    assert (part.issued, job.parts[2].issued) == (4, 2) and second.marked is None
    rest = b.cancelled_counts()
    assert sum(r.qty for r in rest) == sum(r.qty for r in rows) - rows[1].qty and b.undo_cancelled(rest) == len(rest)
    assert first.marked == [] == second.marked
    assert (part.issued, job.parts[2].issued) == (1, 0) and not main.cancelled_counts() and not b.cancelled_counts()
    assert main.audit.records()[-1]["action"] == "job.undo_cancelled"
    main.cancel_doc(kept, "ทดสอบ")  # saved before, cancelled now: worked out carefully too
    assert part.issued == 0
    b.link.feed()
    equal(main, b)


def test_an_old_cancelled_document_never_takes_what_others_explain(app):
    job = Job("J", parts=[JobPart("1", "A", "a", 1, 10, issued=6)])
    line = [DocLine("A", "a", 6)]
    live = StockDoc("PD", "PD1", job="J", remark="ชิ้นส่วน", lines=line, status=ST_POSTED, posted_at="2026-01-01")
    gone = StockDoc("PD", "PD2", job="J", remark="ชิ้นส่วน", lines=line, status=ST_CANCELLED, posted_at="2026-01-02")
    assert cancelled_counts([job], [live, gone]) == []  # 6 are issued, and the saved one is 6
    job.parts[0].issued = 10
    assert [(r.now, r.after) for r in cancelled_counts([job], [live, gone])] == [(10, 6)]
    assert [(r.now, r.after) for r in cancelled_counts([job], [gone])] == [(10, 4)]  # never more than it had
    never = StockDoc("PD", "PD3", job="J", remark="ชิ้นส่วน", lines=line, status=ST_CANCELLED)  # a draft that was cancelled
    raw = StockDoc("PD", "PD4", job="J", remark="วัตถุดิบ", lines=line, status=ST_CANCELLED, posted_at="2026-01-02")
    assert cancelled_counts([job], [never, raw]) == []


def test_numbers_come_from_the_main_pc(app, tmp_path, main):
    b, c = joined(tmp_path, main), joined(tmp_path, main, "PC-3")
    b.jobs[0].customer = "ยังไม่บันทึก"
    nos = [s.ledger.next_no("PD") for s in (b, c, main, b)] + [b.cut_queue.next_no(), c.cut_queue.next_no()]
    nos += [b.requests.new([]).no, c.requests.new([]).no]
    assert len(set(nos)) == 8 and not main.jobs[0].customer, "asking for a number saves nothing"
    assert not any(kind_of(x["k"]) in ("no", "cutno", "reqno") for s in (b, c) for x in s.shelf.diff())
    b.save_library()
    c.save_orders()
    main.save_library()
    b.link.feed()
    c.link.feed()
    equal(main, b, c)
    main.jobs += [Job("JOB-003"), Job("JOB-004")]
    assert main.number("job") == "JOB-005"
    with pytest.raises(NotSaved):
        b.number("doc", "XX")


def test_work_on_a_job_and_counts(app, tmp_path, main):
    b, c = joined(tmp_path, main), joined(tmp_path, main, "PC-3", _user("store"))
    for s in (b, c):  # both see 3 waiting for พับ
        s.record_parts(s.jobs[0], [(s.jobs[0].parts[0], "พับ", 2)], "ทดสอบ")
    part = main.jobs[0].parts[0]
    assert part.done["พับ"] == 3 and [e.qty for e in main.jobs[0].log[-2:]] == [2, 1]  # never more than there are
    assert main.jobs[0].log[-1].by == "สมมติ" and main.jobs[0].log[-1].note == "ทดสอบ"
    assert b.scrap_parts(b.jobs[0], [(b.jobs[0].parts[1], "ตัด", 1)], "ตัดผิด") == [1]
    main.jobs[0].parts.pop(1)
    main.save_jobs()
    with pytest.raises(NotSaved) as e:
        c.record_parts(c.jobs[0], [(c.jobs[0].parts[1], "ตัด", 1)])
    assert e.value.clashes[0].why == "gone" and len(c.jobs[0].parts) == 1
    b.link.feed()
    equal(main, b, c)
    # a count: all or nothing, the balance people looked at counts
    main.post_job_doc(StockDoc("OU", lines=[DocLine("T-001", "ฝา", 1)]))
    with pytest.raises(NotSaved) as e:
        b.save_counts([("T-002", 1, item(b, "T-002").on_hand), ("T-001", 10, item(b, "T-001").on_hand)])
    assert "ถูกแก้เป็น 9" in e.value.text and item(main, "T-002").on_hand == 6
    done = b.save_counts([("T-002", 1, 6), ("T-001", 9, 9)])
    assert done["posted"] and done["lines"] == 1 and done["count"] == 2 and item(b, "T-002").on_hand == 1
    assert main.ledger.docs[-1].lines[0].warehouse == "ST01" and main.counts.last["T001"].counted == 9
    c.link.feed()
    done = c.save_counts([("T-002", 4, 1)])  # the store may not adjust: a draft for accounting
    assert not done["posted"] and main.ledger.docs[-1].status == ST_DRAFT and item(main, "T-002").on_hand == 1
    b.link.feed()
    equal(main, b, c)


def test_express_numbers(app, tmp_path, main):
    b = joined(tmp_path, main, actor=_user("accounting"))
    doc = b.ledger.docs[0]
    assert b.set_express_no(doc, "rr123", "outbox") and doc.express_no == "RR123" == main.ledger.movements[0].express_no
    assert not b.set_express_no(doc, "RR123") and main.ledger.docs[0].express_no_by == "สมมติ"
    c = joined(tmp_path, main, "PC-3", _user("production"))
    with pytest.raises(access.AccessDenied):
        c.set_express_no(c.ledger.docs[0], "1")
    with pytest.raises(access.AccessDenied):
        main.remote_do("x", "", "doc.express_no", {"numbers": {doc.doc_no: "1"}}, _user("production"))
    equal(main, b)


def test_one_save_on_a_joined_pc(app, tmp_path, main):
    b = joined(tmp_path, main)
    b.link.asked.clear()
    with b.one_save():
        for _n in range(2):
            doc = b.ledger.new_doc("PD", [DocLine("T-001", "ฝา", 1)], job="SO-1/2")
            b.jobs[0].docs.append(doc.doc_no)
            b.save_jobs()
    assert [n for n, _a in b.link.asked] == ["number", "number", "commit"]
    with pytest.raises(ZeroDivisionError), b.one_save():
        b.jobs[0].customer = "x"
        b.save_jobs()
        1 / 0  # noqa: B018
    assert not b.jobs[0].customer
    equal(main, b)


def test_shared_settings(app, tmp_path, main):
    b = joined(tmp_path, main)
    heard = []
    main.settings_changed.connect(lambda: heard.append(1))
    b.settings.set("express/warehouse", "ST05")
    b.settings.set("last_dir", "ที่นี่")  # belongs to this PC
    app.processEvents()
    assert main.settings.get("express/warehouse") == "ST05" and heard
    main.settings.default_thickness = 3
    b.link.feed()
    assert b.settings.default_thickness == 3
    p = b.settings.laser
    p.gap = 7
    b.settings.laser = p
    assert main.settings.laser.gap == 7
    equal(main, b)
    main.settings.q.setValue("stock/replenish", "")  # one QSettings for both here: what a joined PC keeps is its own
    assert b.settings.others is not None and "last_dir" not in b.settings.others


def test_a_broken_library_is_never_shared(app, tmp_path, main):
    folder = main.base_dir()
    for f in [folder / "library.json", folder / "library.json.bak", *(folder / "backups").glob("*.json")]:
        if f.exists():
            f.write_text("no", "utf-8")
    s = AppState(data_dir=folder)
    assert s._library_load_failed and s.role == "main" and s.shelf is None and s.changes_since("x") == {"snapshot": True}
    with pytest.raises(NotSaved):
        s.snapshot()
    with pytest.raises(NotSaved):
        s.commit_remote("o", "", [], actor=access.OPEN)
    s.allow_saving_anyway()
    assert s.snapshot()[0] == s.rev


def test_the_names_are_known_to_older_versions_of_the_words(app):
    e = NotSaved(
        clashes=[
            shelf.Clash(
                key_of("job", "SO-1"),
                "due",
                "2026-01-01",
                "2026-02-02",
                by="ก",
                when="2026-01-01T09:30:00",
                what="งาน SO-1 · กำหนดส่ง",
            )
        ]
    )
    back = NotSaved.from_json(json.loads(json.dumps(e.to_json())))
    assert type(back) is NotSaved and back.text == e.text and back.clashes == e.clashes
    assert e.text.startswith("งาน SO-1 · กำหนดส่ง ถูกแก้เป็น 2026-02-02 โดย ก เมื่อ 09:30 (ที่คุณใส่: 2026-01-01)")
    assert importlib.util.find_spec("partlist_studio.core.shelf")


def test_without_the_service_of_the_phones_their_records_are_not_deleted(main):
    """When the phones' service is not there, their records are not here to compare: that is no change."""
    kept = [k for k in main.shelf.truth if k.startswith(("rack", "photo", "inbox"))]
    assert len(kept) >= 3
    main.mobile = None
    assert main.mobile_data is None and main.shelf.diff() == []


def test_every_field_has_words(app):
    """What a person reads when somebody else changed a box: never the name of a field of the program, never a cost."""
    kinds = {**shelf._CLASSES, "device": Device, "inbox": Submission, "rack": Rack}
    hidden = {"uid", "id", "token_hash", "last_seen", "last_ip", "agent"}  # never changed by a person
    for kind, cls in kinds.items():
        for f in fields(cls):
            words = shelf.describe(shelf.key_of(kind, "x", "1"), f.name, {})
            assert f.name in hidden or f.name not in words.split(" · ")[-1], (kind, f.name)
    key = shelf.key_of("item", SRC, "1")
    cost = shelf.Clash(key, "unit_cost", 55.5, 60.25, by="PC-B", what=shelf.describe(key, "unit_cost", {"code": "T-001"})).text
    assert cost.startswith("T-001 · ราคาต่อหน่วย เพิ่งถูกแก้ โดย PC-B") and "60" not in cost and "55" not in cost
    vendor = shelf.Clash("", "vendor", "ร้าน ก", "ร้าน ข", what=shelf.describe(shelf.key_of("doc", "RR1"), "vendor", {})).text
    assert vendor.startswith("RR1 · ผู้จำหน่าย ถูกแก้เป็น ร้าน ข")
    assert "True" not in shelf.Clash("", "confirmed", False, True, what="x").text


def test_the_name_of_a_pc_is_said_once(app, tmp_path, main):
    s = joined(tmp_path, main, actor=access.Actor("p", "PC-2", ("admin",), perms=access.ALL))
    item(s, "T-001").location = "Q-1"
    s.save_library()
    assert main._touched(shelf.key_of("item", SRC, item(main, "T-001").uid))[0] == "PC-2"
