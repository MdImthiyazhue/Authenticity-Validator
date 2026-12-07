"""Uploaded pages and specimens, encrypted on disk under random names."""

import re
import uuid
from pathlib import Path

from .. import crypto
from ..config import get_settings


def _path(key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("invalid storage key")
    return get_settings().data_dir / "files" / key[:2] / key


def save(data: bytes) -> str:
    key = uuid.uuid4().hex
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(crypto.encrypt(data, "files"))
    return key


def load(key: str) -> bytes | None:
    path = _path(key)
    return crypto.decrypt(path.read_bytes(), "files") if path.exists() else None


def delete(key: str) -> None:
    _path(key).unlink(missing_ok=True)
