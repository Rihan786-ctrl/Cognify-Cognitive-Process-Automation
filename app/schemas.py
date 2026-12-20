from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import (
    MessageRole,
    PaymentStatus,
    TicketPriority,
    TicketStatus,
)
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
    model_config = ConfigDict(extra="forbid")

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


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=100)
    email: str = Field(
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name", "email", mode="before")
    @classmethod
    def strip_identity_fields(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


class RegisterResponse(BaseModel):
    customer_id: int
    name: str
    email: str
    message: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class AuthProfile(BaseModel):
    customer_id: int
    name: str
    email: str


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
    subject: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=1, max_length=5000)
    priority: TicketPriority = TicketPriority.NORMAL
    model_config = ConfigDict(extra="forbid")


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


class SupportMessageRequest(BaseModel):
    message: str = Field(min_length=5, max_length=2000)
    model_config = ConfigDict(extra="forbid")


class SupportResponse(BaseModel):
    intent: str
    payment_status: PaymentStatus | None = None
    action_taken: Literal[
        "ticket_created",
        "existing_ticket_reused",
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


class ChatRequest(BaseModel):
    message: str = Field(min_length=2, max_length=2000)
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)
    model_config = ConfigDict(extra="forbid")


class ChatResponse(BaseModel):
    conversation_id: str
    intent: str
    action_taken: Literal[
        "ticket_created",
        "existing_ticket_reused",
        "payment_review_required",
        "payment_verification_required",
        "human_escalation_pending",
        "human_escalation_assigned",
    ] | None = None
    ticket_id: str | None = None
    payment_status: PaymentStatus | Literal["not_found"] | None = None
    escalation_id: int | None = None
    escalation_status: Literal["pending", "assigned", "resolved"] | None = None
    answer: str
    sources: list[RAGSource] = Field(default_factory=list)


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


class ConversationMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    model_config = ConfigDict(extra="forbid")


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


class EscalationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    escalation_id: int
    customer_id: int
    ticket_id: str
    reason: str
    status: Literal["pending", "assigned", "resolved"]
    assigned_to: str | None
    created_at: datetime


class EscalationStatusUpdate(BaseModel):
    status: Literal["pending", "assigned", "resolved"]
    assigned_to: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_assignment(self) -> "EscalationStatusUpdate":
        if self.assigned_to is not None:
            self.assigned_to = self.assigned_to.strip()
            if not self.assigned_to:
                raise ValueError("assigned_to cannot be blank")
        if self.status == "assigned" and self.assigned_to is None:
            raise ValueError("assigned_to is required when status is assigned")
        if self.status == "pending" and self.assigned_to is not None:
            raise ValueError("assigned_to must be omitted while status is pending")
        return self


class AutomationLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    log_id: int
    customer_id: int | None
    action: str
    tool_name: str | None
    status: str
    details: str | None
    created_at: datetime


class AssistantChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)
    message: str = Field(min_length=1, max_length=10000)
    model_config = ConfigDict(extra="forbid")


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
