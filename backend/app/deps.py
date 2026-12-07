"""Who is calling, what they may do, and how often."""

import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crypto
from .config import get_settings
from .db import get_db
from .models import ApiKey, AuditEntry, Institution, User, UserSession, now

COOKIE = "av_session"
DB = Annotated[Session, Depends(get_db)]


class RateLimiter:
    """Sliding window, held in memory. Run one process, or put a shared limiter in front."""

    def __init__(self):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, seconds: int) -> None:
        moment = time.monotonic()
        with self._lock:
            if len(self._hits) > 50_000:
                self._hits.clear()
            hits = self._hits[key]
            while hits and hits[0] <= moment - seconds:
                hits.popleft()
            if len(hits) >= limit:
                wait = int(hits[0] + seconds - moment) + 1
                minutes = max(1, round(wait / 60))
                raise HTTPException(
                    429,
                    f"Too many attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                    {"Retry-After": str(wait)},
                )
            hits.append(moment)

    def reset(self) -> None:
        self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _session_user(request: Request, db: Session) -> User | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    session = db.get(UserSession, crypto.sha256(token))
    if session is None or session.expires_at < now() or session.user.status != "active":
        return None
    # Other sites can make a browser send the cookie, but can't add this header.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "validator":
        raise HTTPException(403, "Request blocked: missing X-Requested-With header.")
    return session.user


def _api_key_user(request: Request, db: Session) -> User | None:
    supplied = request.headers.get("x-api-key")
    if not supplied:
        return None
    key = db.scalar(select(ApiKey).where(ApiKey.key_hash == crypto.sha256(supplied), ApiKey.revoked.is_(False)))
    if key is None or key.user.status != "active":
        raise HTTPException(401, "This API key is not valid.")
    limiter.hit(f"key:{key.id}", 600, 3600)
    if key.last_used is None or key.last_used < now() - timedelta(minutes=1):
        key.last_used = now()
        db.commit()
    request.state.channel = "api"
    return key.user


def optional_user(request: Request, db: DB) -> User | None:
    return _session_user(request, db)


def browser_user(user: Annotated[User | None, Depends(optional_user)]) -> User:
    """Signed in through the web app. Account and key management can't be driven by an API key."""
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return user


def any_user(request: Request, db: DB) -> User:
    user = _api_key_user(request, db) or _session_user(request, db)
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return user


def admin_user(user: Annotated[User, Depends(browser_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Only platform administrators can do this.")
    return user


BrowserUser = Annotated[User, Depends(browser_user)]
AnyUser = Annotated[User, Depends(any_user)]
Admin = Annotated[User, Depends(admin_user)]


def registry_institution(user: AnyUser, db: DB, institution_id: str | None = None) -> Institution:
    """The institution whose registry this request works on. Registrars are pinned to their own."""
    if user.role == "registrar":
        if user.institution is None or (institution_id and institution_id != user.institution_id):
            raise HTTPException(403, "You can only work with your own institution's records.")
        if user.institution.status != "active":
            raise HTTPException(403, "Your institution's access is suspended. Contact the platform administrator.")
        return user.institution
    if user.role == "admin":
        found = db.get(Institution, institution_id) if institution_id else None
        if found is None:
            raise HTTPException(422, "Choose an institution first.")
        return found
    raise HTTPException(403, "Only institutions can access registry records.")


RegistryInstitution = Annotated[Institution, Depends(registry_institution)]


def audit(db: Session, request: Request, actor: User | str, action: str, target: str = "", detail: str = "", institution_id=None):
    """Added to the caller's transaction, so the action and its trace are saved together or not at all."""
    if isinstance(actor, User):
        institution_id = institution_id or actor.institution_id
        actor = actor.email
    entry = AuditEntry(
        actor=actor,
        action=action,
        target=target[:200],
        detail=detail[:2000],
        ip=client_ip(request),
        institution_id=institution_id,
    )
    db.add(entry)


def read_upload(file: UploadFile) -> bytes:
    limit = get_settings().max_upload_mb
    data = file.file.read(limit * 1024 * 1024 + 1)
    if len(data) > limit * 1024 * 1024:
        raise HTTPException(413, f"The file is larger than {limit} MB.")
    return data


def page_of(db: Session, query, page: int, size: int) -> tuple[list, int]:
    from sqlalchemy import func

    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    return list(db.scalars(query.limit(size).offset((page - 1) * size))), total
