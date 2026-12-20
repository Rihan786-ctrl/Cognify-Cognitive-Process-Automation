import json
import logging

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.logging_config import JSONFormatter, RequestContextFilter, request_id_context
from app.main import create_app
from app.models import PaymentStatus, TicketPriority
from app.services import escalation_service, ticket_service
from tests.helpers import add_payment, register_customer


def test_json_formatter_includes_safe_fields_and_omits_secrets() -> None:
    record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Business operation completed",
        args=(),
        exc_info=None,
    )
    record.__dict__["customer_id"] = 7
    record.__dict__["api_key"] = "private-key"
    token = request_id_context.set("request-123")
    try:
        RequestContextFilter().filter(record)
        payload = json.loads(JSONFormatter().format(record))
    finally:
        request_id_context.reset(token)

    assert payload["request_id"] == "request-123"
    assert payload["customer_id"] == 7
    assert "api_key" not in payload
    assert "private-key" not in json.dumps(payload)


def test_validation_error_does_not_echo_password_or_log_request_body(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "validation-secret-not-for-logs"
    caplog.set_level(logging.INFO, logger="app")

    response = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Test Customer",
            "email": "test@example.com",
            "password": [secret],
        },
    )

    assert response.status_code == 422
    assert secret not in response.text
    assert secret not in caplog.text
    assert response.headers["X-Request-ID"]


def test_unhandled_error_returns_generic_response_with_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = create_app("sqlite://")

    def fail_search(**_: object) -> None:
        raise RuntimeError("internal-database-detail")

    monkeypatch.setattr("app.api.routes.search_knowledge_base", fail_search)
    with TestClient(application, raise_server_exceptions=False) as test_client:
        response = test_client.post(
            "/api/v1/knowledge/search",
            json={"query": "internet connection"},
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "An unexpected error occurred."}
    assert response.headers["X-Request-ID"]
    assert "internal-database-detail" not in response.text


def test_database_health_reports_unavailable_database(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_execute(
        _session: Session,
        statement: object,
        *args: object,
        **kwargs: object,
    ) -> None:
        raise OperationalError(
            str(statement),
            {},
            RuntimeError("private database detail"),
            connection_invalidated=True,
        )

    monkeypatch.setattr(Session, "execute", fail_execute)

    response = client.get("/api/v1/health/database")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "A required service is temporarily unavailable."
    }
    assert "private database detail" not in response.text


def test_ticket_creation_log_contains_only_safe_metadata(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    customer = register_customer(
        client,
        name="Observability Customer",
        email="ticket-log@example.com",
    )
    caplog.set_level(logging.INFO, logger="app.services.ticket_service")

    response = client.post(
        "/api/v1/tickets",
        json={
            "subject": "private ticket subject",
            "description": "private ticket description",
            "priority": "medium",
        },
    )

    assert response.status_code == 201
    log_record = next(
        record
        for record in caplog.records
        if record.getMessage() == "Support ticket created"
    )
    assert getattr(log_record, "customer_id") == customer["id"]
    assert getattr(log_record, "action_taken") == "ticket_created"
    assert "private ticket" not in caplog.text


def test_payment_verification_log_omits_payment_amount(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    customer = register_customer(
        client,
        name="Observability Customer",
        email="payment-log@example.com",
    )
    add_payment(client, customer["id"], PaymentStatus.PAID)
    caplog.set_level(logging.INFO, logger="app.api.routes")

    response = client.get(
        f"/api/v1/customers/{customer['id']}/payment-verification"
    )

    assert response.status_code == 200
    log_record = next(
        record
        for record in caplog.records
        if record.getMessage() == "Customer payment status verified"
    )
    assert getattr(log_record, "payment_status") == "paid"
    assert getattr(log_record, "action_taken") == "payment_verified"
    assert not hasattr(log_record, "amount_cents")


def test_escalation_log_omits_customer_issue_text(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    customer = register_customer(
        client,
        name="Observability Customer",
        email="escalation-log@example.com",
    )
    caplog.set_level(logging.INFO, logger="app.services.escalation_service")

    with client.app.state.session_factory() as db:
        ticket = ticket_service.create_ticket(
            db,
            customer_id=customer["id"],
            subject="Human escalation",
            description="private escalation issue",
            priority=TicketPriority.MEDIUM,
        )
        outcome = escalation_service.create_human_escalation(
            db,
            customer_id=customer["id"],
            issue="private escalation issue",
            reason="private escalation reason",
            ticket_id=ticket.id,
        )

    assert outcome.escalation_created
    log_record = next(
        record
        for record in caplog.records
        if record.getMessage() == "Human support escalation recorded"
    )
    assert getattr(log_record, "escalation_status") == "pending"
    assert getattr(log_record, "action_taken") == "escalation_created"
    assert "private escalation" not in caplog.text
