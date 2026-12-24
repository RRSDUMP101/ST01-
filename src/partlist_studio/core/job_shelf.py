"""งานที่โปรแกรมเก็บไว้เอง: every installation job somebody worked on, kept without anybody pressing 'save'.

A technician ticks steps and types torques beside the vehicle; the file dialog is the last thing on his mind. So each job is
written to a folder of the program as it is, the last one is there again when the program starts, and the others are in the
menu of 'เปิด…'. The file a person saves for himself is his: it is never written to from here.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from .install_manual import InstallJob


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def worth_keeping(job: InstallJob) -> bool:
    return bool(job.job_no or job.customer or job.vin or job.torque or any(r.get("done") or r.get("value") for r in job.record.values()))


class JobShelf:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self._last: dict[str, str] = {}  # id → the job as it was written last

    def _file(self, uid: str) -> Path:
        return self.folder / f"{re.sub(r'[^A-Za-z0-9_-]', '', uid)}.rrsinst"

    def put(self, job: InstallJob, file: str = "") -> bool:
        """Write it when something has changed. OSError when that is not possible."""
        if not job.uid or not worth_keeping(job):
            return False
        data = {**job.as_file(), "file": file}
        text = json.dumps(data, ensure_ascii=False, indent=1)
        if self._last.get(job.uid) == text:
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self._file(job.uid)
        fresh = target.with_suffix(".tmp")  # a power cut must not leave half a job
        fresh.write_text(text, encoding="utf-8")
        os.replace(fresh, target)
        self._last[job.uid] = text
        self._set_current(job.uid)
        return True

    def get(self, uid: str) -> tuple[InstallJob, str, dict] | None:
        """(the job, the file a person saved it to, its product); None = there is none, or it cannot be read."""
        try:
            data = json.loads(self._file(uid).read_text(encoding="utf-8"))
            job = InstallJob.from_dict(data["job"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        job.uid = uid
        product = data.get("product")
        return job, str(data.get("file") or ""), product if isinstance(product, dict) else {}

    def _set_current(self, uid: str) -> None:
        (self.folder / "current.txt").write_text(uid, encoding="utf-8")

    def current(self) -> str:
        """The job that was worked on last ('' = none)."""
        try:
            return (self.folder / "current.txt").read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def forget_current(self) -> None:
        """A new job was begun: the program does not start with the old one."""
        try:
            (self.folder / "current.txt").unlink(missing_ok=True)
        except OSError:
            pass

    def ids(self) -> list[str]:
        """All that are kept, the one that was changed last first."""
        try:
            return [f.stem for f in sorted(self.folder.glob("*.rrsinst"), key=lambda f: -f.stat().st_mtime)]
        except OSError:
            return []

    def recent(self, most: int = 12) -> list[tuple[str, str]]:
        """[(id, 'SO-1234 · ลูกค้า · กระบะ… · แรงขัน 8 จุด · 24/12/2026 11:30')]."""
        out = []
        for uid in self.ids():
            got = self.get(uid)
            if got is None:
                continue
            job = got[0]
            count = sum(e.get("value") is not None for e in job.torque.values())
            when = datetime.fromtimestamp(self._file(uid).stat().st_mtime).strftime("%d/%m/%Y %H:%M")
            name = str(got[2].get("name") or job.product_spec.name)
            out.append((uid, " · ".join(x for x in (job.job_no or "(ไม่มีเลขงาน)", job.customer, job.vin, name if len(name) < 40 else name[:38] + "…", f"แรงขัน {count} จุด" if count else "", when) if x)))
            if len(out) >= most:
                break
        return out
