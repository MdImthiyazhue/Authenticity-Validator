"""Running the platform: who gets in, which institutions are trusted, and what forgers are up to."""

import re
import secrets
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from .. import crypto
from ..config import get_settings
from ..deps import DB, Admin, BrowserUser, audit, page_of
from ..models import AuditEntry, BlockEntry, Certificate, Institution, User, UserSession, Verification, now
from ..services.textmatch import compact, fold_serial
from .auth import Email, user_json

router = APIRouter(prefix="/api", tags=["administration"])


# --- institutions ----------------------------------------------------------------------------------


class InstitutionIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    code: str = Field(pattern=r"^[A-Z0-9]{2,16}$")
    aliases: list[str] = Field(default_factory=list, max_length=20)
    location: str = Field(default="", max_length=200)
    contact_email: str = Field(default="", max_length=200)
    complete_from_year: int | None = Field(default=None, ge=1900, le=2100)


class InstitutionUpdate(InstitutionIn):
    status: Literal["active", "suspended"]


def institution_json(i: Institution) -> dict:
    return {
        "id": i.id,
        "name": i.name,
        "code": i.code,
        "aliases": i.aliases,
        "location": i.location,
        "contact_email": i.contact_email,
        "complete_from_year": i.complete_from_year,
        "status": i.status,
        "public_key": i.public_key,
        "created_at": i.created_at,
    }


def _clean(body: InstitutionIn) -> dict:
    values = body.model_dump()
    values["name"] = " ".join(body.name.split())
    values["aliases"] = [a for a in dict.fromkeys(" ".join(a.split())[:200] for a in body.aliases) if len(compact(a)) >= 5]
    return values


def _commit_unique(db, message: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, message) from exc


@router.get("/public/institutions")
def public_institutions(db: DB):
    query = select(Institution).where(Institution.status == "active").order_by(Institution.name)
    return [
        {"id": i.id, "name": i.name, "code": i.code, "location": i.location, "public_key": i.public_key}
        for i in db.scalars(query)
    ]


@router.get("/admin/institutions")
def list_institutions(_: Admin, db: DB):
    counts = dict(db.execute(select(Certificate.institution_id, func.count()).group_by(Certificate.institution_id)).all())
    rows = db.scalars(select(Institution).order_by(Institution.name))
    return [institution_json(i) | {"certificates": counts.get(i.id, 0)} for i in rows]


@router.post("/admin/institutions", status_code=201)
def create_institution(body: InstitutionIn, request: Request, admin: Admin, db: DB):
    public, private = crypto.new_keypair()
    institution = Institution(**_clean(body), public_key=public, private_key_enc=private)
    db.add(institution)
    audit(db, request, admin, "institution.added", institution.name)
    _commit_unique(db, "An institution with this name or code already exists.")
    return institution_json(institution)


@router.put("/admin/institutions/{institution_id}")
def update_institution(institution_id: str, body: InstitutionUpdate, request: Request, admin: Admin, db: DB):
    institution = db.get(Institution, institution_id)
    if institution is None:
        raise HTTPException(404, "Institution not found.")
    if body.code != institution.code and institution.ledger_seq:
        raise HTTPException(409, "The code is printed inside issued QR codes, so it can't change any more.")
    before = institution.status
    for key, value in _clean(body).items():
        setattr(institution, key, value)
    detail = "" if before == body.status else f"status: {before} to {body.status}"
    audit(db, request, admin, "institution.updated", institution.name, detail, institution.id)
    _commit_unique(db, "An institution with this name or code already exists.")
    return institution_json(institution)


# --- people ----------------------------------------------------------------------------------------


class UserIn(BaseModel):
    email: Email
    name: str = Field(min_length=2, max_length=120)
    role: Literal["admin", "registrar", "verifier"]
    organisation: str = Field(default="", max_length=200)
    institution_id: str | None = None


class UserUpdate(BaseModel):
    role: Literal["admin", "registrar", "verifier"]
    status: Literal["active", "disabled"]
    institution_id: str | None = None


def _check_institution(db, role: str, institution_id: str | None) -> str | None:
    if role != "registrar":
        return None
    if not institution_id or db.get(Institution, institution_id) is None:
        raise HTTPException(422, "Choose the institution this registrar works for.")
    return institution_id


def _reset_link(user: User) -> str:
    token = secrets.token_urlsafe(32)
    user.reset_hash, user.reset_expires = crypto.sha256(token), now() + timedelta(hours=48)
    return f"{get_settings().base_url}/set-password#{token}"


