import secrets
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import CustomerCredential, CustomerRole, PaymentStatus
from app.services import payment_service


TEST_PASSWORD = secrets.token_urlsafe(24)


def register_customer(
    client: TestClient,
    *,
    name: str,
    email: str,
    password: str = TEST_PASSWORD,
) -> dict[str, Any]:
    registration = client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": password},
    )
    assert registration.status_code == 201, registration.text
    customer_id = registration.json()["customer_id"]
    token_response = client.post(
        "/api/v1/auth/token",
        data={"username": email, "password": password},
    )
    assert token_response.status_code == 200, token_response.text
    access_token = token_response.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {access_token}"

    profile = client.get(f"/api/v1/customers/{customer_id}")
    assert profile.status_code == 200, profile.text
    return {
        **profile.json(),
        "access_token": access_token,
    }


def authenticate_as(client: TestClient, customer: dict[str, Any]) -> None:
    client.headers["Authorization"] = f"Bearer {customer['access_token']}"


def set_customer_role(
    client: TestClient,
    customer_id: int,
    role: CustomerRole,
) -> None:
    session_factory = client.app.state.session_factory
    with session_factory() as db:
        credential = db.scalar(
            select(CustomerCredential).where(
                CustomerCredential.customer_id == customer_id
            )
        )
        assert credential is not None
        credential.role = role
        db.commit()


def add_payment(
    client: TestClient,
    customer_id: int,
    status: PaymentStatus,
) -> None:
    session_factory = client.app.state.session_factory
    with session_factory() as db:
        payment_service.create_payment(
            db,
            customer_id=customer_id,
            amount_cents=8500,
            currency="USD",
            status=status,
        )
