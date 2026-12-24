"""รับไฟล์ทุกแบบที่ส่งมา: what a person drops on the program → the models in it, or words that say what to do instead.

A supplier sends a .zip, a phone sends a .stp.gz, another office sends the native file of its CAD program. Each is either
opened, or answered with the one thing that helps: how to export it as STEP from that very program.
"""

from __future__ import annotations

import gzip
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import mesh_files

CAD = (".step", ".stp", ".igs", ".iges")
Z3 = (".z3", ".z3asm", ".z3prt")
MESH = (".obj", ".stl", *mesh_files.SUFFIXES)
OWN = (".rrsasm",)
PACKED = (".zip", ".stpz", ".gz")
MODELS = CAD + Z3 + MESH + OWN
ALL = MODELS + PACKED
FILTER = ("โมเดล 3 มิติทุกแบบ (" + " ".join(f"*{s}" for s in ALL) + ");;CAD: STEP / IGES (*.step *.stp *.stpz *.igs *.iges);;ZW3D (*.z3 *.z3asm *.z3prt);;"
          "Mesh: OBJ / STL / 3MF / PLY / GLB (*.obj *.stl *.3mf *.ply *.glb);;ไฟล์บีบอัด (*.zip *.gz);;ทุกไฟล์ (*)")
STEP_FROM = {  # native files of other programs → how to get a STEP out of them
    (".sldprt", ".sldasm", ".slddrw"): ("SolidWorks", "File → Save As → STEP AP214 (*.step)"),
    (".ipt", ".iam"): ("Autodesk Inventor", "File → Export → CAD Format → STEP"),
    (".f3d", ".f3z"): ("Fusion 360", "File → Export → STEP"),
    (".catpart", ".catproduct"): ("CATIA", "File → Save As → stp"),
    (".prt", ".asm"): ("Creo / NX / Solid Edge", "File → Save a Copy / Export → STEP"),
    (".par", ".psm"): ("Solid Edge", "Save As → STEP"),
    (".x_t", ".x_b", ".sat", ".sab", ".jt"): ("Parasolid / ACIS / JT", "เปิดในโปรแกรม CAD แล้วส่งออกเป็น STEP"),
    (".3dm",): ("Rhino", "File → Export Selected → STEP"),
    (".skp",): ("SketchUp", "File → Export → 3D Model → OBJ หรือ STL"),
    (".fcstd",): ("FreeCAD", "File → Export → STEP"),
    (".fbx", ".dae", ".blend", ".gltf", ".3ds", ".max", ".usdz"): ("โปรแกรมงานภาพ 3 มิติ", "ส่งออกเป็น OBJ, STL หรือ GLB"),
    (".dwg", ".dxf"): ("ZWCAD / AutoCAD", "ไฟล์ 2 มิติเปิดที่เมนู “แบบ 2D (DWG/DXF)” – สำหรับ 3 มิติให้ส่งออก STEP จาก ZW3D"),
    (".pdf", ".jpg", ".jpeg", ".png", ".heic"): ("รูปหรือเอกสาร", "ไม่มีรูปทรง 3 มิติ – แนบในการ์ดของชิ้นหรือในขั้นตอนได้"),
}
MOST_FILES, MOST_BYTES = 4000, 4 * 1024 ** 3  # what is unpacked of an archive at the most


@dataclass
class Intake:
    cad: list[Path] = field(default_factory=list)
    z3: list[Path] = field(default_factory=list)
    mesh: list[Path] = field(default_factory=list)
    own: list[Path] = field(default_factory=list)
    said: list[str] = field(default_factory=list)  # what could not be used, and what to do about it
    folder: Path | None = None  # where an archive was unpacked to: `done()` when the files were read

    def any(self) -> bool:
        return bool(self.cad or self.z3 or self.mesh or self.own)

    def done(self) -> None:
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None


def wanted(path: str | Path) -> bool:
    """Is it a file this program takes as a 3D model, or can say something about?"""
    return Path(path).suffix.lower() in ALL or any(Path(path).suffix.lower() in native for native in STEP_FROM)


def advice(path: str | Path) -> str:
    """Why this file cannot be opened, and what to do instead."""
    name, suffix = Path(path).name, Path(path).suffix.lower()
    for native, (program, how) in STEP_FROM.items():
        if suffix in native:
            return f"{name}: ไฟล์ของ {program} – {how}"
    return f"{name}: ไม่ใช่ไฟล์โมเดล 3 มิติที่โปรแกรมรู้จัก – ใช้ STEP (ดีที่สุด), IGES, ZW3D, OBJ, STL, 3MF, PLY หรือ GLB"


