import re
from collections.abc import AsyncIterator
from urllib.parse import unquote

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.rate_limit import limiter, reset_email_quota
from app.db.session import engine, get_session
from app.main import app
from app.services.email_service import get_email_sender
from app.services.email_templates import EmailContent


@pytest.fixture(scope="session")
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A session inside an outer transaction that is always rolled back.

    Tests may flush and even commit: with ``create_savepoint`` the session's commits
    become SAVEPOINTs, and the final rollback leaves the dev database untouched.
    Requires the schema to exist (``alembic upgrade head``).
    """
    async with engine.connect() as conn:
        outer = await conn.begin()
        session = AsyncSession(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()


@pytest.fixture(scope="session", autouse=True)
async def _dispose_engine() -> AsyncIterator[None]:
    yield
    await engine.dispose()


# ---------------------------------------------------------------- API test helpers
class FakeEmailSender:
    """Records emails instead of calling Resend."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, EmailContent]] = []

    def send(self, to: str, content: EmailContent) -> None:
        self.sent.append((to, content))

    def last_token(self) -> str:
        """The raw token from the newest email's link."""
        match = re.search(r"token=([A-Za-z0-9_\-%]+)", self.sent[-1][1].text)
        assert match, "no token link in email"
        return unquote(match.group(1))


@pytest.fixture
def email_sender() -> FakeEmailSender:
    return FakeEmailSender()


@pytest.fixture
async def api(
    db_session: AsyncSession, email_sender: FakeEmailSender
) -> AsyncIterator[AsyncClient]:
    """Client whose requests use the rolled-back test session and the fake sender.

    Rate limits are off here; tests that check them turn the limiter on themselves.
    """

    async def _session() -> AsyncIterator[AsyncSession]:
        # Same contract as app.db.session.get_session: roll back if the request raises
        # (here that undoes only the request's savepoint, not the test's data).
        try:
            yield db_session
        except Exception:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_email_sender] = lambda: email_sender
    limiter_was_enabled = limiter.enabled
    limiter.enabled = False
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()
        limiter.reset()
        reset_email_quota()
        limiter.enabled = limiter_was_enabled
