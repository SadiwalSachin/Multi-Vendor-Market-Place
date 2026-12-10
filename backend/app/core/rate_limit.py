"""Rate limits for endpoints that attract brute force or spam.

Two kinds:
- per client IP (slowapi decorators on the routes): over the limit -> 429;
- per email address (``email_quota_allows``) on the endpoints that send email, so a
  botnet with many IPs still cannot flood one inbox. Over that quota the request is
  answered normally but no email is sent: a 429 here would tell an attacker which
  addresses are being targeted, which the generic response is meant to hide.

Storage is in-memory: counters live in this process and reset on restart. With several
workers or servers, point both at Redis so they share one count.
"""

import hashlib

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from limits import parse
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core.config import settings

# Behind a reverse proxy, the client IP is in X-Forwarded-For: run uvicorn with
# --proxy-headers (and trusted --forwarded-allow-ips) so request.client is correct.
limiter = Limiter(
    key_func=get_remote_address,
    enabled=settings.RATE_LIMIT_ENABLED,
    headers_enabled=False,
)

LOGIN_LIMIT = "5/minute"  # password guessing
REFRESH_LIMIT = "30/minute"
REGISTER_LIMIT = "5/hour"
EMAIL_REQUEST_LIMIT = "3/15 minutes"  # resend verification, forgot password
RESET_LIMIT = "10/15 minutes"  # reset-password attempts
VERIFY_EMAIL_LIMIT = "10/15 minutes"  # guessing verification tokens (hopeless, but cheap)
VENDOR_APPLY_LIMIT = "5/hour"  # vendor applications per IP
CHANGE_PASSWORD_LIMIT = "5/15 minutes"  # guessing the current password


EMAIL_QUOTA = "3/15 minutes"  # emails sent to one address, whatever the client IP

_email_storage = MemoryStorage()
_email_window = MovingWindowRateLimiter(_email_storage)
_email_quota = parse(EMAIL_QUOTA)


def email_quota_allows(purpose: str, normalized_email: str) -> bool:
    """Count one request for (purpose, address); False once the quota is used up.

    The key is a SHA-256 of the address, so raw emails never sit in the counter store.
    Follows ``limiter.enabled``, so tests and settings switch both kinds together.
    """
    if not limiter.enabled:
        return True
    key = hashlib.sha256(normalized_email.encode()).hexdigest()
    return _email_window.hit(_email_quota, "email", purpose, key)


def reset_email_quota() -> None:
    _email_storage.reset()


async def _rate_limit_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RateLimitExceeded)
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={
            "error": {
                "code": "RATE_LIMITED",
                "message": f"Too many requests: limit is {exc.detail}. Try again later.",
            }
        },
    )


def register_rate_limiting(app: FastAPI) -> None:
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
