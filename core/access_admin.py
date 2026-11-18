"""Operator-only workspace provisioning and explicit user grants."""

import uuid

from sqlalchemy import insert, select, update

from core import commands as cmd
from core.auth import SCOPES
from core.contento_auth import configuration
from core.errors import AppError
from core.schema import audit_events, organizations, user_grants, user_sessions, workspace_bindings


def validate_identifier(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 200
        or value != value.strip()
    ):
        raise AppError(
            422, "E_VALIDATION", "Expected a non-empty stable identifier (max 200 characters)."
        )


def audit(session, org, action, entity, details):
    session.execute(
        insert(audit_events).values(
            organization_id=org,
            request_id=str(uuid.uuid4()),
            action=action,
            entity_id=entity,
            details={"actor": "operator_cli", **details},
        )
    )


def create_workspace(session, workspace_id, name):
    validate_identifier(workspace_id)
    validate_identifier(name)
    if session.scalar(
        select(workspace_bindings.c.organization_id).where(
            workspace_bindings.c.workspace_id == workspace_id
        )
    ):
        raise AppError(409, "E_WORKSPACE_BOUND", "Workspace is already bound.")
    org = uuid.uuid4()
    session.execute(insert(organizations).values(id=org, name=name))
    session.execute(
        insert(workspace_bindings).values(
            organization_id=org,
            workspace_id=workspace_id,
            issuer=configuration().contento_issuer.rstrip("/"),
            name=name,
        )
    )
    audit(session, org, "workspace.bound", org, {"workspace_id": workspace_id})
    return org


def grant_user(session, workspace_id, contento_user_id, scopes):
    validate_identifier(contento_user_id)
    if (
        not scopes
        or set(scopes) - SCOPES
        or not {"identity:read", "accounts:read"}.issubset(scopes)
    ):
        raise AppError(
            422,
            "E_SCOPES",
            "Explicit scopes including identity:read and accounts:read are required.",
        )
    binding = (
        session.execute(
            select(workspace_bindings)
            .where(workspace_bindings.c.workspace_id == workspace_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if not binding:
        raise AppError(404, "E_NOT_FOUND", "Bind the workspace first.")
    org = binding["organization_id"]
    row = (
        session.execute(
            select(user_grants)
            .where(
                user_grants.c.organization_id == org,
                user_grants.c.contento_user_id == contento_user_id,
            )
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if row:
        identifier = row["id"]
        session.execute(
            update(user_grants)
            .where(user_grants.c.id == identifier)
            .values(scopes=sorted(set(scopes)), revoked_at=None, version=row["version"] + 1)
        )
        session.execute(
            update(user_sessions)
            .where(user_sessions.c.user_id == identifier)
            .values(revoked_at=cmd.now())
        )
    else:
        identifier = uuid.uuid4()
        session.execute(
            insert(user_grants).values(
                id=identifier,
                organization_id=org,
                contento_user_id=contento_user_id,
                scopes=sorted(set(scopes)),
            )
        )
    audit(
        session,
        org,
        "user.granted",
        identifier,
        {"contento_user_id": contento_user_id, "scopes": sorted(set(scopes))},
    )
    return identifier


def revoke_user(session, identifier):
    row = (
        session.execute(select(user_grants).where(user_grants.c.id == identifier).with_for_update())
        .mappings()
        .first()
    )
    if not row:
        raise AppError(404, "E_NOT_FOUND", "Grant not found.")
    session.execute(
        update(user_grants)
        .where(user_grants.c.id == identifier)
        .values(revoked_at=cmd.now(), version=row["version"] + 1)
    )
    session.execute(
        update(user_sessions)
        .where(user_sessions.c.user_id == identifier)
        .values(revoked_at=cmd.now())
    )
    audit(session, row["organization_id"], "user.revoked", identifier, {})
