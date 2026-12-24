"""ไฟล์สามเหลี่ยมนอกจาก OBJ / STL: 3MF, PLY และ GLB (glTF) → ชิ้นส่วน (มม., Z ขึ้น).

Every CAD program and every scanner writes one of these when it cannot write STEP. Read with the standard library and numpy.
"""

from __future__ import annotations

import json
import re
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from .assembly3d import Part3D, _clean_name, _group_of

SUFFIXES = (".3mf", ".ply", ".glb")
MOST = 400 * 1024 * 1024  # bytes: the largest file inside a 3MF that is unpacked


def load(path: str | Path) -> list[Part3D]:
    """The parts of the file. ValueError with words for the user when it cannot be read."""
    kind = Path(path).suffix.lower()
    try:
        found = {".3mf": _read_3mf, ".ply": _read_ply, ".glb": _read_glb}[kind](Path(path))
    except (KeyError, IndexError, struct.error, zipfile.BadZipFile, ElementTree.ParseError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise ValueError(f"ไฟล์ {kind[1:].upper()} เสียหรือไม่ครบ ({type(e).__name__})") from e
    parts = []
    for name, tri, colour in found:
        tri = np.asarray(tri, dtype=float)
        tri = tri[np.isfinite(tri).all(axis=(1, 2))] if tri.size else tri
        if not len(tri):
            continue
        name = _clean_name(name, f"ชิ้นที่ {len(parts) + 1}")
        parts.append(Part3D(f"m{len(parts) + 1}", name, _group_of(name), "mesh", mesh=np.round(tri, 4).tolist(), **({"color": colour} if colour else {})))
    if not parts:
        raise ValueError(f"ไม่พบรูปทรงในไฟล์ {Path(path).name}")
    return parts


# --------------------------------------------------------------------------- 3MF
UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}


