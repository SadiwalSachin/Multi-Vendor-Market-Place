"""Authentication use cases. Each public function is one transaction it commits itself.

Functions return the raw one-time token when an email must be sent; the route
schedules the email as a background task, which runs only after the response,
so after the commit.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import (
    check_password_policy,
    generate_token,
    hash_password,
    hash_token,
    normalize_email,
)
from app.models import User
from app.models.enums import UserRole
from app.repositories import token_repository, user_repository
from app.schemas.auth import RegisterCustomerRequest


def _email_taken() -> AppError:
    return AppError(
        "EMAIL_ALREADY_REGISTERED", "Email already registered", status.HTTP_409_CONFLICT
    )


def _invalid_verification() -> AppError:
    return AppError("INVALID_TOKEN", "Invalid or expired verification link")


@dataclass(frozen=True)
class IssuedEmail:
    """Who to email, and the raw token to put in the link (never stored, never logged)."""

    to: str
    name: str
    raw_token: str


async def _issue_verification_token(session: AsyncSession, user_id: int) -> str:
    raw = generate_token()
    await token_repository.delete_unused_verification_tokens(session, user_id)
    await token_repository.add_verification_token(
        session,
        user_id,
        hash_token(raw),
        datetime.now(UTC) + timedelta(hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS),
    )
    return raw


async def register_customer(
    session: AsyncSession, data: RegisterCustomerRequest
) -> tuple[User, IssuedEmail]:
    email = normalize_email(data.email)
    check_password_policy(data.password, email)
    if await user_repository.get_by_email(session, email) is not None:
        raise _email_taken()

    try:
        user = await user_repository.add(
            session,
            User(
                name=data.name,
                email=email,
                password_hash=hash_password(data.password),
                role=UserRole.CUSTOMER,  # never taken from the request
                phone=data.phone,
                default_shipping_address=data.default_shipping_address,
            ),
        )
    except IntegrityError as exc:
        # Two simultaneous registrations both passed the check above; the UNIQUE
        # index lets only one INSERT through.
        await session.rollback()
        if "uq_users_email" in str(exc.orig):
            raise _email_taken() from None
        raise

    assert user.id is not None
    raw = await _issue_verification_token(session, user.id)
    await session.commit()
    return user, IssuedEmail(user.email, user.name, raw)


async def verify_email(session: AsyncSession, raw_token: str) -> str:
    """Consume the token and mark the user verified in one commit. Returns a message."""
    token_hash = hash_token(raw_token)
    user_id = await token_repository.consume_verification_token(session, token_hash)
    if user_id is not None:
        await user_repository.mark_email_verified(session, user_id)
        await session.commit()
        return "Email verified successfully"

    # Wrong, expired or already used. A second click on the same link by a user who
    # is now verified is harmless, so answer it with success instead of an error.
    token = await token_repository.get_verification_token(session, token_hash)
    if token is not None and token.used_at is not None:
        user = await user_repository.get_by_id(session, token.user_id)
        if user is not None and user.is_email_verified:
            return "Email already verified"
    raise _invalid_verification()


async def resend_verification(session: AsyncSession, email: str) -> IssuedEmail | None:
    """Return an email to send, or None. The route answers the same either way, so the
    response never reveals whether an address is registered or verified."""
    user = await user_repository.get_by_email(session, normalize_email(email))
    if user is None or not user.is_active or user.is_email_verified:
        return None
    assert user.id is not None
    raw = await _issue_verification_token(session, user.id)
    await session.commit()
    return IssuedEmail(user.email, user.name, raw)
