from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_auth_settings
from app.core.security import verify_password
from app.main import create_app
from app.models import CustomerCredential, CustomerRole
from tests.helpers import (
    TEST_PASSWORD,
    authenticate_as,
    register_customer,
    set_customer_role,
)


def test_registration_hashes_password_and_login_returns_bearer_token(
    client: TestClient,
) -> None:
    password = TEST_PASSWORD
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Auth Test Customer",
            "email": "auth.test@example.test",
            "password": password,
        },
    )
    unauthenticated_profile = client.get("/api/v1/auth/me")
    login = client.post(
        "/api/v1/auth/token",
        data={"username": "AUTH.TEST@example.test", "password": password},
    )

    assert registration.status_code == 201
    assert registration.json()["message"] == "Registration successful."
    assert "password" not in registration.json()
    assert unauthenticated_profile.status_code == 401
    assert login.status_code == 200
    assert login.json()["token_type"] == "bearer"
    assert login.json()["expires_in"] == 1800

    with client.app.state.session_factory() as db:
        credential = db.query(CustomerCredential).one()
        assert credential.password_hash != password
        assert verify_password(password, credential.password_hash)
        assert credential.role == CustomerRole.CUSTOMER

    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    profile = client.get("/api/v1/auth/me")

    assert profile.status_code == 200
    assert profile.json() == {
        "customer_id": registration.json()["customer_id"],
        "name": "Auth Test Customer",
        "email": "auth.test@example.test",
    }


def test_registration_rejects_duplicate_email_case_insensitively(
    client: TestClient,
) -> None:
    register_customer(
        client,
        name="First Customer",
        email="duplicate@example.test",
    )
    duplicate = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Second Customer",
            "email": "DUPLICATE@example.test",
            "password": TEST_PASSWORD,
        },
    )

    assert duplicate.status_code == 409


def test_login_rejects_unknown_email_and_incorrect_password(
    client: TestClient,
) -> None:
    register_customer(
        client,
        name="Login Customer",
        email="login@example.test",
    )
    incorrect_password = client.post(
        "/api/v1/auth/token",
        data={"username": "login@example.test", "password": "not-the-password"},
    )
    unknown_email = client.post(
        "/api/v1/auth/token",
        data={"username": "missing@example.test", "password": "not-the-password"},
    )

    assert incorrect_password.status_code == 401
    assert unknown_email.status_code == 401
    assert incorrect_password.json() == unknown_email.json()


def test_profile_rejects_invalid_and_expired_tokens(client: TestClient) -> None:
    customer = register_customer(
        client,
        name="Token Customer",
        email="token@example.test",
    )
    settings = get_auth_settings()
    now = datetime.now(timezone.utc)
    expired_token = jwt.encode(
        {
            "sub": str(customer["id"]),
            "iat": now - timedelta(minutes=2),
            "exp": now - timedelta(minutes=1),
        },
        settings.secret_key,
        algorithm=settings.algorithm,
    )

    for token in ("not-a-jwt", expired_token):
        client.headers["Authorization"] = f"Bearer {token}"
        response = client.get("/api/v1/auth/me")
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_admin_routes_require_operator_granted_role(client: TestClient) -> None:
    customer = register_customer(
        client,
        name="Role Customer",
        email="role@example.test",
    )
    customer_access = client.get("/api/v1/automation-logs")
    set_customer_role(client, customer["id"], CustomerRole.AGENT)
    agent_access = client.get("/api/v1/escalations")
    agent_audit_access = client.get("/api/v1/automation-logs")
    set_customer_role(client, customer["id"], CustomerRole.ADMIN)
    admin_audit_access = client.get("/api/v1/automation-logs")

    assert customer_access.status_code == 403
    assert agent_access.status_code == 200
    assert agent_audit_access.status_code == 403
    assert admin_audit_access.status_code == 200


def test_public_customer_creation_is_retired(client: TestClient) -> None:
    response = client.post(
        "/api/v1/customers",
        json={
            "customer_number": "PUBLIC-1",
            "name": "Unregistered Customer",
            "email": "unregistered@example.test",
        },
    )

    assert response.status_code == 410


def test_registration_cannot_grant_a_staff_role(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Role Attempt",
            "email": "role.attempt@example.test",
            "password": TEST_PASSWORD,
            "role": "admin",
        },
    )
    customer = register_customer(
        client,
        name="Role Attempt",
        email="role.attempt@example.test",
    )
    role_update = client.patch(
        f"/api/v1/customers/{customer['id']}",
        json={"role": "admin"},
    )

    assert response.status_code == 422
    assert role_update.status_code == 422


def test_openapi_documents_authentication_for_protected_routes(
    client: TestClient,
) -> None:
    openapi = client.get("/openapi.json").json()
    protected_chat = openapi["paths"]["/api/v1/chat"]["post"]
    public_registration = openapi["paths"]["/api/v1/auth/register"]["post"]

    assert protected_chat["security"]
    assert not public_registration.get("security")
    assert "OAuth2PasswordBearer" in openapi["components"]["securitySchemes"]


def test_customer_cannot_read_another_customers_records(
    client: TestClient,
) -> None:
    first_customer = register_customer(
        client,
        name="First Customer",
        email="first.owner@example.test",
    )
    ticket = client.post(
        "/api/v1/tickets",
        json={
            "subject": "Private outage",
            "description": "This ticket belongs to the first customer.",
        },
    ).json()
    second_customer = register_customer(
        client,
        name="Second Customer",
        email="second.owner@example.test",
    )

    customer_profile = client.get(f"/api/v1/customers/{first_customer['id']}")
    customer_tickets = client.get(
        f"/api/v1/customers/{first_customer['id']}/tickets"
    )
    ticket_details = client.get(f"/api/v1/tickets/{ticket['id']}")
    customer_list = client.get("/api/v1/customers")

    assert customer_profile.status_code == 404
    assert customer_tickets.status_code == 404
    assert ticket_details.status_code == 404
    assert [item["id"] for item in customer_list.json()] == [second_customer["id"]]

    set_customer_role(client, second_customer["id"], CustomerRole.AGENT)
    authenticate_as(client, second_customer)
    staff_ticket = client.get(f"/api/v1/tickets/{ticket['id']}")

    assert staff_ticket.status_code == 200
    assert staff_ticket.json()["customer_id"] == first_customer["id"]


def test_customer_cannot_supply_identity_in_chat_request(
    client: TestClient,
) -> None:
    customer = register_customer(
        client,
        name="Identity Customer",
        email="identity@example.test",
    )
    spoofed_identity = client.post(
        "/api/v1/chat",
        json={
            "customer_id": customer["id"] + 1,
            "message": "Please check my internet connection.",
        },
    )

    assert spoofed_identity.status_code == 422


def test_application_requires_a_jwt_secret_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JWT_SECRET_KEY", "")

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        with TestClient(create_app("sqlite://")):
            pass
