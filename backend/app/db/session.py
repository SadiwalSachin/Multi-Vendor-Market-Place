"""Async database engine, session factory and FastAPI session dependency."""

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DB_ECHO,
    # Keep bound values (password hashes, token hashes, emails) out of SQL logs and
    # out of error messages such as IntegrityError, which may end up in logs.
    hide_parameters=True,
    pool_pre_ping=True,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield one session per request; roll back if the request raises."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def check_db_connection() -> bool:
    """Return True if a simple `SELECT 1` succeeds."""
    async with AsyncSessionLocal() as session:
        result = await session.exec(text("SELECT 1"))  # type: ignore[call-overload]
        return result.scalar_one() == 1
