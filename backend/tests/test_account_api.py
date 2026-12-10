"""API tests for forgot/reset password, profile update and change password (M4)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import delete, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.rate_limit import limiter
from app.core.security import hash_token
from app.db.session import AsyncSessionLocal
from app.models import PasswordResetToken, RefreshToken, User
from app.schemas.auth import RegisterCustomerRequest
from app.services import auth_service
from tests.conftest import FakeEmailSender

AUTH = "/api/v1/auth"
USERS = "/api/v1/users"
EMAIL = "meera@example.com"
PASSWORD = "correct horse battery staple"
NEW_PASSWORD = "a brand new passphrase"


async def register(api: AsyncClient, sender: FakeEmailSender, verify: bool = True) -> None:
    res = await api.post(
        f"{AUTH}/register/customer",
        json={"name": "Meera", "email": EMAIL, "password": PASSWORD, "phone": "+919812345678"},
    )
    assert res.status_code == 201
    if verify:
        assert (
            await api.post(f"{AUTH}/verify-email", json={"token": sender.last_token()})
        ).status_code == 200


async def login(api: AsyncClient, password: str = PASSWORD) -> Response:
    return await api.post(f"{AUTH}/login", json={"email": EMAIL, "password": password})


async def bearer(api: AsyncClient) -> dict[str, str]:
    res = await login(api)
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


async def live_refresh_tokens(session: AsyncSession) -> int:
    stmt = (
        select(RefreshToken)
        .join(User)
        .where(User.email == EMAIL, RefreshToken.revoked_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return len((await session.exec(stmt)).all())


async def forgot(api: AsyncClient, email: str = EMAIL) -> Response:
    return await api.post(f"{AUTH}/forgot-password", json={"email": email})


async def reset(api: AsyncClient, token: str, password: str = NEW_PASSWORD) -> Response:
    return await api.post(f"{AUTH}/reset-password", json={"token": token, "new_password": password})


# ---------------------------------------------------------------- forgot password
async def test_forgot_sends_reset_email(api: AsyncClient, email_sender: FakeEmailSender) -> None:
    await register(api, email_sender)
    res = await forgot(api, "MEERA@example.com")
    assert res.status_code == 200
    to, content = email_sender.sent[-1]
    assert to == EMAIL
    assert content.subject == "Reset your marketplace password"
    assert "/reset-password?token=" in content.text


async def test_forgot_reply_is_identical_for_unknown_email(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    sent = len(email_sender.sent)
    known, unknown = await forgot(api), await forgot(api, "nobody@example.com")
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    assert len(email_sender.sent) == sent + 1  # only the real account got an email


async def test_forgot_ignores_inactive_account(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await db_session.exec(update(User).where(User.email == EMAIL).values(is_active=False))  # type: ignore[call-overload]
    sent = len(email_sender.sent)
    assert (await forgot(api)).status_code == 200
    assert len(email_sender.sent) == sent


async def test_forgot_password_email_quota(api: AsyncClient, email_sender: FakeEmailSender) -> None:
    await register(api, email_sender)
    sent_before = len(email_sender.sent)
    limiter.enabled = True
    replies = []
    for _ in range(5):
        limiter.reset()  # a different IP each time
        res = await forgot(api)
        replies.append((res.status_code, res.json()["message"]))
    assert len(set(replies)) == 1 and replies[0][0] == 200  # no 429, no hint
    assert len(email_sender.sent) - sent_before == 3


async def test_new_reset_request_invalidates_old_link(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await forgot(api)
    old = email_sender.last_token()
    await forgot(api)
    new = email_sender.last_token()
    assert (await reset(api, old)).status_code == 400
    assert (await reset(api, new)).status_code == 200


# ---------------------------------------------------------------- reset password
async def test_reset_changes_password_and_ends_all_sessions(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await login(api)
    await login(api)  # two devices
    assert await live_refresh_tokens(db_session) == 2

    await forgot(api)
    res = await reset(api, email_sender.last_token())
    assert res.status_code == 200

    assert await live_refresh_tokens(db_session) == 0
    assert (await login(api)).status_code == 401
    assert (await login(api, NEW_PASSWORD)).status_code == 200


async def test_reset_link_is_single_use(api: AsyncClient, email_sender: FakeEmailSender) -> None:
    await register(api, email_sender)
    await forgot(api)
    token = email_sender.last_token()
    assert (await reset(api, token)).status_code == 200
    res = await reset(api, token, "yet another passphrase")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_TOKEN"


async def test_weak_password_keeps_the_link_usable(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await forgot(api)
    token = email_sender.last_token()
    weak = await reset(api, token, "short")
    assert weak.status_code == 422 and weak.json()["error"]["code"] == "WEAK_PASSWORD"
    # The failed attempt rolled back, so the token was not used up.
    assert (await reset(api, token)).status_code == 200


async def test_reset_to_the_same_password_is_rejected(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await forgot(api)
    res = await reset(api, email_sender.last_token(), PASSWORD)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "PASSWORD_REUSED"


async def test_reset_with_expired_or_unknown_token(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await forgot(api)
    token = email_sender.last_token()
    past = datetime.now(UTC) - timedelta(hours=2)
    await db_session.exec(  # type: ignore[call-overload]
        update(PasswordResetToken)
        .where(PasswordResetToken.token_hash == hash_token(token))
        .values(created_at=past, expires_at=past + timedelta(minutes=30))
    )
    assert (await reset(api, token)).status_code == 400
    unknown = await reset(api, "not-a-real-token")
    assert unknown.status_code == 400 and "not-a-real-token" not in unknown.text


async def test_reset_verifies_an_unverified_email(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender, verify=False)
    await forgot(api)
    await reset(api, email_sender.last_token())
    user = (
        await db_session.exec(
            select(User).where(User.email == EMAIL).execution_options(populate_existing=True)
        )
    ).one()
    assert user.is_email_verified is True


async def test_passwords_are_not_whitespace_stripped(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await forgot(api)
    spaced = "  spaces around me  "
    assert (await reset(api, email_sender.last_token(), spaced)).status_code == 200
    assert (await login(api, spaced.strip())).status_code == 401
    assert (await login(api, spaced)).status_code == 200


# ---------------------------------------------------------------- PATCH /users/me
async def test_profile_update_is_partial(api: AsyncClient, email_sender: FakeEmailSender) -> None:
    await register(api, email_sender)
    auth = await bearer(api)
    res = await api.patch(f"{USERS}/me", headers=auth, json={"name": "  Meera K  "})
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "Meera K"
    assert body["phone"] == "+919812345678"  # untouched

    res = await api.patch(
        f"{USERS}/me", headers=auth, json={"phone": None, "default_shipping_address": "5 Park St"}
    )
    assert res.json()["phone"] is None
    assert res.json()["default_shipping_address"] == "5 Park St"
    assert (await api.get(f"{AUTH}/me", headers=auth)).json()["name"] == "Meera K"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": None},
        {"name": ""},
        {"email": "new@example.com"},
        {"role": "ADMIN"},
        {"is_email_verified": True},
        {"phone": "12345"},
    ],
)
async def test_profile_update_validation(
    api: AsyncClient, email_sender: FakeEmailSender, body: dict[str, object]
) -> None:
    await register(api, email_sender)
    res = await api.patch(f"{USERS}/me", headers=await bearer(api), json=body)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_unverified_user_cannot_edit_profile(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender, verify=False)
    res = await api.patch(f"{USERS}/me", headers=await bearer(api), json={"name": "X"})
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


async def test_profile_requires_a_token(api: AsyncClient) -> None:
    assert (await api.patch(f"{USERS}/me", json={"name": "X"})).status_code == 401


# ---------------------------------------------------------------- PATCH /users/me/password
async def change(api: AsyncClient, auth: dict[str, str], current: str, new: str) -> Response:
    return await api.patch(
        f"{USERS}/me/password",
        headers=auth,
        json={"current_password": current, "new_password": new},
    )


async def test_change_password_ends_sessions_and_clears_cookie(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    auth = await bearer(api)
    await login(api)
    res = await change(api, auth, PASSWORD, NEW_PASSWORD)
    assert res.status_code == 200
    assert "refresh_token=" in res.headers["set-cookie"]
    assert "Max-Age=0" in res.headers["set-cookie"]
    assert await live_refresh_tokens(db_session) == 0
    assert (await login(api)).status_code == 401
    assert (await login(api, NEW_PASSWORD)).status_code == 200


async def test_change_password_needs_the_current_one(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    auth = await bearer(api)
    res = await change(api, auth, "wrong current password", NEW_PASSWORD)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"
    assert (await login(api)).status_code == 200  # unchanged


@pytest.mark.parametrize(
    ("new", "code"), [("short", "WEAK_PASSWORD"), (PASSWORD, "PASSWORD_REUSED")]
)
async def test_change_password_policy(
    api: AsyncClient, email_sender: FakeEmailSender, new: str, code: str
) -> None:
    await register(api, email_sender)
    res = await change(api, await bearer(api), PASSWORD, new)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == code


async def test_change_password_also_kills_open_reset_links(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender)
    await forgot(api)
    link = email_sender.last_token()
    assert (await change(api, await bearer(api), PASSWORD, NEW_PASSWORD)).status_code == 200
    assert (await reset(api, link, "someone else's choice")).status_code == 400


async def test_unverified_user_cannot_change_password(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await register(api, email_sender, verify=False)
    res = await change(api, await bearer(api), PASSWORD, NEW_PASSWORD)
    assert res.status_code == 403


async def test_change_password_rate_limit(api: AsyncClient, email_sender: FakeEmailSender) -> None:
    await register(api, email_sender)
    auth = await bearer(api)
    limiter.enabled = True
    codes = [(await change(api, auth, "wrong guess", NEW_PASSWORD)).status_code for _ in range(6)]
    assert codes == [400] * 5 + [429]


# ---------------------------------------------------------------- concurrency (real commits)
async def test_concurrent_reset_with_same_link() -> None:
    email = "race-reset@example.com"
    async with AsyncSessionLocal() as setup:
        await auth_service.register_customer(
            setup, RegisterCustomerRequest(name="R", email=email, password=PASSWORD)
        )
    async with AsyncSessionLocal() as s:
        mail = await auth_service.forgot_password(s, email)
    assert mail is not None
    try:

        async def attempt(password: str) -> str:
            async with AsyncSessionLocal() as s:
                try:
                    await auth_service.reset_password(s, mail.raw_token, password)
                    return "ok"
                except AppError as exc:
                    return exc.code

        results = await asyncio.gather(attempt("first new password"), attempt("second new pass"))
        assert sorted(results) == ["INVALID_TOKEN", "ok"]
    finally:
        async with AsyncSessionLocal() as cleanup:
            await cleanup.exec(delete(User).where(User.email == email))  # type: ignore[call-overload]
            await cleanup.commit()
