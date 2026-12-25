"""The other PCs that use the data of this one (คอมหลายเครื่อง), as the main PC knows them - a part of MobileService
(core/mobile.py): they are paired like the phones and kept in the same list, but they are something else.

    a PC            Device with role "pc" and pc_role, what may be done there at most (a role of core/access.py). It is
                    paired with a code of its own kind: no code for a phone makes a PC of somebody, and the other way round
    who is there    a session: a person of this PC's list of users signed in there with the PIN. Only the hash of the random
                    word is kept, in mobile.json; it is over after 12 hours, with the sign-out (or lock) of that PC, when
                    the user is switched off here, and when the PC is removed
    what may be done   the roles of the person, and of those only what the PC may; never what belongs to this PC itself (users,
                    phones, the link from outside, the settings of the keying bot, taking back old copies)
    the keying bot  one PC at a time types into Express (BotLease)
"""

from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timedelta

from . import access
from .access import Perm

PC_ROLE = "pc"  # Device.role of a PC
CODE_MINUTES = 15
SESSION_S = 12 * 3600
LEASE_S = 120.0
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# what is done at the main PC itself, whoever it is
NEVER_FROM_PC = frozenset({Perm.USERS, Perm.RESTORE, Perm.DEVICE_ADMIN, Perm.ONLINE, Perm.EXPRESS_CONFIG})


def clean_code(code: str) -> str:
    return "".join(str(code or "").upper().split()).replace("-", "")


def _hash(word: str) -> str:
    return hashlib.sha256(word.encode("utf-8")).hexdigest()


class LeaseTaken(Exception):
    """Another PC is typing into Express."""


