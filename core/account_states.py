"""Local lifecycle policy. Transitions do not authorize or execute platform actions."""

from datetime import timedelta

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, insert, select, update

from core import accounts
from core import commands as cmd
from core.errors import AppError
from core.schema import networks, social_accounts

TRANSITIONS = {
    "registering": {"warmup", "retire"},
    "warmup": {"active", "quarantine", "retire"},
    "active": {"active_anchor", "quarantine", "retire"},
    "active_anchor": {"active", "quarantine", "retire"},
    "quarantine": {"reanimate", "retire"},
    "reanimate": {"warmup", "quarantine", "retire"},
    "retire": set(),
}


def anchor_count(session, org):
    return session.scalar(
        select(func.count())
        .select_from(social_accounts)
        .where(
            social_accounts.c.organization_id == org,
            social_accounts.c.archived_at.is_(None),
            social_accounts.c.lifecycle_state == "active_anchor",
        )
    )


def network_row(session, org):
    return (
        session.execute(select(networks).where(networks.c.organization_id == org))
        .mappings()
        .first()
    )


def network_status(session, org):
    row = network_row(session, org)
    return {
        "status": row["status"] if row else "draft",
        "version": row["version"] if row else 0,
        "activated_at": row["activated_at"] if row else None,
        "active_anchors": anchor_count(session, org),
    }


def guard_anchor_removal(session, org, account):
    network = network_row(session, org)
    if (
        network
        and network["status"] != "draft"
        and account["lifecycle_state"] == "active_anchor"
        and anchor_count(session, org) <= 4
    ):
        raise AppError(
            409, "E_ANCHOR_MINIMUM", "An activated network requires at least four anchors."
        )


def activate_network(session, principal, body):
    org = principal.organization_id
    row = network_row(session, org)
    version = row["version"] if row else 0
    if body.expected_version != version:
        raise AppError(409, "E_VERSION_CONFLICT", "Network changed; read its current version.")
    if anchor_count(session, org) < 4:
        raise AppError(
            409, "E_ANCHOR_MINIMUM", "At least four anchors are required to activate the network."
        )
    if row:
        if row["status"] == "active":
            raise AppError(409, "E_NETWORK_STATE", "Network is already active.")
        session.execute(
            update(networks)
            .where(networks.c.organization_id == org)
            .values(
                status="active",
                version=version + 1,
                updated_at=cmd.now(),
                activated_at=row["activated_at"] or cmd.now(),
            )
        )
    else:
        session.execute(
            insert(networks).values(organization_id=org, status="active", activated_at=cmd.now())
        )
    return jsonable_encoder(network_status(session, org)), 200, org


def incident(session, principal, account, kind, reason):
    target = (
        account["lifecycle_state"]
        if account["lifecycle_state"] in {"registering", "retire"}
        else "quarantine"
    )
    cmd.change(
        session,
        social_accounts,
        account,
        last_incident_at=cmd.now(),
        lifecycle_state=target,
        status="needs_attention",
        authorization_confirmed_at=None,
    )
    cmd.event(
        session,
        principal,
        account["id"],
        kind,
        reason,
        {"from": account["lifecycle_state"], "to": target, "incident": True},
    )
    org = principal.organization_id
    network = network_row(session, org)
    if network and network["status"] == "active" and anchor_count(session, org) < 4:
        session.execute(
            update(networks)
            .where(networks.c.organization_id == org)
            .values(status="degraded", version=network["version"] + 1, updated_at=cmd.now())
        )


def transition(session, principal, identifier, body):
    from core.resources import require_assignment

    org = principal.organization_id
    account = cmd.get(session, social_accounts, org, identifier, active=True)
    cmd.check_version(account, body.expected_version)
    target = body.target
    if target not in TRANSITIONS[account["lifecycle_state"]]:
        raise AppError(409, "E_TRANSITION", "Transition is not allowed from the current state.")
    if target == "quarantine":
        incident(session, principal, account, "state.quarantine", body.reason)
        return accounts.result(session, org, identifier)
    if target != "active_anchor":
        guard_anchor_removal(session, org, account)
    if target in {"warmup", "active", "active_anchor"}:
        if not account["persona_confirmed_at"]:
            raise AppError(409, "E_PERSONA_UNCONFIRMED", "Confirm the bound persona first.")
        require_assignment(session, org, identifier)
    if target == "active_anchor":
        if "accounts:admin" not in principal.scopes:
            raise AppError(403, "E_FORBIDDEN", "Anchor promotion requires accounts:admin.")
        reference = max(
            x
            for x in (account["persona_confirmed_at"], account["last_incident_at"])
            if x is not None
        )
        if cmd.now() < reference + timedelta(days=21):
            raise AppError(
                409,
                "E_ANCHOR_AGE",
                "21 incident-free days are required after persona confirmation.",
            )
    changes = {"lifecycle_state": target}
    if target == "retire":
        accounts.ensure_no_pending_work(session, org, identifier)
        changes.update(status="disabled", authorization_confirmed_at=None)
    cmd.change(session, social_accounts, account, **changes)
    cmd.event(
        session,
        principal,
        identifier,
        "state.transitioned",
        body.reason,
        {"from": account["lifecycle_state"], "to": target},
    )
    return accounts.result(session, org, identifier)
