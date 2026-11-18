"""Synthetic HTTP/DB acceptance; no real network measurements or platform calls."""

import importlib
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError

from core.auth import Principal, generate_token, hash_token
from core.schema import (
    api_keys,
    audit_events,
    idempotency_requests,
    resource_assignments,
    social_accounts,
    workspace_bindings,
)
from core.schema import (
    execution_observation_records as reports,
)
from tests.stage1_helpers import account, command, mutate, resource


def new_key(engine, org, *, scopes=("observations:write",), **extra):
    identifier, token = uuid4(), generate_token()
    with engine.begin() as conn:
        conn.execute(
            insert(api_keys).values(
                id=identifier,
                organization_id=org,
                name="Synthetic sender",
                token_hash=hash_token(token),
                scopes=list(scopes),
                **{"expires_at": datetime.now(UTC) + timedelta(days=1), **extra},
            )
        )
    return identifier, {"Authorization": "Bearer " + token}


@pytest.fixture
def observed_tenant(client, tenant_factory, engine):
    def create(*, mode="synthetic", credentials=False, assigned=True):
        org, _, headers = tenant_factory()
        with engine.begin() as conn:
            conn.execute(
                insert(workspace_bindings).values(
                    organization_id=org,
                    workspace_id="observation-" + uuid4().hex,
                    issuer="https://contento.example",
                    name="Synthetic workspace",
                )
            )
        key_id, writer = new_key(engine, org)
        response = mutate(
            client,
            headers,
            "/v1/execution-sources",
            {
                "name": "Synthetic test process",
                "mode": mode,
                "api_key_id": str(key_id),
            },
        )
        assert response.status_code == 201, response.text
        source = response.json()
        acc = account(client, headers)
        secret = None
        if credentials:
            r = mutate(
                client,
                headers,
                "/v1/secrets",
                {"purpose": "proxy_credentials", "value": "synthetic-only-secret"},
            )
            assert r.status_code == 201, r.text
            secret = r.json()
        proxy = resource(client, headers, **({"credential_ref_id": secret["id"]} if secret else {}))
        if assigned:
            response = command(client, headers, acc, "resource", resource_id=proxy["id"])
            assert response.status_code == 200, response.text
            acc = response.json()
        with engine.connect() as conn:
            assignment = (
                conn.execute(
                    select(resource_assignments).where(
                        resource_assignments.c.account_id == UUID(acc["id"]),
                        resource_assignments.c.released_at.is_(None),
                    )
                )
                .mappings()
                .first()
            )
        report = {
            "observation_id": str(uuid4()),
            "source_kind": "contento_container",
            "binding": {
                "organization_id": str(org),
                "account_id": acc["id"],
                "executor_id": source["id"],
                "resource_id": proxy["id"],
                "assignment_id": str(assignment["id"] if assignment else uuid4()),
                "credential_ref_id": secret["id"] if secret else None,
                "credential_version": secret["version"] if secret else None,
            },
            "observed_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(),
            "status": "success",
            "network": {
                "exit_ip": "192.0.2.41",
                "country": "DE",
                "asn": 64512,
                "source": "synthetic-fixture",
            },
            "container": {"timezone": "UTC", "locale": "en-US"},
        }
        return SimpleNamespace(
            org=org,
            headers=headers,
            writer=writer,
            key_id=key_id,
            source=source,
            account=acc,
            proxy=proxy,
            secret=secret,
            report=report,
        )

    return create


def send(client, tenant, body=None, **kwargs):
    return mutate(
        client, tenant.writer, "/v1/execution-observations", body or tenant.report, **kwargs
    )


def read(client, tenant, *, headers=None):
    return client.get(
        f"/v1/accounts/{tenant.account['id']}/execution-observation",
        params={"executor_id": tenant.source["id"]},
        headers=headers or tenant.headers,
    )


