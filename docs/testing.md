# Testing Cognify

Run the test suite from the project root:

```powershell
python -m pytest
```

Tests use the shared `client` fixture in `tests/conftest.py`. It creates a new
FastAPI app backed by `sqlite://` for each test. The app factory configures
SQLite's in-memory connection pool and provides the session factory through
FastAPI's `get_db` dependency, keeping test records separate from
`data/cognify.db`. The fixture creates the test schema with SQLAlchemy
metadata; normal application startup uses Alembic instead. The file-backed
conversation persistence and migration tests use their own temporary
databases.

To see line coverage:

```powershell
python -m pytest --cov=app --cov-report=term-missing
```

The health endpoint currently returns `{"status": "ok"}`; health checks should
assert the API's actual response contract.

## Authentication tests and local setup

The test fixtures set a temporary JWT secret and use an isolated in-memory
database. For local API use, copy `.env.example` to `.env` and set a unique
`JWT_SECRET_KEY` of at least 32 characters before starting the server.
Register with `POST /api/v1/auth/register`, then use
`POST /api/v1/auth/token` in Swagger's **Authorize** dialog. Run
`python -m app.manage_roles --email <registered-email> --role agent` to
provision an agent locally; use `--role admin` for an administrator. No public
API grants these roles.

Security tests cover password hashing, duplicate registration, invalid
credentials and tokens, role boundaries, and startup without a JWT secret.

## Migration commands

Run `python -m alembic upgrade head` before using the application with a local
database. See [migrations.md](./migrations.md) for safe initial setup,
autogeneration, and existing-database adoption.
