from collections.abc import Iterator
import os
import secrets

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("JWT_SECRET_KEY", secrets.token_urlsafe(48))

from app.main import create_app
from app.models import Base


@pytest.fixture
def client() -> Iterator[TestClient]:
    application = create_app("sqlite://")
    Base.metadata.create_all(bind=application.state.engine)
    with TestClient(application) as test_client:
        yield test_client
