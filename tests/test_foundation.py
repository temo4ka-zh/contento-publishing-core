import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.auth import Principal
from core.errors import AppError
from core.idempotency import mutate_once
from core.schema import (
    assets,
    audit_events,
    idempotency_requests,
    personas,
    publications,
    social_accounts,
)


def test_live_and_ready(client):
    assert client.get("/health/live").status_code == 200
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert all(response.json()["checks"].values())


@pytest.mark.parametrize("auth", [None, "Bearer wrong", "Basic invalid"])
def test_authentication_required(client, auth):
    response = client.get("/v1/whoami", headers={"Authorization": auth} if auth else {})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


@pytest.mark.parametrize("state", ["expired", "revoked"])
def test_invalid_key_lifecycle(client, tenant_factory, state):
    _, _, headers = tenant_factory(**{state: True})
    assert client.get("/v1/whoami", headers=headers).status_code == 401


def test_scopes(client, tenant_factory):
    org, _, headers = tenant_factory(scopes={"identity:read"})
    assert client.get("/v1/whoami", headers=headers).json()["organization_id"] == str(org)
    assert client.get("/v1/personas", headers=headers).status_code == 403
    assert client.post("/v1/personas", headers=headers, json={"name": "Blocked"}).status_code == 403


def test_idempotency_replay_conflict_and_audit(client, tenant_factory, engine):
    org, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "create-persona-01"
    first = client.post("/v1/personas", headers=headers, json={"name": "Virtual author"})
    second = client.post("/v1/personas", headers=headers, json={"name": "Virtual author"})
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert second.headers["idempotency-replayed"] == "true"
    assert (
        client.post("/v1/personas", headers=headers, json={"name": "Different"}).status_code == 409
    )
    with engine.connect() as conn:
        for table in [personas, audit_events, idempotency_requests]:
            assert (
                conn.scalar(
                    select(func.count()).select_from(table).where(table.c.organization_id == org)
                )
                == 1
            )


def test_concurrent_identical_requests_create_once(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "concurrent-01"
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda _: client.post("/v1/personas", headers=headers, json={"name": "Concurrent"}),
                range(6),
            )
        )
    assert all(r.status_code == 201 for r in results)
    assert len({r.json()["id"] for r in results}) == 1
    assert sum(r.headers["idempotency-replayed"] == "false" for r in results) == 1


def test_tenant_isolation_and_key_namespace(client, tenant_factory):
    _, _, a = tenant_factory()
    _, _, b = tenant_factory()
    for headers, name in [(a, "A"), (b, "B")]:
        headers["Idempotency-Key"] = "same-key-different-org"
        assert client.post("/v1/personas", headers=headers, json={"name": name}).status_code == 201
    assert [x["name"] for x in client.get("/v1/personas", headers=a).json()["items"]] == ["A"]
    assert [x["name"] for x in client.get("/v1/personas", headers=b).json()["items"]] == ["B"]


def test_validation_and_body_limit(client, tenant_factory):
    _, _, headers = tenant_factory()
    assert client.post("/v1/personas", headers=headers, json={"name": "Author"}).status_code == 400
    headers["Idempotency-Key"] = "validation-01"
    for body in [{"name": " "}, {"name": "X", "organization_id": str(uuid.uuid4())}]:
        assert client.post("/v1/personas", headers=headers, json=body).status_code == 422
    assert client.post("/v1/personas", headers=headers, content=b"x" * 1_048_577).status_code == 413


def test_failed_operation_rolls_back_everything(tenant_factory, engine):
    org, key_id, _ = tenant_factory()
    principal = Principal(key_id, org, frozenset({"personas:write"}))
    with Session(engine) as session:

        def fails():
            session.execute(insert(personas).values(organization_id=org, name="Must rollback"))
            raise AppError(409, "E_TEST", "Intentional test failure")

        with pytest.raises(AppError):
            mutate_once(
                session,
                principal,
                "rollback-01",
                "POST",
                "/test",
                {},
                str(uuid.uuid4()),
                "test",
                fails,
            )
        session.rollback()
    with engine.connect() as conn:
        for table in [personas, audit_events, idempotency_requests]:
            assert (
                conn.scalar(
                    select(func.count()).select_from(table).where(table.c.organization_id == org)
                )
                == 0
            )


def test_cross_tenant_foreign_key_rejected(tenant_factory, engine):
    org_a, _, _ = tenant_factory()
    org_b, _, _ = tenant_factory()
    persona_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(insert(personas).values(id=persona_id, organization_id=org_a, name="A"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            insert(social_accounts).values(
                organization_id=org_b,
                persona_id=persona_id,
                platform="instagram",
                external_id="test-only",
                display_name="B",
            )
        )


def test_published_requires_verification(tenant_factory, engine):
    org, _, _ = tenant_factory()
    account_id, asset_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            insert(social_accounts).values(
                id=account_id,
                organization_id=org,
                platform="instagram",
                external_id="test-only",
                display_name="Test",
            )
        )
        conn.execute(
            insert(assets).values(
                id=asset_id,
                organization_id=org,
                object_key="test/video.mp4",
                sha256="a" * 64,
                mime_type="video/mp4",
                byte_size=10,
            )
        )
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            insert(publications).values(
                organization_id=org, account_id=account_id, asset_id=asset_id, status="published"
            )
        )
    with engine.begin() as conn:
        conn.execute(
            insert(publications).values(
                organization_id=org, account_id=account_id, asset_id=asset_id, status="unknown"
            )
        )
