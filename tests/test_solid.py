"""The geometry of the temporary 3D models: closed bodies, right sizes after folding, no error on a bad drawing."""

import math
import random
import time

import pytest
from conftest import SAMPLES

from partlist_studio.core import dwg_io, solid
from partlist_studio.core.solid import Flange


@pytest.fixture(autouse=True)
def strict(monkeypatch):
    """Errors inside fold / plate are shown here, not hidden behind the flat plate."""
    monkeypatch.setattr(solid, "STRICT", True)


def area(loop) -> float:
    """Shoelace, apart from the code under test."""
    return abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(loop, loop[1:] + loop[:1]))) / 2


def good(mesh, volume=None, within=0.002):
    """Closed, faces outward, and the volume of the metal that went in."""
    assert mesh.is_closed()
    assert mesh.volume() > 0
    if volume is not None:
        assert mesh.volume() == pytest.approx(volume, rel=within)
    return mesh


def close(sizes, wanted, by=0.1):
    assert all(abs(a - b) <= by for a, b in zip(sizes, wanted)), (sizes, wanted)


def channel(h=40.0, w=100.0, length=300.0, t=3.0, r=None, k=0.5):
    """The flat of a U (outside sizes) developed with the K-factor k: (outline, bend lines)."""
    r = t if r is None else r
    bend = math.pi / 2 * (r + k * t)
    web, leg = w - 2 * (r + t), h - (r + t)
    y = web / 2 + bend / 2
    x = length / 2
    return solid.rect(length, web + 2 * (bend + leg)), [((-x, -y), (x, -y)), ((-x, y), (x, y))]


# ---- meshes and flat shapes -----------------------------------------------
def test_plate_and_moves():
    hole = solid.circle(20, 25, 0)
    m = good(solid.plate([solid.rect(100, 60), hole], 3), (6000 - area(hole)) * 3, 1e-6)
    assert m.bbox() == ((-50, -30, 0), (50, 30, 3))
    assert m.tris == len(m.f)
    for other in (m.moved(5, -7, 100), m.turned("x", 90), m.turned("y", 37), m.turned("z", -90, (10, 0, 0)),
                  m.mirrored("x"), m.mirrored("y"), m.mirrored("z"), m.aimed((1, 2, 3), (4, 9, -2))):
        good(other, m.volume(), 1e-9)
    assert solid.Mesh([(1, 0, 0)], []).turned("z", 90).v == [(0, 1, 0)]  # x to y
    assert solid.Mesh([(0, 1, 0)], []).turned("x", 90).v == [(0, 0, 1)]  # y to z
    assert solid.Mesh([(0, 0, 1)], []).turned("y", 90).v == [(1, 0, 0)]  # z to x
    two = good(m.joined(m.moved(200)), 2 * m.volume(), 1e-9)
    low, high = two.settled().bbox()
    assert low == (-150, -30, 0) and high == (150, 30, 3)
    assert not solid.Mesh(m.v, m.f[1:]).is_closed()
    pin = solid.lathe([(0, 0), (2, 0), (2, 50), (0, 50)]).aimed((10, 0, 0), (10, 30, 0))
    close(pin.bbox()[0] + pin.bbox()[1], (8, 0, -2, 12, 50, 2))


def test_packed_for_json():
    m = solid.plate([solid.rect(100.04, 60), solid.circle(9)], 2.5)
    v, f = m.packed()
    assert all(isinstance(c, int) for c in v) and len(v) % 3 == 0 and len(f) % 3 == 0
    assert max(v[::3]) == 500 and max(v[2::3]) == 25 and max(f) == len(v) // 3 - 1
    good(solid.Mesh(list(zip(v[::3], v[1::3], v[2::3])), list(zip(f[::3], f[1::3], f[2::3]))), m.volume() * 1000, 0.01)


