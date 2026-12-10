"""Vendor-side use cases: apply, view and edit the store, resubmit after a rejection.

Each public function is one transaction it commits itself. Uniqueness (one profile
per user, one vendor per GST number) is left to the database's UNIQUE indexes:
checking first and inserting second would still let two simultaneous requests
through, while the index lets exactly one win. Its IntegrityError becomes a 409.
"""

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.models import User, UserRole, Vendor, VendorStatus
from app.repositories import user_repository, vendor_repository
from app.schemas.vendor import VendorApplyRequest, VendorResubmitRequest, VendorUpdateRequest


# ---------------------------------------------------------------- errors
def vendor_profile_not_found() -> AppError:
    return AppError(
        "VENDOR_PROFILE_NOT_FOUND", "No vendor profile for this account", status.HTTP_404_NOT_FOUND
    )


def _already_exists() -> AppError:
    return AppError(
        "VENDOR_ALREADY_EXISTS",
        "This account already has a vendor application",
        status.HTTP_409_CONFLICT,
    )


def _gst_taken() -> AppError:
    return AppError(
        "GST_NUMBER_TAKEN",
        "This GST number is already registered to another vendor",
        status.HTTP_409_CONFLICT,
    )


def invalid_transition(current: VendorStatus, action: str) -> AppError:
    return AppError(
        "INVALID_STATUS_TRANSITION",
        f"Cannot {action}: the application is {current.value}",
        status.HTTP_409_CONFLICT,
    )


async def _conflict_from(session: AsyncSession, exc: IntegrityError) -> AppError:
    """Roll back and translate a UNIQUE violation into the matching 409."""
    await session.rollback()
    message = str(exc.orig)
    if "uq_vendors_gst_number" in message:
        return _gst_taken()
    if "uq_vendors_user_id" in message:
        return _already_exists()
    raise exc  # anything else is a bug, not a client error: let it become a 500


# ---------------------------------------------------------------- use cases
async def get_my_vendor(session: AsyncSession, user: User) -> Vendor:
    assert user.id is not None
    vendor = await vendor_repository.get_by_user_id(session, user.id)
    if vendor is None:
        raise vendor_profile_not_found()
    return vendor


async def apply(session: AsyncSession, user: User, data: VendorApplyRequest) -> Vendor:
    """Create a PENDING application and make the user a VENDOR, in one transaction:
    either both happen or neither does."""
    if user.role == UserRole.ADMIN:
        raise AppError(
            "FORBIDDEN_ROLE", "Admin accounts cannot apply to be vendors", status.HTTP_403_FORBIDDEN
        )
    if user.role == UserRole.VENDOR:
        raise _already_exists()
    assert user.id is not None

    try:
        vendor = await vendor_repository.add(
            session,
            Vendor(
                user_id=user.id,
                shop_name=data.shop_name,
                business_address=data.business_address,
                gst_number=data.gst_number,
                status=VendorStatus.PENDING,  # never taken from the request
            ),
        )
    except IntegrityError as exc:
        raise await _conflict_from(session, exc) from None

    # Conditional on the role still being CUSTOMER. A concurrent application of the
    # same user would already have failed on uq_vendors_user_id above, so this is a
    # second line of defence, e.g. against an admin changing the role meanwhile.
    if not await user_repository.promote_to_vendor(session, user.id):
        await session.rollback()
        raise _already_exists()

    assert vendor.id is not None
    await vendor_repository.add_history(
        session, vendor.id, None, VendorStatus.PENDING, changed_by=user.id
    )
    await session.commit()
    return vendor


async def update_my_vendor(session: AsyncSession, user: User, data: VendorUpdateRequest) -> Vendor:
    """Edit store details in any status. Editing an approved store keeps the approval
    (a compliance re-review would be a separate workflow)."""
    vendor = await get_my_vendor(session, user)
    try:
        vendor = await vendor_repository.update_fields(
            session, vendor, data.model_dump(exclude_unset=True)
        )
    except IntegrityError as exc:
        raise await _conflict_from(session, exc) from None
    await session.commit()
    return vendor


async def resubmit(session: AsyncSession, user: User, data: VendorResubmitRequest | None) -> Vendor:
    """REJECTED -> PENDING, with optional corrections, in one transaction.

    The status change goes first, as one conditional UPDATE: if two resubmissions
    race, the second waits for the first's row lock, then finds the status is no
    longer REJECTED and changes nothing.
    """
    assert user.id is not None
    vendor_id = await vendor_repository.resubmit(session, user.id)
    if vendor_id is None:
        vendor = await get_my_vendor(session, user)  # 404 if there is no profile
        raise invalid_transition(vendor.status, "resubmit")

    vendor = await get_my_vendor(session, user)
    await session.refresh(vendor)  # the UPDATE above bypassed the ORM copy
    changes = data.model_dump(exclude_unset=True) if data else {}
    try:
        if changes:
            vendor = await vendor_repository.update_fields(session, vendor, changes)
        await vendor_repository.add_history(
            session, vendor_id, VendorStatus.REJECTED, VendorStatus.PENDING, changed_by=user.id
        )
    except IntegrityError as exc:
        raise await _conflict_from(session, exc) from None  # status change undone too
    await session.commit()
    await session.refresh(vendor)
    return vendor
