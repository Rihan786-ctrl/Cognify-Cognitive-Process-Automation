import logging
import re

from sqlalchemy.orm import Session

from app.models import Customer, PaymentStatus, Ticket, TicketPriority
from app.schemas import SupportRequest, SupportResponse
from app.services import payment_service, ticket_service
from app.services.knowledge_service import search_knowledge_base


logger = logging.getLogger(__name__)

BILLING_WORDS = {"paid", "payment", "bill", "billing"}
CONNECTIVITY_WORDS = {"internet", "disconnected", "connection", "network"}


class CustomerNotFoundError(Exception):
    pass


def _words(message: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", message.lower()))


def classify_issue(message: str) -> str:
    words = _words(message)
    has_billing = bool(words.intersection(BILLING_WORDS))
    has_connectivity = bool(words.intersection(CONNECTIVITY_WORDS))
    if has_billing and has_connectivity:
        return "billing_connectivity"
    if has_billing:
        return "billing"
    if has_connectivity:
        return "connectivity"
    return "general"


def _ticket_subject(intent: str) -> str:
    subjects = {
        "billing_connectivity": "Billing and connectivity complaint",
        "billing": "Billing support request",
        "connectivity": "Connectivity support request",
        "general": "General support request",
    }
    return subjects[intent]


def process_support_request(db: Session, request: SupportRequest) -> SupportResponse:
    if db.get(Customer, request.customer_id) is None:
        raise CustomerNotFoundError(f"Customer {request.customer_id} not found")

    intent = classify_issue(request.message)
    knowledge_results = search_knowledge_base(request.message, top_k=2)
    suggested_steps = [result.content for result in knowledge_results]
    payment_status: PaymentStatus | None = None
    ticket: Ticket | None = None
    ticket_priority: TicketPriority | None = None

    if intent in {"billing", "billing_connectivity"}:
        payment = payment_service.get_latest_customer_payment(db, request.customer_id)
        if payment is None:
            action_taken = "payment_verification_required"
            response_message = (
                "I couldn't find a local payment record. No ticket was created. "
                "Please verify the payment with your provider or contact billing support."
            )
        else:
            payment_status = payment.status
            if payment.status == PaymentStatus.PAID:
                ticket_priority = (
                    TicketPriority.HIGH
                    if intent == "billing_connectivity"
                    else TicketPriority.MEDIUM
                )
                ticket = ticket_service.create_ticket(
                    db,
                    customer_id=request.customer_id,
                    subject=_ticket_subject(intent),
                    description=request.message,
                    priority=ticket_priority,
                )
                action_taken = "ticket_created"
                response_message = (
                    "The latest local payment record is paid. "
                    f"Support ticket {ticket.id} was created with "
                    f"{ticket_priority.value} priority. No network changes were made."
                )
            else:
                action_taken = "payment_review_required"
                response_message = (
                    f"The latest local payment record is {payment.status.value}. "
                    "No ticket was created. Please allow payment processing to finish "
                    "or contact billing support."
                )
    else:
        ticket_priority = TicketPriority.MEDIUM
        ticket = ticket_service.create_ticket(
            db,
            customer_id=request.customer_id,
            subject=_ticket_subject(intent),
            description=request.message,
            priority=ticket_priority,
        )
        action_taken = "ticket_created"
        response_message = (
            f"Support ticket {ticket.id} was created with medium priority. "
            "No network changes were made."
        )

    logger.info(
        "Support workflow completed",
        extra={
            "customer_id": request.customer_id,
            "intent": intent,
            "payment_status": payment_status.value if payment_status else None,
            "action_taken": action_taken,
            "ticket_id": ticket.id if ticket else None,
            "knowledge_sources": [result.source for result in knowledge_results],
        },
    )
    return SupportResponse(
        intent=intent,
        payment_status=payment_status,
        action_taken=action_taken,
        ticket_id=ticket.id if ticket else None,
        ticket_priority=ticket_priority,
        response_message=response_message,
        suggested_steps=suggested_steps,
    )
