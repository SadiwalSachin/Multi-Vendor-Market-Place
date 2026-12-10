"""All communication with Resend. Routes never call Resend directly.

Sending is scheduled as a FastAPI background task AFTER the database commit: a
transaction can be rolled back, an email cannot be unsent. Failures are logged
(without the link or token) and the user can request another email.
"""

import logging
from typing import Protocol
from urllib.parse import quote

import resend

from app.core.config import settings
from app.services.email_templates import EmailContent, password_reset_email, verification_email

logger = logging.getLogger("app.email")


class EmailSender(Protocol):
    def send(self, to: str, content: EmailContent) -> None: ...


class ResendEmailSender:
    """Sends through the Resend API (synchronous SDK; background tasks run it in a
    worker thread, so it does not block the event loop)."""

    def __init__(self, api_key: str, from_email: str) -> None:
        self._api_key = api_key
        self._from = from_email

    def send(self, to: str, content: EmailContent) -> None:
        resend.api_key = self._api_key
        resend.Emails.send(
            {
                "from": self._from,
                "to": [to],
                "subject": content.subject,
                "html": content.html,
                "text": content.text,
            }
        )


class DisabledEmailSender:
    """Used when RESEND_API_KEY is empty: logs that an email was skipped, never the link."""

    def send(self, to: str, content: EmailContent) -> None:
        logger.warning("Email not sent (RESEND_API_KEY not set): %s", content.subject)


def get_email_sender() -> EmailSender:
    """FastAPI dependency; tests override it with a fake that records emails."""
    api_key = settings.RESEND_API_KEY.get_secret_value()
    if not api_key or not settings.RESEND_FROM_EMAIL:
        return DisabledEmailSender()
    return ResendEmailSender(api_key, settings.RESEND_FROM_EMAIL)


def build_link(path: str, raw_token: str) -> str:
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}/{path}?token={quote(raw_token)}"


def send_verification_email(sender: EmailSender, to: str, name: str, raw_token: str) -> None:
    """Background task. Swallows and logs errors: the account already exists, and the
    user can use 'resend verification'. Nothing sensitive goes into the log."""
    content = verification_email(
        name, build_link("verify-email", raw_token), settings.EMAIL_VERIFICATION_EXPIRE_HOURS
    )
    try:
        sender.send(to, content)
    except Exception as exc:
        # Only the error type: provider messages can echo the recipient address.
        logger.error("Sending verification email failed: %s", type(exc).__name__)


def send_password_reset_email(sender: EmailSender, to: str, name: str, raw_token: str) -> None:
    """Background task, same error handling as the verification email."""
    content = password_reset_email(
        name, build_link("reset-password", raw_token), settings.PASSWORD_RESET_EXPIRE_MINUTES
    )
    try:
        sender.send(to, content)
    except Exception as exc:
        # Only the error type: provider messages can echo the recipient address.
        logger.error("Sending password reset email failed: %s", type(exc).__name__)
