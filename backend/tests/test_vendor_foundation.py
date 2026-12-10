"""Vendor milestone V1: schema rules, application history, vendor dependencies, admin CLI."""

from collections.abc import Iterator

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlmodel.ext.asyncio.session import AsyncSession

from app import cli
from app.core.dependencies import require_approved_vendor
from app.core.errors import AppError
from app.core.security import verify_password
from app.models import User, UserRole, Vendor, VendorApplicationHistory, VendorStatus

GSTIN = "27AAPFU0939F1ZV"


async def _users(session: AsyncSession) -> tuple[User, User]:
    owner = User(name="Ravi", email="ravi@example.com", password_hash="x", role=UserRole.VENDOR)
    admin = User(name="Admin", email="boss@example.com", password_hash="x", role=UserRole.ADMIN)
    session.add_all([owner, admin])
    await session.flush()
    return owner, admin


async def _pending(session: AsyncSession, owner: User, **fields: object) -> Vendor:
    vendor = Vendor(user_id=owner.id, shop_name="Ravi Traders", business_address="Pune", **fields)
    session.add(vendor)
    await session.flush()
    return vendor


async def _violates(session: AsyncSession, constraint: str) -> None:
    with pytest.raises(IntegrityError) as exc_info:
        await session.flush()
    assert constraint in str(exc_info.value)
    await session.rollback()


# ---------------------------------------------------------------- vendors constraints
async def test_new_vendor_defaults_to_pending_without_review_metadata(
    db_session: AsyncSession,
) -> None:
    owner, _ = await _users(db_session)
    vendor = await _pending(db_session, owner, gst_number=GSTIN)
    await db_session.refresh(vendor)
    assert vendor.status == VendorStatus.PENDING
    assert vendor.approved_by is vendor.approved_at is vendor.rejected_by is None
    assert vendor.rejection_reason is None


@pytest.mark.parametrize("gst", ["27aapfu0939f1zv", "27AAPFU0939F1Z", "ABCDEFGHIJKLMNO", ""])
async def test_gstin_format_is_enforced_by_the_database(db_session: AsyncSession, gst: str) -> None:
    owner, _ = await _users(db_session)
    db_session.add(Vendor(user_id=owner.id, shop_name="S", business_address="A", gst_number=gst))
    await _violates(db_session, "ck_vendors_gstin_format")


async def test_gst_number_is_unique_but_many_vendors_may_have_none(
    db_session: AsyncSession,
) -> None:
    owner, admin = await _users(db_session)
    other = User(name="O", email="o@example.com", password_hash="x", role=UserRole.VENDOR)
    third = User(name="T", email="t@example.com", password_hash="x", role=UserRole.VENDOR)
    db_session.add_all([other, third])
    await db_session.flush()
    await _pending(db_session, owner)  # NULL GST
    await _pending(db_session, other)  # NULL GST again: allowed
    await db_session.exec(  # type: ignore[call-overload]
        text("UPDATE vendors SET gst_number = :g WHERE user_id = :u").bindparams(
            g=GSTIN, u=owner.id
        )
    )
    db_session.add(Vendor(user_id=third.id, shop_name="S", business_address="A", gst_number=GSTIN))
    await _violates(db_session, "uq_vendors_gst_number")


@pytest.mark.parametrize(
    ("field", "constraint"),
    [("shop_name", "shop_name_not_blank"), ("business_address", "business_address_not_blank")],
)
async def test_blank_store_details_rejected(
    db_session: AsyncSession, field: str, constraint: str
) -> None:
    owner, _ = await _users(db_session)
    values = {"shop_name": "Shop", "business_address": "Addr", field: "   "}
    db_session.add(Vendor(user_id=owner.id, **values))
    await _violates(db_session, f"ck_vendors_{constraint}")


