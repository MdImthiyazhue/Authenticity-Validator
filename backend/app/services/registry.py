"""The only place certificate records are written. Every change is sealed into the ledger."""

import json
from datetime import date

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import crypto
from ..models import Certificate, Institution, LedgerEntry, now
from .textmatch import compact, fold_name, fold_serial

GENESIS = "0" * 64
TOKEN_CONTEXT = "av-certificate-v1"  # noqa: S105 - a label, not a secret
LEDGER_CONTEXT = "av-ledger-v1"


def record_hash(cert: Certificate) -> str:
    return crypto.sha256(
        crypto.canonical(
            {
                "id": cert.id,
                "institution": cert.institution_id,
                "serial": cert.serial,
                "holder": cert.holder_name,
                "roll": cert.roll_number,
                "course": cert.course,
                "grade": cert.grade,
                "year": cert.award_year,
                "date": cert.issue_date.isoformat() if cert.issue_date else None,
                "status": cert.status,
                "revoked_reason": cert.revoked_reason,
            }
        )
    )


def _entry_body(e: LedgerEntry) -> bytes:
    return crypto.canonical(
        [e.institution_id, e.seq, e.certificate_id, e.action, e.record_hash, e.previous_hash, e.actor, e.note, e.at]
    )


def _append(db: Session, institution: Institution, items: list[tuple[Certificate, str, str]], actor: str) -> None:
    # Writing to the institution row first takes the write lock, so two registrars can't fork the chain.
    db.execute(
        update(Institution)
        .where(Institution.id == institution.id)
        .values(ledger_seq=Institution.ledger_seq + len(items))
        .execution_options(synchronize_session=False)
    )
    db.refresh(institution, ["ledger_seq", "ledger_head"])
    seq, head = institution.ledger_seq - len(items), institution.ledger_head
    at = now().isoformat(timespec="seconds")
    for cert, action, note in items:
        seq += 1
        entry = LedgerEntry(
            institution_id=institution.id,
            seq=seq,
            certificate_id=cert.id,
            action=action,
            record_hash=record_hash(cert),
            previous_hash=head,
            actor=actor,
            note=note,
            at=at,
        )
        body = _entry_body(entry)
        entry.entry_hash = head = crypto.sha256(body)
        entry.signature = crypto.sign(institution.private_key_enc, LEDGER_CONTEXT, body)
        db.add(entry)
    institution.ledger_head = head


def set_fields(cert: Certificate, values: dict) -> None:
    for name in ("serial", "holder_name", "roll_number", "course", "grade", "award_year", "issue_date"):
        if name in values:
            setattr(cert, name, values[name])
    cert.serial_key = compact(cert.serial)
    cert.serial_fold = fold_serial(cert.serial)
    cert.holder_key = fold_name(cert.holder_name)


def add_records(
    db: Session, institution: Institution, rows: list[dict], actor: str, batch_id: str | None = None
) -> list[Certificate]:
    from ..models import new_id

    certs = []
    for row in rows:
        cert = Certificate(
            id=new_id(),
            institution_id=institution.id,
            status="active",
            revoked_reason="",
            batch_id=batch_id,
            roll_number="",
            grade="",
            issue_date=None,
        )
        set_fields(cert, row)
        certs.append(cert)
    db.add_all(certs)
    db.flush()
    if certs:
        _append(db, institution, [(c, "add", "") for c in certs], actor)
    return certs


def amend(db: Session, cert: Certificate, values: dict, reason: str, actor: str) -> None:
    set_fields(cert, values)
    db.flush()
    _append(db, cert.institution, [(cert, "amend", reason)], actor)


def revoke(db: Session, cert: Certificate, reason: str, actor: str) -> None:
    cert.status, cert.revoked_reason = "revoked", reason
    db.flush()
    _append(db, cert.institution, [(cert, "revoke", reason)], actor)


def reinstate(db: Session, cert: Certificate, reason: str, actor: str) -> None:
    cert.status, cert.revoked_reason = "active", ""
    db.flush()
    _append(db, cert.institution, [(cert, "reinstate", reason)], actor)


