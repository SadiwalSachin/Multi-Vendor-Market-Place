"""Migration 4: users auth/profile columns, email_verification_tokens, token families."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_token
from app.models import EmailVerificationToken, RefreshToken, User


async def _user(session: AsyncSession, **fields: object) -> User:
    user = User(name="Kiran", email="kiran@example.com", password_hash="x", **fields)
    session.add(user)
    await session.flush()
    await session.refresh(user)  # load server defaults
    return user


def _in(minutes: int) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


async def _assert_violates(session: AsyncSession, obj: object, constraint: str) -> None:
    session.add(obj)
    with pytest.raises(IntegrityError) as exc_info:
        await session.flush()
    assert constraint in str(exc_info.value)
    await session.rollback()


async def test_new_user_starts_unverified_with_empty_profile(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    assert user.is_email_verified is False
    assert user.is_active is True
    assert user.phone is None and user.default_shipping_address is None


@pytest.mark.parametrize("phone", ["+919876543210", "+14155552671"])
async def test_valid_e164_phone_accepted(db_session: AsyncSession, phone: str) -> None:
    user = await _user(db_session, phone=phone)
    assert user.phone == phone


@pytest.mark.parametrize("phone", ["9876543210", "+0123456789", "+91 98765 43210", "+91-98"])
async def test_invalid_phone_rejected(db_session: AsyncSession, phone: str) -> None:
    await _assert_violates(
        db_session,
        User(name="P", email="p@example.com", password_hash="x", phone=phone),
        "ck_users_phone_e164",
    )


async def test_only_one_unused_verification_token_per_user(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    db_session.add(
        EmailVerificationToken(user_id=user.id, token_hash=hash_token("v1"), expires_at=_in(60))
    )
    await db_session.flush()
    await _assert_violates(
        db_session,
        EmailVerificationToken(user_id=user.id, token_hash=hash_token("v2"), expires_at=_in(60)),
        "uq_email_verification_tokens_user_id_unused",
    )


async def test_verification_token_rules(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _assert_violates(
        db_session,
        EmailVerificationToken(user_id=user.id, token_hash=hash_token("x"), expires_at=_in(-1)),
        "ck_email_verification_tokens_expires_after_created",
    )


async def test_refresh_token_requires_a_family(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _assert_violates(
        db_session,
        RefreshToken(user_id=user.id, token_hash=hash_token("r"), expires_at=_in(60)),
        "token_family_id",
    )


async def test_rotated_tokens_share_a_family(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    family = uuid.uuid4()
    db_session.add_all(
        [
            RefreshToken(
                user_id=user.id,
                token_family_id=family,
                token_hash=hash_token(t),
                expires_at=_in(60),
            )
            for t in ("first", "second")
        ]
    )
    await db_session.flush()  # same family, different hashes: allowed
