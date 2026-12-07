"""Finding the meaningful fields in OCR output from certificates of unknown layout."""

import re
from dataclasses import dataclass
from datetime import date

from .ocr import Line
from .textmatch import compact, strip_honorific

MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)

_SERIAL_LABEL = re.compile(
    r"(?:certificate|cert\.?|diploma|degree|serial|s\.?\s?r\.?|s\.?l\.?|document|credential)\s*"
    r"(?:[il1]?d|no|nos|number|num|#|serial\s*no)\b\s*[.:#\-–]*\s*(.*)$",
    re.I,
)
_ROLL_LABEL = re.compile(
    r"(?:roll|enrol+ment|regist(?:er|ration)|reg[dn]?\.?|prn|usn|hall\s*ticket|student)\s*\.?\s*"
    r"(?:no|number|num|id)?\b\s*[.:#\-–]*\s*([A-Z0-9][A-Z0-9/\-]{3,})",
    re.I,
)
_CODE = re.compile(r"[A-Z0-9][A-Z0-9/\-._]*[A-Z0-9]", re.I)

_NAME_ANCHOR = re.compile(
    r"(?:certif(?:y|ies)\s*that|awarded\s*to|presented\s*to|conferred\s*(?:up)?on|granted\s*to|"
    r"name\s*of\s*(?:the\s*)?(?:student|candidate|holder)|(?:student|candidate)(?:'s)?\s*name|^name)\s*[:\-–,]*\s*(.*)$",
    re.I,
)
_NAME_END = re.compile(
    r"\s*(?:\bhas\b|\bhaving\b|\bson\s+of\b|\bdaughter\s+of\b|\b[sdw]/o\b|\bwho\b|\bwith\b|\bbearing\b|\broll\b|"
    r"\breg|\bof\s+the\b|\bfor\b|\bis\b|\bwas\b|\bthe\b|\bon\b|[,;(]).*$",
    re.I,
)
_COMPLETED = re.compile(r"^has\b|\bsatisf\w*\s+completed|\bsuccessfully\s+completed|\bfulfilled\b", re.I)
_COURSE_ANCHOR = re.compile(
    r"(?:(?:successfully|satisf\w*)\s*completed(?:\s*the)?(?:\s*(?:course|program(?:me)?|degree))?(?:\s*(?:of|in))?|"
    r"degree\s*of|diploma\s*(?:in|of)|^(?:course|program(?:me)?|degree|branch)\s*[:\-–])\s*[:\-–]*\s*(.*)$",
    re.I,
)
_DEGREE = re.compile(
    r"\b(?:bachelor|master|doctor|diploma|b\.?\s?sc|m\.?\s?sc|b\.?\s?a\.?|m\.?\s?a\.?|b\.?\s?com|m\.?\s?com|b\.?\s?tech|"
    r"m\.?\s?tech|b\.?\s?e\.?|m\.?\s?e\.?|b\.?\s?c\.?\s?a|m\.?\s?c\.?\s?a|b\.?\s?b\.?\s?a|m\.?\s?b\.?\s?a|"
    r"ph\.?\s?d|ll\.?\s?b|ll\.?\s?m|b\.?\s?ed|m\.?\s?ed)(?![a-z])",
    re.I,
)
_COURSE_END = re.compile(
    r"\s*(?:\bfrom\b|\bat\b|\bduring\b|\bheld\b|\bwith\b|\bunder\b|\bin\s+the\s+year\b|\bexamination\b|\band\s+is\b|\bconducted\b).*$",
    re.I,
)
_GRADE = re.compile(
    r"\b(?:c\.?g\.?p\.?a|s\.?g\.?p\.?a|g\.?p\.?a|percentage|aggregate|(?:final|overall)?\s*grade)\b\.?\s*(?:of|is|obtained|secured)?\s*"
    r"[:\-–=]*\s*(\d{1,3}(?:\.\d{1,2})?\s*%?|[A-FOS][+\-]?(?![a-z]))",
    re.I,
)
_CLASS = re.compile(
    r"\b((?:first|second|third|pass)\s*(?:class|division)(?:\s*with\s*(?:distinction|honou?rs))?|with\s+distinction)\b", re.I
)
_INSTITUTION = re.compile(
    r"uni[vb]ersit|instit[ui]te|college|academy|polytechnic|vidyapee?th|vishwavidyalaya|\bboard\b|\bschool\b|\biit\b|\bnit\b",
    re.I,
)
_OFFICE = re.compile(
    r"president|registrar|principal|director|dean|chancellor|controller|affiliated|approved|recogni[sz]ed|\bhead\b|signature",
    re.I,
)