def test_flat_shapes():
    assert area(solid.rect(100, 40)) == 4000
    assert area(solid.rect(100, 40, 10)) == pytest.approx(4000 - (4 - math.pi) * 100, rel=0.001)
    assert area(solid.circle(30, 5, 5)) == pytest.approx(math.pi * 225, rel=0.01)
    s = solid.slot(60, 20, 10, 0, 90)
    assert min(p[1] for p in s) == pytest.approx(-30) and max(p[0] for p in s) == pytest.approx(20)
    one = solid.polygon([(0, 0), (50, 0), (50, 50), (0, 50)], [0, 0, 10, 0])
    assert (0, 0) in one and (50, 50) not in one
    assert area(one) == pytest.approx(2500 - (1 - math.pi / 4) * 100, rel=0.001)
    assert solid.flipped([(3, 1), (4, 1), (4, 2)]) == [(-3, 1), (-4, 1), (-4, 2)]
    assert solid.shifted([[(1, 1)], [(2, 2)]], 1, 0) == [[(2, 1)], [(3, 2)]]
    fine = [(50 * math.cos(i / 500 * math.tau), 50 * math.sin(i / 500 * math.tau)) for i in range(500)]
    thin = solid.thinned([fine], 0.1)[0]
    assert len(thin) < 80 and area(thin) == pytest.approx(area(fine), rel=0.01)


def test_outline_from_simple_shapes():
    shape = solid.outline([solid.rect(100, 40), solid.rect(20, 100)], [solid.circle(10), solid.rect(10, 10, 0, 50, 0)])
    assert len(shape) == 2 and solid.shape_area(shape) == pytest.approx(4000 + 1200 - 50 - area(solid.circle(10)))
    good(solid.plate(shape, 2), solid.shape_area(shape) * 2, 1e-6)
    parts = solid.pieces([solid.rect(100, 40)], [solid.rect(10, 60)])
    assert [round(solid.shape_area(p)) for p in parts] == [1800, 1800]
    assert solid.pieces([solid.rect(10, 10)], [solid.rect(20, 20)]) == [] and solid.outline([]) == []


def test_outline_with_many_shallow_crossings():
    """Edges that cross at a small angle once broke the outline: half of the metal was gone."""
    for seed in range(150):
        r = random.Random(seed)
        def spot(r=r):
            return r.uniform(-50, 50), r.uniform(-50, 50)

        add = [[spot() for _ in range(r.randint(3, 6))] for _ in range(r.randint(1, 4))]
        cut = [solid.rect(r.uniform(5, 60), r.uniform(1, 30), 0, *spot())] * r.randint(0, 1)
        shapes = solid.pieces(add, cut)
        for _ in range(60):
            x, y = spot()

            def turns(loop, x=x, y=y):
                n = 0
                for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]):
                    if (y0 <= y) != (y1 <= y) and x0 + (y - y0) / (y1 - y0) * (x1 - x0) > x:
                        n += 1 if y1 > y0 else -1
                return n

            want = any(map(turns, add)) and not any(map(turns, cut))
            got = any(turns(s[0]) and not any(map(turns, s[1:])) for s in shapes)
            assert got == want, (seed, x, y)
        for s in shapes:
            good(solid.plate(s, 3), solid.shape_area(s) * 3, 0.001)


SHEET = [(0, 0), (100, 0), (100, 60), (0, 60)]


@pytest.mark.parametrize("loops, left", [
    ([SHEET + SHEET[:1]], 6000),  # closed with its first point, as the drawings give it
    ([SHEET[::-1]], 6000),
    ([[(0, 0), (0, 0), (50, 0), (100, 0), (100, 60), (100, 60.001), (0, 60), (0, 30), (0, 0)]], 6000),
    ([SHEET, SHEET], 6000),  # the outline drawn twice is not a hole
    ([SHEET, solid.shifted(SHEET[::-1], 0.02, 0)], 6000),
    ([solid.rect(20, 20, 0, 50, 30), SHEET], 5600),  # hole first
    ([SHEET, solid.rect(20, 20, 0, 50, 30), solid.rect(20, 20, 0, 50, 30)[::-1]], 5600),
    ([SHEET, solid.rect(20, 20, 0, 50, 0)], 5800),  # over the edge
    ([SHEET, solid.rect(20, 20, 0, 50, 10)], 5600),  # touches it
    ([SHEET, solid.rect(20, 20, 0, 40, 30), solid.rect(20, 20, 0, 50, 30)], 5400),
    ([SHEET, solid.rect(20, 20, 0, 40, 20), solid.rect(20, 20, 0, 60, 40)], 5200),  # touch in one point
    ([SHEET, solid.rect(20, 20, 0, 400, 30)], 6000),
    ([[(0, 0), (60, 60), (60, 0), (0, 60)]], 1800),  # crosses itself
    ([[(0, 0), (50, 0), (50, 30), (100, 30), (100, 60), (50, 60), (50, 30), (0, 30)]], 3000),  # touches itself
    ([[(0, 0), (50, 0), (50, -30), (50, 0), (100, 0), (100, 60), (0, 60)]], 6000),  # a spike without width
])
def test_outlines_as_people_draw_them(loops, left):
    good(solid.plate(loops, 2), left * 2, 1e-5)
    good(solid.fold(loops, [((30, -5), (30, 65))], 2), left * 2, 0.003)


