"""Document in, verdict and evidence out.

The issuing institution's registry decides. OCR only reads the page, and forensic checks can only
send a certificate to a person for review. No score ever turns into "genuine".
"""

import io
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date
from urllib.parse import urlparse

import zxingcpp
from PIL import Image
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import crypto
from ..config import get_settings
from ..models import BlockEntry, Certificate, Institution, Specimen
from . import forensics, registry, storage
from .documents import Document, load_document
from .extract import Field, extract_fields, printed_years
from .ocr import Line, read_lines
from .textmatch import Match, compact, compare, course_key, fold_name, fold_serial, grade_key, locate

AUTHENTIC = "authentic"
MISMATCH = "mismatch"
REVOKED = "revoked"
NOT_ON_RECORD = "not_on_record"
NEEDS_REVIEW = "needs_review"
UNVERIFIABLE = "unverifiable"

FIELD_NAMES = {
    "serial": "certificate number",
    "issuer": "institution",
    "holder_name": "name",
    "course": "qualification",
    "roll_number": "roll number",
    "grade": "grade",
    "date": "date",
}

_TOKEN = re.compile(r"AV1\.[\w-]+\.[\w-]+")


@dataclass
class Check:
    id: str
    group: str  # registry | signature | design | file
    title: str
    status: str  # pass | warn | fail | info
    detail: str
    found: str = ""
    expected: str = ""  # from the registry: only ever shown to the issuing institution
    regions: list[dict] = field(default_factory=list)


@dataclass
class Outcome:
    verdict: str
    title: str
    summary: str
    checks: list[Check]
    fields: dict
    file_hash: str
    serial_fold: str = ""
    institution: Institution | None = None
    certificate: Certificate | None = None
    pages: list[Image.Image] = field(default_factory=list)
    duration_ms: int = 0

    def checks_json(self) -> list[dict]:
        return [asdict(c) for c in self.checks]


def verify(db: Session, data: bytes) -> Outcome:
    started = time.perf_counter()
    document = load_document(data, get_settings().max_pages)
    lines = read_lines(document.pages)
    outcome = _Verifier(db, crypto.sha256(data), document, lines).run()
    outcome.pages = [p.image for p in document.pages]
    outcome.duration_ms = round((time.perf_counter() - started) * 1000)
    return outcome


