# Marketplace Backend

Backend for a multi-vendor e-commerce marketplace.

**Stack:** Python 3.12 · FastAPI · PostgreSQL 16 · SQLModel (async SQLAlchemy + asyncpg) · Alembic · Docker Compose

> **Current milestone:** project setup + database design. The scaffold (configuration, async DB
> engine/session, Alembic, `/health`) and all 11 table models with the initial migration are in
> place. API routers, auth, checkout, payment integration and Redis come in later milestones.

## Database schema

`users` · `vendors` · `categories` · `products` · `vendor_products` · `orders` · `vendor_orders` ·
`order_items` · `payments` · `commissions` · `settlements`. These are defined in `app/models/`, with
role and status columns stored as native PostgreSQL ENUM types (`app/models/enums.py`), and created
by the migration `alembic/versions/994574e9ba78_initial_schema.py`.

## Project structure

```
backend/
├── app/
│   ├── main.py            # FastAPI app, lifespan (DB ping), GET /health
│   ├── core/config.py     # Settings (pydantic-settings, reads .env)
│   ├── db/session.py      # async engine, session factory, get_session / SessionDep
│   ├── db/base.py         # SQLModel metadata used by Alembic
│   └── models/            # SQLModel table models (next milestone)
├── alembic/               # migrations (async env.py, uses app settings + metadata)
├── tests/                 # pytest + pytest-asyncio
├── .env.example
├── docker-compose.yml     # PostgreSQL only
├── Dockerfile             # app image (not used by compose yet)
└── pyproject.toml
```

## Prerequisites

- Python 3.12+
- Docker Desktop (with Docker Compose)

## Setup (Windows PowerShell)

Run everything from the `backend/` folder.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
Copy-Item .env.example .env   # then edit the values in .env
```

On macOS/Linux, activate the venv with `source .venv/bin/activate` and copy with `cp .env.example .env`.

## Start PostgreSQL

```powershell
docker compose up -d
docker compose ps        # wait for "healthy"
```

Docker Compose reads the `POSTGRES_*` values from `.env`, which the app uses too.

## Run the API

```powershell
uvicorn app.main:app --reload
```

- Health check: http://localhost:8000/health returns `{"status": "ok", "database": "connected"}`
- OpenAPI docs: http://localhost:8000/docs

## Database migrations (Alembic)

Alembic reads the database URL from `app.core.config.settings` and the table metadata from
`app.db.base`. Once models exist, import them in `app/models/__init__.py` and enable the import in
`app/db/base.py`.

```powershell
alembic revision --autogenerate -m "initial schema"   # always review the generated file
alembic upgrade head
alembic downgrade -1
alembic current
```

## Tests and linting

Tests need the PostgreSQL container running **and the schema migrated**
(`alembic upgrade head`). Model tests run inside a transaction that is rolled back,
so they leave no rows behind in the dev database.

```powershell
alembic upgrade head
pytest
ruff check .
ruff format .
```

## Pre-commit

`.pre-commit-config.yaml` sits at the repository root. After `git init`, run:

```powershell
pre-commit install
```

## Stop PostgreSQL

```powershell
docker compose down        # keeps data
docker compose down -v     # also deletes the database volume
```
