"""Vendor milestone V2: apply, view and edit the store, resubmit after rejection."""

import asyncio
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.db.session import AsyncSessionLocal
from app.models import User, UserRole, Vendor, VendorApplicationHistory, VendorStatus
from app.repositories import user_repository
from app.schemas.vendor import VendorApplyRequest
from app.services import vendor_service

BASE = "/api/v1/vendors"
GSTIN = "27AAPFU0939F1ZV"
OTHER_GSTIN = "29ABCDE1234F1Z5"
APPLICATION = {"shop_name": "Ravi Traders", "business_address": "12 MG Road, Pune"}


# ---------------------------------------------------------------- helpers
async def make_user(
    session: AsyncSession,
    email: str = "ravi@example.com",
    role: UserRole = UserRole.CUSTOMER,
    verified: bool = True,
    active: bool = True,
) -> User:
    user = User(
        name=email.split("@")[0].title(),
        email=email,
        password_hash="x",
        role=role,
        is_email_verified=verified,
        is_active=active,
    )
    session.add(user)
    # Commit, not just flush: in the test fixture a commit only releases a savepoint,
    # but it protects this setup from the rollback an API error triggers. (Everything
    # is still rolled back when the test ends.)
    await session.commit()
    return user


def bearer(user: User) -> dict[str, str]:
    assert user.id is not None
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


async def apply(api: AsyncClient, user: User, **overrides: object) -> dict:
    res = await api.post(f"{BASE}/apply", json={**APPLICATION, **overrides}, headers=bearer(user))
    assert res.status_code == 201, res.text
    return res.json()["vendor"]


async def reject(
    session: AsyncSession, vendor_id: int, reason: str = "GST certificate unreadable"
) -> User:
    """What the admin endpoint (V3) will do: PENDING -> REJECTED + a history row."""
    admin = await make_user(session, f"admin{vendor_id}@example.com", UserRole.ADMIN)
    await session.exec(  # type: ignore[call-overload]
        update(Vendor)
        .where(col(Vendor.id) == vendor_id)
        .values(
            status=VendorStatus.REJECTED,
            rejection_reason=reason,
            rejected_by=admin.id,
            rejected_at=datetime.now(UTC),
        )
    )
    session.add(
        VendorApplicationHistory(
            vendor_id=vendor_id,
            previous_status=VendorStatus.PENDING,
            new_status=VendorStatus.REJECTED,
            reason=reason,
            changed_by=admin.id,
        )
    )
    await session.commit()
    return admin


async def approve(session: AsyncSession, vendor_id: int) -> None:
    admin = await make_user(session, f"approver{vendor_id}@example.com", UserRole.ADMIN)
    await session.exec(  # type: ignore[call-overload]
        update(Vendor)
        .where(col(Vendor.id) == vendor_id)
        .values(status=VendorStatus.APPROVED, approved_by=admin.id, approved_at=datetime.now(UTC))
    )
    await session.commit()


async def history_of(session: AsyncSession, vendor_id: int) -> list[tuple]:
    rows = await session.exec(
        select(VendorApplicationHistory)
        .where(VendorApplicationHistory.vendor_id == vendor_id)
        .order_by(col(VendorApplicationHistory.id))
        .execution_options(populate_existing=True)
    )
    return [(h.previous_status, h.new_status, h.reason, h.changed_by) for h in rows.all()]


async def fresh_user(session: AsyncSession, user_id: int) -> User:
    stmt = select(User).where(User.id == user_id).execution_options(populate_existing=True)
    return (await session.exec(stmt)).one()


# ---------------------------------------------------------------- POST /vendors/apply
async def test_apply_creates_pending_application_and_makes_user_vendor(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user, gst_number=" 27aapfu0939f1zv ")
    assert vendor["status"] == "PENDING" and vendor["user_id"] == user.id
    assert vendor["gst_number"] == GSTIN  # trimmed and upper-cased
    assert vendor["rejection_reason"] is None and vendor["approved_at"] is None
    assert (await fresh_user(db_session, user.id)).role == UserRole.VENDOR  # type: ignore[arg-type]
    assert await history_of(db_session, vendor["id"]) == [
        (None, VendorStatus.PENDING, None, user.id)
    ]


