"""Encryption, dashboard auth tokens, upload validation, log redaction."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings

ALLOWED_RESUME_EXT = {".pdf", ".docx", ".txt", ".md", ".markdown", ".tex"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7


class SecurityConfigError(RuntimeError):
    pass


# ---------- Encryption of secrets at rest (OAuth tokens, provider keys) ----------
def _fernet() -> Fernet:
    key = get_settings().app_encryption_key
    if not key:
        raise SecurityConfigError("APP_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode())
    except Exception as exc:  # invalid key format
        raise SecurityConfigError("APP_ENCRYPTION_KEY is not a valid Fernet key") from exc


def encryption_configured() -> bool:
    try:
        _fernet()
        return True
    except SecurityConfigError:
        return False


def encrypt_secret(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise SecurityConfigError("Stored secret cannot be decrypted with the current key") from exc


# ---------- Dashboard auth (single user, signed expiring token) ----------
def _sign(payload: str) -> str:
    secret = get_settings().secret_key
    if not secret:
        raise SecurityConfigError("SECRET_KEY is not configured")
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def verify_password(candidate: str) -> bool:
    expected = get_settings().admin_password
    if not expected:
        return False  # never allow login when no password is configured
    return hmac.compare_digest(candidate.encode(), expected.encode())


def issue_token(now: float | None = None) -> str:
    exp = int((now or time.time()) + TOKEN_TTL_SECONDS)
    payload = f"admin:{exp}"
    sig = _sign(payload)
    return base64.urlsafe_b64encode(f"{payload}:{sig}".encode()).decode()


def verify_token(token: str, now: float | None = None) -> bool:
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        user, exp, sig = raw.split(":")
        if user != "admin":
            return False
        if int(exp) < (now or time.time()):
            return False
        return hmac.compare_digest(sig, _sign(f"{user}:{exp}"))
    except Exception:
        return False


# ---------- Upload / path safety ----------
def safe_filename(name: str) -> str:
    base = Path(name).name  # drop any directory components
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return base or "resume"


def validate_upload(filename: str, content: bytes) -> str:
    """Returns the sanitized filename or raises ValueError."""
    clean = safe_filename(filename)
    ext = Path(clean).suffix.lower()
    if ext not in ALLOWED_RESUME_EXT:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_RESUME_EXT)}")
    if len(content) == 0:
        raise ValueError("File is empty")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds 10 MB limit")
    if ext == ".pdf" and not content.startswith(b"%PDF"):
        raise ValueError("File does not look like a PDF")
    if ext == ".docx" and not content.startswith(b"PK"):
        raise ValueError("File does not look like a DOCX")
    return clean


def unique_path(directory: Path, filename: str) -> Path:
    """Never overwrite: append a numeric suffix if the name exists."""
    target = directory / filename
    stem, suffix, n = target.stem, target.suffix, 1
    while target.exists():
        target = directory / f"{stem}-{n}{suffix}"
        n += 1
    return target


def is_within(base: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


# ---------- Log redaction ----------
_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization)(['\"]?\s*[:=]\s*['\"]?)([^\s'\",}]+)"),
    re.compile(r"(?i)bearer\s+[a-z0-9._-]{8,}"),
    re.compile(r"\bya29\.[A-Za-z0-9._-]+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{10,}"),
]


def redact(text: str) -> str:
    out = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    for pat in _SECRET_PATTERNS[1:]:
        out = pat.sub("[REDACTED]", out)
    return out


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:
            pass
        return True
