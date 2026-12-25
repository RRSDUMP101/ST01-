"""Makes the library of native/__init__.py from render.c with the C compiler of this computer:

    python src/partlist_studio/native/build.py

Windows: the Visual C++ build tools; macOS, Linux: cc. Exit 0 = made (or already up to date); 1 = no compiler - the program
works without it, its pictures only take longer.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from partlist_studio import native  # noqa: E402


def with_cc(out: Path) -> None:
    cc = os.environ.get("CC") or next((c for c in ("cc", "gcc", "clang") if shutil.which(c)), "")
    if not cc:
        raise RuntimeError("no C compiler (cc, gcc, clang)")
    # no -ffast-math and no fused multiply-add: the same numbers as numpy, on every processor
    subprocess.run([*cc.split(), "-std=c99", "-O3", "-Wall", "-ffp-contract=off", "-fvisibility=hidden", "-shared", "-fPIC",
                    str(native.SOURCE), "-o", str(out), "-lm"], check=True)


def with_msvc(out: Path, folder: str) -> None:
    import setuptools  # noqa: F401 - brings distutils back where Python has none
    from distutils.ccompiler import new_compiler

    cc = new_compiler()  # finds Visual C++ by itself
    # /MT: nothing else has to be on the computer the program is used on
    made = cc.compile([str(native.SOURCE)], output_dir=folder, extra_postargs=["/O2", "/fp:precise", "/MT"])
    cc.link_shared_object(made, str(out))


def build(force: bool = False) -> Path:
    made = native.file()
    if made.is_file() and not force:
        return made
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / made.name
        with_msvc(out, folder) if sys.platform == "win32" else with_cc(out)
        shutil.copyfile(out, made.with_suffix(".new"))
    os.replace(made.with_suffix(".new"), made)
    for old in native.HERE.glob(f"rrs_render_*{native.SUFFIX}"):  # made from an older render.c
        if old != made:
            try:
                old.unlink()
            except OSError:  # Windows: a program that runs has it open
                pass
    if native.load() is None and os.environ.get("RRS_NATIVE") != "0":
        raise RuntimeError(f"{made} was made but cannot be used")
    return made


if __name__ == "__main__":
    try:
        print("fast pictures:", build("--force" in sys.argv))
    except Exception as wrong:  # noqa: BLE001 - whatever is missing, the program works without it
        print("fast pictures: not built -", wrong)
        sys.exit(1)