async def test_apply_without_gst_is_allowed(api: AsyncClient, db_session: AsyncSession) -> None:
    vendor = await apply(api, await make_user(db_session))
    assert vendor["gst_number"] is None


async def test_apply_requires_authentication(api: AsyncClient) -> None:
    res = await api.post(f"{BASE}/apply", json=APPLICATION)
    assert res.status_code == 401 and res.json()["error"]["code"] == "NOT_AUTHENTICATED"


@pytest.mark.parametrize(
    ("user_kwargs", "status", "code"),
    [
        ({"verified": False}, 403, "EMAIL_NOT_VERIFIED"),
        ({"active": False}, 403, "ACCOUNT_INACTIVE"),
        ({"role": UserRole.ADMIN}, 403, "FORBIDDEN_ROLE"),
    ],
)
async def test_apply_refused_for_ineligible_accounts(
    api: AsyncClient, db_session: AsyncSession, user_kwargs: dict, status: int, code: str
) -> None:
    user = await make_user(db_session, **user_kwargs)
    user_id = user.id
    res = await api.post(f"{BASE}/apply", json=APPLICATION, headers=bearer(user))
    assert res.status_code == status and res.json()["error"]["code"] == code
    count = await db_session.exec(select(Vendor).where(Vendor.user_id == user_id))
    assert count.first() is None


