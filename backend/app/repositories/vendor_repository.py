"""Queries on vendors and their application history. Never commits.

Status changes are single conditional UPDATEs (``... WHERE status = <expected>
RETURNING``): when two requests race, the second one's WHERE no longer matches once
the first commits, so exactly one transition happens.
"""

from sqlalchemy import update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import Vendor, VendorApplicationHistory, VendorStatus


async def get_by_user_id(session: AsyncSession, user_id: int) -> Vendor | None:
    """A user's own vendor profile (vendors.user_id is UNIQUE, so at most one)."""
    return (await session.exec(select(Vendor).where(Vendor.user_id == user_id))).first()


async def add(session: AsyncSession, vendor: Vendor) -> Vendor:
    session.add(vendor)
    await session.flush()  # UNIQUE (user_id, gst_number) and CHECKs fire here
    await session.refresh(vendor)  # server defaults: status, created_at, updated_at
    return vendor


async def update_fields(
    session: AsyncSession, vendor: Vendor, changes: dict[str, object]
) -> Vendor:
    """Apply already-validated store details. The caller decides which fields are allowed."""
    for field, value in changes.items():
        setattr(vendor, field, value)
    session.add(vendor)
    await session.flush()
    await session.refresh(vendor)  # updated_at from the database
    return vendor


async def resubmit(session: AsyncSession, user_id: int) -> int | None:
    """REJECTED -> PENDING for this user's application, clearing the current rejection
    (the history table keeps it). Returns the vendor id, or None if nothing matched."""
    stmt = (
        update(Vendor)
        .where(col(Vendor.user_id) == user_id, col(Vendor.status) == VendorStatus.REJECTED)
        .values(
            status=VendorStatus.PENDING,
            rejection_reason=None,
            rejected_by=None,
            rejected_at=None,
        )
        .returning(col(Vendor.id))
    )
    return (await session.exec(stmt)).scalar_one_or_none()  # type: ignore[call-overload]


async def add_history(
    session: AsyncSession,
    vendor_id: int,
    previous_status: VendorStatus | None,
    new_status: VendorStatus,
    changed_by: int,
    reason: str | None = None,
) -> None:
    session.add(
        VendorApplicationHistory(
            vendor_id=vendor_id,
            previous_status=previous_status,
            new_status=new_status,
            changed_by=changed_by,
            reason=reason,
        )
    )
    await session.flush()


async def history(session: AsyncSession, vendor_id: int) -> list[VendorApplicationHistory]:
    stmt = (
        select(VendorApplicationHistory)
        .where(VendorApplicationHistory.vendor_id == vendor_id)
        .order_by(col(VendorApplicationHistory.created_at), col(VendorApplicationHistory.id))
    )
    return list((await session.exec(stmt)).all())