# ---- folding ----------------------------------------------------------------
@pytest.mark.parametrize("t", [1.2, 2.5, 4, 9])
@pytest.mark.parametrize("k", [0.4, 0.446, 0.5])
def test_channel_has_its_outside_sizes(t, k):
    outer, bends = channel(60, 120, 300, t, k=k)
    m = good(solid.fold([outer], bends, t, k=k), area(outer) * t, 0.03)
    close(m.size(), (300, 120, 60), 0.02)
    assert m.bbox()[0][2] == 0
    down = solid.fold([outer], bends, t, [-90, -90], k=k)
    close(down.bbox()[0] + down.bbox()[1], (-150, -60, t - 60, 150, 60, t), 0.02)


def test_angles_and_radius():
    m = solid.fold([solid.rect(200, 100)], [((0, -50), (0, 50))], 3, [45], [10])
    low, high = m.bbox()
    straight = 100 - math.pi / 4 * 11.5 / 2
    tip = 13 * (1 - math.cos(math.pi / 4)) + straight * math.sin(math.pi / 4)  # of the under side
    assert high[2] == pytest.approx(tip + 3 * math.cos(math.pi / 4), abs=0.02) and low[2] == 0
    assert solid.fold([solid.rect(200, 100)], [((0, -50), (0, 50))], 3, [0]).size() == (200, 100, 3)
    good(solid.fold([solid.rect(200, 100)], [((0, -50), (0, 50))], 3, [180], [0]), 60000, 0.01)
    kept = solid.fold([solid.rect(200, 100)], [((40, -50), (40, 50))], 3, base=(90, 0))  # the small side stays flat
    assert kept.bbox()[1][0] == 100 and kept.size()[2] > 100


def unroll(x, y, z, t=3.0, r=3.0, web=88.0):
    """A point on the surface of channel() laid flat again; fails when it is not on its surface."""
    half, side = web / 2, abs(y)
    if z >= r + t - 1e-6 and side > half:
        assert min(abs(side - half - r), abs(side - half - r - t)) < 0.02
        flat = half + math.pi / 2 * (r + t / 2) + z - r - t
    elif side <= half + 1e-6:
        assert min(abs(z), abs(z - t)) < 0.02
        flat = side
    else:
        a = math.atan2(side - half, r + t - z)
        d = math.hypot(side - half, r + t - z)
        assert min(abs(d - r), abs(d - r - t)) < 0.02
        flat = half + a * (r + t / 2)
    return x, math.copysign(flat, y)


def test_holes_stay_round_and_follow_the_bend():
    outer, bends = channel()
    y = bends[1][0][1]
    holes = [(-90, 0, 14), (0, y + 20, 12), (60, y, 16), (100, y - 7, 9), (-40, -y, 25)]  # panel, flange, across bends
    m = good(solid.fold([outer, *(solid.circle(d, a, b) for a, b, d in holes)], bends, 3))
    flat = [unroll(*p) for p in m.v]
    for a, b, d in holes:
        away = [math.dist(p, (a, b)) for p in flat]
        assert min(away) > d / 2 - 0.12  # nothing stands into the hole
        assert sum(abs(w - d / 2) < 0.06 for w in away) >= 2 * 16
    slot = solid.slot(60, 14, 0, y, 90)
    good(solid.fold([outer, slot], bends, 3), (area(outer) - area(slot)) * 3)


