"""Per-IP rate limits (slowapi) for endpoints that attract brute force or spam.

Storage is in-memory: counters live in this process and reset on restart. With several
workers or servers, point ``storage_uri`` at Redis so they share one count.
"""

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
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
CHANGE_PASSWORD_LIMIT = "5/15 minutes"  # guessing the current password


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
