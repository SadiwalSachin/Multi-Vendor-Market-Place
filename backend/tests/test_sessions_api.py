"""API tests for login, refresh rotation, logout, /me and the auth dependencies (M3)."""

import asyncio
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie

import pytest
from argon2 import PasswordHasher
from httpx import AsyncClient, Response
from sqlalchemy import delete, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.dependencies import require_role, require_verified
from app.core.errors import AppError
from app.core.rate_limit import limiter
from app.core.security import decode_access_token, hash_token
from app.db.session import AsyncSessionLocal
from app.models import RefreshToken, User
from app.models.enums import UserRole
from app.schemas.auth import RegisterCustomerRequest
from app.services import auth_service

BASE = "/api/v1/auth"
EMAIL = "kiran@example.com"
PASSWORD = "correct horse battery staple"


def cookie_from(res: Response) -> tuple[str, dict[str, str]]:
    """The refresh_token value and its attributes from a response's Set-Cookie."""
    jar: SimpleCookie = SimpleCookie()
    jar.load(res.headers["set-cookie"])
    morsel = jar["refresh_token"]
    attrs = {k: str(v) for k, v in morsel.items() if v}
    return morsel.value, attrs


async def register(api: AsyncClient, email: str = EMAIL) -> None:
    res = await api.post(
        f"{BASE}/register/customer", json={"name": "Kiran", "email": email, "password": PASSWORD}
    )
    assert res.status_code == 201


async def login(api: AsyncClient, email: str = EMAIL, password: str = PASSWORD) -> Response:
    return await api.post(f"{BASE}/login", json={"email": email, "password": password})


async def call_with_cookie(
    api: AsyncClient, path: str, token: str | None, origin: str | None = None
) -> Response:
    """POST with exactly this refresh cookie (the client's own jar is cleared first)."""
    api.cookies.clear()
    headers = {}
    if token is not None:
        headers["Cookie"] = f"refresh_token={token}"
    if origin is not None:
        headers["Origin"] = origin
    return await api.post(f"{BASE}/{path}", headers=headers)


async def family_tokens(session: AsyncSession, raw: str) -> list[RefreshToken]:
    first = (
        await session.exec(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)))
    ).one()
    stmt = select(RefreshToken).where(RefreshToken.token_family_id == first.token_family_id)
    rows = (await session.exec(stmt.execution_options(populate_existing=True))).all()
    return list(rows)


