"""ค้นหาด้วยเสียง: what the phone heard, turned into words the search finds (core/smart_search.py).

The phone's own service writes the Thai down as it sounds, with several guesses. A code that is said letter by letter comes back
as Thai syllables, a number sometimes in words:

    อาร์อาร์เอส ที ศูนย์สองสอง      -> rrs t 022
    เสาหน้าหกสิบขวา                 -> เสาหน้า 60 ขวา
    ทีศูนย์สองสองขีดแปดสิบสี่         -> t 022-84

A run of Thai becomes a code only when all of it is letters, digits and signs; a word such as ห้าม or ดีเซล stays a word.
Each guess is looked for as it was heard and in these forms, and the one that finds the best row is taken (choose).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache

from .smart_search import THAI, Matcher

LETTERS = {
    "เอ": "a", "บี": "b", "ซี": "c", "ดี": "d", "อี": "e", "เอฟ": "f", "จี": "g", "เอช": "h", "เฮช": "h", "เฮ็ช": "h", "เอ็ช": "h", "ไอ": "i",
    "เจ": "j", "เค": "k", "แอล": "l", "เอล": "l", "เอ็ล": "l", "เอ็ม": "m", "เอม": "m", "เอ็น": "n", "เอน": "n", "โอ": "o", "พี": "p", "คิว": "q",
    "อาร์": "r", "อา": "r", "เอส": "s", "เอ็ส": "s", "ที": "t", "ยู": "u", "วี": "v", "ดับเบิลยู": "w", "ดับเบิ้ลยู": "w", "ดับบลิว": "w",
    "เอ็กซ์": "x", "เอ็ก": "x", "เอ๊กซ์": "x", "เอกซ์": "x", "วาย": "y", "แซด": "z", "แซ็ด": "z", "เซ็ด": "z",
}
DIGITS = {"ศูนย์": 0, "สูญ": 0, "หนึ่ง": 1, "เอ็ด": 1, "สอง": 2, "ยี่": 2, "สาม": 3, "สี่": 4, "ห้า": 5, "หก": 6, "เจ็ด": 7, "แปด": 8, "เก้า": 9}
UNITS = {"สิบ": 10, "ร้อย": 100, "พัน": 1000}
SIGNS = {"ขีดกลาง": "-", "ขีด": "-", "ลบ": "-", "แดช": "-", "ไฮเฟน": "-", "ทับ": "/", "สแลช": "/", "จุด": ".", "คูณ": "x", "เว้นวรรค": " ", "วรรค": " "}

MOST = 18  # guesses looked for

_KIND = {**{k: "a" for k in LETTERS}, **{k: "n" for k in (*DIGITS, *UNITS)}, **{k: "s" for k in SIGNS}}
_LONGEST = sorted(_KIND, key=len, reverse=True)
_ANY = "|".join(_LONGEST)
_NUMBER_WORDS = "|".join(sorted((*DIGITS, *UNITS), key=len, reverse=True))
_THAI_RUN = re.compile(f"[{THAI}]+")
# a number inside other words: two number words or more (หกสิบ, สองจุดห้า) - one alone may be a part of a word (ห้าม, สี่เหลี่ยม)
_NUMBER_RUN = re.compile(f"(?:{_NUMBER_WORDS})(?:จุด)?(?:{_NUMBER_WORDS})+(?:จุด(?:{_NUMBER_WORDS})+)?")
# one number word before a measure: ท่อกลมสองนิ้ว, ดั้มพ์สามราว
_MEASURE = re.compile(f"({'|'.join(sorted(DIGITS, key=len, reverse=True))})(?=นิ้ว|หุน|มิล|มม|เมตร|ราว|ล้อ|ตัน|ชั้น|คิว)")
_MARKS = re.compile("[\u0e31\u0e34-\u0e3a\u0e47-\u0e4e]")  # hangs on the letter before


def _number(words: Sequence[str]) -> str:
    """[ศูนย์, สอง, สอง] -> 022, [แปด, สิบ, สี่] -> 84, [หนึ่ง, ร้อย, ยี่, สิบ] -> 120"""
    if not any(w in UNITS for w in words):
        return "".join(str(DIGITS[w]) for w in words)
    total, last = 0, None
    for w in words:
        if w in UNITS:
            total += (1 if last is None else last) * UNITS[w]
            last = None
        else:
            total += last or 0
            last = DIGITS[w]
    return str(total + (last or 0))


def _split(run: str) -> list[str] | None:
    """The run in letter names, number words and signs; None when a part of it is another word."""

    @lru_cache(maxsize=None)
    def rest(at: int) -> tuple[str, ...] | None:
        if at == len(run):
            return ()
        for w in _LONGEST:
            if run.startswith(w, at) and not _MARKS.match(run[at + len(w):at + len(w) + 1]):
                tail = rest(at + len(w))
                if tail is not None:
                    return (w, *tail)
        return None

    found = rest(0)
    return None if found is None else list(found)


def _write(parts: Sequence[str]) -> str:
    """The pieces of a run: letters together, a number together, a space between them, the signs as signs."""
    out, i = [], 0
    while i < len(parts):
        kind = _KIND[parts[i]]
        j = i
        while j < len(parts) and _KIND[parts[j]] == kind and kind != "s":
            j += 1
        if kind == "s":
            out.append(SIGNS[parts[i]])
            i += 1
            continue
        text = _number(parts[i:j]) if kind == "n" else "".join(LETTERS[p] for p in parts[i:j])
        if out and out[-1] not in SIGNS.values():
            out.append(" ")
        out.append(text)
        i = j
    return "".join(out)


def as_code(text: str) -> str:
    """The runs that are nothing but letter names, digits and signs, written as they would be typed."""
    def one(m: re.Match) -> str:
        parts = _split(m.group())
        return m.group() if parts is None else f" {_write(parts)} " if any(_KIND[p] != "s" for p in parts) else _write(parts)
    out = _THAI_RUN.sub(one, text)
    return " ".join(re.sub(r"\s*([-/.])\s*(?=[0-9a-z])", r"\1", out).split())


def numbers(text: str) -> str:
    """Numbers said in words inside a name: เสาหน้าหกสิบขวา -> เสาหน้า 60 ขวา"""
    def one(m: re.Match) -> str:
        after = m.string[m.end():m.end() + 1]
        parts = _split(m.group()) if not _MARKS.match(after) else None
        return m.group() if parts is None else f" {_write(parts)} "
    text = _NUMBER_RUN.sub(one, text)
    return " ".join(_MEASURE.sub(lambda m: f" {DIGITS[m.group(1)]} ", text).split())


def variants(text: str) -> list[str]:
    """What was heard, and the other ways to write it; the likeliest first, none twice."""
    text = " ".join(str(text or "").strip(" .,?!ฯ").split())
    code = as_code(text.lower())
    full = numbers(code)
    joined = re.sub(r"(?<=\d) (?=\d)", "", full)  # digits said one by one: 0 4 -> 04
    return list(dict.fromkeys(v for v in (text, code, full, joined) if v))


def choose(heard: Iterable[str], rows: Iterable[Sequence[str]]) -> tuple[str, int]:
    """(words to search with, rows found): of all guesses the one that finds the best row, the earlier one among equals. Nothing
    found: the first guess as it would be typed, 0."""
    heard = list(heard)
    guesses = list(dict.fromkeys(v for t in heard for v in variants(t)))[:MOST]
    rows = list(rows)
    for loose in (False, True):
        best = ("", 0, 0)
        for g in guesses:
            m = Matcher(g, loose)
            if not m:
                continue
            scores = [s for s in map(m, rows) if s]
            if scores and max(scores) > best[1]:
                best = (g, max(scores), len(scores))
        if best[0]:
            return best[0], best[2]
    first = variants(heard[0] if heard else "") or [""]
    return first[-1], 0
