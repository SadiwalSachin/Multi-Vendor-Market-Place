"""Queries on the token tables (verification, refresh, reset). Atomic consumption is here.

Never commits: the service decides the transaction boundary.
"""

import uuid
from datetime import datetime

from sqlalchemy import delete, func, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import EmailVerificationToken, PasswordResetToken, RefreshToken


async def delete_unused_verification_tokens(session: AsyncSession, user_id: int) -> None:
    """Invalidate older links before issuing a new one (the partial unique index
    allows only one unused token per user)."""
    await session.exec(  # type: ignore[call-overload]
        delete(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user_id,
            EmailVerificationToken.used_at.is_(None),
        )
    )


async def add_verification_token(
    session: AsyncSession, user_id: int, token_hash: str, expires_at: datetime
) -> None:
    session.add(
        EmailVerificationToken(user_id=user_id, token_hash=token_hash, expires_at=expires_at)
    )
    await session.flush()


async def get_verification_token(
    session: AsyncSession, token_hash: str
) -> EmailVerificationToken | None:
    stmt = select(EmailVerificationToken).where(EmailVerificationToken.token_hash == token_hash)
    return (await session.exec(stmt)).first()


async def consume_verification_token(session: AsyncSession, token_hash: str) -> int | None:
    """Mark a valid token used and return its user_id, or None if wrong/expired/used.

    One conditional UPDATE checks and consumes together: under concurrency Postgres
    locks the row, so only one request can get it back.
    """
    stmt = (
        update(EmailVerificationToken)
        .where(
            EmailVerificationToken.token_hash == token_hash,
            EmailVerificationToken.used_at.is_(None),
            EmailVerificationToken.expires_at > func.now(),
        )
        .values(used_at=func.now())
        .returning(EmailVerificationToken.user_id)
    )
    return (await session.exec(stmt)).scalar_one_or_none()  # type: ignore[call-overload]


# ---------------------------------------------------------------- refresh tokens
async def add_refresh_token(
    session: AsyncSession,
    user_id: int,
    token_hash: str,
    family_id: uuid.UUID,
    expires_at: datetime,
) -> None:
    session.add(
        RefreshToken(
            user_id=user_id,
            token_hash=token_hash,
            token_family_id=family_id,
            expires_at=expires_at,
        )
    )
    await session.flush()


async def revoke_active_refresh_token(
    session: AsyncSession, token_hash: str
) -> tuple[int, uuid.UUID] | None:
    """Revoke a usable token and return (user_id, family_id), or None if the token is
    unknown, expired or already revoked. Atomic, like the verification consume: of two
    simultaneous calls with the same token, only one gets a row back."""
    stmt = (
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > func.now(),
        )
        .values(revoked_at=func.now())
        .returning(RefreshToken.user_id, RefreshToken.token_family_id)
    )
    row = (await session.exec(stmt)).one_or_none()  # type: ignore[call-overload]
    return (row[0], row[1]) if row else None


async def get_refresh_token(session: AsyncSession, token_hash: str) -> RefreshToken | None:
    stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    return (await session.exec(stmt)).first()


async def revoke_refresh_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    await session.exec(  # type: ignore[call-overload]
        update(RefreshToken)
        .where(RefreshToken.token_family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )


async def revoke_all_refresh_tokens(session: AsyncSession, user_id: int) -> None:
    """Log out every device (used by password reset and change in M4)."""
    await session.exec(  # type: ignore[call-overload]
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )


# ---------------------------------------------------------------- password reset tokens
async def delete_unused_reset_tokens(session: AsyncSession, user_id: int) -> None:
    """Old reset links stop working when a new one is requested or the password changes."""
    await session.exec(  # type: ignore[call-overload]
        delete(PasswordResetToken).where(
            PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None)
        )
    )


async def add_reset_token(
    session: AsyncSession, user_id: int, token_hash: str, expires_at: datetime
) -> None:
    session.add(PasswordResetToken(user_id=user_id, token_hash=token_hash, expires_at=expires_at))
    await session.flush()


async def consume_reset_token(session: AsyncSession, token_hash: str) -> int | None:
    """Mark a valid reset token used and return its user_id (atomic, single use)."""
    stmt = (
        update(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > func.now(),
        )
        .values(used_at=func.now())
        .returning(PasswordResetToken.user_id)
    )
    return (await session.exec(stmt)).scalar_one_or_none()  # type: ignore[call-overload]
