import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import ServiceUnavailableError
from app.database import get_db
from app.models import (
    Conversation,
    ConversationMessage,
    Customer,
    CustomerCredential,
    CustomerRole,
    Escalation,
    MessageRole,
    Payment,
    PaymentStatus,
    Ticket,
    AutomationLog,
)
from app.schemas import (
    AssistantChatRequest,
    AssistantChatResponse,
    AutomationLogRead,
    ChatRequest,
    ChatResponse,
    ConversationMessageCreate,
    ConversationRead,
    CustomerRead,
    CustomerUpdate,
    EscalationRead,
    EscalationStatusUpdate,
    KnowledgeResult,
    KnowledgeSearchRequest,
    PaymentCreate,
    PaymentRead,
    PaymentVerificationRead,
    RAGRequest,
    RAGResponse,
    SupportRequest,
    SupportMessageRequest,
    SupportResponse,
    TicketCreate,
    TicketRead,
    TicketStatusUpdate,
    TicketUpdate,
)
from app.core.dependencies import (
    get_current_admin,
    get_current_customer,
    get_current_customer_user,
    get_current_staff,
)
from app.services.assistant import LocalAssistant
from app.services import audit_service, escalation_service, payment_service, ticket_service
from app.services.knowledge_service import search_knowledge_base
from app.services.llm_service import AgentProtocolError
from app.services.rag_service import ask_knowledge_base
from app.workflows.conversational_support_workflow import (
    ConversationNotFoundError,
    process_chat,
)
from app.workflows.support_workflow import CustomerNotFoundError, process_support_request


router = APIRouter()
assistant = LocalAssistant()
logger = logging.getLogger(__name__)


def _role_for_customer(db: Session, customer_id: int) -> CustomerRole | None:
    return db.scalar(
        select(CustomerCredential.role).where(
            CustomerCredential.customer_id == customer_id
        )
    )


def _ensure_customer_access(
    db: Session,
    current_customer: Customer,
    resource_customer_id: int,
) -> None:
    if resource_customer_id == current_customer.id:
        return
    if _role_for_customer(db, current_customer.id) in {
        CustomerRole.AGENT,
        CustomerRole.ADMIN,
    }:
        return
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found",
    )


def _ensure_customer_owner_or_admin(
    db: Session,
    current_customer: Customer,
    resource_customer_id: int,
) -> None:
    if resource_customer_id == current_customer.id:
        return
    if _role_for_customer(db, current_customer.id) == CustomerRole.ADMIN:
        return
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found",
    )


@router.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/database", tags=["health"])
def database_health_check(
    db: Session = Depends(get_db),
) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.error(
            "Database health check failed",
            extra={"database": "unavailable", "error_type": type(error).__name__},
        )
        raise ServiceUnavailableError("Database health check failed") from error

    logger.info("Database health check passed", extra={"database": "connected"})
    return {"status": "healthy", "database": "connected"}


@router.post(
    "/knowledge/search",
    response_model=list[KnowledgeResult],
    tags=["knowledge"],
)
def search_knowledge(request: KnowledgeSearchRequest) -> list[KnowledgeResult]:
    return search_knowledge_base(query=request.query, top_k=request.top_k)


@router.post("/rag/ask", response_model=RAGResponse, tags=["RAG"])
def ask_rag_question(request: RAGRequest) -> RAGResponse:
    try:
        return ask_knowledge_base(question=request.question, top_k=request.top_k)
    except FileNotFoundError as error:
        logger.error(
            "RAG knowledge base is unavailable",
            extra={"error_type": type(error).__name__},
        )
        raise ServiceUnavailableError("Knowledge base is unavailable") from error


@router.post("/chat", response_model=ChatResponse, tags=["Conversational Support"])
def chat_with_support(
    request: ChatRequest,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
) -> ChatResponse:
    try:
        return process_chat(db, request, customer_id=current_customer.id)
    except (CustomerNotFoundError, ConversationNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except AgentProtocolError as error:
        logger.error(
            "Groq agent returned an invalid tool-calling response",
            extra={"error_type": type(error).__name__, "provider": "groq"},
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The Groq agent returned an invalid response",
        ) from error


@router.post(
    "/support/process",
    response_model=SupportResponse,
    tags=["support"],
)
def process_customer_support(
    request: SupportMessageRequest,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
) -> SupportResponse:
    try:
        return process_support_request(
            db,
            SupportRequest(
                customer_id=current_customer.id,
                message=request.message,
            ),
        )
    except CustomerNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error


@router.post("/assistant/chat", response_model=AssistantChatResponse, tags=["assistant"])
def chat_with_assistant(
    payload: AssistantChatRequest,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
) -> AssistantChatResponse:
    conversation: Conversation | None = None
    customer_id = current_customer.id
    if payload.conversation_id is not None:
        conversation = db.get(Conversation, payload.conversation_id)
        if conversation is None or conversation.customer_id != customer_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )

    if conversation is None:
        conversation = Conversation(customer_id=customer_id)
        db.add(conversation)
        db.flush()

    history_statement = (
        select(ConversationMessage)
        .where(ConversationMessage.conversation_id == conversation.id)
        .order_by(ConversationMessage.id.desc())
        .limit(8)
    )
    history = list(db.scalars(history_statement).all())
    previous_customer_messages = [
        message.content
        for message in reversed(history)
        if message.role.value == "customer"
    ]
    result = assistant.respond(payload.message, previous_customer_messages)
    conversation.messages.extend(
        [
            ConversationMessage(role=MessageRole.CUSTOMER, content=payload.message),
            ConversationMessage(role=MessageRole.ASSISTANT, content=result.reply),
        ]
    )
    db.commit()
    db.refresh(conversation)
    return AssistantChatResponse(
        conversation_id=conversation.id,
        reply=result.reply,
        primary_intent=result.primary_intent,
        intents=result.intents,
        sources=[
            {"id": Path(article.source).stem, "title": article.title}
            for article in result.sources
        ],
        used_context=result.used_context,
    )


