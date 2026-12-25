"""One search for the whole program (PC and phone): type the words in any order, without the dashes and brackets.

    เสาหน้า 60 ขวา · เสาหน้าขวา60   -> เสาหน้า(ขวา) 60
    rrsa017 · a-017                 -> RRS-A-017
    ฝาข้าง 2.5                      -> ฝาข้าง(209)กระบะ2.50
    t-022-84                        -> RRS-T-022-L-84

Every word of the query has to be in the row (in any of its fields). A number is found where a number of the text
begins with it: "60" finds 60 and 600, not 260. Nothing found that way: a second, loose look - without the tone
marks (เสาหนา = เสาหน้า), a Thai word in two or three pieces (ท่อกลม = ท่อเหล็กกลม), digits anywhere.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache

from .digits import arabic

THAI = "\u0e00-\u0e7f"
SIDES = {"ซ้าย": "l", "ขวา": "r"}
_ABOVE = "\u0e31\u0e34-\u0e3a\u0e47-\u0e4e"  # vowels and marks that hang on the letter before
_TONES = re.compile("[\u0e47-\u0e4e]")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_RUNS = re.compile(rf"[{THAI}]+|[^{THAI}]+")
_SIDE = re.compile("(ซ้าย|ขวา)")
_JUNK = re.compile(rf"[^0-9a-z.{THAI}]+")


def clean(text: str) -> str:
    """Lower case, one way to write × , inches and millimetres."""
    t = arabic(str(text or "")).lower().replace("\u0e4d\u0e32", "\u0e33").replace("\xa0", " ")
    t = re.sub(r"(?<=\d)\s*[*×]\s*(?=\d)", "x", t)
    t = re.sub(r"(?<=\d)\s*(?:\"|”|″|'')", " นิ้ว ", t)
    t = re.sub(r"มิลลิเมตร|มิล(?!ล)|มม\.?|(?<=\d)\s*mm\b\.?", "มม", t)
    return t


def _compact(text: str) -> str:
    return _JUNK.sub("", text).strip(".")


class _Text:
    """A field ready to be looked at."""

    __slots__ = ("raw", "compact", "numbers", "segments", "toneless")

    def __init__(self, text: str):
        self.raw = clean(text)
        self.compact = _compact(self.raw)
        self.numbers = _NUMBER.findall(self.raw)
        self.segments = [s for s in re.split(r"[^0-9a-z]+", self.raw) if s]
        self.toneless = _TONES.sub("", self.compact)


_text = lru_cache(maxsize=20000)(_Text)


def _trim(number: str) -> str:
    """099 -> 99, 2.50 -> 2.5"""
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return number.lstrip("0") or "0" if "." not in number else number


def _number_in(number: str, numbers: Sequence[str]) -> int:
    """2 = this number, 1 = a number that begins with it, 0 = none."""
    want = _trim(number)
    best = 0
    for n in numbers:
        if n == number or _trim(n) == want:
            return 2
        if n.startswith(number) or _trim(n).startswith(want):
            best = 1
    return best


def _inside(word: str, compact: str) -> bool:
    """A word that begins with a digit is not found in the middle of a number (4x8 is not in 14x80)."""
    at = compact.find(word)
    while at >= 0:
        if not (word[0].isdigit() and at and compact[at - 1].isdigit()):
            return True
        at = compact.find(word, at + 1)
    return False


def words(query: str) -> list[str]:
    """The query in words: at the spaces and brackets, Thai apart from the rest, the side (ซ้าย / ขวา) alone."""
    out: list[str] = []
    for chunk in re.split(r"[\s()\[\],;:|+\"]+", clean(query)):
        for run in _RUNS.findall(chunk):
            if re.match(f"[{THAI}]", run):
                out += [w for w in _SIDE.split(run) if w]
            else:
                run = run.strip("-_/.")
                if run:
                    out.append(run)
    return list(dict.fromkeys(out))


class Matcher:
    """matcher(fields) -> how good the row is (0 = not found). The first field is the code, the second the name."""

    def __init__(self, query: str, loose: bool = False):
        self.words = words(query)
        self.whole = _compact(clean(query))
        self.loose = loose

    def __bool__(self) -> bool:
        return bool(self.words)

    def __call__(self, fields: Iterable[str]) -> int:
        if not self.words:
            return 1
        texts = [_text(str(f)) for f in fields if f]
        if not texts:
            return 0
        score = 0
        for w in self.words:
            s = self._word(w, texts)
            if not s:
                return 0
            score += s
        score = score * 10 // len(self.words)
        code = texts[0].compact
        if self.whole and code == self.whole:
            score += 400
        elif self.whole and code.startswith(self.whole):
            score += 200
        elif self.whole and len(texts) > 1 and texts[1].compact.startswith(self.whole):
            score += 150
        elif any(self.whole in t.compact for t in texts[:2]):
            score += 60
        return score

    def _word(self, w: str, texts: list[_Text]) -> int:
        if _NUMBER.fullmatch(w):
            best = max(_number_in(w, t.numbers) for t in texts)
            if best:
                return 3 + 3 * best
            return int(self.loose and any(w in t.compact for t in texts))
        if w in SIDES:
            if any(w in t.compact for t in texts):
                return 9
            other = next(s for s in SIDES if s != w)  # the name does not say the side: the L / R of the code does
            return 6 if SIDES[w] in texts[0].segments and not any(other in t.compact for t in texts) else 0
        if re.fullmatch("[a-z]", w):  # one letter: a part of a code begins with it (T, L, R)
            return max((9 if s == w else 4 for t in texts for s in t.segments if s.startswith(w)), default=0)
        c = _compact(w)
        if not c:
            return 1
        if any(_inside(c, t.compact) for t in texts):
            return 9
        pieces = [p for p in re.split(r"[^0-9a-z.]+", w) if p] if not re.match(f"[{THAI}]", w) else []
        if len(pieces) > 1:  # t-022-84: each piece by itself
            return 6 if all(self._word(p, texts) for p in pieces) else 0
        if self.loose:
            bare = _TONES.sub("", c)
            if bare and any(bare in t.toneless for t in texts):
                return 4
            if 6 <= len(c) <= 40 and re.match(f"[{THAI}]", c) and any(_in_pieces(c, t.compact) for t in texts):
                return 2
            if c.isalnum() and any(c in t.compact for t in texts):
                return 1
        return 0


def _in_pieces(word: str, text: str, parts: int = 3) -> bool:
    """ท่อกลม in ท่อเหล็กกลมดำ: the pieces (3 letters or more) one after the other."""
    if parts <= 0:
        return False
    at = text.find(word)
    if at >= 0:
        return True
    for i in range(len(word) - 3, 2, -1):
        if re.match(f"[{_ABOVE}\u0e30\u0e32\u0e33]", word[i]) or word[i - 1] in "เแโใไ":
            continue  # not between a letter and its vowel
        at = text.find(word[:i])
        if at >= 0 and _in_pieces(word[i:], text[at + i:], parts - 1):
            return True
    return False


def find(query: str, rows: Iterable[Sequence[str]]) -> list[tuple[int, int]]:
    """[(row, score)] of the rows found, best first (the order of the rows among equals). An empty query: every row."""
    rows = list(rows)
    for loose in (False, True):
        m = Matcher(query, loose)
        if not m:
            return [(i, 1) for i in range(len(rows))]
        hits = [(i, s) for i, s in ((i, m(r)) for i, r in enumerate(rows)) if s]
        if hits:
            return sorted(hits, key=lambda x: -x[1])
    return []


def matcher_for(query: str, rows: Iterable[Sequence[str]]) -> Matcher:
    """The strict matcher, or the loose one when nothing in the rows is found strictly."""
    m = Matcher(query)
    if m and not any(m(r) for r in rows):
        return Matcher(query, loose=True)
    return m
