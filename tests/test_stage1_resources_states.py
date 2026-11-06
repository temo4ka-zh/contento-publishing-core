import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from sqlalchemy import func, select

from core import commands as cmd
from core.schema import resource_assignments, resources
from tests.stage1_helpers import account, active_account, command, mutate, resource


def test_competing_assignments_one_owner_and_no_partial_history(client, tenant_factory, engine):
    org, _, h = tenant_factory()
    a = account(client, h)
    b = account(client, h)
    r = resource(client, h)
    barrier = Barrier(2)

    def send(acc):
        barrier.wait(timeout=10)
        return command(client, h, acc, "resource", resource_id=r["id"])

    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(send, [a, b]))
    assert sorted(x.status_code for x in replies) == [200, 409]
    with engine.connect() as c:
        assert (
            c.scalar(
                select(func.count())
                .select_from(resource_assignments)
                .where(resource_assignments.c.organization_id == org)
            )
            == 1
        )
        assert str(
            c.scalar(
                select(resources.c.owner_account_id).where(resources.c.id == uuid.UUID(r["id"]))
            )
        ) in [a["id"], b["id"]]


def test_replacement_records_incident_and_old_resource_cannot_be_reused(client, tenant_factory):
    _, _, h = tenant_factory()
    a, _, r = active_account(client, h)
    new = resource(client, h)
    assert command(client, h, a, "resource", resource_id=new["id"]).status_code == 409
    response = command(client, h, a, "replace-resource", resource_id=new["id"])
    assert response.status_code == 200, response.text
    a = response.json()
    assert a["lifecycle_state"] == "quarantine" and a["status"] == "needs_attention"
    b = account(client, h)
    assert (
        command(client, h, b, "resource", resource_id=r["id"]).json()["error"]["code"]
        == "E_RESOURCE_OWNED"
    )
    events = client.get(f"/v1/accounts/{a['id']}/history", headers=h).json()["items"]
    assert any(x["kind"] == "resource.replaced" for x in events)
    assert command(client, h, a, "archive").status_code == 200
    assert command(client, h, b, "resource", resource_id=new["id"]).status_code == 409


def test_resource_canonicalization_and_cross_tenant_denial(client, tenant_factory):
    _, _, h = tenant_factory()
    _, _, other = tenant_factory()
    host = f"p-{uuid.uuid4().hex}.example"
    r = resource(client, h, host=host.upper() + ".")
    assert r["host"] == host
    assert (
        mutate(
            client, h, "/v1/resources", {"protocol": "http", "host": host, "port": 8080}
        ).status_code
        == 409
    )
    acc = account(client, other)
    assert command(client, other, acc, "resource", resource_id=r["id"]).status_code == 404
    for invalid in ("user:secret@host.example", "https://host.example/path", "bad host.example"):
        assert (
            mutate(
                client, h, "/v1/resources", {"protocol": "http", "host": invalid, "port": 8080}
            ).status_code
            == 422
        )


def test_anchor_clock_uses_later_incident_and_blocks_early_promotion(
    client, tenant_factory, monkeypatch
):
    _, _, h = tenant_factory()
    a, _, r = active_account(client, h)
    start = datetime.fromisoformat(a["persona_confirmed_at"])
    monkeypatch.setattr(cmd, "now", lambda: start + timedelta(days=21) - timedelta(microseconds=1))
    assert (
        command(client, h, a, "transitions", target="active_anchor").json()["error"]["code"]
        == "E_ANCHOR_AGE"
    )
    monkeypatch.setattr(cmd, "now", lambda: start + timedelta(days=21))
    a = command(client, h, a, "transitions", target="active_anchor").json()
    assert a["lifecycle_state"] == "active_anchor"
    a = command(client, h, a, "transitions", target="quarantine").json()
    incident = datetime.fromisoformat(a["last_incident_at"])
    for state in ("reanimate", "warmup", "active"):
        response = command(client, h, a, "transitions", target=state)
        assert response.status_code == 200, response.text
        a = response.json()
    monkeypatch.setattr(cmd, "now", lambda: incident + timedelta(days=20))
    assert command(client, h, a, "transitions", target="active_anchor").status_code == 409
    monkeypatch.setattr(cmd, "now", lambda: incident + timedelta(days=21))
    assert command(client, h, a, "transitions", target="active_anchor").status_code == 200


def test_network_bootstrap_anchor_minimum_and_incident_degradation(
    client, tenant_factory, monkeypatch
):
    _, _, h = tenant_factory()
    assert client.get("/v1/network", headers=h).json()["status"] == "draft"
    assert (
        mutate(
            client, h, "/v1/network/activate", {"expected_version": 0, "reason": "test"}
        ).status_code
        == 409
    )
    accounts = [active_account(client, h)[0] for _ in range(4)]
    future = datetime.now(UTC) + timedelta(days=22)
    monkeypatch.setattr(cmd, "now", lambda: future)
    accounts = [
        command(client, h, a, "transitions", target="active_anchor").json() for a in accounts
    ]
    response = mutate(
        client, h, "/v1/network/activate", {"expected_version": 0, "reason": "Local network"}
    )
    assert response.status_code == 200, response.text
    a = accounts[0]
    for state in ("active", "retire"):
        assert (
            command(client, h, a, "transitions", target=state).json()["error"]["code"]
            == "E_ANCHOR_MINIMUM"
        )
    assert command(client, h, a, "archive").status_code == 409
    assert command(client, h, a, "transitions", target="quarantine").status_code == 200
    state = client.get("/v1/network", headers=h).json()
    assert state["status"] == "degraded" and state["active_anchors"] == 3
    assert (
        mutate(
            client,
            h,
            "/v1/network/activate",
            {"expected_version": state["version"], "reason": "test"},
        ).status_code
        == 409
    )


def test_lifecycle_is_not_a_mutable_field_and_requires_prerequisites(client, tenant_factory):
    _, _, h = tenant_factory()
    a = account(client, h)
    assert (
        mutate(
            client,
            h,
            f"/v1/accounts/{a['id']}",
            {"expected_version": 1, "lifecycle_state": "active"},
            method="PATCH",
        ).status_code
        == 422
    )
    assert (
        command(client, h, a, "transitions", target="warmup").json()["error"]["code"]
        == "E_PERSONA_UNCONFIRMED"
    )
    assert (
        command(client, h, a, "transitions", target="active").json()["error"]["code"]
        == "E_TRANSITION"
    )
    assert command(client, h, a, "transitions", target="replacement").status_code == 422


def test_anchor_promotion_needs_administrative_scope_in_same_tenant(
    client, tenant_factory, engine, monkeypatch
):
    from datetime import timedelta

    from sqlalchemy import insert

    from core.auth import generate_token, hash_token
    from core.schema import api_keys

    org, _, h = tenant_factory()
    a, _, _ = active_account(client, h)
    monkeypatch.setattr(
        cmd, "now", lambda: datetime.fromisoformat(a["persona_confirmed_at"]) + timedelta(days=22)
    )
    token = generate_token()
    with engine.begin() as c:
        c.execute(
            insert(api_keys).values(
                organization_id=org,
                name="Transition only",
                token_hash=hash_token(token),
                scopes=["accounts:transition"],
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    assert (
        command(
            client, {"Authorization": f"Bearer {token}"}, a, "transitions", target="active_anchor"
        ).status_code
        == 403
    )
    assert command(client, h, a, "transitions", target="active_anchor").status_code == 200