async def test_approved_status_needs_approver_and_time(db_session: AsyncSession) -> None:
    owner, admin = await _users(db_session)
    db_session.add(
        Vendor(user_id=owner.id, shop_name="S", business_address="A", status=VendorStatus.APPROVED)
    )
    await _violates(db_session, "ck_vendors_approval_metadata_matches_status")


async def test_approval_metadata_on_a_pending_vendor_rejected(db_session: AsyncSession) -> None:
    owner, admin = await _users(db_session)
    db_session.add(
        Vendor(
            user_id=owner.id,
            shop_name="S",
            business_address="A",
            approved_by=admin.id,
            approved_at=func.now(),  # still PENDING: metadata must not be there
        )
    )
    await _violates(db_session, "ck_vendors_approval_metadata_matches_status")


async def test_rejected_status_needs_reason_reviewer_and_time(db_session: AsyncSession) -> None:
    owner, admin = await _users(db_session)
    db_session.add(
        Vendor(
            user_id=owner.id,
            shop_name="S",
            business_address="A",
            status=VendorStatus.REJECTED,
            rejected_by=admin.id,
            rejected_at=func.now(),  # reason missing
        )
    )
    await _violates(db_session, "ck_vendors_rejection_metadata_matches_status")


async def test_consistent_approved_and_rejected_rows_are_accepted(
    db_session: AsyncSession,
) -> None:
    owner, admin = await _users(db_session)
    other = User(name="O", email="o@example.com", password_hash="x", role=UserRole.VENDOR)
    db_session.add(other)
    await db_session.flush()
    await _pending(
        db_session,
        owner,
        status=VendorStatus.APPROVED,
        approved_by=admin.id,
        approved_at=func.now(),
    )
    await _pending(
        db_session,
        other,
        status=VendorStatus.REJECTED,
        rejection_reason="Please add a valid business address",
        rejected_by=admin.id,
        rejected_at=func.now(),
    )


# ---------------------------------------------------------------- history
async def test_history_records_transitions_in_order(db_session: AsyncSession) -> None:
    owner, admin = await _users(db_session)
    vendor = await _pending(db_session, owner)
    db_session.add_all(
        [
            VendorApplicationHistory(
                vendor_id=vendor.id, new_status=VendorStatus.PENDING, changed_by=owner.id
            ),
            VendorApplicationHistory(
                vendor_id=vendor.id,
                previous_status=VendorStatus.PENDING,
                new_status=VendorStatus.REJECTED,
                reason="Missing GST",
                changed_by=admin.id,
            ),
        ]
    )
    await db_session.flush()
    loaded = (
        await db_session.exec(
            select(Vendor).where(Vendor.id == vendor.id).options(selectinload(Vendor.history))  # type: ignore[arg-type]
        )
    ).scalar_one()
    assert [(h.previous_status, h.new_status) for h in loaded.history] == [
        (None, VendorStatus.PENDING),
        (VendorStatus.PENDING, VendorStatus.REJECTED),
    ]


async def test_history_row_must_change_status(db_session: AsyncSession) -> None:
    owner, _ = await _users(db_session)
    vendor = await _pending(db_session, owner)
    db_session.add(
        VendorApplicationHistory(
            vendor_id=vendor.id,
            previous_status=VendorStatus.PENDING,
            new_status=VendorStatus.PENDING,
            changed_by=owner.id,
        )
    )
    await _violates(db_session, "ck_vendor_application_history_status_changes")


async def test_vendor_owner_relationship_uses_user_id(db_session: AsyncSession) -> None:
    """Three FKs point from vendors to users; the owner relationship must pick user_id."""
    owner, admin = await _users(db_session)
    await _pending(
        db_session,
        owner,
        status=VendorStatus.APPROVED,
        approved_by=admin.id,
        approved_at=func.now(),
    )
    loaded = (
        await db_session.exec(
            select(User).where(User.id == owner.id).options(selectinload(User.vendor))  # type: ignore[arg-type]
        )
    ).scalar_one()
    assert loaded.vendor is not None and loaded.vendor.user_id == owner.id


