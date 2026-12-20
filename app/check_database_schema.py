import sys

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.database import DATABASE_URL, create_database_engine
from app.models import Base


def main() -> None:
    engine = create_database_engine(DATABASE_URL)
    try:
        with engine.connect() as connection:
            migration_context = MigrationContext.configure(
                connection,
                opts={"compare_type": True},
            )
            differences = compare_metadata(migration_context, Base.metadata)
    finally:
        engine.dispose()

    if differences:
        print("Database schema differs from the current SQLAlchemy models:", file=sys.stderr)
        for difference in differences:
            print(f"- {difference!r}", file=sys.stderr)
        raise SystemExit(1)

    print("Database schema matches the current SQLAlchemy models.")


if __name__ == "__main__":
    main()