# ---------------------------------------------------------------- login
async def test_login_returns_access_token_and_sets_cookie(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await register(api)
    res = await login(api, email="  KIRAN@example.com ")
    assert res.status_code == 200
    body = res.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 15 * 60
    assert body["user"]["email"] == EMAIL
    assert body["user"]["is_email_verified"] is False  # unverified users may log in (Q3)

    user = (await db_session.exec(select(User).where(User.email == EMAIL))).one()
    assert decode_access_token(body["access_token"]) == user.id

    raw, attrs = cookie_from(res)
    assert "refresh_token" not in body and raw not in res.text
    assert attrs["httponly"] == "True"
    assert attrs["samesite"].lower() == "strict"
    assert attrs["path"] == "/api/v1/auth"
    assert attrs["max-age"] == str(7 * 24 * 3600)

    stored = (
        await db_session.exec(select(RefreshToken).where(RefreshToken.user_id == user.id))
    ).one()
    assert stored.token_hash == hash_token(raw) and stored.revoked_at is None


async def test_wrong_password_and_unknown_email_look_the_same(api: AsyncClient) -> None:
    await register(api)
    wrong = await login(api, password="not the right password")
    unknown = await login(api, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert "set-cookie" not in wrong.headers


async def test_inactive_user_cannot_log_in(api: AsyncClient, db_session: AsyncSession) -> None:
    await register(api)
    await db_session.exec(update(User).where(User.email == EMAIL).values(is_active=False))  # type: ignore[call-overload]
    res = await login(api)
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "ACCOUNT_INACTIVE"


async def test_login_upgrades_outdated_hash(api: AsyncClient, db_session: AsyncSession) -> None:
    await register(api)
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(PASSWORD)
    await db_session.exec(update(User).where(User.email == EMAIL).values(password_hash=weak))  # type: ignore[call-overload]
    assert (await login(api)).status_code == 200
    user = (
        await db_session.exec(
            select(User).where(User.email == EMAIL).execution_options(populate_existing=True)
        )
    ).one()
    assert user.password_hash != weak
    assert "m=8192" not in user.password_hash


async def test_each_login_starts_a_new_family(api: AsyncClient, db_session: AsyncSession) -> None:
    await register(api)
    a, _ = cookie_from(await login(api))
    b, _ = cookie_from(await login(api))
    fa, fb = await family_tokens(db_session, a), await family_tokens(db_session, b)
    assert fa[0].token_family_id != fb[0].token_family_id


# ---------------------------------------------------------------- /me and dependencies
async def test_me_returns_current_user(api: AsyncClient) -> None:
    await register(api)
    token = (await login(api)).json()["access_token"]
    res = await api.get(f"{BASE}/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["email"] == EMAIL
    assert "password_hash" not in res.json()


async def test_me_without_token_is_401(api: AsyncClient) -> None:
    res = await api.get(f"{BASE}/me")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "NOT_AUTHENTICATED"
    assert res.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("header", ["Bearer garbage", "Bearer a.b.c", "Basic abc"])
async def test_me_with_bad_token_is_401(api: AsyncClient, header: str) -> None:
    res = await api.get(f"{BASE}/me", headers={"Authorization": header})
    assert res.status_code == 401


async def test_me_for_disabled_or_deleted_user(api: AsyncClient, db_session: AsyncSession) -> None:
    await register(api)
    token = (await login(api)).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}

    await db_session.exec(update(User).where(User.email == EMAIL).values(is_active=False))  # type: ignore[call-overload]
    res = await api.get(f"{BASE}/me", headers=auth)
    assert res.status_code == 403 and res.json()["error"]["code"] == "ACCOUNT_INACTIVE"

    await db_session.exec(delete(User).where(User.email == EMAIL))  # type: ignore[call-overload]
    res = await api.get(f"{BASE}/me", headers=auth)
    assert res.status_code == 401 and res.json()["error"]["code"] == "INVALID_TOKEN"


async def test_require_verified() -> None:
    unverified = User(name="U", email="u@example.com", password_hash="x", is_email_verified=False)
    with pytest.raises(AppError) as exc:
        await require_verified(unverified)
    assert exc.value.code == "EMAIL_NOT_VERIFIED" and exc.value.status_code == 403

    verified = User(name="V", email="v@example.com", password_hash="x", is_email_verified=True)
    assert await require_verified(verified) is verified


async def test_require_role() -> None:
    customer = User(name="C", email="c@example.com", password_hash="x", role=UserRole.CUSTOMER)
    admin = User(name="A", email="a@example.com", password_hash="x", role=UserRole.ADMIN)

    admins_only = require_role(UserRole.ADMIN)
    assert await admins_only(admin) is admin
    with pytest.raises(AppError) as exc:
        await admins_only(customer)
    assert exc.value.code == "FORBIDDEN_ROLE" and exc.value.status_code == 403

    either = require_role(UserRole.ADMIN, UserRole.CUSTOMER)
    assert await either(customer) is customer


async def test_require_role_reads_role_from_database(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    """Through a real route: the token stays the same, but promoting the user in the
    database changes the answer on the next request."""
    from fastapi import Depends

    from app.main import app

    @app.get("/_test/admin-only", dependencies=[Depends(require_role(UserRole.ADMIN))])
    async def _admin_only() -> dict[str, bool]:
        return {"ok": True}

    try:
        await register(api)
        auth = {"Authorization": f"Bearer {(await login(api)).json()['access_token']}"}
        res = await api.get("/_test/admin-only", headers=auth)
        assert res.status_code == 403 and res.json()["error"]["code"] == "FORBIDDEN_ROLE"
        assert (await api.get("/_test/admin-only")).status_code == 401

        await db_session.exec(  # type: ignore[call-overload]
            update(User).where(User.email == EMAIL).values(role=UserRole.ADMIN)
        )
        assert (await api.get("/_test/admin-only", headers=auth)).status_code == 200

        await db_session.exec(  # type: ignore[call-overload]
            update(User).where(User.email == EMAIL).values(is_active=False)
        )
        res = await api.get("/_test/admin-only", headers=auth)
        assert res.status_code == 403 and res.json()["error"]["code"] == "ACCOUNT_INACTIVE"
    finally:
        app.router.routes[:] = [
            r for r in app.router.routes if getattr(r, "path", "") != "/_test/admin-only"
        ]


# ---------------------------------------------------------------- refresh rotation
async def test_refresh_rotates_token_in_same_family(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await register(api)
    old, _ = cookie_from(await login(api))
    res = await call_with_cookie(api, "refresh", old)
    assert res.status_code == 200
    new, attrs = cookie_from(res)
    assert new != old and attrs["httponly"] == "True"

    me = await api.get(
        f"{BASE}/me", headers={"Authorization": f"Bearer {res.json()['access_token']}"}
    )
    assert me.status_code == 200

    tokens = {t.token_hash: t for t in await family_tokens(db_session, old)}
    assert tokens[hash_token(old)].revoked_at is not None
    assert tokens[hash_token(new)].revoked_at is None


async def test_reusing_a_rotated_token_revokes_the_family(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await register(api)
    old, _ = cookie_from(await login(api))
    new, _ = cookie_from(await call_with_cookie(api, "refresh", old))

    reuse = await call_with_cookie(api, "refresh", old)  # attacker (or replay) uses old
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "INVALID_TOKEN"

    # The legitimate newest token is dead too: everyone must log in again.
    assert (await call_with_cookie(api, "refresh", new)).status_code == 401
    assert all(t.revoked_at is not None for t in await family_tokens(db_session, old))


async def test_reuse_does_not_touch_other_sessions(api: AsyncClient) -> None:
    await register(api)
    laptop, _ = cookie_from(await login(api))
    phone, _ = cookie_from(await login(api))
    await call_with_cookie(api, "refresh", laptop)
    await call_with_cookie(api, "refresh", laptop)  # reuse on the laptop family
    assert (await call_with_cookie(api, "refresh", phone)).status_code == 200


async def test_refresh_without_cookie_is_401_and_clears_cookie(api: AsyncClient) -> None:
    res = await call_with_cookie(api, "refresh", None)
    assert res.status_code == 401
    value, attrs = cookie_from(res)
    assert value == "" and attrs["max-age"] == "0"


async def test_refresh_with_unknown_token_is_401(api: AsyncClient) -> None:
    res = await call_with_cookie(api, "refresh", "made-up-token")
    assert res.status_code == 401
    assert "made-up-token" not in res.text


async def test_refresh_with_expired_token_is_401(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await register(api)
    raw, _ = cookie_from(await login(api))
    past = datetime.now(UTC) - timedelta(days=30)
    await db_session.exec(  # type: ignore[call-overload]
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(raw))
        .values(created_at=past, expires_at=past + timedelta(days=7))
    )
    assert (await call_with_cookie(api, "refresh", raw)).status_code == 401


async def test_refresh_for_disabled_user_is_401(api: AsyncClient, db_session: AsyncSession) -> None:
    await register(api)
    raw, _ = cookie_from(await login(api))
    await db_session.exec(update(User).where(User.email == EMAIL).values(is_active=False))  # type: ignore[call-overload]
    assert (await call_with_cookie(api, "refresh", raw)).status_code == 401


@pytest.mark.parametrize(
    ("origin", "status"),
    [("https://evil.example", 403), ("http://localhost:3000", 200), ("http://test", 200)],
)
async def test_refresh_origin_check(api: AsyncClient, origin: str, status: int) -> None:
    await register(api)
    raw, _ = cookie_from(await login(api))
    res = await call_with_cookie(api, "refresh", raw, origin=origin)
    assert res.status_code == status
    if status == 403:
        assert res.json()["error"]["code"] == "ORIGIN_NOT_ALLOWED"


# ---------------------------------------------------------------- logout
async def test_logout_revokes_session_and_clears_cookie(api: AsyncClient) -> None:
    await register(api)
    raw, _ = cookie_from(await login(api))
    res = await call_with_cookie(api, "logout", raw)
    assert res.status_code == 204
    value, attrs = cookie_from(res)
    assert value == "" and attrs["path"] == "/api/v1/auth"
    assert (await call_with_cookie(api, "refresh", raw)).status_code == 401


async def test_logout_is_idempotent(api: AsyncClient) -> None:
    await register(api)
    raw, _ = cookie_from(await login(api))
    assert (await call_with_cookie(api, "logout", raw)).status_code == 204
    assert (await call_with_cookie(api, "logout", raw)).status_code == 204
    assert (await call_with_cookie(api, "logout", None)).status_code == 204


async def test_logout_only_ends_this_session(api: AsyncClient) -> None:
    await register(api)
    laptop, _ = cookie_from(await login(api))
    phone, _ = cookie_from(await login(api))
    await call_with_cookie(api, "logout", laptop)
    assert (await call_with_cookie(api, "refresh", phone)).status_code == 200


async def test_logout_rejects_foreign_origin(api: AsyncClient) -> None:
    res = await call_with_cookie(api, "logout", "x", origin="https://evil.example")
    assert res.status_code == 403


# ---------------------------------------------------------------- CORS and limits
async def test_cors_preflight_allows_only_listed_origins(api: AsyncClient) -> None:
    pre = {"Access-Control-Request-Method": "POST"}
    ok = await api.options(f"{BASE}/refresh", headers={**pre, "Origin": "http://localhost:3000"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert ok.headers["access-control-allow-credentials"] == "true"

    bad = await api.options(f"{BASE}/refresh", headers={**pre, "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


async def test_login_rate_limit(api: AsyncClient) -> None:
    limiter.enabled = True
    codes = [(await login(api, email="x@example.com")).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


# ---------------------------------------------------------------- concurrency (real commits)
async def test_concurrent_refresh_with_same_token() -> None:
    """Two tabs refresh with the same cookie at once: one wins, the other looks like
    reuse, so the family is revoked (documented: the frontend must serialise refreshes)."""
    email = "race-refresh@example.com"
    async with AsyncSessionLocal() as setup:
        await auth_service.register_customer(
            setup, RegisterCustomerRequest(name="R", email=email, password=PASSWORD)
        )
    async with AsyncSessionLocal() as s:
        _, tokens = await auth_service.login(s, email, PASSWORD)
    try:

        async def attempt() -> str:
            async with AsyncSessionLocal() as s:
                try:
                    await auth_service.refresh(s, tokens.refresh_token)
                    return "ok"
                except AppError as exc:
                    return exc.code

        results = await asyncio.gather(attempt(), attempt())
        assert sorted(results) == ["INVALID_TOKEN", "ok"]

        async with AsyncSessionLocal() as check:
            rows = await family_tokens(check, tokens.refresh_token)
            assert len(rows) == 2 and all(t.revoked_at is not None for t in rows)
    finally:
        async with AsyncSessionLocal() as cleanup:
            await cleanup.exec(delete(User).where(User.email == email))  # type: ignore[call-overload]
            await cleanup.commit()
