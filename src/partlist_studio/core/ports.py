"""The two ports of the server (core/mobile_server.py) when another program already has one of them."""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import sys
import time

PROGRAM = "RRS Part List Studio"  # what /api/ping says
NEXT = 9  # so many ports after the usual one are looked at: 8081-8089, 8444-8452


def is_free(port: int, host: str = "0.0.0.0") -> bool:
    """The server could take this port now (tried in the same way as the server takes it)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
            s.listen(1)
        except (OSError, OverflowError):
            return False
    return True


def soon_free(port: int, wait_s: float = 1.0) -> bool:
    """The same, but a port that was closed a moment ago (the program is opened again, new ports) gets a moment."""
    end = time.monotonic() + wait_s
    while not is_free(port):
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def next_free(port: int, but: int = 0) -> int:
    """The first free port after this one (never `but`); 0: none of them."""
    return next((p for p in range(port + 1, min(port + NEXT, 65535) + 1) if p != but and is_free(p)), 0)


def is_this_program(port: int, timeout: float = 2.0) -> bool:
    """What has the port is this program (opened by another user of this computer). Nothing is sent but the question."""
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # only asked who it is, on this computer
    conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=timeout, context=context)
    try:
        conn.request("GET", "/api/ping")
        return json.loads(conn.getresponse().read(4096)).get("app") == PROGRAM
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()
