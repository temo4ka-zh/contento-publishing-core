import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert
from sqlalchemy.engine import make_url

from api.main import app
from core.auth import SCOPES, generate_token, hash_token
from core.config import settings
from core.db import make_engine
from core.schema import api_keys, organizations


@pytest.fixture(scope="session")
def engine():
    assert make_url(settings().database_url.get_secret_value()).database.startswith(
        "test_publishing_"
    )
    value = make_engine()
    yield value
    value.dispose()


@pytest.fixture
def client(engine):
    with TestClient(app, raise_server_exceptions=False) as value:
        yield value


@pytest.fixture
def tenant_factory(engine):
    def create(scopes=SCOPES, expired=False, revoked=False):
        org_id, key_id, token = uuid.uuid4(), uuid.uuid4(), generate_token()
        now = datetime.now(UTC)
        with engine.begin() as conn:
            conn.execute(insert(organizations).values(id=org_id, name="Integration test"))
            conn.execute(
                insert(api_keys).values(
                    id=key_id,
                    organization_id=org_id,
                    name="Test key",
                    token_hash=hash_token(token),
                    scopes=list(scopes),
                    expires_at=now + timedelta(days=-1 if expired else 1),
                    revoked_at=now if revoked else None,
                )
            )
        return org_id, key_id, {"Authorization": f"Bearer {token}"}

    return create
