"""รูปจริงให้คมชัด (core/photo_sharp.py, ui/photos.py) with made-up pictures: what is blurred is found, the copy is sharper and still
the same picture, the one that was taken is never touched, full-size originals are matched to the right small picture."""

import base64
import io
import json
import os
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from partlist_studio.core import photo_sharp as ps

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]


def photo(w=1200, h=900, seed=1, caption="", part=(0.2, 0.35, 0.8, 0.6)):
    """A plate with holes on a rough floor, as a phone would see it."""
    rng = np.random.default_rng(seed)
    floor = Image.fromarray((150 + 13 * rng.standard_normal((h // 50, w // 50))).clip(0, 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
    a = np.asarray(floor, np.float32) + 3 * rng.standard_normal((h, w))
    im = Image.fromarray(np.stack([a, a * .98, a * .92], 2).clip(0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = part[0] * w, part[1] * h, part[2] * w, part[3] * h
    d.polygon([(x0, y0 + h * .04), (x1, y0), (x1 + w * .03, y1), (x0 - w * .02, y1 + h * .03)], fill=(62, 68, 76))
    for i in range(4 + seed % 3):
        x = x0 + (x1 - x0) * (i + .7) / 7
        r = w * (.010 + .004 * (i % 2))
        d.ellipse((x - r, (y0 + y1) / 2 - r, x + r, (y0 + y1) / 2 + r), fill=(18, 18, 20), outline=(150, 155, 160))
    d.line((x0, y1, x1, y1 - h * .02), fill=(190, 195, 200), width=max(1, w // 300))
    if caption:
        d.rectangle((w * .72, h * .03, w * .98, h * .16), fill=(245, 245, 240))
        d.text((w * .74, h * .05), caption, fill=(20, 20, 20), font_size=h * .08)
    return im.filter(ImageFilter.GaussianBlur(w / 2400))


def jpeg(im, quality=85, **more):
    f = io.BytesIO()
    im.save(f, "JPEG", quality=quality, **more)
    return f.getvalue()


def small(im, side, quality=75):
    im = im.copy()
    im.thumbnail((side, side), Image.LANCZOS)
    return jpeg(im, quality)


def apart(a, b, size=(160, 120)):
    x, y = (np.asarray(v.convert("L").resize(size, Image.BOX), np.float32) for v in (a, b))
    return float(np.abs(x - y).mean())


def test_a_blurred_picture_is_told_from_a_sharp_one():
    sharp = photo()
    assert ps.blur(sharp) > .3 and ps.look(sharp) is None  # big and sharp: stays as it is
    for sigma in (3, 5, 8):
        soft = sharp.filter(ImageFilter.GaussianBlur(sigma))
        grain = np.asarray(soft, np.float32) + 4 * np.random.default_rng(3).standard_normal((900, 1200, 1))  # the camera's own
        soft = Image.fromarray(grain.clip(0, 255).astype(np.uint8))
        assert (ps.blur(soft) or 0) < ps.SOFT, sigma
        size = ps.look(soft)
        assert size is not None and size[0] < 1200, sigma  # seen smaller, nothing is lost by it
    little = Image.open(io.BytesIO(small(sharp, 300)))
    assert ps.look(little) == little.size  # small: made bigger
    assert ps.blur(Image.new("RGB", (800, 600), "gray")) is None  # nothing to tell it by


def test_the_copy_is_sharper_and_the_same_picture():
    whole = photo(960, 720, 2)
    data = small(whole, 240)
    made = Image.open(io.BytesIO(ps.clearer(data)))
    first = Image.open(io.BytesIO(data)).convert("RGB")
    assert made.size == (960, 720)
    plain = first.resize(made.size, Image.BICUBIC)

    def edges(im):  # how steep the steepest edges are
        g = np.abs(np.diff(np.asarray(im.convert("L"), np.float32), axis=1))
        return float(np.sort(g.ravel())[-1500:].mean())

    assert edges(made) > 1.4 * edges(plain)
    assert apart(made, first) < 2.5 and apart(made, whole) < 4  # the part is where it was, as light as it was
    a, b = (np.asarray(x.resize((8, 6), Image.BOX), np.float32) for x in (made.convert("RGB"), first))
    assert np.abs(a - b).max() < 6  # and its colours


def test_a_picture_in_pieces_has_no_seams(monkeypatch):
    x = np.asarray(photo(150, 110, 4), np.float32) / 255
    whole = ps._enlarged(x, lambda: False)
    monkeypatch.setattr(ps, "TILE", 64)
    monkeypatch.setattr(ps, "EDGE", 34)
    assert np.abs(ps._enlarged(x, lambda: False) - whole).max() < .004


def test_turned_and_see_through_pictures():
    im = photo(400, 300, 5)
    turned = jpeg(im.rotate(90, expand=True), exif=_exif(6))  # the phone was held upright and wrote it down
    assert ps.upright(turned).size == (400, 300) and apart(ps.upright(turned), im) < 3
    clear = Image.new("RGBA", (50, 40), (0, 0, 0, 0))
    f = io.BytesIO()
    clear.save(f, "PNG")
    assert ps.upright(f.getvalue()).getpixel((5, 5)) == (255, 255, 255)


def _exif(turn):
    e = Image.Exif()
    e[274] = turn
    return e


def test_a_picture_for_the_screen(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(jpeg(photo(1600, 1200, 6).rotate(90, expand=True), exif=_exif(6)))
    im = ps.view(path, lambda w, h: (w // 8, h // 8))
    assert im.size == (200, 150)
    assert max(Image.open(io.BytesIO(ps.smaller(path, 400))).size) == 400 and ps.smaller(path, 1500) is None


def test_copies_are_made_once_and_the_picture_is_not_touched(tmp_path):
    data = small(photo(seed=7), 200)
    path = tmp_path / "part.jpg"
    path.write_bytes(data)
    sharp = ps.PhotoSharpener(tmp_path / "sharp")
    told = []
    sharp.listeners.append(told.append)
    assert sharp.best(str(path)) == (str(path), ps.WAIT)
    shown, state = sharp.wait(str(path), 60)
    assert state == ps.MADE and shown != str(path) and max(Image.open(shown).size) == 800 and path.read_bytes() == data
    for _ in range(100):
        if told:
            break
        time.sleep(.02)
    assert told == [str(path)]
    again = ps.PhotoSharpener(tmp_path / "sharp")  # the next start of the program, and the same picture under another name
    other = tmp_path / "same.jpg"
    shutil.copy(path, other)
    assert again.best(str(other)) == (shown, ps.MADE)
    big = tmp_path / "big.jpg"
    big.write_bytes(jpeg(photo(seed=8)))
    assert again.wait(str(big), 30) == (str(big), ps.FINE)  # sharp enough
    path.write_bytes(small(photo(seed=9), 200))  # another picture takes its place
    assert again.best(str(path)) == (str(path), ps.WAIT)
    assert again.best("") == ("", ps.FINE) and again.best(str(tmp_path / "none.jpg"))[1] == ps.FINE


def test_what_cannot_be_opened_is_shown_as_it_is(tmp_path):
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"\xff\xd8\xff not a picture")
    sharp = ps.PhotoSharpener(tmp_path / "sharp")
    assert sharp.wait(str(bad), 20) == (str(bad), ps.FINE)


def test_what_is_looked_at_comes_first_and_closing_gives_up(tmp_path, monkeypatch):
    done, hold = [], threading.Event()
    monkeypatch.setattr(ps, "clearer", lambda data, stopped: (hold.wait(10), done.append(len(data)))[1])
    paths = []
    for i in range(5):
        p = tmp_path / f"{i}.jpg"
        p.write_bytes(bytes(100 + i))
        paths.append(str(p))
    sharp = ps.PhotoSharpener(tmp_path / "sharp")
    sharp.ask_all(paths[:3])
    time.sleep(.1)  # the first is being made
    sharp.ask(paths[3])
    sharp.ask(paths[4])
    sharp.ask(paths[2])
    hold.set()
    for _ in range(500):
        if not sharp.busy:
            break
        time.sleep(.02)
    assert done == [100, 102, 104, 103, 101]
    slow = ps.PhotoSharpener(tmp_path / "other")

    def endless(_data, stopped):
        while not stopped():
            time.sleep(.01)
        raise InterruptedError

    monkeypatch.setattr(ps, "clearer", endless)
    slow.ask_all(paths)
    time.sleep(.05)
    slow.stop()
    assert not slow.busy and slow.wait(paths[0], 5)[1] == ps.WAIT


def _workbook(path, pictures):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
        for i, data in enumerate(pictures):
            z.writestr(f"xl/media/image{i + 1}.jpeg", data)
        z.writestr("xl/media/image99.emf", b"a drawing")
    return path


def test_originals_are_matched_to_the_small_pictures(tmp_path):
    big = [photo(seed=s, part=p) for s, p in ((1, (.2, .3, .8, .6)), (2, (.1, .2, .5, .8)), (3, (.3, .4, .9, .7)))]
    left, right = photo(seed=5, caption="LEFT"), photo(seed=5, caption="RIGHT")  # the same photo with another caption
    known = []
    for i, im in enumerate([*big, left, right]):
        p = tmp_path / f"row{i}.jpg"
        p.write_bytes(small(im, 300))
        known.append(str(p))
    lonely = tmp_path / "lonely.jpg"  # its original is not there
    lonely.write_bytes(small(photo(seed=11, part=(.4, .1, .6, .9)), 300))
    book = _workbook(tmp_path / "originals.xlsx", [jpeg(big[2]), jpeg(big[0].rotate(90, expand=True)), jpeg(right), jpeg(big[1]), jpeg(left)])
    sharp = ps.PhotoSharpener(tmp_path / "sharp")
    told = []
    sharp.listeners.append(told.append)
    r = sharp.add_originals([book], [*known, str(lonely), "", known[0]])
    assert r == {"pictures": 6, "looked": 5, "found": 5, "already": 0} and sorted(told) == known
    for path, im in zip(known, [*big, left, right]):
        shown, state = sharp.best(path)
        assert shown.endswith("-full.jpg") and state == ps.WAIT  # not looked at yet, but already shown
        assert Image.open(shown).size == (1200, 900) and apart(Image.open(shown), im, (300, 225)) < 2.5, path
    assert sharp.wait(known[0], 60) == (sharp.best(known[0])[0], ps.FULL)
    assert sharp.best(str(lonely)) == (str(lonely), ps.WAIT)
    assert sharp.add_originals([book], known) == {"pictures": 5, "looked": 5, "found": 0, "already": 5}
    assert sharp.add_originals([tmp_path / "none"], known)["looked"] == 0


def test_old_copies_are_thrown_away_originals_stay(tmp_path):
    folder = tmp_path / "sharp"
    folder.mkdir()
    for name in ("aa-0.jpg", "aa-full-0.jpg", "bb.jpg.12.tmp", "aa-full.jpg", f"cc-{ps.STYLE}.jpg", f"dd-full-{ps.STYLE}.ok"):
        (folder / name).write_bytes(b"x")
    ps.PhotoSharpener(folder).tidy()
    assert {f.name for f in folder.iterdir()} == {"aa-full.jpg", f"cc-{ps.STYLE}.jpg", f"dd-full-{ps.STYLE}.ok"}


def test_pictures_of_a_workbook_are_kept_big_and_as_they_are(tmp_path):
    from partlist_studio.core.company_files import MAX_PICTURE, _save_picture

    data = small(photo(), 500)
    assert _save_picture(data, tmp_path / "a.jpeg", MAX_PICTURE).read_bytes() == data  # not saved a second time
    big = _save_picture(jpeg(photo(2400, 1800)), tmp_path / "b.jpeg", MAX_PICTURE)
    assert Image.open(big).size == (1600, 1200)
    f = io.BytesIO()
    photo(300, 200).save(f, "PNG")
    assert _save_picture(f.getvalue(), tmp_path / "c.png", MAX_PICTURE).name == "c.jpg"
    assert _save_picture(b"junk", tmp_path / "d.emf", MAX_PICTURE).read_bytes() == b"junk"


@pytest.fixture()
def phone(tmp_path):
    """The program with a small and blurred picture in its Part List, and the server for the phones."""
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    from mobile_demo import build_demo, demo_phones

    from partlist_studio.core.mobile_server import MobileServer

    state, service = build_demo(tmp_path / "mobile")
    row = next(r for m in state.models for r in m.rows if r.image)
    Path(row.image).write_bytes(small(photo(seed=12), 320))
    server = MobileServer(service, tmp_path / "mobile" / "certs", port=0, http_port=0, host="127.0.0.1")
    server.start()
    yield server, demo_phones(service, service.new_pair_code(minutes=30, role="planner")), row, service
    server.stop()
    service.sharp.stop()


def _get(server, token, query):
    import http.client
    import ssl

    c = http.client.HTTPSConnection("127.0.0.1", server.port, context=ssl._create_unverified_context(), timeout=60)
    c.request("GET", f"/api/image?{query}", headers={"Authorization": f"Bearer {token}"})
    r = c.getresponse()
    return r.status, r.headers, r.read()


def test_a_phone_gets_the_clear_picture_and_may_ask_for_the_first(phone):
    server, token, row, service = phone
    code = row.codes[0]
    first = Path(row.image).read_bytes()
    status, head, data = _get(server, token, f"code={code}")
    assert (status, head["X-Picture"], head["Cache-Control"], data) == (200, "wait", "no-store", first)  # at once what there is
    for _ in range(8):  # a busy computer says "wait" again and the phone asks again (js/zoom.js)
        status, head, data = _get(server, token, f"code={code}&fine=1")
        if head["X-Picture"] != "wait":
            break
    assert head["X-Picture"] == "made" and Image.open(io.BytesIO(data)).size == (1280, 960)
    status, head, data = _get(server, token, f"code={code}&s=600")
    assert head["X-Picture"] == "made" and max(Image.open(io.BytesIO(data)).size) == 600
    assert _get(server, token, f"code={code}&orig=1")[2] == first
    # a photo with all the pixels of a camera is taken, a file that is too big is not
    device = next(d for d in service.data.devices if d.can_change)
    rng = np.random.default_rng(1)
    noisy = jpeg(Image.fromarray(rng.integers(0, 255, (1200, 1600, 3), np.uint8)), 90)
    assert 1_500_000 < len(noisy) < 4_000_000
    assert service.save_photo(device, code, base64.b64encode(noisy).decode())["ok"]
    from partlist_studio.core.mobile import MobileError

    with pytest.raises(MobileError, match="4 MB"):
        service.save_photo(device, code, base64.b64encode(b"\xff\xd8\xff" + bytes(4_100_000)).decode())


def test_the_big_picture_on_a_phone(phone, tmp_path):
    from test_mobile_browser import _playwright

    node = _playwright()
    if not node:
        pytest.skip("Node.js + Playwright not installed")
    server, token, row, _service = phone
    pictures = []
    for sigma in (0, 2.5, 6):
        im = photo(800, 600, 13).filter(ImageFilter.GaussianBlur(sigma))
        f = io.BytesIO()
        im.save(f, "PNG")
        pictures.append({"blur": ps.blur(im), "blurred": sigma > 1, "data": base64.b64encode(f.getvalue()).decode()})
    info = tmp_path / "info.json"
    info.write_text(json.dumps({"app": server.app_url("127.0.0.1"), "token": token, "code": row.codes[0], "pictures": pictures}), encoding="utf-8")
    run = subprocess.run([node, str(ROOT / "tools" / "photo_e2e.js"), "--info", str(info)], capture_output=True, text=True, timeout=200,
                         cwd=ROOT, check=False)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]
    assert "all passed" in run.stdout
