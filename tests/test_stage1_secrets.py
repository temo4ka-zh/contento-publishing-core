import json
import uuid

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from core.config import settings
from core.errors import AppError
from core.schema import (
    audit_events,
    encrypted_cookies,
    idempotency_requests,
    organizations,
    secret_values,
)
from core.secrets import provider, rotate
from tests.stage1_helpers import account, command, mutate, resource
from tests.test_account_import import account as import_account


def secret(client, h, value="synthetic-secret"):
    response = mutate(client, h, "/v1/secrets", {"purpose": "proxy_credentials", "value": value})
    assert response.status_code == 201, response.text
    return response.json()


def test_secret_scope_envelope_context_and_no_plaintext_in_database_results(
    client, tenant_factory, engine
):
    org, _, h = tenant_factory()
    other, _, oh = tenant_factory()
    s = secret(client, h)
    assert "synthetic-secret" not in json.dumps(s)
    assert client.get(f"/v1/secrets/{s['id']}", headers=oh).status_code == 404
    with Session(engine) as session:
        assert (
            provider.read(session, org, uuid.UUID(s["id"]), "proxy_credentials")
            == "synthetic-secret"
        )
        with pytest.raises(AppError):
            provider.read(session, other, uuid.UUID(s["id"]), "proxy_credentials")
        with pytest.raises(AppError):
            provider.read(session, org, uuid.UUID(s["id"]), "integration_token")
    with engine.connect() as c:
        for table in (secret_values, audit_events, idempotency_requests):
            rows = c.execute(select(table).where(table.c.organization_id == org)).mappings().all()
            assert "synthetic-secret" not in str(rows)
    second = secret(client, h, "second-private")
    with engine.begin() as c:
        ciphertext = c.scalar(
            select(secret_values.c.ciphertext).where(
                secret_values.c.secret_ref_id == uuid.UUID(s["id"])
            )
        )
        c.execute(
            update(secret_values)
            .where(secret_values.c.secret_ref_id == uuid.UUID(second["id"]))
            .values(ciphertext=ciphertext)
        )
    with Session(engine) as session, pytest.raises(AppError) as error:
        provider.read(session, org, uuid.UUID(second["id"]), "proxy_credentials")
    assert error.value.code == "E_SECRET_STORAGE_UNAVAILABLE"


def test_secret_replace_revoke_invalidate_use_and_do_not_duplicate(client, tenant_factory, engine):
    org, _, h = tenant_factory()
    s = secret(client, h)
    a = account(client, h)
    r = resource(client, h, credential_ref_id=s["id"])
    a = command(client, h, a, "resource", resource_id=r["id"]).json()
    path = f"/v1/secrets/{s['id']}/replace"
    body = {"expected_version": 1, "reason": "rotation", "value": "replacement-private"}
    one = mutate(client, h, path, body, key="replace-secret-one")
    two = mutate(client, h, path, body, key="replace-secret-one")
    assert one.status_code == 200 and one.json() == two.json()
    assert (
        mutate(
            client, h, path, {**body, "value": "different"}, key="replace-secret-one"
        ).status_code
        == 409
    )
    assert client.get(f"/v1/accounts/{a['id']}", headers=h).json()["last_incident_at"]
    s = one.json()
    assert (
        mutate(
            client,
            h,
            f"/v1/secrets/{s['id']}/revoke",
            {"expected_version": s["version"], "reason": "test"},
        ).status_code
        == 200
    )
    with Session(engine) as session, pytest.raises(AppError) as error:
        provider.read(session, org, uuid.UUID(s["id"]), "proxy_credentials")
    assert error.value.code == "E_SECRET_REVOKED"
    assert (
        mutate(
            client,
            h,
            "/v1/resources",
            {
                "protocol": "http",
                "host": "revoked.example",
                "port": 1,
                "credential_ref_id": s["id"],
            },
        ).status_code
        == 409
    )


def test_key_rotation_preserves_import_replay_and_is_resumable(
    client, tenant_factory, engine, monkeypatch
):
    org, _, h = tenant_factory()
    body = {"items": [import_account()]}
    key = "rotation-import-replay"
    first = mutate(client, h, "/v1/accounts/import", body, key=key)
    assert first.status_code == 201
    s = secret(client, h)
    with engine.connect() as c:
        cookie_ref = c.scalar(
            select(encrypted_cookies.c.secret_ref_id).where(
                encrypted_cookies.c.organization_id == org
            )
        )
    with monkeypatch.context() as m:
        m.setenv("SECRET_ACTIVE_KEY_ID", "next")
        m.setenv("SECRET_KEYRING_JSON", json.dumps({"next": Fernet.generate_key().decode()}))
        settings.cache_clear()
        with Session(engine) as session, session.begin():
            session.execute(
                select(organizations.c.id).where(organizations.c.id == org).with_for_update()
            )
            assert rotate(session, org) == 2
        with Session(engine) as session, session.begin():
            assert rotate(session, org) == 0
            assert (
                provider.read(session, org, uuid.UUID(s["id"]), "proxy_credentials")
                == "synthetic-secret"
            )
            assert (
                provider.read(session, org, cookie_ref, "account_cookies")[0]["value"]
                == "synthetic-private-cookie"
            )
        replay = mutate(client, h, "/v1/accounts/import", body, key=key)
        assert replay.status_code == 201 and replay.json() == first.json()
        body["items"][0]["cookies"][0]["value"] = "changed-after-rotation"
        assert mutate(client, h, "/v1/accounts/import", body, key=key).status_code == 409
    settings.cache_clear()