def box(a=200, b=120, f=40, notch=0.0):
    """The flat of a tray: panel a x b, flanges f, corners cut out `notch` mm deeper than the bend lines."""
    x, y, n = a / 2, b / 2, notch
    outer = [(-x + n, -y - f), (x - n, -y - f), (x - n, -y + n), (x + f, -y + n), (x + f, y - n), (x - n, y - n),
             (x - n, y + f), (-x + n, y + f), (-x + n, y - n), (-x - f, y - n), (-x - f, -y + n), (-x + n, -y + n)]
    return outer, [((-x, -y), (x, -y)), ((x, -y), (x, y)), ((x, y), (-x, y)), ((-x, y), (-x, -y))]


@pytest.mark.parametrize("notch", [0, 1.5, 5, 12])
def test_four_flanges_round_a_panel(notch):
    outer, bends = box(notch=notch)
    notes = []
    m = good(solid.fold([outer], bends, 3, notes=notes), area(outer) * 3)
    grow = 2 * (6 - math.pi / 2 * 4.5 / 2)  # the outside size is this much more than between the bend lines
    close(m.size(), (200 + grow, 120 + grow, 40 + grow / 2))
    assert notes == []


def test_flange_on_a_part_of_an_edge():
    plain = solid.outline([solid.rect(200, 80), solid.rect(60, 60, 0, 0, 50)])
    notched = solid.outline([plain[0]], [solid.rect(4, 8, 0, x, 39) for x in (-32, 32)])
    for shape in (plain, notched):
        for bend in (((-30, 40), (30, 40)), ((-29.2, 40), (29.2, 40)), ((-100, 40), (100, 40))):
            notes = []
            m = good(solid.fold(shape, [bend], 3, notes=notes), solid.shape_area(shape) * 3)
            assert notes == [] and m.size()[2] == pytest.approx(40 + 6 - math.pi / 2 * 4.5 / 2, abs=0.1)
            assert m.bbox()[0][1] == -40


@pytest.mark.parametrize("change", ["short", "long", "reversed", "twice", "split", "dashed", "tilted"])
def test_bend_lines_as_people_draw_them(change):
    outer, bends = channel()
    right = solid.fold([outer], bends, 3)
    ((ax, ay), (bx, by)), other = bends
    first = {
        "short": [((ax + 1, ay), (bx - 1, by))], "long": [((ax - 6, ay), (bx + 6, by))],
        "reversed": [((bx, by), (ax, ay))], "twice": [((ax, ay), (bx, by)), ((bx, by), (ax, ay))],
        "split": [((ax, ay), (20, ay)), ((bx, by), (20, by))], "tilted": [((ax, ay - 0.05), (bx, by + 0.05))],
        "dashed": [((x, ay), (x + 20, ay)) for x in range(-150, 150, 30)],
    }[change]
    notes = []
    m = good(solid.fold([outer], [*first, other], 3, notes=notes), right.volume(), 1e-3)
    close(m.size(), right.size(), 0.12)
    assert notes == []


def test_bends_that_are_not_parallel():
    corners = [(-120, -40), (120, -40), (30, 90), (-30, 90)]
    middle = [(-70, -20), (70, -20), (18, 65), (-18, 65)]
    bends = [(middle[0], middle[1]), (middle[1], middle[2]), (middle[3], middle[0])]
    outer = [(-70, -45), (70, -45), (70, -20), (105, 0), (45, 82), (18, 65), (-18, 65), (-45, 82), (-105, 0), (-70, -20)]
    m = good(solid.fold([outer], bends, 2.5), area(outer) * 2.5, 0.003)
    assert m.size()[2] > 20 and m.bbox()[0][2] == 0
    good(solid.fold([corners], [((-120, -20), (120, -20)), ((60, -40), (10, 90))], 2), area(corners) * 2, 0.01)


