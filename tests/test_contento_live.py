"""Opt-in test of Core against actual Contento OAuth routes over verified local TLS."""

import json
import os
import ssl
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy.orm import Session

from core.access_admin import create_workspace, grant_user
from core.auth import SCOPES
from core.config import settings

pytestmark = pytest.mark.skipif(
    not os.environ.get("CONTENTO_LIVE_FIXTURE"),
    reason="Separate local Contento test server required",
)


def test_actual_contento_login_workspace_switch_and_membership_revocation(
    client, engine, monkeypatch
):
    fixture = json.loads(Path(os.environ["CONTENTO_LIVE_FIXTURE"]).read_text())
    ca = os.environ["CONTENTO_LIVE_CA"]
    for key, value in {
        "CONTENTO_SSO_ENABLED": "true",
        "CONTENTO_ISSUER": fixture["issuer"],
        "CONTENTO_RESOURCE": fixture["issuer"] + "/mcp",
        "CONTENTO_CLIENT_ID": "https://publishing.test/client.json",
        "CONTENTO_CA_BUNDLE": ca,
        "PUBLIC_ORIGIN": "http://127.0.0.1:8087",
        "SSO_ALLOW_LOOPBACK_HTTP": "true",
    }.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    import redis

    monkeypatch.setattr(redis.Redis, "eval", lambda *args, **kwargs: 1)
    with Session(engine) as db, db.begin():
        for i, workspace in enumerate(fixture["workspaces"]):
            create_workspace(db, workspace, f"Workspace {i}")
            grant_user(db, workspace, fixture["user"], SCOPES)
    with httpx.Client(
        verify=ssl.create_default_context(cafile=ca), trust_env=False, follow_redirects=False
    ) as contento:
        human = {"Authorization": "Bearer " + fixture["human_token"]}

        def connect(workspace):
            start = client.get("/auth/contento/login", follow_redirects=False)
            assert start.status_code == 302
            consent = contento.get(start.headers["location"])
            assert consent.status_code == 302
            request_id = parse_qs(urlsplit(consent.headers["location"]).query)["request"][0]
            pending = contento.get(
                fixture["issuer"] + "/oauth/requests/" + request_id, headers=human
            )
            assert pending.status_code == 200
            assert workspace in {w["id"] for w in pending.json()["workspaces"]}
            approved = contento.post(
                fixture["issuer"] + "/oauth/requests/" + request_id + "/consent",
                headers=human,
                json={"approve": True, "workspaceId": workspace, "scopes": ["identity:read"]},
            )
            assert approved.status_code == 200
            callback = urlsplit(approved.json()["redirectUrl"])
            result = client.get(callback.path + "?" + callback.query, follow_redirects=False)
            assert result.status_code == 303 and result.headers["location"] == "/"
            identity = client.get("/v1/whoami").json()
            assert identity["workspace_id"] == workspace
            assert identity["contento_user_id"] == fixture["user"]
            return {
                "Origin": "http://127.0.0.1:8087",
                "X-CSRF-Token": identity["csrf_token"],
                "Idempotency-Key": "live-create-card",
            }

        try:
            first, second = fixture["workspaces"]
            headers = connect(first)
            card = client.post(
                "/v1/accounts",
                headers=headers,
                json={
                    "platform": "instagram",
                    "display_name": "Synthetic SSO card",
                    "external_id": "synthetic-only",
                },
            )
            assert card.status_code == 201
            identifier = card.json()["id"]
            assert client.get(f"/v1/accounts/{identifier}").status_code == 200
            other_headers = connect(second)
            assert client.get(f"/v1/accounts/{identifier}").status_code == 404
            assert client.get("/v1/accounts").json()["items"] == []
            assert client.post("/auth/logout", headers=other_headers).status_code == 200
            assert client.get("/v1/whoami").status_code == 401
            headers = connect(first)
            assert client.get(f"/v1/accounts/{identifier}").status_code == 200
            # Exact synthetic membership only, in the disposable provider database.
            import psycopg

            with psycopg.connect(os.environ["CONTENTO_LIVE_DATABASE_URL"]) as db:
                db.execute(
                    'DELETE FROM "Membership" WHERE "workspaceId"=%s AND "userId"=%s',
                    (first, fixture["user"]),
                )
            assert client.get("/v1/accounts").status_code == 401
            assert (
                client.post(
                    "/v1/accounts",
                    headers=headers,
                    json={
                        "platform": "instagram",
                        "display_name": "Synthetic SSO card",
                        "external_id": "synthetic-only",
                    },
                ).status_code
                == 401
            )
        finally:
            settings.cache_clear()