@dataclass
class Field:
    value: str
    lines: list[Line]
    anchored: bool = True  # found next to a label or set phrase, rather than guessed from its shape

    def as_dict(self) -> dict:
        return {
            "value": self.value,
            "regions": [{"page": ln.page, "box": list(ln.box)} for ln in self.lines],
            "ocr_confidence": round(min(ln.score for ln in self.lines), 3) if self.lines else None,
        }


def extract_fields(lines: list[Line]) -> dict[str, Field]:
    fields: dict[str, Field] = {}
    for name, finder in (
        ("serial", _serial),
        ("roll_number", _roll),
        ("holder_name", _holder),
        ("course", _course),
        ("grade", _grade),
        ("issue_date", _issue_date),
        ("institution", _institution),
    ):
        found = finder(lines)
        if found and found.value:
            fields[name] = found
    return fields


def _serial(lines: list[Line]) -> Field | None:
    for i, line in enumerate(lines):
        label = _SERIAL_LABEL.search(line.text)
        if not label:
            continue
        rest = label.group(1).strip()
        code = _join_code(rest)
        if code:
            return Field(code, [line])
        if not rest:
            for follower in _neighbours(lines, i):
                code = _join_code(follower.text)
                if code:
                    return Field(code, [line, follower])
    return None


def _join_code(text: str) -> str | None:
    # OCR splits codes at hyphens ("CI2025 - 4849"), so rejoin before matching.
    text = re.sub(r"\s*([-/])\s*", r"\1", text)
    code = _CODE.match(text)
    if code and len(code.group()) >= 4 and sum(c.isdigit() for c in code.group()) >= 2:
        return code.group().rstrip(".").upper()
    return None


def _neighbours(lines: list[Line], i: int) -> list[Line]:
    """The value for a bare label: to its right on the same row, otherwise directly underneath."""
    me = lines[i]
    mid = (me.box[1] + me.box[3]) / 2
    same_page = [ln for ln in lines if ln.page == me.page and ln is not me]
    right = [ln for ln in same_page if ln.box[0] >= me.box[2] - 0.01 and ln.box[1] <= mid <= ln.box[3]]
    below = [
        ln
        for ln in same_page
        if 0 <= ln.box[1] - me.box[3] + 0.01 < 3 * me.height and ln.box[0] < me.box[2] and ln.box[2] > me.box[0]
    ]
    return sorted(right, key=lambda ln: ln.box[0])[:1] + sorted(below, key=lambda ln: ln.box[1])[:1]


def _roll(lines: list[Line]) -> Field | None:
    for line in lines:
        if found := _ROLL_LABEL.search(line.text):
            value = found.group(1).upper()
            if any(c.isdigit() for c in value) and not _SERIAL_LABEL.search(line.text):
                return Field(value, [line])
    return None


def _looks_like_name(text: str) -> bool:
    letters = sum(c.isalpha() for c in text)
    return letters >= 3 and letters >= 0.8 * len(text.replace(" ", "")) and len(text) <= 60


def _holder(lines: list[Line]) -> Field | None:
    for i, line in enumerate(lines):
        anchor = _NAME_ANCHOR.search(line.text)
        if not anchor:
            continue
        rest = strip_honorific(_NAME_END.sub("", anchor.group(1)))
        if _looks_like_name(rest):
            return Field(rest, [line])
        for follower in lines[i + 1 : i + 3]:
            candidate = strip_honorific(_NAME_END.sub("", follower.text))
            if _looks_like_name(candidate) and not _INSTITUTION.search(candidate):
                return Field(candidate, [follower])
    for i, line in enumerate(lines[1:], start=1):
        if _COMPLETED.search(line.text):
            candidate = strip_honorific(lines[i - 1].text)
            if _looks_like_name(candidate) and not _DEGREE.search(candidate):
                return Field(candidate, [lines[i - 1]])
    return None


