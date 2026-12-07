"""What institutions do: keep records, issue certificates, describe their genuine design."""

import io
import re
import tempfile
import zipfile
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ..deps import DB, AnyUser, RegistryInstitution, audit, page_of, read_upload
from ..models import Certificate, LedgerEntry, Specimen, new_id
from ..services import importer, issuance, registry, storage
from ..services.documents import DocumentError, encode_jpeg, load_document
from ..services.importer import TableError
from ..services.textmatch import compact, fold_name, fold_serial

router = APIRouter(prefix="/api/registry", tags=["registry"])


class Record(BaseModel):
    serial: str = Field(max_length=200)
    holder_name: str = Field(max_length=300)
    course: str = Field(max_length=300)
    roll_number: str = Field(default="", max_length=200)
    grade: str = Field(default="", max_length=200)
    award_year: int | None = None
    issue_date: str | None = Field(default=None, max_length=40)


class Amendment(Record):
    reason: str = Field(min_length=5, max_length=1000)


class Reason(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


class IntegrityCheck(BaseModel):
    seal: str = Field(default="", max_length=64)  # a "latest seal" noted down earlier


class Records(BaseModel):
    records: list[Record] = Field(min_length=1, max_length=1000)


class Mark(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0.005, le=1)
    h: float = Field(gt=0.005, le=1)


class SpecimenUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    from_year: int | None = Field(default=None, ge=1900, le=2100)
    to_year: int | None = Field(default=None, ge=1900, le=2100)
    marks: list[Mark] = Field(max_length=10)


def cert_json(c: Certificate) -> dict:
    return {
        "id": c.id,
        "serial": c.serial,
        "holder_name": c.holder_name,
        "roll_number": c.roll_number,
        "course": c.course,
        "grade": c.grade,
        "award_year": c.award_year,
        "issue_date": c.issue_date,
        "status": c.status,
        "revoked_reason": c.revoked_reason,
        "batch_id": c.batch_id,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


def _get(db, institution, cert_id: str) -> Certificate:
    cert = db.get(Certificate, cert_id)
    if cert is None or cert.institution_id != institution.id:
        raise HTTPException(404, "Record not found.")
    return cert


def _save(db):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Another change was saved at the same moment. Try again.") from exc


@router.get("/certificates")
def list_certificates(
    institution: RegistryInstitution,
    db: DB,
    q: Annotated[str, Query(max_length=100)] = "",
    status: Annotated[str, Query(pattern="^(active|revoked|)$")] = "",
    year: int | None = None,
    batch: str = "",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    query = select(Certificate).where(Certificate.institution_id == institution.id)
    if compact(q):
        query = query.where(
            or_(
                Certificate.serial_fold.contains(fold_serial(q)),
                Certificate.holder_key.contains(fold_name(q)),
                Certificate.roll_number.ilike(f"%{re.sub(r'[%_]', '', q)}%"),
            )
        )
    if status:
        query = query.where(Certificate.status == status)
    if year:
        query = query.where(Certificate.award_year == year)
    if batch:
        query = query.where(Certificate.batch_id == batch)
    items, total = page_of(db, query.order_by(Certificate.created_at.desc(), Certificate.serial), page, size)
    return {"items": [cert_json(c) for c in items], "total": total, "page": page, "size": size}


@router.post("/certificates", status_code=201)
def create_certificate(body: Record, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB):
    parsed = importer.validate(db, institution, [body.model_dump()])
    if parsed.errors:
        raise HTTPException(422, ". ".join(parsed.errors[0]["problems"]) + ".")
    if not parsed.rows:
        raise HTTPException(409, "This certificate is already on record.")
    [cert] = registry.add_records(db, institution, parsed.rows, user.email)
    audit(db, request, user, "certificate.added", cert.serial, institution_id=institution.id)
    _save(db)
    return cert_json(cert)


@router.post("/records")
def sync_records(body: Records, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB):
    """For student information systems: send new awards as they happen. Safe to repeat."""
    rows = [{"row": i} | r.model_dump() for i, r in enumerate(body.records)]
    parsed = importer.validate(db, institution, rows)
    batch = new_id()
    registry.add_records(db, institution, parsed.rows, user.email, batch)
    if parsed.rows:
        audit(db, request, user, "certificate.synced", f"{len(parsed.rows)} records", institution_id=institution.id)
    _save(db)
    return {"added": len(parsed.rows), "unchanged": parsed.unchanged, "errors": parsed.errors}


@router.post("/import")
def import_file(
    request: Request,
    user: AnyUser,
    institution: RegistryInstitution,
    db: DB,
    file: Annotated[UploadFile, File()],
    commit: Annotated[bool, Form()] = False,
    skip_errors: Annotated[bool, Form()] = False,
):
    """Without `commit` this only reports what would happen."""
    try:
        parsed = importer.validate(db, institution, importer.read_table(read_upload(file)))
    except TableError as exc:
        raise HTTPException(422, str(exc)) from exc
    result = {
        "total": parsed.total,
        "new": len(parsed.rows),
        "unchanged": parsed.unchanged,
        "error_count": len(parsed.errors),
        "errors": parsed.errors[:200],
        "preview": parsed.rows[:8],
        "batch_id": None,
    }
    if not commit:
        return result
    if parsed.errors and not skip_errors:
        raise HTTPException(422, "Some rows have problems. Fix them, or choose to import only the valid rows.")
    if not parsed.rows:
        raise HTTPException(422, "There is nothing new to import.")
    batch = new_id()
    registry.add_records(db, institution, parsed.rows, user.email, batch)
    name = (file.filename or "spreadsheet")[:100]
    audit(db, request, user, "certificate.imported", f"{len(parsed.rows)} records", name, institution.id)
    _save(db)
    return result | {"batch_id": batch}


@router.get("/import/template.csv")
def import_template():
    text = (
        "Certificate No,Name,Roll No,Course,Grade,Year,Date of Issue\r\n"
        "EX2025-00001,Sample Student,20210001,B.Sc. Physics,First Class,2025,15/06/2025\r\n"
    )
    return Response(text, media_type="text/csv", headers=_attachment("certificate-template.csv"))


def _attachment(name: str) -> dict:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name)
    return {"Content-Disposition": f'attachment; filename="{safe}"'}


@router.get("/certificates/{cert_id}")
def get_certificate(cert_id: str, institution: RegistryInstitution, db: DB):
    cert = _get(db, institution, cert_id)
    history = db.scalars(select(LedgerEntry).where(LedgerEntry.certificate_id == cert.id).order_by(LedgerEntry.seq.desc()))
    return cert_json(cert) | {
        "intact": registry.record_intact(db, cert),
        "history": [
            {"seq": e.seq, "action": e.action, "actor": e.actor, "note": e.note, "at": e.at, "hash": e.entry_hash}
            for e in history
        ],
    }


@router.put("/certificates/{cert_id}")
def amend_certificate(cert_id: str, body: Amendment, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB):
    cert = _get(db, institution, cert_id)
    if not registry.record_intact(db, cert):
        # Amending would sign whatever the tampered row now says.
        raise HTTPException(409, "This record was changed outside the application. Restore it before editing.")
    values, problems = importer.clean_row(body.model_dump(exclude={"reason"}))
    clash = db.scalar(
        select(Certificate).where(
            Certificate.institution_id == institution.id,
            Certificate.serial_fold == fold_serial(values["serial"]),
            Certificate.id != cert.id,
        )
    )
    if clash:
        problems.append(f"That number is too close to existing number {clash.serial}")
    if problems:
        raise HTTPException(422, ". ".join(problems) + ".")
    changed = [n for n in importer.COLUMNS if getattr(cert, n) != values[n]]
    if not changed:
        raise HTTPException(422, "Nothing was changed.")
    registry.amend(db, cert, values, body.reason.strip(), user.email)
    audit(db, request, user, "certificate.amended", cert.serial, f"{', '.join(changed)}: {body.reason}", institution.id)
    _save(db)
    return cert_json(cert)


@router.post("/certificates/{cert_id}/revoke")
def revoke_certificate(cert_id: str, body: Reason, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB):
    return _set_status(cert_id, body, request, user, institution, db, revoke=True)


@router.post("/certificates/{cert_id}/reinstate")
def reinstate_certificate(cert_id: str, body: Reason, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB):
    return _set_status(cert_id, body, request, user, institution, db, revoke=False)


def _set_status(cert_id, body, request, user, institution, db, revoke: bool):
    cert = _get(db, institution, cert_id)
    if (cert.status == "revoked") == revoke:
        raise HTTPException(409, f"This certificate is already {cert.status}.")
    if not registry.record_intact(db, cert):
        raise HTTPException(409, "This record was changed outside the application. Restore it before editing.")
    (registry.revoke if revoke else registry.reinstate)(db, cert, body.reason.strip(), user.email)
    action = "certificate.revoked" if revoke else "certificate.reinstated"
    audit(db, request, user, action, cert.serial, body.reason, institution.id)
    _save(db)
    return cert_json(cert)


@router.get("/certificates/{cert_id}/certificate.pdf")
def download_certificate(cert_id: str, institution: RegistryInstitution, db: DB):
    cert = _printable(db, _get(db, institution, cert_id))
    return Response(
        issuance.certificate_pdf(institution, cert), media_type="application/pdf", headers=_attachment(f"{cert.serial}.pdf")
    )


@router.get("/certificates/{cert_id}/qr.png")
def download_qr(cert_id: str, institution: RegistryInstitution, db: DB):
    """For institutions that print on their own stationery."""
    cert = _printable(db, _get(db, institution, cert_id))
    return Response(issuance.qr_png(institution, cert), media_type="image/png", headers=_attachment(f"{cert.serial}-qr.png"))


def _printable(db, cert: Certificate) -> Certificate:
    if cert.status != "active":
        raise HTTPException(409, "This certificate is revoked.")
    if not registry.record_intact(db, cert):
        raise HTTPException(409, "This record was changed outside the application, so it can't be signed.")
    return cert


@router.get("/batches/{batch_id}/certificates.zip")
def download_batch(batch_id: str, institution: RegistryInstitution, db: DB):
    query = select(Certificate).where(
        Certificate.institution_id == institution.id, Certificate.batch_id == batch_id, Certificate.status == "active"
    )
    certs = list(db.scalars(query.order_by(Certificate.serial).limit(2001)))
    if not certs:
        raise HTTPException(404, "No active certificates in this import.")
    if len(certs) > 2000:
        raise HTTPException(422, "Print at most 2,000 certificates at once. Import in smaller files.")
    out = tempfile.SpooledTemporaryFile(max_size=50 * 1024 * 1024)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for cert in certs:
            _printable(db, cert)
            # The id keeps serials like "A/1" and "A-1" from overwriting each other.
            name = f"{re.sub(r'[^A-Za-z0-9._-]+', '-', cert.serial)}_{cert.id[:6]}.pdf"
            archive.writestr(name, issuance.certificate_pdf(institution, cert))
    out.seek(0)
    return StreamingResponse(
        iter(lambda: out.read(256 * 1024), b""), media_type="application/zip", headers=_attachment("certificates.zip")
    )


@router.get("/summary")
def summary(institution: RegistryInstitution, db: DB):
    counts = dict(
        db.execute(
            select(Certificate.status, func.count())
            .where(Certificate.institution_id == institution.id)
            .group_by(Certificate.status)
        ).all()
    )
    return {
        "active": counts.get("active", 0),
        "revoked": counts.get("revoked", 0),
        "ledger_entries": institution.ledger_seq,
        "ledger_head": institution.ledger_head,
    }


@router.post("/integrity-check")
def integrity_check(
    request: Request, user: AnyUser, institution: RegistryInstitution, db: DB, body: IntegrityCheck | None = None
):
    result = registry.audit_ledger(db, institution, body.seal.strip().lower() if body else "")
    outcome = "passed" if result["ok"] else f"{len(result['problems'])} problem(s)"
    audit(db, request, user, "ledger.checked", institution.name, outcome, institution.id)
    db.commit()
    return result


# --- specimens ------------------------------------------------------------------------------------


def specimen_json(s: Specimen) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "from_year": s.from_year,
        "to_year": s.to_year,
        "marks": s.marks,
        "created_at": s.created_at,
    }


def _specimen(db, institution, specimen_id: str) -> Specimen:
    found = db.get(Specimen, specimen_id)
    if found is None or found.institution_id != institution.id:
        raise HTTPException(404, "Specimen not found.")
    return found


@router.get("/specimens")
def list_specimens(institution: RegistryInstitution, db: DB):
    query = select(Specimen).where(Specimen.institution_id == institution.id).order_by(Specimen.created_at.desc())
    return [specimen_json(s) for s in db.scalars(query)]


@router.post("/specimens", status_code=201)
def add_specimen(
    request: Request,
    user: AnyUser,
    institution: RegistryInstitution,
    db: DB,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=120)],
):
    if len(list_specimens(institution, db)) >= 10:
        raise HTTPException(409, "Keep at most 10 specimens. Remove one you no longer need.")
    try:
        page = load_document(read_upload(file), 1).pages[0]
    except DocumentError as exc:
        raise HTTPException(422, str(exc)) from exc
    specimen = Specimen(
        institution_id=institution.id, name=name.strip(), marks=[], file_key=storage.save(encode_jpeg(page.image, 92))
    )
    db.add(specimen)
    audit(db, request, user, "specimen.added", name, institution_id=institution.id)
    db.commit()
    return specimen_json(specimen)