def test_unavailable_fingerprint_key_fails_without_storing_secret(
    client, tenant_factory, engine, monkeypatch
):
    org, _, h = tenant_factory()
    with monkeypatch.context() as m:
        m.setenv("IMPORT_FINGERPRINT_KEY", "invalid")
        settings.cache_clear()
        response = mutate(
            client, h, "/v1/secrets", {"purpose": "integration_token", "value": "never-persist"}
        )
        assert response.status_code == 503 and "never-persist" not in response.text
    settings.cache_clear()
    with engine.connect() as c:
        assert (
            c.execute(select(secret_values).where(secret_values.c.organization_id == org)).first()
            is None
        )


def test_failed_rotation_rolls_back_then_can_resume(client, tenant_factory, engine, monkeypatch):
    org, _, h = tenant_factory()
    secret(client, h, "first-private")
    secret(client, h, "second-private")
    with engine.connect() as c:
        original = dict(
            c.execute(
                select(secret_values.c.id, secret_values.c.ciphertext).where(
                    secret_values.c.organization_id == org
                )
            ).all()
        )
    with monkeypatch.context() as environment:
        environment.setenv("SECRET_ACTIVE_KEY_ID", "resumable")
        environment.setenv(
            "SECRET_KEYRING_JSON", json.dumps({"resumable": Fernet.generate_key().decode()})
        )
        settings.cache_clear()
        with monkeypatch.context() as failure:
            original_store = provider.store
            calls = []

            def interrupted(*args):
                original_store(*args)
                calls.append(1)
                if len(calls) == 2:
                    raise AppError(
                        503, "E_SECRET_STORAGE_UNAVAILABLE", "Simulated interrupted rotation"
                    )

            failure.setattr(provider, "store", interrupted)
            with pytest.raises(AppError), Session(engine) as session, session.begin():
                rotate(session, org)
        with engine.connect() as c:
            rows = (
                c.execute(select(secret_values).where(secret_values.c.organization_id == org))
                .mappings()
                .all()
            )
            assert all(
                r["key_id"] == "legacy" and r["ciphertext"] == original[r["id"]] for r in rows
            )
        with Session(engine) as session, session.begin():
            assert rotate(session, org) == 2
    settings.cache_clear()


def test_cookie_replacement_is_validated_rotates_reference_and_replays(
    client, tenant_factory, engine
):
    org, _, h = tenant_factory()
    first = mutate(client, h, "/v1/accounts/import", {"items": [import_account()]}).json()
    account_id = first["items"][0]["id"]
    a = client.get(f"/v1/accounts/{account_id}", headers=h).json()
    old_ref = a["credential_ref_id"]
    body = {
        "expected_version": a["version"],
        "reason": "Synthetic session replacement",
        "cookies": [
            {"name": "sessionid", "value": "new-synthetic-session", "domain": ".instagram.com"}
        ],
    }
    path = f"/v1/accounts/{account_id}/cookies"
    invalid = {
        **body,
        "cookies": [{"name": "sessionid", "value": "never-store", "domain": ".other.example"}],
    }
    assert mutate(client, h, path, invalid).status_code == 422
    with Session(engine) as session:
        assert (
            provider.read(session, org, uuid.UUID(old_ref), "account_cookies")[0]["value"]
            == "synthetic-private-cookie"
        )
    replaced = mutate(client, h, path, body, key="cookie-replacement-one")
    assert replaced.status_code == 200, replaced.text
    new = replaced.json()
    assert new["credential_ref_id"] != old_ref and new["status"] == "needs_attention"
    assert "new-synthetic-session" not in replaced.text
    assert mutate(client, h, path, body, key="cookie-replacement-one").json() == new
    with Session(engine) as session:
        assert (
            provider.read(session, org, uuid.UUID(new["credential_ref_id"]), "account_cookies")[0][
                "value"
            ]
            == "new-synthetic-session"
        )
        with pytest.raises(AppError) as error:
            provider.read(session, org, uuid.UUID(old_ref), "account_cookies")
        assert error.value.code == "E_SECRET_REVOKED"


def test_idempotency_key_reuse_between_resource_types_is_a_conflict(client, tenant_factory):
    _, _, h = tenant_factory()
    assert (
        mutate(client, h, "/v1/personas", {"name": "Original"}, key="cross-type-key").status_code
        == 201
    )
    response = mutate(
        client,
        h,
        "/v1/secrets",
        {"purpose": "integration_token", "value": "synthetic"},
        key="cross-type-key",
    )
    assert (
        response.status_code == 409 and response.json()["error"]["code"] == "E_IDEMPOTENCY_CONFLICT"
    )
    response = mutate(
        client, h, "/v1/accounts/import", {"items": [import_account()]}, key="cross-type-key"
    )
    assert response.status_code == 409
