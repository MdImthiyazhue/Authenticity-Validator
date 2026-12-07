import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .config import get_settings
from .db import SessionLocal
from .routers import admin, auth, registry, verifications

log = logging.getLogger("validator")
settings = get_settings()


async def _daily_cleanup():
    while True:
        try:
            with SessionLocal() as db:
                removed = await asyncio.to_thread(verifications.purge_expired, db)
            if removed:
                log.info("Deleted stored pages of %d expired verifications", removed)
        except Exception:
            log.exception("Cleanup failed; it will run again tomorrow")
        await asyncio.sleep(24 * 3600)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.resolve_master_key()
    task = asyncio.create_task(_daily_cleanup())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(
    title="Authenticity Validator",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
for module in (auth, registry, verifications, admin):
    app.include_router(module.router)

CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


@app.middleware("http")
async def guard(request: Request, call_next):
    length = request.headers.get("content-length", "0")
    if length.isdigit() and int(length) > (settings.max_upload_mb + 1) * 1024 * 1024:
        return JSONResponse({"detail": f"The file is larger than {settings.max_upload_mb} MB."}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path != "/api/docs":  # the API explorer loads its assets from a CDN
        response.headers["Content-Security-Policy"] = CSP
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.exception_handler(RequestValidationError)
async def readable_errors(_: Request, exc: RequestValidationError):
    """One sentence a person can act on, in the same shape as every other error."""
    first = exc.errors()[0]
    place = [str(p) for p in first["loc"] if p not in ("body", "query", "path")]
    label = " ".join(place).replace("_", " ").capitalize()
    message = first["msg"].removeprefix("Value error, ")
    return JSONResponse({"detail": f"{label}: {message}" if label else message}, 422)


@app.get("/api/health", tags=["system"])
def health():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.get("/api/public/config", tags=["system"])
def public_config():
    return {
        "public_verification": settings.public_verification,
        "max_upload_mb": settings.max_upload_mb,
        "retention_days": settings.retention_days,
    }


dist = settings.frontend_dist
if (dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def web_app(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        file = (dist / path).resolve()
        if path and file.is_file() and file.is_relative_to(dist.resolve()):
            return FileResponse(file)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
