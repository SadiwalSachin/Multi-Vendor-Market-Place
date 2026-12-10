"""The error envelope: AppError and validation errors share one shape and leak no input."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field

from app.core.errors import AppError, register_error_handlers


class _Body(BaseModel):
    email: str
    password: str = Field(min_length=8)


@pytest.fixture
async def mini_client() -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/boom")
    async def boom() -> None:
        raise AppError("SOMETHING_WRONG", "Something went wrong", 409)

    @app.post("/echo")
    async def echo(body: _Body) -> dict[str, str]:
        return {"ok": "yes"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_app_error_envelope(mini_client: AsyncClient) -> None:
    response = await mini_client.get("/boom")
    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "SOMETHING_WRONG", "message": "Something went wrong"}
    }


async def test_validation_error_envelope_does_not_echo_input(mini_client: AsyncClient) -> None:
    response = await mini_client.post("/echo", json={"email": "a@b.co", "password": "s3cr"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"][0]["field"] == "password"
    assert "s3cr" not in response.text  # FastAPI's default 422 would include it
