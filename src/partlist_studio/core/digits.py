"""Every number is shown with the digits 0-9.

Thai digits still come in: typed with Shift on a Thai keyboard, written on a drawing, kept in an old workbook or sent by
a phone. They are changed where text enters the program, so that a code or a quantity is one and the same however it was
typed, and nothing after that (lists, printed papers, Excel, Express) has to think about it.
"""

from __future__ import annotations

import json
import re

THAI = "".join(chr(0x0E50 + n) for n in range(10))
_TO_ARABIC = str.maketrans(THAI, "0123456789")
_TO_THAI = str.maketrans("0123456789", THAI)
_FOUND = re.compile(rf"[{THAI}]|\\u0[eE]5[0-9]")  # as text, or escaped in a JSON file
_PATH = re.compile(r"^(?:[A-Za-z]:)?[\\/]|[\\/][^\\/]+\.\w{2,5}$")
# names of real files and folders: changed, they would not be found any more
_FILES = frozenset({"image", "images", "path", "paths", "file", "files", "file_name", "source_path", "folder"})


def arabic(text):
    """Text with 0-9 for Thai digits; a value that is not text is returned as it is."""
    return text if not isinstance(text, str) or text.isascii() else text.translate(_TO_ARABIC)


def thai(text: str) -> str:
    return text.translate(_TO_THAI)


def _unless_path(text):
    return text if not isinstance(text, str) or text.isascii() or _PATH.search(text) else arabic(text)


def arabic_data(value, key: str = ""):
    """The same for everything inside lists and dicts, the keys too; paths of files stay."""
    if isinstance(value, str):
        return value if key in _FILES else _unless_path(value)
    if isinstance(value, list):
        return [arabic_data(v, key) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in value.items():
        plain = _unless_path(k)
        if plain != k and plain in value:
            plain = k  # both spellings are there: nothing may be lost
        out[plain] = arabic_data(v, key if key in _FILES else k)
    return out


def load_json(text: str):
    """json.loads with 0-9 everywhere (a file without Thai digits costs one search)."""
    data = json.loads(text)
    return arabic_data(data) if _FOUND.search(text) else data
