"""The keying bot and the other PCs: one PC at a time types into Express, and what was typed is noted where the documents are.

This PC alone and the main one ask the lease of the main PC (core/pc_devices.BotLease) directly, a joined PC through the link
(commands bot.claim, bot.renew, bot.release, bot.mark in core/pc_api.py). What was typed into Express is a fact: when the main
PC cannot be told at once the note stays here (`unsent`), is sent again, and the person is told until it is through.
"""

from __future__ import annotations

from datetime import datetime

from ..core import access
from ..core.access import AccessDenied, Perm
from ..core.movements import ST_CANCELLED, ST_POSTED
from ..core.pc_devices import LeaseTaken
from ..core.shelf import NotSaved

RENEW_S = 40  # the lease is kept for 120 seconds
OWNER = "main"


class Keying:
    """One run of the bot. `lost`: another PC may be typing now - this one stops at the next document."""

    def __init__(self, state):
        self.state = state
        self.joined = getattr(state, "role", "alone") == "joined"
        self.lease = ""
        self.lost = ""
        self.unsent: list[tuple[str, str, str]] = []  # (document, "keyed" / "partial" / "number", the number)

    @property
    def _bot(self):
        return getattr(getattr(self.state, "mobile", None), "bot", None)

    def claim(self, docs, again: bool = False) -> None:
        """Before the first key. NotSaved: another PC is typing, one of the documents was keyed meanwhile, or no connection."""
        self.lost = ""
        if self.joined:
            self.lease = str(self.state._ask("bot.claim", docs=[d.doc_no for d in docs], again=bool(again)).get("lease") or "")
            return
        for d in docs:
            now = self.state.ledger.find(d.doc_no)
            if now is None or now.status != ST_POSTED:
                raise NotSaved(f"{d.doc_no} {now.status if now else 'ถูกลบแล้ว'} – คีย์เข้า Express ไม่ได้")
            if (now.keyed_at or now.express_no) and not again:
                raise NotSaved(f"{d.doc_no} คีย์เข้า Express แล้ว" + (f" โดย {now.keyed_by}" if now.keyed_by else "")
                               + " – ตรวจใน Express ก่อน")
        if self._bot is not None:
            try:
                self.lease = self._bot.claim(OWNER, "เครื่องหลัก")
            except LeaseTaken as e:
                raise NotSaved(str(e)) from e

    def renew(self) -> str:
        """Every RENEW_S seconds while it types. Answers what is wrong ('' = nothing)."""
        try:
            if self.joined:
                self.state._ask("bot.renew", lease=self.lease)
            elif self._bot is not None:
                self._bot.renew(self.lease, OWNER, "เครื่องหลัก")
            self.lost = ""
        except (NotSaved, AccessDenied, LeaseTaken) as e:
            self.lost = str(e)
        return self.lost

    def release(self) -> None:
        if not self.lease:
            return
        lease, self.lease = self.lease, ""
        try:
            if self.joined:
                self.state._ask("bot.release", lease=lease)
            elif self._bot is not None:
                self._bot.release(lease)
        except (NotSaved, AccessDenied):
            pass  # it ends by itself after two minutes

    # ---- what was typed ----------------------------------------------------------------------------------------------
    def mark(self, doc, state: str) -> None:
        """state: 'keyed' = saved in Express, 'partial' = open there and not saved. NotSaved: noted in `unsent`."""
        self._note(doc.doc_no, state, "")

    def number(self, doc, number: str) -> None:
        """The number Express gave. ValueError / AccessDenied as AppState.set_express_no; NotSaved: noted in `unsent`."""
        self._note(doc.doc_no, "number", number)

    def _note(self, no: str, what: str, number: str) -> None:
        if self.unsent:  # in the order it happened
            self.send_again()
        try:
            if self.unsent:
                raise NotSaved(self.state._why_offline() if self.joined else "")
            self._write(no, what, number)
        except NotSaved:
            self.unsent.append((no, what, number))
            raise

    def send_again(self) -> bool:
        """True: everything is noted now."""
        while self.unsent:
            try:
                self._write(*self.unsent[0])
            except NotSaved:
                return False
            except (AccessDenied, ValueError):  # refused for good (the document is gone, no right): not asked again
                pass
            self.unsent.pop(0)
        return True

    def _write(self, no: str, what: str, number: str) -> None:
        state = self.state
        doc = state.ledger.find(no)
        if doc is None:
            raise ValueError(f"ไม่พบเอกสาร {no}")
        if what == "number":
            if state.set_express_no(doc, number, source="bot"):
                state.save_library()
            return
        if self.joined:
            state._ask("bot.mark", doc=no, state=what, lease=self.lease)
            return
        access.require(state.now_acting, Perm.EXPRESS_KEY)
        now = datetime.now().isoformat(timespec="seconds")
        if what == "keyed":
            doc.keyed_at, doc.key_partial, doc.keyed_by = now, "", state.who()
        else:
            doc.key_partial = now
        if doc.status == ST_CANCELLED:  # cancelled on another PC while it was typed: it has to go in Express too
            doc.void_in_express = True
        state.log("doc.keyed" if what == "keyed" else "doc.key_partial", "doc", no, source="bot")
        state.save_library()

    def left_text(self) -> str:
        """The notes that are not through, in words."""
        names = {"keyed": "คีย์และบันทึกใน Express แล้ว", "partial": "พิมพ์ค้างไว้ ยังไม่บันทึกใน Express", "number": "เลขที่ Express"}
        return "\n".join(f"{no}: {names[what]}" + (f" {number}" if number else "") for no, what, number in self.unsent)
