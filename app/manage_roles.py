import argparse

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import sessionmaker

from app.database import DATABASE_URL, create_database_engine
from app.models import Customer, CustomerCredential, CustomerRole


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Grant a registered Cognify account a staff role."
    )
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", choices=("agent", "admin"), required=True)
    arguments = parser.parse_args()

    engine = create_database_engine(DATABASE_URL)
    try:
        if not inspect(engine).has_table("alembic_version"):
            parser.error("Run `alembic upgrade head` before managing account roles.")
        session_factory = sessionmaker(bind=engine, autoflush=False)
        with session_factory() as db:
            statement = (
                select(CustomerCredential)
                .join(Customer, Customer.id == CustomerCredential.customer_id)
                .where(func.lower(Customer.email) == arguments.email.strip().casefold())
            )
            credential = db.scalar(statement)
            if credential is None:
                parser.error("No registered account exists for that email.")
            credential.role = CustomerRole(arguments.role)
            db.commit()
        print(f"Granted the {arguments.role} role to the registered account.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