async def test_second_application_is_409(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    await apply(api, user)
    res = await api.post(f"{BASE}/apply", json=APPLICATION, headers=bearer(user))
    assert res.status_code == 409 and res.json()["error"]["code"] == "VENDOR_ALREADY_EXISTS"


async def test_duplicate_gst_is_409_and_nothing_changes(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await apply(api, await make_user(db_session, "first@example.com"), gst_number=GSTIN)
    second = await make_user(db_session, "second@example.com")
    second_id = second.id  # the 409 rolls back, which expires loaded objects
    res = await api.post(
        f"{BASE}/apply", json={**APPLICATION, "gst_number": GSTIN}, headers=bearer(second)
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "GST_NUMBER_TAKEN"
    assert (await fresh_user(db_session, second_id)).role == UserRole.CUSTOMER  # type: ignore[arg-type]
    assert (
        await db_session.exec(select(Vendor).where(Vendor.user_id == second_id))
    ).first() is None


async def test_role_update_failure_rolls_back_the_vendor_row(
    api: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vendor row and role change are one transaction: if the second part fails,
    the first is undone."""

    async def role_already_changed(session: AsyncSession, user_id: int) -> bool:
        return False

    monkeypatch.setattr(user_repository, "promote_to_vendor", role_already_changed)
    user = await make_user(db_session)
    user_id = user.id
    res = await api.post(f"{BASE}/apply", json=APPLICATION, headers=bearer(user))
    assert res.status_code == 409
    assert (await db_session.exec(select(Vendor).where(Vendor.user_id == user_id))).first() is None


@pytest.mark.parametrize(
    "field", ["status", "user_id", "approved_by", "rejection_reason", "id", "created_at"]
)
async def test_apply_rejects_protected_fields(
    api: AsyncClient, db_session: AsyncSession, field: str
) -> None:
    user = await make_user(db_session)
    body = {**APPLICATION, field: "APPROVED" if field == "status" else 1}
    res = await api.post(f"{BASE}/apply", json=body, headers=bearer(user))
    assert res.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"business_address": "12 MG Road, Pune"},  # no shop name
        {**APPLICATION, "shop_name": " x "},  # too short after trimming
        {**APPLICATION, "business_address": "     "},
        {**APPLICATION, "gst_number": "27AAPFU0939F1Z"},  # 14 characters
        {**APPLICATION, "gst_number": "ABCDEFGHIJKLMNO"},
    ],
)
async def test_apply_validates_business_details(
    api: AsyncClient, db_session: AsyncSession, body: dict
) -> None:
    user = await make_user(db_session)
    res = await api.post(f"{BASE}/apply", json=body, headers=bearer(user))
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_apply_rate_limit(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    limiter.enabled = True
    codes = [
        (await api.post(f"{BASE}/apply", json=APPLICATION, headers=bearer(user))).status_code
        for _ in range(6)
    ]
    assert codes == [201, 409, 409, 409, 409, 429]


# ---------------------------------------------------------------- GET /vendors/me
async def test_get_my_vendor_while_pending(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    created = await apply(api, user, gst_number=GSTIN)
    res = await api.get(f"{BASE}/me", headers=bearer(user))
    assert res.status_code == 200
    body = res.json()
    assert body == created
    assert "approved_by" not in body and "rejected_by" not in body  # admin ids stay internal


async def test_get_my_vendor_when_rejected_shows_reason(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    await reject(db_session, vendor["id"], "Business address is incomplete")
    body = (await api.get(f"{BASE}/me", headers=bearer(user))).json()
    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "Business address is incomplete"
    assert body["rejected_at"] is not None


async def test_get_my_vendor_when_approved(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    await approve(db_session, vendor["id"])
    body = (await api.get(f"{BASE}/me", headers=bearer(user))).json()
    assert body["status"] == "APPROVED" and body["approved_at"] is not None


async def test_customer_cannot_use_vendor_endpoints(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    headers = bearer(await make_user(db_session))
    for method, path in [("GET", "/me"), ("PATCH", "/me"), ("PATCH", "/me/submit-for-review")]:
        res = await api.request(
            method, f"{BASE}{path}", json={"shop_name": "X Shop"}, headers=headers
        )
        assert res.status_code == 403 and res.json()["error"]["code"] == "FORBIDDEN_ROLE", path


async def test_vendor_role_without_profile_is_404(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session, role=UserRole.VENDOR)
    res = await api.get(f"{BASE}/me", headers=bearer(user))
    assert res.status_code == 404 and res.json()["error"]["code"] == "VENDOR_PROFILE_NOT_FOUND"


async def test_get_my_vendor_requires_token(api: AsyncClient) -> None:
    assert (await api.get(f"{BASE}/me")).status_code == 401


# ---------------------------------------------------------------- PATCH /vendors/me
async def test_update_is_partial(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    created = await apply(api, user, gst_number=GSTIN)
    res = await api.patch(f"{BASE}/me", json={"shop_name": "  Ravi Mart "}, headers=bearer(user))
    assert res.status_code == 200
    body = res.json()
    assert body["shop_name"] == "Ravi Mart"
    assert body["business_address"] == created["business_address"]
    assert body["gst_number"] == GSTIN
    assert body["updated_at"] >= created["updated_at"]


async def test_update_address_and_gst_and_clear_gst(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session)
    await apply(api, user)
    res = await api.patch(
        f"{BASE}/me",
        json={"business_address": "7 Park Street, Kolkata", "gst_number": "29abcde1234f1z5"},
        headers=bearer(user),
    )
    assert res.json()["business_address"] == "7 Park Street, Kolkata"
    assert res.json()["gst_number"] == OTHER_GSTIN
    res = await api.patch(f"{BASE}/me", json={"gst_number": None}, headers=bearer(user))
    assert res.status_code == 200 and res.json()["gst_number"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"shop_name": None},
        {"business_address": None},
        {"status": "APPROVED"},
        {"rejection_reason": None},
        {"user_id": 1},
        {"approved_by": 1},
        {"gst_number": "nope"},
        {"shop_name": "x"},
    ],
)
async def test_update_validation(api: AsyncClient, db_session: AsyncSession, body: dict) -> None:
    user = await make_user(db_session)
    await apply(api, user)
    res = await api.patch(f"{BASE}/me", json=body, headers=bearer(user))
    assert res.status_code == 422


async def test_update_to_a_taken_gst_is_409(api: AsyncClient, db_session: AsyncSession) -> None:
    await apply(api, await make_user(db_session, "first@example.com"), gst_number=GSTIN)
    user = await make_user(db_session, "second@example.com")
    headers = bearer(user)
    await apply(api, user)
    res = await api.patch(f"{BASE}/me", json={"gst_number": GSTIN}, headers=headers)
    assert res.status_code == 409 and res.json()["error"]["code"] == "GST_NUMBER_TAKEN"
    assert (await api.get(f"{BASE}/me", headers=headers)).json()["gst_number"] is None


async def test_approved_vendor_can_edit_and_stays_approved(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    await approve(db_session, vendor["id"])
    res = await api.patch(f"{BASE}/me", json={"shop_name": "Ravi Megastore"}, headers=bearer(user))
    assert res.status_code == 200 and res.json()["status"] == "APPROVED"


async def test_rejected_vendor_can_edit_and_stays_rejected(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    await reject(db_session, vendor["id"])
    res = await api.patch(f"{BASE}/me", json={"shop_name": "Fixed Name"}, headers=bearer(user))
    assert res.status_code == 200 and res.json()["status"] == "REJECTED"


# ---------------------------------------------------------------- submit-for-review
async def test_rejected_vendor_resubmits(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    admin = await reject(db_session, vendor["id"], "Address missing pin code")
    res = await api.patch(f"{BASE}/me/submit-for-review", headers=bearer(user))
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "PENDING"
    assert body["rejection_reason"] is None and body["rejected_at"] is None
    assert await history_of(db_session, vendor["id"]) == [
        (None, VendorStatus.PENDING, None, user.id),
        (VendorStatus.PENDING, VendorStatus.REJECTED, "Address missing pin code", admin.id),
        (VendorStatus.REJECTED, VendorStatus.PENDING, None, user.id),  # reason kept above
    ]


async def test_resubmit_with_corrections(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    await reject(db_session, vendor["id"])
    res = await api.patch(
        f"{BASE}/me/submit-for-review",
        json={"business_address": "12 MG Road, Pune 411001", "gst_number": GSTIN},
        headers=bearer(user),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "PENDING" and body["gst_number"] == GSTIN
    assert body["business_address"] == "12 MG Road, Pune 411001"


@pytest.mark.parametrize("make_status", ["pending", "approved"])
async def test_only_rejected_applications_can_be_resubmitted(
    api: AsyncClient, db_session: AsyncSession, make_status: str
) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    if make_status == "approved":
        await approve(db_session, vendor["id"])
    res = await api.patch(f"{BASE}/me/submit-for-review", headers=bearer(user))
    assert res.status_code == 409
    error = res.json()["error"]
    assert error["code"] == "INVALID_STATUS_TRANSITION"
    assert make_status.upper() in error["message"]
    assert len(await history_of(db_session, vendor["id"])) == 1  # nothing written


async def test_resubmit_with_taken_gst_changes_nothing(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await apply(api, await make_user(db_session, "first@example.com"), gst_number=GSTIN)
    user = await make_user(db_session, "second@example.com")
    headers = bearer(user)
    vendor = await apply(api, user)
    await reject(db_session, vendor["id"])
    res = await api.patch(
        f"{BASE}/me/submit-for-review", json={"gst_number": GSTIN}, headers=headers
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "GST_NUMBER_TAKEN"
    body = (await api.get(f"{BASE}/me", headers=headers)).json()
    assert body["status"] == "REJECTED" and body["rejection_reason"] is not None  # rolled back
    assert len(await history_of(db_session, vendor["id"])) == 2


@pytest.mark.parametrize(
    "body", [{"shop_name": "   "}, {"shop_name": None}, {"status": "PENDING"}, {"gst_number": "x"}]
)
async def test_resubmit_validates_corrections(
    api: AsyncClient, db_session: AsyncSession, body: dict
) -> None:
    user = await make_user(db_session)
    vendor = await apply(api, user)
    await reject(db_session, vendor["id"])
    res = await api.patch(f"{BASE}/me/submit-for-review", json=body, headers=bearer(user))
    assert res.status_code == 422


async def test_resubmit_without_profile_is_404(api: AsyncClient, db_session: AsyncSession) -> None:
    user = await make_user(db_session, role=UserRole.VENDOR)
    res = await api.patch(f"{BASE}/me/submit-for-review", headers=bearer(user))
    assert res.status_code == 404


# ---------------------------------------------------------------- real concurrency
async def _committed_customer(email: str) -> User:
    async with AsyncSessionLocal() as s:
        user = await make_user(s, email)
        await s.commit()
        return user


async def _cleanup(*emails: str) -> None:
    async with AsyncSessionLocal() as s:
        ids = select(User.id).where(col(User.email).in_(emails))
        await s.exec(delete(Vendor).where(col(Vendor.user_id).in_(ids)))  # type: ignore[call-overload]
        await s.exec(delete(User).where(col(User.email).in_(emails)))  # type: ignore[call-overload]
        await s.commit()


async def test_concurrent_applications_create_one_vendor() -> None:
    email = "race-apply@example.com"
    user = await _committed_customer(email)
    data = VendorApplyRequest(**APPLICATION)
    try:

        async def attempt() -> str:
            async with AsyncSessionLocal() as s:
                me = await s.get(User, user.id)
                assert me is not None
                try:
                    await vendor_service.apply(s, me, data)
                    return "ok"
                except AppError as exc:
                    return exc.code

        assert sorted(await asyncio.gather(attempt(), attempt())) == [
            "VENDOR_ALREADY_EXISTS",
            "ok",
        ]
        async with AsyncSessionLocal() as s:
            vendors = (await s.exec(select(Vendor).where(Vendor.user_id == user.id))).all()
            assert len(vendors) == 1
            assert len(await history_of(s, vendors[0].id)) == 1  # type: ignore[arg-type]
            assert (await s.get(User, user.id)).role == UserRole.VENDOR  # type: ignore[union-attr]
    finally:
        await _cleanup(email)


async def test_concurrent_resubmissions_succeed_once() -> None:
    email, admin_email = "race-resubmit@example.com", "race-admin@example.com"
    user = await _committed_customer(email)
    try:
        async with AsyncSessionLocal() as s:
            me = await s.get(User, user.id)
            assert me is not None
            vendor = await vendor_service.apply(s, me, VendorApplyRequest(**APPLICATION))
            admin = await make_user(s, admin_email, UserRole.ADMIN)
            await s.exec(  # type: ignore[call-overload]
                update(Vendor)
                .where(col(Vendor.id) == vendor.id)
                .values(
                    status=VendorStatus.REJECTED,
                    rejection_reason="Fix the address",
                    rejected_by=admin.id,
                    rejected_at=datetime.now(UTC),
                )
            )
            await s.commit()

        async def attempt() -> str:
            async with AsyncSessionLocal() as s:
                me = await s.get(User, user.id)
                assert me is not None
                try:
                    await vendor_service.resubmit(s, me, None)
                    return "ok"
                except AppError as exc:
                    return exc.code

        assert sorted(await asyncio.gather(attempt(), attempt())) == [
            "INVALID_STATUS_TRANSITION",
            "ok",
        ]
        async with AsyncSessionLocal() as s:
            rows = await history_of(s, vendor.id)  # type: ignore[arg-type]
            assert [r[1] for r in rows] == [VendorStatus.PENDING, VendorStatus.PENDING]
    finally:
        await _cleanup(email, admin_email)
