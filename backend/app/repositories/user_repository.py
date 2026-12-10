"""Queries on the users table. Never commits: the service owns the transaction."""

from sqlalchemy import update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import User


async def get_by_email(session: AsyncSession, email: str) -> User | None:
    """``email`` must already be normalised (see core.security.normalize_email)."""
    return (await session.exec(select(User).where(User.email == email))).first()


async def get_by_id(session: AsyncSession, user_id: int) -> User | None:
    return await session.get(User, user_id)


async def add(session: AsyncSession, user: User) -> User:
    session.add(user)
    await session.flush()  # sends the INSERT: assigns id, fires UNIQUE/CHECK constraints
    await session.refresh(user)  # loads server defaults (created_at, is_email_verified, ...)
    return user


async def mark_email_verified(session: AsyncSession, user_id: int) -> None:
    await session.exec(  # type: ignore[call-overload]
        update(User).where(User.id == user_id).values(is_email_verified=True)
    )


async def set_password_hash(session: AsyncSession, user_id: int, password_hash: str) -> None:
    await session.exec(  # type: ignore[call-overload]
        update(User).where(User.id == user_id).values(password_hash=password_hash)
    )


async def update_fields(session: AsyncSession, user: User, changes: dict[str, object]) -> User:
    """Apply already-validated changes. The caller decides which fields are allowed."""
    for field, value in changes.items():
        setattr(user, field, value)
    session.add(user)
    await session.flush()  # fires the phone CHECK now, inside the transaction
    await session.refresh(user)  # picks up updated_at from the database
    return user
