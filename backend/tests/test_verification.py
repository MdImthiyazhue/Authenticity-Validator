"""End-to-end verdicts on real files, including the ones the original prototype got wrong."""

import io

import pytest
from conftest import SAMPLES, make_institution
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import text

from app.demo import RECORDS
from app.models import BlockEntry, Certificate, Specimen
from app.services import issuance, registry, storage
from app.services.documents import DocumentError, encode_jpeg, load_document
from app.services.textmatch import compact
from app.services.verify import verify


def sample(name):
    return (SAMPLES / name).read_bytes()


def status(outcome, check_id):
    return next((c.status for c in outcome.checks if c.id == check_id), None)


@pytest.mark.parametrize("path", sorted(p.name for p in (SAMPLES / "genuine").iterdir()))
def test_genuine_samples_pass(db, crescent, path):
    outcome = verify(db, sample(f"genuine/{path}"))
    assert outcome.verdict == "authentic", (outcome.title, outcome.checks)


@pytest.mark.parametrize("path", sorted(p.name for p in (SAMPLES / "forged").iterdir() if "FAKE" in p.name))
def test_forged_samples_with_stolen_numbers_are_caught(db, crescent, path):
    outcome = verify(db, sample(f"forged/{path}"))
    assert outcome.verdict == "mismatch"
    assert status(outcome, "holder_name") == "fail"
    assert "name" in outcome.summary


def test_verifying_a_forgery_never_teaches_the_system_to_trust_it(db, crescent):
    before = db.query(Certificate).count()
    for _ in range(3):
        assert verify(db, sample("forged/RAJESH KUMAR(FAKE).pdf")).verdict == "mismatch"
    assert db.query(Certificate).count() == before


@pytest.mark.parametrize("path", ["testcert1.pdf", "validcert2.pdf", "Validcert1.pdf", "ananya-sharma.jpeg"])
def test_unknown_institutions_are_never_called_genuine(db, crescent, path):
    assert verify(db, sample(f"unregistered/{path}")).verdict == "unverifiable"


def test_listed_diploma_mill(db, crescent):
    assert verify(db, sample("forged/fake_certificate.pdf")).verdict == "unverifiable"
    name = "Unknown University"
    db.add(BlockEntry(kind="issuer", key=compact(name), label=name, reason="Not recognised", added_by="x"))
    db.commit()
    outcome = verify(db, sample("forged/fake_certificate.pdf"))
    assert (outcome.verdict, outcome.title) == ("mismatch", "Unrecognised issuer")


def test_revoked(db, crescent):
    cert = db.query(Certificate).filter_by(serial="CI2025-5692").one()
    registry.revoke(db, cert, "Degree rescinded", "registrar")
    db.commit()
    assert verify(db, sample("genuine/AMAN KUMAR CERTIFICATE.pdf")).verdict == "revoked"
    registry.reinstate(db, cert, "Appeal upheld", "registrar")
    db.commit()
    assert verify(db, sample("genuine/AMAN KUMAR CERTIFICATE.pdf")).verdict == "authentic"


def test_number_the_institution_never_issued(db):
    institution = make_institution(db, complete_from_year=2020)
    assert verify(db, sample("genuine/AMAN KUMAR CERTIFICATE.pdf")).verdict == "not_on_record"
    institution.complete_from_year = 2026
    db.commit()
    assert verify(db, sample("genuine/AMAN KUMAR CERTIFICATE.pdf")).verdict == "needs_review"


def test_same_number_at_another_institution_does_not_count(db):
    other = make_institution(db, "Other College", "OTHER")
    row = {"serial": "CI2025-5692", "holder_name": "Aman Kumar", "course": "B.A. English", "award_year": 2025}
    registry.add_records(db, other, [row], "x")
    db.commit()
    outcome = verify(db, sample("genuine/AMAN KUMAR CERTIFICATE.pdf"))
    assert outcome.verdict == "mismatch"
    assert status(outcome, "issuer") == "fail"


def test_suspended_institution(db, crescent):
    crescent.status = "suspended"
    db.commit()
    assert verify(db, sample("genuine/AMAN KUMAR CERTIFICATE.pdf")).verdict == "unverifiable"


def test_one_letter_difference_goes_to_a_person(db, crescent):
    cert = db.query(Certificate).filter_by(serial="CI2025-3478").one()
    registry.amend(db, cert, {"holder_name": "Rajesh Varma"}, "test", "x")
    db.commit()
    assert verify(db, sample("genuine/RAJESH VARMA CERTIFICATE.pdf")).verdict == "needs_review"


def test_record_edited_directly_in_the_database(db, crescent):
    """An insider with database access renames a record to match a forged certificate."""
    db.execute(text("UPDATE certificates SET holder_name='Rajesh Kumar', holder_key='RAJESHKUMAR' WHERE serial='CI2025-4849'"))
    db.commit()
    db.expire_all()
    outcome = verify(db, sample("forged/RAJESH KUMAR(FAKE).pdf"))
    assert outcome.verdict == "needs_review"
    assert status(outcome, "integrity") == "fail"


def test_replaced_signature(db, crescent):
    page = load_document(sample("genuine/AMAN KUMAR CERTIFICATE.pdf")).pages[0].image
    marks = [{"label": "Signature", "x": 0.67, "y": 0.65, "w": 0.32, "h": 0.06}]
    db.add(Specimen(institution_id=crescent.id, name="2025", marks=marks, file_key=storage.save(encode_jpeg(page, 92))))
    db.commit()
    genuine = verify(db, sample("genuine/PRIYA SINGH CERTIFICATE.pdf"))
    assert genuine.verdict == "authentic" and status(genuine, "mark_0") == "pass"

    doctored = load_document(sample("genuine/PRIYA SINGH CERTIFICATE.pdf")).pages[0].image.copy()
    w, h = doctored.size
    ImageDraw.Draw(doctored).rectangle((0.645 * w, 0.65 * h, w, 0.708 * h), fill=(245, 240, 225))
    outcome = verify(db, encode_jpeg(doctored, 95))
    assert outcome.verdict == "needs_review" and status(outcome, "mark_0") == "warn"


