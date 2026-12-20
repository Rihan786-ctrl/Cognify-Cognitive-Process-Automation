from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models import MessageRole, PaymentStatus, TicketPriority, TicketStatus
from app.services.intents import SupportIntent


class CustomerCreate(BaseModel):
    customer_number: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9-]+$")
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )


class CustomerUpdate(BaseModel):
    customer_number: str | None = Field(
        default=None,
        min_length=3,
        max_length=32,
        pattern=r"^[A-Za-z0-9-]+$",
    )
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: str | None = Field(
        default=None,
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )

    @model_validator(mode="after")
    def validate_patch(self) -> "CustomerUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Customer fields cannot be null")
        return self


class CustomerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_number: str
    name: str
    email: str
    created_at: datetime


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_id: int
    amount_cents: int
    currency: str
    status: PaymentStatus
    paid_at: datetime | None
    created_at: datetime
    source: Literal["local_sample_data"] = "local_sample_data"


class PaymentCreate(BaseModel):
    customer_id: int = Field(gt=0)
    amount_cents: int = Field(gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    status: PaymentStatus = PaymentStatus.PENDING


class PaymentVerificationRead(BaseModel):
    customer_id: int
    payment_id: int
    payment_status: PaymentStatus
    payment_confirmed: bool
    amount_cents: int
    currency: str
    paid_at: datetime | None
    source: Literal["local_sample_data"] = "local_sample_data"


class TicketCreate(BaseModel):
    customer_id: int = Field(gt=0)
    subject: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=1, max_length=5000)
    priority: TicketPriority = TicketPriority.NORMAL


class TicketUpdate(BaseModel):
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    resolution_notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def validate_patch(self) -> "TicketUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        for field in ("status", "priority"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TicketStatusUpdate(BaseModel):
    status: TicketStatus


class SupportRequest(BaseModel):
    customer_id: int = Field(gt=0)
    message: str = Field(min_length=5, max_length=2000)


class SupportResponse(BaseModel):
    intent: str
    payment_status: PaymentStatus | None = None
    action_taken: Literal[
        "ticket_created",
        "payment_review_required",
        "payment_verification_required",
    ]
    ticket_id: str | None = None
    ticket_priority: TicketPriority | None = None
    response_message: str
    suggested_steps: list[str] = Field(default_factory=list)


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=1000)
    top_k: int = Field(default=3, ge=1, le=5)


class KnowledgeResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source: str
    content: str
    score: float


class RAGRequest(BaseModel):
    question: str = Field(min_length=5, max_length=2000)
    top_k: int = Field(default=3, ge=1, le=5)


class RAGSource(BaseModel):
    source: str
    similarity: float


class RAGResponse(BaseModel):
    answer: str
    sources: list[RAGSource]


class TicketRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    customer_id: int
    subject: str
    description: str
    status: TicketStatus
    priority: TicketPriority
    resolution_notes: str | None
    created_at: datetime
    updated_at: datetime


class ConversationCreate(BaseModel):
    customer_id: int = Field(gt=0)


class ConversationMessageCreate(BaseModel):
    role: MessageRole
    content: str = Field(min_length=1, max_length=10000)


class ConversationMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: MessageRole
    content: str
    created_at: datetime


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    customer_id: int
    created_at: datetime
    messages: list[ConversationMessageRead]


class AssistantChatRequest(BaseModel):
    customer_id: int | None = Field(default=None, gt=0)
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)
    message: str = Field(min_length=1, max_length=10000)

    @model_validator(mode="after")
    def require_customer_or_conversation(self) -> "AssistantChatRequest":
        if self.customer_id is None and self.conversation_id is None:
            raise ValueError("Provide a customer_id or conversation_id")
        return self


class KnowledgeSourceRead(BaseModel):
    id: str
    title: str


class AssistantChatResponse(BaseModel):
    conversation_id: str
    reply: str
    primary_intent: SupportIntent
    intents: list[SupportIntent]
    sources: list[KnowledgeSourceRead]
    used_context: bool
    mode: str = "local_faq"
