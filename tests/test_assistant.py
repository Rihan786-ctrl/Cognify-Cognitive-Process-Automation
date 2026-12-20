from fastapi.testclient import TestClient

from tests.helpers import authenticate_as, register_customer


def create_customer(client: TestClient) -> dict[str, object]:
    return register_customer(
        client,
        name="Jamie Rivera",
        email="jamie.rivera@example.test",
    )


def test_chat_detects_multiple_intents_and_returns_local_sources(client: TestClient) -> None:
    create_customer(client)
    response = client.post(
        "/api/v1/assistant/chat",
        json={
            "message": "My internet is disconnected and I already paid my bill.",
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["primary_intent"] == "connectivity"
    assert set(result["intents"]) == {"connectivity", "payment"}
    assert {source["id"] for source in result["sources"]} >= {
        "internet_troubleshooting",
        "payment_policy",
    }
    assert result["mode"] == "local_faq"
    assert "has not checked live" in result["reply"]


def test_follow_up_uses_context_and_persists_assistant_turns(client: TestClient) -> None:
    create_customer(client)
    first = client.post(
        "/api/v1/assistant/chat",
        json={"message": "My internet is disconnected."},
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
    second_customer = register_customer(
        client,
        name="Taylor Lee",
        email="taylor.lee@example.test",
    )
    authenticate_as(client, first_customer)
    conversation = client.post(
        "/api/v1/conversations",
        json={},
    ).json()
    authenticate_as(client, second_customer)
    mismatch = client.post(
        "/api/v1/assistant/chat",
        json={
            "conversation_id": conversation["id"],
            "message": "I cannot sign in.",
        },
    )
    client.headers.pop("Authorization", None)
    unauthenticated = client.post(
        "/api/v1/assistant/chat",
        json={"message": "I cannot sign in."},
    )

    assert mismatch.status_code == 404
    assert unauthenticated.status_code == 401


def test_unmatched_question_gets_clarification_instead_of_invented_answer(
    client: TestClient,
) -> None:
    create_customer(client)
    response = client.post(
        "/api/v1/assistant/chat",
        json={"message": "Can you recommend a movie?"},
    )

    assert response.status_code == 200
    assert response.json()["primary_intent"] == "other"
    assert response.json()["sources"] == []
    assert "couldn't find a matching answer" in response.json()["reply"].lower()
