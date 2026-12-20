from datetime import datetime, timezone

from sqlalchemy import select

from app.main import app
from app.models import Base, Customer, Payment, PaymentStatus


def seed_demo_data() -> None:
    with app.state.session_factory() as session:
        Base.metadata.create_all(bind=session.get_bind())
        customer = session.scalar(
            select(Customer).where(Customer.customer_number == "ISP-1001")
        )
        if customer is None:
            customer = Customer(
                customer_number="ISP-1001",
                name="Alex Morgan",
                email="alex.morgan@example.test",
            )
            session.add(customer)
            session.flush()

        payment_id = session.scalar(
            select(Payment.id)
            .where(Payment.customer_id == customer.id)
            .limit(1)
        )
        if payment_id is None:
            session.add(
                Payment(
                    customer_id=customer.id,
                    amount_cents=7500,
                    currency="USD",
                    status=PaymentStatus.PAID,
                    paid_at=datetime.now(timezone.utc),
                )
            )
        session.commit()
        print(f"Created demo customer {customer.customer_number} (id={customer.id})")


if __name__ == "__main__":
    seed_demo_data()
