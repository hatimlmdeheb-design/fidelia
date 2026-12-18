import base64
import hashlib
import hmac
import json
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

_ph = PasswordHasher()  # Argon2id with library defaults (RFC 9106 low-memory profile)
_DUMMY_HASH = _ph.hash("timing-equaliser")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-ish time: always runs one Argon2 verification."""
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _ph.check_needs_rehash(password_hash)


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _key(purpose: str) -> bytes:
    """Derive a purpose-specific key so one leaked signature type can't be replayed as another."""
    return hmac.new(settings.SECRET_KEY.encode(), purpose.encode(), hashlib.sha256).digest()


def sign(purpose: str, message: str, length: int = 16) -> str:
    mac = hmac.new(_key(purpose), message.encode(), hashlib.sha256).digest()[:length]
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def verify_signature(purpose: str, message: str, signature: str, length: int = 16) -> bool:
    return hmac.compare_digest(sign(purpose, message, length), signature)


# ---- encryption of integration secrets at rest
def _fernet() -> Fernet:
    return Fernet(settings.ENCRYPTION_KEY.encode())


def encrypt_json(data: dict) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt_json(token: str | None) -> dict:
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except InvalidToken as exc:  # wrong key or tampered data: surface it, never silently ignore
        raise RuntimeError("Cannot decrypt integration secrets (ENCRYPTION_KEY mismatch?)") from exc


PASSWORD_MIN_LENGTH = 10


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < PASSWORD_MIN_LENGTH:
        problems.append(f"Debe tener al menos {PASSWORD_MIN_LENGTH} caracteres")
    if password.lower() == password or password.upper() == password:
        problems.append("Combina mayúsculas y minúsculas")
    if not any(c.isdigit() for c in password):
        problems.append("Incluye al menos un número")
    return problems
