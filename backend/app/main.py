"""FastAPI application entry point"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1 import api_router
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.rate_limit import register_rate_limiting
from app.db.session import SessionDep, check_db_connection, engine

logging.basicConfig(level=logging.DEBUG if settings.DEBUG else logging.INFO)
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        await check_db_connection()
        logger.info("Database connection OK (%s)", settings.POSTGRES_DB)
    except Exception as exc:  # do not crash; /health reports the state
        logger.error("Database connection failed on startup: %s", exc)
    yield
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    debug=settings.DEBUG,
    lifespan=lifespan,
)
# Browsers may call the API from these origins, with cookies. allow_credentials
# forbids "*", so the origins are listed explicitly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
register_error_handlers(app)
register_rate_limiting(app)
app.include_router(api_router)


@app.get("/health", tags=["health"])
async def health(session: SessionDep) -> JSONResponse:
    try:
        await session.exec(text("SELECT 1"))  # type: ignore[call-overload]
    except Exception:
        logger.exception("Health check: database unavailable")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "database": "unavailable"},
        )
    return JSONResponse(content={"status": "ok", "database": "connected"})
