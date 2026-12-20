from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import Payment, PaymentStatus


@pytest.fixture
def client() -> Iterator[TestClient]:
    application = create_app("sqlite://")
    with TestClient(application) as test_client:
        yield test_client


def create_customer(client: TestClient) -> dict[str, object]:
    response = client.post(
        "/api/v1/customers",
        json={
            "customer_number": "ISP-1001",
            "name": "Alex Morgan",
            "email": "alex.morgan@example.test",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_customer_creation_lookup_and_duplicate_conflict(client: TestClient) -> None:
    customer = create_customer(client)

    by_id = client.get(f"/api/v1/customers/{customer['id']}")
    by_number = client.get("/api/v1/customers/by-number/ISP-1001")
    listing = client.get("/api/v1/customers")
    duplicate = client.post(
        "/api/v1/customers",
        json={
            "customer_number": "ISP-1002",
            "name": "Another Customer",
            "email": "alex.morgan@example.test",
        },
    )

    assert by_id.status_code == 200
    assert by_number.json()["id"] == customer["id"]
    assert listing.json()[0]["id"] == customer["id"]
    assert duplicate.status_code == 409


def test_customer_update_validation_and_duplicate_conflict(client: TestClient) -> None:
    customer = create_customer(client)
    second_customer = client.post(
        "/api/v1/customers",
        json={
            "customer_number": "ISP-1002",
            "name": "Taylor Lee",
            "email": "taylor.lee@example.test",
        },
    ).json()

    updated = client.patch(
        f"/api/v1/customers/{customer['id']}",
        json={"name": "Alexandra Morgan"},
    )
    duplicate_email = client.patch(
        f"/api/v1/customers/{customer['id']}",
        json={"email": second_customer["email"]},
    )
    empty_update = client.patch(f"/api/v1/customers/{customer['id']}", json={})
    null_update = client.patch(f"/api/v1/customers/{customer['id']}", json={"name": None})

    assert updated.status_code == 200
    assert updated.json()["name"] == "Alexandra Morgan"
    assert updated.json()["email"] == customer["email"]
    assert duplicate_email.status_code == 409
    assert empty_update.status_code == 422
    assert null_update.status_code == 422


def test_customer_delete_without_related_records(client: TestClient) -> None:
    customer = create_customer(client)

    deleted = client.delete(f"/api/v1/customers/{customer['id']}")
    missing = client.get(f"/api/v1/customers/{customer['id']}")

    assert deleted.status_code == 204
    assert missing.status_code == 404


def test_customer_delete_is_blocked_when_history_exists(client: TestClient) -> None:
    customer = create_customer(client)
    client.post("/api/v1/conversations", json={"customer_id": customer["id"]})

    deleted = client.delete(f"/api/v1/customers/{customer['id']}")

    assert deleted.status_code == 409
    assert client.get(f"/api/v1/customers/{customer['id']}").status_code == 200


def test_backend_routes_are_documented_for_swagger(client: TestClient) -> None:
    docs = client.get("/docs")
    openapi = client.get("/openapi.json").json()

    assert docs.status_code == 200
    assert {"get", "post"} <= set(openapi["paths"]["/api/v1/customers"])
    assert {"get", "patch", "delete"} <= set(openapi["paths"]["/api/v1/customers/{customer_id}"])
    assert "post" in openapi["paths"]["/api/v1/payments"]
    assert "201" in openapi["paths"]["/api/v1/payments"]["post"]["responses"]
    assert {"get", "post"} <= set(openapi["paths"]["/api/v1/tickets"])
    assert "patch" in openapi["paths"]["/api/v1/tickets/{ticket_id}/status"]


def test_payment_lookup_and_missing_payment(client: TestClient) -> None:
    customer = create_customer(client)
    session_factory = client.app.state.session_factory
    with session_factory() as session:
        payment = Payment(
            customer_id=customer["id"],
            amount_cents=7500,
            currency="USD",
            status=PaymentStatus.PAID,
            paid_at=datetime.now(timezone.utc),
        )
        session.add(payment)
        session.commit()
        payment_id = payment.id

    latest = client.get(f"/api/v1/customers/{customer['id']}/payments/latest")
    verification = client.get(
        f"/api/v1/customers/{customer['id']}/payment-verification"
    )
    lookup = client.get(f"/api/v1/payments/{payment_id}")
    missing = client.get("/api/v1/customers/999/payments/latest")

    assert latest.status_code == 200
    assert latest.json()["status"] == "paid"
    assert verification.status_code == 200
    assert verification.json()["payment_confirmed"] is True
    assert verification.json()["source"] == "local_sample_data"
    assert lookup.json()["amount_cents"] == 7500
    assert lookup.json()["source"] == "local_sample_data"
    assert missing.status_code == 404


def test_simulated_payment_creation_and_validation(client: TestClient) -> None:
    customer = create_customer(client)
    created = client.post(
        "/api/v1/payments",
        json={
            "customer_id": customer["id"],
            "amount_cents": 99900,
            "currency": "USD",
            "status": "paid",
        },
    )
    missing_customer = client.post(
        "/api/v1/payments",
        json={"customer_id": 999, "amount_cents": 99900},
    )
    invalid_amount = client.post(
        "/api/v1/payments",
        json={"customer_id": customer["id"], "amount_cents": 0},
    )
    invalid_status = client.post(
        "/api/v1/payments",
        json={
            "customer_id": customer["id"],
            "amount_cents": 99900,
            "status": "reversed",
        },
    )
    payments = client.get(f"/api/v1/customers/{customer['id']}/payments")

    assert created.status_code == 201
    assert created.json()["status"] == "paid"
    assert created.json()["paid_at"] is not None
    assert created.json()["source"] == "local_sample_data"
    assert missing_customer.status_code == 404
    assert invalid_amount.status_code == 422
    assert invalid_status.status_code == 422
    assert len(payments.json()) == 1


def test_payment_verification_reports_pending_without_claiming_payment(client: TestClient) -> None:
    customer = create_customer(client)
    created = client.post(
        "/api/v1/payments",
        json={
            "customer_id": customer["id"],
            "amount_cents": 7500,
            "status": "pending",
        },
    )

    verification = client.get(
        f"/api/v1/customers/{customer['id']}/payment-verification"
    )

    assert created.status_code == 201
    assert verification.status_code == 200
    assert verification.json()["payment_status"] == "pending"
    assert verification.json()["payment_confirmed"] is False
    assert verification.json()["source"] == "local_sample_data"


def test_payment_verification_distinguishes_missing_customer_and_payment(
    client: TestClient,
) -> None:
    customer = create_customer(client)

    no_payment = client.get(
        f"/api/v1/customers/{customer['id']}/payment-verification"
    )
    unknown_customer = client.get("/api/v1/customers/999/payment-verification")

    assert no_payment.status_code == 404
    assert no_payment.json()["detail"] == "No payment found"
    assert unknown_customer.status_code == 404


def test_ticket_listing_status_route_and_validation(client: TestClient) -> None:
    customer = create_customer(client)
    created = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": customer["id"],
            "subject": "Unexpected disconnection",
            "description": "Connection drops several times each day.",
            "priority": "high",
        },
    )
    ticket_id = created.json()["id"]
    updated = client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        json={"status": "in_progress"},
    )
    tickets = client.get("/api/v1/tickets")
    invalid_priority = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": customer["id"],
            "subject": "Invalid priority test",
            "description": "This priority value should be rejected.",
            "priority": "urgentest",
        },
    )
    invalid_status = client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        json={"status": "almost_resolved"},
    )

    assert created.status_code == 201
    assert updated.status_code == 200
    assert updated.json()["status"] == "in_progress"
    assert tickets.json()[0]["id"] == ticket_id
    assert tickets.json()[0]["status"] == "in_progress"
    assert invalid_priority.status_code == 422
    assert invalid_status.status_code == 422


