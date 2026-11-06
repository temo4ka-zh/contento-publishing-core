import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

from sqlalchemy import func, select

from core.schema import (
    account_events,
    audit_events,
    idempotency_requests,
    personas,
    social_accounts,
)
from tests.stage1_helpers import account, command, mutate, persona


def test_confirm_freezes_every_field_but_notes_and_revision_keeps_history(client, tenant_factory):
    _, _, h = tenant_factory()
    p = persona(client, h, description="Initial", country="RU")
    a = account(client, h, persona_id=p["id"])
    a = command(client, h, a, "confirm-persona", persona_expected_version=1).json()
    assert a["persona_confirmed_at"] and a["status"] == "disconnected"
    for key, value in {
        "name": "Changed",
        "description": "Changed",
        "is_virtual": False,
        "country": "US",
    }.items():
        response = mutate(
            client,
            h,
            f"/v1/personas/{p['id']}",
            {"expected_version": 2, key: value},
            method="PATCH",
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "E_PERSONA_LOCKED"
    assert (
        mutate(
            client, h, f"/v1/personas/{p['id']}/attributes", {"country": "US"}, method="PATCH"
        ).status_code
        == 409
    )
    notes = mutate(
        client,
        h,
        f"/v1/personas/{p['id']}/notes",
        {"expected_version": 2, "notes": "Operator note"},
        method="PATCH",
    )
    assert notes.status_code == 200 and notes.json()["version"] == 3
    next_p = persona(client, h, name="Revision")
    response = mutate(
        client,
        h,
        f"/v1/accounts/{a['id']}",
        {"expected_version": a["version"], "persona_id": next_p["id"]},
        method="PATCH",
    )
    assert response.status_code == 409
    a = command(
        client, h, a, "revise-persona", persona_id=next_p["id"], persona_expected_version=1
    ).json()
    assert a["persona_confirmed_at"] is None and a["lifecycle_state"] == "registering"
    events = client.get(f"/v1/accounts/{a['id']}/history", headers=h).json()["items"]
    assert (
        next(e for e in events if e["kind"] == "persona.revised")["details"]["previous_snapshot"][
            "name"
        ]
        == "Synthetic author"
    )
    assert client.get(f"/v1/personas/{p['id']}", headers=h).json()["locked_at"]


def test_replay_precedes_stale_version_but_changed_payload_conflicts(client, tenant_factory):
    _, _, h = tenant_factory()
    p = persona(client, h)
    path = f"/v1/personas/{p['id']}"
    body = {"expected_version": 1, "name": "New"}
    first = mutate(client, h, path, body, method="PATCH", key="edit-replay-one")
    second = mutate(client, h, path, body, method="PATCH", key="edit-replay-one")
    assert first.status_code == 200 and first.json() == second.json()
    assert second.headers["idempotency-replayed"] == "true"
    stale = mutate(client, h, path, body, method="PATCH")
    assert stale.json()["error"]["code"] == "E_VERSION_CONFLICT"
    assert (
        mutate(
            client, h, path, {**body, "name": "Other"}, method="PATCH", key="edit-replay-one"
        ).status_code
        == 409
    )


def test_two_writers_with_same_version_only_one_wins(client, tenant_factory, engine):
    org, _, h = tenant_factory()
    p = persona(client, h)
    barrier = Barrier(2)

    def send(i):
        barrier.wait(timeout=10)
        return mutate(
            client,
            h,
            f"/v1/personas/{p['id']}",
            {"expected_version": 1, "name": str(i)},
            method="PATCH",
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(send, range(2)))
    assert sorted(x.status_code for x in responses) == [200, 409]
    with engine.connect() as c:
        assert c.scalar(select(personas.c.version).where(personas.c.id == uuid.UUID(p["id"]))) == 2
        for table in (audit_events, idempotency_requests):
            assert (
                c.scalar(
                    select(func.count()).select_from(table).where(table.c.organization_id == org)
                )
                == 2
            )


def test_archiving_preserves_history_and_blocks_links(client, tenant_factory):
    _, _, h = tenant_factory()
    p = persona(client, h)
    a = account(client, h, persona_id=p["id"])
    response = mutate(
        client, h, f"/v1/personas/{p['id']}/archive", {"expected_version": 1, "reason": "test"}
    )
    assert response.status_code == 409
    assert command(client, h, a, "archive").status_code == 200
    assert client.get("/v1/accounts", headers=h).json()["items"] == []
    assert len(client.get("/v1/accounts?include_archived=true", headers=h).json()["items"]) == 1
    assert (
        mutate(
            client, h, f"/v1/personas/{p['id']}/archive", {"expected_version": 1, "reason": "test"}
        ).status_code
        == 200
    )
    assert (
        mutate(
            client,
            h,
            "/v1/accounts",
            {"platform": "instagram", "display_name": "invalid", "persona_id": p["id"]},
        ).status_code
        == 409
    )


def test_cross_tenant_crud_and_persona_binding_are_hidden(client, tenant_factory):
    _, _, a = tenant_factory()
    _, _, b = tenant_factory()
    p = persona(client, a)
    acc = account(client, a)
    for path in (
        f"/v1/personas/{p['id']}",
        f"/v1/accounts/{acc['id']}",
        f"/v1/accounts/{acc['id']}/history",
    ):
        assert client.get(path, headers=b).status_code == 404
    response = mutate(
        client,
        b,
        "/v1/accounts",
        {"platform": "instagram", "display_name": "cross", "persona_id": p["id"]},
    )
    assert response.status_code == 404
    assert client.get("/v1/accounts", headers=b).json()["items"] == []


def test_registration_simulation_freezes_atomically_and_deduplicates_event(
    client, tenant_factory, engine, monkeypatch
):
    from core.config import settings

    _, _, h = tenant_factory()
    p = persona(client, h)
    a = account(client, h, persona_id=p["id"], external_id=None)
    body = {
        "expected_version": 1,
        "persona_expected_version": 1,
        "reason": "Local simulation",
        "event_id": str(uuid.uuid4()),
        "external_id": "synthetic-external",
        "registered_at": datetime.now(UTC).isoformat(),
        "source": "simulation",
    }
    path = f"/v1/accounts/{a['id']}/registration-events"
    with monkeypatch.context() as m:
        m.setenv("ENABLE_SIMULATION_EVENTS", "false")
        settings.cache_clear()
        assert mutate(client, h, path, body).status_code == 403
    settings.cache_clear()
    first = mutate(client, h, path, body)
    assert first.status_code == 200, first.text
    assert first.json()["registered_at"] and first.json()["persona_confirmed_at"]
    assert first.json()["status"] == "disconnected"
    second = mutate(client, h, path, body)
    assert second.status_code == 200
    assert mutate(client, h, path, {**body, "external_id": "different"}).status_code == 409
    with engine.connect() as c:
        assert (
            c.scalar(
                select(func.count())
                .select_from(account_events)
                .where(account_events.c.external_event_id == uuid.UUID(body["event_id"]))
            )
            == 1
        )


def test_failed_confirmation_leaves_no_lock_or_partial_update(client, tenant_factory, engine):
    _, _, h = tenant_factory()
    p = persona(client, h)
    a = account(client, h, persona_id=p["id"])
    assert command(client, h, a, "confirm-persona", persona_expected_version=99).status_code == 409
    with engine.connect() as c:
        row = (
            c.execute(select(personas).where(personas.c.id == uuid.UUID(p["id"]))).mappings().one()
        )
        assert row["locked_at"] is None and row["version"] == 1
        row = (
            c.execute(select(social_accounts).where(social_accounts.c.id == uuid.UUID(a["id"])))
            .mappings()
            .one()
        )
        assert row["persona_confirmed_at"] is None and row["version"] == 1


def test_replacement_is_new_record_for_retired_account(client, tenant_factory):
    _, _, h = tenant_factory()
    a = account(client, h)
    response = mutate(
        client,
        h,
        "/v1/accounts",
        {"platform": "instagram", "display_name": "replacement", "replaces_account_id": a["id"]},
    )
    assert response.status_code == 409
    a = command(client, h, a, "transitions", target="retire").json()
    new = account(client, h, replaces_account_id=a["id"], external_id=None)
    assert new["id"] != a["id"] and new["lifecycle_state"] == "registering"
    assert command(client, h, a, "transitions", target="warmup").status_code == 409


def test_confirmation_and_edit_race_never_changes_a_confirmed_snapshot(
    client, tenant_factory, engine
):
    org, _, h = tenant_factory()
    p = persona(client, h)
    a = account(client, h, persona_id=p["id"])
    barrier = Barrier(2)

    def send(kind):
        barrier.wait(timeout=10)
        if kind == "confirm":
            return command(client, h, a, "confirm-persona", persona_expected_version=1)
        return mutate(
            client,
            h,
            f"/v1/personas/{p['id']}",
            {"expected_version": 1, "name": "Changed before confirmation"},
            method="PATCH",
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(send, ["confirm", "edit"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    with engine.connect() as c:
        stored = (
            c.execute(select(personas).where(personas.c.id == uuid.UUID(p["id"]))).mappings().one()
        )
        acc = (
            c.execute(select(social_accounts).where(social_accounts.c.id == uuid.UUID(a["id"])))
            .mappings()
            .one()
        )
        if acc["persona_confirmed_at"]:
            assert (
                stored["locked_at"]
                and acc["persona_snapshot"]["name"] == stored["name"] == p["name"]
            )
        else:
            assert stored["locked_at"] is None and stored["name"] == "Changed before confirmation"


def test_new_and_imported_account_use_same_uniqueness_boundary(client, tenant_factory):
    from tests.test_account_import import account as import_item

    _, _, h = tenant_factory()
    barrier = Barrier(2)

    def send(kind):
        barrier.wait(timeout=10)
        if kind == "import":
            return mutate(
                client,
                h,
                "/v1/accounts/import",
                {"items": [import_item("same-identity", "same-login")]},
            )
        return mutate(
            client,
            h,
            "/v1/accounts",
            {
                "platform": "instagram",
                "external_id": "same-identity",
                "login": "same-login",
                "display_name": "Synthetic",
            },
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(send, ["import", "create"]))
    assert sorted(r.status_code for r in results) == [201, 409]
    assert len(client.get("/v1/accounts", headers=h).json()["items"]) == 1
