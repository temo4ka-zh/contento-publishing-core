"""HTTP contract lab acceptance. No actual Contento or platform is called."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from core.result_signatures import RESULT_PATH, sign_result
from fixtures.publishing.mock import MOCK_SIGNING_SECRET, MOCK_TOKEN, PREFIX, create_app


@pytest.fixture
def lab():
    app = create_app()
    app.state.world.clock = lambda: datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
    with TestClient(app) as client:
        yield client, app.state.world


def mutate(client, path, body=None, *, key=None):
    return client.post(
        path,
        headers={"Authorization": "Bearer " + MOCK_TOKEN, "Idempotency-Key": key or uuid4().hex},
        json=body,
    )


def reserve(lab, publication=None):
    c, w = lab
    body = w.template()
    if publication:
        body["reference"]["contento_publication_id"] = publication
    r = mutate(c, PREFIX + "/admissions", body)
    assert r.status_code == 201, r.text
    return r.json()


def dispatched(lab):
    c, w = lab
    row = reserve(lab)
    r = mutate(
        c, PREFIX + "/admissions/" + row["id"] + "/dispatch", {"expected_version": row["version"]}
    )
    assert r.status_code == 200, r.text
    return r.json()


def deliver(lab, delivery=None, *, body=None):
    c, w = lab
    d = delivery or w.signed_delivery("synthetic-publication")
    raw = body if body is not None else d.body.encode()
    event = json.loads(d.body)
    return c.post(
        RESULT_PATH,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Contento-Key-Id": str(d.key_id),
            "X-Contento-Sent-At": d.sent_at,
            "X-Contento-Signature": d.signature,
            "Idempotency-Key": event["event_id"],
        },
    )


def test_loss_and_redelivery_recover_without_second_post(lab):
    c, w = lab
    row = dispatched(lab)
    assert mutate(c, "/__mock/publish/" + row["id"]).status_code == 200
    assert w.get(UUID(row["id"])).budget_state == "reserved"  # Notification is lost.
    r = c.get(
        "/internal/publishing-core/v1/workspaces/"
        + w.workspace
        + "/publications/synthetic-publication/result",
        headers={"Authorization": "Bearer " + MOCK_TOKEN},
    )
    assert r.status_code == 200
    assert deliver(lab).json()["status"] == "applied"
    assert deliver(lab).json()["status"] == "duplicate"
    assert mutate(c, "/__mock/publish/" + row["id"]).json()["state"] == "already_executed"
    state = c.get("/__mock/state").json()
    assert (
        state["simulated_posts"],
        state["simulated_sends"],
        state["committed"],
        state["held"],
        state["external_calls"],
    ) == (1, 1, 1, 0, 0)


def test_unknown_holds_budget_until_read_only_resolution(lab):
    c, w = lab
    mutate(c, "/__mock/scenario", {"result": "unknown"})
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    old = w.signed_delivery("synthetic-publication")
    assert deliver(lab).json()["status"] == "applied"
    assert w.get(UUID(row["id"])).budget_state == "unknown"
    assert mutate(c, "/__mock/resolve/" + row["id"]).status_code == 200
    assert deliver(lab).json()["applied_revision"] == 2
    assert w.get(UUID(row["id"])).phase == "confirmed"
    assert deliver(lab, old).json()["status"] == "duplicate"
    assert w.simulated_posts == 1 and w.simulated_sends == 1


def test_newer_result_arriving_first_is_not_rolled_back_by_old_unknown(lab):
    c, w = lab
    mutate(c, "/__mock/scenario", {"result": "unknown"})
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    old = w.signed_delivery("synthetic-publication")
    mutate(c, "/__mock/resolve/" + row["id"])
    assert deliver(lab).json()["applied_revision"] == 2
    assert deliver(lab, old).json()["status"] == "outdated"
    assert w.get(UUID(row["id"])).phase == "confirmed"


def test_definitive_rejection_releases_without_post(lab):
    c, w = lab
    mutate(c, "/__mock/scenario", {"result": "reject"})
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    assert deliver(lab).status_code == 200
    assert w.get(UUID(row["id"])).budget_state == "released"
    assert w.simulated_posts == 0 and w.simulated_sends == 1


@pytest.mark.parametrize(
    "condition,code",
    [
        ("eligible", "E_ACCOUNT_NOT_READY"),
        ("fresh_observation", "E_OBSERVATION_INVALID"),
        ("connection_active", "E_CONNECTION_UNAVAILABLE"),
        ("resource_unchanged", "E_RESOURCE_CHANGED"),
    ],
)
def test_second_check_detects_changes_since_reservation(lab, condition, code):
    c, w = lab
    row = reserve(lab)
    mutate(c, "/__mock/scenario", {condition: False})
    r = mutate(
        c, PREFIX + "/admissions/" + row["id"] + "/dispatch", {"expected_version": row["version"]}
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert w.simulated_sends == 0


def test_revoke_before_dispatch_releases_but_after_dispatch_holds(lab):
    c, w = lab
    row = reserve(lab, "first")
    path = PREFIX + "/admissions/" + row["id"]
    r = mutate(c, path + "/revoke", {"expected_version": row["version"], "reason": "test"})
    assert r.json()["phase"] == "revoked" and r.json()["budget_state"] == "released"
    assert (
        mutate(c, path + "/dispatch", {"expected_version": r.json()["version"]}).status_code == 409
    )
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    r = mutate(
        c,
        PREFIX + "/admissions/" + row["id"] + "/revoke",
        {"expected_version": row["version"], "reason": "test"},
    )
    assert r.json()["phase"] == "awaiting_result" and r.json()["budget_state"] == "unknown"
    assert deliver(lab).status_code == 200  # Revocation does not discard an already sent result.
    assert w.get(UUID(row["id"])).phase == "confirmed"
    assert w.simulated_posts == 1


def test_parallel_reserves_reuse_one_publication_budget(lab):
    c, w = lab
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda _: mutate(c, PREFIX + "/admissions", w.template()), range(2))
        )
    assert all(r.status_code == 201 for r in results)
    assert results[0].json() == results[1].json()
    assert len(w.admissions) == 1


def test_conflicting_body_with_same_publication_is_rejected(lab):
    c, w = lab
    reserve(lab)
    body = w.template()
    body["media"]["video_job_id"] = "different-video"
    assert mutate(c, PREFIX + "/admissions", body).status_code == 409


def test_cross_workspace_and_missing_auth_are_denied(lab):
    c, w = lab
    assert c.post(PREFIX + "/admissions", json=w.template()).status_code == 401
    body = w.template()
    body["reference"]["contento_workspace_id"] = "other"
    assert mutate(c, PREFIX + "/admissions", body).status_code == 403
    assert len(w.admissions) == 0


def test_invalid_signature_rejected_before_json_and_duplicate_handling(lab):
    c, w = lab
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    d = w.signed_delivery("synthetic-publication")
    r = deliver(lab, d, body=b"not JSON")
    assert r.status_code == 401 and r.json()["error"]["code"] == "E_EVENT_SIGNATURE"
    assert not w.events
    assert deliver(lab, d).status_code == 200
    mutate(c, "/__mock/scenario", {"signing_key_active": False})
    assert deliver(lab, d).status_code == 401


def test_expired_delivery_can_be_resigned_without_changing_old_result(lab):
    c, w = lab
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    old = w.signed_delivery("synthetic-publication")
    before = w.clock()
    w.clock = lambda: before + timedelta(days=1)
    assert deliver(lab, old).json()["error"]["code"] == "E_EVENT_TIME"
    new = w.signed_delivery("synthetic-publication")
    assert new.body == old.body
    assert deliver(lab, new).status_code == 200


@pytest.mark.parametrize("change", ["event_body", "revision_identity", "workspace"])
def test_authenticated_but_conflicting_or_foreign_result_is_rejected(lab, change):
    c, w = lab
    row = dispatched(lab)
    mutate(c, "/__mock/publish/" + row["id"])
    d = w.signed_delivery("synthetic-publication")
    assert deliver(lab, d).status_code == 200
    event = json.loads(d.body)
    if change == "event_body":
        event["publication"]["observed_at"] = "2026-11-17T09:00:00Z"
    if change == "revision_identity":
        event["event_id"] = str(uuid4())
    if change == "workspace":
        event["publication"]["reference"]["contento_workspace_id"] = "other"
    raw = json.dumps(event, separators=(",", ":")).encode()
    d = d.model_copy(
        update={
            "body": raw.decode(),
            "signature": sign_result(
                secret=MOCK_SIGNING_SECRET, key_id=d.key_id, sent_at=d.sent_at, body=raw
            ),
        }
    )
    r = deliver(lab, d)
    assert r.status_code == (403 if change == "workspace" else 409), r.text
    assert len(w.events) == 1 and w.simulated_posts == 1
