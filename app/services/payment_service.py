from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Customer, Payment, PaymentStatus, utc_now


def create_payment(
    db: Session,
    *,
    customer_id: int,
    amount_cents: int,
    currency: str,
    status: PaymentStatus,
) -> Payment:
    payment = Payment(
        customer_id=customer_id,
        amount_cents=amount_cents,
        currency=currency,
        status=status,
        paid_at=utc_now() if status == PaymentStatus.PAID else None,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return payment


def list_customer_payments(db: Session, customer_id: int) -> list[Payment]:
    statement = (
        select(Payment)
        .where(Payment.customer_id == customer_id)
        .order_by(Payment.created_at.desc(), Payment.id.desc())
    )
    return list(db.scalars(statement).all())


def get_latest_customer_payment(db: Session, customer_id: int) -> Payment | None:
    statement = (
        select(Payment)
        .where(Payment.customer_id == customer_id)
        .order_by(Payment.created_at.desc(), Payment.id.desc())
        .limit(1)
    )
    return db.scalar(statement)


def get_payment_by_id(db: Session, payment_id: int) -> Payment | None:
    return db.get(Payment, payment_id)


def customer_exists(db: Session, customer_id: int) -> bool:
    return db.get(Customer, customer_id) is not None
