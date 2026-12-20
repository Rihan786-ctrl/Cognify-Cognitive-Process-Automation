from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    application = create_app("sqlite://")
    with TestClient(application) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("query", "expected_source"),
    [
        ("My router is powered on but I cannot access websites.", "internet_troubleshooting.txt"),
        ("I paid my bill but my service is still disconnected.", "payment_policy.txt"),
        ("The customer is angry and wants to speak with a human agent.", "ticket_escalation.txt"),
        ("My internet keeps disconnecting repeatedly.", "ticket_escalation.txt"),
    ],
)
def test_knowledge_search_returns_relevant_document(
    client: TestClient,
    query: str,
    expected_source: str,
) -> None:
    response = client.post(
        "/api/v1/knowledge/search",
        json={"query": query, "top_k": 3},
    )

    assert response.status_code == 200
    results = response.json()
    assert expected_source in [result["source"] for result in results]
    assert all(result["score"] > 0 for result in results)
    assert [result["score"] for result in results] == sorted(
        (result["score"] for result in results),
        reverse=True,
    )


def test_knowledge_search_respects_top_k_and_returns_no_unrelated_documents(
    client: TestClient,
) -> None:
    limited = client.post(
        "/api/v1/knowledge/search",
        json={"query": "router internet troubleshooting", "top_k": 1},
    )
    unrelated = client.post(
        "/api/v1/knowledge/search",
        json={"query": "recommend a movie", "top_k": 3},
    )
    invalid_top_k = client.post(
        "/api/v1/knowledge/search",
        json={"query": "router troubleshooting", "top_k": 6},
    )

    assert limited.status_code == 200
    assert len(limited.json()) == 1
    assert unrelated.status_code == 200
    assert unrelated.json() == []
    assert invalid_top_k.status_code == 422


def test_knowledge_search_is_exposed_in_openapi(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()

    assert "/api/v1/knowledge/search" in openapi["paths"]
    assert "post" in openapi["paths"]["/api/v1/knowledge/search"]