def _regions(lines: list[Line]) -> list[dict]:
    return [{"page": ln.page, "box": list(ln.box)} for ln in lines]


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _long_date(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


class _Verifier:
    def __init__(self, db: Session, file_hash: str, document: Document, lines: list[Line]):
        self.db = db
        self.file_hash = file_hash
        self.document = document
        self.lines = lines
        self.fields: dict[str, Field] = extract_fields(lines)
        self.checks: list[Check] = []
        self.institution: Institution | None = None
        self.certificate: Certificate | None = None
        self.token: dict | None = None  # contents of a QR code whose signature checked out
        self.issuer_line: Line | None = None
        self.edited: list[forensics.EditedRegion] = []
        self.verified_lines: list[Line] = []  # lines whose text agrees with the registry

    def add(self, *args, **kwargs) -> None:
        self.checks.append(Check(*args, **kwargs))

    def done(self, verdict: str, title: str, summary: str) -> Outcome:
        serial = self.fields.get("serial")
        fold = self.certificate.serial_fold if self.certificate else fold_serial(serial.value) if serial else ""
        return Outcome(
            verdict=verdict,
            title=title,
            summary=summary,
            checks=self.checks,
            fields={name: f.as_dict() for name, f in self.fields.items()},
            file_hash=self.file_hash,
            serial_fold=fold[:80],
            institution=self.institution,
            certificate=self.certificate,
        )

    # --- the decision -----------------------------------------------------------------------------

    def run(self) -> Outcome:
        blocked = self.db.scalar(select(BlockEntry).where(BlockEntry.kind == "file", BlockEntry.key == self.file_hash))
        if blocked:
            self.add("blocked_file", "file", "Known forgery", "fail", f"This exact file was reported before: {blocked.reason}")
            self.institution, _ = self.find_institution()
            self.certificate = self.find_record()
            return self.done(MISMATCH, "Known forgery", "This exact file has already been confirmed as a forgery.")

        qr = self.check_qr()
        self.check_file()
        if qr == "invalid":
            return self.done(
                MISMATCH,
                "The QR code is forged",
                "The security code on this certificate was not signed by the institution it names.",
            )
        if len(self.lines) < 3:
            self.add("readable", "file", "Legibility", "warn", "Almost no text could be read from this file.")
            return self.done(
                UNVERIFIABLE,
                "Couldn't read this document",
                "Almost no text could be read. Upload a sharper, evenly lit scan of the whole certificate.",
            )

        issuer_exact = True
        if self.institution is None:
            self.institution, issuer_exact = self.find_institution()
        issuer = self.fields.get("institution")
        if self.institution is None and issuer and (bad := self.blocked_issuer(issuer.value)):
            self.add("issuer", "registry", "Issuing institution", "fail", f"Listed as not recognised: {bad.reason}", issuer.value)
            return self.done(
                MISMATCH, "Unrecognised issuer", f"{issuer.value} is listed as not authorised to award qualifications."
            )

        self.certificate = self.find_record()
        if self.certificate is None:
            return self.without_record()
        return self.against_record(issuer_exact)

    # --- evidence gathering ------------------------------------------------------------------------

    def check_qr(self) -> str | None:
        """Returns valid, invalid, or None when there is no code of ours on the page."""
        others = []
        for number, page in enumerate(self.document.pages):
            on_page = zxingcpp.read_barcodes(page.image)
            codes = on_page or (zxingcpp.read_barcodes(page.native) if page.native is not None else [])
            for code in codes:
                found = _TOKEN.search(code.text)
                if not found:
                    others.append(code.text)
                    continue
                regions = []
                if on_page:
                    p, (w, h) = code.position, page.image.size
                    corners = (p.top_left, p.top_right, p.bottom_right, p.bottom_left)
                    xs, ys = [c.x / w for c in corners], [c.y / h for c in corners]
                    regions = [{"page": number, "box": [min(xs), min(ys), max(xs), max(ys)]}]
                payload, self.institution, valid = registry.read_token(self.db, found.group())
                if not valid:
                    self.add(
                        "qr",
                        "signature",
                        "QR signature",
                        "fail",
                        "The code imitates a secure certificate code, but its signature is not genuine.",
                        regions=regions,
                    )
                    return "invalid"
                self.token = payload
                self.add(
                    "qr",
                    "signature",
                    "QR signature",
                    "pass",
                    f"Signed by {self.institution.name}. Nobody else can produce this signature.",
                    regions=regions,
                )
                return "valid"
        if others:
            host = urlparse(others[0]).hostname
            detail = f"Points to {host}, which this service doesn't control." if host else "Not a code this service issues."
            self.add("qr", "signature", "QR code", "info", detail)
        return None

    def check_file(self) -> None:
        meta = self.document.metadata
        if editor := forensics.editing_software(meta):
            detail = f"Last saved with {editor}. Common for converted scans, so this alone means little."
            self.add("software", "file", "Software used", "info", detail)
        if meta.get("annotations"):
            detail = "A text box, stamp or drawing was placed on top of the original PDF page."
            self.add("annotations", "file", "Added markup", "warn", detail)
        if self.document.page_count > len(self.document.pages):
            detail = f"Only the first {len(self.document.pages)} of {self.document.page_count} pages were examined."
            self.add("pages", "file", "Pages checked", "info", detail)

        tested = False
        for number, page in enumerate(self.document.pages):
            result = forensics.find_edited_text(page, [ln for ln in self.lines if ln.page == number])
            if result is not None:
                tested = True
                self.edited += result
        if self.edited:
            self.add(
                "edited_text",
                "file",
                "Edited text",
                "warn",
                "These lines carry different compression traces from the rest of the scan, as pasted or retyped text does.",
                "; ".join(e.line.text for e in self.edited),
                regions=_regions([e.line for e in self.edited]),
            )
        elif tested:
            detail = "No line stands out. Heavy compression can hide an edit, so this isn't proof."
            self.add("edited_text", "file", "Edited text", "info", detail)

        if odd := forensics.misspelled_words(self.lines):
            words = list(dict.fromkeys(f"{word} ({known})" for word, known, _ in odd))
            regions = _regions([ln for _, _, ln in odd])
            detail = "Standard certificate wording is misspelled."
            self.add("spelling", "file", "Spelling", "warn", detail, ", ".join(words[:6]), regions=regions)

        issued = self.fields.get("issue_date")
        if issued and (when := registry.parse_iso(issued.value)) and when > date.today():
            detail = "The award date is in the future."
            self.add("future", "file", "Date printed", "warn", detail, _long_date(when), regions=_regions(issued.lines))

    def find_institution(self) -> tuple[Institution | None, bool]:
        """Returns (institution, name printed exactly). The longest name wins, so that
        "Crescent Institute of Technology" is never taken for "Crescent Institute"."""
        best = None
        for institution in self.db.scalars(select(Institution)):
            for name in [institution.name, *institution.aliases]:
                for line in self.lines:
                    found = self._names(name, line.text)
                    if found is Match.ABSENT:
                        continue
                    rank = (found is Match.MATCH, len(compact(name)))
                    if best is None or rank > best[0]:
                        best = (rank, institution, line)
        if best is None:
            return None, False
        (exact, _), institution, self.issuer_line = best
        self.verified_lines.append(self.issuer_line)
        return institution, exact

    @staticmethod
    def _names(name: str, text: str) -> Match:
        found = locate(name, text)
        if found is Match.MATCH:
            after = re.split(re.escape(name.split()[-1]), text, maxsplit=1, flags=re.I)[-1]
            if re.match(r"\s*(?:&|(?:of|for|and)\b)", after, re.I):
                return Match.ABSENT  # the start of a longer, different institution name
        return found

    def blocked_issuer(self, printed: str) -> BlockEntry | None:
        entries = self.db.scalars(select(BlockEntry).where(BlockEntry.kind == "issuer"))
        return next((e for e in entries if locate(e.label, printed) is Match.MATCH), None)

    def find_record(self) -> Certificate | None:
        printed = self.fields.get("serial")
        if self.token:
            return self._lookup(str(self.token.get("s", "")))
        if printed:
            return self._lookup(printed.value)
        if self.institution:
            # No labelled number, so try anything on the page shaped like one.
            for line in self.lines:
                for word in line.text.split():
                    if len(compact(word)) >= 5 and sum(c.isdigit() for c in word) >= 3 and (found := self._lookup(word)):
                        self.fields["serial"] = Field(found.serial, [line], anchored=False)
                        return found
        return None

    def _lookup(self, serial: str) -> Certificate | None:
        folded = fold_serial(serial)
        if not folded:
            return None
        query = select(Certificate).where(Certificate.serial_fold == folded)
        if self.institution:
            query = query.where(Certificate.institution_id == self.institution.id)
        rows = list(self.db.scalars(query.limit(5)))
        exact = [r for r in rows if r.serial_key == compact(serial)]
        if len(exact) == 1:
            return exact[0]
        return rows[0] if len(rows) == 1 else None

    # --- no record ----------------------------------------------------------------------------------

    def without_record(self) -> Outcome:
        serial = self.fields.get("serial")
        issuer = self.fields.get("institution")
        if self.institution is None:
            self.add(
                "issuer",
                "registry",
                "Issuing institution",
                "info",
                "This institution doesn't keep its records here." if issuer else "No institution name could be identified.",
                issuer.value if issuer else "",
                regions=_regions(issuer.lines) if issuer else [],
            )
            who = issuer.value if issuer else "The issuing institution"
            return self.done(
                UNVERIFIABLE,
                "Can't be verified here",
                f"{who} isn't part of this registry, so there is nothing to check the certificate against. "
                "Contact the institution directly.",
            )

        name = self.institution.name
        self.issuer_check(True)
        if self.institution.status != "active":
            return self.suspended()
        if serial is None:
            self.add("serial", "registry", "Certificate number", "warn", "No certificate number could be read.")
            return self.done(
                NEEDS_REVIEW,
                "No certificate number found",
                f"{name} is registered, but the number needed to look this certificate up is missing or unreadable.",
            )

        where = _regions(serial.lines)
        years = printed_years(self.lines, serial.value)
        start = self.institution.complete_from_year
        if start and years and max(years) < start:
            detail = f"{name} has full records from {start}. This certificate is older."
            self.add("serial", "registry", "Certificate number", "info", detail, serial.value, regions=where)
            return self.done(
                NEEDS_REVIEW,
                "Older than the digital records",
                f"{name} has digitised its records from {start} onwards. Ask the institution to confirm this one.",
            )

        detail = f"{name} has no certificate with this number."
        self.add("serial", "registry", "Certificate number", "fail", detail, serial.value, regions=where)
        holder = self.fields.get("holder_name")
        if holder and self.db.scalar(
            select(Certificate.id)
            .where(Certificate.institution_id == self.institution.id, Certificate.holder_key == fold_name(holder.value))
            .limit(1)
        ):
            detail = "The institution has a record for someone with this name, under a different number."
            self.add("holder_elsewhere", "registry", "Holder's name", "info", detail, holder.value)
        return self.done(
            NOT_ON_RECORD,
            "No record of this certificate",
            f"{name} has not issued a certificate numbered {serial.value}."
            if start
            else f"{name} has no certificate numbered {serial.value} in the records it has shared.",
        )

    def suspended(self) -> Outcome:
        self.add("issuer_status", "registry", "Registry status", "warn", "This institution's registry access is suspended.")
        return self.done(
            UNVERIFIABLE,
            "Registry suspended",
            f"{self.institution.name}'s records are suspended, so they can't be relied on. Contact the institution.",
        )

    def issuer_check(self, exact: bool) -> None:
        line = self.issuer_line
        self.add(
            "issuer",
            "registry",
            "Issuing institution",
            "pass" if exact else "warn",
            f"Registered as {self.institution.name}." if exact else f"Close to, but not exactly, {self.institution.name}.",
            line.text if line else self.institution.name,
            regions=_regions([line] if line else []),
        )

    # --- comparing with the record ---------------------------------------------------------------------

    def against_record(self, issuer_exact: bool) -> Outcome:
        cert = self.certificate
        issuer_printed = self.issuer_line is not None
        if self.token:  # the QR code named the institution; the page has to agree
            named, issuer_exact = self.find_institution()
            issuer_printed = named is not None and named.id == cert.institution_id
        self.institution = cert.institution
        if cert.institution.status != "active":
            return self.suspended()
        if not registry.record_intact(self.db, cert):
            detail = "The stored record no longer matches what the institution signed."
            self.add("integrity", "registry", "Registry integrity", "fail", detail)
            return self.done(
                NEEDS_REVIEW,
                "The registry record was tampered with",
                "The database entry for this certificate was changed outside the application. "
                "It can't be trusted until that is investigated.",
            )

        results: dict[str, Match] = {"serial": self.compare_serial(cert)}
        if issuer_printed:
            self.issuer_check(issuer_exact)
        else:
            other = self.fields.get("institution")
            results["issuer"] = Match.MISMATCH if other else Match.ABSENT
            self.add(
                "issuer",
                "registry",
                "Issuing institution",
                "fail" if other else "warn",
                "A different institution is named on the page." if other else "The institution's name couldn't be read.",
                other.value if other else "",
                cert.institution.name,
                _regions(other.lines) if other else [],
            )
        results["holder_name"] = self.compare_field("holder_name", "Holder's name", cert.holder_name, fold_name)
        results["course"] = self.compare_field("course", "Qualification", cert.course, course_key)
        results["roll_number"] = self.compare_field("roll_number", "Roll number", cert.roll_number, fold_serial, fuzzy=False)
        results["grade"] = self.compare_field("grade", "Grade", cert.grade, grade_key, fuzzy=False)
        results["date"] = self.compare_date(cert)

        watched = self.db.scalar(
            select(BlockEntry).where(
                BlockEntry.kind == "serial",
                BlockEntry.key == cert.serial_fold,
                or_(BlockEntry.institution_id == cert.institution_id, BlockEntry.institution_id.is_(None)),
            )
        )
        if watched:
            detail = f"This number has been used on forgeries: {watched.reason}"
            self.add("blocked_serial", "registry", "Watched number", "warn", detail)
        marks_ok = self.check_marks(cert)

        wrong = [k for k, v in results.items() if v is Match.MISMATCH]
        if wrong:
            listed = _join([FIELD_NAMES[k] for k in wrong])
            return self.done(
                MISMATCH,
                "Doesn't match the official record",
                f"{cert.institution.name} did issue certificate {cert.serial}, but the {listed} on this copy "
                f"{'is' if len(wrong) == 1 else 'are'} different.",
            )
        if cert.status == "revoked":
            self.add("status", "registry", "Status", "fail", "Withdrawn by the institution.", expected=cert.revoked_reason)
            return self.done(
                REVOKED,
                "Revoked by the institution",
                f"{cert.institution.name} issued this certificate and has since withdrawn it. It is no longer valid.",
            )
        self.add("status", "registry", "Status", "pass", "Active. Not withdrawn.")

        unsure = [k for k, v in results.items() if v is Match.NEAR]
        unsure += [k for k in ("holder_name", "issuer") if results.get(k) is Match.ABSENT]
        if unsure:
            listed = _join([FIELD_NAMES[k] for k in unsure])
            return self.done(
                NEEDS_REVIEW,
                "Close, but not an exact match",
                f"The {listed} couldn't be matched exactly to the record. It may be a scanning error or a small edit.",
            )
        if not marks_ok:
            return self.done(
                NEEDS_REVIEW,
                "Seal or signature looks wrong",
                "The details match the record, but a seal, signature or logo differs from the genuine design.",
            )
        if self.unexplained_edit():
            return self.done(
                NEEDS_REVIEW,
                "Possible editing",
                "The details match the record, but other content on the page may have been altered.",
            )
        if watched:
            return self.done(
                NEEDS_REVIEW,
                "This number has been used on forgeries",
                "The details match, but copies of this certificate have been forged before. Confirm the holder's identity.",
            )
        if not any(results[k] is Match.MATCH for k in ("course", "date", "grade", "roll_number")):
            return self.done(
                NEEDS_REVIEW,
                "Not enough to confirm",
                "The number and name match, but the qualification and date couldn't be read.",
            )
        return self.done(
            AUTHENTIC,
            "Matches the official record",
            f"{cert.institution.name} issued this certificate, and every detail that could be checked agrees with its record.",
        )

    def compare_serial(self, cert: Certificate) -> Match:
        printed = self.fields.get("serial")
        if printed is None:
            detail = "Not readable on the page; taken from the QR code."
            self.add("serial", "registry", "Certificate number", "info", detail, expected=cert.serial)
            return Match.ABSENT
        same = fold_serial(printed.value) == cert.serial_fold
        if same:
            self.verified_lines += printed.lines
        self.add(
            "serial",
            "registry",
            "Certificate number",
            "pass" if same else "fail",
            "On record." if same else "The printed number isn't the one inside the QR code.",
            printed.value,
            cert.serial,
            _regions(printed.lines),
        )
        return Match.MATCH if same else Match.MISMATCH

    def compare_field(self, name: str, title: str, expected: str, key, fuzzy: bool = True) -> Match:
        printed = self.fields.get(name)
        if not expected:
            if printed:
                detail = "Printed here, but not part of the institution's record, so it can't be confirmed."
                self.add(name, "registry", title, "info", detail, printed.value, regions=_regions(printed.lines))
            return Match.ABSENT

        result = compare(expected, printed.value, key) if printed else Match.ABSENT
        if result is Match.NEAR and not fuzzy:
            result = Match.MISMATCH
        if result is not Match.MATCH and not (printed and printed.anchored):
            # Nothing sat beside a label, so search the running text for the recorded value instead.
            result, printed = self.search(expected, key, fuzzy)
            if printed:
                self.fields[name] = printed
        if result is Match.MATCH:
            self.verified_lines += printed.lines

        status, detail = {
            Match.MATCH: ("pass", "Same as the record."),
            Match.NEAR: ("warn", "One or two characters differ from the record."),
            Match.MISMATCH: ("fail", "Different from the record."),
            Match.ABSENT: ("warn" if name == "holder_name" else "info", "Not found on the page."),
        }[result]
        found, regions = (printed.value, _regions(printed.lines)) if printed else ("", [])
        self.add(name, "registry", title, status, detail, found, expected, regions)
        return result

    def search(self, expected: str, key, fuzzy: bool) -> tuple[Match, Field | None]:
        near: Field | None = None
        for i, line in enumerate(self.lines):
            options = [(line.text, [line])]
            if i + 1 < len(self.lines):  # long values wrap onto the next line
                options.append((f"{line.text} {self.lines[i + 1].text}", self.lines[i : i + 2]))
            for text, used in options:
                found = locate(expected, text, key)
                if found is Match.MATCH:
                    return Match.MATCH, Field(expected, used)
                if found is Match.NEAR and near is None:
                    near = Field(text, used)
        return (Match.NEAR, near) if near and fuzzy else (Match.ABSENT, None)

    def compare_date(self, cert: Certificate) -> Match:
        printed = self.fields.get("issue_date")
        serial = self.fields.get("serial")
        if cert.issue_date and printed:
            same = printed.value == cert.issue_date.isoformat()
            found, expected = _long_date(registry.parse_iso(printed.value)), _long_date(cert.issue_date)
            title, used = "Date", printed.lines
        else:
            years = printed_years(self.lines, serial.value if serial else None)
            if not years:
                self.add("date", "registry", "Award year", "info", "Not found on the page.", expected=str(cert.award_year))
                return Match.ABSENT
            same = cert.award_year in years
            title, found, expected = "Award year", ", ".join(map(str, sorted(years))), str(cert.award_year)
            shown = {cert.award_year} if same else years
            skip = serial.lines if serial else []
            used = [ln for ln in self.lines if ln not in skip and any(str(y) in ln.text for y in shown)]
        if same:
            self.verified_lines += used
        detail = "Same as the record." if same else "Different from the record."
        self.add("date", "registry", title, "pass" if same else "fail", detail, found, expected, _regions(used))
        return Match.MATCH if same else Match.MISMATCH

    def check_marks(self, cert: Certificate) -> bool:
        specimens = [
            s
            for s in self.db.scalars(select(Specimen).where(Specimen.institution_id == cert.institution_id))
            if s.marks and (s.from_year or 0) <= cert.award_year <= (s.to_year or 9999)
        ]
        best: list[forensics.MarkResult] = []
        for specimen in specimens:
            raw = storage.load(specimen.file_key)
            if raw is None:
                continue
            with Image.open(io.BytesIO(raw)) as image:
                found = forensics.compare_marks(self.document.pages[0].image, image, specimen.marks) or []
            if found and (not best or _mean(found) > _mean(best)):
                best = found
        if specimens and not best:
            detail = "The page couldn't be lined up with a genuine specimen, so seals and signatures weren't compared."
            self.add("design", "design", "Certificate design", "info", detail)
        for i, mark in enumerate(best):
            status, detail = {
                "match": ("pass", "Same as the genuine specimen."),
                "different": ("warn", "Differs from the genuine specimen."),
                "absent": ("warn", "Missing from its usual place."),
            }[mark.state]
            self.add(f"mark_{i}", "design", mark.label, status, detail, regions=[{"page": 0, "box": list(mark.box)}])
        return all(m.state == "match" for m in best)

    def unexplained_edit(self) -> bool:
        """An edited line that still agrees with the registry changes nothing. Anything else might."""
        if self.document.metadata.get("annotations"):
            return True
        return any(e.line not in self.verified_lines for e in self.edited)


def _mean(marks: list[forensics.MarkResult]) -> float:
    return sum(m.score for m in marks) / len(marks)
