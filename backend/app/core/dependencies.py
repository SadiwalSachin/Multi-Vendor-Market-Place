"""Shared FastAPI dependencies for authentication and authorisation.

Every protected route uses ``CurrentUserDep`` (or ``VerifiedUserDep``). The token only
says *who*; whether that user still exists, is active or is verified is always read
from the database, so changes take effect on the next request.
"""

from typing import Annotated

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError
from app.core.security import decode_access_token
from app.db.session import SessionDep
from app.models import User
from app.repositories import user_repository

# auto_error=False: we raise our own error format instead of FastAPI's default 403.
_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")

_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


async def get_current_user(
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise AppError(
            "NOT_AUTHENTICATED",
            "Missing access token",
            status.HTTP_401_UNAUTHORIZED,
            headers=_BEARER_CHALLENGE,
        )
    user_id = decode_access_token(credentials.credentials)
    user = await user_repository.get_by_id(session, user_id)
    if user is None:  # deleted after the token was issued
        raise AppError(
            "INVALID_TOKEN",
            "Invalid or expired access token",
            status.HTTP_401_UNAUTHORIZED,
            headers=_BEARER_CHALLENGE,
        )
    if not user.is_active:
        raise AppError("ACCOUNT_INACTIVE", "This account is disabled", status.HTTP_403_FORBIDDEN)
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def require_verified(user: CurrentUserDep) -> User:
    """For actions an unverified account may not take (profile and password changes)."""
    if not user.is_email_verified:
        raise AppError(
            "EMAIL_NOT_VERIFIED",
            "Verify your email address to use this feature",
            status.HTTP_403_FORBIDDEN,
        )
    return user


VerifiedUserDep = Annotated[User, Depends(require_verified)]