def record_intact(db: Session, cert: Certificate) -> bool:
    """Does the row still say what the institution last signed?"""
    entry = db.scalar(select(LedgerEntry).where(LedgerEntry.certificate_id == cert.id).order_by(LedgerEntry.seq.desc()).limit(1))
    if entry is None or entry.record_hash != record_hash(cert):
        return False
    body = _entry_body(entry)
    return entry.entry_hash == crypto.sha256(body) and crypto.signature_valid(
        cert.institution.public_key, LEDGER_CONTEXT, body, entry.signature
    )


def audit_ledger(db: Session, institution: Institution, saved_seal: str = "") -> dict:
    """Walk the whole chain and compare the registry against it.

    Someone holding both the database and the master key could re-sign a rewritten history.
    A seal kept elsewhere exposes that, because the new history never passes through it.
    """
    problems: list[str] = []
    head, expected_seq, latest = GENESIS, 0, {}
    seal_found = not saved_seal
    entries = db.scalars(
        select(LedgerEntry).where(LedgerEntry.institution_id == institution.id).order_by(LedgerEntry.seq)
    ).yield_per(1000)
    for entry in entries:
        expected_seq += 1
        body = _entry_body(entry)
        if entry.seq != expected_seq or entry.previous_hash != head:
            problems.append(f"Entry {entry.seq}: the chain is broken; an earlier entry was removed or reordered.")
        if entry.entry_hash != crypto.sha256(body):
            problems.append(f"Entry {entry.seq}: contents changed after it was sealed.")
        elif not crypto.signature_valid(institution.public_key, LEDGER_CONTEXT, body, entry.signature):
            problems.append(f"Entry {entry.seq}: signature is not valid for this institution.")
        head, expected_seq = entry.entry_hash, entry.seq
        seal_found = seal_found or head == saved_seal
        latest[entry.certificate_id] = entry.record_hash
    if head != institution.ledger_head or expected_seq != institution.ledger_seq:
        problems.append("The most recent entries are missing.")
    if not seal_found:
        problems.append("The saved seal isn't part of this history, so the history has been rewritten since.")
    seen = 0
    for cert in db.scalars(select(Certificate).where(Certificate.institution_id == institution.id)).yield_per(1000):
        seen += 1
        if cert.id not in latest:
            problems.append(f"Record {cert.serial} was added outside the application.")
        elif latest[cert.id] != record_hash(cert):
            problems.append(f"Record {cert.serial} was changed outside the application.")
    if seen < len(latest):
        problems.append(f"{len(latest) - seen} record(s) were deleted outside the application.")
    return {
        "ok": not problems,
        "entries": expected_seq,
        "records": seen,
        "head": head,
        "problems": problems[:50],
        "checked_at": now().isoformat(),
    }


# --- QR tokens ------------------------------------------------------------------------------------


def make_token(institution: Institution, cert: Certificate) -> str:
    payload = {"i": institution.code, "s": cert.serial, "n": cert.holder_name, "c": cert.course, "y": cert.award_year}
    if cert.grade:
        payload["g"] = cert.grade
    if cert.roll_number:
        payload["r"] = cert.roll_number
    if cert.issue_date:
        payload["d"] = cert.issue_date.isoformat()
    body = crypto.canonical(payload)
    return f"AV1.{crypto.b64(body)}.{crypto.sign(institution.private_key_enc, TOKEN_CONTEXT, body)}"


def read_token(db: Session, token: str) -> tuple[dict | None, Institution | None, bool]:
    """Returns (payload, institution, signature is valid)."""
    try:
        version, body64, signature = token.split(".")
        body = crypto.unb64(body64)
        payload = json.loads(body)
        if version != "AV1" or not isinstance(payload, dict):
            return None, None, False
    except ValueError:
        return None, None, False
    institution = db.scalar(select(Institution).where(Institution.code == str(payload.get("i"))))
    if institution is None:
        return payload, None, False
    return payload, institution, crypto.signature_valid(institution.public_key, TOKEN_CONTEXT, body, signature)


def parse_iso(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None
