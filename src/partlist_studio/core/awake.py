"""Keeps the main PC from going to sleep while phones and other PCs work with it (คอมหลายเครื่อง).

Only the sleep that comes by itself when nobody touches the PC: the screen may still go dark, and closing the lid of a
laptop or choosing sleep still puts it to sleep. Linux: nothing is done."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

from . import updater

CONTINUOUS, SYSTEM_REQUIRED = 0x80000000, 0x00000001  # SetThreadExecutionState
CAFFEINATE = "/usr/bin/caffeinate"


class Awake:
    """on() / off(), both from the main thread (Windows remembers the wish of a thread, until that thread ends)."""

    def __init__(self):
        self.active = False
        self._helper: subprocess.Popen | None = None

    def set(self, on: bool) -> None:
        if on:
            self.on()
        else:
            self.off()

    def on(self) -> None:
        if self.active:
            return
        try:
            if sys.platform == "win32":
                self.active = bool(ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(CONTINUOUS | SYSTEM_REQUIRED)))
            elif sys.platform == "darwin":
                # -w: it ends with this program, also when the program is killed
                self._helper = subprocess.Popen([CAFFEINATE, "-i", "-w", str(os.getpid())], env=updater.clean_env(),
                                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.active = True
        except (OSError, AttributeError):  # never a reason not to share
            self.active = False

    def off(self) -> None:
        if not self.active:
            return
        self.active = False
        try:
            if sys.platform == "win32":
                ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(CONTINUOUS))
            elif self._helper is not None:
                self._helper.terminate()
                self._helper.wait(2)
        except (OSError, AttributeError, subprocess.SubprocessError):
            pass
        self._helper = None
