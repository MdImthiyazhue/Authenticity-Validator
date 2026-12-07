"""Keys, signatures and encryption at rest."""

import base64
import hashlib
import json
import secrets
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import get_settings

_passwords = PasswordHasher()
# Verified against when no such user exists, so response time doesn't reveal which emails are registered.
_DUMMY_HASH = _passwords.hash(secrets.token_hex(16))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def hash_password(password: str) -> str:
    return _passwords.hash(password)


def check_password(stored: str | None, password: str) -> bool:
    try:
        return _passwords.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


@lru_cache
def _cipher(purpose: str) -> AESGCM:
    key = HKDF(hashes.SHA256(), 32, salt=b"authenticity-validator", info=purpose.encode()).derive(
        get_settings().resolve_master_key().encode()
    )
    return AESGCM(key)


def encrypt(data: bytes, purpose: str) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + _cipher(purpose).encrypt(nonce, data, None)


def decrypt(data: bytes, purpose: str) -> bytes:
    try:
        return _cipher(purpose).decrypt(data[:12], data[12:], None)
    except InvalidTag as exc:
        raise RuntimeError("Stored data can't be decrypted. AV_MASTER_KEY has changed or the data is corrupt.") from exc


def new_keypair() -> tuple[str, str]:
    """Returns (public key, encrypted private key)."""
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return b64(public), b64(encrypt(raw, "signing-keys"))


def sign(private_key_enc: str, context: str, message: bytes) -> str:
    """`context` keeps a signature made for one purpose from being replayed as another."""
    raw = decrypt(unb64(private_key_enc), "signing-keys")
    return b64(Ed25519PrivateKey.from_private_bytes(raw).sign(context.encode() + b"\0" + message))


def signature_valid(public_key: str, context: str, message: bytes, signature: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(unb64(public_key)).verify(unb64(signature), context.encode() + b"\0" + message)
        return True
    except (InvalidSignature, ValueError):
        return False