def test_synthetic_report_stays_synthetic_and_does_not_change_lifecycle(
    client, observed_tenant, engine
):
    t = observed_tenant()
    result = send(client, t)
    assert result.status_code == 201, result.text
    assert set(result.json()) == {
        "id",
        "source_id",
        "account_id",
        "observed_at",
        "received_at",
        "observed_status",
    }
    r = read(client, t).json()
    assert r["state"] == "synthetic" and not r["usable"]
    assert r["source_mode"] == "synthetic"
    assert r["observation"]["network"]["exit_ip"] == "192.0.2.41"
    with engine.connect() as conn:
        acc = (
            conn.execute(
                select(social_accounts).where(social_accounts.c.id == UUID(t.account["id"]))
            )
            .mappings()
            .one()
        )
        assert acc["lifecycle_state"] == "registering"
        assert acc["persona_confirmed_at"] is None
        events = (
            conn.execute(
                select(audit_events.c.details).where(
                    audit_events.c.entity_id == UUID(result.json()["id"])
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        assert "192.0.2.41" not in json.dumps(events)
        receipt = (
            conn.execute(
                select(idempotency_requests.c.response).where(
                    idempotency_requests.c.api_key_id == t.key_id
                )
            )
            .scalars()
            .one()
        )
        assert "network" not in receipt and "usable" not in receipt


def test_declared_live_mode_is_not_proof_but_current_live_facts_are_usable(client, observed_tenant):
    t = observed_tenant(mode="live")  # Still a synthetic test: mode is an admin declaration.
    assert send(client, t).status_code == 201
    r = read(client, t).json()
    assert r["state"] == "usable" and r["usable"]
    assert r["expires_at"] is not None


@pytest.mark.parametrize("assigned,state", [(False, "missing_resource"), (True, "missing")])
def test_missing_data_never_usable(client, observed_tenant, assigned, state):
    t = observed_tenant(assigned=assigned)
    assert read(client, t).json()["state"] == state
    if not assigned:
        assert send(client, t).json()["error"]["code"] == "E_OBSERVATION_BINDING"


def test_http_and_observation_identity_replays_do_not_refresh_measurement(
    client, observed_tenant, engine
):
    t = observed_tenant()
    key = uuid4().hex
    first = send(client, t, key=key)
    replay = send(client, t, key=key)
    duplicate = send(client, t)
    assert first.status_code == replay.status_code == 201
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert duplicate.status_code == 200
    assert first.json() == replay.json() == duplicate.json()
    equivalent = deepcopy(t.report)
    equivalent["observed_at"] = (
        datetime.fromisoformat(equivalent["observed_at"])
        .astimezone(timezone(timedelta(hours=3)))
        .isoformat()
    )
    assert send(client, t, equivalent).json() == first.json()
    with engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count()).select_from(reports).where(reports.c.organization_id == t.org)
            )
            == 1
        )


def test_conflicting_report_id_or_http_key_is_rejected(client, observed_tenant):
    t = observed_tenant()
    key = uuid4().hex
    assert send(client, t, key=key).status_code == 201
    changed = deepcopy(t.report)
    changed["network"]["asn"] += 1
    assert send(client, t, changed).json()["error"]["code"] == "E_OBSERVATION_CONFLICT"
    assert send(client, t, changed, key=key).json()["error"]["code"] == "E_IDEMPOTENCY_CONFLICT"


def test_concurrent_delivery_creates_one_report(client, observed_tenant, engine):
    t = observed_tenant()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: send(client, t), range(2)))
    assert sorted(r.status_code for r in results) == [200, 201]
    assert results[0].json() == results[1].json()
    with engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count()).select_from(reports).where(reports.c.organization_id == t.org)
            )
            == 1
        )


@pytest.mark.parametrize(
    "field",
    [
        "organization_id",
        "executor_id",
        "account_id",
        "resource_id",
        "assignment_id",
        "credential_version",
    ],
)
def test_report_cannot_claim_unbound_tenant_source_or_resource(client, observed_tenant, field):
    t = observed_tenant(credentials=True)
    body = deepcopy(t.report)
    body["binding"][field] = 99 if field == "credential_version" else str(uuid4())
    r = send(client, t, body)
    expected = (
        403
        if field in {"organization_id", "executor_id"}
        else 404
        if field == "account_id"
        else 409
    )
    assert r.status_code == expected, r.text


def test_another_workspace_cannot_read_or_revoke_source(client, observed_tenant):
    t, other = observed_tenant(), observed_tenant()
    assert send(client, t).status_code == 201
    assert read(client, t, headers=other.headers).status_code == 404
    r = mutate(
        client,
        other.headers,
        f"/v1/execution-sources/{t.source['id']}/revoke",
        {"expected_version": 1, "reason": "test"},
    )
    assert r.status_code == 404
    assert all(
        s["id"] != t.source["id"]
        for s in client.get("/v1/execution-sources", headers=other.headers).json()["items"]
    )


def test_source_key_cannot_read_mutate_cards_or_administer_sources(client, observed_tenant):
    t = observed_tenant()
    assert read(client, t, headers=t.writer).status_code == 403
    assert client.get("/v1/accounts", headers=t.writer).status_code == 403
    r = mutate(
        client,
        t.writer,
        "/v1/execution-sources",
        {"name": "x", "api_key_id": str(t.key_id), "mode": "live"},
    )
    assert r.status_code == 403
    assert mutate(client, t.headers, "/v1/execution-observations", t.report).status_code == 403
    assert client.post("/v1/execution-observations", json=t.report).status_code == 401
    assert (
        client.post("/v1/execution-observations", headers=t.writer, json=t.report).status_code
        == 400
    )


