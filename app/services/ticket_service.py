import hashlib
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Customer,
    Ticket,
    TicketIdempotencyKey,
    TicketPriority,
    TicketStatus,
)

logger = logging.getLogger(__name__)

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
    _log_ticket_created(ticket)
    return ticket


def create_support_ticket_idempotently(
    db: Session,
    *,
    customer_id: int,
    subject: str,
    description: str,
    priority: TicketPriority,
) -> tuple[Ticket, bool]:
    idempotency_key = _ticket_idempotency_key(
        customer_id,
        subject,
        description,
    )

    existing_ticket = find_open_ticket_for_request(
        db,
        customer_id=customer_id,
        subject=subject,
        description=description,
    )
    if existing_ticket is not None:
        _log_ticket_reused(existing_ticket)
        return existing_ticket, True

    existing_key = db.get(TicketIdempotencyKey, idempotency_key)
    if existing_key is not None:
        existing_ticket = db.get(Ticket, existing_key.ticket_id)
        if existing_ticket is not None and existing_ticket.status in {
            TicketStatus.OPEN,
            TicketStatus.IN_PROGRESS,
        }:
            _log_ticket_reused(existing_ticket)
            return existing_ticket, True
        db.delete(existing_key)
        db.flush()

    ticket = Ticket(
        customer_id=customer_id,
        subject=subject,
        description=description,
        priority=priority,
    )
    db.add(ticket)
    db.flush()
    db.add(
        TicketIdempotencyKey(
            key=idempotency_key,
            ticket_id=ticket.id,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_key = db.get(TicketIdempotencyKey, idempotency_key)
        if existing_key is None:
            raise
        existing_ticket = db.get(Ticket, existing_key.ticket_id)
        if existing_ticket is None or existing_ticket.status not in {
            TicketStatus.OPEN,
            TicketStatus.IN_PROGRESS,
        }:
            raise
        _log_ticket_reused(existing_ticket)
        return existing_ticket, True
    db.refresh(ticket)
    _log_ticket_created(ticket)
    return ticket, False


def find_open_ticket_for_request(
    db: Session,
    *,
    customer_id: int,
    subject: str,
    description: str,
) -> Ticket | None:
    statement = (
        select(Ticket)
        .where(
            Ticket.customer_id == customer_id,
            Ticket.subject == subject,
            Ticket.status.in_([TicketStatus.OPEN, TicketStatus.IN_PROGRESS]),
        )
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
    )
    normalized_description = _normalize_ticket_text(description)
    for ticket in db.scalars(statement):
        if _normalize_ticket_text(ticket.description) == normalized_description:
            return ticket
    return None


def find_open_ticket_by_description(
    db: Session,
    *,
    customer_id: int,
    description: str,
) -> Ticket | None:
    statement = (
        select(Ticket)
        .where(
            Ticket.customer_id == customer_id,
            Ticket.status.in_([TicketStatus.OPEN, TicketStatus.IN_PROGRESS]),
        )
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
    )
    normalized_description = _normalize_ticket_text(description)
    for ticket in db.scalars(statement):
        if _normalize_ticket_text(ticket.description) == normalized_description:
            return ticket
    return None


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
    if ticket.status in {TicketStatus.RESOLVED, TicketStatus.CLOSED}:
        idempotency_key = db.get(
            TicketIdempotencyKey,
            _ticket_idempotency_key(
                ticket.customer_id,
                ticket.subject,
                ticket.description,
            ),
        )
        if idempotency_key is not None:
            db.delete(idempotency_key)
    db.commit()
    db.refresh(ticket)
    return ticket


def update_ticket_status(db: Session, ticket: Ticket, status: TicketStatus) -> Ticket:
    return update_ticket(db, ticket, {"status": status})


def customer_exists(db: Session, customer_id: int) -> bool:
    return db.get(Customer, customer_id) is not None


def _ticket_idempotency_key(
    customer_id: int,
    subject: str,
    description: str,
) -> str:
    normalized_description = _normalize_ticket_text(description)
    return hashlib.sha256(
        f"{customer_id}\0{subject.casefold()}\0{normalized_description}".encode("utf-8")
    ).hexdigest()


def _normalize_ticket_text(description: str) -> str:
    return " ".join(description.casefold().split())


def _log_ticket_created(ticket: Ticket) -> None:
    logger.info(
        "Support ticket created",
        extra={
            "action_taken": "ticket_created",
            "customer_id": ticket.customer_id,
            "priority": ticket.priority.value,
            "ticket_id": ticket.id,
        },
    )


def _log_ticket_reused(ticket: Ticket) -> None:
    logger.info(
        "Existing support ticket reused",
        extra={
            "action_taken": "existing_ticket_reused",
            "customer_id": ticket.customer_id,
            "ticket_id": ticket.id,
        },
    )
