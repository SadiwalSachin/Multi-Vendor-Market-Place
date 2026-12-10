"""Pydantic request/response schemas (the API contract), kept apart from table models
so that internal columns such as password_hash can never leak into a response."""
