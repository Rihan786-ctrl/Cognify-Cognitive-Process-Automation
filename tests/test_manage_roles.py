import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import manage_roles
from app.database import create_database_engine
from app.models import Base, Customer, CustomerCredential, CustomerRole


def test_role_command_requires_an_applied_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    database_url = f"sqlite:///{tmp_path / 'unmigrated.db'}"

    monkeypatch.setattr(manage_roles, "DATABASE_URL", database_url)
    monkeypatch.setattr(
        sys,
        "argv",
        ["app.manage_roles", "--email", "unknown@example.test", "--role", "agent"],
    )

    with pytest.raises(SystemExit) as exit_error:
        manage_roles.main()

    assert exit_error.value.code == 2
    assert "alembic upgrade head" in capsys.readouterr().err


def test_role_command_grants_registered_account_staff_role(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'registered.db'}"
    engine = create_database_engine(database_url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE alembic_version "
                "(version_num VARCHAR(32) NOT NULL)"
            )
        )
        connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('test-head')")
        )
    with Session(engine) as db:
        customer = Customer(
            customer_number="CUS-ROLE-TEST",
            name="Role Test",
            email="role.test@example.test",
        )
        db.add(customer)
        db.flush()
        db.add(
            CustomerCredential(
                customer_id=customer.id,
                password_hash="test-hash",
                role=CustomerRole.CUSTOMER,
            )
        )
        db.commit()
    engine.dispose()

    monkeypatch.setattr(manage_roles, "DATABASE_URL", database_url)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "app.manage_roles",
            "--email",
            "ROLE.TEST@example.test",
            "--role",
            "agent",
        ],
    )

    manage_roles.main()

    engine = create_database_engine(database_url)
    try:
        with Session(engine) as db:
            credential = db.query(CustomerCredential).one()
            assert credential.role == CustomerRole.AGENT
    finally:
        engine.dispose()
