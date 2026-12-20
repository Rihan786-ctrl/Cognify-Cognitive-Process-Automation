import logging
import re

from sqlalchemy.orm import Session

from app.models import Customer, PaymentStatus, Ticket, TicketPriority
from app.schemas import SupportRequest, SupportResponse
from app.services import audit_service, payment_service, ticket_service
from app.services.knowledge_service import KnowledgeSearchResult, search_knowledge_base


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


def process_support_request(
    db: Session,
    request: SupportRequest,
    *,
    knowledge_results: list[KnowledgeSearchResult] | None = None,
) -> SupportResponse:
    if db.get(Customer, request.customer_id) is None:
        raise CustomerNotFoundError(f"Customer {request.customer_id} not found")

    intent = classify_issue(request.message)
    if knowledge_results is None:
        knowledge_results = search_knowledge_base(request.message, top_k=2)
    suggested_steps = [result.content for result in knowledge_results]
    payment_status: PaymentStatus | None = None
    ticket: Ticket | None = None
    ticket_priority: TicketPriority | None = None

    if intent in {"billing", "billing_connectivity"}:
        payment = payment_service.get_latest_customer_payment(db, request.customer_id)
        audit_service.record_audit_log(
            db,
            customer_id=request.customer_id,
            action="check_payment",
            tool_name="request_support_action",
            status="success",
            details="Checked the latest local sample payment status.",
        )
        if payment is None:
            action_taken = "payment_verification_required"
            response_message = (
                "I couldn't find a local payment record. No ticket was created. "
                "Please verify the payment with your provider or contact billing support."
            )
        else:
            payment_status = payment.status
            if payment.status == PaymentStatus.PAID:
                requested_priority = (
                    TicketPriority.HIGH
                    if intent == "billing_connectivity"
                    else TicketPriority.MEDIUM
                )
                ticket, reused = ticket_service.create_support_ticket_idempotently(
                    db,
                    customer_id=request.customer_id,
                    subject=_ticket_subject(intent),
                    description=request.message,
                    priority=requested_priority,
                )
                ticket_priority = ticket.priority
                audit_service.record_audit_log(
                    db,
                    customer_id=request.customer_id,
                    action="create_ticket",
                    tool_name="request_support_action",
                    status="skipped" if reused else "success",
                    details=(
                        f"Reused open ticket {ticket.id}."
                        if reused
                        else f"Created ticket {ticket.id}."
                    ),
                )
                if reused:
                    action_taken = "existing_ticket_reused"
                    response_message = (
                        "The latest local payment record is paid. An open support "
                        f"ticket {ticket.id} already exists for this request with "
                        f"{ticket_priority.value} priority. No network changes were made."
                    )
                else:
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
        ticket, reused = ticket_service.create_support_ticket_idempotently(
            db,
            customer_id=request.customer_id,
            subject=_ticket_subject(intent),
            description=request.message,
            priority=TicketPriority.MEDIUM,
        )
        ticket_priority = ticket.priority
        audit_service.record_audit_log(
            db,
            customer_id=request.customer_id,
            action="create_ticket",
            tool_name="request_support_action",
            status="skipped" if reused else "success",
            details=(
                f"Reused open ticket {ticket.id}."
                if reused
                else f"Created ticket {ticket.id}."
            ),
        )
        if reused:
            action_taken = "existing_ticket_reused"
            response_message = (
                f"An open support ticket {ticket.id} already exists for this request "
                f"with {ticket_priority.value} priority. No network changes were made."
            )
        else:
            action_taken = "ticket_created"
            response_message = (
                f"Support ticket {ticket.id} was created with "
                f"{ticket_priority.value} priority. No network changes were made."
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
