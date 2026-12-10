"""/api/v1/auth routes. Thin: validate input, call a service, shape the response.

Emails go out through BackgroundTasks, which run after the response is sent and
therefore after the service has committed.
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, Request, Response, status

from app.core.config import settings
from app.core.cookies import (
    REFRESH_COOKIE,
    check_origin,
    clear_cookie_header,
    clear_refresh_cookie,
    set_refresh_cookie,
)
from app.core.dependencies import CurrentUserDep
from app.core.errors import AppError
from app.core.rate_limit import (
    EMAIL_REQUEST_LIMIT,
    LOGIN_LIMIT,
    REFRESH_LIMIT,
    REGISTER_LIMIT,
    RESET_LIMIT,
    VERIFY_EMAIL_LIMIT,
    email_quota_allows,
    limiter,
)
from app.core.security import normalize_email
from app.db.session import SessionDep
from app.schemas.auth import (
    AccessTokenResponse,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    RegisterCustomerRequest,
    RegisterCustomerResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
)
from app.schemas.user import UserRead
from app.services import auth_service
from app.services.email_service import (
    EmailSender,
    get_email_sender,
    send_password_reset_email,
    send_verification_email,
)

router = APIRouter(prefix="/auth", tags=["auth"])

EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]

ACCESS_TOKEN_SECONDS = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

RESEND_MESSAGE = (
    "If an unverified account exists for this email, a new verification link has been sent."
)


@router.post(
    "/register/customer",
    status_code=status.HTTP_201_CREATED,
    response_model=RegisterCustomerResponse,
    responses={409: {"description": "Email already registered"}},
)
@limiter.limit(REGISTER_LIMIT)
async def register_customer(
    request: Request,  # required by slowapi to find the client IP
    body: RegisterCustomerRequest,
    session: SessionDep,
    background: BackgroundTasks,
    sender: EmailSenderDep,
) -> RegisterCustomerResponse:
    user, mail = await auth_service.register_customer(session, body)
    background.add_task(send_verification_email, sender, mail.to, mail.name, mail.raw_token)
    return RegisterCustomerResponse(
        message="Account created. Check your email to verify your address.",
        user=UserRead.model_validate(user),
    )


@router.post("/verify-email", response_model=MessageResponse)
@limiter.limit(VERIFY_EMAIL_LIMIT)
async def verify_email(
    request: Request, body: VerifyEmailRequest, session: SessionDep
) -> MessageResponse:
    return MessageResponse(message=await auth_service.verify_email(session, body.token))


@router.post("/resend-verification", response_model=MessageResponse)
@limiter.limit(EMAIL_REQUEST_LIMIT)
async def resend_verification(
    request: Request,
    body: ResendVerificationRequest,
    session: SessionDep,
    background: BackgroundTasks,
    sender: EmailSenderDep,
) -> MessageResponse:
    # Over the per-address quota: same reply, nothing issued or sent (see rate_limit.py).
    if not email_quota_allows("verify", normalize_email(body.email)):
        return MessageResponse(message=RESEND_MESSAGE)
    mail = await auth_service.resend_verification(session, body.email)
    if mail is not None:
        background.add_task(send_verification_email, sender, mail.to, mail.name, mail.raw_token)
    return MessageResponse(message=RESEND_MESSAGE)


# ---------------------------------------------------------------- sessions (M3)
@router.post(
    "/login",
    response_model=LoginResponse,
    responses={401: {"description": "Invalid email or password"}, 403: {"description": "Disabled"}},
)
@limiter.limit(LOGIN_LIMIT)
async def login(
    request: Request, body: LoginRequest, session: SessionDep, response: Response
) -> LoginResponse:
    user, tokens = await auth_service.login(session, body.email, body.password)
    set_refresh_cookie(response, tokens.refresh_token)
    return LoginResponse(
        access_token=tokens.access_token,
        expires_in=ACCESS_TOKEN_SECONDS,
        user=UserRead.model_validate(user),
    )


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    dependencies=[Depends(check_origin)],
    responses={401: {"description": "Missing, invalid, expired or reused refresh token"}},
)
@limiter.limit(REFRESH_LIMIT)
async def refresh(
    request: Request,
    session: SessionDep,
    response: Response,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> AccessTokenResponse:
    try:
        if not refresh_token:
            raise AppError("INVALID_TOKEN", "Missing refresh token", status.HTTP_401_UNAUTHORIZED)
        tokens = await auth_service.refresh(session, refresh_token)
    except AppError as exc:
        # A dead cookie is useless to the client: delete it with the error.
        exc.headers = {**(exc.headers or {}), **clear_cookie_header()}
        raise
    set_refresh_cookie(response, tokens.refresh_token)
    return AccessTokenResponse(access_token=tokens.access_token, expires_in=ACCESS_TOKEN_SECONDS)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(check_origin)],
)
async def logout(
    session: SessionDep,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> Response:
    await auth_service.logout(session, refresh_token)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUserDep) -> UserRead:
    return UserRead.model_validate(user)


# ---------------------------------------------------------------- password reset (M4)
FORGOT_MESSAGE = "If an account exists for this email, a password reset link has been sent."


@router.post("/forgot-password", response_model=MessageResponse)
@limiter.limit(EMAIL_REQUEST_LIMIT)
async def forgot_password(
    request: Request,
    body: ForgotPasswordRequest,
    session: SessionDep,
    background: BackgroundTasks,
    sender: EmailSenderDep,
) -> MessageResponse:
    if not email_quota_allows("reset", normalize_email(body.email)):
        return MessageResponse(message=FORGOT_MESSAGE)
    mail = await auth_service.forgot_password(session, body.email)
    if mail is not None:
        background.add_task(send_password_reset_email, sender, mail.to, mail.name, mail.raw_token)
    return MessageResponse(message=FORGOT_MESSAGE)


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    responses={400: {"description": "Invalid or expired link"}},
)
@limiter.limit(RESET_LIMIT)
async def reset_password(
    request: Request, body: ResetPasswordRequest, session: SessionDep
) -> MessageResponse:
    await auth_service.reset_password(session, body.token, body.new_password)
    return MessageResponse(message="Password updated. Please log in with your new password.")
