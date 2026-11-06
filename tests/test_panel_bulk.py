import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import func, select, update

from core import commands as cmd
from core.schema import account_events, audit_events, bulk_previews, social_accounts
from tests.stage1_helpers import account, active_account, command, mutate, persona


def preview(client, h, accounts, target="quarantine", **kw):
    return mutate(
        client,
        h,
        "/v1/accounts/bulk/preview",
        {
            "items": [{"account_id": a["id"], "expected_version": a["version"]} for a in accounts],
            "target": target,
            "reason": "Panel integration test",
        },
        **kw,
    )


def apply(client, h, receipt, **kw):
    return mutate(client, h, "/v1/accounts/bulk/apply", {"preview_id": receipt["preview_id"]}, **kw)


def test_preview_has_no_domain_effects_apply_partial_and_audit(client, tenant_factory, engine):
    org, _, h = tenant_factory()
    ready, _, _ = active_account(client, h)
    draft = account(client, h)
    before = client.get(f"/v1/accounts/{ready['id']}", headers=h).json()
    with engine.connect() as c:
        count = c.scalar(
            select(func.count())
            .select_from(account_events)
            .where(account_events.c.organization_id == org)
        )
    p = preview(client, h, [ready, draft], key="preview-replay-key")
    assert p.status_code == 200, p.text
    p = p.json()
    assert p["can_apply"]
    assert [r["outcome"] for r in p["items"]] == ["allowed", "rejected"]
    assert preview(client, h, [ready, draft], key="preview-replay-key").json() == p
    with engine.connect() as c:
        assert (
            c.scalar(
                select(func.count())
                .select_from(account_events)
                .where(account_events.c.organization_id == org)
            )
            == count
        )
    assert client.get(f"/v1/accounts/{ready['id']}", headers=h).json() == before
    result = apply(client, h, p, key="apply-replay-key")
    assert result.status_code == 200, result.text
    assert result.json()["applied"] == 1 and result.json()["rejected"] == 1
    assert apply(client, h, p, key="apply-replay-key").json() == result.json()
    assert apply(client, h, p).json()["error"]["code"] == "E_PREVIEW_USED"
    with engine.connect() as c:
        details = c.scalar(
            select(audit_events.c.details).where(
                audit_events.c.organization_id == org, audit_events.c.action == "bulk.applied"
            )
        )
        assert details["rejections"][0]["account_id"] == draft["id"]
    history = client.get(f"/v1/accounts/{draft['id']}/history", headers=h).json()["items"]
    assert history[-1]["kind"] == "bulk.rejected"


def test_apply_rechecks_versions_and_does_not_retry_rejected_preview(client, tenant_factory):
    _, _, h = tenant_factory()
    a, _, _ = active_account(client, h)
    b = account(client, h)
    p = preview(client, h, [a, b]).json()
    mutate(
        client,
        h,
        f"/v1/accounts/{a['id']}",
        {"expected_version": a["version"], "notes": "Concurrent edit"},
        method="PATCH",
    )
    result = apply(client, h, p).json()
    assert result["applied"] == 0
    assert [r["error"]["code"] for r in result["items"]] == [
        "E_VERSION_CONFLICT",
        "E_TRANSITION",
    ]


def test_preview_cannot_be_forged_shared_or_expired(client, tenant_factory, engine):
    _, _, h = tenant_factory()
    _, _, other = tenant_factory()
    a, _, _ = active_account(client, h)
    p = preview(client, h, [a]).json()
    assert apply(client, other, p).status_code == 404
    assert apply(client, h, {"preview_id": str(uuid.uuid4())}).status_code == 404
    with engine.begin() as c:
        c.execute(
            update(bulk_previews)
            .where(bulk_previews.c.id == uuid.UUID(p["preview_id"]))
            .values(expires_at=cmd.now() - timedelta(seconds=1))
        )
    assert apply(client, h, p).json()["error"]["code"] == "E_PREVIEW_EXPIRED"
    assert preview(client, h, [a, a]).status_code == 422
    assert preview(client, h, []).status_code == 422


def test_concurrent_apply_only_one_effect(client, tenant_factory):
    _, _, h = tenant_factory()
    a, _, _ = active_account(client, h)
    p = preview(client, h, [a]).json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: apply(client, h, p), range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    current = client.get(f"/v1/accounts/{a['id']}", headers=h).json()
    assert current["version"] == a["version"] + 1


