import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from groq import APIError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Conversation,
    ConversationMessage,
    Customer,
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
    ConversationCreate,
    ConversationMessageCreate,
    ConversationRead,
    CustomerCreate,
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
    SupportResponse,
    TicketCreate,
    TicketRead,
    TicketStatusUpdate,
    TicketUpdate,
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


@router.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}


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
    except APIError as error:
        logger.error("Groq RAG request failed: %s", type(error).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The Groq provider request failed",
        ) from error
    except (RuntimeError, FileNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error


@router.post("/chat", response_model=ChatResponse, tags=["Conversational Support"])
def chat_with_support(
    request: ChatRequest,
    db: Session = Depends(get_db),
) -> ChatResponse:
    try:
        return process_chat(db, request)
    except (CustomerNotFoundError, ConversationNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except AgentProtocolError as error:
        logger.error("Groq agent returned an invalid tool-calling response")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The Groq agent returned an invalid response",
        ) from error
    except APIError as error:
        logger.error("Groq conversational support failed: %s", type(error).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The Groq provider request failed",
        ) from error
    except RuntimeError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error


@router.post(
    "/support/process",
    response_model=SupportResponse,
    tags=["support"],
)
def process_customer_support(
    request: SupportRequest,
    db: Session = Depends(get_db),
) -> SupportResponse:
    try:
        return process_support_request(db, request)
    except CustomerNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error


@router.post("/assistant/chat", response_model=AssistantChatResponse, tags=["assistant"])
def chat_with_assistant(
    payload: AssistantChatRequest,
    db: Session = Depends(get_db),
) -> AssistantChatResponse:
    conversation: Conversation | None = None
    customer_id = payload.customer_id
    if payload.conversation_id is not None:
        conversation = db.get(Conversation, payload.conversation_id)
        if conversation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
        if customer_id is not None and conversation.customer_id != customer_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conversation does not belong to this customer",
            )
        customer_id = conversation.customer_id

    if customer_id is None or db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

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


@router.post("/customers", response_model=CustomerRead, status_code=status.HTTP_201_CREATED, tags=["customers"])
def create_customer(payload: CustomerCreate, db: Session = Depends(get_db)) -> Customer:
    customer = Customer(**payload.model_dump())
    db.add(customer)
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


@router.get("/customers", response_model=list[CustomerRead], tags=["customers"])
def list_customers(
    db: Session = Depends(get_db),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[Customer]:
    statement = select(Customer).order_by(Customer.id).offset(offset).limit(limit)
    return list(db.scalars(statement).all())


@router.get("/customers/{customer_id}", response_model=CustomerRead, tags=["customers"])
def get_customer(customer_id: int, db: Session = Depends(get_db)) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return customer


@router.patch("/customers/{customer_id}", response_model=CustomerRead, tags=["customers"])
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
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
def delete_customer(customer_id: int, db: Session = Depends(get_db)) -> Response:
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
def get_customer_by_number(customer_number: str, db: Session = Depends(get_db)) -> Customer:
    customer = db.scalar(select(Customer).where(Customer.customer_number == customer_number))
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return customer


@router.get(
    "/customers/{customer_id}/payments",
    response_model=list[PaymentRead],
    tags=["payments"],
)
def list_customer_payments(customer_id: int, db: Session = Depends(get_db)) -> list[Payment]:
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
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
def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)) -> Payment:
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
def get_latest_customer_payment(customer_id: int, db: Session = Depends(get_db)) -> Payment:
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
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
) -> PaymentVerificationRead:
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    payment = payment_service.get_latest_customer_payment(db, customer_id)
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No payment found")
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
def get_payment(payment_id: int, db: Session = Depends(get_db)) -> Payment:
    payment = payment_service.get_payment_by_id(db, payment_id)
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")
    return payment


@router.post(
    "/tickets",
    response_model=TicketRead,
    status_code=status.HTTP_201_CREATED,
    tags=["tickets"],
)
def create_ticket(payload: TicketCreate, db: Session = Depends(get_db)) -> Ticket:
    if not ticket_service.customer_exists(db, payload.customer_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return ticket_service.create_ticket(
        db,
        customer_id=payload.customer_id,
        subject=payload.subject,
        description=payload.description,
        priority=payload.priority,
    )


@router.get("/tickets", response_model=list[TicketRead], tags=["tickets"])
def list_tickets(
    db: Session = Depends(get_db),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[Ticket]:
    return ticket_service.list_tickets(db, offset=offset, limit=limit)


@router.get("/tickets/{ticket_id}", response_model=TicketRead, tags=["tickets"])
def get_ticket(ticket_id: str, db: Session = Depends(get_db)) -> Ticket:
    ticket = ticket_service.get_ticket_by_id(db, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return ticket


@router.get(
    "/customers/{customer_id}/tickets",
    response_model=list[TicketRead],
    tags=["tickets"],
)
def list_customer_tickets(customer_id: int, db: Session = Depends(get_db)) -> list[Ticket]:
    if not ticket_service.customer_exists(db, customer_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return ticket_service.list_customer_tickets(db, customer_id)


@router.patch("/tickets/{ticket_id}", response_model=TicketRead, tags=["tickets"])
def update_ticket(ticket_id: str, payload: TicketUpdate, db: Session = Depends(get_db)) -> Ticket:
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
def create_conversation(payload: ConversationCreate, db: Session = Depends(get_db)) -> Conversation:
    if db.get(Customer, payload.customer_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    conversation = Conversation(customer_id=payload.customer_id)
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationRead,
    tags=["conversations"],
)
def get_conversation(conversation_id: str, db: Session = Depends(get_db)) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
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
) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    conversation.messages.append(ConversationMessage(**payload.model_dump()))
    db.commit()
    db.refresh(conversation)
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["conversations"])
def delete_conversation(conversation_id: str, db: Session = Depends(get_db)) -> Response:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    db.delete(conversation)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
