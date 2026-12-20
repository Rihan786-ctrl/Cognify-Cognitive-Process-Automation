import logging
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
            "customer_number": "ISP-SUPPORT-1",
            "name": "Support Workflow Customer",
            "email": "support.workflow@example.test",
        },
    )
    assert response.status_code == 201
    return response.json()


def create_payment(client: TestClient, customer_id: int, status: str) -> None:
    response = client.post(
        "/api/v1/payments",
        json={
            "customer_id": customer_id,
            "amount_cents": 99900,
            "status": status,
        },
    )
    assert response.status_code == 201


def test_paid_billing_connectivity_complaint_creates_high_priority_ticket(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    customer = create_customer(client)
    create_payment(client, customer["id"], "paid")
    caplog.set_level(logging.INFO, logger="app.workflows.support_workflow")

    response = client.post(
        "/api/v1/support/process",
        json={
            "customer_id": customer["id"],
            "message": "I paid my internet bill, but my internet is still disconnected. Please fix this.",
        },
    )

    result = response.json()
    tickets = client.get(f"/api/v1/customers/{customer['id']}/tickets").json()
    assert response.status_code == 200
    assert result["intent"] == "billing_connectivity"
    assert result["payment_status"] == "paid"
    assert result["action_taken"] == "ticket_created"
    assert result["ticket_priority"] == "high"
    assert result["ticket_id"] == tickets[0]["id"]
    assert tickets[0]["priority"] == "high"
    assert any("Payment Verification Policy" in item for item in result["suggested_steps"])
    assert any(
        record.action_taken == "ticket_created"
        and record.ticket_id == result["ticket_id"]
        for record in caplog.records
    )


def test_pending_payment_requires_review_without_creating_ticket(client: TestClient) -> None:
    customer = create_customer(client)
    create_payment(client, customer["id"], "paid")
    create_payment(client, customer["id"], "pending")

    response = client.post(
        "/api/v1/support/process",
        json={
            "customer_id": customer["id"],
            "message": "I paid my internet bill, but my internet is still disconnected.",
        },
    )

    assert response.status_code == 200
    assert response.json()["action_taken"] == "payment_review_required"
    assert response.json()["ticket_id"] is None
    assert client.get("/api/v1/tickets").json() == []


def test_missing_payment_requires_verification_without_creating_ticket(
    client: TestClient,
) -> None:
    customer = create_customer(client)

    response = client.post(
        "/api/v1/support/process",
        json={
            "customer_id": customer["id"],
            "message": "My internet bill was paid but my connection is disconnected.",
        },
    )

    assert response.status_code == 200
    assert response.json()["action_taken"] == "payment_verification_required"
    assert response.json()["payment_status"] is None
    assert response.json()["ticket_id"] is None
    assert client.get("/api/v1/tickets").json() == []


def test_general_complaint_creates_medium_priority_ticket(client: TestClient) -> None:
    customer = create_customer(client)

    response = client.post(
        "/api/v1/support/process",
        json={
            "customer_id": customer["id"],
            "message": "My router is making unusual noises.",
        },
    )

    assert response.status_code == 200
    assert response.json()["intent"] == "general"
    assert response.json()["action_taken"] == "ticket_created"
    assert response.json()["ticket_priority"] == "medium"
    assert any(
        "Internet Connectivity Troubleshooting" in item
        for item in response.json()["suggested_steps"]
    )


def test_repeated_open_complaint_reuses_ticket_until_it_is_resolved(
    client: TestClient,
) -> None:
    customer = create_customer(client)
    message = "My router is making unusual noises."
    first = client.post(
        "/api/v1/support/process",
        json={"customer_id": customer["id"], "message": message},
    )
    duplicate = client.post(
        "/api/v1/support/process",
        json={
            "customer_id": customer["id"],
            "message": " MY ROUTER IS MAKING UNUSUAL NOISES. ",
        },
    )

    assert first.status_code == 200
    assert duplicate.status_code == 200
    assert first.json()["action_taken"] == "ticket_created"
    assert duplicate.json()["action_taken"] == "existing_ticket_reused"
    assert duplicate.json()["ticket_id"] == first.json()["ticket_id"]
    assert len(client.get(f"/api/v1/customers/{customer['id']}/tickets").json()) == 1

    resolved = client.patch(
        f"/api/v1/tickets/{first.json()['ticket_id']}/status",
        json={"status": "resolved"},
    )
    next_request = client.post(
        "/api/v1/support/process",
        json={"customer_id": customer["id"], "message": message},
    )

    assert resolved.status_code == 200
    assert next_request.status_code == 200
    assert next_request.json()["action_taken"] == "ticket_created"
    assert next_request.json()["ticket_id"] != first.json()["ticket_id"]
    assert len(client.get(f"/api/v1/customers/{customer['id']}/tickets").json()) == 2


def test_unknown_customer_returns_404_and_invalid_message_returns_422(
    client: TestClient,
) -> None:
    unknown_customer = client.post(
        "/api/v1/support/process",
        json={"customer_id": 999, "message": "My internet is disconnected."},
    )
    invalid_message = client.post(
        "/api/v1/support/process",
        json={"customer_id": 1, "message": "Help"},
    )

    assert unknown_customer.status_code == 404
    assert invalid_message.status_code == 422


def test_support_route_is_registered_in_openapi(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()

    assert "/api/v1/support/process" in openapi["paths"]
    assert "post" in openapi["paths"]["/api/v1/support/process"]
