"""ผลิตภัณฑ์ที่เพิ่มเอง: products RRS adds by itself, without a new version of the program.

The program knows the four bodies it was written with. Every other one - a new size of tray, a cage body, a second dump
body - is an entry a person makes (or lets the program make from a CAD file that was read), kept in a file of its own and
from then on treated like the four: it can be chosen for a job, has its sizes, and has a standard 3D model of its own.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, fields, replace
from pathlib import Path

import numpy as np

from . import install_manual as im
from .assembly3d import REF_GROUP, AssemblyModel

BUILT_IN = dict(im.PRODUCTS)
KINDS = {  # what the checks and the form need to know of a product → how a person says it
    "tray": "กระบะพื้นเรียบ / คอก / แบบอื่นที่ยึดบนแชสซี", "box": "ตู้ทึบ / ตู้แห้ง", "tipper": "กระบะดั้มพ์ (ยกเท)", "trailer": "หางลากพ่วง",
}
OF_SEQUENCE = {"tray": "tray", "dump": "tipper", "trailer": "trailer"}  # what `sequences.kind_of` says → the kind of product
SHORT = {"tray": "กระบะพื้นเรียบ", "box": "ตู้ทึบ", "tipper": "กระบะดั้มพ์", "trailer": "หางลาก"}
NO_NAME = re.compile(r"(?i)(model|assembly|assem|asm|part|export|untitled|unnamed|new|file|test|drawing|body|step|cad|รวม|งานประกอบ|แบบ|โมเดล|ไฟล์)?[\s\d.()]*")  # says nothing of the product
DENSITY = {"อะลูมิเนียม": 2.7, "แผ่นตีนไก่": 2.7, "ยาง": 1.2, "พลาสติกดำ": 1.1, "เลนส์แดง": 1.1, "เลนส์ส้ม": 1.1}  # g/cm³ by the look; else steel
NUMBERS = [f.name for f in fields(im.Product) if f.name not in ("key", "name", "kind", "note", "cab", "vehicle")]
MAKES = {  # what the name of a file calls another make of vehicle → how it is written
    "isuzu|อีซูซุ|d-?max": "Isuzu", "hino|ฮีโน่": "Hino", "toyota|โตโยต้า|hilux|revo": "Toyota", "fuso|canter|ฟูโซ่": "Fuso", "mitsubishi|มิตซู|triton": "Mitsubishi",
    "nissan|นิสสัน|navara": "Nissan", "mazda|มาสด้า|bt-?50": "Mazda", "chevrolet|เชฟ|colorado": "Chevrolet", "suzuki|ซูซูกิ|carry": "Suzuki", "foton|โฟตอน": "Foton",
    "mercedes|benz|เบนซ์": "Mercedes-Benz", "volvo|วอลโว่": "Volvo", "scania|สแกนเนีย": "Scania", "ud ?trucks": "UD Trucks", "sinotruk|howo": "Sinotruk", "hyundai|ฮุนได": "Hyundai",
    "kia|เกีย": "Kia", "mg": "MG", "gwm|poer": "GWM", "tata|ทาทา": "Tata", "byd|บีวายดี": "BYD", "riddara|ริดดารา": "Riddara", "ram": "RAM", "jac": "JAC", "dongfeng": "Dongfeng", "faw": "FAW"}


class Catalogue:
    """The products of the program: the built-in ones, those that were added, and the built-in ones that were changed."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.own: dict[str, im.Product] = {}
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8")).get("products", [])
        except (OSError, ValueError, AttributeError):
            rows = []
        for row in rows if isinstance(rows, list) else []:
            product = product_from(row)
            if product is not None:
                self.own[product.key] = product
        self._publish()

    def _publish(self) -> None:
        """`im.PRODUCTS` is what the rest of the program looks at."""
        im.PRODUCTS.clear()
        im.PRODUCTS.update({k: self.own.get(k, p) for k, p in BUILT_IN.items()})
        im.PRODUCTS.update({k: p for k, p in self.own.items() if k not in BUILT_IN})

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_suffix(".tmp")
        fresh.write_text(json.dumps({"format": "rrs-products/1", "products": [asdict(p) for p in self.own.values()]}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(fresh, self.path)

    def put(self, product: im.Product) -> im.Product:
        """Added, or changed. A product without a key gets one."""
        if not product.key:
            stamp = int(time.time() * 1000)
            while f"own_{stamp:x}" in im.PRODUCTS:
                stamp += 1
            product = replace(product, key=f"own_{stamp:x}")
        if BUILT_IN.get(product.key) == product:
            self.own.pop(product.key, None)
        else:
            self.own[product.key] = product
        self._save()
        self._publish()
        return product

    def remove(self, key: str) -> bool:
        """An added product goes; a built-in one gets its first values back."""
        if self.own.pop(key, None) is None:
            return False
        self._save()
        self._publish()
        return True

    def take(self, row: dict) -> bool:
        """A product that came with a job file from another computer: added when it is not known here."""
        product = product_from(row)
        if product is None or product.key in im.PRODUCTS:
            return False
        self.put(product)
        return True


def is_own(key: str) -> bool:
    return key in im.PRODUCTS and key not in BUILT_IN


def product_from(row) -> im.Product | None:
    """A product as it stands in a file: None when it makes no sense."""
    if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9_]{1,40}", str(row.get("key", ""))) or row.get("kind") not in KINDS or not str(row.get("name", "")).strip():
        return None
    values = {"key": row["key"], "name": str(row["name"]).strip(), "kind": row["kind"], "note": str(row.get("note", "")),
              "cab": row["cab"] if row.get("cab") in im.CABS else "", "vehicle": str(row.get("vehicle") or "").strip()}
    for name in NUMBERS:
        try:
            number = float(row.get(name) or 0)
        except (TypeError, ValueError):
            number = 0.0
        values[name] = number if name in ("mass", "payload") else round(number)
    return im.Product(**values)


def of_kind(kind: str) -> list[im.Product]:
    return [p for p in im.PRODUCTS.values() if p.kind == kind]


# --------------------------------------------------------------------------- what a model says of its product
def measure(model: AssemblyModel) -> dict:
    """Sizes and mass of the body that was read: {'length', 'width', 'height', 'mass', 'cg_y', 'body_cg_z'} (mm, kg). The
    height is over the frame of the vehicle where the drawing tells where that is, else over all."""
    parts = [p for p in model.parts if p.step > 0 and not p.fix and p.group != REF_GROUP]
    if not parts:
        return {}
    lo, hi = model.bounds(parts)
    rails = [p.bounds() for p in model.parts if p.group == REF_GROUP and "แชสซี" in p.name and "แท่น" not in p.name]
    bottom = max(b[1][2] for b in rails) if rails else lo[2]
    if not lo[2] - 300 < bottom < hi[2]:
        bottom = lo[2]
    out = {"length": round(hi[0] - lo[0]), "width": round(hi[1] - lo[1]), "height": round(hi[2] - bottom)}
    mass, moment = 0.0, np.zeros(3)
    for p in parts:
        m, at = _mass(p)
        mass += m
        moment += m * at
    if mass > 1.0:
        at = moment / mass
        out |= {"mass": round(mass), "cg_y": round(float(at[1]) - (lo[1] + hi[1]) / 2), "body_cg_z": round(float(at[2]) - bottom)}
    return out


def _mass(part) -> tuple[float, np.ndarray]:
    """kg and the middle of the mass, from the volume the faces close in; a mesh that does not close counts nothing."""
    from .cad_import import _closed

    if part.shape != "mesh" or not part.mesh or any(len(f) != 3 for f in part.mesh):
        return 0.0, np.zeros(3)
    tri = np.asarray(part.mesh, dtype=float)
    closed, _volume = _closed(tri)
    if not closed:
        return 0.0, np.zeros(3)
    origin = tri.reshape(-1, 3).mean(0)
    t = tri - origin
    v = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])) / 6.0
    volume = float(v.sum())
    if abs(volume) < 1e-6:
        return 0.0, np.zeros(3)
    at = origin + (v[:, None] * t.sum(1) / 4.0).sum(0) / volume
    return abs(volume) * DENSITY.get(part.look, 7.85) * 1e-6, at


