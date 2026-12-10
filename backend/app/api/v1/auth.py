"""/api/v1/auth routes. Thin: validate input, call a service, shape the response.

Emails go out through BackgroundTasks, which run after the response is sent and
therefore after the service has committed.
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status

from app.core.rate_limit import EMAIL_REQUEST_LIMIT, REGISTER_LIMIT, limiter
from app.db.session import SessionDep
from app.schemas.auth import (
    MessageResponse,
    RegisterCustomerRequest,
    RegisterCustomerResponse,
    ResendVerificationRequest,
    VerifyEmailRequest,
)
from app.schemas.user import UserRead
from app.services import auth_service
from app.services.email_service import EmailSender, get_email_sender, send_verification_email

router = APIRouter(prefix="/auth", tags=["auth"])

EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]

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
async def verify_email(body: VerifyEmailRequest, session: SessionDep) -> MessageResponse:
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
    mail = await auth_service.resend_verification(session, body.email)
    if mail is not None:
        background.add_task(send_verification_email, sender, mail.to, mail.name, mail.raw_token)
    return MessageResponse(message=RESEND_MESSAGE)