def gather(paths: list[str | Path]) -> Intake:
    """Everything usable of what was given: archives are unpacked, folders looked through. The largest CAD file comes
    first: in an archive of an assembly and its parts that is the assembly."""
    out = Intake()
    try:
        for path in map(Path, paths):
            _take(out, path, depth=0)
    except BaseException:
        out.done()
        raise
    for files in (out.cad, out.z3):
        files.sort(key=lambda p: -p.stat().st_size)
    return out


def _take(out: Intake, path: Path, depth: int) -> None:
    suffix = path.suffix.lower()
    if path.is_dir():
        inside = sorted(p for p in path.rglob("*") if p.is_file())[:MOST_FILES]
        for p in inside:
            if p.suffix.lower() in ALL and not p.name.startswith((".", "~$")):
                _take(out, p, depth)
        return
    if not path.is_file():
        out.said.append(f"{path.name}: ไม่พบไฟล์ – อาจถูกย้ายหรือลบไปแล้ว")
    elif path.stat().st_size == 0:
        out.said.append(f"{path.name}: ไฟล์ว่างเปล่า (0 ไบต์) – ดาวน์โหลดหรือส่งออกใหม่")
    elif suffix in CAD:
        out.cad.append(path)
    elif suffix in Z3:
        out.z3.append(path)
    elif suffix in MESH:
        out.mesh.append(path)
    elif suffix in OWN:
        out.own.append(path)
    elif suffix in PACKED and depth < 3:
        _unpack(out, path, depth)
    else:
        out.said.append(advice(path))


def _room(out: Intake) -> Path:
    if out.folder is None:
        out.folder = Path(tempfile.mkdtemp(prefix="rrs_in_"))
    n = sum(1 for _ in out.folder.iterdir())
    place = out.folder / f"{n:03d}"
    place.mkdir()
    return place


def _unpack(out: Intake, path: Path, depth: int) -> None:
    place, before = _room(out), (len(out.cad), len(out.z3), len(out.mesh), len(out.own))
    try:
        if zipfile.is_zipfile(path):
            _unzip(path, place)
        else:  # .gz, and a .stpz that is a gzip
            name = path.stem if path.suffix.lower() == ".gz" else path.stem + ".stp"
            with gzip.open(path) as packed, open(place / name, "wb") as f:
                left = MOST_BYTES
                while chunk := packed.read(1 << 20):
                    left -= len(chunk)
                    if left < 0:
                        raise ValueError("ใหญ่เกินไปเมื่อแตกไฟล์")
                    f.write(chunk)
    except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as e:
        why = "มีรหัสผ่าน – แตกไฟล์เองก่อน" if "password" in str(e).lower() or "encrypted" in str(e).lower() else f"เปิดไม่ได้ ({e})"
        out.said.append(f"{path.name}: {why}")
        return
    for p in sorted(place.rglob("*")):
        if p.is_file() and (p.suffix.lower() in MODELS or p.suffix.lower() in PACKED) and not p.name.startswith("."):
            _take(out, p, depth + 1)
    if before == (len(out.cad), len(out.z3), len(out.mesh), len(out.own)):
        inside = next((p for p in sorted(place.rglob("*")) if p.is_file() and any(p.suffix.lower() in native for native in STEP_FROM)), None)
        out.said.append(f"{path.name}: ไม่มีไฟล์โมเดล 3 มิติที่เปิดได้อยู่ข้างใน" + (f" – {advice(inside)}" if inside else ""))


def _unzip(path: Path, place: Path) -> None:
    """Only files, only inside `place`, and no bomb."""
    with zipfile.ZipFile(path) as z:
        files = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX")]
        if len(files) > MOST_FILES or sum(i.file_size for i in files) > MOST_BYTES:
            raise ValueError("ไฟล์ข้างในมากหรือใหญ่เกินไป")
        for i in files:
            name = i.filename
            if not i.flag_bits & 0x800:  # an old Windows program wrote Thai names without saying so
                try:
                    name = name.encode("cp437").decode("cp874")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            pieces = ["".join("-" if c in '<>:"|?*' or ord(c) < 32 else c for c in x) for x in name.replace("\\", "/").split("/") if x not in ("", ".", "..")]
            if not pieces:
                continue
            target = place.joinpath(*pieces)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as source, open(target, "wb") as f:
                shutil.copyfileobj(source, f)
