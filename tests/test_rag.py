import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from groq import APIError
from groq.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from app.core.exceptions import ServiceUnavailableError
from app.schemas import RAGResponse, RAGSource
from app.services import llm_service, rag_service


def test_groq_client_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with pytest.raises(ServiceUnavailableError, match="credentials are not configured"):
        llm_service.get_groq_client()


def test_generate_answer_uses_groq_chat_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_model: list[str] = []
    captured_messages: list[dict[str, str]] = []

    def fake_create(
        *,
        model: str,
        messages: list[dict[str, str]],
    ) -> SimpleNamespace:
        captured_model.append(model)
        captured_messages.extend(messages)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Restart the router."))]
        )

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fake_create),
        )
    )
    monkeypatch.setattr(llm_service, "get_groq_client", lambda: fake_client)

    answer = llm_service.generate_answer(
        "Internet is down",
        "Source: internet_troubleshooting.txt\nRestart the router.",
    )

    assert answer == "Restart the router."
    assert captured_model == [llm_service.CHAT_MODEL]
    assert "backend will separately provide the verified summary" in captured_messages[0]["content"]
    assert "do not restate them" in captured_messages[0]["content"]
    assert "Do not add technical details" in captured_messages[0]["content"]
    assert "Source: internet_troubleshooting.txt" in captured_messages[1]["content"]


def test_generate_answer_maps_groq_api_error_without_logging_provider_details(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider_error = APIError(
        "private provider response",
        httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        body={"api_key": "do-not-log-this"},
    )

    def fail_create(**_: object) -> None:
        raise provider_error

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fail_create),
        )
    )
    monkeypatch.setattr(llm_service, "get_groq_client", lambda: fake_client)
    caplog.set_level(logging.ERROR, logger="app.services.llm_service")

    with pytest.raises(ServiceUnavailableError):
        llm_service.generate_answer("Help with my connection", "Network guidance.")

    assert "private provider response" not in caplog.text
    assert "do-not-log-this" not in caplog.text


def test_agent_maps_groq_api_error_to_service_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_error = APIError(
        "provider unavailable",
        httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        body=None,
    )

    def fail_create(**_: object) -> None:
        raise provider_error

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fail_create),
        )
    )
    monkeypatch.setattr(llm_service, "get_groq_client", lambda: fake_client)

    def unexpected_tool_call(name: str, arguments: str) -> str:
        raise AssertionError(f"Unexpected tool call: {name} {arguments}")

    with pytest.raises(ServiceUnavailableError):
        llm_service.run_tool_calling_agent(
            question="My internet is disconnected.",
            conversation_history=[],
            tools=[],
            execute_tool=unexpected_tool_call,
        )


def test_generated_guidance_drops_unsupported_technical_instructions() -> None:
    guidance = (
        "Restart the router and check the WAN light.\n"
        "Connect directly to the modem and replace the cable.\n"
        "Wait 30 seconds, then factory reset the router."
    )
    retrieved_context = (
        "Check whether the WAN light indicates a connection problem. "
        "Restart the router and allow it a few minutes to reconnect. "
        "Check whether another device can access the network."
    )

    answer, omitted = llm_service.validate_generated_guidance(
        guidance,
        retrieved_context,
    )

    assert omitted
    assert "Restart the router and check the WAN light." in answer
    assert "modem" not in answer
    assert "30 seconds" not in answer
    assert "factory reset" not in answer