def title_from(file: str) -> str:
    """The name of a product from the name of its file: 'งานประกอบ_คอกผลไม้-ford v3.stp' → 'งานประกอบ คอกผลไม้ ford v3'."""
    name = re.sub(r"(?i)\.(stpz?|step|igs|iges|z3|z3asm|z3prt|obj|stl|ply|3mf|glb|gz|zip|rrsasm)$", "", Path(file).name)
    return re.sub(r"[\s_\-]+", " ", re.sub(r"(?i)\.(stp|step)$", "", name)).strip() or "สินค้าใหม่"


def make_from(file: str) -> str:
    """The make of the vehicle, when the name of the file says that it is not the Ford: 'คอก Isuzu NLR.stp' → 'Isuzu NLR'."""
    name = title_from(file)
    for words, make in MAKES.items():
        found = re.search(rf"(?i)(?<![a-z])(?:{words})(?![a-z])((?:\s+[A-Z0-9\-]{{2,8}})?)", name)
        if found:
            more = found.group(1).strip()
            return f"{make} {more}" if more and not re.fullmatch(r"(?i)v?\d{1,2}|new|rev\w*", more) else make
    return ""


def draft(model: AssemblyModel, file: str, kind: str = "") -> im.Product:
    """A new product for a model that was just read: a person looks it over before it is kept."""
    size = measure(model)
    note = f"วัดจากโมเดล {Path(file).name} โดยโปรแกรม – ตรวจกับแบบจริงก่อนใช้" if size else ""
    if size.get("mass"):
        note += " · น้ำหนักคิดจากปริมาตรชิ้นในแบบ"
    make, name = make_from(file), title_from(file)
    if NO_NAME.fullmatch(name) and size:
        name = f"{SHORT.get(kind, 'กระบะ')} {size['width'] / 1000:.2f} × {size['length'] / 1000:.2f} ม."
        if any(p.name == name for p in im.PRODUCTS.values()):
            name += time.strftime(" (%d/%m/%Y %H:%M)")
    return im.Product("", name, kind if kind in KINDS else "tray", size.get("length", 0), size.get("width", 0), size.get("height", 0), note,
                      mass=size.get("mass", 0), cab=im.OTHER if make else "", vehicle=make)
