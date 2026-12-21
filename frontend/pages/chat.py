from typing import Any

import streamlit as st

from frontend.api_client import CognifyAPI
from frontend.auth import show_api_error


_ACTION_LABELS = {
    "ticket_created": "Ticket created",
    "existing_ticket_reused": "Existing support ticket reused",
    "payment_review_required": "Payment review is required",
    "payment_verification_required": "Payment verification is required",
    "human_escalation_pending": "Human support escalation is pending",
    "human_escalation_assigned": "A human support agent is assigned",
}


def show_chat() -> None:
    st.title("💬 AI Customer Support")
    st.caption(
        "Ask about billing, connectivity, or a support request. "
        "Cognify will use the authenticated support workflow."
    )
    if st.button("Clear visible chat", key="clear_visible_chat"):
        st.session_state["active_conversation_id"] = None
        st.session_state.pop("last_chat_response", None)
        st.rerun()
    st.caption("Clearing the view does not delete the saved conversation.")

    api = CognifyAPI(st.session_state["access_token"])
    conversation_id = st.session_state.get("active_conversation_id")
    messages: list[dict[str, Any]] = []

    if conversation_id:
        result = api.get_conversation(conversation_id)
        if result.success and isinstance(result.data, dict):
            stored_messages = result.data.get("messages", [])
            if isinstance(stored_messages, list):
                messages = [
                    message
                    for message in stored_messages
                    if isinstance(message, dict)
                ]
        elif result.status_code == 404:
            st.session_state["active_conversation_id"] = None
            st.session_state.pop("last_chat_response", None)
            st.warning("That conversation is no longer available. Start a new one.")
            conversation_id = None
        else:
            show_api_error(result)
            return

    latest_assistant_index = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if messages[index].get("role") == "assistant"
        ),
        None,
    )
    last_response = st.session_state.get("last_chat_response")
    show_metadata = (
        isinstance(last_response, dict)
        and last_response.get("conversation_id") == conversation_id
    )

    for index, message in enumerate(messages):
        role = "assistant" if message.get("role") == "assistant" else "user"
        with st.chat_message(role):
            content = message.get("content", "")
            st.markdown(content)
            if (
                role == "assistant"
                and index == latest_assistant_index
                and show_metadata
                and content == last_response.get("answer")
            ):
                _show_response_metadata(last_response)

    prompt = st.chat_input("Type your message...")
    if prompt:
        with st.spinner("Cognify is preparing a response..."):
            result = api.send_message(prompt, conversation_id)
        if not result.success:
            show_api_error(result)
            return
        response = result.data
        if not isinstance(response, dict):
            st.error("The backend returned an invalid chat response.")
            return
        response_conversation_id = response.get("conversation_id")
        if not isinstance(response_conversation_id, str) or not response_conversation_id:
            st.error("The backend returned an invalid conversation identifier.")
            return

        st.session_state["active_conversation_id"] = response_conversation_id
        st.session_state["last_chat_response"] = {
            "conversation_id": response_conversation_id,
            "answer": _extract_answer(response),
            "intent": response.get("intent"),
            "action_taken": response.get("action_taken"),
            "ticket_id": response.get("ticket_id"),
            "payment_status": response.get("payment_status"),
            "escalation_id": response.get("escalation_id"),
            "escalation_status": response.get("escalation_status"),
            "sources": response.get("sources", []),
        }
        st.rerun()


def _extract_answer(response: dict[str, Any]) -> str:
    for key in ("answer", "response_message", "message"):
        answer = response.get(key)
        if isinstance(answer, str) and answer.strip():
            return answer.strip()
    return "I received your request, but no response text was returned."


def _show_response_metadata(response: dict[str, Any]) -> None:
    action = response.get("action_taken")
    action_label = _ACTION_LABELS.get(action) if isinstance(action, str) else None
    if action_label:
        if action in {"ticket_created", "human_escalation_assigned"}:
            st.success(action_label)
        else:
            st.info(action_label)

    ticket_id = response.get("ticket_id")
    if isinstance(ticket_id, str) and ticket_id:
        st.caption(f"Ticket ID: {ticket_id}")

    escalation_id = response.get("escalation_id")
    escalation_status = response.get("escalation_status")
    if escalation_id is not None and isinstance(escalation_status, str):
        st.caption(f"Escalation {escalation_id}: {escalation_status.title()}")

    payment_status = response.get("payment_status")
    if isinstance(payment_status, str):
        st.caption(f"Payment status (local sample): {payment_status.replace('_', ' ').title()}")

    intent = response.get("intent")
    if isinstance(intent, str) and intent:
        st.caption(f"Detected intent: {intent.replace('_', ' ').title()}")

    sources = response.get("sources")
    if isinstance(sources, list) and sources:
        with st.expander("Knowledge sources"):
            for source in sources:
                if not isinstance(source, dict):
                    continue
                name = source.get("source")
                similarity = source.get("similarity")
                if isinstance(name, str):
                    if isinstance(similarity, (int, float)):
                        st.caption(f"{name} · relevance {similarity:.0%}")
                    else:
                        st.caption(name)
