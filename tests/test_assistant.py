from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    application = create_app("sqlite://")
    with TestClient(application) as test_client:
        yield test_client


def create_customer(client: TestClient) -> dict[str, object]:
    response = client.post(
        "/api/v1/customers",
        json={
            "customer_number": "ISP-2001",
            "name": "Jamie Rivera",
            "email": "jamie.rivera@example.test",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_chat_detects_multiple_intents_and_returns_local_sources(client: TestClient) -> None:
    customer = create_customer(client)
    response = client.post(
        "/api/v1/assistant/chat",
        json={
            "customer_id": customer["id"],
            "message": "My internet is disconnected and I already paid my bill.",
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["primary_intent"] == "connectivity"
    assert set(result["intents"]) == {"connectivity", "payment"}
    assert {source["id"] for source in result["sources"]} >= {
        "connectivity-basics",
        "payment-confirmation",
    }
    assert result["mode"] == "local_faq"
    assert "has not checked live" in result["reply"]


def test_follow_up_uses_context_and_persists_assistant_turns(client: TestClient) -> None:
    customer = create_customer(client)
    first = client.post(
        "/api/v1/assistant/chat",
        json={"customer_id": customer["id"], "message": "My internet is disconnected."},
    ).json()
    follow_up = client.post(
        "/api/v1/assistant/chat",
        json={"conversation_id": first["conversation_id"], "message": "Same problem still."},
    )
    history = client.get(f"/api/v1/conversations/{first['conversation_id']}")

    assert follow_up.status_code == 200
    assert follow_up.json()["used_context"] is True
    assert follow_up.json()["primary_intent"] == "connectivity"
    assert len(history.json()["messages"]) == 4
    assert history.json()["messages"][-1]["role"] == "assistant"


def test_chat_rejects_customer_mismatch_and_missing_customer(client: TestClient) -> None:
    first_customer = create_customer(client)
    second_customer_response = client.post(
        "/api/v1/customers",
        json={
            "customer_number": "ISP-2002",
            "name": "Taylor Lee",
            "email": "taylor.lee@example.test",
        },
    )
    second_customer = second_customer_response.json()
    conversation = client.post(
        "/api/v1/conversations",
        json={"customer_id": first_customer["id"]},
    ).json()
    mismatch = client.post(
        "/api/v1/assistant/chat",
        json={
            "customer_id": second_customer["id"],
            "conversation_id": conversation["id"],
            "message": "I cannot sign in.",
        },
    )
    unknown_customer = client.post(
        "/api/v1/assistant/chat",
        json={"customer_id": 999, "message": "I cannot sign in."},
    )

    assert mismatch.status_code == 409
    assert unknown_customer.status_code == 404


def test_unmatched_question_gets_clarification_instead_of_invented_answer(
    client: TestClient,
) -> None:
    customer = create_customer(client)
    response = client.post(
        "/api/v1/assistant/chat",
        json={"customer_id": customer["id"], "message": "Can you recommend a movie?"},
    )

    assert response.status_code == 200
    assert response.json()["primary_intent"] == "other"
    assert response.json()["sources"] == []
    assert "couldn't find a matching answer" in response.json()["reply"].lower()
