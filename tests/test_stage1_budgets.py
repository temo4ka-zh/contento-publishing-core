from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from core import commands as cmd
from tests.stage1_helpers import account, command, mutate


def setup_budget(client, h, limit=1):
    a = account(client, h)
    response = mutate(
        client,
        h,
        "/v1/budgets/policies",
        {
            "account_id": a["id"],
            "operation": "test",
            "channel": "local",
            "limit": limit,
            "expected_version": 0,
        },
    )
    assert response.status_code == 200, response.text
    return a, response.json()


def reserve(client, h, p, key):
    return mutate(
        client,
        h,
        "/v1/budgets/reservations",
        {"policy_id": p["id"], "operation_key": key, "units": 1},
    )


def settle(client, h, r, outcome):
    return mutate(
        client,
        h,
        f"/v1/budgets/reservations/{r['id']}/settle",
        {"expected_version": r["version"], "reason": "test", "result": outcome},
    )


def usage(client, h, p):
    return client.get(f"/v1/budgets/{p['id']}/usage", headers=h).json()


def test_last_unit_is_atomic_under_simultaneous_requests(client, tenant_factory):
    _, _, h = tenant_factory()
    _, p = setup_budget(client, h)
    barrier = Barrier(2)

    def send(i):
        barrier.wait(timeout=10)
        return reserve(client, h, p, f"concurrent-operation-{i}")

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(send, range(2)))
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert usage(client, h, p)["held"] == 1 and usage(client, h, p)["available"] == 0


def test_unknown_holds_budget_beyond_window_and_commits_once(client, tenant_factory, monkeypatch):
    _, _, h = tenant_factory()
    a, p = setup_budget(client, h)
    start = datetime.now(UTC)
    monkeypatch.setattr(cmd, "now", lambda: start)
    r = reserve(client, h, p, "operation-unknown").json()
    r = settle(client, h, r, "unknown").json()
    monkeypatch.setattr(cmd, "now", lambda: start + timedelta(days=3))
    assert usage(client, h, p)["available"] == 0
    assert command(client, h, a, "archive").status_code == 409
    r = settle(client, h, r, "committed").json()
    committed_at = cmd.now()
    assert settle(client, h, r, "released").status_code == 409
    monkeypatch.setattr(
        cmd, "now", lambda: committed_at + timedelta(hours=24) - timedelta(microseconds=1)
    )
    assert usage(client, h, p)["available"] == 0
    monkeypatch.setattr(cmd, "now", lambda: committed_at + timedelta(hours=24))
    assert usage(client, h, p)["available"] == 1
    again = reserve(client, h, p, "operation-unknown")
    assert again.status_code == 201 and again.json()["id"] == r["id"]
    assert usage(client, h, p)["held"] == 0


def test_release_frees_budget_and_business_key_prevents_double_reservation(client, tenant_factory):
    _, _, h = tenant_factory()
    _, p = setup_budget(client, h, 2)
    first = reserve(client, h, p, "stable-operation").json()
    second = reserve(client, h, p, "stable-operation").json()
    assert first["id"] == second["id"] and usage(client, h, p)["held"] == 1
    assert (
        mutate(
            client,
            h,
            "/v1/budgets/reservations",
            {"policy_id": p["id"], "operation_key": "stable-operation", "units": 2},
        ).status_code
        == 409
    )
    assert settle(client, h, first, "released").status_code == 200
    assert usage(client, h, p)["available"] == 2


def test_policy_cannot_be_lowered_under_current_usage_and_tenant_scoping(client, tenant_factory):
    _, _, h = tenant_factory()
    _, _, other = tenant_factory()
    a, p = setup_budget(client, h, 2)
    reserve(client, h, p, "operation-one")
    reserve(client, h, p, "operation-two")
    response = mutate(
        client,
        h,
        "/v1/budgets/policies",
        {
            "account_id": a["id"],
            "operation": "test",
            "channel": "local",
            "limit": 1,
            "expected_version": 1,
        },
    )
    assert response.json()["error"]["code"] == "E_BUDGET_IN_USE"
    assert client.get(f"/v1/budgets/{p['id']}/usage", headers=other).status_code == 404
    assert reserve(client, other, p, "cross-tenant-operation").status_code == 404


def test_business_key_survives_api_key_rotation(client, tenant_factory, engine):
    from sqlalchemy import insert

    from core.auth import generate_token, hash_token
    from core.schema import api_keys

    org, _, h = tenant_factory()
    _, p = setup_budget(client, h)
    first = reserve(client, h, p, "same-business-key").json()
    token = generate_token()
    with engine.begin() as c:
        c.execute(
            insert(api_keys).values(
                organization_id=org,
                name="Next operator",
                token_hash=hash_token(token),
                scopes=["budgets:use"],
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    second = reserve(client, {"Authorization": f"Bearer {token}"}, p, "same-business-key")
    assert second.status_code == 201 and second.json()["id"] == first["id"]
    assert usage(client, h, p)["held"] == 1
