"""Authentication use cases. Each public function is one transaction it commits itself.

Functions return the raw one-time token when an email must be sent; the route
schedules the email as a background task, which runs only after the response,
so after the commit.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import (
    check_password_policy,
    create_access_token,
    generate_token,
    hash_password,
    hash_token,
    normalize_email,
    password_needs_rehash,
    verify_dummy_password,
    verify_password,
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


# ---------------------------------------------------------------- sessions (M3)
def _invalid_credentials() -> AppError:
    # One message for "no such email" and "wrong password": no account enumeration.
    return AppError(
        "INVALID_CREDENTIALS", "Invalid email or password", status.HTTP_401_UNAUTHORIZED
    )


def _invalid_refresh() -> AppError:
    return AppError(
        "INVALID_TOKEN", "Invalid or expired refresh token", status.HTTP_401_UNAUTHORIZED
    )


@dataclass(frozen=True)
class SessionTokens:
    access_token: str
    refresh_token: str  # raw; goes only into the HttpOnly cookie


async def _new_refresh_token(session: AsyncSession, user_id: int, family_id: uuid.UUID) -> str:
    raw = generate_token()
    await token_repository.add_refresh_token(
        session,
        user_id,
        hash_token(raw),
        family_id,
        datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    return raw


async def login(session: AsyncSession, email: str, password: str) -> tuple[User, SessionTokens]:
    user = await user_repository.get_by_email(session, normalize_email(email))
    if user is None:
        verify_dummy_password(password)  # same Argon2 cost as a real check
        raise _invalid_credentials()
    if not verify_password(user.password_hash, password):
        raise _invalid_credentials()
    # Checked only after the password, so it reveals nothing to someone without it.
    if not user.is_active:
        raise AppError("ACCOUNT_INACTIVE", "This account is disabled", status.HTTP_403_FORBIDDEN)

    assert user.id is not None
    if password_needs_rehash(user.password_hash):
        # Argon2 parameters were raised since this hash was made: upgrade it now,
        # the only moment we have the plain password.
        await user_repository.set_password_hash(session, user.id, hash_password(password))

    refresh = await _new_refresh_token(session, user.id, uuid.uuid4())  # new family
    await session.commit()
    return user, SessionTokens(create_access_token(user.id), refresh)


async def refresh(session: AsyncSession, raw_token: str) -> SessionTokens:
    """Rotate: revoke the presented token and issue a new one in the same family.

    A token that exists but is already revoked is being *reused*: either it was stolen
    or a client replayed it. We can't tell which copy is legitimate, so the whole
    family is revoked and everyone holding it must log in again.
    """
    token_hash = hash_token(raw_token)
    rotated = await token_repository.revoke_active_refresh_token(session, token_hash)
    if rotated is None:
        existing = await token_repository.get_refresh_token(session, token_hash)
        if existing is not None and existing.revoked_at is not None:
            await token_repository.revoke_refresh_family(session, existing.token_family_id)
            await session.commit()  # commit BEFORE raising: errors roll the request back
        raise _invalid_refresh()

    user_id, family_id = rotated
    user = await user_repository.get_by_id(session, user_id)
    if user is None or not user.is_active:
        await token_repository.revoke_refresh_family(session, family_id)
        await session.commit()
        raise _invalid_refresh()

    new_raw = await _new_refresh_token(session, user_id, family_id)
    await session.commit()
    return SessionTokens(create_access_token(user_id), new_raw)


async def logout(session: AsyncSession, raw_token: str | None) -> None:
    """Revoke this session's refresh token. Safe to repeat: unknown or already
    revoked tokens are simply ignored (no reuse alarm on logout)."""
    if raw_token:
        await token_repository.revoke_active_refresh_token(session, hash_token(raw_token))
        await session.commit()


# ---------------------------------------------------------------- password reset (M4)
def _invalid_reset() -> AppError:
    return AppError("INVALID_TOKEN", "Invalid or expired password reset link")


def password_reused() -> AppError:
    return AppError(
        "PASSWORD_REUSED",
        "New password must be different from the current one",
        status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


async def forgot_password(session: AsyncSession, email: str) -> IssuedEmail | None:
    """Issue a reset link for an existing, active account; otherwise do nothing.
    The route replies the same either way (no account enumeration)."""
    user = await user_repository.get_by_email(session, normalize_email(email))
    if user is None or not user.is_active:
        return None
    assert user.id is not None
    raw = generate_token()
    await token_repository.delete_unused_reset_tokens(session, user.id)
    await token_repository.add_reset_token(
        session,
        user.id,
        hash_token(raw),
        datetime.now(UTC) + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
    )
    await session.commit()
    return IssuedEmail(user.email, user.name, raw)


async def reset_password(session: AsyncSession, raw_token: str, new_password: str) -> None:
    """Consume the token, set the new hash and end every session, in ONE transaction.

    If the new password is rejected, the transaction is rolled back, which also
    restores the token: the user can try again with the same link.
    """
    user_id = await token_repository.consume_reset_token(session, hash_token(raw_token))
    if user_id is None:
        raise _invalid_reset()
    try:
        user = await user_repository.get_by_id(session, user_id)
        if user is None or not user.is_active:
            raise _invalid_reset()
        check_password_policy(new_password, user.email)
        if verify_password(user.password_hash, new_password):
            raise password_reused()
    except AppError:
        await session.rollback()  # un-consume the token so the link can be retried
        raise

    await user_repository.set_password_hash(session, user_id, hash_password(new_password))
    # Whoever was logged in (perhaps the attacker who made the reset necessary) is out.
    await token_repository.revoke_all_refresh_tokens(session, user_id)
    if not user.is_email_verified:
        # Opening the emailed link proves the user controls the address.
        await user_repository.mark_email_verified(session, user_id)
    await session.commit()