def test_small_and_thick():
    good(solid.fold([solid.rect(200, 86)], [((-100, 40), (100, 40))], 3), 200 * 86 * 3)  # 3 mm beside the line
    good(solid.fold([solid.rect(200, 90)], [((-100, 5), (100, 5)), ((-100, 0), (100, 0))], 3))  # 5 mm between them
    good(solid.fold([solid.rect(40, 40)], [((0, -20), (0, 20))], 9), 40 * 40 * 9, 0.02)
    holes = [solid.circle(9, x * 40 - 180, y * 25 - 37) for x in range(10) for y in range(4)]
    outer = solid.rect(420, 180)
    m = good(solid.fold([outer, *holes], [((-210, -50), (210, -50)), ((-210, 50), (210, 50))], 3),
             (area(outer) - 40 * area(holes[0])) * 3)
    assert m.tris < 6000


def test_bends_that_cannot_be_used_are_told():
    notes = []
    sheet = solid.rect(300, 200)
    m = solid.fold([sheet], [((-150, 60), (150, 60)), ((-150, 400), (150, 400)), ((-20, -30), (20, -30)),
                             ((50, -100), (50, 100)), ((0, 0), (0, 0))], 3, notes=notes)
    good(m, 180000)
    assert m.size()[2] == pytest.approx(40 + 6 - math.pi / 2 * 4.5 / 2, abs=0.1)
    assert [n.split(" ")[1] for n in notes] == ["2", "3", "4", "5"] and all("ไม่ได้พับ" in n for n in notes)


def test_bad_input_never_raises(monkeypatch):
    monkeypatch.setattr(solid, "STRICT", False)
    nan, inf = float("nan"), float("inf")
    for loops in ([], None, [[]], [[(0, 0)]], "x", 5, [[(0, 0)] * 4], [[(0, 0), (10, 0), (10, 10), (nan, 3)]],
                  [None, [(0, 0), (9, 0), (9, 9)]], [[(0, 0), (10, 0), ("x", 3), (0, 10)]], [SHEET, None, [(5, 5)]]):
        for bends in (None, [], [((50, 0), (50, 60))], [None], ["ab"], 7, [((nan, 0), (1, 1))], [((50, 0), (50, inf))]):
            for t in (3, 0, -1, None, "x", nan):
                m = solid.fold(loops, bends, t, "x", [None], [])
                assert not m.f or m.is_closed()
                assert not solid.plate(loops, t).f or solid.plate(loops, t).is_closed()
            assert solid.self_hits(loops, bends, 3) >= 0
            solid.best_angles(loops, bends, 3)
    assert solid.Mesh().size() == (0, 0, 0) and solid.Mesh().volume() == 0 and not solid.Mesh().is_closed()


def random_pattern(r: random.Random):
    """A sheet of some rectangles with holes and notches, and lines across it as bends - most of them nonsense."""
    size = r.choice((120, 400, 1500))

    def part(low, high):
        return round(r.uniform(low, high) * size)

    def piece(small, large, away):
        return solid.rect(part(small, large), part(small, large), 0, part(-away, away), part(-away, away))

    add = [solid.rect(part(0.4, 1), part(0.2, 0.7))] + [piece(0.05, 0.6, 0.4) for _ in range(r.randint(0, 4))]
    cut = [piece(0.02, 0.2, 0.6) for _ in range(r.randint(0, 3))]
    loops = solid.outline(add, cut) or [solid.rect(size, size)]
    xs, ys = zip(*loops[0])
    if r.random() < 0.5:  # as the importer gives it: closed, or the other way round
        loops = [loop + loop[:1] for loop in loops]
    if r.random() < 0.3:
        loops = [loop[::-1] for loop in loops]
    if r.random() < 0.5:
        loops += [solid.circle(r.choice((6, 13, size / 8)), part(-0.4, 0.4), part(-0.4, 0.4)) for _ in range(3)]
    bends = []
    for _ in range(r.choice((1, 2, 4, 8, 12))):
        kind, over = r.random(), r.uniform(-3, 5)
        if kind < 0.4:
            y = r.choice(ys) + r.choice((0, -3, 5, r.uniform(-20, 20)))
            bend = ((min(xs) - over, y), (max(xs) + over, y))
        elif kind < 0.8:
            x = r.choice(xs) + r.choice((0, -3, 5, r.uniform(-20, 20)))
            bend = ((x, min(ys) - over), (x, max(ys) + over))
        else:
            bend = ((r.choice(xs), r.choice(ys)), (r.choice(xs), r.choice(ys)))
        bends.append(bend if r.random() < 0.5 else bend[::-1])
    return loops, bends, r.choice((1.2, 2.5, 4, 9)), [r.choice((90, 90, -90, 45, 30, -135)) for _ in bends]


