from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.schemas import RAGResponse, RAGSource
from app.services import llm_service, rag_service


@pytest.fixture
def client() -> Iterator[TestClient]:
    application = create_app("sqlite://")
    with TestClient(application) as test_client:
        yield test_client


def test_groq_client_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GROQ_API_KEY is not configured"):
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
    assert "only the supplied knowledge context" in captured_messages[0]["content"]
    assert "cannot execute actions" in captured_messages[0]["content"]
    assert "Do not add technical details" in captured_messages[0]["content"]
    assert "Source: internet_troubleshooting.txt" in captured_messages[1]["content"]


def test_rag_service_uses_local_tfidf_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, str] = {}

    def fake_answer(question: str, context: str) -> str:
        captured["question"] = question
        captured["context"] = context
        return "The payment policy says to check the latest payment record."

    monkeypatch.setattr(rag_service, "generate_answer", fake_answer)
    question = "I paid my bill but service is still disconnected"

    response = rag_service.ask_knowledge_base(question, top_k=2)

    assert response.answer.startswith("The payment policy")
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
    assert response.json()["detail"] == "GROQ_API_KEY is not configured"


def test_rag_endpoint_validates_top_k(client: TestClient) -> None:
    response = client.post(
        "/api/v1/rag/ask",
        json={"question": "How do I fix my internet connection?", "top_k": 6},
    )

    assert response.status_code == 422