@router.get("/admin/users")
def list_users(
    _: Admin,
    db: DB,
    q: Annotated[str, Query(max_length=100)] = "",
    status: Annotated[str, Query(pattern="^(pending|active|disabled|)$")] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    query = select(User)
    if status:
        query = query.where(User.status == status)
    if q.strip():
        columns = (User.email, User.name, User.organisation)
        query = query.where(or_(*(c.icontains(q.strip(), autoescape=True) for c in columns)))
    items, total = page_of(db, query.order_by(User.created_at.desc()), page, size)
    return {"items": [user_json(u) for u in items], "total": total, "page": page, "size": size}


@router.post("/admin/users", status_code=201)
def create_user(body: UserIn, request: Request, admin: Admin, db: DB):
    user = User(
        email=body.email,
        name=body.name.strip(),
        role=body.role,
        organisation=body.organisation.strip(),
        institution_id=_check_institution(db, body.role, body.institution_id),
        status="active",
    )
    db.add(user)
    link = _reset_link(user)
    audit(db, request, admin, "user.added", user.email, user.role)
    _commit_unique(db, "Someone with this email already has an account.")
    return {"user": user_json(user), "link": link}


@router.put("/admin/users/{user_id}")
def update_user(user_id: str, body: UserUpdate, request: Request, admin: Admin, db: DB):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    if user.id == admin.id:
        raise HTTPException(409, "You can't change your own role or disable yourself.")
    detail = f"{user.role}/{user.status} to {body.role}/{body.status}"
    user.institution_id = _check_institution(db, body.role, body.institution_id)
    user.role, user.status = body.role, body.status
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    audit(db, request, admin, "user.updated", user.email, detail)
    db.commit()
    db.refresh(user)
    return user_json(user)


@router.post("/admin/users/{user_id}/reset-link")
def reset_link(user_id: str, request: Request, admin: Admin, db: DB):
    user = db.get(User, user_id)
    if user is None or user.status != "active":
        raise HTTPException(404, "Only active accounts can get a password link.")
    link = _reset_link(user)
    audit(db, request, admin, "user.reset_link", user.email)
    db.commit()
    return {"link": link}


@router.delete("/admin/users/{user_id}", status_code=204)
def reject_request(user_id: str, request: Request, admin: Admin, db: DB):
    """Only for requests that were never approved. Accounts with history are disabled, not deleted."""
    user = db.get(User, user_id)
    if user is None or user.status != "pending":
        raise HTTPException(409, "Only pending requests can be rejected. Disable the account instead.")
    audit(db, request, admin, "access.rejected", user.email, user.organisation)
    db.delete(user)
    db.commit()


# --- blocklist ---------------------------------------------------------------------------------------


class BlockIn(BaseModel):
    kind: Literal["file", "serial", "issuer"]
    value: str = Field(min_length=3, max_length=200)
    institution_id: str | None = None
    reason: str = Field(min_length=5, max_length=1000)


def _can_block(user: User) -> None:
    if user.role not in ("admin", "registrar"):
        raise HTTPException(403, "Only administrators and institutions can manage the blocklist.")


@router.get("/blocklist")
def list_blocks(user: BrowserUser, db: DB):
    _can_block(user)
    query = select(BlockEntry).order_by(BlockEntry.created_at.desc()).limit(500)
    if user.role == "registrar":
        query = query.where(BlockEntry.institution_id == user.institution_id)
    names = dict(db.execute(select(Institution.id, Institution.name)).all())
    return [
        {
            "id": b.id,
            "kind": b.kind,
            "label": b.label,
            "reason": b.reason,
            "added_by": b.added_by,
            "institution": names.get(b.institution_id),
            "created_at": b.created_at,
        }
        for b in db.scalars(query)
    ]


@router.post("/blocklist", status_code=201)
def add_block(body: BlockIn, request: Request, user: BrowserUser, db: DB):
    _can_block(user)
    if user.role == "registrar":
        if body.kind == "issuer":
            raise HTTPException(403, "Only administrators can list an issuer as unrecognised.")
        body.institution_id = user.institution_id
    value = " ".join(body.value.split())
    if body.kind == "file":
        key = value.lower()
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise HTTPException(422, "Enter the file's 64-character SHA-256 fingerprint, shown on its verification result.")
    elif body.kind == "serial":
        key = fold_serial(value)
        if not body.institution_id or db.get(Institution, body.institution_id) is None:
            raise HTTPException(422, "Choose which institution's number this is.")
    else:
        key, body.institution_id = compact(value), None
        if any(compact(n) == key for i in db.scalars(select(Institution)) for n in [i.name, *i.aliases]):
            raise HTTPException(409, "This is a registered institution. Suspend it instead.")
    exists = select(BlockEntry.id).where(BlockEntry.kind == body.kind, BlockEntry.key == key)
    if body.kind == "serial":
        exists = exists.where(BlockEntry.institution_id == body.institution_id)
    if db.scalar(exists):
        raise HTTPException(409, "Already on the blocklist.")
    entry = BlockEntry(
        kind=body.kind, key=key, label=value, reason=body.reason.strip(), added_by=user.email, institution_id=body.institution_id
    )
    db.add(entry)
    audit(db, request, user, "blocklist.added", value, f"{body.kind}: {body.reason}", body.institution_id)
    db.commit()
    return {"id": entry.id}


@router.delete("/blocklist/{entry_id}", status_code=204)
def remove_block(entry_id: str, request: Request, user: BrowserUser, db: DB):
    _can_block(user)
    entry = db.get(BlockEntry, entry_id)
    if entry is None or (user.role == "registrar" and entry.institution_id != user.institution_id):
        raise HTTPException(404, "Entry not found.")
    audit(db, request, user, "blocklist.removed", entry.label, entry.kind, entry.institution_id)
    db.delete(entry)
    db.commit()


# --- insight -----------------------------------------------------------------------------------------

VERDICTS = ("authentic", "mismatch", "revoked", "not_on_record", "needs_review", "unverifiable")


@router.get("/insights")
def insights(user: BrowserUser, db: DB, days: Annotated[int, Query(ge=7, le=365)] = 30):
    """Admins see the platform, registrars their institution, verifiers their own checks."""
    since = now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    V = Verification
    scope = [V.created_at >= since]
    if user.role == "registrar":
        scope.append(V.institution_id == user.institution_id)
    elif user.role == "verifier":
        scope.append(V.user_id == user.id)

    rows = db.execute(select(V.created_at, V.verdict).where(*scope)).all()
    daily: dict[str, Counter] = defaultdict(Counter)
    for at, verdict in rows:
        daily[at.date().isoformat()][verdict] += 1
    calendar = [(since + timedelta(days=i)).date().isoformat() for i in range(days)]

    reviews = select(func.count()).select_from(V).where(V.review_status == "open")
    if user.role == "registrar":
        reviews = reviews.where(V.institution_id == user.institution_id)
    elif user.role == "verifier":
        reviews = reviews.where(V.user_id == user.id)

    result = {
        "days": days,
        "totals": {v: sum(day[v] for day in daily.values()) for v in VERDICTS},
        "daily": [{"date": d} | {v: daily[d][v] for v in VERDICTS} for d in calendar],
        "open_reviews": db.scalar(reviews),
        "reused_numbers": [],
        "mismatched_fields": [],
        "pending_users": db.scalar(select(func.count()).select_from(User).where(User.status == "pending"))
        if user.role == "admin"
        else 0,
    }
    if user.role == "verifier":
        return result

    failed = db.execute(
        select(V.serial_fold, V.institution_id, V.file_hash, V.checks).where(*scope, V.verdict == "mismatch")
    ).all()
    fields: Counter = Counter()
    copies: dict[tuple, set] = defaultdict(set)
    for fold, institution_id, file_hash, checks in failed:
        fields.update(c["id"] for c in checks if c["status"] == "fail" and c["id"] != "status")
        if fold and institution_id:
            copies[(institution_id, fold)].add(file_hash)
    result["mismatched_fields"] = [{"field": k, "count": n} for k, n in fields.most_common(8)]
    worst = sorted(((k, len(v)) for k, v in copies.items() if len(v) > 1), key=lambda x: -x[1])[:8]
    for (institution_id, fold), count in worst:
        cert = db.scalar(select(Certificate).where(Certificate.institution_id == institution_id, Certificate.serial_fold == fold))
        if cert:
            item = {"serial": cert.serial, "institution": cert.institution.name, "forged_copies": count}
            result["reused_numbers"].append(item)
    return result


@router.get("/audit")
def audit_log(
    user: BrowserUser,
    db: DB,
    q: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    query = select(AuditEntry)
    if user.role == "registrar":
        # Verifiers' identities stay private even when they check this institution's certificates.
        query = query.where(AuditEntry.institution_id == user.institution_id, AuditEntry.action != "review.requested")
    elif user.role != "admin":
        raise HTTPException(403, "Only administrators and institutions can read the activity log.")
    if q.strip():
        columns = (AuditEntry.actor, AuditEntry.action, AuditEntry.target)
        query = query.where(or_(*(c.icontains(q.strip(), autoescape=True) for c in columns)))
    items, total = page_of(db, query.order_by(AuditEntry.id.desc()), page, size)
    rows = [
        {"id": a.id, "at": a.at, "actor": a.actor, "action": a.action, "target": a.target, "detail": a.detail, "ip": a.ip}
        for a in items
    ]
    return {"items": rows, "total": total, "page": page, "size": size}