@router.post(
    "/customers",
    tags=["customers"],
    deprecated=True,
    status_code=status.HTTP_410_GONE,
)
def create_customer() -> None:
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Public customer creation is disabled; use /auth/register.",
    )


@router.get("/customers", response_model=list[CustomerRead], tags=["customers"])
def list_customers(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[Customer]:
    if _role_for_customer(db, current_customer.id) in {
        CustomerRole.AGENT,
        CustomerRole.ADMIN,
    }:
        statement = select(Customer).order_by(Customer.id).offset(offset).limit(limit)
        return list(db.scalars(statement).all())
    return [current_customer][offset : offset + limit]


@router.get("/customers/{customer_id}", response_model=CustomerRead, tags=["customers"])
def get_customer(
    customer_id: int,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer.id)
    return customer


@router.patch("/customers/{customer_id}", response_model=CustomerRead, tags=["customers"])
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer.id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(customer, field, value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A customer with this number or email already exists",
        ) from error
    db.refresh(customer)
    return customer


@router.delete("/customers/{customer_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["customers"])
def delete_customer(
    customer_id: int,
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_admin),
) -> Response:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    has_related_records = any(
        db.scalar(select(model.id).where(model.customer_id == customer_id).limit(1)) is not None
        for model in (Payment, Ticket, Conversation)
    )
    if has_related_records:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Customer has related records and cannot be deleted",
        )

    db.delete(customer)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/customers/by-number/{customer_number}", response_model=CustomerRead, tags=["customers"])
def get_customer_by_number(
    customer_number: str,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Customer:
    customer = db.scalar(select(Customer).where(Customer.customer_number == customer_number))
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer.id)
    return customer


@router.get(
    "/customers/{customer_id}/payments",
    response_model=list[PaymentRead],
    tags=["payments"],
)
def list_customer_payments(
    customer_id: int,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> list[Payment]:
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer_id)
    return payment_service.list_customer_payments(db, customer_id)


