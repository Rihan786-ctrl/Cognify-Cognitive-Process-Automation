# Cognify database migrations

Cognify uses Alembic to manage application database changes. Normal API startup,
demo seeding, and role management do not create or alter tables. Apply
migrations before starting the API or running those commands:

```powershell
python -m alembic upgrade head
python -m alembic current
```

By default, the database is `data/cognify.db`. The `COGNIFY_DATABASE_URL`
environment variable overrides that URL. Alembic loads the same project
configuration and SQLAlchemy metadata as the application. SQLite migrations
use batch mode for future table alterations.

## Create and test migrations

For initial schema generation, point Alembic at an empty disposable database:

```powershell
$env:COGNIFY_DATABASE_URL = "sqlite:///./data/cognify_migration.db"
python -m alembic revision --autogenerate -m "create cognify schema"
```

Review the generated file in `migrations/versions/`; autogenerate creates a
candidate migration, not a guarantee of correctness. Verify it contains the
expected tables and no unintended drops before applying it:

```powershell
python -m alembic upgrade head
python -m alembic current
python -m alembic history
python -m alembic check
Remove-Item Env:COGNIFY_DATABASE_URL
```

The migration test suite also upgrades and downgrades a disposable SQLite
database. Never use a disposable-database downgrade procedure against customer
data.

## Existing databases

Back up the existing database before adopting a migration history. Stop the
API before a file copy, or use SQLite's online backup API if it may still be
open. Confirm the full schema matches the initial migration before stamping:

```powershell
Remove-Item Env:COGNIFY_DATABASE_URL -ErrorAction SilentlyContinue
python -m app.check_database_schema
# Continue only if the schema check reports a match.
python -m alembic stamp head
python -m alembic current
python -m alembic check
```

`stamp` records a revision; it does not create missing tables or repair schema
differences. Do not stamp a database that is missing expected tables or has
unreviewed column/index/type differences. Reconcile such a database with a
reviewed, data-preserving migration first. Keep the backup until the migrated
application and its data have been verified.

After adding a model change, generate and review a migration, then apply it
with `python -m alembic upgrade head`. Avoid editing an already-applied
migration; create a new revision instead.
