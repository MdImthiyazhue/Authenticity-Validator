"""Checking certificates: signed-in verifiers, the public page, and the institution's review desk."""

import base64
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..deps import DB, AnyUser, BrowserUser, audit, client_ip, limiter, page_of, read_upload
from ..models import BlockEntry, Certificate, User, Verification, now
from ..services import issuance, registry, storage
from ..services.documents import DocumentError, encode_jpeg
from ..services.textmatch import compact, fold_name, fold_serial
from ..services.verify import NEEDS_REVIEW, Outcome, verify

router = APIRouter(prefix="/api", tags=["verification"])


class ReviewRequest(BaseModel):
    message: str = Field(default="", max_length=1000)


class Decision(BaseModel):
    decision: Literal["genuine", "forged"]
    note: str = Field(min_length=5, max_length=1000)
    block_file: bool = False


class Token(BaseModel):
    token: str = Field(max_length=2000)


class Lookup(BaseModel):
    institution_id: str = Field(max_length=32)
    serial: str = Field(min_length=3, max_length=80)
    holder_name: str = Field(min_length=2, max_length=160)


def sees_record(user: User | None, v: Verification) -> bool:
    """Only the issuer and the platform may see what the registry says. Everyone else learns whether it agrees."""
    return user is not None and (user.role == "admin" or (user.role == "registrar" and user.institution_id == v.institution_id))


def _visible_checks(checks: list[dict], full: bool) -> list[dict]:
    return checks if full else [c | {"expected": ""} for c in checks]


def verification_json(v: Verification, user: User | None, detail: bool = True) -> dict:
    data = {
        "id": v.id,
        "reference": v.reference,
        "filename": v.filename,
        "verdict": v.verdict,
        "title": v.title,
        "summary": v.summary,
        "channel": v.channel,
        "institution": {"id": v.institution.id, "name": v.institution.name} if v.institution else None,
        "holder_name": (v.fields.get("holder_name") or {}).get("value", ""),
        "serial": (v.fields.get("serial") or {}).get("value", ""),
        "review_status": v.review_status,
        "created_at": v.created_at,
        "pages": len(v.file_keys),
    }
    if not detail:
        return data
    full = sees_record(user, v)
    return data | {
        "checks": _visible_checks(v.checks, full),
        "fields": v.fields,
        "file_hash": v.file_hash,
        "certificate_id": v.certificate_id if full else None,
        "can_decide": full and v.institution_id is not None,
        "can_request_review": v.institution_id is not None
        and v.review_status == "none"
        and v.verdict not in ("authentic", "revoked")
        and user is not None
        and v.user_id == user.id,
        "review_request": v.review_request,
        "review_note": v.review_note,
        "reviewed_at": v.reviewed_at,
        "reviewed_by": v.reviewed_by if full else "",
        "requested_by": f"{v.user.name}, {v.user.organisation}".strip(", ")
        if full and v.user and v.review_status != "none"
        else "",
        "duration_ms": v.duration_ms,
    }


def _run(db: Session, file: UploadFile) -> Outcome:
    try:
        return verify(db, read_upload(file))
    except DocumentError as exc:
        raise HTTPException(422, str(exc)) from exc


def _store(db: Session, outcome: Outcome, filename: str, user: User | None, channel: str, keep_pages: bool) -> Verification:
    record = Verification(
        user_id=user.id if user else None,
        channel=channel,
        filename=filename[-200:],
        file_hash=outcome.file_hash,
        file_keys=[storage.save(encode_jpeg(p)) for p in outcome.pages] if keep_pages else [],
        verdict=outcome.verdict,
        title=outcome.title,
        summary=outcome.summary,
        fields=outcome.fields,
        checks=outcome.checks_json(),
        serial_fold=outcome.serial_fold,
        institution_id=outcome.institution.id if outcome.institution else None,
        certificate_id=outcome.certificate.id if outcome.certificate else None,
        # Unclear cases go straight to the institution. Public uploads keep no file, so there'd be nothing to look at.
        review_status="open" if keep_pages and outcome.verdict == NEEDS_REVIEW and outcome.institution else "none",
        duration_ms=outcome.duration_ms,
    )
    db.add(record)
    return record


