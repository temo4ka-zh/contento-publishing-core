"""Contento authorization-code client and per-request membership verification."""

import base64
import hashlib
import hmac
import json
import secrets
import ssl
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import InvalidToken
from sqlalchemy import delete, insert, select, update

from core import commands as cmd
from core.auth import Principal, hash_token
from core.config import settings
from core.errors import AppError
from core.schema import audit_events, oauth_flows, user_grants, user_sessions, workspace_bindings
from core.secrets import keyring, unavailable

SESSION_COOKIE = "publishing_session"
FLOW_COOKIE = "publishing_flow"


def configuration():
    cfg = settings()
    if not cfg.contento_sso_enabled:
        raise AppError(503, "E_SSO_DISABLED", "Contento sign-in is not configured.")
    for value in (
        cfg.contento_issuer,
        cfg.contento_resource,
        cfg.contento_client_id,
        cfg.public_origin,
    ):
        try:
            url = urlsplit(value)
            local = cfg.sso_allow_loopback_http and url.hostname in {
                "localhost",
                "127.0.0.1",
                "::1",
            }
            if (
                not url.netloc
                or url.username
                or url.password
                or url.query
                or url.fragment
                or (url.scheme != "https" and not (local and url.scheme == "http"))
            ):
                raise ValueError()
        except ValueError:
            raise AppError(503, "E_SSO_CONFIG", "Invalid Contento configuration.") from None
    if urlsplit(cfg.public_origin).path not in ("", "/"):
        raise AppError(503, "E_SSO_CONFIG", "Public origin must not contain a path.")
    return cfg


def callback_uri():
    return configuration().public_origin.rstrip("/") + "/auth/contento/callback"


def encrypted(value, context):
    key_id, keys = keyring()
    return {
        "key_id": key_id,
        "ciphertext": keys[key_id].encrypt(
            json.dumps({"context": context, "value": value}).encode()
        ),
    }


def decrypted(row, context):
    _, keys = keyring()
    try:
        envelope = json.loads(keys[row["key_id"]].decrypt(bytes(row["ciphertext"])))
        if envelope["context"] != context:
            raise ValueError()
        return envelope["value"]
    except (InvalidToken, KeyError, ValueError, TypeError):
        raise unavailable() from None