# --- certificates issued by the platform ---------------------------------------------------------------


@pytest.fixture
def issued(db, crescent):
    from datetime import date

    row = {
        "serial": "CI2024-00071", "holder_name": "Kavya Iyer", "course": "B.Tech Civil Engineering", "award_year": 2024,
        "grade": "8.42", "roll_number": "20CE1033", "issue_date": date(2024, 6, 12),
    }  # fmt: skip
    [cert] = registry.add_records(db, crescent, [row], "x")
    db.commit()
    return cert


def render(pdf: bytes) -> Image.Image:
    return load_document(pdf).pages[0].image


def retype(image: Image.Image, box, words, size) -> bytes:
    w, h = image.size
    pen = ImageDraw.Draw(image)
    area = (box[0] * w, box[1] * h, box[2] * w, box[3] * h)
    pen.rectangle(area, fill="white")
    pen.text((area[0] + 4, area[1]), words, fill=(22, 36, 61), font=ImageFont.load_default(size))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_issued_certificate_round_trip(db, crescent, issued):
    pdf = issuance.certificate_pdf(crescent, issued)
    outcome = verify(db, pdf)
    assert outcome.verdict == "authentic", outcome.checks
    for check in ("qr", "serial", "holder_name", "course", "grade", "roll_number", "date"):
        assert status(outcome, check) == "pass", check
    # and after being printed, photographed and forwarded
    assert verify(db, encode_jpeg(render(pdf).rotate(1.2, fillcolor="white"), 60)).verdict == "authentic"


@pytest.mark.parametrize("box, words, size, field", [
    ((0.25, 0.36, 0.75, 0.43), "Rohan Mehta", 60, "holder_name"),
])  # fmt: skip
def test_valid_qr_on_an_altered_certificate(db, crescent, issued, box, words, size, field):
    image = render(issuance.certificate_pdf(crescent, issued))
    outcome = verify(db, retype(image, box, words, size))
    assert outcome.verdict == "mismatch", [(c.id, c.status, c.found) for c in outcome.checks]
    assert status(outcome, "qr") == "pass"
    assert status(outcome, field) == "fail"


def test_altered_grade(db, crescent, issued):
    image = render(issuance.certificate_pdf(crescent, issued))
    lines = verify(db, issuance.certificate_pdf(crescent, issued)).fields["grade"]["regions"][0]["box"]
    outcome = verify(db, retype(image, lines, "Grade: 9.82", 26))
    assert outcome.verdict == "mismatch" and status(outcome, "grade") == "fail"


def test_qr_signed_by_someone_else(db, crescent, issued):
    from app import crypto

    _, impostor_key = crypto.new_keypair()
    crescent_key, crescent.private_key_enc = crescent.private_key_enc, impostor_key
    pdf = issuance.certificate_pdf(crescent, issued)
    crescent.private_key_enc = crescent_key
    outcome = verify(db, pdf)
    assert (outcome.verdict, outcome.title) == ("mismatch", "The QR code is forged")


def test_qr_moved_onto_another_persons_certificate(db, crescent, issued):
    other = db.query(Certificate).filter_by(serial="CI2025-4849").one()
    base = render(issuance.certificate_pdf(crescent, other)).copy()
    donor = render(issuance.certificate_pdf(crescent, issued))
    w, h = base.size
    box = (int(0.76 * w), int(0.66 * h), int(0.94 * w), int(0.9 * h))
    base.paste(donor.crop(box), box[:2])
    outcome = verify(db, encode_jpeg(base, 95))
    assert outcome.verdict == "mismatch" and status(outcome, "serial") == "fail"


# --- hostile and broken files ----------------------------------------------------------------------------


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.7 nonsense", b"\x89PNG\r\n\x1a\nbroken", b"<svg onload=alert(1)>"])
def test_unreadable_files_are_refused_cleanly(data):
    with pytest.raises(DocumentError):
        load_document(data)


def test_blank_page(db, crescent):
    out = io.BytesIO()
    Image.new("RGB", (900, 700), "white").save(out, "PNG")
    assert verify(db, out.getvalue()).verdict == "unverifiable"


def test_hidden_text_layer_is_ignored(db, crescent):
    """A PDF whose invisible text says one thing while the visible page says another."""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    out = io.BytesIO()
    page = render(sample("forged/RAJESH KUMAR(FAKE).pdf"))
    canvas = Canvas(out, pagesize=(595, 842))
    canvas.drawImage(ImageReader(page), 0, 0, 595, 842)
    hidden = canvas.beginText(50, 600)
    hidden.setTextRenderMode(3)
    hidden.textLine("This certifies that PRIYA SINGH has successfully completed")
    canvas.drawText(hidden)
    canvas.save()
    assert verify(db, out.getvalue()).verdict == "mismatch"


def test_demo_records_cover_every_genuine_sample():
    assert len(RECORDS) == len(list((SAMPLES / "genuine").iterdir()))


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_scans_fed_in_the_wrong_way_round(db, crescent, angle):
    page = render(sample("genuine/PRIYA SINGH CERTIFICATE.pdf"))
    outcome = verify(db, encode_jpeg(page.rotate(angle, expand=True), 85))
    assert outcome.verdict == "authentic"
    assert outcome.pages[0].size == page.size  # shown upright, with regions in the same orientation
