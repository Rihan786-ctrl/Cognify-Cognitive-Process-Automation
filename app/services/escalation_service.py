from dataclasses import dataclass
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Escalation, Ticket, TicketPriority, TicketStatus
from app.services import ticket_service
from app.services.audit_service import record_audit_log


logger = logging.getLogger(__name__)


class EscalationTicketError(Exception):
    pass


@dataclass(frozen=True)
class EscalationOutcome:
    escalation: Escalation
    ticket: Ticket
    escalation_created: bool
    ticket_created: bool


def create_human_escalation(
    db: Session,
    *,
    customer_id: int,
    issue: str,
    reason: str,
    ticket_id: str | None = None,
) -> EscalationOutcome:
    ticket_created = False
    if ticket_id is not None:
        ticket = ticket_service.get_ticket_by_id(db, ticket_id)
        if ticket is None or ticket.customer_id != customer_id:
            raise EscalationTicketError("Ticket not found for this customer")
        if ticket.status not in {TicketStatus.OPEN, TicketStatus.IN_PROGRESS}:
            raise EscalationTicketError("Only unresolved tickets can be escalated")
    else:
        ticket = ticket_service.find_open_ticket_by_description(
            db,
            customer_id=customer_id,
            description=issue,
        )
        if ticket is None:
            ticket, ticket_created = ticket_service.create_support_ticket_idempotently(
                db,
                customer_id=customer_id,
                subject="Human escalation",
                description=issue,
                priority=TicketPriority.HIGH,
            )

    if ticket.priority not in {TicketPriority.HIGH, TicketPriority.URGENT}:
        ticket = ticket_service.update_ticket(
            db,
            ticket,
            {"priority": TicketPriority.HIGH},
        )
        record_audit_log(
            db,
            customer_id=customer_id,
            action="update_ticket_priority",
            tool_name="escalate_to_human",
            status="success",
            details=f"Raised ticket {ticket.id} to high priority for escalation.",
        )

    if ticket_created:
        record_audit_log(
            db,
            customer_id=customer_id,
            action="create_ticket",
            tool_name="escalate_to_human",
            status="success",
            details=f"Created high-priority ticket {ticket.id} for escalation.",
        )
    else:
        record_audit_log(
            db,
            customer_id=customer_id,
            action="create_ticket",
            tool_name="escalate_to_human",
            status="skipped",
            details=f"Reused open ticket {ticket.id} for escalation.",
        )

    statement = (
        select(Escalation)
        .where(
            Escalation.customer_id == customer_id,
            Escalation.ticket_id == ticket.id,
            Escalation.status.in_(["pending", "assigned"]),
        )
        .order_by(Escalation.escalation_id.desc())
        .limit(1)
    )
    existing_escalation = db.scalar(statement)
    if existing_escalation is not None:
        record_audit_log(
            db,
            customer_id=customer_id,
            action="human_escalation",
            tool_name="escalate_to_human",
            status="skipped",
            details=(
                f"Reused active escalation {existing_escalation.escalation_id} "
                f"for ticket {ticket.id}."
            ),
        )
        _log_escalation(existing_escalation, action_taken="escalation_reused")
        return EscalationOutcome(
            escalation=existing_escalation,
            ticket=ticket,
            escalation_created=False,
            ticket_created=ticket_created,
        )

    escalation = Escalation(
        customer_id=customer_id,
        ticket_id=ticket.id,
        reason=reason,
        status="pending",
    )
    db.add(escalation)
    db.commit()
    db.refresh(escalation)
    record_audit_log(
        db,
        customer_id=customer_id,
        action="human_escalation",
        tool_name="escalate_to_human",
        status="success",
        details=(
            f"Created pending escalation {escalation.escalation_id} "
            f"for ticket {ticket.id}."
        ),
    )
    _log_escalation(escalation, action_taken="escalation_created")
    return EscalationOutcome(
        escalation=escalation,
        ticket=ticket,
        escalation_created=True,
        ticket_created=ticket_created,
    )


def _log_escalation(escalation: Escalation, *, action_taken: str) -> None:
    logger.info(
        "Human support escalation recorded",
        extra={
            "action_taken": action_taken,
            "customer_id": escalation.customer_id,
            "escalation_id": escalation.escalation_id,
            "escalation_status": escalation.status,
            "ticket_id": escalation.ticket_id,
        },
    )


def list_escalations(
    db: Session,
    *,
    offset: int = 0,
    limit: int = 100,
) -> list[Escalation]:
    statement = (
        select(Escalation)
        .order_by(Escalation.escalation_id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(db.scalars(statement).all())


def update_escalation_status(
    db: Session,
    *,
    escalation_id: int,
    status: str,
    assigned_to: str | None = None,
) -> Escalation | None:
    escalation = db.get(Escalation, escalation_id)
    if escalation is None:
        return None

    escalation.status = status
    if status == "pending" and assigned_to is None:
        escalation.assigned_to = None
    elif assigned_to is not None:
        escalation.assigned_to = assigned_to
    db.commit()
    db.refresh(escalation)
    record_audit_log(
        db,
        customer_id=escalation.customer_id,
        action="update_escalation",
        status="success",
        details=f"Escalation {escalation_id} status changed to {status}.",
    )
    return escalation