@router.put("/specimens/{specimen_id}")
def update_specimen(
    specimen_id: str, body: SpecimenUpdate, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB
):
    specimen = _specimen(db, institution, specimen_id)
    if body.from_year and body.to_year and body.from_year > body.to_year:
        raise HTTPException(422, "The first year must come before the last year.")
    specimen.name, specimen.from_year, specimen.to_year = body.name.strip(), body.from_year, body.to_year
    specimen.marks = [m.model_dump() for m in body.marks]
    audit(db, request, user, "specimen.updated", specimen.name, f"{len(body.marks)} marks", institution.id)
    db.commit()
    return specimen_json(specimen)


@router.get("/specimens/{specimen_id}/image")
def specimen_image(specimen_id: str, institution: RegistryInstitution, db: DB):
    data = storage.load(_specimen(db, institution, specimen_id).file_key)
    if data is None:
        raise HTTPException(404, "The image is missing.")
    return StreamingResponse(io.BytesIO(data), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/specimens/{specimen_id}", status_code=204)
def delete_specimen(specimen_id: str, request: Request, user: AnyUser, institution: RegistryInstitution, db: DB):
    specimen = _specimen(db, institution, specimen_id)
    key = specimen.file_key
    db.delete(specimen)
    audit(db, request, user, "specimen.removed", specimen.name, institution_id=institution.id)
    db.commit()
    storage.delete(key)
