"""Browser OAuth client against a deterministic provider; real PostgreSQL domain writes."""

import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from core import commands as cmd
from core import contento_auth as sso
from core.access_admin import create_workspace, grant_user, revoke_user
from core.auth import SCOPES, hash_token
from core.config import settings
from core.errors import AppError
from core.schema import audit_events, oauth_flows, user_sessions

ORIGIN = "http://127.0.0.1:8087"
ISSUER = "https://contento.test"


@pytest.fixture
def provider(monkeypatch, engine):
    for name, value in {
        "CONTENTO_SSO_ENABLED": "true",
        "CONTENTO_ISSUER": ISSUER,
        "CONTENTO_RESOURCE": ISSUER + "/mcp",
        "CONTENTO_CLIENT_ID": "https://publishing.test/client.json",
        "PUBLIC_ORIGIN": ORIGIN,
        "SSO_ALLOW_LOOPBACK_HTTP": "true",
    }.items():
        monkeypatch.setenv(name, value)
    settings.cache_clear()
    workspace, other_workspace = "ws-" + uuid.uuid4().hex, "ws-" + uuid.uuid4().hex
    users = {
        "owner": ("owner", workspace),
        "colleague": ("colleague", workspace),
        "other": ("other", other_workspace),
        "stranger": ("stranger", workspace),
    }
    with Session(engine) as db, db.begin():
        org = create_workspace(db, workspace, "Main workspace")
        other_org = create_workspace(db, other_workspace, "Other workspace")
        grants = {
            name: grant_user(db, ws, user, SCOPES)
            for name, (user, ws) in users.items()
            if name != "stranger"
        }
    control = {
        "users": users,
        "grants": grants,
        "org": org,
        "other_org": other_org,
        "workspace": workspace,
        "tokens": {},
        "calls": [],
        "failure": None,
    }

    def request(path, *, token=None, form=None):
        control["calls"].append((path, token, form))
        if control["failure"]:
            raise control["failure"]
        if path == "/oauth/token":
            assert form["client_id"] == settings().contento_client_id
            assert form["resource"] == ISSUER + "/mcp"
            assert form["redirect_uri"] == ORIGIN + "/auth/contento/callback"
            assert len(form["code_verifier"]) >= 43
            access = "cntoa_" + uuid.uuid4().hex
            control["tokens"][access] = users[form["code"]]
            return {
                "access_token": access,
                "token_type": "Bearer",
                "expires_in": 900,
                "refresh_token": "must-not-persist",
            }
        assert path == "/me"
        user, ws = control["tokens"][token]
        return {
            "user": {"id": user},
            "activeWorkspaceId": ws,
            "workspaces": [{"id": ws, "role": "OWNER"}],
            "auth": {"via": "oauth", "scopes": ["identity:read"]},
        }

    monkeypatch.setattr(sso, "provider_request", request)
    # Rate limiting itself is exercised separately; tests do not share an IP counter.
    import redis

    monkeypatch.setattr(redis.Redis, "eval", lambda *args, **kwargs: 1)
    yield control
    settings.cache_clear()


def start(client):
    response = client.get("/auth/contento/login", follow_redirects=False)
    assert response.status_code == 302
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}
    assert query["scope"] == "identity:read"
    assert query["code_challenge_method"] == "S256"
    return query


