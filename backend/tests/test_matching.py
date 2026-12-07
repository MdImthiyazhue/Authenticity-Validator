import pytest

from app.services.extract import extract_fields, parse_date, printed_years
from app.services.ocr import Line
from app.services.textmatch import Match, compare, course_key, fold_name, fold_serial, grade_key, locate


def page(*texts):
    return [Line(t, 0.99, 0, (0.1, 0.05 * i, 0.9, 0.05 * i + 0.03)) for i, t in enumerate(texts)]


def values(*texts):
    return {k: f.value for k, f in extract_fields(page(*texts)).items()}


@pytest.mark.parametrize(
    "record, printed, expected",
    [
        ("Aman Verma", "AMANVERMA", Match.MATCH),
        ("Priya Singh", "Ms. PRIYA SINGH", Match.MATCH),
        ("Rajesh Verma", "RAJESH VARMA", Match.NEAR),
        ("Aman Kumar", "ARUN KUMAR", Match.MISMATCH),
        ("Priya Singh", "RAJESH KUMAR", Match.MISMATCH),
        ("Anil Kumar", "SUNIL KUMAR", Match.MISMATCH),
    ],
)
def test_names(record, printed, expected):
    assert compare(record, printed, fold_name) is expected


@pytest.mark.parametrize(
    "record, printed, expected",
    [
        ("B.Sc. Physics", "Bachelor of Science in Physics", Match.MATCH),
        ("B.Com.", "B.Com", Match.MATCH),
        ("B.A. History", "B.Sc. History", Match.MISMATCH),
        ("B.A. History", "M.A. History", Match.MISMATCH),
        ("B.Tech Computer Science", "B.Tech. (Computer Science)", Match.MATCH),
    ],
)
def test_courses(record, printed, expected):
    assert compare(record, printed, course_key) is expected


def test_serial_lookalikes_are_tolerated_but_digits_are_not():
    assert fold_serial("C12O25-4849") == fold_serial("CI2025-4849")
    assert fold_serial("CI2025-4848") != fold_serial("CI2025-4849")


def test_grades():
    assert grade_key("8.50") == grade_key("CGPA 8.5") != grade_key("9.5")
    assert grade_key("First Class") == grade_key("first division") != grade_key("First Class with Distinction")
    assert grade_key("A") != grade_key("A+")


def test_locate_refuses_partial_words():
    assert locate("Anil Kumar", "certify that Sanil Kumar has", fold_name) is not Match.MATCH
    assert locate("Anil Kumar", "certify that Anil Kumar has", fold_name) is Match.MATCH


def test_dates():
    assert str(parse_date("August 18, 2025")) == "2025-08-18"
    assert str(parse_date("Given on this 5th day of March 2021")) == "2021-03-05"
    assert str(parse_date("Date: 04/11/2022")) == "2022-11-04"
    assert parse_date("31/02/2022") is None
    assert parse_date("no date") is None


def test_sentence_style_certificate():
    found = values(
        "Northfield University",
        "Certificate No: NU/2023/00871          ",
        "This is to certify that Mr. Anil Kumar son of Shri Ram Kumar",
        "has successfully completed the degree of Bachelor of Technology in the year 2023",
        "CGPA: 8.42",
        "Roll No: 19CS1042",
    )
    assert found["serial"] == "NU/2023/00871"
    assert found["holder_name"] == "Anil Kumar"
    assert found["course"] == "Bachelor of Technology"
    assert found["grade"] == "8.42"
    assert found["roll_number"] == "19CS1042"
    assert found["institution"] == "Northfield University"


def test_labelled_certificate():
    found = values(
        "Institution: Alpha College",
        "Name: Meera Iyer",
        "Course: M.A. Economics",
        "Date of birth: 01/01/1999",
        "Date: 10/06/2024",
    )
    assert found["holder_name"] == "Meera Iyer"
    assert found["course"] == "M.A. Economics"
    assert found["issue_date"] == "2024-06-10"


def test_year_inside_serial_is_not_an_award_year():
    assert printed_years(page("Certificate ID: CI2025-4849", "B.Sc. 2023"), "CI2025-4849") == {2023}
