"""Queries on vendors and their application history. Never commits."""

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import Vendor


async def get_by_user_id(session: AsyncSession, user_id: int) -> Vendor | None:
    """A user's own vendor profile (vendors.user_id is UNIQUE, so at most one)."""
    return (await session.exec(select(Vendor).where(Vendor.user_id == user_id))).first()
