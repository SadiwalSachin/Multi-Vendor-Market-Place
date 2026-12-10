"""refresh_tokens: hash-only storage, uniqueness, expiry check and cascade on user delete."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import RefreshToken, User


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


async def _user(session: AsyncSession) -> User:
    user = User(name="Ravi", email="ravi@example.com", password_hash="x")
    session.add(user)
    await session.flush()
    return user


def _in(days: int) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)


async def _assert_violates(session: AsyncSession, obj: object, constraint: str) -> None:
    session.add(obj)
    with pytest.raises(IntegrityError) as exc_info:
        await session.flush()
    assert constraint in str(exc_info.value)
    await session.rollback()


async def test_token_is_found_by_hash_of_raw_value(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    raw = secrets.token_urlsafe(32)  # what the client would receive
    db_session.add(
        RefreshToken(
            token_family_id=uuid.uuid4(), user_id=user.id, token_hash=_hash(raw), expires_at=_in(7)
        )
    )
    await db_session.flush()

    # On /auth/refresh the server hashes what the client sends and looks that up.
    stmt = select(RefreshToken).where(
        RefreshToken.token_hash == _hash(raw), RefreshToken.revoked_at.is_(None)
    )
    token = (await db_session.exec(stmt)).one()
    assert token.user_id == user.id
    assert raw not in token.token_hash  # the raw value is never stored
    assert len(token.token_hash) == 64


async def test_duplicate_token_hash_rejected(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    db_session.add(
        RefreshToken(
            token_family_id=uuid.uuid4(), user_id=user.id, token_hash=_hash("a"), expires_at=_in(7)
        )
    )
    await db_session.flush()
    await _assert_violates(
        db_session,
        RefreshToken(
            token_family_id=uuid.uuid4(), user_id=user.id, token_hash=_hash("a"), expires_at=_in(7)
        ),
        "uq_refresh_tokens_token_hash",
    )


async def test_expiry_must_be_after_creation(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _assert_violates(
        db_session,
        RefreshToken(
            token_family_id=uuid.uuid4(), user_id=user.id, token_hash=_hash("b"), expires_at=_in(-1)
        ),
        "ck_refresh_tokens_expires_after_created",
    )


async def test_tokens_deleted_with_their_user(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    db_session.add_all(
        [
            RefreshToken(
                token_family_id=uuid.uuid4(),
                user_id=user.id,
                token_hash=_hash("laptop"),
                expires_at=_in(7),
            ),
            RefreshToken(
                token_family_id=uuid.uuid4(),
                user_id=user.id,
                token_hash=_hash("phone"),
                expires_at=_in(7),
            ),
        ]
    )
    await db_session.flush()

    # Core DELETE: Postgres' ON DELETE CASCADE removes the tokens.
    await db_session.exec(delete(User).where(User.id == user.id))  # type: ignore[call-overload]
    remaining = await db_session.exec(
        select(func.count()).select_from(RefreshToken).where(RefreshToken.user_id == user.id)
    )
    assert remaining.one() == 0
