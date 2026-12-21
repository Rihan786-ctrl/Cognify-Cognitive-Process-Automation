from datetime import datetime
from typing import Any

import streamlit as st

from frontend.api_client import CognifyAPI
from frontend.auth import show_api_error


def show_history() -> None:
    st.title("🕒 Conversation History")
    result = CognifyAPI(st.session_state["access_token"]).get_conversations()
    if not result.success:
        show_api_error(result)
        return
    conversations = result.data
    if not isinstance(conversations, list):
        st.error("The backend returned an invalid conversation list.")
        return
    if not conversations:
        st.info("Your conversations will appear here after you contact AI Support.")
        return

    conversation_by_id = {
        item["id"]: item
        for item in conversations
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if not conversation_by_id:
        st.info("No conversations are available yet.")
        return
    selected_id = st.selectbox(
        "Choose a conversation",
        options=list(conversation_by_id),
        format_func=lambda conversation_id: _conversation_label(
            conversation_by_id[conversation_id]
        ),
    )
    selected = conversation_by_id[selected_id]
    _show_messages(selected.get("messages", []))
    st.button(
        "Continue in AI Support",
        on_click=_continue_conversation,
        args=(selected_id,),
        use_container_width=True,
    )


def _conversation_label(conversation: dict[str, Any]) -> str:
    created_at = conversation.get("created_at", "")
    try:
        timestamp = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        label = timestamp.strftime("%b %d, %Y %H:%M UTC")
    except (AttributeError, ValueError):
        label = "Conversation"
    message_count = len(conversation.get("messages", []))
    return f"{label} · {message_count} messages"


def _show_messages(messages: Any) -> None:
    if not isinstance(messages, list) or not messages:
        st.info("This conversation has no messages.")
        return
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = "assistant" if message.get("role") == "assistant" else "user"
        with st.chat_message(role):
            st.markdown(message.get("content", ""))


def _continue_conversation(conversation_id: str) -> None:
    st.session_state["active_conversation_id"] = conversation_id
    st.session_state["navigation"] = "AI Support"
