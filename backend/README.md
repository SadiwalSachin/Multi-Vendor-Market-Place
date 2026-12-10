# Marketplace Backend

Backend for a multi-vendor e-commerce marketplace.

**Stack:** Python 3.12 · FastAPI · PostgreSQL 16 · SQLModel (async SQLAlchemy + asyncpg) · Alembic · Docker Compose

> **Current milestone:** authentication and user management. The schema (14 tables, 4
> migrations) and the 11 auth and profile endpoints below are in place. Vendor, catalogue,
> checkout, payment and admin APIs come in later milestones.

## Database schema

`users` · `vendors` · `categories` · `products` · `vendor_products` · `orders` · `vendor_orders` ·
`order_items` · `payments` · `commissions` · `settlements`, plus the auth token tables
`refresh_tokens`, `email_verification_tokens` and `password_reset_tokens`. These are defined in `app/models/`, with
role and status columns stored as native PostgreSQL ENUM types (`app/models/enums.py`), and created
by the migration `alembic/versions/994574e9ba78_initial_schema.py`.

## Project structure

```
backend/
├── app/
│   ├── main.py            # FastAPI app, CORS, error handlers, routers, GET /health
│   ├── api/v1/            # routers: auth.py, users.py (thin: validate, call a service)
│   ├── core/              # config, security (Argon2id, JWT), errors, dependencies,
│   │                      # cookies (refresh cookie + Origin check), rate_limit
│   ├── schemas/           # Pydantic request/response models
│   ├── services/          # use cases; each owns its transaction; email (Resend)
│   ├── repositories/      # queries, atomic UPDATE ... RETURNING; never commit
│   ├── db/session.py      # async engine, session factory, get_session / SessionDep
│   ├── db/base.py         # SQLModel metadata used by Alembic
│   └── models/            # SQLModel table models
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

## Authentication API

Base URL `/api/v1`. Interactive docs: http://localhost:8000/docs.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/auth/register/customer` | public | Create a customer account and email a verification link (201) |
| POST | `/auth/verify-email` | public | Verify the email with the token from the link |
| POST | `/auth/resend-verification` | public | Send a new verification link (same reply for every email) |
| POST | `/auth/login` | public | Returns an access token; sets the refresh-token cookie |
| POST | `/auth/refresh` | refresh cookie | Rotates the refresh token and returns a new access token |
| POST | `/auth/logout` | refresh cookie | Ends this session and clears the cookie (always 204) |
| GET | `/auth/me` | Bearer | The current user's profile |
| POST | `/auth/forgot-password` | public | Email a password-reset link (same reply for every email) |
| POST | `/auth/reset-password` | public | Set a new password with the reset token; ends every session |
| PATCH | `/users/me` | Bearer + verified email | Update name, phone (E.164) or default address |
| PATCH | `/users/me/password` | Bearer + verified email | Change password (current one required); ends every session |

**Tokens.** The access token is a JWT (HS256, 15 minutes), sent as
`Authorization: Bearer <token>`. Its claims are only `sub` (user id), `type`, `iat`, `exp`
and a unique `jti`. The refresh token is an opaque random string (7 days)
in an `HttpOnly`, `SameSite=Strict` cookie limited to `/api/v1/auth`; only its SHA-256
hash is stored. Every refresh replaces it. Presenting an already-replaced token is
treated as theft, and every session that came from that login is ended.
Browser clients must send requests with credentials (`fetch(..., {credentials: "include"})`)
from an origin listed in `CORS_ORIGINS`, and should not call `/auth/refresh` twice at once.

**Unverified accounts** can log in and use `/auth/me`, but `PATCH /users/me` and
`PATCH /users/me/password` return `403 EMAIL_NOT_VERIFIED`. Completing a password reset
also verifies the email.

**Errors** always look like `{"error": {"code": "...", "message": "..."}}`. Validation
errors add `details` (field and message, never the submitted value). Common codes:
`VALIDATION_ERROR`, `WEAK_PASSWORD`, `PASSWORD_REUSED`, `EMAIL_ALREADY_REGISTERED` (409),
`INVALID_CREDENTIALS` (401), `INVALID_TOKEN`, `NOT_AUTHENTICATED` (401),
`ACCOUNT_INACTIVE` (403), `EMAIL_NOT_VERIFIED` (403), `FORBIDDEN_ROLE` (403), `ORIGIN_NOT_ALLOWED` (403),
`INVALID_CURRENT_PASSWORD` (400), `RATE_LIMITED` (429).

**Passwords** must be 8 to 128 characters and must not contain the part of your email
before the `@`. They are used exactly as typed (no trimming) and stored as Argon2id hashes.

**Rate limits** (per IP, in memory): login 5/min, register 5/hour, verify-email 10 per
15 min, resend-verification and forgot-password 3 per 15 min, reset-password 10 per 15 min,
change-password 5 per 15 min, refresh 30/min. Resend-verification and forgot-password
also allow at most 3 emails per **address** per 15 min, from any IP. Over that quota
the reply stays the same but no email is sent, so the quota never reveals which addresses
exist or are targeted. With several workers, use Redis storage instead. Behind a proxy, run
uvicorn with `--proxy-headers`.

**Email (Resend).** Set `RESEND_API_KEY` and `RESEND_FROM_EMAIL` (an address on your verified
domain) in `.env`. Without a key, emails are skipped and a warning is logged (never the link).
Links point to `FRONTEND_BASE_URL/verify-email?token=...` and `/reset-password?token=...`;
the frontend pages read the token and POST it to the API.

**Roles.** Role checks use `require_role(...)` from `app/core/dependencies.py` (ready-made:
`AdminDep`, `VendorDep`). The role is read from the database on every request, never from
the token, so a role change applies on the next request.

**Email delivery** happens in a background task after the database commit. If sending
fails, the account stays as it is and the user can request another email. An outbox
table with a retry worker would make delivery survive crashes; it is not built yet.

**Production settings:** `COOKIE_SECURE=true` (HTTPS), a long random `JWT_SECRET_KEY`,
`CORS_ORIGINS` set to the real frontend origin, and `DB_ECHO=false`.

### Quick try with curl

```powershell
curl.exe -X POST localhost:8000/api/v1/auth/register/customer -H "Content-Type: application/json" -d '{\"name\":\"Asha\",\"email\":\"asha@example.com\",\"password\":\"correct horse battery\"}'
curl.exe -c jar.txt -X POST localhost:8000/api/v1/auth/login -H "Content-Type: application/json" -d '{\"email\":\"asha@example.com\",\"password\":\"correct horse battery\"}'
curl.exe -b jar.txt -c jar.txt -X POST localhost:8000/api/v1/auth/refresh
```

## Create an admin account

Registration only creates customers. Admins are created from the command line:

```powershell
python -m app.cli create-admin --email admin@example.com --name "Site Admin"
```

It asks for the password twice (it is never accepted as an argument, so it stays out of
shell history). For scripts, pipe one line in and add `--password-stdin`. The account is
created active and email-verified; an email that already exists is refused.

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
(`alembic upgrade head`). Most tests run inside a transaction that is rolled back, and API
tests use that same session plus a fake email sender, so nothing is emailed and no rows are
left behind. The few concurrency tests commit real rows and delete them afterwards.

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