def login(client, who="owner"):
    query = start(client)
    response = client.get(
        "/auth/contento/callback",
        params={"state": query["state"], "iss": ISSUER, "code": who},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    opaque = client.cookies.get(sso.SESSION_COOKIE)
    return {
        "Cookie": f"{sso.SESSION_COOKIE}={opaque}",
        "Origin": ORIGIN,
        "X-CSRF-Token": sso.csrf_token(opaque),
    }


def test_login_has_pkce_browser_binding_and_encrypted_tokens(client, provider, engine):
    headers = login(client)
    identity = client.get("/v1/whoami", headers=headers).json()
    assert identity["workspace_id"] == provider["workspace"]
    assert identity["auth_kind"] == "contento"
    assert identity["key_id"] is None
    assert identity["contento_user_id"] == "owner"
    assert identity["csrf_token"] == headers["X-CSRF-Token"]
    token = next(iter(provider["tokens"]))
    with engine.connect() as db:
        row = (
            db.execute(
                select(user_sessions).where(user_sessions.c.user_id == provider["grants"]["owner"])
            )
            .mappings()
            .one()
        )
        assert token.encode() not in bytes(row["ciphertext"])
        assert b"must-not-persist" not in bytes(row["ciphertext"])
        flow = (
            db.execute(
                select(oauth_flows)
                .where(oauth_flows.c.consumed_at.is_not(None))
                .order_by(oauth_flows.c.created_at.desc())
            )
            .mappings()
            .first()
        )
        verifier = provider["calls"][0][2]["code_verifier"]
        assert verifier.encode() not in bytes(flow["ciphertext"])
    assert token not in str(identity)
    assert (
        "httponly"
        in client.get("/auth/contento/login", follow_redirects=False).headers["set-cookie"].lower()
    )


def test_membership_is_checked_on_reads_mutations_and_replays(client, provider):
    headers = {**login(client), "Idempotency-Key": "user-persona-create"}
    before = len(provider["calls"])
    first = client.post("/v1/personas", headers=headers, json={"name": "Owned"})
    assert first.status_code == 201
    assert (
        client.post("/v1/personas", headers=headers, json={"name": "Owned"}).json() == first.json()
    )
    assert client.get("/v1/personas", headers=headers).status_code == 200
    assert len(provider["calls"]) == before + 3
    provider["failure"] = AppError(401, "E_UNAUTHORIZED", "Membership removed")
    assert client.post("/v1/personas", headers=headers, json={"name": "Owned"}).status_code == 401
    assert client.get("/v1/personas", headers=headers).status_code == 401


def test_provider_outage_denies_reads_and_mutations_but_logout_works(client, provider):
    headers = login(client)
    provider["failure"] = AppError(503, "E_CONTENTO_UNAVAILABLE", "Unavailable")
    assert client.get("/v1/accounts", headers=headers).status_code == 503
    assert (
        client.post(
            "/v1/personas",
            headers={**headers, "Idempotency-Key": "outage-operation"},
            json={"name": "Blocked"},
        ).status_code
        == 503
    )
    assert client.post("/auth/logout", headers=headers).status_code == 200
    provider["failure"] = None
    assert client.get("/v1/accounts", headers=headers).status_code == 401


def test_explicit_grant_required(client, provider):
    query = start(client)
    result = client.get(
        "/auth/contento/callback",
        params={"state": query["state"], "iss": ISSUER, "code": "stranger"},
        follow_redirects=False,
    )
    assert result.headers["location"] == "/?login_error=E_ACCESS_NOT_GRANTED"
    assert not client.cookies.get(sso.SESSION_COOKIE)


@pytest.mark.parametrize("mode", ["issuer", "state", "browser", "expired", "duplicate", "denied"])
def test_callback_rejects_invalid_login_context(client, provider, engine, mode):
    query = start(client)
    params = {"state": query["state"], "iss": ISSUER, "code": "owner"}
    if mode == "issuer":
        params["iss"] = "https://other.test"
    if mode == "state":
        params["state"] = "wrong-state"
    if mode == "browser":
        client.cookies.clear()
    if mode == "expired":
        with engine.begin() as db:
            db.execute(
                update(oauth_flows)
                .where(oauth_flows.c.state_hash == hash_token(query["state"]))
                .values(expires_at=cmd.now() - timedelta(seconds=1))
            )
    if mode == "duplicate":
        params = list(params.items()) + [("state", "second")]
    if mode == "denied":
        params["error"] = "access_denied"
    result = client.get("/auth/contento/callback", params=params, follow_redirects=False)
    assert result.headers["location"].startswith("/?login_error=")
    assert not client.cookies.get(sso.SESSION_COOKIE)
    assert provider["calls"] == []


def test_callback_consumed_once(client, provider):
    query = start(client)
    browser = client.cookies.get(sso.FLOW_COOKIE)
    params = {"state": query["state"], "iss": ISSUER, "code": "owner"}
    assert (
        client.get("/auth/contento/callback", params=params, follow_redirects=False).headers[
            "location"
        ]
        == "/"
    )
    result = client.get(
        "/auth/contento/callback",
        params=params,
        headers={"Cookie": f"{sso.FLOW_COOKIE}={browser}"},
        follow_redirects=False,
    )
    assert result.headers["location"] == "/?login_error=E_OAUTH_STATE"
    assert sum(c[0] == "/oauth/token" for c in provider["calls"]) == 1


@pytest.mark.parametrize("header", ["Origin", "X-CSRF-Token"])
def test_csrf_required_for_mutations_and_logout(client, provider, header):
    headers = login(client)
    headers[header] = "https://evil.test" if header == "Origin" else "invalid"
    headers["Idempotency-Key"] = "csrf-invalid-test"
    assert client.post("/v1/personas", headers=headers, json={"name": "Blocked"}).status_code == 403
    assert client.post("/auth/logout", headers=headers).status_code == 403


def test_workspace_and_user_namespaces_and_audit(client, provider, engine):
    owner = {**login(client), "Idempotency-Key": "same-key-two-users"}
    a = client.post("/v1/personas", headers=owner, json={"name": "A"})
    assert a.status_code == 201
    colleague = {**login(client, "colleague"), "Idempotency-Key": "same-key-two-users"}
    b = client.post("/v1/personas", headers=colleague, json={"name": "B"})
    assert b.status_code == 201 and b.json()["id"] != a.json()["id"]
    other = {**login(client, "other"), "Idempotency-Key": "same-key-two-users"}
    assert client.get(f"/v1/personas/{a.json()['id']}", headers=other).status_code == 404
    assert client.get("/v1/personas", headers=other).json()["items"] == []
    with engine.connect() as db:
        rows = (
            db.execute(
                select(audit_events).where(
                    audit_events.c.organization_id == provider["org"],
                    audit_events.c.action == "persona.created",
                )
            )
            .mappings()
            .all()
        )
        assert {r["user_id"] for r in rows} == {
            provider["grants"]["owner"],
            provider["grants"]["colleague"],
        }
        assert all(r["api_key_id"] is None for r in rows)


def test_local_revocation_and_expiry(client, provider, engine):
    headers = login(client)
    with Session(engine) as db, db.begin():
        revoke_user(db, provider["grants"]["owner"])
    assert client.get("/v1/whoami", headers=headers).status_code == 401
    headers = login(client, "colleague")
    with engine.begin() as db:
        db.execute(
            update(user_sessions)
            .where(user_sessions.c.user_id == provider["grants"]["colleague"])
            .values(expires_at=cmd.now() - timedelta(seconds=1))
        )
    assert client.get("/v1/whoami", headers=headers).status_code == 401


def test_provider_identity_cannot_change_inside_session(client, provider):
    headers = login(client)
    token = next(iter(provider["tokens"]))
    provider["tokens"][token] = provider["users"]["other"]
    assert client.get("/v1/accounts", headers=headers).status_code == 401


def test_workspace_binding_unique_and_local_tenants_untouched(provider, engine, tenant_factory):
    org, _, _ = tenant_factory()
    from core.schema import organizations, workspace_bindings

    with Session(engine) as db:
        with pytest.raises(AppError):
            create_workspace(db, provider["workspace"], "Duplicate")
        assert db.scalar(select(organizations.c.id).where(organizations.c.id == org)) == org
        assert (
            db.scalar(
                select(workspace_bindings.c.organization_id).where(
                    workspace_bindings.c.organization_id == org
                )
            )
            is None
        )


def test_logout_and_relogin_preserve_user_idempotency(client, provider):
    headers = {**login(client), "Idempotency-Key": "stable-user-replay"}
    first = client.post("/v1/personas", headers=headers, json={"name": "Saved"})
    assert first.status_code == 201
    assert client.post("/auth/logout", headers=headers).status_code == 200
    headers = {**login(client), "Idempotency-Key": "stable-user-replay"}
    second = client.post("/v1/personas", headers=headers, json={"name": "Saved"})
    assert second.json() == first.json()
    assert second.headers["idempotency-replayed"] == "true"


def test_user_preview_cannot_be_applied_by_another_user(client, provider, engine):
    from core.schema import account_events, bulk_previews

    owner = {**login(client), "Idempotency-Key": "sso-create-for-preview"}
    card = client.post(
        "/v1/accounts", headers=owner, json={"platform": "instagram", "display_name": "Owned card"}
    )
    assert card.status_code == 201
    owner["Idempotency-Key"] = "sso-preview-operation"
    preview = client.post(
        "/v1/accounts/bulk/preview",
        headers=owner,
        json={
            "items": [
                {"account_id": card.json()["id"], "expected_version": card.json()["version"]}
            ],
            "target": "quarantine",
            "reason": "Review",
        },
    )
    assert preview.status_code == 200
    colleague = {**login(client, "colleague"), "Idempotency-Key": "sso-foreign-preview"}
    assert (
        client.post(
            "/v1/accounts/bulk/apply",
            headers=colleague,
            json={"preview_id": preview.json()["preview_id"]},
        ).status_code
        == 404
    )
    with engine.connect() as db:
        row = (
            db.execute(
                select(bulk_previews).where(
                    bulk_previews.c.id == uuid.UUID(preview.json()["preview_id"])
                )
            )
            .mappings()
            .one()
        )
        assert row["user_id"] == provider["grants"]["owner"] and row["api_key_id"] is None
        events = (
            db.execute(
                select(account_events).where(account_events.c.organization_id == provider["org"])
            )
            .mappings()
            .all()
        )
        assert events and all(
            e["actor_user_id"] == provider["grants"]["owner"] and e["actor_key_id"] is None
            for e in events
        )
    owner = {**login(client), "Idempotency-Key": "sso-own-preview-apply"}
    assert (
        client.post(
            "/v1/accounts/bulk/apply",
            headers=owner,
            json={"preview_id": preview.json()["preview_id"]},
        ).status_code
        == 200
    )


def test_changed_grant_invalidates_old_sessions_and_restricts_new_ones(client, provider, engine):
    headers = login(client)
    with Session(engine) as db, db.begin():
        grant_user(db, provider["workspace"], "owner", {"identity:read", "accounts:read"})
    assert client.get("/v1/whoami", headers=headers).status_code == 401
    limited = {**login(client), "Idempotency-Key": "limited-user-command"}
    assert client.get("/v1/accounts", headers=limited).status_code == 200
    assert (
        client.post(
            "/v1/accounts",
            headers=limited,
            json={"platform": "instagram", "display_name": "Denied"},
        ).status_code
        == 403
    )


def test_cookie_flags_under_https(client, provider, monkeypatch):
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://publishing.test")
    settings.cache_clear()
    response = client.get("/auth/contento/login", follow_redirects=False)
    cookie = response.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert "domain=" not in cookie


def test_wrong_envelope_cannot_read_a_foreign_encrypted_session(client, provider, engine):
    # Ciphertext envelopes bind to both user and session identities.
    first = login(client)
    with engine.connect() as db:
        row = (
            db.execute(
                select(user_sessions).where(user_sessions.c.user_id == provider["grants"]["owner"])
            )
            .mappings()
            .one()
        )
        with pytest.raises(AppError):
            sso.decrypted(
                row,
                {
                    "session": row["token_hash"],
                    "organization": str(provider["other_org"]),
                    "user": str(provider["grants"]["other"]),
                },
            )
    assert client.get("/v1/whoami", headers=first).status_code == 200
