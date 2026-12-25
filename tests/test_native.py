"""ตัวคำนวณภาพความเร็วสูง: the C library makes the same pictures as the numpy code it was made from."""

import os
import threading
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from partlist_studio import native  # noqa: E402
from partlist_studio.core import assembly3d as a3  # noqa: E402
from partlist_studio.core import pictures, places, studio, surface, zbuffer  # noqa: E402

fast = pytest.mark.skipif(native.LIB is None, reason="no C library (python src/partlist_studio/native/build.py)")


def _tube(r=60.0, length=300.0, n=24, at=(0.0, 0.0, 0.0)) -> np.ndarray:
    """An open tube along X: round, and seen from inside too."""
    a = np.linspace(0, 2 * np.pi, n + 1)
    ring = np.stack([np.zeros(n + 1), r * np.cos(a), r * np.sin(a)], axis=1)
    p, q = ring[:-1], ring[1:]
    end = np.array([length, 0, 0])
    return np.concatenate([np.stack([p, q, q + end], axis=1), np.stack([p, q + end, p + end], axis=1)]) + at


def _box(size, at=(0.0, 0.0, 0.0)) -> np.ndarray:
    return np.array([[p[i] for i in (0, k, k + 1)] for p, _e in a3.box_faces(*size) for k in (1, 2)], dtype=float) + at


def _normals(t: np.ndarray) -> np.ndarray:
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]


def _model() -> a3.AssemblyModel:
    parts = [a3.Part3D("t", "ท่อ", "ก", "mesh", mesh=_tube().tolist(), step=1, color="#C04040"),
             a3.Part3D("p", "แผ่น", "ก", "mesh", mesh=_box((500, 300, 8), (-80, -150, -80)).tolist(), step=1, cull=True, look="แผ่นตีนไก่"),
             a3.Part3D("z", "ขายึด", "ข", "mesh", mesh=_box((60, 60, 90), (100, 90, -70)).tolist(), step=2, cull=True, look="ชุบซิงค์", explode=[0, 0, 300]),
             a3.Part3D("b", "กล่อง", "ข", "box", [90, 50, 40], pos=[250, -120, -72], step=2),
             a3.Part3D("r", "แชสซี", a3.REF_GROUP, "mesh", mesh=_box((900, 60, 60), (-250, -30, -160)).tolist(), step=0, cull=True)]
    return a3.AssemblyModel("x", parts, [a3.Step("หนึ่ง"), a3.Step("สอง")])


def _both(monkeypatch, make):
    out = [make()]
    with monkeypatch.context() as m:
        m.setattr(native, "LIB", None)
        out.append(make())
    return out


@fast
def test_the_depth_buffer_is_the_same_to_the_bit(monkeypatch):
    rng = np.random.default_rng(3)
    tri = np.concatenate([rng.uniform(-40, 340, (500, 3, 3)), rng.uniform(0, 300, (900, 1, 3)) + rng.uniform(-4, 4, (900, 3, 3)),
                          np.array([[[-1e5, -1e5, 9], [1e5, -1e5, 9], [0, 2e5, 9.0]], [[5, 5, 1], [5, 5, 1], [5, 5, 1.0]]])])
    bias = rng.uniform(-1, 1, len(tri))

    def draw():
        buffer = zbuffer.new_buffer(300, 200)
        zbuffer.fill(buffer, 300, 200, tri, 7, bias)
        return buffer

    a, b = _both(monkeypatch, draw)
    assert (a == b).all() and (a != zbuffer.EMPTY).all()


@fast
def test_round_surfaces_and_sharp_edges_are_found_alike(monkeypatch):
    t = np.concatenate([_tube(), _box((200, 100, 50), (400, 0, 0)), np.zeros((1, 3, 3))])  # and one triangle without a size
    n = _normals(t)
    (which, bent), (which2, bent2) = _both(monkeypatch, lambda: surface.corner_normals(t, n))
    assert which.tolist() == which2.tolist() and len(which) >= 48 and np.abs(bent - bent2).max() < 1e-5
    edges, edges2 = _both(monkeypatch, lambda: {tuple(e) for e in np.concatenate([x.reshape(len(x), -1) for x in surface.crease_edges(t, n)], axis=1).round(6).tolist()})
    assert edges == edges2 and len(edges) >= 12 + 48


@fast
@pytest.mark.parametrize("size, floor", [((160, 100), True), ((700, 440), False), ((690, 430), True)])  # small: without the grain of the paint
def test_the_photograph_is_the_same(monkeypatch, size, floor):
    solids = [studio.Solid(_tube(), "ชุบซิงค์"), studio.Solid(_box((500, 300, 8), (-80, -150, -80)), "แผ่นตีนไก่"),
              studio.Solid(_box((60, 60, 90), (100, 90, -70)), "ดำ"), studio.Solid(_box((40, 40, 40), (300, -90, -72)), "#E8751A")]
    a, b = _both(monkeypatch, lambda: studio.shoot(solids, 40, 25, *size, lights=6, on_floor=floor, plain=size[0] < 600).rgb.astype(int))
    d = np.abs(a - b).max(axis=2)
    assert a.shape == (size[1], size[0], 3) and d.mean() < 0.05 and (d > 3).mean() < 0.001