@router.post(
    "/payments",
    response_model=PaymentRead,
    status_code=status.HTTP_201_CREATED,
    tags=["payments"],
    description=(
        "Creates a simulated local payment record only. This endpoint does not "
        "charge a payment method or contact a payment provider."
    ),
)
def create_payment(
    payload: PaymentCreate,
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_staff),
) -> Payment:
    if not payment_service.customer_exists(db, payload.customer_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return payment_service.create_payment(
        db,
        customer_id=payload.customer_id,
        amount_cents=payload.amount_cents,
        currency=payload.currency,
        status=payload.status,
    )


@router.get(
    "/customers/{customer_id}/payments/latest",
    response_model=PaymentRead,
    tags=["payments"],
)
def get_latest_customer_payment(
    customer_id: int,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Payment:
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer_id)
    payment = payment_service.get_latest_customer_payment(db, customer_id)
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No payment found")
    return payment


@router.get(
    "/customers/{customer_id}/payment-verification",
    response_model=PaymentVerificationRead,
    tags=["payments"],
)
def verify_customer_payment(
    customer_id: int,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> PaymentVerificationRead:
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer_id)
    payment = payment_service.get_latest_customer_payment(db, customer_id)
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No payment found")
    logger.info(
        "Customer payment status verified",
        extra={
            "action_taken": "payment_verified",
            "customer_id": customer_id,
            "payment_status": payment.status.value,
        },
    )
    return PaymentVerificationRead(
        customer_id=customer_id,
        payment_id=payment.id,
        payment_status=payment.status,
        payment_confirmed=payment.status == PaymentStatus.PAID,
        amount_cents=payment.amount_cents,
        currency=payment.currency,
        paid_at=payment.paid_at,
    )


@router.get("/payments/{payment_id}", response_model=PaymentRead, tags=["payments"])
def get_payment(
    payment_id: int,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Payment:
    payment = payment_service.get_payment_by_id(db, payment_id)
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")
    _ensure_customer_access(db, current_customer, payment.customer_id)
    return payment


@router.post(
    "/tickets",
    response_model=TicketRead,
    status_code=status.HTTP_201_CREATED,
    tags=["tickets"],
)
def create_ticket(
    payload: TicketCreate,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
) -> Ticket:
    return ticket_service.create_ticket(
        db,
        customer_id=current_customer.id,
        subject=payload.subject,
        description=payload.description,
        priority=payload.priority,
    )


@router.get("/tickets", response_model=list[TicketRead], tags=["tickets"])
def list_tickets(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[Ticket]:
    if _role_for_customer(db, current_customer.id) in {
        CustomerRole.AGENT,
        CustomerRole.ADMIN,
    }:
        return ticket_service.list_tickets(db, offset=offset, limit=limit)
    tickets = ticket_service.list_customer_tickets(db, current_customer.id)
    return tickets[offset : offset + limit]


@router.get("/tickets/{ticket_id}", response_model=TicketRead, tags=["tickets"])
def get_ticket(
    ticket_id: str,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Ticket:
    ticket = ticket_service.get_ticket_by_id(db, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    _ensure_customer_access(db, current_customer, ticket.customer_id)
    return ticket


@router.get(
    "/customers/me/tickets",
    response_model=list[TicketRead],
    tags=["tickets"],
)
def list_my_tickets(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> list[Ticket]:
    return ticket_service.list_customer_tickets(db, current_customer.id)


@router.get(
    "/customers/{customer_id}/tickets",
    response_model=list[TicketRead],
    tags=["tickets"],
)
def list_customer_tickets(
    customer_id: int,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> list[Ticket]:
    if not ticket_service.customer_exists(db, customer_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    _ensure_customer_access(db, current_customer, customer_id)
    return ticket_service.list_customer_tickets(db, customer_id)


@router.patch("/tickets/{ticket_id}", response_model=TicketRead, tags=["tickets"])
def update_ticket(
    ticket_id: str,
    payload: TicketUpdate,
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_staff),
) -> Ticket:
    ticket = ticket_service.get_ticket_by_id(db, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return ticket_service.update_ticket(
        db,
        ticket,
        payload.model_dump(exclude_unset=True),
    )


@router.patch(
    "/tickets/{ticket_id}/status",
    response_model=TicketRead,
    tags=["tickets"],
)
def update_ticket_status(
    ticket_id: str,
    payload: TicketStatusUpdate,
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_staff),
) -> Ticket:
    ticket = ticket_service.get_ticket_by_id(db, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return ticket_service.update_ticket_status(db, ticket, payload.status)


@router.get(
    "/escalations",
    response_model=list[EscalationRead],
    tags=["human support"],
)
def list_escalations(
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_staff),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[Escalation]:
    return escalation_service.list_escalations(db, offset=offset, limit=limit)


@router.patch(
    "/escalations/{escalation_id}/status",
    response_model=EscalationRead,
    tags=["human support"],
)
def update_escalation_status(
    escalation_id: int,
    payload: EscalationStatusUpdate,
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_staff),
) -> Escalation:
    escalation = escalation_service.update_escalation_status(
        db,
        escalation_id=escalation_id,
        status=payload.status,
        assigned_to=payload.assigned_to,
    )
    if escalation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Escalation not found",
        )
    return escalation


@router.get(
    "/automation-logs",
    response_model=list[AutomationLogRead],
    tags=["automation audit"],
)
def list_automation_logs(
    db: Session = Depends(get_db),
    _: Customer = Depends(get_current_admin),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[AutomationLog]:
    return audit_service.list_audit_logs(db, offset=offset, limit=limit)


@router.post(
    "/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
    tags=["conversations"],
)
def create_conversation(
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
) -> Conversation:
    conversation = Conversation(customer_id=current_customer.id)
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get(
    "/conversations",
    response_model=list[ConversationRead],
    tags=["conversations"],
)
def list_conversations(
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[Conversation]:
    statement = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.customer_id == current_customer.id)
        .order_by(Conversation.created_at.desc(), Conversation.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(db.scalars(statement).all())


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationRead,
    tags=["conversations"],
)
def get_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    _ensure_customer_access(db, current_customer, conversation.customer_id)
    return conversation


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
    tags=["conversations"],
)
def add_conversation_message(
    conversation_id: str,
    payload: ConversationMessageCreate,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer_user),
) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.customer_id != current_customer.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    conversation.messages.append(
        ConversationMessage(
            role=MessageRole.CUSTOMER,
            content=payload.content,
        )
    )
    db.commit()
    db.refresh(conversation)
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["conversations"])
def delete_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    current_customer: Customer = Depends(get_current_customer),
) -> Response:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    _ensure_customer_owner_or_admin(db, current_customer, conversation.customer_id)
    db.delete(conversation)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
