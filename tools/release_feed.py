"""CI: what a release holds, for the programs that update themselves (src/partlist_studio/core/updater.py).

part  the last step of a build, after all its tests: writes down the files of one platform and their sha256
feed  in the publish job: checks that the files are still those, takes over from the release before what could not be built
      this time (GitHub does not always have a Mac with an Apple chip free) and writes update.json

Standard library only."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def version_key(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in text.split("."))


def notes_of(text: str) -> list[str]:
    """The lines '- …' of the first section of docs/WHATS_NEW.md."""
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("## ") and lines:
            break
        if line.startswith("- "):
            lines.append(line[2:].strip())
    return lines


def part(platform: str, version: str, files: list[Path], out: Path) -> dict:
    """files[0] is the one the program downloads; the others are for people."""
    data = {"platform": platform, "version": version,
            "files": [{"name": f.name, "size": f.stat().st_size, "sha256": sha256(f)} for f in files]}
    out.mkdir(parents=True, exist_ok=True)
    (out / f"part-{platform}.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


def fetch(url: str, to: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as resp, open(to, "wb") as fh:
        shutil.copyfileobj(resp, fh)


def feed(inputs: Path, out: Path, repo: str, tag: str, commit: str, published: str, notes: list[str],
         previous: dict | None = None, get=fetch) -> dict | None:
    """Fills out/ with everything the release holds. None: nothing newer than what is published."""
    out.mkdir(parents=True, exist_ok=True)
    old = (previous or {}).get("platforms") or {}
    new: dict[str, dict] = {}
    for file in sorted(inputs.rglob("part-*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        was = old.get(data["platform"])
        if was and version_key(data["version"]) <= version_key(was["version"]):
            continue
        for f in data["files"]:
            found = [p for p in inputs.rglob(f["name"]) if p.is_file()]
            if len(found) != 1 or sha256(found[0]) != f["sha256"]:
                raise SystemExit(f"{f['name']} is not the file that was tested ({len(found)} found)")
            shutil.copyfile(found[0], out / f["name"])
        new[data["platform"]] = {"version": data["version"], "files": data["files"]}
    if not new:
        return None
    for platform, was in old.items():
        if platform in new:
            continue
        for f in was["files"]:  # the same bytes again: every release is complete, its links always work
            get(f["url"], out / f["name"])
            if sha256(out / f["name"]) != f["sha256"]:
                raise SystemExit(f"{f['name']} of the release before is damaged")
        new[platform] = {"version": was["version"], "files": [dict(f) for f in was["files"]]}
        print(f"::warning::{platform} was not built this time - {was['version']} is kept")
    for entry in new.values():
        for f in entry["files"]:
            f["url"] = f"https://github.com/{repo}/releases/download/{tag}/{f['name']}"
        entry.update({k: entry["files"][0][k] for k in ("url", "size", "sha256")})
    data = {"schema": 1, "version": max((e["version"] for e in new.values()), key=version_key), "tag": tag,
            "commit": commit, "published": published, "notes": notes, "platforms": dict(sorted(new.items()))}
    (out / "update.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def main() -> None:
    top = argparse.ArgumentParser()
    sub = top.add_subparsers(dest="what", required=True)
    p = sub.add_parser("part")
    p.add_argument("--platform", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("files", nargs="+", type=Path)
    p = sub.add_parser("feed")
    for name in ("--repo", "--tag", "--commit", "--date"):
        p.add_argument(name, required=True)
    p.add_argument("--inputs", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--notes", type=Path)
    p.add_argument("--previous", default="")
    a = top.parse_args()
    if a.what == "part":
        print(json.dumps(part(a.platform, a.version, a.files, Path("release-part")), indent=1))
        return
    data = feed(a.inputs, a.out, a.repo, a.tag, a.commit, a.date,
                notes_of(a.notes.read_text(encoding="utf-8")) if a.notes else [],
                json.loads(Path(a.previous).read_text(encoding="utf-8")) if a.previous else None)
    with open(os.environ.get("GITHUB_OUTPUT") or os.devnull, "a", encoding="utf-8") as fh:
        fh.write(f"publish={'true' if data else 'false'}\n")
    print(json.dumps(data, ensure_ascii=False, indent=1) if data else "nothing newer than the published release")


if __name__ == "__main__":
    sys.exit(main())
