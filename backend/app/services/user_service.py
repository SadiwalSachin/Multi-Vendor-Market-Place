"""Use cases for the logged-in user's own account (profile and password)."""

from fastapi import status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.security import check_password_policy, hash_password, verify_password
from app.models import User
from app.repositories import token_repository, user_repository
from app.schemas.user import UpdateProfileRequest
from app.services.auth_service import password_reused


async def update_profile(session: AsyncSession, user: User, data: UpdateProfileRequest) -> User:
    # exclude_unset: a field the client didn't send stays as it is; an explicit null
    # (phone, address) clears it. The schema already rejected unknown fields.
    changes = data.model_dump(exclude_unset=True)
    user = await user_repository.update_fields(session, user, changes)
    await session.commit()
    return user


async def change_password(
    session: AsyncSession, user: User, current_password: str, new_password: str
) -> None:
    """Re-check the current password (a stolen access token alone isn't enough),
    apply the policy, store the new hash and sign out every device."""
    if not verify_password(user.password_hash, current_password):
        raise AppError(
            "INVALID_CURRENT_PASSWORD",
            "Current password is incorrect",
            status.HTTP_400_BAD_REQUEST,
        )
    check_password_policy(new_password, user.email)
    if current_password == new_password:
        raise password_reused()

    assert user.id is not None
    await user_repository.set_password_hash(session, user.id, hash_password(new_password))
    await token_repository.revoke_all_refresh_tokens(session, user.id)
    await token_repository.delete_unused_reset_tokens(session, user.id)  # old links die
    await session.commit()
