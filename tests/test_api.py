from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.models import CustomerRole, Payment, PaymentStatus
from tests.helpers import (
    TEST_PASSWORD,
    authenticate_as,
    register_customer as register_test_customer,
    set_customer_role,
)


def create_customer(client: TestClient) -> dict[str, object]:
    return register_test_customer(
        client,
        name="Alex Morgan",
        email="alex.morgan@example.test",
    )


def test_customer_creation_lookup_and_duplicate_conflict(client: TestClient) -> None:
    customer = create_customer(client)

    by_id = client.get(f"/api/v1/customers/{customer['id']}")
    by_number = client.get(
        f"/api/v1/customers/by-number/{customer['customer_number']}"
    )
    listing = client.get("/api/v1/customers")
    duplicate = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Another Customer",
            "email": "alex.morgan@example.test",
            "password": TEST_PASSWORD,
        },
    )

    assert by_id.status_code == 200
    assert by_number.json()["id"] == customer["id"]
    assert listing.json()[0]["id"] == customer["id"]
    assert duplicate.status_code == 409


def test_customer_update_validation_and_duplicate_conflict(client: TestClient) -> None:
    customer = create_customer(client)
    second_customer = register_test_customer(
        client,
        name="Taylor Lee",
        email="taylor.lee@example.test",
    )
    authenticate_as(client, customer)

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
    admin = register_test_customer(
        client,
        name="Customer Administrator",
        email="admin.delete@example.test",
    )
    set_customer_role(client, admin["id"], CustomerRole.ADMIN)
    authenticate_as(client, admin)

    deleted = client.delete(f"/api/v1/customers/{customer['id']}")
    missing = client.get(f"/api/v1/customers/{customer['id']}")

    assert deleted.status_code == 204
    assert missing.status_code == 404


def test_customer_delete_is_blocked_when_history_exists(client: TestClient) -> None:
    customer = create_customer(client)
    client.post("/api/v1/conversations", json={})
    admin = register_test_customer(
        client,
        name="History Administrator",
        email="admin.history@example.test",
    )
    set_customer_role(client, admin["id"], CustomerRole.ADMIN)
    authenticate_as(client, admin)

    deleted = client.delete(f"/api/v1/customers/{customer['id']}")

    assert deleted.status_code == 409
    assert client.get(f"/api/v1/customers/{customer['id']}").status_code == 200


def test_backend_routes_are_documented_for_swagger(client: TestClient) -> None:
    docs = client.get("/docs")
    openapi = client.get("/openapi.json").json()

    assert docs.status_code == 200
    assert {"get", "post"} <= set(openapi["paths"]["/api/v1/customers"])
    assert "410" in openapi["paths"]["/api/v1/customers"]["post"]["responses"]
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


def test_conversation_history_is_paginated_and_customer_scoped(
    client: TestClient,
) -> None:
    first_customer = create_customer(client)
    first_conversation = client.post("/api/v1/conversations")
    assert first_conversation.status_code == 201
    first_conversation_id = first_conversation.json()["id"]
    first_message = client.post(
        f"/api/v1/conversations/{first_conversation_id}/messages",
        json={"content": "My connection is down."},
    )
    assert first_message.status_code == 201

    second_customer = register_test_customer(
        client,
        name="Taylor Lee",
        email="taylor.conversations@example.test",
    )
    second_conversation = client.post("/api/v1/conversations")
    assert second_conversation.status_code == 201
    second_conversation_id = second_conversation.json()["id"]

    authenticate_as(client, first_customer)
    first_history = client.get("/api/v1/conversations", params={"limit": 1})
    assert first_history.status_code == 200
    assert [item["id"] for item in first_history.json()] == [
        first_conversation_id
    ]
    assert first_history.json()[0]["messages"][0]["content"] == (
        "My connection is down."
    )

    authenticate_as(client, second_customer)
    second_history = client.get("/api/v1/conversations")
    assert [item["id"] for item in second_history.json()] == [
        second_conversation_id
    ]


def test_current_customer_ticket_route_does_not_expose_staff_ticket_list(
    client: TestClient,
) -> None:
    ticket_owner = create_customer(client)
    ticket_response = client.post(
        "/api/v1/tickets",
        json={
            "subject": "Connection support",
            "description": "My connection is unavailable.",
            "priority": "medium",
        },
    )
    assert ticket_response.status_code == 201

    staff_user = register_test_customer(
        client,
        name="Support Agent",
        email="agent.ticket-list@example.test",
    )
    set_customer_role(client, staff_user["id"], CustomerRole.AGENT)
    authenticate_as(client, staff_user)

    staff_ticket_list = client.get("/api/v1/tickets")
    current_customer_tickets = client.get("/api/v1/customers/me/tickets")

    assert staff_ticket_list.status_code == 200
    assert ticket_owner["id"] in {
        ticket["customer_id"] for ticket in staff_ticket_list.json()
    }
    assert current_customer_tickets.status_code == 200
    assert current_customer_tickets.json() == []


def test_simulated_payment_creation_and_validation(client: TestClient) -> None:
    customer = create_customer(client)
    set_customer_role(client, customer["id"], CustomerRole.ADMIN)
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
    set_customer_role(client, customer["id"], CustomerRole.ADMIN)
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
            "subject": "Unexpected disconnection",
            "description": "Connection drops several times each day.",
            "priority": "high",
        },
    )
    ticket_id = created.json()["id"]
    invalid_priority = client.post(
        "/api/v1/tickets",
        json={
            "subject": "Invalid priority test",
            "description": "This priority value should be rejected.",
            "priority": "urgentest",
        },
    )
    unknown_customer = client.post(
        "/api/v1/tickets",
        json={
            "customer_id": 999,
            "subject": "Unknown customer",
            "description": "This request must not be accepted.",
        },
    )
    set_customer_role(client, customer["id"], CustomerRole.AGENT)
    updated = client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        json={"status": "in_progress"},
    )
    tickets = client.get("/api/v1/tickets")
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
    assert unknown_customer.status_code == 422
    assert invalid_status.status_code == 422


def test_payment_verification_is_documented_in_openapi(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()

    assert "/api/v1/customers/{customer_id}/payment-verification" in openapi["paths"]


def test_ticket_create_update_and_customer_history(client: TestClient) -> None:
    customer = create_customer(client)
    created = client.post(
        "/api/v1/tickets",
        json={
            "subject": "Internet disconnected",
            "description": "Connection has been down for two days.",
            "priority": "high",
        },
    )
    ticket_id = created.json()["id"]
    set_customer_role(client, customer["id"], CustomerRole.AGENT)
    updated = client.patch(
        f"/api/v1/tickets/{ticket_id}",
        json={"status": "in_progress", "resolution_notes": "Agent review requested."},
    )
    history = client.get(f"/api/v1/customers/{customer['id']}/tickets")
    invalid_patch = client.patch(f"/api/v1/tickets/{ticket_id}", json={})

    assert created.status_code == 201
    assert updated.status_code == 200
    assert updated.json()["status"] == "in_progress"
    assert history.json()[0]["id"] == ticket_id
    assert invalid_patch.status_code == 422


def test_conversation_messages_persist_and_delete(client: TestClient) -> None:
    create_customer(client)
    created = client.post("/api/v1/conversations", json={})
    conversation_id = created.json()["id"]
    added = client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "My internet is disconnected."},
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
        "/api/v1/auth/register",
        json={"name": "", "email": "not-an-email", "password": "short"},
    )
    assert invalid_customer.status_code == 422
