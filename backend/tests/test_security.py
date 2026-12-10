"""Unit tests for app.core.security: Argon2id, password policy, JWT and token helpers."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import (
    check_password_policy,
    create_access_token,
    decode_access_token,
    generate_token,
    hash_password,
    hash_token,
    normalize_email,
    password_needs_rehash,
    verify_dummy_password,
    verify_password,
)

SECRET = settings.JWT_SECRET_KEY.get_secret_value()


# ---------------------------------------------------------------- passwords
def test_password_hash_is_argon2id_and_salted() -> None:
    first, second = hash_password("correct horse"), hash_password("correct horse")
    assert first.startswith("$argon2id$")
    assert first != second  # random salt: same password, different hashes
    assert "correct horse" not in first


def test_verify_password() -> None:
    stored = hash_password("correct horse")
    assert verify_password(stored, "correct horse")
    assert not verify_password(stored, "wrong horse")
    assert not verify_password("not-a-hash", "correct horse")  # bad data -> False, no crash


def test_fresh_hash_needs_no_rehash() -> None:
    assert not password_needs_rehash(hash_password("correct horse"))


def test_dummy_verification_runs_without_error() -> None:
    verify_dummy_password("anything")


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("short", "at least 8"),
        ("x" * 129, "at most 128"),
        ("my-asha.k-password", "email"),
        ("ASHA.K2024!", "email"),  # case-insensitive
    ],
)
def test_password_policy_rejects(password: str, message: str) -> None:
    with pytest.raises(AppError) as exc_info:
        check_password_policy(password, "Asha.K@example.com")
    assert exc_info.value.code == "WEAK_PASSWORD"
    assert exc_info.value.status_code == 422
    assert message in exc_info.value.message


@pytest.mark.parametrize("password", ["correct horse battery", "12345678", "x" * 128])
def test_password_policy_accepts_length_without_composition_rules(password: str) -> None:
    check_password_policy(password, "asha@example.com")


def test_normalize_email() -> None:
    assert normalize_email("  Asha.K@Example.COM ") == "asha.k@example.com"


# ---------------------------------------------------------------- access tokens
def test_access_token_round_trip() -> None:
    token = create_access_token(42)
    assert decode_access_token(token) == 42
    claims = jwt.decode(token, SECRET, algorithms=[settings.JWT_ALGORITHM])
    assert set(claims) == {"sub", "type", "iat", "exp", "jti"}  # minimal: no email, no role
    assert claims["type"] == "access"


def test_every_access_token_has_a_unique_jti() -> None:
    now = datetime.now(UTC)
    first, second = (
        jwt.decode(create_access_token(1, now=now), SECRET, algorithms=[settings.JWT_ALGORITHM])
        for _ in range(2)
    )
    # Same user, same second: without jti the two tokens would be byte-identical.
    assert len(first["jti"]) == 32 and first["jti"] != second["jti"]


def test_access_token_lifetime_comes_from_settings() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    claims = jwt.decode(
        create_access_token(1, now=now), SECRET, algorithms=[settings.JWT_ALGORITHM]
    )
    assert claims["exp"] - claims["iat"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60


def _assert_invalid(token: str) -> None:
    with pytest.raises(AppError) as exc_info:
        decode_access_token(token)
    assert exc_info.value.code == "INVALID_TOKEN"
    assert exc_info.value.status_code == 401
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_expired_access_token_rejected() -> None:
    _assert_invalid(create_access_token(1, now=datetime.now(UTC) - timedelta(hours=1)))


def test_tampered_access_token_rejected() -> None:
    token = create_access_token(1)
    _assert_invalid(token[:-2] + ("AA" if not token.endswith("AA") else "BB"))


def test_token_signed_with_other_key_rejected() -> None:
    now = datetime.now(UTC)
    forged = jwt.encode(
        {"sub": "1", "type": "access", "iat": now, "exp": now + timedelta(minutes=5), "jti": "x"},
        "attacker-secret-that-is-long-enough-for-hs256",
        algorithm="HS256",
    )
    _assert_invalid(forged)


def test_unsigned_alg_none_token_rejected() -> None:
    now = datetime.now(UTC)
    unsigned = jwt.encode(
        {"sub": "1", "type": "access", "iat": now, "exp": now + timedelta(minutes=5), "jti": "x"},
        key=None,
        algorithm="none",
    )
    _assert_invalid(unsigned)


def test_wrong_token_type_rejected() -> None:
    now = datetime.now(UTC)
    other = jwt.encode(
        {"sub": "1", "type": "refresh", "iat": now, "exp": now + timedelta(minutes=5), "jti": "x"},
        SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    _assert_invalid(other)


def test_missing_claim_rejected() -> None:
    now = datetime.now(UTC)
    no_type = jwt.encode(
        {"sub": "1", "iat": now, "exp": now + timedelta(minutes=5), "jti": "x"},
        SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    _assert_invalid(no_type)


def test_token_without_jti_rejected() -> None:
    now = datetime.now(UTC)
    no_jti = jwt.encode(
        {"sub": "1", "type": "access", "iat": now, "exp": now + timedelta(minutes=5)},
        SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    _assert_invalid(no_jti)


def test_garbage_token_rejected() -> None:
    _assert_invalid("not.a.jwt")


# ---------------------------------------------------------------- opaque tokens
def test_generate_token_is_random_and_url_safe() -> None:
    tokens = {generate_token() for _ in range(100)}
    assert len(tokens) == 100
    assert all(len(t) == 43 and "+" not in t and "/" not in t for t in tokens)


def test_hash_token_is_deterministic_sha256_hex() -> None:
    assert hash_token("abc") == hash_token("abc")
    assert hash_token("abc") != hash_token("abd")
    assert len(hash_token("abc")) == 64
    assert hash_token("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
