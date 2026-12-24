"""ไฟล์ที่ส่งมาหลายแบบ: archives, folders and mesh files of other programs become models, or a sentence that helps."""

import gzip
import json
import struct
import zipfile

import numpy as np
import pytest

from partlist_studio.core import assembly3d as a3
from partlist_studio.core import intake, mesh_files

BOX = np.array([[x, y, z] for x in (0, 100) for y in (0, 40) for z in (0, 10)], dtype=float)
FACES = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]


def _size(part) -> list[int]:
    lo, hi = part.bounds()
    return [round(hi[i] - lo[i]) for i in range(3)]


def _3mf(path, unit="millimeter", item='transform="1 0 0 0 1 0 0 0 1 500 0 0"') -> None:
    v = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in BOX)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in FACES)
    xml = (f'<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           f'<object id="1" name="แผ่นพื้น" type="model"><mesh><vertices>{v}</vertices><triangles>{t}</triangles></mesh></object>'
           '<object id="2" name="ชุด"><components><component objectid="1"/><component objectid="1" transform="0 1 0 -1 0 0 0 0 1 0 0 200"/></components></object>'
           f'</resources><build><item objectid="2" {item}/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", xml)


def _ply(path, text: bool) -> None:
    head = f"ply\nformat {'ascii' if text else 'binary_little_endian'} 1.0\ncomment x\nelement vertex 8\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\n" \
           "element face 12\nproperty list uchar int vertex_indices\nend_header\n"
    if text:
        body = "".join(f"{x} {y} {z} 200\n" for x, y, z in BOX) + "".join(f"3 {a} {b} {c}\n" for a, b, c in FACES)
        path.write_bytes((head + body).encode())
    else:
        path.write_bytes(head.encode() + b"".join(struct.pack("<fffB", *p, 200) for p in BOX) + b"".join(struct.pack("<Biii", 3, *f) for f in FACES))


def _glb(path) -> None:
    blob = (BOX / 1000).astype("<f4").tobytes() + np.array(FACES, dtype="<u2").tobytes()
    scene = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
             "nodes": [{"name": "ชุด", "children": [1], "translation": [1, 0, 0]}, {"name": "คาน", "mesh": 0, "scale": [2, 1, 1]}],
             "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
             "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1]}}],
             "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3"}, {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"}],
             "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 96}, {"buffer": 0, "byteOffset": 96, "byteLength": 72}], "buffers": [{"byteLength": len(blob)}]}
    text = json.dumps(scene).encode()
    text += b" " * (-len(text) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob)) + struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(blob), 0x004E4942) + blob)


def test_3mf_ply_and_glb_become_parts_in_mm(tmp_path):
    _3mf(tmp_path / "a.3mf")
    flat, up = mesh_files.load(tmp_path / "a.3mf")
    assert flat.name == "แผ่นพื้น" and _size(flat) == [100, 40, 10] and flat.bounds()[0][0] == 500  # placed by the build item
    assert _size(up) == [40, 100, 10] and up.bounds()[0][2] == 200  # turned by the component
    _3mf(tmp_path / "in.3mf", unit="inch", item="")
    assert _size(mesh_files.load(tmp_path / "in.3mf")[0]) == [2540, 1016, 254]
    for text in (True, False):
        _ply(tmp_path / "ขาเต้า.ply", text)
        part = mesh_files.load(tmp_path / "ขาเต้า.ply")[0]
        assert part.name == "ขาเต้า" and _size(part) == [100, 40, 10] and len(part.mesh) == 12
    _glb(tmp_path / "c.glb")
    part = mesh_files.load(tmp_path / "c.glb")[0]
    assert part.name == "คาน" and _size(part) == [200, 10, 40] and part.bounds()[0][0] == 1000 and part.color == "#FF0000"  # metres, Y up
    model = a3.model_from_files([tmp_path / "a.3mf", tmp_path / "ขาเต้า.ply"])
    assert len(model.parts) == 3 and len({p.id for p in model.parts}) == 3


