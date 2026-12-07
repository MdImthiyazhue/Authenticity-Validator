"""Reading registrar spreadsheets, and validating records from any source."""

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Certificate, Institution
from .extract import parse_date
from .textmatch import compact, fold_serial

MAX_ROWS = 20_000
COLUMNS = ["serial", "holder_name", "roll_number", "course", "grade", "award_year", "issue_date"]
LIMITS = {"serial": 80, "holder_name": 160, "roll_number": 60, "course": 200, "grade": 60}
HEADINGS = {
    "serial": ["certificateid", "certificateno", "certificatenumber", "certno", "certid", "serial", "serialno", "serialnumber"],
    "holder_name": [
        "name",
        "studentname",
        "holdername",
        "holder",
        "candidatename",
        "nameofstudent",
        "nameofthestudent",
        "fullname",
    ],
    "roll_number": [
        "rollno",
        "rollnumber",
        "roll",
        "enrolmentno",
        "enrollmentno",
        "registrationno",
        "regno",
        "registerno",
        "prn",
        "usn",
    ],
    "course": ["course", "programme", "program", "degree", "qualification", "coursename", "branch"],
    "grade": ["grade", "class", "cgpa", "percentage", "division", "result", "marks"],
    "award_year": ["year", "awardyear", "yearofpassing", "passingyear", "yearofaward", "passoutyear"],
    "issue_date": ["date", "issuedate", "dateofissue", "awarddate", "dateofaward"],
}


class TableError(ValueError):
    """The file as a whole can't be used. The message is safe to show."""


@dataclass
class Parsed:
    rows: list[dict] = field(default_factory=list)  # valid and new
    errors: list[dict] = field(default_factory=list)  # {row, serial, problems}
    unchanged: int = 0  # already on record with identical details
    total: int = 0


def read_table(data: bytes) -> list[dict]:
    """Returns raw rows keyed by our field names, each with its spreadsheet row number under 'row'."""
    grid = _xlsx(data) if data[:4] == b"PK\x03\x04" else _csv(data)
    if not grid:
        raise TableError("The file is empty.")
    mapping: dict[int, str] = {}
    for i, heading in enumerate(grid[0]):
        key = compact(str(heading or "")).lower()
        for name, options in HEADINGS.items():
            if key in options or key == compact(name).lower():
                if name not in mapping.values():
                    mapping[i] = name
                break
    missing = [n for n in ("serial", "holder_name", "course") if n not in mapping.values()]
    if missing:
        labels = {"serial": "certificate number", "holder_name": "name", "course": "course"}
        raise TableError(
            f"Couldn't find a column for {', '.join(labels[m] for m in missing)}. "
            "The first row must contain column headings. Download the template to see the expected layout."
        )
    if "award_year" not in mapping.values() and "issue_date" not in mapping.values():
        raise TableError("Add a column for the award year or the date of issue.")
    rows = []
    for number, cells in enumerate(grid[1:], start=2):
        if any(str(c or "").strip() for c in cells):
            rows.append({"row": number} | {name: cells[i] if i < len(cells) else "" for i, name in mapping.items()})
    if len(rows) > MAX_ROWS:
        raise TableError(f"Import at most {MAX_ROWS:,} rows at a time.")
    if not rows:
        raise TableError("There are column headings but no rows beneath them.")
    return rows


def _xlsx(data: bytes) -> list[list]:
    try:
        sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        return [list(row) for row in sheet.iter_rows(values_only=True, max_row=MAX_ROWS + 2, max_col=60)]
    except Exception as exc:
        raise TableError("This Excel file can't be opened. Save it again as .xlsx or .csv.") from exc


def _csv(data: bytes) -> list[list]:
    if b"\0" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise TableError("Upload a .csv or .xlsx file.")
    for encoding in ("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TableError("The text encoding isn't recognised. Save the file as CSV UTF-8.")
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    try:
        return list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        raise TableError("This CSV file is malformed.") from exc


def _text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Excel stores 20210045 as 20210045.0
    return " ".join(str(value if value is not None else "").split())


def clean_row(raw: dict) -> tuple[dict, list[str]]:
    """Normalise one record. Returns (values, problems)."""
    problems = []
    values: dict = {name: _text(raw.get(name)) for name in LIMITS}
    for name, label in (("serial", "Certificate number"), ("holder_name", "Name"), ("course", "Course")):
        if len(compact(values[name])) < (3 if name == "serial" else 2):
            problems.append(f"{label} is missing or too short")
    for name, limit in LIMITS.items():
        if len(values[name]) > limit:
            problems.append(f"{name.replace('_', ' ').capitalize()} is longer than {limit} characters")

    issued = raw.get("issue_date")
    if isinstance(issued, datetime):
        issued = issued.date()
    elif not isinstance(issued, date):
        text = _text(issued)
        issued = parse_date(text) if text else None
        if text and issued is None:
            problems.append(f"Date '{text}' isn't recognised; use DD/MM/YYYY")
    values["issue_date"] = issued

    year = _text(raw.get("award_year"))
    if year:
        if re.fullmatch(r"(19|20)\d{2}", year):
            values["award_year"] = int(year)
        else:
            problems.append(f"Year '{year}' isn't a four-digit year")
    elif issued:
        values["award_year"] = issued.year
    elif not problems:
        problems.append("Year or date is required")
    if issued and issued > date.today():
        problems.append("Date is in the future")
    elif values.get("award_year", 0) > date.today().year:
        problems.append("Year is in the future")
    return values, problems


def validate(db: Session, institution: Institution, raw_rows: list[dict]) -> Parsed:
    parsed = Parsed(total=len(raw_rows))
    cleaned = []
    for raw in raw_rows:
        values, problems = clean_row(raw)
        cleaned.append((raw.get("row", len(cleaned) + 1), values, problems))

    folds = list({fold_serial(v["serial"]) for _, v, _ in cleaned})
    existing: dict[str, Certificate] = {}
    for i in range(0, len(folds), 500):
        query = select(Certificate).where(
            Certificate.institution_id == institution.id, Certificate.serial_fold.in_(folds[i : i + 500])
        )
        existing |= {c.serial_fold: c for c in db.scalars(query)}

    seen: dict[str, int] = {}
    for number, values, problems in cleaned:
        fold = fold_serial(values["serial"])
        if fold and fold in seen:
            problems.append(f"Same certificate number as row {seen[fold]}")
        elif fold:
            seen[fold] = number
        current = existing.get(fold)
        if current and not problems:
            if all(getattr(current, name) == values[name] for name in COLUMNS):
                parsed.unchanged += 1
                continue
            # A silent overwrite would let a spreadsheet slip rewrite history.
            if current.serial_key == compact(values["serial"]):
                problems.append("Already on record with different details; correct that record instead")
            else:
                problems.append(f"Too easily confused with existing number {current.serial}")
        if problems:
            parsed.errors.append({"row": number, "serial": values["serial"], "problems": problems})
        else:
            parsed.rows.append(values)
    return parsed
