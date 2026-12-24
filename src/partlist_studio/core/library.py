"""แบบประจำผลิตภัณฑ์: the real model RRS uses for a product, kept by the program.

A STEP file takes a minute or two to read, and what a person then does with it - names, the order, confirmed bolts, the
colour - used to be gone when he forgot to save. So the model that was imported for a product becomes the one the program
opens for every job of that product, and every change to it is kept by itself.

Two files a product: the triangles (tens of MB, written once) and the words (everything else, written again and again).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, fields
from pathlib import Path

import numpy as np

from .assembly3d import AssemblyModel, Part3D

FORMAT = "rrs-standard/1"
WORDS = [f.name for f in fields(Part3D) if f.name not in ("mesh", "detail")]


def _triangles(faces: list, kind=np.float32) -> np.ndarray | None:
    """The faces as an array, when they all are triangles."""
    try:
        t = np.asarray(faces, dtype=kind)
    except ValueError:
        return None
    return t if t.ndim == 3 and t.shape[1:] == (3, 3) else None


class Library:
    def __init__(self, folder: str | Path, exact: bool = False):
        """`exact`: the triangles as they are, to the last digit (twice the size)."""
        self.folder, self.number = Path(folder), np.float64 if exact else np.float32
        self._known: dict[str, dict] = {}  # product → {part id: (its mesh, its detail)} as they are in the file of triangles
        self._last: dict[str, str] = {}  # product → the words as they were written last

    def _files(self, product: str) -> tuple[Path, Path]:
        return self.folder / f"{product}.npz", self.folder / f"{product}.json"

    def has(self, product: str) -> bool:
        return all(f.is_file() for f in self._files(product))

    def about(self, product: str) -> dict:
        """What is kept: {'name', 'file', 'at', 'parts'}; empty when there is nothing."""
        try:
            return json.loads(self._files(product)[1].read_text(encoding="utf-8")).get("about", {}) if self.has(product) else {}
        except (OSError, ValueError):
            return {}

    def put(self, product: str, model: AssemblyModel, file: str = "") -> None:
        """Keep this model for the product (a second or two for a big one: on a worker thread)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        shapes, words = self._files(product)
        ids, arrays, known = [], [], {}
        for p in model.parts:
            if p.fix:
                continue  # the shape of a bolt follows from its size
            for what, faces in (("mesh", p.mesh), ("detail", p.detail)):
                t = _triangles(faces, self.number) if faces else None
                if t is not None:
                    ids.append([p.id, what, len(t)])
                    arrays.append(t)
            known[p.id] = (p.mesh, p.detail)
        fresh = shapes.with_suffix(".new")
        with open(fresh, "wb") as f:
            save = np.savez if self.number is np.float64 else np.savez_compressed  # files that were read: quick, not small
            save(f, tri=np.concatenate(arrays) if arrays else np.zeros((0, 3, 3), self.number), ids=np.array(json.dumps(ids)))
        about = {"name": model.name, "file": file, "at": time.strftime("%Y-%m-%d %H:%M"), "parts": sum(1 for p in model.parts if p.step > 0 and not p.fix)}
        text = self._words(model, about, {(i, w) for i, w, _n in ids})
        words.unlink(missing_ok=True)  # never the words of one model with the triangles of another
        os.replace(fresh, shapes)
        self._write(words, text)
        self._known[product], self._last[product] = known, text

    def keep_words(self, product: str, model: AssemblyModel) -> str:
        """Write what has changed: 'same', 'kept', or 'shapes' when the shapes themselves are others now (then `put` it)."""
        known = self._known.get(product)
        if known is None or not self.has(product):
            return "shapes"
        for p in model.parts:
            if not p.fix and (p.id not in known or known[p.id][0] is not p.mesh or known[p.id][1] is not p.detail):
                return "shapes"
        stored = {(i, w) for i, pair in known.items() for w, faces in zip(("mesh", "detail"), pair) if faces and len(faces[0]) == 3}
        about = json.loads(self._last[product])["about"] if product in self._last else self.about(product)
        text = self._words(model, about, stored)
        if text == self._last.get(product):
            return "same"
        self._write(self._files(product)[1], text)
        self._last[product] = text
        return "kept"

    def get(self, product: str) -> AssemblyModel | None:
        """The model that is kept (seconds for a big one: on a worker thread)."""
        shapes, words = self._files(product)
        if not self.has(product):
            return None
        text = words.read_text(encoding="utf-8")
        data = json.loads(text)
        if data.get("format") != FORMAT:
            raise ValueError("ไฟล์แบบประจำเป็นรุ่นที่โปรแกรมนี้อ่านไม่ได้")
        with np.load(shapes) as kept:
            tri, ids = kept["tri"].astype(float), json.loads(str(kept["ids"]))
        if self.number is np.float32:
            tri = tri.round(4)
        faces, at = {}, 0
        for part_id, what, count in ids:
            faces[part_id, what] = tri[at:at + count].tolist()
            at += count
        for p in data["parts"]:
            for what in ("mesh", "detail"):
                p.setdefault(what, faces.get((p["id"], what), []))
        model = AssemblyModel.from_dict(data)
        model.source = "file"
        self._known[product] = {p.id: (p.mesh, p.detail) for p in model.parts if not p.fix}
        self._last[product] = text
        return model

    def decided(self, product: str) -> list[dict]:
        """The bolts a person changed or confirmed on the model that is kept."""
        try:
            parts = json.loads(self._files(product)[1].read_text(encoding="utf-8"))["parts"] if self.has(product) else []
        except (OSError, ValueError, KeyError):
            return []
        return [p["fix"] for p in parts if p.get("fix") and (p["fix"].get("confirmed") or p["fix"].get("edited"))]

    # ---- the one before
    def put_aside(self, product: str) -> bool:
        """The model that is kept makes room for another one, and can be brought back (`bring_back`)."""
        if not self.has(product):
            return False
        for f, old in zip(self._files(product), self._files(f"{product}~1")):
            os.replace(f, old)
        self._known.pop(product, None)
        self._last.pop(product, None)
        return True

    def bring_back(self, product: str) -> bool:
        """The model before this one is the kept one again; the two change places."""
        if not self.has(f"{product}~1"):
            return False
        here = self.has(product)
        for f, old in zip(self._files(product), self._files(f"{product}~1")):
            if here:
                os.replace(f, f.with_suffix(".swap"))
            os.replace(old, f)
            if here:
                os.replace(f.with_suffix(".swap"), old)
        self._known.pop(product, None)
        self._last.pop(product, None)
        return True

    def remove(self, product: str) -> None:
        for f in self._files(product):
            f.unlink(missing_ok=True)
        self._known.pop(product, None)
        self._last.pop(product, None)

    @staticmethod
    def _write(path: Path, text: str) -> None:
        fresh = path.with_suffix(".tmp")  # a power cut must not leave half a file
        fresh.write_text(text, encoding="utf-8")
        os.replace(fresh, path)

    @staticmethod
    def _words(model: AssemblyModel, about: dict, stored: set) -> str:
        parts = []
        for p in model.parts:
            row = {n: getattr(p, n) for n in WORDS}
            if not p.fix:
                for what in ("mesh", "detail"):
                    if getattr(p, what) and (p.id, what) not in stored:
                        row[what] = getattr(p, what)  # faces with more than three corners: with the words
            parts.append(row)
        head = AssemblyModel(model.name, [], model.steps, "file", model.note, model.photos, model.drawing_files, model.paint).to_dict()
        return json.dumps({**head, "format": FORMAT, "about": about, "parts": parts}, ensure_ascii=False)