def test_a_damaged_mesh_file_says_so(tmp_path):
    for name, make in (("a.3mf", _3mf), ("b.ply", lambda p: _ply(p, False)), ("c.glb", _glb)):
        make(tmp_path / name)
        data = (tmp_path / name).read_bytes()
        for cut in (0, 3, 30, len(data) // 2, len(data) - 5):
            (tmp_path / name).write_bytes(data[:cut])
            with pytest.raises(ValueError):
                mesh_files.load(tmp_path / name)
    (tmp_path / "cloud.ply").write_text("ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\n1 2 3\n")
    with pytest.raises(ValueError, match="จุด"):
        mesh_files.load(tmp_path / "cloud.ply")


def test_what_a_supplier_sends_is_found_in_its_archive(tmp_path):
    (tmp_path / "ฝาท้าย.stl").write_bytes(b"solid x")
    with zipfile.ZipFile(tmp_path / "งานลูกค้า.zip", "w") as z:
        z.writestr("แบบ/ชิ้นเล็ก.stp", "x" * 10)
        z.writestr("แบบ/รวม.step", "x" * 500)
        z.writestr("__MACOSX/แบบ/._รวม.step", "junk")
        z.writestr("อ่านก่อน.txt", "hello")
        z.write(tmp_path / "ฝาท้าย.stl", "mesh/ฝาท้าย.stl")
        z.writestr("../../หนี.stp", "xx")
    got = intake.gather([tmp_path / "งานลูกค้า.zip"])
    assert [p.name for p in got.cad] == ["รวม.step", "ชิ้นเล็ก.stp", "หนี.stp"] and [p.name for p in got.mesh] == ["ฝาท้าย.stl"]
    assert all(got.folder in p.parents for p in got.cad) and not got.said  # nothing lands outside its own folder
    folder = got.folder
    got.done()
    assert not folder.exists()
    with gzip.open(tmp_path / "ดั้มพ์.stp.gz", "wb") as f:
        f.write(b"ISO-10303-21;")
    with gzip.open(tmp_path / "ดั้มพ์2.stpz", "wb") as f:
        f.write(b"ISO-10303-21;")
    got = intake.gather([tmp_path / "ดั้มพ์.stp.gz", tmp_path / "ดั้มพ์2.stpz"])
    assert {p.name for p in got.cad} == {"ดั้มพ์.stp", "ดั้มพ์2.stp"}
    got.done()
    got = intake.gather([tmp_path])  # a whole folder, with the archives in it
    assert len(got.mesh) == 2 and len(got.cad) == 5
    got.done()


def test_a_file_that_cannot_be_opened_gets_an_answer_that_helps(tmp_path):
    def said(name: str, data: bytes = b"x") -> str:
        (tmp_path / name).write_bytes(data)
        got = intake.gather([tmp_path / name])
        got.done()
        assert not got.any()
        return " ".join(got.said)

    assert "SolidWorks" in said("กระบะ.SLDASM") and "STEP" in said("กระบะ.SLDASM")
    assert "SketchUp" in said("a.skp") and "Inventor" in said("a.iam") and "ZWCAD" in said("a.dwg")
    assert "0 ไบต์" in said("a.stp", b"") and "เปิดไม่ได้" in said("เสีย.zip") and "ไม่ใช่ไฟล์โมเดล" in said("a.xyz")
    assert "ไม่พบไฟล์" in intake.gather([tmp_path / "ไม่มี.stp"]).said[0]
    with zipfile.ZipFile(tmp_path / "sw.zip", "w") as z:
        z.writestr("a.sldprt", "x")
    got = intake.gather([tmp_path / "sw.zip"])
    assert "ไม่มีไฟล์โมเดล" in got.said[0] and "SolidWorks" in got.said[0]
    got.done()
    assert intake.wanted("x.STP") and intake.wanted("x.sldprt") and not intake.wanted("x.docx")