# ---------------------------------------------------------------- require_approved_vendor
@pytest.mark.parametrize(
    ("status", "expected"),
    [(VendorStatus.PENDING, "pending"), (VendorStatus.REJECTED, "rejected")],
)
async def test_require_approved_vendor_blocks_unapproved(
    db_session: AsyncSession, status: VendorStatus, expected: str
) -> None:
    owner, admin = await _users(db_session)
    extra: dict[str, object] = {}
    if status == VendorStatus.REJECTED:
        extra = {"rejection_reason": "Fix it", "rejected_by": admin.id, "rejected_at": func.now()}
    await _pending(db_session, owner, status=status, **extra)
    with pytest.raises(AppError) as exc:
        await require_approved_vendor(owner, db_session)
    assert exc.value.code == "VENDOR_NOT_APPROVED" and exc.value.status_code == 403
    assert expected in exc.value.message


async def test_require_approved_vendor_returns_the_profile(db_session: AsyncSession) -> None:
    owner, admin = await _users(db_session)
    vendor = await _pending(
        db_session,
        owner,
        status=VendorStatus.APPROVED,
        approved_by=admin.id,
        approved_at=func.now(),
    )
    assert await require_approved_vendor(owner, db_session) is vendor


async def test_require_approved_vendor_without_profile_is_404(db_session: AsyncSession) -> None:
    owner, _ = await _users(db_session)
    with pytest.raises(AppError) as exc:
        await require_approved_vendor(owner, db_session)
    assert exc.value.code == "VENDOR_PROFILE_NOT_FOUND" and exc.value.status_code == 404


# ---------------------------------------------------------------- CLI
PASSWORD = "a long admin passphrase"


async def test_create_admin_makes_verified_active_admin(db_session: AsyncSession) -> None:
    user = await cli.create_admin(db_session, "  Root@Example.com ", " Site Admin ", PASSWORD)
    assert user.email == "root@example.com" and user.name == "Site Admin"
    assert user.role == UserRole.ADMIN and user.is_active and user.is_email_verified
    assert user.password_hash.startswith("$argon2id$")
    assert verify_password(user.password_hash, PASSWORD)


async def test_create_admin_refuses_existing_email(db_session: AsyncSession) -> None:
    await cli.create_admin(db_session, "root@example.com", "A", PASSWORD)
    with pytest.raises(cli.CliError, match="already exists"):
        await cli.create_admin(db_session, "ROOT@example.com", "B", PASSWORD)


@pytest.mark.parametrize(
    ("name", "password", "message"),
    [
        ("Admin", "short", "at least 8"),
        ("Admin", "root-is-my-password", "email"),
        ("  ", PASSWORD, "Name"),
    ],
)
async def test_create_admin_validates_input(
    db_session: AsyncSession, name: str, password: str, message: str
) -> None:
    with pytest.raises(cli.CliError, match=message):
        await cli.create_admin(db_session, "root@example.com", name, password)


def test_password_prompt_must_match() -> None:
    answers: Iterator[str] = iter(["one passphrase", "another passphrase"])
    with pytest.raises(cli.CliError, match="do not match"):
        cli._read_password(lambda _prompt: next(answers))
    same = iter([PASSWORD, PASSWORD])
    assert cli._read_password(lambda _prompt: next(same)) == PASSWORD


def test_password_from_stdin_reads_one_line() -> None:
    import io

    assert cli._password_from_stdin(io.StringIO(PASSWORD + "\r\nignored\n")) == PASSWORD
    with pytest.raises(cli.CliError, match="No password"):
        cli._password_from_stdin(io.StringIO(""))


def test_cli_has_no_password_argument() -> None:
    """The password may only come from the prompt, never argv or shell history."""
    with pytest.raises(SystemExit):
        cli.main(["create-admin", "--email", "a@example.com", "--name", "A", "--password", "x"])
