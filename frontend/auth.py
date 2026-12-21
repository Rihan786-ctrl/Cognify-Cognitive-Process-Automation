import streamlit as st

from frontend.api_client import CognifyAPI


def clear_authentication(message: str | None = None) -> None:
    st.session_state.clear()
    if message:
        st.session_state["auth_notice"] = message


def show_api_error(result: object) -> None:
    status_code = getattr(result, "status_code", None)
    if status_code == 401:
        clear_authentication("Your session expired. Please sign in again.")
        st.rerun()
    st.error(getattr(result, "error", None) or "The request could not be completed.")


def show_authentication() -> None:
    st.title("Welcome to Cognify")
    st.caption("AI-powered customer support")
    notice = st.session_state.pop("auth_notice", None)
    if notice:
        st.info(notice)

    login_tab, register_tab = st.tabs(["Login", "Create account"])
    with login_tab:
        with st.form("login_form", clear_on_submit=True):
            email = st.text_input("Email address", autocomplete="email")
            password = st.text_input(
                "Password",
                type="password",
                autocomplete="current-password",
            )
            submitted = st.form_submit_button(
                "Login",
                use_container_width=True,
            )
        if submitted:
            if not email.strip() or not password:
                st.error("Enter your email and password.")
            else:
                result = CognifyAPI().login(email.strip(), password)
                if not result.success:
                    show_api_error(result)
                elif not isinstance(result.data, dict):
                    st.error("The backend returned an invalid sign-in response.")
                else:
                    token = result.data.get("access_token")
                    if not isinstance(token, str) or not token:
                        st.error("The backend did not return a valid sign-in token.")
                    else:
                        profile_result = CognifyAPI(token).get_profile()
                        if not profile_result.success:
                            show_api_error(profile_result)
                        elif not isinstance(profile_result.data, dict):
                            st.error("The backend returned an invalid customer profile.")
                        else:
                            st.session_state["access_token"] = token
                            st.session_state["profile"] = profile_result.data
                            st.session_state["active_conversation_id"] = None
                            st.rerun()

    with register_tab:
        with st.form("register_form", clear_on_submit=True):
            name = st.text_input("Full name", autocomplete="name")
            register_email = st.text_input(
                "Email address",
                autocomplete="email",
                key="register_email",
            )
            register_password = st.text_input(
                "Password (at least 8 characters)",
                type="password",
                autocomplete="new-password",
            )
            submitted = st.form_submit_button(
                "Create account",
                use_container_width=True,
            )
        if submitted:
            if not name.strip() or not register_email.strip() or not register_password:
                st.error("Complete all fields to create your account.")
            else:
                result = CognifyAPI().register(
                    name.strip(),
                    register_email.strip(),
                    register_password,
                )
                if result.success:
                    st.success("Your account is ready. Sign in to continue.")
                else:
                    show_api_error(result)
