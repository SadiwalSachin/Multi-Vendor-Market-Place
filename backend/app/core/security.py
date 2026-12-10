"""Passwords (Argon2id), access tokens (JWT) and one-time random tokens (SHA-256)."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import status

from app.core.config import settings
from app.core.errors import AppError

# ---------------------------------------------------------------- passwords
# argon2-cffi defaults to Argon2id with the RFC 9106 "low memory" parameters.
_hasher = PasswordHasher()

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def hash_password(password: str) -> str:
    """Salted Argon2id hash in PHC format ($argon2id$v=19$m=...,t=...,p=...$salt$hash)."""
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """True when the stored hash used older parameters; rehash after a successful login."""
    return _hasher.check_needs_rehash(password_hash)


_dummy_hash: str | None = None


def verify_dummy_password(password: str) -> None:
    """Spend the same time as a real check when the email is unknown.

    Without it, "unknown email" answers in ~1 ms and "wrong password" in ~50 ms,
    and that difference reveals which emails have accounts.
    """
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _hasher.hash(secrets.token_urlsafe(16))
    verify_password(_dummy_hash, password)


def check_password_policy(password: str, email: str) -> None:
    """NIST SP 800-63B style: length matters, composition rules do not.

    Raises AppError(WEAK_PASSWORD). The "differs from current password" rule needs
    the stored hash, so the services check it separately.
    """
    if len(password) < PASSWORD_MIN_LENGTH:
        raise AppError(
            "WEAK_PASSWORD",
            f"Password must be at least {PASSWORD_MIN_LENGTH} characters long",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        raise AppError(
            "WEAK_PASSWORD",
            f"Password must be at most {PASSWORD_MAX_LENGTH} characters long",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    local_part = email.split("@", 1)[0].lower()
    if len(local_part) >= 3 and local_part in password.lower():
        raise AppError(
            "WEAK_PASSWORD",
            "Password must not contain your email address",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


def normalize_email(email: str) -> str:
    """The one place emails are normalised, so lookups and the UNIQUE index agree."""
    return email.strip().lower()


# ---------------------------------------------------------------- access tokens (JWT)
ACCESS_TOKEN_TYPE = "access"


def create_access_token(user_id: int, now: datetime | None = None) -> str:
    """Short-lived signed JWT. Holds only the user id: role and status are read from
    the database on every request, so they are never trusted from the token.

    ``jti`` gives every token a unique id. Nothing checks it yet (access tokens simply
    expire), but it is what a future denylist or audit log would key on.
    """
    issued_at = now or datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "type": ACCESS_TOKEN_TYPE,
        "iat": issued_at,
        "exp": issued_at + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(
        payload, settings.JWT_SECRET_KEY.get_secret_value(), algorithm=settings.JWT_ALGORITHM
    )


def decode_access_token(token: str) -> int:
    """Return the user id, or raise AppError(INVALID_TOKEN, 401). Never leaks why."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY.get_secret_value(),
            algorithms=[settings.JWT_ALGORITHM],  # pinned: blocks "alg": "none" tricks
            options={"require": ["exp", "iat", "sub", "type", "jti"]},
        )
        if payload["type"] != ACCESS_TOKEN_TYPE:
            raise jwt.InvalidTokenError("wrong token type")
        return int(payload["sub"])
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise AppError(
            "INVALID_TOKEN",
            "Invalid or expired access token",
            status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


# ---------------------------------------------------------------- opaque one-time tokens
def generate_token() -> str:
    """256 bits from the OS CSPRNG, URL-safe (refresh, verification and reset tokens)."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """SHA-256 hex (64 chars). Fast and deterministic is right for high-entropy random
    tokens: it allows lookup by hash. Passwords use Argon2id instead."""
    return hashlib.sha256(raw_token.encode()).hexdigest()
