"""ภาพซูมที่ทำแล้วเก็บไว้: a zoomed picture takes a second or two, and the same ones are wanted again and again - in the
window of the simulated pictures, in the printed manual, on the phones. They are kept in memory and as files, by what they
show: another step for a part, another colour, another bolt, and the picture is made anew."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from PySide6.QtGui import QPixmap

from ..core import pictures
from ..core.assembly3d import AssemblyModel

KEEP = 6  # so many states of models have their pictures on the disk


def signature(model: AssemblyModel) -> str:
    """Changes with everything a zoomed picture shows besides the part itself: which parts stand there at which step."""
    h = hashlib.md5()
    for p in model.parts:
        if not p.fix:
            h.update(f"{p.id}|{p.step}|{len(p.mesh)}|{len(p.detail)}|{p.look}|{p.color}|{[round(v) for c in p.bounds() for v in c]}\n".encode())
    h.update(json.dumps([[s.phase, s.without, s.brings] for s in model.steps] + [model.paint]).encode())
    return h.hexdigest()[:16]


class Zooms:
    def __init__(self, folder: Path | None):
        self.folder = folder
        self._kept: dict[str, tuple[QPixmap, QPixmap, str]] = {}

    @staticmethod
    def key(model: AssemblyModel, sign: str, card: pictures.Card) -> str:
        parts = [model.part(i) for i in card.ids]
        bolts = [[p.fix[k] for k in ("kind", "size", "length", "side", "at")] for p in parts if p is not None and p.fix]
        return f"{sign}/{hashlib.md5(json.dumps([card.what, card.ids, bolts]).encode()).hexdigest()[:20]}"

    def get(self, key: str) -> tuple[QPixmap, QPixmap, str] | None:
        """(the zoomed picture, the small one of the whole, where it is in words)."""
        if key in self._kept:
            return self._kept[key]
        if self.folder is None:
            return None
        file = self.folder / key
        try:
            where = file.with_suffix(".txt").read_text(encoding="utf-8")
        except OSError:
            return None
        zoom, small = QPixmap(str(file.with_suffix(".jpg"))), QPixmap(str(file.with_suffix(".png")))
        if zoom.isNull():
            return None
        self._kept[key] = (zoom, small, where)
        return self._kept[key]

    def put(self, key: str, zoom: QPixmap, small: QPixmap, where: str) -> None:
        self._kept[key] = (zoom, small, where)
        while len(self._kept) > 400:
            self._kept.pop(next(iter(self._kept)))
        if self.folder is None:
            return
        file = self.folder / key
        try:
            if not file.parent.is_dir():
                file.parent.mkdir(parents=True, exist_ok=True)
                others = sorted((d for d in self.folder.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
                for old in others[KEEP:]:
                    shutil.rmtree(old, ignore_errors=True)
            zoom.save(str(file.with_suffix(".jpg")), "JPG", 90)
            if not small.isNull():
                small.save(str(file.with_suffix(".png")))
            file.with_suffix(".txt").write_text(where, encoding="utf-8")  # last: with it the picture is complete
        except OSError:
            self.folder = None  # a full disk: the memory will do
