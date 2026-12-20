import json
import logging

from sqlalchemy.orm import Session

from app.models import Customer, MessageRole
from app.schemas import ChatRequest, ChatResponse
from app.services import audit_service, conversation_service
from app.services.agent_tools import AGENT_TOOLS, AgentToolContext, execute_agent_tool
from app.services.llm_service import (
    AgentRunResult,
    require_groq_api_key,
    run_tool_calling_agent,
    validate_generated_guidance,
)
from app.workflows.support_workflow import CustomerNotFoundError, classify_issue


logger = logging.getLogger(__name__)


class ConversationNotFoundError(Exception):
    pass


def _validated_guidance(guidance: str, retrieved_context: str) -> str:
    validated, omitted = validate_generated_guidance(
        guidance,
        retrieved_context,
    )
    if omitted:
        logger.warning(
            "Omitted Groq guidance containing unsupported claims or technical details"
        )
    return validated


def _execute_audited_tool(
    db: Session,
    customer_id: int,
    tool_context: AgentToolContext,
    name: str,
    arguments_json: str,
) -> str:
    status = "failed"
    try:
        result = execute_agent_tool(tool_context, name, arguments_json)
        payload = json.loads(result)
        if not isinstance(payload, dict) or "error" not in payload:
            status = "success"
        return result
    finally:
        audit_service.record_audit_log(
            db,
            customer_id=customer_id,
            action="agent_tool_execution",
            tool_name=name[:100],
            status=status,
            details=(
                "Tool execution completed."
                if status == "success"
                else "Tool execution failed."
            ),
        )


def process_chat(
    db: Session,
    request: ChatRequest,
    *,
    customer_id: int,
) -> ChatResponse:
    if db.get(Customer, customer_id) is None:
        raise CustomerNotFoundError(f"Customer {customer_id} not found")

    if request.conversation_id is None:
        conversation = None
    else:
        conversation = conversation_service.get_conversation(
            db,
            request.conversation_id,
            customer_id,
        )
        if conversation is None:
            raise ConversationNotFoundError("Conversation not found for this customer")

    require_groq_api_key()
    if conversation is None:
        conversation = conversation_service.create_conversation(db, customer_id)

    history_messages = conversation_service.get_recent_messages(
        db,
        conversation.id,
        limit=10,
    )
    conversation_history = [
        (message.role.value, message.content)
        for message in history_messages
    ]
    conversation_service.save_message(
        db,
        conversation.id,
        MessageRole.CUSTOMER,
        request.message,
    )

    tool_context = AgentToolContext(
        db=db,
        request=request,
        customer_id=customer_id,
    )
    agent_result: AgentRunResult = run_tool_calling_agent(
        question=request.message,
        conversation_history=conversation_history,
        tools=AGENT_TOOLS,
        execute_tool=lambda name, arguments: _execute_audited_tool(
            db,
            customer_id,
            tool_context,
            name,
            arguments,
        ),
    )
    retrieved_context = "\n\n".join(
        result.content for result in tool_context.knowledge_results
    )
    guidance = _validated_guidance(agent_result.answer, retrieved_context)
    support_result = tool_context.support_result
    escalation_result = tool_context.escalation_result
    if escalation_result is not None:
        escalation = escalation_result.escalation
        if escalation.status == "pending":
            verified_summary = (
                f"Your case is awaiting human support assignment. Escalation "
                f"{escalation.escalation_id} is pending; no agent has accepted it. "
                f"The {escalation_result.ticket.priority.value}-priority ticket "
                f"{escalation_result.ticket.id} is linked."
            )
        else:
            verified_summary = (
                f"Your case is assigned to human support. Escalation "
                f"{escalation.escalation_id} is {escalation.status}. "
                f"Ticket {escalation_result.ticket.id} is linked."
            )
    elif support_result is not None:
        verified_summary = support_result.response_message
    elif tool_context.payment_checked:
        verified_summary = (
            "No local sample payment record was found; payment status is unverified."
            if tool_context.payment_status is None
            else (
                "The latest local sample payment record is "
                f"{tool_context.payment_status.value}. This is not live provider "
                "verification."
            )
        )
    else:
        verified_summary = ""
    answer = (
        f"{verified_summary}\n\n{guidance}"
        if verified_summary
        else guidance
    )
    if support_result is not None:
        payment_status = support_result.payment_status
        if (
            payment_status is None
            and support_result.action_taken == "payment_verification_required"
        ):
            payment_status = "not_found"
    elif tool_context.payment_checked:
        payment_status = tool_context.payment_status or "not_found"
    else:
        payment_status = None
    if escalation_result is not None:
        action_taken = (
            "human_escalation_pending"
            if escalation_result.escalation.status == "pending"
            else "human_escalation_assigned"
        )
        ticket_id = escalation_result.ticket.id
        escalation_id = escalation_result.escalation.escalation_id
        escalation_status = escalation_result.escalation.status
    else:
        action_taken = support_result.action_taken if support_result else None
        ticket_id = support_result.ticket_id if support_result else None
        escalation_id = None
        escalation_status = None

    conversation_service.save_message(
        db,
        conversation.id,
        MessageRole.ASSISTANT,
        answer,
    )

    logger.info(
        "Conversational support completed",
        extra={
            "customer_id": customer_id,
            "conversation_id": conversation.id,
            "intent": support_result.intent if support_result else classify_issue(request.message),
            "action_taken": action_taken,
            "ticket_id": ticket_id,
            "escalation_id": escalation_id,
            "escalation_status": escalation_status,
            "tool_names": agent_result.tool_names,
            "knowledge_sources": [
                result.source for result in tool_context.knowledge_results
            ],
        },
    )
    return ChatResponse(
        conversation_id=conversation.id,
        intent=support_result.intent if support_result else classify_issue(request.message),
        action_taken=action_taken,
        ticket_id=ticket_id,
        payment_status=payment_status,
        escalation_id=escalation_id,
        escalation_status=escalation_status,
        answer=answer,
        sources=[
            {
                "source": result.source,
                "similarity": result.score,
            }
            for result in tool_context.knowledge_results
        ],
    )