def test_random_patterns():
    folded = 0
    for seed in range(300):
        loops, bends, t, angles = random_pattern(random.Random(seed))
        notes = []
        m = solid.fold(loops, bends, t, angles, notes=notes)
        assert m.is_closed(), seed
        kept = m.volume() / solid.plate(loops, t).volume()
        plan = solid._plan(loops, bends, t, angles, None, 0.5, None, lambda text: None)
        roomy = all(zone.line.r == t for zone in plan.zones)  # every bend has the room for its radius
        assert 0.99 < kept < (1.005 if roomy else 1.2), (seed, kept)
        folded += len(notes) < len(bends)
        best = solid.best_angles(loops, bends, t)
        assert len(best) == len(bends) and {abs(a) for a in best} == {90}, seed
    assert folded > 200


def test_speed():
    """200 points and 8 bends take about 40 ms, 1000 points about 70 ms; the limits leave room for a slow machine."""
    for points, holes, limit in ((200, 4, 0.2), (1000, 24, 0.8)):
        n = (points - 24 * holes) // 2
        side = [(900 - 1800 * i / n, 300 + 6 * math.sin(1.7 * i)) for i in range(n + 1)]
        loops = [[(-x, -y) for x, y in side] + side]
        loops += [solid.shifted([(8 * math.cos(i * math.tau / 24), 8 * math.sin(i * math.tau / 24)) for i in range(24)],
                                -850 + 70 * h, (h * 97) % 440 - 220) for h in range(holes)]
        bends = [((-900, y), (900, y)) for y in range(-233, 240, 66)]
        times = []
        for _ in range(3):
            start = time.perf_counter()
            m = solid.fold(loops, bends, 3, [90, -90] * 4)
            times.append(time.perf_counter() - start)
        assert m.is_closed() and min(times) < limit, times


# ---- which way? ---------------------------------------------------------------
def strip(*widths, length=300):
    """A plain strip with bend lines between the widths."""
    y, bends = -sum(widths) / 2, []
    for w in widths[:-1]:
        y += w
        bends.append(((-length / 2, y), (length / 2, y)))
    return [solid.rect(length, sum(widths))], bends


@pytest.mark.parametrize("widths, signs", [
    ((40, 100, 40), "++"), ((15, 45, 120, 45, 15), "++++"), ((30, 60, 60, 60, 30), "++++"),  # U, C, box
    ((80, 60, 100, 60, 80), "+--+"),  # the lips would run into each other: a hat
    ((60, 15, 30, 15, 60), "+--+"),  # one rib
    ((25, 60, 15, 40, 15, 60, 15, 40, 15, 60, 25), "++--++--++"),  # a gate with two ribs and flanges
    ((15, 40, 70, 18, 40, 18, 90, 18, 40, 18, 70, 40, 15), "+++--++--+++"),
])
def test_directions_of_unknown_bends(widths, signs):
    loops, bends = strip(*widths)
    angles = solid.best_angles(loops, bends, 2.5)
    assert "".join("+" if a > 0 else "-" for a in angles) == signs
    assert solid.folds_clear(loops, bends, 2.5, angles)
    assert solid.folds_clear(loops, bends, 2.5) == ("-" not in signs)


def test_arms_that_would_hit_each_other_turn_out():
    outer, _b = box(120, 80, 100)
    bends = [((-60, -40), (-60, 40)), ((-90, -40), (-90, 40)), ((60, -40), (60, 40)), ((90, -40), (90, 40))]
    assert solid.self_hits([outer], bends, 3) > 0
    a = solid.best_angles([outer], bends, 3)  # a hat, whichever way up: both arms alike
    assert a[0] == a[2] == -a[1] == -a[3] and solid.folds_clear([outer], bends, 3, a)
    assert solid.best_angles([outer], [], 3) == [] and solid.best_angles([outer], bends[:1], 3) == [90]


