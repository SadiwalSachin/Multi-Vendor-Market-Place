"""Queries on the one-time token tables. Atomic consumption lives here.

Never commits: the service decides the transaction boundary.
"""

from datetime import datetime

from sqlalchemy import delete, func, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import EmailVerificationToken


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
