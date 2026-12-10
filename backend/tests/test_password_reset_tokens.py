"""password_reset_tokens: hash lookup, single use, constraints and cascade on user delete."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import PasswordResetToken, User


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _in(minutes: int) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


async def _user(session: AsyncSession) -> User:
    user = User(name="Meera", email="meera@example.com", password_hash="x")
    session.add(user)
    await session.flush()
    return user


async def _assert_violates(session: AsyncSession, obj: object, constraint: str) -> None:
    session.add(obj)
    with pytest.raises(IntegrityError) as exc_info:
        await session.flush()
    assert constraint in str(exc_info.value)
    await session.rollback()


async def _consume(session: AsyncSession, raw: str) -> int | None:
    """Atomically mark a valid token used; returns its user_id, or None if not valid.

    One conditional UPDATE does check-and-consume together, so two concurrent
    requests with the same link cannot both succeed.
    """
    stmt = (
        update(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == _hash(raw),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > func.now(),
        )
        .values(used_at=func.now())
        .returning(PasswordResetToken.user_id)
    )
    return (await session.exec(stmt)).scalar_one_or_none()  # type: ignore[call-overload]


async def test_token_can_be_used_only_once(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    raw = secrets.token_urlsafe(32)  # goes into the emailed reset link
    db_session.add(PasswordResetToken(user_id=user.id, token_hash=_hash(raw), expires_at=_in(30)))
    await db_session.flush()

    assert await _consume(db_session, raw) == user.id  # first use succeeds
    assert await _consume(db_session, raw) is None  # replaying the link fails
    assert await _consume(db_session, "made-up-token") is None


async def test_expired_token_cannot_be_used(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    token = PasswordResetToken(user_id=user.id, token_hash=_hash("old"), expires_at=_in(30))
    db_session.add(token)
    await db_session.flush()
    # Simulate time passing: created_at = now() is fixed for this transaction,
    # so move both timestamps back instead of breaking the expiry CHECK.
    await db_session.exec(  # type: ignore[call-overload]
        update(PasswordResetToken)
        .where(PasswordResetToken.id == token.id)
        .values(
            created_at=func.now() - timedelta(hours=2),
            expires_at=func.now() - timedelta(hours=1),
        )
    )
    assert await _consume(db_session, "old") is None


async def test_duplicate_token_hash_rejected(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    other = User(name="Other", email="other@example.com", password_hash="x")
    db_session.add(other)
    db_session.add(PasswordResetToken(user_id=user.id, token_hash=_hash("a"), expires_at=_in(30)))
    await db_session.flush()
    # A different user, so only the hash uniqueness (not one-unused-per-user) applies.
    await _assert_violates(
        db_session,
        PasswordResetToken(user_id=other.id, token_hash=_hash("a"), expires_at=_in(30)),
        "uq_password_reset_tokens_token_hash",
    )


async def test_only_one_unused_token_per_user(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    db_session.add(PasswordResetToken(user_id=user.id, token_hash=_hash("e"), expires_at=_in(30)))
    await db_session.flush()
    await _assert_violates(
        db_session,
        PasswordResetToken(user_id=user.id, token_hash=_hash("f"), expires_at=_in(30)),
        "uq_password_reset_tokens_user_id_unused",
    )


async def test_used_tokens_do_not_block_a_new_one(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    raw = "g"
    db_session.add(PasswordResetToken(user_id=user.id, token_hash=_hash(raw), expires_at=_in(30)))
    await db_session.flush()
    assert await _consume(db_session, raw) == user.id  # first token is now used
    # The partial index only covers used_at IS NULL, so a fresh token is allowed.
    db_session.add(PasswordResetToken(user_id=user.id, token_hash=_hash("h"), expires_at=_in(30)))
    await db_session.flush()


async def test_expiry_must_be_after_creation(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _assert_violates(
        db_session,
        PasswordResetToken(user_id=user.id, token_hash=_hash("b"), expires_at=_in(-5)),
        "ck_password_reset_tokens_expires_after_created",
    )


async def test_used_at_cannot_precede_creation(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _assert_violates(
        db_session,
        PasswordResetToken(
            user_id=user.id, token_hash=_hash("c"), expires_at=_in(30), used_at=_in(-60)
        ),
        "ck_password_reset_tokens_used_after_created",
    )


async def test_tokens_deleted_with_their_user(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    db_session.add(PasswordResetToken(user_id=user.id, token_hash=_hash("d"), expires_at=_in(30)))
    await db_session.flush()

    await db_session.exec(delete(User).where(User.id == user.id))  # type: ignore[call-overload]
    remaining = await db_session.exec(
        select(func.count())
        .select_from(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id)
    )
    assert remaining.one() == 0