@router.post("/verifications", status_code=201)
def create_verification(request: Request, user: AnyUser, db: DB, file: Annotated[UploadFile, File()]):
    limiter.hit(f"verify:{user.id}", 500, 3600)
    outcome = _run(db, file)
    channel = getattr(request.state, "channel", "web")
    record = _store(db, outcome, file.filename or "", user, channel, keep_pages=True)
    db.flush()
    audit(db, request, user, "verification.run", record.reference, record.verdict)
    db.commit()
    return verification_json(record, user)


def _scope(query, user: User):
    """Admins see everything; registrars also see checks of their own institution's certificates."""
    if user.role == "admin":
        return query
    if user.role == "registrar":
        return query.where(or_(Verification.user_id == user.id, Verification.institution_id == user.institution_id))
    return query.where(Verification.user_id == user.id)


@router.get("/verifications")
def list_verifications(
    user: AnyUser,
    db: DB,
    q: Annotated[str, Query(max_length=100)] = "",
    verdict: Annotated[str, Query(max_length=20)] = "",
    review: Annotated[str, Query(pattern="^(open|genuine|forged|)$")] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    query = _scope(select(Verification), user)
    if verdict:
        query = query.where(Verification.verdict == verdict)
    if review:
        query = query.where(Verification.review_status == review)
        if user.role == "registrar":
            query = query.where(Verification.institution_id == user.institution_id)
    if q.strip():
        text = q.strip()
        options = [
            Verification.reference.contains(text.upper(), autoescape=True),
            Verification.filename.icontains(text, autoescape=True),
        ]
        if compact(text):
            options.append(Verification.serial_fold.contains(fold_serial(text)))
        query = query.where(or_(*options))
    items, total = page_of(db, query.order_by(Verification.created_at.desc()), page, size)
    return {"items": [verification_json(v, user, detail=False) for v in items], "total": total, "page": page, "size": size}


def _get(db: Session, user: User, verification_id: str) -> Verification:
    found = db.scalar(_scope(select(Verification).where(Verification.id == verification_id), user))
    if found is None:
        raise HTTPException(404, "Verification not found.")
    return found


@router.get("/verifications/{verification_id}")
def get_verification(verification_id: str, user: AnyUser, db: DB):
    return verification_json(_get(db, user, verification_id), user)


@router.get("/verifications/{verification_id}/pages/{number}")
def get_page(verification_id: str, number: int, user: AnyUser, db: DB):
    v = _get(db, user, verification_id)
    data = storage.load(v.file_keys[number]) if 0 <= number < len(v.file_keys) else None
    if data is None:
        raise HTTPException(404, "This page is no longer stored.")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/verifications/{verification_id}/report.pdf")
def get_report(verification_id: str, user: AnyUser, db: DB):
    v = _get(db, user, verification_id)
    pdf = issuance.report_pdf(v, _visible_checks(v.checks, False))
    return Response(
        pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{v.reference}.pdf"'}
    )


@router.post("/verifications/{verification_id}/request-review")
def request_review(verification_id: str, body: ReviewRequest, request: Request, user: BrowserUser, db: DB):
    v = _get(db, user, verification_id)
    if not verification_json(v, user)["can_request_review"]:
        raise HTTPException(409, "This result can't be sent for review.")
    v.review_status, v.review_request = "open", body.message.strip()
    audit(db, request, user, "review.requested", v.reference, institution_id=v.institution_id)
    db.commit()
    return verification_json(v, user)


@router.post("/verifications/{verification_id}/decision")
def decide(verification_id: str, body: Decision, request: Request, user: BrowserUser, db: DB):
    v = _get(db, user, verification_id)
    if not sees_record(user, v) or v.institution_id is None:
        raise HTTPException(403, "Only the issuing institution can decide this.")
    v.review_status, v.review_note = body.decision, body.note.strip()
    v.reviewed_by, v.reviewed_at = user.email, now()
    blocked = db.scalar(select(BlockEntry).where(BlockEntry.kind == "file", BlockEntry.key == v.file_hash))
    if body.decision == "forged" and body.block_file and blocked is None:
        label = v.filename or v.reference
        db.add(
            BlockEntry(
                kind="file", key=v.file_hash, label=label, reason=body.note.strip(), added_by=user.email,
                institution_id=v.institution_id,
            )
        )  # fmt: skip
    elif body.decision == "genuine" and blocked is not None and blocked.institution_id == v.institution_id:
        db.delete(blocked)
    audit(db, request, user, f"review.{body.decision}", v.reference, body.note, v.institution_id)
    db.commit()
    return verification_json(v, user)


# --- public ------------------------------------------------------------------------------------------


def _public_allowed(request: Request, kind: str) -> None:
    settings = get_settings()
    if not settings.public_verification:
        raise HTTPException(403, "Sign in to verify certificates.")
    limiter.hit(f"public:{kind}:{client_ip(request)}", settings.public_verifications_per_hour, 3600)


@router.post("/public/verify")
def public_verify(request: Request, db: DB, file: Annotated[UploadFile, File()]):
    """No account, no stored file. The result is kept for statistics without the holder's details."""
    _public_allowed(request, "file")
    outcome = _run(db, file)
    record = _store(db, outcome, "", None, "public", keep_pages=False)
    shown_fields, shown_checks = outcome.fields, outcome.checks_json()
    record.fields = {}
    record.checks = [{"id": c["id"], "status": c["status"]} for c in shown_checks]
    db.commit()
    preview = base64.b64encode(encode_jpeg(outcome.pages[0], 80)).decode()
    return {
        "reference": record.reference,
        "verdict": outcome.verdict,
        "title": outcome.title,
        "summary": outcome.summary,
        "institution": {"name": outcome.institution.name} if outcome.institution else None,
        "fields": shown_fields,
        "checks": _visible_checks(shown_checks, False),
        "preview": f"data:image/jpeg;base64,{preview}",
        "created_at": record.created_at,
    }


def _status_json(cert: Certificate) -> dict:
    return {"status": cert.status, "institution": cert.institution.name, "checked_at": now()}


@router.post("/public/scan")
def public_scan(body: Token, request: Request, db: DB):
    """A QR code carries the signed details, so anyone holding the certificate can compare them with the paper."""
    limiter.hit(f"public:scan:{client_ip(request)}", 120, 3600)
    payload, institution, valid = registry.read_token(db, body.token)
    if not valid:
        return {"result": "forged", "institution": None, "details": None}
    details = {
        "serial": payload.get("s"),
        "holder_name": payload.get("n"),
        "course": payload.get("c"),
        "award_year": payload.get("y"),
        "grade": payload.get("g"),
        "roll_number": payload.get("r"),
        "issue_date": payload.get("d"),
    }
    reply = {"institution": institution.name, "details": details}
    if institution.status != "active":
        return reply | {"result": "suspended"}
    cert = db.scalar(
        select(Certificate).where(
            Certificate.institution_id == institution.id, Certificate.serial_key == compact(str(payload.get("s")))
        )
    )
    if cert is None:
        return reply | {"result": "superseded"}
    if not registry.record_intact(db, cert):
        return reply | {"result": "unavailable"}
    if cert.status == "revoked":
        return reply | {"result": "revoked"}
    current = {
        "serial": cert.serial,
        "holder_name": cert.holder_name,
        "course": cert.course,
        "award_year": cert.award_year,
        "grade": cert.grade or None,
        "roll_number": cert.roll_number or None,
        "issue_date": cert.issue_date.isoformat() if cert.issue_date else None,
    }
    return reply | {"result": "valid" if current == details else "superseded"}


@router.post("/public/lookup")
def public_lookup(body: Lookup, request: Request, db: DB):
    """Needs the number and the matching name, and answers only yes or no, so it can't be used to list students."""
    _public_allowed(request, "lookup")
    cert = db.scalar(
        select(Certificate).where(
            Certificate.institution_id == body.institution_id, Certificate.serial_fold == fold_serial(body.serial)
        )
    )
    if cert is None or cert.holder_key != fold_name(body.holder_name) or cert.institution.status != "active":
        return {"result": "no_match"}
    if not registry.record_intact(db, cert):
        return {"result": "unavailable"}
    return {"result": "revoked" if cert.status == "revoked" else "valid", "institution": cert.institution.name}


def purge_expired(db: Session) -> int:
    """Delete stored page images past the retention period. Open reviews keep theirs until decided."""
    limit = now() - timedelta(days=get_settings().retention_days)
    query = select(Verification).where(Verification.created_at < limit, Verification.review_status != "open")
    count = 0
    for v in db.scalars(query):
        if v.file_keys:
            for key in v.file_keys:
                storage.delete(key)
            v.file_keys = []
            count += 1
    db.commit()
    return count