def test_tool_calling_agent_executes_tool_and_returns_final_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool_call = SimpleNamespace(
        id="call-search",
        function=SimpleNamespace(
            name="search_support_knowledge",
            arguments='{"query":"router connection"}',
        ),
    )
    responses = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=None, tool_calls=[tool_call])
                )
            ]
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="Check the router status lights.",
                        tool_calls=None,
                    )
                )
            ]
        ),
    ]
    captured_messages: list[list[ChatCompletionMessageParam]] = []
    captured_tool_choices: list[str] = []

    def fake_create(
        *,
        model: str,
        messages: list[ChatCompletionMessageParam],
        tools: list[ChatCompletionToolParam],
        tool_choice: str,
    ) -> SimpleNamespace:
        assert model == llm_service.CHAT_MODEL
        assert tools
        captured_messages.append(list(messages))
        captured_tool_choices.append(tool_choice)
        return responses.pop(0)

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fake_create),
        )
    )
    monkeypatch.setattr(llm_service, "get_groq_client", lambda: fake_client)
    executed_tools: list[tuple[str, str]] = []

    def execute_tool(name: str, arguments: str) -> str:
        executed_tools.append((name, arguments))
        return '{"results":[]}'

    result = llm_service.run_tool_calling_agent(
        question="My router connection is down.",
        conversation_history=[("customer", "My internet stopped.")],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "search_support_knowledge",
                    "description": "Search local support documents.",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        execute_tool=execute_tool,
    )

    assert result.answer == "Check the router status lights."
    assert result.tool_names == ("search_support_knowledge",)
    assert executed_tools == [
        ("search_support_knowledge", '{"query":"router connection"}')
    ]
    assert captured_tool_choices == ["auto", "auto"]
    assert [
        message["role"] for message in captured_messages[1]
    ] == ["system", "user", "assistant", "tool"]
    tool_message = captured_messages[1][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["tool_call_id"] == "call-search"


def test_rag_service_uses_local_tfidf_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, str] = {}

    def fake_answer(question: str, context: str, **_: object) -> str:
        captured["question"] = question
        captured["context"] = context
        return "Payment is confirmed.\nRestart the router."

    monkeypatch.setattr(rag_service, "generate_answer", fake_answer)
    question = "I paid my bill but service is still disconnected"

    response = rag_service.ask_knowledge_base(question, top_k=2)

    assert response.answer.startswith("Restart the router.")
    assert "Payment is confirmed" not in response.answer
    assert "could not be verified" in response.answer
    assert any(source.source == "payment_policy.txt" for source in response.sources)
    assert all(0 <= source.similarity <= 1 for source in response.sources)
    assert captured["question"] == question
    assert "Payment Verification Policy" in captured["context"]


def test_rag_service_does_not_call_groq_without_local_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_generation(question: str, context: str) -> str:
        raise AssertionError(
            f"Unexpected Groq generation for {question!r} with context {context!r}"
        )

    monkeypatch.setattr(rag_service, "generate_answer", unexpected_generation)

    response = rag_service.ask_knowledge_base("recommend a movie about space")

    assert response.answer == "I could not find relevant support information."
    assert response.sources == []


def test_rag_endpoint_returns_answer_and_sources(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.routes.ask_knowledge_base",
        lambda **_: RAGResponse(
            answer="Check the router WAN light.",
            sources=[RAGSource(source="internet_troubleshooting.txt", similarity=0.82)],
        ),
    )

    response = client.post(
        "/api/v1/rag/ask",
        json={"question": "My Wi-Fi is down but router has power", "top_k": 1},
    )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "Check the router WAN light.",
        "sources": [
            {"source": "internet_troubleshooting.txt", "similarity": 0.82},
        ],
    }


def test_rag_endpoint_reports_missing_groq_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    response = client.post(
        "/api/v1/rag/ask",
        json={"question": "How can I fix my router internet connection?"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "A required service is temporarily unavailable."
    )


def test_rag_endpoint_returns_safe_503_on_groq_api_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider_error = APIError(
        "private provider response",
        httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        body={"api_key": "do-not-leak-this"},
    )

    def fail_create(**_: object) -> None:
        raise provider_error

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fail_create),
        )
    )
    monkeypatch.setattr(llm_service, "get_groq_client", lambda: fake_client)
    caplog.set_level(logging.INFO)

    response = client.post(
        "/api/v1/rag/ask",
        json={"question": "How can I troubleshoot my internet connection?"},
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": "A required service is temporarily unavailable."
    }
    assert response.headers["X-Request-ID"]
    assert "private provider response" not in response.text
    assert "do-not-leak-this" not in caplog.text


def test_rag_endpoint_validates_top_k(client: TestClient) -> None:
    response = client.post(
        "/api/v1/rag/ask",
        json={"question": "How do I fix my internet connection?", "top_k": 6},
    )

    assert response.status_code == 422