def test_payment_verification_is_documented_in_openapi(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()

    assert "/api/v1/customers/{customer_id}/payment-verification" in openapi["paths"]


def test_ticket_create_update_and_customer_history(client: TestClient) -> None:
    customer = create_customer(client)
    created = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": customer["id"],
            "subject": "Internet disconnected",
            "description": "Connection has been down for two days.",
            "priority": "high",
        },
    )
    ticket_id = created.json()["id"]
    updated = client.patch(
        f"/api/v1/tickets/{ticket_id}",
        json={"status": "in_progress", "resolution_notes": "Agent review requested."},
    )
    history = client.get(f"/api/v1/customers/{customer['id']}/tickets")
    invalid_patch = client.patch(f"/api/v1/tickets/{ticket_id}", json={})
    unknown_customer = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": 999,
            "subject": "Unknown customer",
            "description": "This request must not be accepted.",
        },
    )

    assert created.status_code == 201
    assert updated.status_code == 200
    assert updated.json()["status"] == "in_progress"
    assert history.json()[0]["id"] == ticket_id
    assert invalid_patch.status_code == 422
    assert unknown_customer.status_code == 404


def test_conversation_messages_persist_and_delete(client: TestClient) -> None:
    customer = create_customer(client)
    created = client.post("/api/v1/conversations", json={"customer_id": customer["id"]})
    conversation_id = created.json()["id"]
    added = client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"role": "customer", "content": "My internet is disconnected."},
    )
    retrieved = client.get(f"/api/v1/conversations/{conversation_id}")
    deleted = client.delete(f"/api/v1/conversations/{conversation_id}")
    missing = client.get(f"/api/v1/conversations/{conversation_id}")

    assert created.status_code == 201
    assert added.status_code == 201
    assert retrieved.json()["messages"][0]["content"] == "My internet is disconnected."
    assert deleted.status_code == 204
    assert missing.status_code == 404


def test_health_and_request_validation(client: TestClient) -> None:
    assert client.get("/api/v1/health").json() == {"status": "ok"}
    invalid_customer = client.post(
        "/api/v1/customers",
        json={"customer_number": "?", "name": "", "email": "not-an-email"},
    )
    assert invalid_customer.status_code == 422