# ---- sections, trays, tubes, hardware --------------------------------------------
@pytest.mark.parametrize("t", [1.2, 2.5, 5])
def test_sections(t):
    close(good(solid.profile([40, 100, 40], 90, 300, t)).size(), (300, 100, 40), 0.02)
    c = good(solid.profile([15, 50, 120, 50, 15], [90] * 4, 300, t))
    close(c.bbox()[0] + c.bbox()[1], (-150, -60, 0, 150, 60, 50), 0.02)
    z = good(solid.profile([30, 60, 40], [90, -90], 200, t, base=1))
    close(z.bbox()[0] + z.bbox()[1], (-100, -30, t - 40, 100, 30, 30), 0.02)
    widths, angles = solid.corrugated(400, 3, 25, 40, t, 60, edge=[(40, 90), (15, 90)])
    assert len(widths) == len(angles) + 1 == 17
    close(good(solid.profile(widths, angles, 900, t)).size(), (900, 400, 40), 0.02)
    widths, angles = solid.corrugated(300, 2, 30, 50, t, 90, first=40)
    assert widths[0] == widths[-1] == 40
    close(good(solid.profile(widths, angles, 500, t)).size(), (500, 300, 30), 0.02)


def test_section_with_holes_notches_and_slanted_ends():
    plain = solid.profile([40, 100, 40], 90, 300, 3)
    hole = solid.circle(12, 100, 0)
    cuts = [(0, hole), (1, solid.slot(60, 20)), (2, solid.rect(40, 20, 0, 0, 15)), (1, solid.rect(30, 30, 5, 150)),
            (9, hole)]
    m = good(solid.profile([40, 100, 40], 90, 300, 3, cuts=cuts))
    assert m.volume() < plain.volume() - 3 * (area(hole) + area(solid.slot(60, 20)))
    near = [p for p in m.v if p[1] < -46 and p[2] > 6.1 and abs(p[0] - 100) < 7]  # in the flange, 20 above the floor
    assert len(near) > 40 and all(math.dist((p[0], p[2]), (100, 20)) == pytest.approx(6, abs=0.01) for p in near)
    slanted = good(solid.profile([40, 100, 40], 90, 300, 3, ends=(None, [(40, 0), 0, (0, 40)])))
    assert max(p[0] for p in slanted.v if p[2] > 39.9) == pytest.approx(110, abs=0.1)
    tongue = good(solid.profile([40, 100, 40], 90, 300, 3, ends=(None, [30, 0, 30])))
    assert max(p[0] for p in tongue.v if p[2] > 6.1) == pytest.approx(120) and tongue.bbox()[1][0] == 150


def test_trays():
    side = Flange(50, lips=[(15, 90)])
    post = good(solid.tray(400, 120, 2.5, front=side, back=side, right=48, holes=[solid.slot(60, 20)]))
    close(post.bbox()[0] + post.bbox()[1], (-200, -60, 0, 200, 60, 50), 0.02)
    lid = good(solid.tray(300, 200, 2, *[Flange(20, -90)] * 4))
    close(lid.bbox()[0] + lid.bbox()[1], (-150, -100, -18, 150, 100, 2), 0.02)
    lips = good(solid.tray(300, 200, 2, *[Flange(60, lips=[(15, 90)])] * 4))
    close(lips.size(), (300, 200, 60), 0.02)
    tabs = good(solid.tray(200, 120, 4, front=[Flange(40, inset=(0, 150)), Flange(40, inset=(150, 0))],
                           back=Flange(30, 45, inset=(60, 60), cuts=[solid.circle(10)])))
    assert tabs.bbox()[1][2] == pytest.approx(40, abs=0.02)
    assert not [p for p in tabs.v if p[2] > 10 and p[1] < 0 and abs(p[0]) < 49.9]  # free between the tabs
    good(solid.tray(200, 100, 3), 60000)


