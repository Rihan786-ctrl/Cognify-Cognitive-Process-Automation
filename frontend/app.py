import streamlit as st

from frontend.api_client import CognifyAPI
from frontend.auth import clear_authentication, show_api_error, show_authentication
from frontend.dashboard import show_dashboard


st.set_page_config(
    page_title="Cognify | AI Support",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .stApp { background-color: #0E1117; }
    [data-testid="stSidebar"] { background-color: #161B22; }
    .main-title { font-size: 2.4rem; font-weight: 700; }
    .subtitle { color: #A0AEC0; }
    [data-testid="stChatMessage"] {
        border-radius: 14px;
        padding: 12px;
        margin-bottom: 10px;
    }
    [data-testid="stChatInput"] { border-radius: 14px; }
    .stButton button { border-radius: 10px; font-weight: 600; }
    </style>
    """,
    unsafe_allow_html=True,
)

if not st.session_state.get("access_token"):
    show_authentication()
else:
    token = st.session_state["access_token"]
    if not st.session_state.get("profile"):
        profile_result = CognifyAPI(token).get_profile()
        if not profile_result.success:
            if profile_result.status_code == 401:
                clear_authentication("Your session expired. Please sign in again.")
                st.rerun()
            show_api_error(profile_result)
            st.stop()
        st.session_state["profile"] = profile_result.data
    show_dashboard()
