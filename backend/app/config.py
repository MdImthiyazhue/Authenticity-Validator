"""Runtime configuration, read from environment variables prefixed with AV_ (or a .env file)."""

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AV_", env_file=BACKEND_DIR / ".env", extra="ignore")

    env: str = "development"  # development | production | test
    data_dir: Path = PROJECT_DIR / "data"
    database_url: str = ""
    # Encrypts institution signing keys and stored uploads. Losing it makes both unrecoverable.
    master_key: str = ""
    # Printed inside QR codes, so it must be the address verifiers will actually reach.
    base_url: str = "http://localhost:8000"
    frontend_dist: Path = PROJECT_DIR / "frontend" / "dist"

    session_hours: int = 12
    max_upload_mb: int = 15
    max_pages: int = 5
    retention_days: int = 90
    public_verification: bool = True
    public_verifications_per_hour: int = 20
    ocr_concurrency: int = 2

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @model_validator(mode="after")
    def _fill_defaults(self):
        self.data_dir = self.data_dir.resolve()
        self.base_url = self.base_url.rstrip("/")
        if not self.database_url:
            self.database_url = f"sqlite:///{(self.data_dir / 'validator.db').as_posix()}"
        if self.is_production:
            if len(self.master_key) < 32:
                raise ValueError("AV_MASTER_KEY must be set to at least 32 characters in production")
            if not self.base_url.startswith("https://"):
                raise ValueError("AV_BASE_URL must be an https:// address in production")
        return self

    def resolve_master_key(self) -> str:
        """In development a key is generated once and kept beside the database."""
        if self.master_key:
            return self.master_key
        self.data_dir.mkdir(parents=True, exist_ok=True)
        key_file = self.data_dir / "master.key"
        if not key_file.exists():
            key_file.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        return key_file.read_text(encoding="utf-8").strip()


@lru_cache
def get_settings() -> Settings:
    return Settings()
