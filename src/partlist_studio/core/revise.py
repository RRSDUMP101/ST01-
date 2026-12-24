"""แบบฉบับใหม่ของสินค้าเดิม: what a person did with the model before goes over to the new drawing.

RRS corrects a drawing and exports it again. The names, the steps that were moved, the Part No., the photos of the old
model took hours; the file changed three parts. So the parts of the two are matched, everything a person can type is
carried over, and what is new, gone or of another size is said - the technician wants to know that first of all.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from . import assembly3d as a3
from .assembly3d import AssemblyModel, Part3D

SAME = 0.6  # so many of the parts must be those of the old drawing: else it is another product
WORDS = ("name", "group", "part_no", "note", "look", "call", "drawing", "drawing_how", "level", "file_group", "auto_group", "turn", "explode")


@dataclass
class Changes:
    same: int = 0
    added: list[Part3D] = field(default_factory=list)
    gone: list[Part3D] = field(default_factory=list)
    changed: list[tuple[Part3D, Part3D]] = field(default_factory=list)  # (old, new): the same part of another size

    def any(self) -> bool:
        return bool(self.added or self.gone or self.changed)

    def text(self) -> str:
        """'เพิ่ม 3 ชิ้น (คานเสริม), หายไป 1 ชิ้น (…), เปลี่ยนขนาด 2 ชิ้น (…)'."""
        rows = (("เพิ่ม", [p.name for p in self.added]), ("หายไป", [p.name for p in self.gone]), ("เปลี่ยนขนาด", [new.name for _old, new in self.changed]))
        out = []
        for what, names in rows:
            if names:
                kinds = list(dict.fromkeys(re.sub(r"\s\d\d$", "", n) for n in names))
                out.append(f"{what} {len(names)} ชิ้น ({', '.join(kinds[:3])}{' …' if len(kinds) > 3 else ''})")
        return ", ".join(out)


def _real(model: AssemblyModel) -> list[Part3D]:
    return [p for p in model.parts if p.step > 0 and not p.fix and p.group != a3.REF_GROUP and "– กระทะเหล็ก" not in p.name]


def _name(p: Part3D) -> str:
    return re.sub(r"\s\d\d$", "", a3.file_name(p)).strip().lower()


def match(old: AssemblyModel, new: AssemblyModel) -> tuple[list[tuple[Part3D, Part3D, bool]], list[Part3D], list[Part3D]]:
    """Pairs (old, new, is the size the same), and what is left of both. First the parts of the same name and size, each to
    the nearest; then those of the same name; then those that fill the same place under another name."""
    a, b = _real(old), _real(new)
    if not a or not b:
        return [], a, b
    box = {id(p): tuple(np.array(v) for v in p.bounds()) for p in a + b}
    # the two drawings may stand at different places
    shift = _corner(b, box) - _corner(a, box)
    pairs: list[tuple[Part3D, Part3D, bool]] = []

    def size(p: Part3D) -> np.ndarray:
        return np.sort(box[id(p)][1] - box[id(p)][0])

    def middle(p: Part3D, move=0.0) -> np.ndarray:
        return (box[id(p)][0] + box[id(p)][1]) / 2 + move

    def pair(key, far: float, same: bool) -> None:
        nonlocal a, b
        lots = defaultdict(lambda: ([], []))
        for k, parts in enumerate((a, b)):
            for p in parts:
                lots[key(p)][k].append(p)
        taken: set[int] = set()
        for olds, news in lots.values():
            if not olds or not news:
                continue
            d = np.linalg.norm(np.array([middle(p, shift) for p in olds])[:, None] - np.array([middle(p) for p in news])[None], axis=2)
            for _ in range(min(d.shape)):
                i, j = np.unravel_index(int(np.argmin(d)), d.shape)
                if d[i, j] > far:
                    break
                pairs.append((olds[i], news[j], same or bool(np.abs(size(olds[i]) - size(news[j])).max() < 1.5)))
                taken |= {id(olds[i]), id(news[j])}
                d[i, :], d[:, j] = np.inf, np.inf
        a, b = [p for p in a if id(p) not in taken], [p for p in b if id(p) not in taken]

    span = float(np.linalg.norm(np.max([v[1] for v in box.values()], axis=0) - np.min([v[0] for v in box.values()], axis=0)))
    pair(lambda p: (_name(p), *np.round(size(p) / 2.0).astype(int)), span, True)
    if pairs:  # now it is known how far apart the two stand
        shift = np.median([middle(n) - middle(o) for o, n, _same in pairs], axis=0)
    pair(lambda p: _name(p), 0.15 * span, False)
    pair(lambda p: 0, 2.0, False)
    return pairs, a, b


def _corner(parts: list[Part3D], box: dict) -> np.ndarray:
    return np.median([(box[id(p)][0] + box[id(p)][1]) / 2 for p in parts], axis=0)


def likeness(old: AssemblyModel, new: AssemblyModel) -> float:
    """0 … 1: how much of the two drawings is the same product."""
    pairs, a, b = match(old, new)
    return len(pairs) / max(len(pairs) + max(len(a), len(b)), 1)


def carry(old: AssemblyModel, new: AssemblyModel) -> Changes | None:
    """What was typed and moved on `old` is put on `new` (sorted already, its bolts not looked for yet). None: too little is the same, nothing was touched."""
    pairs, gone, added = match(old, new)
    if not pairs or len(pairs) / (len(pairs) + max(len(gone), len(added))) < SAME:
        return None
    out = Changes(sum(1 for *_p, same in pairs if same), added, gone, [(o, n) for o, n, same in pairs if not same])
    titles = {s.title: n for n, s in enumerate(old.steps, 1)}
    before = {id(p): p.step for p in added}
    fresh = [s.title for s in new.steps]
    of_step: dict[int, list[int]] = defaultdict(list)  # step of the new drawing → where a person has its parts
    for o, n, _same in pairs:
        of_step[n.step].append(o.step)
        file, number = a3.file_name(n), n.part_no
        for name in WORDS:
            setattr(n, name, copy.copy(getattr(o, name)))
        n.step, n.part_no = o.step, o.part_no or number
        if file != a3.file_name(n):  # the designer gave it another name: that one finds it in the next drawing
            n.note = " · ".join(x for x in (n.note.split(a3.IN_FILE, 1)[0].strip(" ·"), a3.IN_FILE + file) if x)
    new.steps = copy.deepcopy(old.steps)
    for p in added:
        step = before[id(p)]
        title = fresh[step - 1] if 0 < step <= len(fresh) else ""
        there = of_step.get(step)
        p.step = titles.get(title) or (max(set(there), key=there.count) if there else len(new.steps))
    by_id = {p.id: p for p in new.parts}
    for p in new.parts:  # the rim of a wheel goes with its tyre
        if "– กระทะเหล็ก" in p.name and p.id[:-1] in by_id:
            p.step, p.group = by_id[p.id[:-1]].step, by_id[p.id[:-1]].group
    names = {p.name for p in new.parts}
    new.photos = {**new.photos, **{k: v for k, v in old.photos.items() if k in names}}
    new.drawing_files = {**new.drawing_files, **old.drawing_files}
    new.paint = old.paint or new.paint
    for n, step in enumerate(new.steps, 1):
        if step.no_parts and new.parts_of_step(n):
            step.no_parts = False
    return out
