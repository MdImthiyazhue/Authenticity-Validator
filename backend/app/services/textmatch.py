"""Comparing what is printed with what is on record.

OCR drops spaces and confuses lookalike glyphs, so comparison ignores both. It is strict about
everything else: "ARUN KUMAR" against "AMAN KUMAR" must never pass as a near-enough match.
"""

import re
import unicodedata
from enum import StrEnum

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein


class Match(StrEnum):
    MATCH = "match"
    NEAR = "near"  # within a character or two: could be OCR or could be an edit, so a person decides
    MISMATCH = "mismatch"
    ABSENT = "absent"  # not printed, or not readable


_SERIAL_FOLD = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})
_NAME_FOLD = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z"})
_HONORIFICS = re.compile(r"^\s*(?:(?:mr|mrs|ms|miss|dr|prof|shri|sri|smt|kum|kumari|selvi|thiru)\b\.?\s*/?\s*)+", re.I)

_DEGREES = [
    ("B.Sc", "Bachelor of Science"),
    ("M.Sc", "Master of Science"),
    ("B.A", "Bachelor of Arts"),
    ("M.A", "Master of Arts"),
    ("B.Com", "Bachelor of Commerce"),
    ("M.Com", "Master of Commerce"),
    ("B.Tech", "Bachelor of Technology"),
    ("M.Tech", "Master of Technology"),
    ("B.E", "Bachelor of Engineering"),
    ("M.E", "Master of Engineering"),
    ("B.C.A", "Bachelor of Computer Applications"),
    ("M.C.A", "Master of Computer Applications"),
    ("B.B.A", "Bachelor of Business Administration"),
    ("M.B.A", "Master of Business Administration"),
    ("B.Ed", "Bachelor of Education"),
    ("M.Ed", "Master of Education"),
    ("LL.B", "Bachelor of Laws"),
    ("LL.M", "Master of Laws"),
    ("Ph.D", "Doctor of Philosophy"),
]


def compact(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in value.upper() if ch.isalnum())


def fold_serial(value: str) -> str:
    return compact(value).translate(_SERIAL_FOLD)


def fold_name(value: str) -> str:
    return compact(strip_honorific(value)).translate(_NAME_FOLD)


def strip_honorific(value: str) -> str:
    return _HONORIFICS.sub("", value or "").strip()


def course_key(value: str) -> str:
    """One spelling per degree, so "B.Sc. Physics" equals "Bachelor of Science in Physics"."""
    text = " ".join((value or "").split())
    for short, long in _DEGREES:
        pattern = r"^\s*" + r"\.?\s*".join(map(re.escape, short.split("."))) + r"(?![a-z])\.?"
        text = re.sub(pattern, long + " ", text, flags=re.I)
    text = re.sub(r"(?<=[a-z])\s*(?:\bin\b|\bof\b|&|\band\b|[-–,()])\s*", " ", text, flags=re.I)
    return compact(text).replace("PROGRAMME", "").replace("HONS", "HONOURS").replace("HONOURSOURS", "HONOURS")


def grade_key(value: str) -> str:
    text = (value or "").strip().upper()
    number = re.search(r"\d+(?:\.\d+)?", text)
    if number:
        return f"{float(number.group()):g}"
    text = re.sub(r"\b(GRADE|WITH|IN|THE)\b", " ", text)
    text = text.replace("DIVISION", "CLASS").replace("+", "PLUS")
    return compact(text)


def _close(a: str, b: str) -> bool:
    size = max(len(a), len(b))
    allowed = 0 if size < 5 else 1 if size < 16 else 2
    return Levenshtein.distance(a, b, score_cutoff=allowed) <= allowed


def compare(expected: str, printed: str, key=compact) -> Match:
    """Compare a record value with a value that was confidently located on the page."""
    a, b = key(expected), key(printed)
    if not b:
        return Match.ABSENT
    if a == b:
        return Match.MATCH
    return Match.NEAR if _close(a, b) else Match.MISMATCH


def locate(expected: str, text: str, key=compact) -> Match:
    """Look for a record value inside running text, refusing matches that start or end mid-word."""
    target = key(expected)
    if not target or not text:
        return Match.ABSENT
    words = text.split()
    best = Match.ABSENT
    for start in range(len(words)):
        for end in range(start + 1, min(len(words), start + 14) + 1):
            candidate = key(" ".join(words[start:end]))
            if candidate == target:
                return Match.MATCH
            if len(candidate) > len(target) + 4:
                break
            if _close(candidate, target):
                best = Match.NEAR
    return best


def similarity(a: str, b: str) -> float:
    return fuzz.ratio(compact(a), compact(b))