def provider_request(path, *, token=None, form=None):
    """Fixed configured issuer only; no redirects, environment proxies or response URLs."""
    cfg = configuration()
    headers = {"Accept": "application/json", "Cache-Control": "no-store"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        context = ssl.create_default_context(cafile=cfg.contento_ca_bundle or None)
        with httpx.Client(
            timeout=5, follow_redirects=False, trust_env=False, verify=context
        ) as client:
            with client.stream(
                "POST" if form is not None else "GET",
                cfg.contento_issuer.rstrip("/") + path,
                headers=headers,
                data=form,
            ) as response:
                if response.status_code in (400, 401, 403):
                    raise AppError(
                        401, "E_UNAUTHORIZED", "Contento authorization is no longer valid."
                    )
                if response.status_code != 200:
                    raise ValueError()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 65536:
                        raise ValueError()
                result = json.loads(data)
                if not isinstance(result, dict):
                    raise ValueError()
                return result
    except (httpx.HTTPError, ValueError, TypeError, OSError):
        raise AppError(
            503, "E_CONTENTO_UNAVAILABLE", "Contento could not confirm access. Retry later."
        ) from None


def identity(access_token):
    body = provider_request("/me", token=access_token)
    try:
        user = body["user"]["id"]
        workspace = body["activeWorkspaceId"]
        rows = body["workspaces"]
        if body["auth"]["via"] != "oauth" or "identity:read" not in body["auth"]["scopes"]:
            raise ValueError()
        if not all(isinstance(v, str) and 0 < len(v) <= 200 for v in (user, workspace)):
            raise ValueError()
        if len(rows) != 1 or rows[0]["id"] != workspace or not rows[0]["role"]:
            raise ValueError()
        return user, workspace
    except (KeyError, TypeError, ValueError, IndexError):
        raise AppError(
            401, "E_UNAUTHORIZED", "Contento membership could not be verified."
        ) from None


def binding_and_grant(session, user, workspace):
    binding = (
        session.execute(
            select(workspace_bindings).where(
                workspace_bindings.c.workspace_id == workspace,
                workspace_bindings.c.issuer == configuration().contento_issuer.rstrip("/"),
            )
        )
        .mappings()
        .first()
    )
    grant = (
        None
        if binding is None
        else session.execute(
            select(user_grants).where(
                user_grants.c.organization_id == binding["organization_id"],
                user_grants.c.contento_user_id == user,
                user_grants.c.revoked_at.is_(None),
            )
        )
        .mappings()
        .first()
    )
    if not grant:
        raise AppError(
            403,
            "E_ACCESS_NOT_GRANTED",
            "An administrator must grant access to this user and workspace.",
        )
    return binding, grant


def begin_login(session):
    cfg = configuration()
    state, browser, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    state_hash = hash_token(state)
    saved = {
        "verifier": verifier,
        "issuer": cfg.contento_issuer.rstrip("/"),
        "client": cfg.contento_client_id,
        "resource": cfg.contento_resource,
        "callback": callback_uri(),
    }
    # Flows contain only short-lived login material, not domain/audit history.
    session.execute(delete(oauth_flows).where(oauth_flows.c.expires_at < cmd.now()))
    session.execute(
        insert(oauth_flows).values(
            state_hash=state_hash,
            browser_hash=hash_token(browser),
            expires_at=cmd.now() + timedelta(minutes=10),
            **encrypted(saved, {"flow": state_hash}),
        )
    )
    session.commit()
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    url = (
        cfg.contento_issuer.rstrip("/")
        + "/oauth/authorize?"
        + urlencode(
            {
                "response_type": "code",
                "client_id": cfg.contento_client_id,
                "redirect_uri": callback_uri(),
                "resource": cfg.contento_resource,
                "scope": "identity:read",
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
        )
    )
    return url, browser


def finish_login(session, *, state, browser, issuer, code, denied, request_id):
    cfg = configuration()
    if not state or not browser or len(state) > 256 or len(browser) > 256:
        raise AppError(401, "E_OAUTH_STATE", "Login request is invalid or expired.")
    row = (
        session.execute(
            select(oauth_flows)
            .where(oauth_flows.c.state_hash == hash_token(state))
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if (
        not row
        or row["consumed_at"]
        or row["expires_at"] <= cmd.now()
        or not hmac.compare_digest(row["browser_hash"], hash_token(browser))
    ):
        raise AppError(401, "E_OAUTH_STATE", "Login request is invalid or expired.")
    saved = decrypted(row, {"flow": row["state_hash"]})
    session.execute(
        update(oauth_flows)
        .where(oauth_flows.c.state_hash == row["state_hash"])
        .values(consumed_at=cmd.now())
    )
    session.commit()  # At most one exchange, even on network failure or concurrent callbacks.
    expected = (
        cfg.contento_issuer.rstrip("/"),
        cfg.contento_client_id,
        cfg.contento_resource,
        callback_uri(),
    )
    if (
        issuer != expected[0]
        or tuple(saved[k] for k in ("issuer", "client", "resource", "callback")) != expected
    ):
        raise AppError(401, "E_OAUTH_ISSUER", "Login issuer does not match.")
    if denied or not code or len(code) > 256:
        raise AppError(401, "E_OAUTH_DENIED", "Contento sign-in was not approved.")
    tokens = provider_request(
        "/oauth/token",
        form={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": cfg.contento_client_id,
            "redirect_uri": callback_uri(),
            "resource": cfg.contento_resource,
            "code_verifier": saved["verifier"],
        },
    )
    try:
        token = tokens["access_token"]
        ttl = tokens["expires_in"]
        if (
            not isinstance(token, str)
            or not token.startswith("cntoa_")
            or len(token) > 512
            or tokens["token_type"].lower() != "bearer"
            or type(ttl) is not int
            or ttl <= 0
        ):
            raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise AppError(503, "E_CONTENTO_UNAVAILABLE", "Invalid Contento token response.") from None
    user, workspace = identity(token)
    binding, grant = binding_and_grant(session, user, workspace)
    # Serialize local access changes and login creation against the same grant row.
    grant = (
        session.execute(
            select(user_grants).where(user_grants.c.id == grant["id"]).with_for_update()
        )
        .mappings()
        .one()
    )
    if grant["revoked_at"]:
        raise AppError(403, "E_ACCESS_NOT_GRANTED", "Access was revoked.")
    opaque = secrets.token_urlsafe(32)
    token_hash = hash_token(opaque)
    expiry = cmd.now() + timedelta(seconds=min(ttl, 900))
    context = {
        "session": token_hash,
        "organization": str(grant["organization_id"]),
        "user": str(grant["id"]),
    }
    session.execute(
        insert(user_sessions).values(
            token_hash=token_hash,
            organization_id=grant["organization_id"],
            user_id=grant["id"],
            grant_version=grant["version"],
            expires_at=expiry,
            **encrypted(token, context),
        )
    )
    session.execute(
        insert(audit_events).values(
            organization_id=grant["organization_id"],
            user_id=grant["id"],
            request_id=request_id,
            action="session.created",
            details={"workspace_id": workspace},
        )
    )
    session.commit()
    return opaque, min(ttl, 900)


def csrf_token(opaque):
    return hash_token("csrf:" + opaque)


def check_csrf(request, opaque):
    if request.headers.get("origin") != configuration().public_origin.rstrip(
        "/"
    ) or not hmac.compare_digest(request.headers.get("x-csrf-token", ""), csrf_token(opaque)):
        raise AppError(403, "E_CSRF", "Reload the page and retry from this application.")


def authenticate_session(session, request):
    configuration()
    opaque = request.cookies.get(SESSION_COOKIE, "")
    if not opaque or len(opaque) > 256:
        raise AppError(401, "E_UNAUTHORIZED", "Sign in through Contento.")
    row = (
        session.execute(
            select(user_sessions).where(user_sessions.c.token_hash == hash_token(opaque))
        )
        .mappings()
        .first()
    )
    if not row or row["revoked_at"] or row["expires_at"] <= cmd.now():
        raise AppError(401, "E_UNAUTHORIZED", "Session expired. Sign in again.")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_csrf(request, opaque)
    context = {
        "session": row["token_hash"],
        "organization": str(row["organization_id"]),
        "user": str(row["user_id"]),
    }
    user, workspace = identity(decrypted(row, context))  # Never cache membership.
    binding, grant = binding_and_grant(session, user, workspace)
    if (
        grant["id"] != row["user_id"]
        or grant["organization_id"] != row["organization_id"]
        or grant["version"] != row["grant_version"]
    ):
        raise AppError(401, "E_UNAUTHORIZED", "Session access changed. Sign in again.")
    request.state.csrf_token = csrf_token(opaque)
    return Principal(
        None,
        row["organization_id"],
        frozenset(grant["scopes"]),
        grant["id"],
        workspace,
        user,
        binding["name"],
    )


def logout(session, request):
    opaque = request.cookies.get(SESSION_COOKIE, "")
    if not opaque:
        return
    check_csrf(request, opaque)
    row = (
        session.execute(
            update(user_sessions)
            .where(
                user_sessions.c.token_hash == hash_token(opaque),
                user_sessions.c.revoked_at.is_(None),
            )
            .values(revoked_at=cmd.now())
            .returning(user_sessions)
        )
        .mappings()
        .first()
    )
    if row:
        session.execute(
            insert(audit_events).values(
                organization_id=row["organization_id"],
                user_id=row["user_id"],
                request_id=request.state.request_id,
                action="session.revoked",
                details={},
            )
        )
    session.commit()
