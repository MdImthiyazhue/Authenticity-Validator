"""Printable certificates and verification reports."""

import io
from datetime import UTC
from xml.sax.saxutils import escape

import segno
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..config import get_settings
from ..models import Certificate, Institution, Verification
from .registry import make_token

INK = HexColor("#16243d")
SOFT = HexColor("#5b6678")


def qr_url(institution: Institution, cert: Certificate) -> str:
    # After the '#', so the holder's details never reach server logs.
    return f"{get_settings().base_url}/scan#{make_token(institution, cert)}"


def qr_png(institution: Institution, cert: Certificate, scale: int = 10) -> bytes:
    out = io.BytesIO()
    segno.make(qr_url(institution, cert), error="m", micro=False).save(out, kind="png", scale=scale, border=4)
    return out.getvalue()


def _centred(canvas: Canvas, y: float, text: str, font: str, size: float, colour=INK) -> None:
    width = landscape(A4)[0]
    while stringWidth(text, font, size) > width - 60 * mm and size > 9:
        size -= 1
    canvas.setFont(font, size)
    canvas.setFillColor(colour)
    canvas.drawCentredString(width / 2, y, text)


def certificate_pdf(institution: Institution, cert: Certificate) -> bytes:
    width, height = landscape(A4)
    out = io.BytesIO()
    canvas = Canvas(out, pagesize=(width, height))
    canvas.setTitle(f"{cert.serial} - {institution.name}")
    canvas.setAuthor(institution.name)

    canvas.setStrokeColor(INK)
    for inset, line in ((10 * mm, 2.2), (12.5 * mm, 0.6)):
        canvas.setLineWidth(line)
        canvas.rect(inset, inset, width - 2 * inset, height - 2 * inset)

    _centred(canvas, height - 40 * mm, institution.name, "Times-Bold", 32)
    if institution.location:
        _centred(canvas, height - 48 * mm, institution.location, "Times-Roman", 12, SOFT)
    _centred(canvas, height - 70 * mm, "This is to certify that", "Times-Italic", 15, SOFT)
    _centred(canvas, height - 85 * mm, cert.holder_name, "Times-Bold", 29)
    _centred(canvas, height - 99 * mm, "has successfully completed", "Times-Italic", 15, SOFT)
    _centred(canvas, height - 113 * mm, cert.course, "Times-Bold", 23)

    details = [("Certificate No", cert.serial)]
    if cert.roll_number:
        details.append(("Roll No", cert.roll_number))
    if cert.grade:
        details.append(("Grade", cert.grade))
    details.append(("Date", f"{cert.issue_date:%d %B %Y}") if cert.issue_date else ("Year", str(cert.award_year)))
    canvas.setFont("Times-Roman", 12)
    canvas.setFillColor(INK)
    for i, (label, value) in enumerate(details):
        canvas.drawString(27 * mm, (62 - 7.5 * i) * mm, f"{label}: {value}")

    canvas.setLineWidth(0.6)
    canvas.line(width / 2 - 8 * mm, 36 * mm, width / 2 + 52 * mm, 36 * mm)
    canvas.setFont("Times-Roman", 11)
    canvas.setFillColor(SOFT)
    canvas.drawCentredString(width / 2 + 22 * mm, 31 * mm, "Registrar")

    size = 40 * mm
    qr = ImageReader(io.BytesIO(qr_png(institution, cert)))
    canvas.drawImage(qr, width - 25 * mm - size, 25 * mm, size, size)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawCentredString(width - 25 * mm - size / 2, 22 * mm, "Scan to verify")
    canvas.save()
    return out.getvalue()


VERDICT_COLOURS = {
    "authentic": "#17633f",
    "mismatch": "#a32020",
    "revoked": "#a32020",
    "not_on_record": "#a32020",
    "needs_review": "#8a5300",
    "unverifiable": "#4a5568",
}
STATUS_WORDS = {"pass": "Passed", "warn": "Caution", "fail": "Failed", "info": "Note"}


def report_pdf(v: Verification, checks: list[dict]) -> bytes:
    """`checks` arrives already stripped of anything this reader may not see."""
    out = io.BytesIO()
    margins = dict(leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    title = f"Verification report {v.reference}"
    doc = SimpleDocTemplate(out, pagesize=A4, title=title, author="Authenticity Validator", **margins)
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=13.5, textColor=INK)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=11, textColor=SOFT)
    colour = HexColor(VERDICT_COLOURS[v.verdict])
    big = ParagraphStyle("big", parent=body, fontName="Helvetica-Bold", fontSize=18, leading=23, textColor=colour)

    def p(text, style=body):
        return Paragraph(escape(str(text)), style)

    story = [p("Certificate verification report", small), Spacer(1, 5), p(v.title, big), Spacer(1, 4), p(v.summary), Spacer(1, 8)]
    if v.review_status in ("genuine", "forged"):
        story += [p(f"The institution reviewed this copy and marked it {v.review_status}. {v.review_note}"), Spacer(1, 8)]
    facts = [
        ("Reference", v.reference),
        ("Checked", v.created_at.astimezone(UTC).strftime("%d %B %Y, %H:%M UTC")),
        ("File", v.filename or "Not recorded"),
        ("File fingerprint (SHA-256)", v.file_hash),
    ]
    table = Table([[p(a, small), p(b)] for a, b in facts], colWidths=[47 * mm, 118.7 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [table, Spacer(1, 8), HRFlowable(width="100%", color=HexColor("#cbd2dc")), Spacer(1, 8)]

    checks = sorted(checks, key=lambda c: ("registry", "signature", "design", "file").index(c["group"]))
    rows = [[p(h, small) for h in ("Check", "Result", "Found on the document", "Detail")]]
    rows += [[p(c["title"]), p(STATUS_WORDS[c["status"]]), p(c["found"]), p(c["detail"])] for c in checks]
    table = Table(rows, colWidths=[35 * mm, 18 * mm, 44 * mm, 68.7 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, HexColor("#dfe4ea")),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    note = (
        "This report records what the issuing institution's registry said at the time shown. Records can change, "
        "for example if a certificate is later revoked. It does not confirm the identity of the person presenting it."
    )
    doc.build([*story, table, Spacer(1, 12), p(note, small)])
    return out.getvalue()
