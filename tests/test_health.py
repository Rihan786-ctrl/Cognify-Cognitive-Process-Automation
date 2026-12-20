import logging
from uuid import UUID

import pytest
from fastapi.testclient import TestClient


def test_health_endpoint_includes_request_id_and_structured_log(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="app")

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    request_id = response.headers["X-Request-ID"]
    assert UUID(request_id).version == 4
    completed = [
        record
        for record in caplog.records
        if record.name == "app" and record.getMessage() == "Request completed"
    ]
    assert getattr(completed[-1], "request_id") == request_id


def test_database_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/health/database")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "database": "connected"}
    assert response.headers["X-Request-ID"]