def _tag(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _matrix(text: str | None) -> np.ndarray:
    """The 12 numbers of a 3MF transform: rows of a 3 × 3, then the shift (row vectors)."""
    m = np.eye(4)
    values = [float(v) for v in (text or "").split()]
    if len(values) == 12:
        m[:, :3] = np.array(values).reshape(4, 3)
    return m


def _read_3mf(path: Path) -> list[tuple]:
    with zipfile.ZipFile(path) as z:
        names = [i for i in z.infolist() if i.filename.lower().endswith(".model")]
        if not names:
            raise ValueError("ไฟล์ 3MF นี้ไม่มีโมเดลอยู่ข้างใน")
        if sum(i.file_size for i in names) > MOST:
            raise ValueError("ไฟล์ 3MF นี้ใหญ่เกินไป – ส่งออกเป็น STEP แทน")
        roots = {("/" + i.filename.lstrip("/")).lower(): ElementTree.fromstring(z.read(i)) for i in names}
    objects: dict[tuple[str, str], tuple] = {}  # (file, id) → (name, triangles or None, [(file, id, matrix)])
    main = next((n for n in roots if n.endswith("/3dmodel.model")), next(iter(roots)))
    for file, root in roots.items():
        for o in (e for e in root.iter() if _tag(e) == "object"):
            name, tri, inside = o.get("name") or o.get("partnumber") or "", None, []
            for e in o.iter():
                if _tag(e) == "mesh":
                    v = np.array([[float(p.get(a)) for a in "xyz"] for p in e.iter() if _tag(p) == "vertex"], dtype=float).reshape(-1, 3)
                    f = np.array([[int(t.get(a)) for a in ("v1", "v2", "v3")] for t in e.iter() if _tag(t) == "triangle"], dtype=int).reshape(-1, 3)
                    tri = v[f] if len(f) else np.zeros((0, 3, 3))
                elif _tag(e) == "component":
                    where = next((v for k, v in e.attrib.items() if k.endswith("path")), "").lower() or file
                    inside.append((where, e.get("objectid"), _matrix(e.get("transform"))))
            objects[file, o.get("id")] = (name, tri, inside)
    unit = UNITS.get((roots[main].get("unit") or "millimeter").lower(), 1.0)
    out: list[tuple] = []

    def put(file: str, key: str, m: np.ndarray, name: str, depth: int) -> None:
        own, tri, inside = objects[file, key]
        if tri is not None:
            points = np.c_[tri.reshape(-1, 3), np.ones(len(tri) * 3)] @ m
            tri = (points[:, :3] * unit).reshape(-1, 3, 3)
            out.append((own or name, tri[:, ::-1] if np.linalg.det(m[:3, :3]) < 0 else tri, ""))
        if depth > 30:
            raise ValueError("ไฟล์ 3MF นี้อ้างถึงตัวเองวนไม่จบ")
        for where, inner, shift in inside:
            put(where, inner, shift @ m, own or name, depth + 1)

    items = [e for e in roots[main].iter() if _tag(e) == "item"]
    for e in items:
        where = next((v for k, v in e.attrib.items() if k.endswith("path")), "").lower() or main
        put(where, e.get("objectid"), _matrix(e.get("transform")), e.get("partnumber") or path.stem, 0)
    if not items:
        for file, key in objects:
            put(file, key, np.eye(4), path.stem, 0)
    return out


# --------------------------------------------------------------------------- PLY
PLY_TYPES = {"char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
             "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4", "float": "f4", "float32": "f4", "double": "f8", "float64": "f8"}


def _read_ply(path: Path) -> list[tuple]:
    data = path.read_bytes()
    end = re.search(rb"end_header\r?\n", data)
    if not data.startswith(b"ply") or not end:
        raise ValueError("ไม่ใช่ไฟล์ PLY")
    order, elements = "<", []  # [(name, count, [(name, type, type of the count or '')])]
    text = False
    for line in data[:end.start()].decode("ascii", "replace").splitlines():
        word = line.split()
        if word[:1] == ["format"]:
            text, order = word[1] == "ascii", ">" if "big" in word[1] else "<"
        elif word[:1] == ["element"]:
            elements.append((word[1], int(word[2]), []))
        elif word[:1] == ["property"]:
            elements[-1][2].append((word[4], PLY_TYPES[word[3]], PLY_TYPES[word[2]]) if word[1] == "list" else (word[2], PLY_TYPES[word[1]], ""))
    points, faces = np.zeros((0, 3)), []
    at = end.end()
    words = data[at:].split() if text else []
    k = 0
    for name, count, props in elements:
        if not any(p[2] for p in props):  # rows of one length
            names = [p[0] for p in props]
            if text:
                table = np.array(words[k:k + count * len(props)], dtype=float).reshape(count, len(props))
                k += count * len(props)
                got = {n: table[:, i] for i, n in enumerate(names)}
            else:
                kind = np.dtype([(n, order + t) for n, t, _c in props])
                table = np.frombuffer(data, kind, count, at)
                at += kind.itemsize * count
                got = {n: table[n].astype(float) for n in names}
            if name == "vertex":
                points = np.stack([got["x"], got["y"], got["z"]], axis=1)
            continue
        for _row in range(count):
            for prop, kind, counted in props:
                if text:
                    n = int(words[k]) if counted else 1
                    k += 1 if counted else 0
                    values = [int(float(w)) for w in words[k:k + n]]
                    k += n
                else:
                    n = 1
                    if counted:
                        n = int(np.frombuffer(data, order + counted, 1, at)[0])
                        at += np.dtype(counted).itemsize
                    values = np.frombuffer(data, order + kind, n, at).tolist()
                    at += np.dtype(kind).itemsize * n
                if name == "face" and counted and prop in ("vertex_indices", "vertex_index"):
                    faces += [(values[0], values[i], values[i + 1]) for i in range(1, n - 1)]
    if not faces:
        raise ValueError("ไฟล์ PLY นี้มีแต่จุด (point cloud) ไม่มีผิว – แปลงเป็นผิวสามเหลี่ยมหรือส่งออก STEP แทน")
    return [(path.stem.replace("_", " "), points[np.array(faces, dtype=int)], "")]


# --------------------------------------------------------------------------- GLB
GLB_TYPES = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
WIDE = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _read_glb(path: Path) -> list[tuple]:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise ValueError("ไม่ใช่ไฟล์ GLB (glTF แบบไฟล์เดียว)")
    at, scene, blob = 12, None, b""
    while at + 8 <= len(data):
        size, kind = struct.unpack_from("<II", data, at)
        chunk = data[at + 8:at + 8 + size]
        if kind == 0x4E4F534A:
            scene = json.loads(chunk.decode("utf-8"))
        elif kind == 0x004E4942:
            blob = chunk
        at += 8 + size
    if scene is None:
        raise ValueError("ไฟล์ GLB เสีย: ไม่มีรายการชิ้น")
    if any(x in scene.get("extensionsRequired", []) for x in ("KHR_draco_mesh_compression", "EXT_meshopt_compression")):
        raise ValueError("ไฟล์ GLB นี้บีบอัดแบบพิเศษ (Draco) – ส่งออกใหม่โดยไม่บีบอัด หรือใช้ STEP")

    def numbers(index: int) -> np.ndarray:
        a = scene["accessors"][index]
        view, kind, wide = scene["bufferViews"][a["bufferView"]], np.dtype(GLB_TYPES[a["componentType"]]), WIDE[a["type"]]
        start, step = view.get("byteOffset", 0) + a.get("byteOffset", 0), view.get("byteStride") or kind.itemsize * wide
        raw = np.lib.stride_tricks.as_strided(np.frombuffer(blob, "u1")[start:], (a["count"], kind.itemsize * wide), (step, 1)) \
            if start + step * (a["count"] - 1) + kind.itemsize * wide <= len(blob) else None
        if raw is None:
            raise ValueError("ไฟล์ GLB เสีย: ข้อมูลไม่ครบ")
        return np.ascontiguousarray(raw).view(kind).reshape(a["count"], wide)

    out: list[tuple] = []

    def put(index: int, m: np.ndarray, depth: int) -> None:
        node = scene["nodes"][index]
        own = np.eye(4)
        if "matrix" in node:
            own = np.array(node["matrix"], dtype=float).reshape(4, 4).T
        else:
            x, y, z, w = node.get("rotation", (0, 0, 0, 1))
            own[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                                    [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                                    [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) * np.array(node.get("scale", (1, 1, 1)))
            own[:3, 3] = node.get("translation", (0, 0, 0))
        m = m @ own
        if "mesh" in node:
            mesh = scene["meshes"][node["mesh"]]
            for prim in mesh["primitives"]:
                if prim.get("mode", 4) != 4:
                    continue
                v = numbers(prim["attributes"]["POSITION"]).astype(float) @ m[:3, :3].T + m[:3, 3]
                f = numbers(prim["indices"]).reshape(-1) if "indices" in prim else np.arange(len(v))
                tri = v[f[:len(f) // 3 * 3].astype(int)].reshape(-1, 3, 3) * 1000.0  # glTF is in metres, Y up, front at +Z
                tri = np.stack((tri[..., 0], -tri[..., 2], tri[..., 1]), axis=-1)
                out.append((node.get("name") or mesh.get("name") or path.stem, tri[:, ::-1] if np.linalg.det(m[:3, :3]) < 0 else tri, _colour(scene, prim)))
        if depth > 60:
            raise ValueError("ไฟล์ GLB นี้อ้างถึงตัวเองวนไม่จบ")
        for child in node.get("children", []):
            put(child, m, depth + 1)

    scenes = scene.get("scenes") or [{"nodes": list(range(len(scene.get("nodes", []))))}]
    for index in scenes[scene.get("scene", 0)].get("nodes", []):
        put(index, np.eye(4), 0)
    return out


def _colour(scene: dict, prim: dict) -> str:
    try:
        rgb = scene["materials"][prim["material"]]["pbrMetallicRoughness"]["baseColorFactor"][:3]
        return "#" + "".join(f"{round(255 * min(max(c, 0.0), 1.0) ** (1 / 2.2)):02X}" for c in rgb)
    except (KeyError, IndexError, TypeError):
        return ""
