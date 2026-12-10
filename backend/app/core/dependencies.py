"""Shared FastAPI dependencies for authentication and authorisation.

Every protected route uses ``CurrentUserDep`` (or ``VerifiedUserDep``). The token only
says *who*; whether that user still exists, is active or is verified is always read
from the database, so changes take effect on the next request.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError
from app.core.security import decode_access_token
from app.db.session import SessionDep
from app.models import User, Vendor, VendorStatus
from app.models.enums import UserRole
from app.repositories import user_repository, vendor_repository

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


def require_role(*roles: UserRole) -> Callable[[User], Awaitable[User]]:
    """Build a dependency that admits only users whose role (read from the database,
    never from the token) is one of ``roles``.

    Usage: ``admin: Annotated[User, Depends(require_role(UserRole.ADMIN))]``
    or as a route-level guard: ``dependencies=[Depends(require_role(UserRole.VENDOR))]``.
    """
    allowed = frozenset(roles)

    async def _check(user: CurrentUserDep) -> User:
        if user.role not in allowed:
            raise AppError(
                "FORBIDDEN_ROLE",
                "You do not have permission to perform this action",
                status.HTTP_403_FORBIDDEN,
            )
        return user

    return _check


AdminDep = Annotated[User, Depends(require_role(UserRole.ADMIN))]
VendorDep = Annotated[User, Depends(require_role(UserRole.VENDOR))]


async def require_approved_vendor(user: VendorDep, session: SessionDep) -> Vendor:
    """For selling operations (products, inventory, vendor orders): the VENDOR role is
    not enough, the application must be APPROVED *now*. Status is read from the
    database on every request, so a decision takes effect on the next call even
    though the access token is unchanged. Returns the vendor profile, not the user.
    """
    assert user.id is not None
    vendor = await vendor_repository.get_by_user_id(session, user.id)
    if vendor is None:
        raise AppError(
            "VENDOR_PROFILE_NOT_FOUND",
            "No vendor profile for this account",
            status.HTTP_404_NOT_FOUND,
        )
    if vendor.status != VendorStatus.APPROVED:
        raise AppError(
            "VENDOR_NOT_APPROVED",
            f"Your vendor application is {vendor.status.value.lower()}; selling needs approval",
            status.HTTP_403_FORBIDDEN,
        )
    return vendor


ApprovedVendorDep = Annotated[Vendor, Depends(require_approved_vendor)]
