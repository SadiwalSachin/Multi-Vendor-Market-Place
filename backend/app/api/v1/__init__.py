"""Version 1 of the public API, mounted at /api/v1.

Each module (auth.py, users.py, ...) defines its own APIRouter and is included here,
so main.py only needs ``app.include_router(api_router)``.
"""

from fastapi import APIRouter

api_router = APIRouter(prefix="/api/v1")
