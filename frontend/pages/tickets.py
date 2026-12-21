from typing import Any

import streamlit as st

from frontend.api_client import CognifyAPI
from frontend.auth import show_api_error


def show_tickets() -> None:
    st.title("🎫 My Tickets")
    result = CognifyAPI(st.session_state["access_token"]).get_my_tickets()
    if not result.success:
        show_api_error(result)
        return
    tickets = result.data
    if not isinstance(tickets, list):
        st.error("The backend returned an invalid ticket list.")
        return
    if not tickets:
        st.info("You do not have any support tickets yet.")
        return

    for ticket in tickets:
        if not isinstance(ticket, dict):
            continue
        _show_ticket(ticket)


def _show_ticket(ticket: dict[str, Any]) -> None:
    with st.container(border=True):
        st.subheader(ticket.get("subject", "Support request"))
        left, middle, right = st.columns(3)
        left.metric("Status", str(ticket.get("status", "unknown")).replace("_", " ").title())
        middle.metric("Priority", str(ticket.get("priority", "normal")).title())
        right.caption(f"Created: {ticket.get('created_at', 'Unknown')}")
        st.caption(f"Ticket ID: {ticket.get('id', 'Unavailable')}")
        st.write(ticket.get("description", ""))
        notes = ticket.get("resolution_notes")
        if notes:
            st.info(f"Resolution notes: {notes}")
