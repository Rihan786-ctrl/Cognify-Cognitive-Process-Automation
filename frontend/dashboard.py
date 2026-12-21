import streamlit as st

from frontend.auth import clear_authentication
from frontend.pages.chat import show_chat
from frontend.pages.history import show_history
from frontend.pages.tickets import show_tickets


def show_dashboard() -> None:
    profile = st.session_state.get("profile", {})
    with st.sidebar:
        st.title("🤖 Cognify")
        st.caption("Customer Support Platform")
        st.divider()
        st.write(f"Welcome, {profile.get('name', 'Customer')}")
        st.caption(profile.get("email", ""))
        page = st.radio(
            "Navigation",
            ["Dashboard", "AI Support", "My Tickets", "Conversation History"],
            key="navigation",
        )
        st.divider()
        if st.button("Logout", use_container_width=True):
            clear_authentication()
            st.rerun()

    if page == "Dashboard":
        show_home(profile)
    elif page == "AI Support":
        show_chat()
    elif page == "My Tickets":
        show_tickets()
    else:
        show_history()


def show_home(profile: dict[str, object]) -> None:
    st.markdown('<p class="main-title">How can we help you today?</p>', unsafe_allow_html=True)
    st.markdown(
        '<p class="subtitle">Your AI-powered customer support assistant.</p>',
        unsafe_allow_html=True,
    )
    st.write(f"Signed in as **{profile.get('name', 'Customer')}**.")

    support, tickets, history = st.columns(3)
    with support:
        st.subheader("💬 AI Support")
        st.write("Ask a question and get help with your support issue.")
    with tickets:
        st.subheader("🎫 My Tickets")
        st.write("Review the status and details of your support requests.")
    with history:
        st.subheader("🕒 History")
        st.write("Return to an earlier conversation whenever you need.")
    st.info("Choose a section from the sidebar to get started.")