def test_sso_user_is_not_a_source_even_with_write_scope(client, observed_tenant, monkeypatch):
    t = observed_tenant()
    principal = Principal(None, t.org, frozenset({"observations:write"}), user_id=uuid4())
    monkeypatch.setattr("core.contento_auth.authenticate_session", lambda *_: principal)
    client.cookies.set("publishing_session", "synthetic-session")
    try:
        r = mutate(client, {}, "/v1/execution-observations", t.report)
    finally:
        client.cookies.clear()
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "E_OBSERVATION_SOURCE"


@pytest.mark.parametrize(
    "problem,expected",
    [
        ("scope", "E_SOURCE_KEY_SCOPE"),
        ("expired", "E_SOURCE_KEY_INACTIVE"),
        ("revoked", "E_SOURCE_KEY_INACTIVE"),
        ("unbound", "E_WORKSPACE_UNBOUND"),
    ],
)
def test_source_registration_requires_bound_workspace_and_dedicated_active_key(
    client, observed_tenant, tenant_factory, engine, problem, expected
):
    t = observed_tenant()
    org, headers = t.org, t.headers
    if problem == "unbound":
        org, _, headers = tenant_factory()
    options = {"scopes": {"identity:read", "observations:write"}} if problem == "scope" else {}
    if problem == "expired":
        options["expires_at"] = datetime.now(UTC) - timedelta(seconds=1)
    if problem == "revoked":
        options["revoked_at"] = datetime.now(UTC)
    key_id, _ = new_key(engine, org, **options)
    r = mutate(
        client,
        headers,
        "/v1/execution-sources",
        {"name": "test", "mode": "synthetic", "api_key_id": str(key_id)},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == expected


def test_source_registration_is_idempotent_and_key_cannot_be_rebound(
    client, observed_tenant, engine
):
    t = observed_tenant()
    key_id, _ = new_key(engine, t.org)
    body = {"name": "second", "mode": "synthetic", "api_key_id": str(key_id)}
    http_key = uuid4().hex
    first = mutate(client, t.headers, "/v1/execution-sources", body, key=http_key)
    repeated = mutate(client, t.headers, "/v1/execution-sources", body, key=http_key)
    assert first.status_code == repeated.status_code == 201
    assert first.json() == repeated.json()
    assert mutate(client, t.headers, "/v1/execution-sources", body).status_code == 409
    other = observed_tenant()
    body["api_key_id"] = str(other.key_id)
    assert mutate(client, t.headers, "/v1/execution-sources", body).status_code == 404


def test_source_revoke_invalidates_prior_report_and_cached_post_without_deleting_history(
    client, observed_tenant, engine
):
    t = observed_tenant(mode="live")
    key = uuid4().hex
    assert send(client, t, key=key).status_code == 201
    assert read(client, t).json()["usable"]
    path = f"/v1/execution-sources/{t.source['id']}/revoke"
    assert (
        mutate(client, t.headers, path, {"expected_version": 2, "reason": "test"}).status_code
        == 409
    )
    revoked = mutate(client, t.headers, path, {"expected_version": 1, "reason": "test"})
    assert revoked.status_code == 200 and revoked.json()["version"] == 2
    assert send(client, t, key=key).status_code == 403
    r = read(client, t).json()
    assert r["state"] == "source_revoked" and not r["usable"]
    assert r["observation"]["observation_id"] == t.report["observation_id"]
    with engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count()).select_from(reports).where(reports.c.organization_id == t.org)
            )
            == 1
        )


@pytest.mark.parametrize("change", ["revoked", "expired", "scope"])
def test_key_changes_immediately_invalidate_saved_report(client, observed_tenant, engine, change):
    t = observed_tenant(mode="live")
    key = uuid4().hex
    assert send(client, t, key=key).status_code == 201
    values = (
        {"revoked_at": datetime.now(UTC)}
        if change == "revoked"
        else {"expires_at": datetime.now(UTC) - timedelta(seconds=1)}
        if change == "expired"
        else {"scopes": ["observations:write", "identity:read"]}
    )
    with engine.begin() as conn:
        conn.execute(update(api_keys).where(api_keys.c.id == t.key_id).values(**values))
    assert read(client, t).json()["state"] == "untrusted_source"
    assert send(client, t, key=key).status_code == (403 if change == "scope" else 401)


