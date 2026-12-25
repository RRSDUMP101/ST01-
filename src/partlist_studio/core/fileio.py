"""Saving the company data safely: a file is written next to the old one, flushed to the disk and then put in its
place (a power cut or a full disk leaves the old file, never half of the new one), and dated copies are kept."""

from __future__ import annotations

import os
import shutil
import time
from datetime import date, datetime
from pathlib import Path


WAITS = (0.02, 0.05, 0.1, 0.2, 0.3)  # a virus scanner or a backup has the file open for a moment (Windows)


def _replace(tmp: Path, path: Path) -> None:
    for wait in WAITS:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, path)


def _keep(path: Path) -> Path | None:
    """The file as it is now, under another name (None: there is none)."""
    if not path.exists():
        return None
    old = path.with_name(path.name + ".old")
    old.unlink(missing_ok=True)
    try:
        os.link(path, old)  # no copy of many MB at every save
    except OSError:
        shutil.copy2(path, old)
    return old


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding=encoding, newline="") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    _replace(tmp, path)


def atomic_write_texts(files: list[tuple[str | Path, str]], encoding: str = "utf-8") -> None:
    """Several files that belong together: all are on the disk before the first one takes its place, so a full disk changes
    none of them. When a later one cannot be put in its place, the earlier ones are put back: all of them or none."""
    if len(files) == 1:
        atomic_write_text(*files[0], encoding=encoding)
        return
    ready: list[tuple[Path, Path]] = []
    done: list[tuple[Path, Path | None]] = []
    try:
        for path, text in files:
            path = Path(path)
            tmp = path.with_name(path.name + ".tmp")
            ready.append((tmp, path))
            with open(tmp, "w", encoding=encoding, newline="") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
        for tmp, path in ready:
            old = _keep(path)
            _replace(tmp, path)
            done.append((path, old))
    except OSError:
        for path, old in reversed(done):
            if old is not None:
                _replace(old, path)
            else:
                path.unlink(missing_ok=True)
        for tmp, _path in ready:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    for _path, old in done:
        try:
            if old is not None:
                old.unlink(missing_ok=True)
        except OSError:
            pass  # only a copy too much; the next save takes its name


def backup_daily(path: str | Path, keep: int = 14, today: date | None = None) -> Path | None:
    """Copy the file to backups/<name>-YYYYMMDD<ext> once a day (the first save of the day), keeping `keep` copies."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return None
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    day = (today or date.today()).strftime("%Y%m%d")
    target = folder / f"{path.stem}-{day}{path.suffix}"
    if not target.exists():
        shutil.copy2(path, target)
    copies = sorted(folder.glob(f"{path.stem}-*{path.suffix}"))
    for old in copies[:-keep] if keep > 0 else []:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def backups(path: str | Path) -> list[Path]:
    """The copies of a file, newest first: <name>.bak, then the dated ones."""
    path = Path(path)
    out = [path.with_name(path.name + ".bak")] if path.with_name(path.name + ".bak").is_file() else []
    out += sorted((path.parent / "backups").glob(f"{path.stem}-*{path.suffix}"), reverse=True)
    return out


def set_aside(path: str | Path) -> Path:
    """Rename a file that cannot be read to <name>.corrupt-<time><ext> (kept for IT, never overwritten)."""
    path = Path(path)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    target = path.with_name(f"{path.stem}.corrupt-{stamp}{path.suffix}")
    n = 1
    while target.exists():  # never over an earlier bad copy
        n += 1
        target = path.with_name(f"{path.stem}.corrupt-{stamp}-{n}{path.suffix}")
    os.replace(path, target)
    return target
