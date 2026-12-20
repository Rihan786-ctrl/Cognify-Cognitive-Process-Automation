from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Customer, Ticket, TicketPriority, TicketStatus


TicketChanges = dict[str, TicketStatus | TicketPriority | str | None]


def create_ticket(
    db: Session,
    *,
    customer_id: int,
    subject: str,
    description: str,
    priority: TicketPriority,
) -> Ticket:
    ticket = Ticket(
        customer_id=customer_id,
        subject=subject,
        description=description,
        priority=priority,
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return ticket


def list_tickets(db: Session, *, offset: int = 0, limit: int = 100) -> list[Ticket]:
    statement = (
        select(Ticket)
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(db.scalars(statement).all())


def list_customer_tickets(db: Session, customer_id: int) -> list[Ticket]:
    statement = (
        select(Ticket)
        .where(Ticket.customer_id == customer_id)
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
    )
    return list(db.scalars(statement).all())


def get_ticket_by_id(db: Session, ticket_id: str) -> Ticket | None:
    return db.get(Ticket, ticket_id)


def update_ticket(db: Session, ticket: Ticket, changes: TicketChanges) -> Ticket:
    for field, value in changes.items():
        setattr(ticket, field, value)
    db.commit()
    db.refresh(ticket)
    return ticket


def update_ticket_status(db: Session, ticket: Ticket, status: TicketStatus) -> Ticket:
    return update_ticket(db, ticket, {"status": status})


def customer_exists(db: Session, customer_id: int) -> bool:
    return db.get(Customer, customer_id) is not None
