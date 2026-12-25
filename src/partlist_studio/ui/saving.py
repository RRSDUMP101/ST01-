"""Small helpers for saving shared data (ui/state.py): what to do on a page when a change was not saved (NotSaved: the main PC
is away, or somebody changed the same thing a moment ago)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager

from PySide6.QtCore import QObject, QTimer

from ..core.access import AccessDenied
from ..core.shelf import NotSaved


@contextmanager
def shown_again(owner: QObject, refresh: Callable[[], object]):
    """Not saved: the page shows again what is saved (also when nothing was sent, so that no typed number stays in a cell as
    if it were). The error goes on to the message box of the program."""
    try:
        yield
    except NotSaved:
        QTimer.singleShot(0, owner, refresh)
        raise


def beside(state, fn: Callable[[], object]) -> bool:
    """Shared data that is kept beside work on a file of this PC (a Part List, a cutting plan that is only tried): when it
    cannot be saved the work goes on and the person is told. True: saved."""
    try:
        fn()
    except NotSaved as e:
        state.notify("ส่วนที่ใช้ร่วมกันยังไม่ได้บันทึก: " + e.text.splitlines()[0])
        return False
    return True


def without(items: list, *gone) -> list:
    """The list without these very objects (list.remove would take the first one that looks the same)."""
    ids = {id(x) for x in gone}
    return [x for x in items if id(x) not in ids]


class SharedBoxes:
    """Boxes of a shared setting on a page where other values may be tried out. This PC alone saves them as it always did.
    With several PCs only what somebody changed here is saved - not what the box showed since the morning - and when it cannot
    be saved the values go on being used here for the trial."""

    def __init__(self, state, boxes: list[tuple[Callable[[], object], Callable[[object], object]]]):
        self.state, self.boxes = state, boxes  # (read the box, put a value in it)
        self.shown = self.read()
        self._tried: list | None = None

    def read(self) -> list:
        return [get() for get, _put in self.boxes]

    def load(self, values: list) -> None:
        """The setting as it is saved now; a box that was changed here keeps what is in it."""
        for i, ((get, put), value) in enumerate(zip(self.boxes, values)):
            if get() == self.shown[i]:
                put(value)
                self.shown[i] = get()
            else:
                self.shown[i] = value

    def save(self, write: Callable[[], object]) -> None:
        mine = self.read()
        if self.state.role == "alone":
            write()
        elif mine == self.shown or mine == self._tried:
            return
        else:
            self._tried = mine
            if not beside(self.state, write):
                return
            self._tried = None
        self.shown = mine


def denied(state, perm) -> str:
    """Why the person here may not do this now: the right is missing, or there is no connection to the main PC."""
    try:
        state.require(perm)
    except (AccessDenied, NotSaved) as e:
        return str(e)
    return ""
