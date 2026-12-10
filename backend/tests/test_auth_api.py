"""API tests for register, verify-email and resend-verification (Milestone 2)."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.rate_limit import limiter
from app.core.security import hash_token, verify_password
from app.db.session import AsyncSessionLocal
from app.models import EmailVerificationToken, User
from app.repositories import token_repository
from app.schemas.auth import RegisterCustomerRequest
from app.services import auth_service
from app.services.email_service import DisabledEmailSender, send_verification_email
from app.services.email_templates import verification_email
from tests.conftest import FakeEmailSender

REGISTER = "/api/v1/auth/register/customer"
VERIFY = "/api/v1/auth/verify-email"
RESEND = "/api/v1/auth/resend-verification"
PASSWORD = "correct horse battery staple"


def payload(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"name": "Asha", "email": "asha@example.com", "password": PASSWORD}
    body.update(overrides)
    return body


async def get_user(session: AsyncSession, email: str) -> User:
    return (await session.exec(select(User).where(User.email == email))).one()


# ---------------------------------------------------------------- register
async def test_register_creates_unverified_customer(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    res = await api.post(
        REGISTER, json=payload(phone="+919876543210", default_shipping_address="12 MG Road")
    )
    assert res.status_code == 201
    body = res.json()
    assert body["user"]["email"] == "asha@example.com"
    assert body["user"]["role"] == "CUSTOMER"
    assert body["user"]["is_email_verified"] is False
    assert body["user"]["phone"] == "+919876543210"
    assert "password" not in res.text and "password_hash" not in body["user"]

    user = await get_user(db_session, "asha@example.com")
    assert user.password_hash.startswith("$argon2id$")
    assert verify_password(user.password_hash, PASSWORD)

    assert len(email_sender.sent) == 1
    to, content = email_sender.sent[0]
    assert to == "asha@example.com"
    assert content.subject == "Verify your marketplace account"
    # Only the hash is stored, never the raw token from the email.
    raw = email_sender.last_token()
    tokens = (await db_session.exec(select(EmailVerificationToken))).all()
    assert [t.token_hash for t in tokens if t.user_id == user.id] == [hash_token(raw)]


async def test_register_normalises_email(api: AsyncClient, db_session: AsyncSession) -> None:
    res = await api.post(REGISTER, json=payload(email="  Asha@Example.COM "))
    assert res.status_code == 201
    assert res.json()["user"]["email"] == "asha@example.com"


async def test_duplicate_email_is_409_case_insensitive(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    assert (await api.post(REGISTER, json=payload())).status_code == 201
    res = await api.post(REGISTER, json=payload(email="ASHA@example.com"))
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"
    assert len(email_sender.sent) == 1


@pytest.mark.parametrize("field", ["role", "is_active", "is_email_verified", "id"])
async def test_register_rejects_privileged_fields(api: AsyncClient, field: str) -> None:
    value: object = "admin" if field == "role" else True
    res = await api.post(REGISTER, json=payload(**{field: value}))
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"password": "short"}, "WEAK_PASSWORD"),
        ({"password": "x" * 129}, "WEAK_PASSWORD"),
        ({"password": "my-asha-password"}, "WEAK_PASSWORD"),
        ({"email": "not-an-email"}, "VALIDATION_ERROR"),
        ({"name": ""}, "VALIDATION_ERROR"),
        ({"phone": "9876543210"}, "VALIDATION_ERROR"),
    ],
)
async def test_register_validation(
    api: AsyncClient, overrides: dict[str, object], code: str, email_sender: FakeEmailSender
) -> None:
    res = await api.post(REGISTER, json=payload(**overrides))
    assert res.status_code == 422
    assert res.json()["error"]["code"] == code
    assert email_sender.sent == []


async def test_validation_error_does_not_echo_password(api: AsyncClient) -> None:
    res = await api.post(REGISTER, json=payload(password="short", email="bad"))
    assert "short" not in res.text


# ---------------------------------------------------------------- verify email
async def test_verify_email_marks_user_verified(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await api.post(REGISTER, json=payload())
    res = await api.post(VERIFY, json={"token": email_sender.last_token()})
    assert res.status_code == 200
    assert res.json() == {"message": "Email verified successfully"}

    user = await get_user(db_session, "asha@example.com")
    await db_session.refresh(user)
    assert user.is_email_verified is True


async def test_second_click_on_same_link_is_ok(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await api.post(REGISTER, json=payload())
    token = email_sender.last_token()
    assert (await api.post(VERIFY, json={"token": token})).status_code == 200
    res = await api.post(VERIFY, json={"token": token})
    assert res.status_code == 200
    assert res.json() == {"message": "Email already verified"}


async def test_verify_with_wrong_token_is_400(api: AsyncClient) -> None:
    res = await api.post(VERIFY, json={"token": "not-a-real-token"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_TOKEN"
    assert "not-a-real-token" not in res.text


async def test_verify_with_expired_token_is_400(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await api.post(REGISTER, json=payload())
    token = email_sender.last_token()
    # Move the window into the past (created_at too, to satisfy the CHECK).
    past = datetime.now(UTC) - timedelta(days=2)
    await db_session.exec(  # type: ignore[call-overload]
        update(EmailVerificationToken)
        .where(EmailVerificationToken.token_hash == hash_token(token))
        .values(created_at=past, expires_at=past + timedelta(hours=1))
    )
    res = await api.post(VERIFY, json={"token": token})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_TOKEN"


# ---------------------------------------------------------------- resend verification
async def test_resend_issues_new_token_and_invalidates_old(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await api.post(REGISTER, json=payload())
    old = email_sender.last_token()
    res = await api.post(RESEND, json={"email": "ASHA@example.com"})
    assert res.status_code == 200
    new = email_sender.last_token()
    assert new != old and len(email_sender.sent) == 2

    assert (await api.post(VERIFY, json={"token": old})).status_code == 400
    assert (await api.post(VERIFY, json={"token": new})).status_code == 200


async def test_resend_response_is_identical_for_every_case(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    await api.post(REGISTER, json=payload())
    await api.post(VERIFY, json={"token": email_sender.last_token()})
    sent_before = len(email_sender.sent)

    verified = await api.post(RESEND, json={"email": "asha@example.com"})
    unknown = await api.post(RESEND, json={"email": "nobody@example.com"})
    assert verified.status_code == unknown.status_code == 200
    assert verified.json() == unknown.json()
    assert len(email_sender.sent) == sent_before  # nothing sent for either


async def test_resend_skips_inactive_user(
    api: AsyncClient, db_session: AsyncSession, email_sender: FakeEmailSender
) -> None:
    await api.post(REGISTER, json=payload())
    user = await get_user(db_session, "asha@example.com")
    user.is_active = False
    db_session.add(user)
    await db_session.flush()
    assert (await api.post(RESEND, json={"email": "asha@example.com"})).status_code == 200
    assert len(email_sender.sent) == 1


# ---------------------------------------------------------------- rate limiting
async def test_rate_limit_on_resend(api: AsyncClient) -> None:
    limiter.enabled = True  # the fixture turns it off and restores it afterwards
    codes = [
        (await api.post(RESEND, json={"email": "x@example.com"})).status_code for _ in range(4)
    ]
    assert codes == [200, 200, 200, 429]
    res = await api.post(RESEND, json={"email": "x@example.com"})
    assert res.json()["error"]["code"] == "RATE_LIMITED"


async def test_rate_limit_on_verify_email(api: AsyncClient) -> None:
    limiter.enabled = True
    codes = [(await api.post(VERIFY, json={"token": "wrong"})).status_code for _ in range(11)]
    assert codes == [400] * 10 + [429]


async def test_email_quota_stops_mail_to_one_address_from_many_ips(
    api: AsyncClient, email_sender: FakeEmailSender
) -> None:
    """A botnet rotates IPs, so the per-IP limit never trips; the per-address quota
    still caps mail to the victim, and the reply never changes (no 429, no hint)."""
    await api.post(REGISTER, json=payload())  # 1 email: registration (no quota)
    limiter.enabled = True
    replies = []
    for _ in range(5):
        limiter.reset()  # simulate a fresh IP: clears per-IP counters, not the quota
        res = await api.post(RESEND, json={"email": " Asha@Example.com "})
        replies.append((res.status_code, res.json()["message"]))
    assert len(set(replies)) == 1 and replies[0][0] == 200
    assert len(email_sender.sent) == 1 + 3  # quota is 3 per 15 minutes

    # Another address is unaffected.
    limiter.reset()
    res = await api.post(RESEND, json={"email": "someone-else@example.com"})
    assert res.status_code == 200


# ---------------------------------------------------------------- email service
def test_email_template_escapes_name() -> None:
    content = verification_email("<img src=x onerror=alert(1)>", "http://f/verify?token=a&b", 24)
    assert "<img" not in content.html
    assert "&lt;img src=x onerror=alert(1)&gt;" in content.html
    assert "token=a&amp;b" in content.html


def test_disabled_sender_logs_without_link(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="app.email"):
        send_verification_email(DisabledEmailSender(), "a@example.com", "A", "SECRET-TOKEN")
    assert "not sent" in caplog.text
    assert "SECRET-TOKEN" not in caplog.text and "a@example.com" not in caplog.text


def test_send_failure_is_logged_without_secrets(caplog: pytest.LogCaptureFixture) -> None:
    class Broken:
        def send(self, to: str, content: object) -> None:
            raise RuntimeError("provider down")

    with caplog.at_level(logging.ERROR, logger="app.email"):
        send_verification_email(Broken(), "a@example.com", "A", "SECRET-TOKEN")  # no raise
    assert "failed" in caplog.text
    assert "SECRET-TOKEN" not in caplog.text


# ---------------------------------------------------------------- concurrency (real commits)
async def test_concurrent_verify_consumes_token_once() -> None:
    """Two requests with the same link at the same moment: exactly one consumes it."""
    email = "race-verify@example.com"
    async with AsyncSessionLocal() as setup:
        user, mail = await auth_service.register_customer(
            setup, RegisterCustomerRequest(name="R", email=email, password=PASSWORD)
        )
    try:

        async def attempt() -> int | None:
            async with AsyncSessionLocal() as s:
                got = await token_repository.consume_verification_token(
                    s, hash_token(mail.raw_token)
                )
                await s.commit()
                return got

        results = await asyncio.gather(attempt(), attempt())
        assert sorted(results, key=lambda r: r is None) == [user.id, None]
    finally:
        async with AsyncSessionLocal() as cleanup:
            await cleanup.exec(delete(User).where(User.email == email))  # type: ignore[call-overload]
            await cleanup.commit()


async def test_concurrent_register_same_email_gives_one_account() -> None:
    email = "race-register@example.com"
    data = RegisterCustomerRequest(name="R", email=email, password=PASSWORD)

    async def attempt() -> str:
        async with AsyncSessionLocal() as s:
            try:
                await auth_service.register_customer(s, data)
                return "created"
            except AppError as exc:
                return exc.code

    try:
        results = await asyncio.gather(attempt(), attempt())
        assert sorted(results) == ["EMAIL_ALREADY_REGISTERED", "created"]
    finally:
        async with AsyncSessionLocal() as cleanup:
            await cleanup.exec(delete(User).where(User.email == email))  # type: ignore[call-overload]
            await cleanup.commit()
