from httpx import AsyncClient

from app.db.session import check_db_connection


async def test_db_connection() -> None:
    assert await check_db_connection() is True


async def test_health_endpoint(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}
