from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import requests
import pytest
from streamlit.testing.v1 import AppTest

from frontend.api_client import CognifyAPI


def test_login_form_header_merges_with_common_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_response = SimpleNamespace(
        status_code=200,
        json=lambda: {"access_token": "test-token"},
    )
    request = Mock(return_value=fake_response)
    monkeypatch.setattr("frontend.api_client.requests.request", request)

    result = CognifyAPI().login("person@example.test", "password")

    assert result.success
    assert result.data == {"access_token": "test-token"}
    assert request.call_args.kwargs["headers"] == {
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    assert request.call_args.kwargs["data"] == {
        "username": "person@example.test",
        "password": "password",
    }


def test_api_client_sends_bearer_token_and_chat_conversation_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_response = SimpleNamespace(
        status_code=200,
        json=lambda: {"conversation_id": "conversation", "answer": "Hello"},
    )
    request = Mock(return_value=fake_response)
    monkeypatch.setattr("frontend.api_client.requests.request", request)

    result = CognifyAPI("secret-token").send_message(
        "Follow-up",
        "conversation",
    )

    assert result.success
    assert request.call_args.kwargs["headers"]["Authorization"] == (
        "Bearer secret-token"
    )
    assert request.call_args.kwargs["json"] == {
        "message": "Follow-up",
        "conversation_id": "conversation",
    }


def test_api_client_uses_customer_owned_ticket_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_response = SimpleNamespace(status_code=200, json=lambda: [])
    request = Mock(return_value=fake_response)
    monkeypatch.setattr("frontend.api_client.requests.request", request)

    result = CognifyAPI("test-token").get_my_tickets()

    assert result.success
    assert request.call_args.kwargs["url"].endswith("/customers/me/tickets")


def test_api_client_sanitizes_validation_errors_without_echoing_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "password-that-must-not-be-echoed"
    fake_response = SimpleNamespace(
        status_code=422,
        json=lambda: {
            "detail": [
                {
                    "loc": ["body", "password"],
                    "msg": "Input should be a valid string",
                    "input": secret,
                }
            ]
        },
    )
    monkeypatch.setattr(
        "frontend.api_client.requests.request",
        Mock(return_value=fake_response),
    )

    result = CognifyAPI().register("Customer", "bad", secret)

    assert not result.success
    assert result.status_code == 422
    assert result.error == "Input should be a valid string"
    assert secret not in (result.error or "")


def test_api_client_returns_safe_connection_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = Mock(
        side_effect=requests.exceptions.ConnectionError(
            "private connection detail"
        )
    )
    monkeypatch.setattr("frontend.api_client.requests.request", request)

    result = CognifyAPI().get_profile()

    assert not result.success
    assert result.status_code is None
    assert result.error == (
        "Cannot connect to Cognify. Check that the backend is running."
    )


def test_streamlit_app_renders_authentication_when_logged_out() -> None:
    app_path = Path(__file__).resolve().parents[1] / "frontend" / "app.py"
    app = AppTest.from_file(app_path).run()

    assert not app.exception
    assert app.title[0].value == "Welcome to Cognify"
    assert [tab.label for tab in app.tabs] == ["Login", "Create account"]


def test_streamlit_dashboard_logout_returns_to_authentication() -> None:
    app_path = Path(__file__).resolve().parents[1] / "frontend" / "app.py"
    app = AppTest.from_file(app_path)
    app.session_state["access_token"] = "test-token"
    app.session_state["profile"] = {
        "name": "Ada Customer",
        "email": "ada@example.test",
    }

    app.run()
    assert not app.exception
    assert app.button[0].label == "Logout"

    app.button[0].click().run()

    assert not app.exception
    assert app.title[0].value == "Welcome to Cognify"


def test_streamlit_chat_shows_backend_answer_ticket_and_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_path = Path(__file__).resolve().parents[1] / "frontend" / "app.py"
    conversation_id = "00000000-0000-0000-0000-000000000001"
    answer = "A support ticket has been created for your connection issue."
    chat_response = {
        "conversation_id": conversation_id,
        "intent": "billing_connectivity",
        "action_taken": "ticket_created",
        "ticket_id": "ticket-123",
        "payment_status": "paid",
        "escalation_id": None,
        "escalation_status": None,
        "answer": answer,
        "sources": [{"source": "payment_policy.txt", "similarity": 0.82}],
    }

    def fake_request(method: str, url: str, **kwargs: object) -> SimpleNamespace:
        if method == "POST" and url.endswith("/chat"):
            return SimpleNamespace(status_code=200, json=lambda: chat_response)
        if method == "GET" and url.endswith(f"/conversations/{conversation_id}"):
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "id": conversation_id,
                    "messages": [
                        {"role": "customer", "content": "My internet is disconnected."},
                        {"role": "assistant", "content": answer},
                    ],
                },
            )
        raise AssertionError(f"Unexpected API request: {method} {url} {kwargs}")

    monkeypatch.setattr("frontend.api_client.requests.request", fake_request)
    app = AppTest.from_file(app_path)
    app.session_state["access_token"] = "test-token"
    app.session_state["profile"] = {
        "name": "Ada Customer",
        "email": "ada@example.test",
    }
    app.session_state["navigation"] = "AI Support"
    app.run()
    app.chat_input[0].set_value("My internet is disconnected.").run()

    assert not app.exception
    assert any(element.value == answer for element in app.markdown)
    assert any(element.value == "Ticket created" for element in app.success)
    captions = [element.value for element in app.caption]
    assert "Ticket ID: ticket-123" in captions
    assert "Payment status (local sample): Paid" in captions
    assert any(
        element.value == "payment_policy.txt · relevance 82%"
        for element in app.caption
    )


def test_clear_visible_chat_keeps_saved_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_path = Path(__file__).resolve().parents[1] / "frontend" / "app.py"
    conversation_id = "00000000-0000-0000-0000-000000000002"
    request = Mock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {
                "id": conversation_id,
                "messages": [
                    {"role": "customer", "content": "Previous question"},
                    {"role": "assistant", "content": "Previous answer"},
                ],
            },
        )
    )
    monkeypatch.setattr("frontend.api_client.requests.request", request)

    app = AppTest.from_file(app_path)
    app.session_state["access_token"] = "test-token"
    app.session_state["profile"] = {
        "name": "Ada Customer",
        "email": "ada@example.test",
    }
    app.session_state["navigation"] = "AI Support"
    app.session_state["active_conversation_id"] = conversation_id
    app.session_state["last_chat_response"] = {
        "conversation_id": conversation_id,
        "answer": "Previous answer",
    }
    app.run()
    assert any(element.value == "Previous answer" for element in app.markdown)

    clear_button = next(
        button for button in app.button if button.label == "Clear visible chat"
    )
    clear_button.click().run()

    assert app.session_state["active_conversation_id"] is None
    assert "last_chat_response" not in app.session_state
    assert request.call_count == 1