def test_bulk_checks_joint_anchor_minimum_in_preview_and_apply(client, tenant_factory, engine):
    _, _, h = tenant_factory()
    anchors = []
    for _ in range(6):
        a, _, _ = active_account(client, h)
        with engine.begin() as c:
            c.execute(
                update(social_accounts)
                .where(social_accounts.c.id == uuid.UUID(a["id"]))
                .values(persona_confirmed_at=cmd.now() - timedelta(days=22))
            )
        r = command(client, h, a, "transitions", target="active_anchor")
        assert r.status_code == 200
        anchors.append(r.json())
    assert (
        mutate(
            client, h, "/v1/network/activate", {"expected_version": 0, "reason": "Test network"}
        ).status_code
        == 200
    )
    p = preview(client, h, anchors[:3], target="active").json()
    assert [r["outcome"] for r in p["items"]] == ["allowed", "allowed", "rejected"]
    assert client.get("/v1/network", headers=h).json()["active_anchors"] == 6
    r = apply(client, h, p).json()
    assert r["applied"] == 2
    assert client.get("/v1/network", headers=h).json()["active_anchors"] == 4


def test_listing_city_anchor_pagination_and_immutable_city(client, tenant_factory):
    _, _, h = tenant_factory()
    _, _, other = tenant_factory()
    p = persona(client, h, city="  Москва  ")
    a = account(client, h, persona_id=p["id"])
    account(client, h)
    account(client, other, persona_id=persona(client, other, city="Secret city")["id"])
    listing = client.get("/v1/accounts?city=москва&anchor=false&limit=1", headers=h).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == a["id"]
    assert listing["cities"] == ["Москва"]
    assert listing["items"][0]["city"] == "Москва"
    assert client.get("/v1/accounts?anchor=true", headers=h).json()["items"] == []
    assert client.get("/v1/accounts?limit=1&offset=1", headers=h).json()["total"] == 2
    command(client, h, a, "confirm-persona", persona_expected_version=p["version"])
    response = mutate(
        client,
        h,
        f"/v1/personas/{p['id']}",
        {"expected_version": 2, "city": "Казань"},
        method="PATCH",
    )
    assert response.json()["error"]["code"] == "E_PERSONA_LOCKED"


def test_preview_requires_read_and_transition_scopes(client, tenant_factory):
    for scopes in [{"accounts:read"}, {"accounts:transition"}]:
        _, _, h = tenant_factory(scopes=scopes)
        assert preview(client, h, [{"id": str(uuid.uuid4()), "version": 1}]).status_code == 403


def test_apply_rechecks_dependencies_without_account_version_change(client, tenant_factory):
    _, _, h = tenant_factory()
    a, _, _ = active_account(client, h)
    p = preview(client, h, [a], target="retire").json()
    policy = mutate(
        client,
        h,
        "/v1/budgets/policies",
        {
            "account_id": a["id"],
            "operation": "test",
            "channel": "local",
            "limit": 1,
            "expected_version": 0,
        },
    ).json()
    reserved = mutate(
        client,
        h,
        "/v1/budgets/reservations",
        {"policy_id": policy["id"], "operation_key": "pending-browser-operation", "units": 1},
    )
    assert reserved.status_code == 201, reserved.text
    result = apply(client, h, p).json()
    assert result["applied"] == 0
    assert result["items"][0]["error"]["code"] == "E_PENDING_WORK"


def test_unexpected_failure_rolls_back_whole_apply_and_allows_safe_retry(
    client, tenant_factory, monkeypatch
):
    from core import account_states

    _, _, h = tenant_factory()
    a, _, _ = active_account(client, h)
    b, _, _ = active_account(client, h)
    p = preview(client, h, [a, b]).json()
    original = account_states.transition

    def fail_second(session, principal, identifier, body):
        if str(identifier) == b["id"]:
            raise RuntimeError("Injected internal failure")
        return original(session, principal, identifier, body)

    with monkeypatch.context() as patch:
        patch.setattr(account_states, "transition", fail_second)
        assert apply(client, h, p, key="safe-internal-retry").status_code == 500
    current = client.get(f"/v1/accounts/{a['id']}", headers=h).json()
    assert current["lifecycle_state"] == a["lifecycle_state"]
    assert current["version"] == a["version"]
    retry = apply(client, h, p, key="safe-internal-retry")
    assert retry.status_code == 200 and retry.json()["applied"] == 2


def test_preview_is_bound_to_key_even_in_same_organization(client, tenant_factory, engine):
    from sqlalchemy import insert

    from core.auth import SCOPES, generate_token, hash_token
    from core.schema import api_keys

    org, _, h = tenant_factory()
    a, _, _ = active_account(client, h)
    p = preview(client, h, [a]).json()
    token = generate_token()
    with engine.begin() as c:
        c.execute(
            insert(api_keys).values(
                organization_id=org,
                name="Another operator",
                token_hash=hash_token(token),
                scopes=sorted(SCOPES),
                expires_at=cmd.now() + timedelta(days=1),
            )
        )
    assert apply(client, {"Authorization": "Bearer " + token}, p).status_code == 404
