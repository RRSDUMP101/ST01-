"""What the network says about the name of a PC - without waiting long. A Mac may ask half a minute for a name that no
server knows, Windows many seconds, and Python cannot stop such a question."""

from __future__ import annotations

import ipaddress
import socket
import threading
import time

WAIT_S = 2.0

_lock = threading.Lock()
_asked: dict[str, tuple[threading.Thread, float, list[str]]] = {}  # the questions that are still on their way


def is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _ask(name: str, found: list[str]) -> None:
    try:
        found.extend(dict.fromkeys([str(info[4][0]) for info in socket.getaddrinfo(name, None, socket.AF_INET)]))
    except (OSError, UnicodeError, ValueError):
        pass


def look_up(names: list[str], wait_s: float = WAIT_S) -> dict[str, list[str]]:
    """The IPv4 addresses of these names, as far as they are known after wait_s. All are asked at the same time. An answer
    that comes later is there for the next call, and a question on its way is not asked again: nobody waits for it twice."""
    jobs = {}
    with _lock:
        for name in dict.fromkeys(names):
            job = _asked.get(name)
            if job is None:
                found: list[str] = []
                job = (threading.Thread(target=_ask, args=(name, found), name="name-of-a-pc", daemon=True),
                       time.monotonic(), found)
                job[0].start()
                _asked[name] = job
            jobs[name] = job
    out = {}
    for name, (thread, since, found) in jobs.items():
        thread.join(max(0.0, since + wait_s - time.monotonic()))
        out[name] = [] if thread.is_alive() else list(found)
        if not thread.is_alive():
            with _lock:
                if _asked.get(name) is jobs[name]:
                    del _asked[name]
    return out