class BotLease:
    """Who types into Express now. The clock of this PC alone counts: the one that types says again and again that it is
    still there, and when it is silent for LEASE_S another one may."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.word = self.owner = self.who = ""
        self._until = 0.0

    @property
    def taken(self) -> bool:
        return bool(self.word) and self._clock() < self._until

    def _refuse(self) -> None:
        raise LeaseTaken(f"{self.who} กำลังคีย์เข้า Express อยู่ – รอให้เสร็จก่อน")

    def claim(self, owner: str, who: str = "") -> str:
        """owner: which PC (Device.id, 'main'); who: as the others see it. The same PC asking again has it again."""
        if self.taken and self.owner != owner:
            self._refuse()
        self.word, self.owner, self.who = secrets.token_hex(8), owner, who or owner
        self._until = self._clock() + LEASE_S
        return self.word

    def renew(self, word: str, owner: str, who: str = "") -> str:
        """Still typing. A lease that ran out (or was forgotten: this program started again) is given back as long as nobody
        else has taken it."""
        if self.taken and (self.owner != owner or self.word != word):
            self._refuse()
        self.word, self.owner, self.who = str(word)[:40] or secrets.token_hex(8), owner, who or owner
        self._until = self._clock() + LEASE_S
        return self.word

    def holds(self, word: str, owner: str) -> bool:
        return self.taken and bool(word) and self.word == word and self.owner == owner

    def release(self, word: str = "", owner: str = "") -> None:
        """By its word, or everything of a PC that was removed."""
        if (word and self.word == word) or (owner and self.owner == owner):
            self.word = self.owner = self.who = ""
            self._until = 0.0


class PcDevices:
    """Part of MobileService (self.data, self.save, self._event)."""

    def _pc_vars(self) -> None:
        self.pc_invite: dict | None = None  # {code, role, name, expires}: one at a time, for one PC
        self.bot = BotLease()

    # ---- joining ----------------------------------------------------------------------------------------------------
    def new_pc_invite(self, role: str, name: str = "", minutes: float = CODE_MINUTES) -> str:
        """The code another PC joins with: once, within `minutes`. role: what may be done there at most (access.ROLES)."""
        if role not in access.ROLES:
            raise ValueError("เลือกว่าคอมเครื่องนั้นทำอะไรได้")
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        self.pc_invite = {"code": code, "role": role, "name": " ".join((name or "").split())[:40],
                          "expires": datetime.now() + timedelta(minutes=max(1.0, min(float(minutes), 60.0)))}
        return code

    def pc_code(self) -> str:
        """The code that is open now ('' = none)."""
        if self.pc_invite is not None and self.pc_invite["expires"] <= datetime.now():
            self.pc_invite = None
        return self.pc_invite["code"] if self.pc_invite is not None else ""

    def pair_pc(self, code: str, name: str, ip: str = "", agent: str = ""):
        """(device, token) of a PC that knows the code."""
        from .mobile import Device, MobileError

        good = self.pc_code()
        if not good or not secrets.compare_digest(clean_code(code).encode(), good.encode()):
            raise MobileError("รหัสเชื่อมไม่ถูกต้องหรือหมดเวลา – กด + เพิ่มคอม ที่เครื่องหลักอีกครั้ง", 403)
        invite = self.pc_invite
        name = (invite["name"] or " ".join(str(name or "").split())[:40]) or "คอม"
        used, first, n = {d.name for d in self.pcs() if not d.revoked}, name, 1
        while name in used:  # the log tells the PCs apart by their names
            n += 1
            name = f"{first} ({n})"
        token = secrets.token_urlsafe(32)
        now = datetime.now().isoformat(timespec="seconds")
        device = Device(id=secrets.token_hex(6), name=name, role=PC_ROLE, pc_role=invite["role"], token_hash=_hash(token),
                        last_seen=now, last_ip=ip, agent=str(agent or "")[:160])
        self.data.devices.append(device)
        try:
            self.save()
        except Exception:
            self.data.devices = [d for d in self.data.devices if d is not device]
            raise
        self.pc_invite = None
        self._event("device", device)
        return device, token

    def pcs(self) -> list:
        return [d for d in self.data.devices if d.role == PC_ROLE]

    def _pc_changed(self, device_id: str) -> None:
        """A PC was removed or stopped: nobody is signed in there any more, and it does not type into Express."""
        self.data.sessions = [s for s in self.data.sessions if s.get("device") != device_id]
        self.bot.release(owner=device_id)

    # ---- who is there -------------------------------------------------------------------------------------------------
    @property
    def _users(self):
        return getattr(self.state, "users", None)

    @property
    def signin_on(self) -> bool:
        return bool(getattr(self.state, "signin_on", False))

    def session_user(self, device, word: str):
        """The user signed in at this PC, None: nobody (any more)."""
        h = _hash(word) if word else ""
        s = next((s for s in self.data.sessions if h and secrets.compare_digest(str(s.get("hash")), h)), None)
        if s is None or s.get("device") != device.id or not 0 < float(s.get("until") or 0) - time.time() <= SESSION_S:
            return None
        user = self._users.get(s.get("user")) if self._users is not None else None
        return user if user is not None and not user.disabled else None

    def start_session(self, device, user) -> str:
        word = secrets.token_urlsafe(32)
        now = time.time()
        # one person at a time at a PC
        self.data.sessions = [s for s in self.data.sessions if s.get("device") != device.id and float(s.get("until") or 0) > now]
        self.data.sessions.append({"hash": _hash(word), "device": device.id, "user": user.id, "until": int(now + SESSION_S)})
        self.save()
        return word

    def end_session(self, device) -> bool:
        """Nobody is signed in at this PC any more. True: somebody was."""
        left = [s for s in self.data.sessions if s.get("device") != device.id]
        ended = len(left) != len(self.data.sessions)
        if ended:
            self.data.sessions = left
            self.save()
        return ended

    def pc_actor(self, device, user=None) -> access.Actor:
        """Who works there now, and what that person may do from there."""
        given = access.perms_of([device.pc_role]) - NEVER_FROM_PC
        if user is not None:
            roles = tuple(r for r in user.roles if r in access.ROLES)
            return access.Actor(user.id, user.name, roles, "pc", device.id, access.perms_of(roles) & given)
        if self.signin_on:
            return access.VIEWER
        return access.Actor(f"pc:{device.id}", device.name, (device.pc_role,), "pc", device.id, given)
