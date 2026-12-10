"""Security pass: secrets must never appear in logs or in error messages."""

import logging

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_password
from app.models import User
from tests.conftest import FakeEmailSender

AUTH = "/api/v1/auth"
PASSWORD = "leak check passphrase 42"
NEW_PASSWORD = "another leak check phrase"


async def test_full_auth_flow_logs_no_secrets(
    api: AsyncClient, email_sender: FakeEmailSender, caplog: pytest.LogCaptureFixture
) -> None:
    """Run every auth endpoint with all loggers at DEBUG, then search the logs for every
    secret that passed through: passwords, raw tokens, access and refresh tokens."""
    secrets: list[str] = [PASSWORD, NEW_PASSWORD]
    with caplog.at_level(logging.DEBUG):
        email = "leaky@example.com"
        await api.post(
            f"{AUTH}/register/customer",
            json={"name": "L", "email": email, "password": PASSWORD},
        )
        secrets.append(email_sender.last_token())
        await api.post(f"{AUTH}/verify-email", json={"token": email_sender.last_token()})

        res = await api.post(f"{AUTH}/login", json={"email": email, "password": PASSWORD})
        access = res.json()["access_token"]
        refresh = res.cookies["refresh_token"]
        secrets += [access, refresh]
        await api.get(f"{AUTH}/me", headers={"Authorization": f"Bearer {access}"})
        res = await api.post(f"{AUTH}/refresh", headers={"Cookie": f"refresh_token={refresh}"})
        secrets += [res.json()["access_token"], res.cookies["refresh_token"]]

        await api.post(f"{AUTH}/forgot-password", json={"email": email})
        secrets.append(email_sender.last_token())
        await api.post(
            f"{AUTH}/reset-password",
            json={"token": email_sender.last_token(), "new_password": NEW_PASSWORD},
        )
        await api.post(f"{AUTH}/login", json={"email": email, "password": "wrong password!"})

    assert caplog.text  # something was logged (httpx request lines at least)
    for secret in secrets:
        assert secret not in caplog.text


async def test_integrity_errors_do_not_contain_values(db_session: AsyncSession) -> None:
    """hide_parameters=True: a constraint error never carries the row's values,
    such as a password hash, in its message."""
    password_hash = hash_password(PASSWORD)
    db_session.add(User(name="A", email="dup@example.com", password_hash=password_hash))
    await db_session.flush()
    nested = await db_session.begin_nested()
    db_session.add(User(name="B", email="dup@example.com", password_hash=password_hash))
    with pytest.raises(IntegrityError) as exc:
        await db_session.flush()
    await nested.rollback()
    assert "uq_users_email" in str(exc.value)
    assert password_hash not in str(exc.value)
