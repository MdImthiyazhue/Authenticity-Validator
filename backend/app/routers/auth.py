import re
import secrets
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import delete, select

from .. import crypto
from ..config import get_settings
from ..deps import COOKIE, DB, BrowserUser, audit, client_ip, limiter
from ..models import ApiKey, User, UserSession, now

router = APIRouter(prefix="/api/auth", tags=["accounts"])


def _email(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise ValueError("Enter a valid email address")
    return value


def _password(value: str) -> str:
    if len(set(value)) < 5:
        raise ValueError("Choose a less repetitive password")
    return value


Email = Annotated[str, Field(max_length=200), AfterValidator(_email)]
NewPassword = Annotated[str, Field(min_length=12, max_length=200), AfterValidator(_password)]


class Login(BaseModel):
    email: Email
    password: str = Field(max_length=200)


class AccessRequest(BaseModel):
    kind: Literal["verifier", "registrar"]
    name: str = Field(min_length=2, max_length=120)
    email: Email
    password: NewPassword
    organisation: str = Field(min_length=2, max_length=200)
    reason: str = Field(default="", max_length=1000)


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: NewPassword


class PasswordReset(BaseModel):
    token: str = Field(max_length=200)
    password: NewPassword


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def user_json(user: User) -> dict:
    inst = user.institution
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "status": user.status,
        "organisation": user.organisation,
        "reason": user.reason,
        "institution": {"id": inst.id, "name": inst.name, "code": inst.code} if inst else None,
        "created_at": user.created_at,
        "last_login": user.last_login,
    }


@router.post("/login")
def login(body: Login, request: Request, response: Response, db: DB):
    limiter.hit(f"login:{client_ip(request)}", 30, 900)
    limiter.hit(f"login:{client_ip(request)}:{body.email}", 6, 900)
    user = db.scalar(select(User).where(User.email == body.email))
    if not crypto.check_password(user.password_hash if user else None, body.password):
        audit(db, request, body.email, "login.failed")
        db.commit()
        raise HTTPException(401, "Email or password is incorrect.")
    if user.status == "pending":
        raise HTTPException(403, "Your access request hasn't been approved yet.")
    if user.status != "active":
        raise HTTPException(403, "This account has been disabled. Contact the platform administrator.")
    token = secrets.token_urlsafe(32)
    hours = get_settings().session_hours
    db.execute(delete(UserSession).where(UserSession.expires_at < now()))
    db.add(UserSession(token_hash=crypto.sha256(token), user_id=user.id, expires_at=now() + timedelta(hours=hours)))
    user.last_login = now()
    audit(db, request, user, "login")
    db.commit()
    secure = get_settings().base_url.startswith("https://")
    response.set_cookie(COOKIE, token, max_age=hours * 3600, httponly=True, samesite="lax", secure=secure)
    return user_json(user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: DB):
    if token := request.cookies.get(COOKIE):
        db.execute(delete(UserSession).where(UserSession.token_hash == crypto.sha256(token)))
        db.commit()
    response.delete_cookie(COOKIE)


@router.get("/me")
def me(user: BrowserUser):
    return user_json(user)


@router.post("/request-access", status_code=202)
def request_access(body: AccessRequest, request: Request, db: DB):
    limiter.hit(f"signup:{client_ip(request)}", 5, 3600)
    # Same reply and same work either way, so this can't be used to discover who has an account.
    password_hash = crypto.hash_password(body.password)
    if db.scalar(select(User.id).where(User.email == body.email)) is None:
        user = User(
            email=body.email,
            name=body.name.strip(),
            role=body.kind,
            organisation=body.organisation.strip(),
            reason=body.reason.strip(),
            password_hash=password_hash,
            status="pending",
        )
        db.add(user)
        audit(db, request, body.email, "access.requested", body.organisation, body.kind)
        db.commit()
    return {"message": "Request received. An administrator will review it."}


@router.post("/password", status_code=204)
def change_password(body: PasswordChange, request: Request, user: BrowserUser, db: DB):
    limiter.hit(f"password:{user.id}", 6, 900)
    if not crypto.check_password(user.password_hash, body.current):
        raise HTTPException(400, "Your current password is incorrect.")
    user.password_hash = crypto.hash_password(body.new)
    here = crypto.sha256(request.cookies.get(COOKIE, ""))
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.token_hash != here))
    audit(db, request, user, "password.changed")
    db.commit()


@router.post("/reset", status_code=204)
def reset_password(body: PasswordReset, request: Request, db: DB):
    """Completes a one-time link created by an administrator, for new accounts and forgotten passwords."""
    limiter.hit(f"reset:{client_ip(request)}", 10, 3600)
    user = db.scalar(select(User).where(User.reset_hash == crypto.sha256(body.token)))
    if user is None or user.reset_expires is None or user.reset_expires < now() or user.status != "active":
        raise HTTPException(400, "This link has expired or was already used. Ask the administrator for a new one.")
    user.password_hash = crypto.hash_password(body.password)
    user.reset_hash = user.reset_expires = None
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    audit(db, request, user, "password.reset")
    db.commit()


def key_json(key: ApiKey) -> dict:
    return {"id": key.id, "name": key.name, "prefix": key.prefix, "created_at": key.created_at, "last_used": key.last_used}


@router.get("/keys")
def list_keys(user: BrowserUser, db: DB):
    query = select(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked.is_(False)).order_by(ApiKey.created_at.desc())
    return [key_json(k) for k in db.scalars(query)]


@router.post("/keys", status_code=201)
def create_key(body: NewKey, request: Request, user: BrowserUser, db: DB):
    if len(list_keys(user, db)) >= 10:
        raise HTTPException(409, "You already have 10 keys. Revoke one first.")
    secret = f"av_{secrets.token_urlsafe(32)}"
    key = ApiKey(user_id=user.id, name=body.name.strip(), prefix=secret[:9], key_hash=crypto.sha256(secret))
    db.add(key)
    audit(db, request, user, "apikey.created", body.name)
    db.commit()
    return key_json(key) | {"secret": secret}


@router.delete("/keys/{key_id}", status_code=204)
def revoke_key(key_id: str, request: Request, user: BrowserUser, db: DB):
    key = db.get(ApiKey, key_id)
    if key is None or key.user_id != user.id:
        raise HTTPException(404, "Key not found.")
    key.revoked = True
    audit(db, request, user, "apikey.revoked", key.name)
    db.commit()
