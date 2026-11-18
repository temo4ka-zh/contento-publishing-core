import uuid

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from core.config import settings
from core.schema import audit_events, encrypted_cookies, idempotency_requests, secret_references


def account(external_id="existing-01", login="existing.author"):
    return {
        "platform": "instagram",
        "external_id": external_id,
        "login": login,
        "cookies": [
            {
                "name": "sessionid",
                "value": "synthetic-private-cookie",
                "domain": ".instagram.com",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
    }


def test_import_and_read_metadata_without_cookie_disclosure(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "import-" + uuid.uuid4().hex
    response = client.post("/v1/accounts/import", headers=headers, json={"items": [account()]})
    assert response.status_code == 201
    assert "synthetic-private-cookie" not in response.text
    identifier = response.json()["items"][0]["id"]
    detail = client.get(f"/v1/accounts/{identifier}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["login"] == "existing.author"
    assert detail.json()["status"] == "disconnected"
    assert detail.json()["has_cookies"] is True
    assert "synthetic-private-cookie" not in detail.text


def test_replay_conflict_and_no_duplicate_accounts(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "import-replay-01"
    body = {"items": [account()]}
    first = client.post("/v1/accounts/import", headers=headers, json=body)
    second = client.post("/v1/accounts/import", headers=headers, json=body)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert second.headers["idempotency-replayed"] == "true"
    body["items"][0]["cookies"][0]["value"] = "changed-secret"
    assert client.post("/v1/accounts/import", headers=headers, json=body).status_code == 409
    assert len(client.get("/v1/accounts", headers=headers).json()["items"]) == 1


def test_duplicate_batch_is_atomic_and_preserves_existing(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "create-initial-01"
    assert (
        client.post("/v1/accounts/import", headers=headers, json={"items": [account()]}).status_code
        == 201
    )
    headers["Idempotency-Key"] = "duplicate-batch-01"
    response = client.post(
        "/v1/accounts/import",
        headers=headers,
        json={"items": [account("other", "other"), account()]},
    )
    assert response.status_code == 409
    assert len(client.get("/v1/accounts", headers=headers).json()["items"]) == 1
    headers["Idempotency-Key"] = "normalized-login-01"
    assert (
        client.post(
            "/v1/accounts/import",
            headers=headers,
            json={"items": [account("different-id", "EXISTING.AUTHOR")]},
        ).status_code
        == 409
    )


def test_access_and_tenant_isolation(client, tenant_factory):
    _, _, owner = tenant_factory()
    _, _, other = tenant_factory()
    _, _, restricted = tenant_factory(scopes={"identity:read"})
    body = {"items": [account()]}
    assert client.post("/v1/accounts/import", json=body).status_code == 401
    assert client.post("/v1/accounts/import", headers=restricted, json=body).status_code == 403
    owner["Idempotency-Key"] = "private-account-01"
    response = client.post("/v1/accounts/import", headers=owner, json=body)
    identifier = response.json()["items"][0]["id"]
    assert client.get(f"/v1/accounts/{identifier}", headers=other).status_code == 404
    assert client.get("/v1/accounts", headers=other).json()["items"] == []
    other["Idempotency-Key"] = "other-org-same-login"
    assert client.post("/v1/accounts/import", headers=other, json=body).status_code == 201


def test_cookie_ciphertext_and_no_secrets_in_persisted_responses_or_audit(
    client, tenant_factory, engine
):
    import json

    org, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "encrypted-account-01"
    response = client.post("/v1/accounts/import", headers=headers, json={"items": [account()]})
    assert response.status_code == 201
    with engine.connect() as connection:
        row = (
            connection.execute(
                select(encrypted_cookies).where(encrypted_cookies.c.organization_id == org)
            )
            .mappings()
            .one()
        )
        ciphertext = bytes(row["ciphertext"])
        assert b"synthetic-private-cookie" not in ciphertext
        envelope = json.loads(
            Fernet(settings().cookie_encryption_key.get_secret_value().encode()).decrypt(ciphertext)
        )
        assert envelope["cookies"][0]["value"] == "synthetic-private-cookie"
        assert envelope["organization_id"] == str(org)
        assert envelope["reference_id"] == str(row["secret_ref_id"])
        for table in (audit_events, idempotency_requests):
            rows = (
                connection.execute(select(table).where(table.c.organization_id == org))
                .mappings()
                .all()
            )
            assert "synthetic-private-cookie" not in str(rows)


@pytest.mark.parametrize("mutation", ["password", "domain", "persona", "empty"])
def test_invalid_import_leaves_no_accounts(client, tenant_factory, mutation):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "invalid-import-01"
    item = account()
    expected = 422
    if mutation == "password":
        item["password"] = "synthetic-password"
    elif mutation == "domain":
        item["cookies"][0]["domain"] = ".unrelated.example"
    elif mutation == "persona":
        item["persona_id"] = str(uuid.uuid4())
        expected = 404
    else:
        item["cookies"] = []
    response = client.post("/v1/accounts/import", headers=headers, json={"items": [item]})
    assert response.status_code == expected
    assert "synthetic-private-cookie" not in response.text
    assert client.get("/v1/accounts", headers=headers).json()["items"] == []


def test_login_length_is_checked_after_normalization(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "long-unicode-login"
    response = client.post(
        "/v1/accounts/import", headers=headers, json={"items": [account(login="ß" * 150)]}
    )
    assert response.status_code == 422


@pytest.mark.parametrize("value", ["", "invalid-key"])
def test_missing_or_invalid_storage_key_fails_without_partial_import(
    client, tenant_factory, monkeypatch, value
):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "unavailable-storage"
    with monkeypatch.context() as context:
        context.setenv("COOKIE_ENCRYPTION_KEY", value)
        settings.cache_clear()
        try:
            response = client.post(
                "/v1/accounts/import", headers=headers, json={"items": [account()]}
            )
            assert response.status_code == 503
            assert client.get("/v1/accounts", headers=headers).json()["items"] == []
        finally:
            settings.cache_clear()


def test_concurrent_overlapping_batches_do_not_partially_import(client, tenant_factory):
    from concurrent.futures import ThreadPoolExecutor

    _, _, headers = tenant_factory()
    first, second = account("one", "one"), account("two", "two")

    def send(index):
        return client.post(
            "/v1/accounts/import",
            headers={**headers, "Idempotency-Key": f"parallel-import-{index}"},
            json={"items": [first, second] if index == 0 else [second, first]},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, range(2)))
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert len(client.get("/v1/accounts", headers=headers).json()["items"]) == 2


def test_foreign_persona_in_batch_leaves_no_import_artifacts(client, tenant_factory, engine):
    _, _, owner = tenant_factory()
    other_org, _, other = tenant_factory()
    owner["Idempotency-Key"] = "foreign-persona-create"
    persona = client.post("/v1/personas", headers=owner, json={"name": "Private"})
    assert persona.status_code == 201
    other["Idempotency-Key"] = "foreign-persona-import"
    foreign = {**account("foreign", "foreign"), "persona_id": persona.json()["id"]}
    response = client.post(
        "/v1/accounts/import", headers=other, json={"items": [account(), foreign]}
    )
    assert response.status_code == 404
    assert "synthetic-private-cookie" not in response.text
    assert client.get("/v1/accounts", headers=other).json()["items"] == []
    with engine.connect() as connection:
        for table in (encrypted_cookies, secret_references, audit_events, idempotency_requests):
            assert (
                connection.execute(
                    select(table).where(table.c.organization_id == other_org)
                ).first()
                is None
            )


@pytest.mark.parametrize("field", ["workspace_id", "organization_id"])
@pytest.mark.parametrize("location", ["batch", "item"])
def test_import_rejects_client_selected_tenant(client, tenant_factory, field, location):
    _, _, headers = tenant_factory()
    foreign_org, _, _ = tenant_factory()
    headers["Idempotency-Key"] = "untrusted-import-tenant"
    body = {"items": [account()]}
    target = body if location == "batch" else body["items"][0]
    target[field] = str(foreign_org)
    assert client.post("/v1/accounts/import", headers=headers, json=body).status_code == 422
    assert client.get("/v1/accounts", headers=headers).json()["items"] == []


def test_import_replay_is_isolated_even_with_same_key_and_payload(client, tenant_factory):
    _, _, first = tenant_factory()
    _, _, second = tenant_factory()
    body = {"items": [account()]}
    first["Idempotency-Key"] = second["Idempotency-Key"] = "same-import-key-tenant"
    a = client.post("/v1/accounts/import", headers=first, json=body)
    b = client.post("/v1/accounts/import", headers=second, json=body)
    assert a.status_code == b.status_code == 201
    assert a.json()["items"][0]["id"] != b.json()["items"][0]["id"]
    for headers, expected in ((first, a), (second, b)):
        replay = client.post("/v1/accounts/import", headers=headers, json=body)
        assert replay.headers["idempotency-replayed"] == "true"
        assert replay.json() == expected.json()