@pytest.mark.parametrize("age,state,status", [(16, "stale", 201), (-1, None, 422)])
def test_stale_reports_are_historical_and_future_reports_rejected(
    client, observed_tenant, age, state, status
):
    t = observed_tenant(mode="live")
    t.report["observed_at"] = (datetime.now(UTC) - timedelta(minutes=age)).isoformat()
    r = send(client, t)
    assert r.status_code == status, r.text
    if state:
        assert read(client, t).json()["state"] == state
    else:
        assert r.json()["error"]["code"] == "E_OBSERVATION_TIME"


def test_exact_expiry_is_recomputed_from_observed_time(client, observed_tenant, monkeypatch):
    t = observed_tenant(mode="live")
    assert send(client, t).status_code == 201
    now = datetime.fromisoformat(t.report["observed_at"]) + timedelta(minutes=15)
    monkeypatch.setattr("core.observation_store.cmd.now", lambda: now)
    r = read(client, t).json()
    assert r["state"] == "stale" and not r["usable"]


@pytest.mark.parametrize("same_time", [False, True])
def test_late_success_does_not_replace_latest_error(client, observed_tenant, same_time):
    t = observed_tenant(mode="live")
    error = deepcopy(t.report)
    error.update(observation_id=str(uuid4()), status="error", error_code="timeout")
    error.pop("network")
    error.pop("container")
    if not same_time:
        t.report["observed_at"] = (
            datetime.fromisoformat(error["observed_at"]) - timedelta(seconds=1)
        ).isoformat()
    assert send(client, t, error).status_code == 201
    assert send(client, t).status_code == 201  # Arrives later, measured earlier (or tied).
    r = read(client, t).json()
    assert r["state"] == "report_error"
    assert r["observation"]["observation_id"] == error["observation_id"]


def test_resource_replacement_invalidates_old_report(client, observed_tenant):
    t = observed_tenant(mode="live")
    assert send(client, t).status_code == 201
    new_proxy = resource(client, t.headers)
    r = command(client, t.headers, t.account, "replace-resource", resource_id=new_proxy["id"])
    assert r.status_code == 200, r.text
    assert read(client, t).json()["state"] == "resource_changed"
    newer = deepcopy(t.report)
    newer["observation_id"] = str(uuid4())
    assert send(client, t, newer).json()["error"]["code"] == "E_OBSERVATION_BINDING"


@pytest.mark.parametrize(
    "action,expected", [("replace", "resource_changed"), ("revoke", "resource_unavailable")]
)
def test_credential_change_invalidates_report_without_copying_secret(
    client, observed_tenant, action, expected
):
    t = observed_tenant(mode="live", credentials=True)
    assert send(client, t).status_code == 201
    r = mutate(
        client,
        t.headers,
        f"/v1/secrets/{t.secret['id']}/{action}",
        {
            "expected_version": 1,
            "reason": "test",
            **({"value": "new-synthetic-secret"} if action == "replace" else {}),
        },
    )
    assert r.status_code == 200, r.text
    r = read(client, t)
    assert r.json()["state"] == expected
    assert "synthetic-secret" not in r.text


def test_executor_selection_does_not_fall_back_to_other_source(client, observed_tenant, engine):
    t = observed_tenant(mode="live")
    assert send(client, t).status_code == 201
    key_id, _ = new_key(engine, t.org)
    r = mutate(
        client,
        t.headers,
        "/v1/execution-sources",
        {"name": "other", "mode": "live", "api_key_id": str(key_id)},
    )
    t.source = r.json()
    assert read(client, t).json()["state"] == "missing"


def test_invalid_input_has_no_echo_and_unsupported_fields_are_rejected(client, observed_tenant):
    t = observed_tenant()
    body = deepcopy(t.report)
    body["credentials"] = "DO-NOT-ECHO"
    r = send(client, t, body)
    assert r.status_code == 422 and "DO-NOT-ECHO" not in r.text
    assert "input" not in r.text


def test_database_rejects_cross_workspace_source_and_wrong_assignment(
    client, observed_tenant, engine
):
    t, other = observed_tenant(), observed_tenant()
    assert send(client, t).status_code == 201
    with engine.connect() as conn:
        row = dict(
            conn.execute(select(reports).where(reports.c.id == UUID(t.report["observation_id"])))
            .mappings()
            .one()
        )
    for wrong in (
        {"source_id": UUID(other.source["id"])},
        {"assignment_id": UUID(other.report["binding"]["assignment_id"])},
    ):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(insert(reports).values(**{**row, "id": uuid4(), **wrong}))


def test_downgrade_refuses_to_destroy_observation_history(
    client, observed_tenant, engine, monkeypatch
):
    t = observed_tenant()
    assert send(client, t).status_code == 201
    migration = importlib.import_module("infra.migrations.versions.0008_execution_observations")
    with engine.connect() as conn:
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        with pytest.raises(RuntimeError, match="reviewed backup"):
            migration.downgrade()
