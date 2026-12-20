import json
from dataclasses import dataclass, field

from groq.types.chat import ChatCompletionToolParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.models import PaymentStatus
from app.schemas import ChatRequest, SupportRequest, SupportResponse
from app.services import audit_service, payment_service
from app.services.escalation_service import (
    EscalationOutcome,
    EscalationTicketError,
    create_human_escalation,
)
from app.services.knowledge_service import KnowledgeSearchResult, search_knowledge_base
from app.workflows.support_workflow import process_support_request


AGENT_TOOLS: list[ChatCompletionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": "search_support_knowledge",
            "description": (
                "Search local support documents for troubleshooting guidance "
                "relevant to the customer's question."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A concise support knowledge search query.",
                    }
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_payment_status",
            "description": (
                "Read the latest local sample payment status for the current "
                "customer. This does not contact a payment provider."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_support_action",
            "description": (
                "Ask the backend to process the customer's support complaint. "
                "The backend checks its payment and ticket rules; it may decline "
                "to create a ticket. Use only when the customer needs support "
                "action, not for general information."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_human",
            "description": (
                "Escalate a repeated unresolved complaint or an explicit request "
                "to speak with a human. The case will await assignment; do not use "
                "for greetings or simple informational questions."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "minLength": 5,
                        "maxLength": 500,
                        "description": "A concise reason for human escalation.",
                    },
                    "ticket_id": {
                        "type": "string",
                        "minLength": 36,
                        "maxLength": 36,
                        "description": "Optional existing unresolved ticket ID.",
                    },
                },
                "required": ["reason"],
                "additionalProperties": False,
            },
        },
    },
]


class _NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _KnowledgeSearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=3, max_length=1000)


class _EscalationArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=500)
    ticket_id: str | None = Field(default=None, min_length=36, max_length=36)


@dataclass
class AgentToolContext:
    db: Session
    request: ChatRequest
    knowledge_results: list[KnowledgeSearchResult] = field(default_factory=list)
    knowledge_search_attempted: bool = False
    payment_checked: bool = False
    payment_status: PaymentStatus | None = None
    support_result: SupportResponse | None = None
    escalation_result: EscalationOutcome | None = None


def _json_response(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _add_knowledge_results(
    context: AgentToolContext,
    query: str,
) -> list[KnowledgeSearchResult]:
    context.knowledge_search_attempted = True
    results = search_knowledge_base(query, top_k=3)
    existing_sources = {result.source for result in context.knowledge_results}
    context.knowledge_results.extend(
        result for result in results if result.source not in existing_sources
    )
    return results


def _parse_no_arguments(arguments_json: str) -> bool:
    try:
        _NoArguments.model_validate_json(arguments_json)
    except ValidationError:
        return False
    return True


def execute_agent_tool(
    context: AgentToolContext,
    name: str,
    arguments_json: str,
) -> str:
    if name == "search_support_knowledge":
        try:
            arguments = _KnowledgeSearchArguments.model_validate_json(arguments_json)
        except ValidationError:
            return _json_response({"error": "Invalid knowledge search arguments"})
        results = _add_knowledge_results(context, arguments.query)
        return _json_response(
            {
                "results": [
                    {
                        "source": result.source,
                        "similarity": result.score,
                        "content": result.content,
                    }
                    for result in results
                ]
            }
        )

    if name == "check_payment_status":
        if not _parse_no_arguments(arguments_json):
            return _json_response({"error": "This tool accepts no arguments"})
        payment = payment_service.get_latest_customer_payment(
            context.db,
            context.request.customer_id,
        )
        context.payment_checked = True
        context.payment_status = payment.status if payment is not None else None
        audit_service.record_audit_log(
            context.db,
            customer_id=context.request.customer_id,
            action="check_payment",
            tool_name=name,
            status="success",
            details="Checked the latest local sample payment status.",
        )
        return _json_response(
            {
                "status": payment.status.value if payment is not None else "not_found",
                "source": "local_sample_data",
            }
        )

    if name == "request_support_action":
        if not _parse_no_arguments(arguments_json):
            return _json_response({"error": "This tool accepts no arguments"})
        if context.escalation_result is not None:
            result = context.escalation_result
            return _json_response(
                {
                    "action_taken": (
                        "human_escalation_pending"
                        if result.escalation.status == "pending"
                        else "human_escalation_assigned"
                    ),
                    "escalation_id": result.escalation.escalation_id,
                    "escalation_status": result.escalation.status,
                    "ticket_id": result.ticket.id,
                    "response_message": (
                        "This case is already waiting for human support."
                        if result.escalation.status == "pending"
                        else "This case is already assigned to human support."
                    ),
                }
            )
        if context.support_result is None:
            if not context.knowledge_search_attempted:
                _add_knowledge_results(context, context.request.message)
            context.support_result = process_support_request(
                context.db,
                SupportRequest(
                    customer_id=context.request.customer_id,
                    message=context.request.message,
                ),
                knowledge_results=context.knowledge_results,
            )
        result = context.support_result
        return _json_response(
            {
                "intent": result.intent,
                "payment_status": (
                    result.payment_status.value
                    if result.payment_status is not None
                    else None
                ),
                "action_taken": result.action_taken,
                "ticket_id": result.ticket_id,
                "ticket_priority": (
                    result.ticket_priority.value
                    if result.ticket_priority is not None
                    else None
                ),
                "response_message": result.response_message,
            }
        )

    if name == "escalate_to_human":
        try:
            arguments = _EscalationArguments.model_validate_json(arguments_json)
        except ValidationError:
            return _json_response({"error": "Invalid human escalation arguments"})
        escalation_created = False
        ticket_created = False
        if context.escalation_result is None:
            try:
                context.escalation_result = create_human_escalation(
                    context.db,
                    customer_id=context.request.customer_id,
                    issue=context.request.message,
                    reason=arguments.reason,
                    ticket_id=arguments.ticket_id,
                )
            except EscalationTicketError as error:
                return _json_response({"error": str(error)})
            escalation_created = context.escalation_result.escalation_created
            ticket_created = context.escalation_result.ticket_created
        result = context.escalation_result
        return _json_response(
            {
                "success": True,
                "created": escalation_created,
                "ticket_created": ticket_created,
                "ticket_id": result.ticket.id,
                "ticket_priority": result.ticket.priority.value,
                "escalation_id": result.escalation.escalation_id,
                "escalation_status": result.escalation.status,
                "message": (
                    "Human support is awaiting assignment. "
                    "This does not mean an agent has accepted the case."
                    if result.escalation.status == "pending"
                    else "The escalation is assigned to human support."
                ),
            }
        )

    return _json_response({"error": "Tool is not available"})