def _clean_course(text: str) -> str:
    text = _COURSE_END.sub("", text)
    text = re.sub(r"[\s,(\-–]*\b(?:19|20)\d{2}\b.*$", "", text)
    # "B.Com.2025" comes out of OCR with no space, where \b does not apply after a full stop.
    text = re.sub(r"(?<=\D)(?:19|20)\d{2}\s*$", "", text)
    return text.strip(" ,;:-–")


def _course(lines: list[Line]) -> Field | None:
    for i, line in enumerate(lines):
        anchor = _COURSE_ANCHOR.search(line.text)
        if not anchor:
            continue
        rest = _clean_course(anchor.group(1))
        if len(compact(rest)) >= 2 and "requirement" not in rest.lower():
            return Field(rest, [line])
        if i + 1 < len(lines) and "requirement" not in rest.lower():
            rest = _clean_course(lines[i + 1].text)
            if len(compact(rest)) >= 2:
                return Field(rest, [lines[i + 1]])
    for line in lines:
        if _DEGREE.match(line.text):
            return Field(_clean_course(line.text), [line], anchored=False)
    return None


def _grade(lines: list[Line]) -> Field | None:
    for pattern in (_GRADE, _CLASS):
        for line in lines:
            if found := pattern.search(line.text):
                return Field(" ".join(found.group(1).split()), [line])
    return None


def parse_date(text: str) -> date | None:
    """Day-first for numeric dates, as used on Indian certificates."""
    attempts = (
        (rf"{_MONTH}\.?\s*(\d{{1,2}})(?:st|nd|rd|th)?\s*[,.]?\s*((?:19|20)\d{{2}})", "mdy"),
        (rf"(\d{{1,2}})\s*(?:st|nd|rd|th)?\s*(?:day\s*of\s*)?[-\s,.]*{_MONTH}[-\s,.]*((?:19|20)\d{{2}})", "dmy"),
        (r"\b((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})\b", "iso"),
        (r"\b(\d{1,2})[./-](\d{1,2})[./-]((?:19|20)\d{2})\b", "num"),
    )
    for pattern, order in attempts:
        found = re.search(pattern, text, re.I)
        if not found:
            continue
        a, b, c = found.groups()
        try:
            if order == "mdy":
                return date(int(c), MONTHS[a[:3].lower()], int(b))
            if order == "dmy":
                return date(int(c), MONTHS[b[:3].lower()], int(a))
            if order == "iso":
                return date(int(a), int(b), int(c))
            return date(int(c), int(b), int(a))
        except ValueError:
            continue
    return None


def _issue_date(lines: list[Line]) -> Field | None:
    serial = _serial(lines)
    dated = [(line, parse_date(line.text)) for line in lines if not re.search(r"birth|d\.?o\.?b", line.text, re.I)]
    skip = serial.lines if serial else []  # "BA-2023-11-28-456" is a number, not a date
    dated = [(line, value) for line, value in dated if value and line not in skip]
    if not dated:
        return None
    # A date of birth or exam date can also appear; the award date is the latest one printed.
    line, value = max(dated, key=lambda pair: pair[1])
    return Field(value.isoformat(), [line])


def printed_years(lines: list[Line], serial: str | None) -> set[int]:
    years: set[int] = set()
    for line in lines:
        text = line.text
        if serial and compact(serial) in compact(text):
            continue  # a year inside the certificate number says nothing about the award
        if re.search(r"birth|d\.?o\.?b|established|estd", text, re.I):
            continue
        years.update(int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", text))
    return years


def _institution(lines: list[Line]) -> Field | None:
    best: tuple[float, Line, str] | None = None
    for line in lines:
        labelled = re.match(r"\s*(?:institution|university|college|institute)\s*[:\-–]\s*(.+)$", line.text, re.I)
        text = labelled.group(1) if labelled else line.text
        if not labelled and (not _INSTITUTION.search(text) or _OFFICE.search(text)):
            continue
        text = re.sub(r"^\s*from\s+", "", text, flags=re.I)
        # The issuing body is normally set larger than any mention of it in running text.
        weight = line.height * (2 if labelled else 1)
        if best is None or weight > best[0]:
            best = (weight, line, text.strip())
    return Field(best[2], [best[1]]) if best else None