def test_tubes_and_frames():
    pipe = good(solid.tube([(0, 0, 0), (300, 0, 0)], 34, 2.3))
    close(pipe.size(), (300, 34, 34), 0.02)
    assert pipe.volume() == pytest.approx(math.pi * (17**2 - 14.7**2) * 300, rel=0.02)
    good(solid.tube([(0, 0, 0), (200, 0, 0), (200, 150, 0), (200, 150, 120)], 27, 2))
    ring = [(40 * math.cos(i * math.tau / 24), 40 * math.sin(i * math.tau / 24)) for i in range(24)]
    good(solid.tube(ring, 10, closed=True, bend_radius=0), 2 * math.pi**2 * 40 * 25, 0.03)
    for angle in (30, 90, 120):
        close(good(solid.bent_pipe(600, 120, 34, 2.3, angle)).size(), (600, 120, 34), 0.02)
    tube = good(solid.box_tube(300, 38, 75, 2, 0), (38 * 75 - 34 * 71) * 300, 1e-6)
    close(tube.bbox()[0] + tube.bbox()[1], (-150, -19, 0, 150, 19, 75), 0.02)
    close(good(solid.box_tube(300, 40, 40, 2, ends=((1, 1, 0), (1, -1, 0)))).size(), (300, 40, 40), 0.02)
    frame = good(solid.box_frame(1700, 500, 50, 25, 2, across=2, along=1))
    close(frame.bbox()[0] + frame.bbox()[1], (-850, -250, 0, 850, 250, 25), 0.02)
    assert frame.tris < 1500
    assert solid.tube([(0, 0, 0)], 10).f == [] and solid.tube([], 10).f == []


def test_turned_parts_and_hardware():
    bush = good(solid.lathe([(8, 0), (15, 0), (15, 40), (8, 40)]), math.pi * (225 - 64) * 40, 0.02)
    close(bush.size(), (30, 30, 40), 0.02)
    good(solid.lathe([(8, 40), (15, 40), (15, 0), (8, 0)]), bush.volume(), 1e-9)  # drawn the other way round
    good(solid.lathe([(10, 0), (10, 30)]), math.pi * 3000, 0.02)
    close(good(solid.hex_prism(24, 40, 12)).size(), (48 / math.sqrt(3), 24, 40), 0.02)
    for d, flats in ((5, 8), (8, 13), (10, 17), (12, 19), (16, 24), (7, None), (33, None)):
        b = good(solid.bolt(d, 5 * d))
        assert b.bbox()[0][2] == pytest.approx(-5 * d) and b.bbox()[1][2] > 0.5 * d
        n, w = good(solid.nut(d)), good(solid.washer(d))
        good(solid.washer(d, spring=True))
        assert n.bbox()[0][2] == w.bbox()[0][2] == 0 and w.size()[0] > n.size()[1] > 1.3 * d
        if flats:
            assert b.size()[1] == pytest.approx(flats) and n.size()[1] == pytest.approx(flats)
        assert max(m.tris for m in (b, n, w)) < 5000


def test_welds():
    bead = good(solid.weld((0, 0, 0), (80, 0, 0), 5))
    assert bead.size()[0] == pytest.approx(80, abs=0.5) and 4 < bead.size()[1] < 8
    good(solid.weld((0, 0, 0), (0, 0, 900), 6))
    ring = good(solid.weld_ring(30, 5, 8))
    assert ring.bbox()[0][2] == pytest.approx(8 - 3, abs=0.5) and 33 < ring.size()[0] < 38
    good(solid.weld_path([(0, 0, 0), (60, 0, 0), (60, 40, 0), (0, 40, 0)], 5))
    assert solid.weld((1, 1, 1), (1, 1, 1), 5).f == []


# ---- drawings of the samples ---------------------------------------------------------
@pytest.mark.parametrize("name", ["RRS-T-FIX_broken_lines", "RRS-T-LR_left_right_pairs", "RRS-T-SET_frame_parts",
                                  "RRS-TB-001_side_panel"])
def test_parts_of_real_drawings(name):
    parts = [c.part for c in dwg_io.drawing_to_candidates(dwg_io.read_drawing(SAMPLES / f"{name}.dxf"))]
    assert parts
    for part in parts:
        metal, t, notes = area(part.outline[0]) - sum(map(area, part.outline[1:])), part.thickness or 3, []
        good(solid.plate(part.outline, t), metal * t, 1e-5)
        angles = solid.best_angles(part.outline, part.bend_lines, t)
        m = good(solid.fold(part.outline, part.bend_lines, t, angles, notes=notes), metal * t)
        assert notes == [] and (m.size()[2] > 50) == bool(part.bend_lines)
