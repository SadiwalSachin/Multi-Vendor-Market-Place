"""/api/v1/users routes: the logged-in user's own account.

Both routes need a verified email (``VerifiedUserDep``): an unverified account can log
in and look around, but not change its profile or password (decision A03).
"""

from fastapi import APIRouter, Request, Response

from app.core.cookies import clear_refresh_cookie
from app.core.dependencies import VerifiedUserDep
from app.core.rate_limit import CHANGE_PASSWORD_LIMIT, limiter
from app.db.session import SessionDep
from app.schemas.auth import MessageResponse
from app.schemas.user import ChangePasswordRequest, UpdateProfileRequest, UserRead
from app.services import user_service

router = APIRouter(prefix="/users", tags=["users"])


@router.patch("/me", response_model=UserRead)
async def update_me(
    body: UpdateProfileRequest, user: VerifiedUserDep, session: SessionDep
) -> UserRead:
    return UserRead.model_validate(await user_service.update_profile(session, user, body))


@router.patch("/me/password", response_model=MessageResponse)
@limiter.limit(CHANGE_PASSWORD_LIMIT)
async def change_my_password(
    request: Request,
    response: Response,
    body: ChangePasswordRequest,
    user: VerifiedUserDep,
    session: SessionDep,
) -> MessageResponse:
    await user_service.change_password(session, user, body.current_password, body.new_password)
    # Every refresh token was revoked, this device's included: drop its cookie too.
    clear_refresh_cookie(response)
    return MessageResponse(message="Password changed. Please log in again on your devices.")