@fast
def test_a_place_is_looked_at_from_the_same_side(monkeypatch):
    model = _model()

    def scene():
        s = places.Scenery(model).of_part(model.parts[2])
        return s.yaw, s.pitch, s.hidden, sorted(len(x.tri) for x in s.solids)

    a, b = _both(monkeypatch, scene)
    assert a == b


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _pixels(image) -> np.ndarray:
    from PySide6.QtGui import QImage

    image = image.convertToFormat(QImage.Format_ARGB32)
    return np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), image.width(), 4)[..., :3].astype(int)


@fast
@pytest.mark.parametrize("state", ["whole", "ghosts", "chosen", "flying", "one part", "from below"])
def test_the_3d_view_is_the_same(app, monkeypatch, state):
    from partlist_studio.ui.assembly_view import Assembly3DView

    def picture():
        view = Assembly3DView()
        view.resize(500, 320)
        view.show_labels = False
        view.set_model(_model())
        if state == "ghosts":
            view.ghost_later = True
            view.set_step(1, animate=False)
        elif state == "chosen":
            view.selected = "b"
        elif state == "flying":
            view.set_step(2)
            view._timer.stop()
            view._anim = 0.4
        elif state == "one part":
            view.play_part("z")
            view._solo_timer.stop()
            view._solo_anim = 0.5
        elif state == "from below":
            view.yaw, view.pitch = 200.0, -35.0
        view.fit()
        view._fine = {True: 0.0, False: 0.0}  # fast enough: never the plain picture
        view._static = True  # with everything in it
        image = _pixels(view.grab().toImage())
        view._static = False
        picks = [view.pick(x, y) for x in range(5, 500, 23) for y in range(5, 320, 19)]
        faces = len(view.drawn_faces())
        view.deleteLater()
        return image, picks, faces

    (a, picks, faces), (b, picks2, faces2) = _both(monkeypatch, picture)
    d = np.abs(a - b).max(axis=2)
    assert picks == picks2 and any(picks) and faces == faces2 > 20
    assert (d > 6).mean() < 0.004, f"{(d > 6).mean():.4f}"


@fast
def test_the_sharp_picture_stays_while_it_is_turned(app, monkeypatch):
    """Fast enough: the picture under the mouse is the one at rest. Too slow: a plain one, the good one afterwards."""
    from partlist_studio.ui.assembly_view import Assembly3DView

    view = Assembly3DView()
    view.resize(500, 320)
    view.set_model(_model())
    still = _pixels(view.grab().toImage())
    view._moving, view._fine = True, {False: 0.01}
    view._layers, view._picture_kept = {}, None
    assert not view._hurry() and (_pixels(view.grab().toImage()) == still).all()
    view._fine = {False: 0.5}
    assert view._hurry() and (_pixels(view.grab().toImage()) != still).any()
    view._moving = False
    view._settling.stop()
    assert not view._hurry() and (_pixels(view.grab().toImage()) == still).all()
    view.deleteLater()


def test_work_is_shared_out_and_what_goes_wrong_is_told():
    seen, lock = [], threading.Lock()

    def work(k):
        with lock:
            seen.append(k)

    native.spread(work, 50, hands=4)
    assert sorted(seen) == list(range(50))
    bands = []
    native.rows(101, lambda a, b: bands.append((a, b)))
    assert sorted(bands)[0][0] == 0 and sum(b - a for a, b in bands) == 101

    def wrong(k):
        raise ValueError(k)

    with pytest.raises(ValueError):
        native.spread(wrong, 9, hands=3)


def test_it_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("RRS_NATIVE", "0")
    assert native.load() is None


def test_the_big_picture_turns_with_the_mouse(app, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from partlist_studio.ui import studio_view

    monkeypatch.setattr(pictures, "LARGE", (240, 150))
    monkeypatch.setattr(places, "THUMB", (120, 75))
    monkeypatch.setattr(studio_view, "QUICK", (120, 75))
    built = []
    of_part = pictures.of_part
    monkeypatch.setattr(pictures, "of_part", lambda *a: built.append(1) or of_part(*a))
    window = studio_view.StudioDialog(None, _model())
    window.resize(1000, 600)
    window.show()

    def ready() -> bool:
        return window.scene is not None and window.bar.isHidden() and not window.room.busy()

    def until(done) -> bool:
        for _ in range(3000):
            app.processEvents()
            if done():
                return True
            time.sleep(0.005)
        return False

    window.show_part("t")
    assert until(ready)
    yaw, pitch, size = window.scene.yaw, window.scene.pitch, window.frame.size()
    middle = window.frame.rect().center()
    QTest.mousePress(window.frame, Qt.LeftButton, Qt.NoModifier, middle)
    before = window.frame.full().cacheKey()
    for k in range(1, 6):
        QTest.mouseMove(window.frame, middle + QPoint(20 * k, 10 * k))
    assert window._dragging and until(lambda: window.frame.full().cacheKey() != before) and window.bar.isHidden()
    QTest.mouseRelease(window.frame, Qt.LeftButton, Qt.NoModifier, middle + QPoint(100, 50))
    assert not window._dragging and not window.bar.isHidden() and until(ready)
    assert window.scene.yaw == pytest.approx(yaw - 40) and window.scene.pitch == pytest.approx(pitch + 20)
    assert window.frame.full().width() == 240 and window.frame.size() == size  # the good one, and nothing has jumped
    for _ in range(12):  # no farther than from nearly straight above
        window._dragged(0, 100)
    window._dropped()
    assert until(ready) and window.scene.pitch == 85.0
    window.turn(35)
    assert until(ready) and window.scene.yaw == pytest.approx(yaw - 5) and len(built) == 1  # one scene, from every side
    window.close()
