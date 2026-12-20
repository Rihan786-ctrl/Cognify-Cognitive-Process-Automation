from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app.database import create_database_engine
from app.main import create_app


EXPECTED_TABLES = {
    "automation_logs",
    "conversation_messages",
    "conversations",
    "customer_credentials",
    "customers",
    "escalations",
    "payments",
    "ticket_idempotency_keys",
    "tickets",
}


def test_application_startup_does_not_create_schema(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'startup.db'}"
    application = create_app(database_url)
    with TestClient(application) as client:
        assert client.get("/api/v1/health").status_code == 200

    engine = create_database_engine(database_url)
    try:
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


def test_initial_migration_upgrades_and_downgrades_disposable_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setenv("COGNIFY_DATABASE_URL", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))

    command.upgrade(config, "head")

    engine = create_database_engine(database_url)
    try:
        assert EXPECTED_TABLES.issubset(set(inspect(engine).get_table_names()))
    finally:
        engine.dispose()
    command.check(config)

    command.downgrade(config, "base")

    engine = create_database_engine(database_url)
    try:
        assert EXPECTED_TABLES.isdisjoint(set(inspect(engine).get_table_names()))
    finally:
        engine.dispose()