# --------------------------------------------------------------------------- whose drawing is it?
FIRST_OF = {"dump": "dump_body", "tray": "flat_tray", "trailer": "trailer_box"}  # what `sequences.kind_of` says → the product of the program
LOOK_AT = 5  # so many kept models are compared with a new drawing at the most


@dataclass
class Whose:
    product: str = ""
    sure: bool = False  # no question is needed
    before: AssemblyModel | None = None  # the model of that product this drawing is a new edition of


def owner_of(library: Library, kind: str, file: str, model: AssemblyModel, current: str) -> Whose:
    """Which product a drawing that was just read belongs to (on a worker: kept models are read). It is sure when most of its
    parts are those of a kept model - a new edition of that one -, or when the product that is being worked on, or the first
    of its kind, still has no model. A second body of a kind never takes the place of the first without a word."""
    from . import revise
    from .catalogue import OF_SEQUENCE, is_own
    from .install_manual import PRODUCTS

    look = Library(library.folder)  # its own: the one of the page remembers what is on the screen
    kept = {k: look.about(k) for k in PRODUCTS if look.has(k)}
    want = OF_SEQUENCE.get(kind, "")
    likely = [k for k in (current, *(k for k, a in kept.items() if a.get("file") == file), *(k for k in kept if PRODUCTS[k].kind == want)) if k in kept]
    best = (0.0, "", None)
    for k in list(dict.fromkeys(likely))[:LOOK_AT]:
        try:
            old = look.get(k)
        except (OSError, ValueError, KeyError):
            continue
        same = revise.likeness(old, model)
        if same > best[0]:
            best = (same, k, old)
    if best[0] >= revise.SAME:
        return Whose(best[1], True, best[2])
    if want:
        if current in PRODUCTS and PRODUCTS[current].kind == want:
            return Whose(current, current not in kept)
        first = FIRST_OF[kind]
        return Whose(first, first not in kept)
    return Whose(current if is_own(current) else "", is_own(current) and current not in kept)


# --------------------------------------------------------------------------- files that were read before
READER = 1  # one more whenever `cad_import` makes something else of the same file: what was kept is then read again
KEEP_FILES, KEEP_BYTES = 12, 900_000_000


class ReadBefore:
    """What came out of a CAD file, kept under its content: the same file is there again in seconds instead of minutes -
    whatever it is called now and whichever folder it lies in."""

    def __init__(self, folder: str | Path):
        self.store = Library(folder, exact=True)

    @staticmethod
    def key(path: str | Path) -> str:
        sign = hashlib.sha1(f"{READER}/{Path(path).suffix.lower()[:3]}/".encode())
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                sign.update(chunk)
        return f"cad_{sign.hexdigest()}"

    def get(self, key: str) -> AssemblyModel | None:
        try:
            model = self.store.get(key)
            if model is not None:
                for f in self.store._files(key):
                    os.utime(f)  # used now: the last to be thrown away
        except Exception:  # noqa: BLE001 - a damaged file of the store: the CAD file is read again
            self.store.remove(key)
            return None
        self.store._known.pop(key, None)
        self.store._last.pop(key, None)
        return model

    def put(self, key: str, model: AssemblyModel, file: str) -> None:
        """Never in the way of the import: a full disk means that nothing is kept."""
        try:
            self.store.put(key, model, file)
            self._throw_away()
        except (OSError, ValueError):
            self.store.remove(key)
        self.store._known.pop(key, None)
        self.store._last.pop(key, None)

    def _throw_away(self) -> None:
        kept = sorted(self.store.folder.glob("cad_*.npz"), key=lambda f: -f.stat().st_mtime)
        size = 0
        for n, f in enumerate(kept):
            size += f.stat().st_size
            if n and (n >= KEEP_FILES or size > KEEP_BYTES):
                self.store.remove(f.stem)
