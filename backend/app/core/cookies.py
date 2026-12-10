"""The refresh-token cookie and the CSRF Origin check that protects it.

The cookie is HttpOnly (JavaScript can't read it), SameSite=Strict (not sent on
requests started by other sites) and scoped to /api/v1/auth, so it travels only to
the endpoints that need it, never to the rest of the API.
"""

from fastapi import Request, Response, status

from app.core.config import settings
from app.core.errors import AppError

REFRESH_COOKIE = "refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=raw_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="strict",
    )


def clear_refresh_cookie(response: Response) -> None:
    # Must use the same path (and flags) as when it was set, or the browser keeps it.
    response.delete_cookie(
        key=REFRESH_COOKIE,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="strict",
    )


def clear_cookie_header() -> dict[str, str]:
    """A Set-Cookie header that deletes the cookie, for error responses (AppError)."""
    response = Response()
    clear_refresh_cookie(response)
    return {"set-cookie": response.headers["set-cookie"]}


def check_origin(request: Request) -> None:
    """CSRF defence in depth for the cookie-authenticated endpoints.

    Browsers send an Origin header on POST requests. If it's present it must be one
    of CORS_ORIGINS or the API's own origin (Swagger UI at /docs). A missing Origin
    means a non-browser client (curl, mobile app, tests), which can't ride on a
    victim's cookies anyway.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return
    own_origin = f"{request.url.scheme}://{request.url.netloc}"
    if origin.rstrip("/") not in {*settings.cors_origins, own_origin}:
        raise AppError(
            "ORIGIN_NOT_ALLOWED", "Request origin not allowed", status.HTTP_403_FORBIDDEN
        )
