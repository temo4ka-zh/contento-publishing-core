import hashlib
import json

from sqlalchemy import select

from core import accounts
from core import commands as cmd
from core.config import settings
from core.errors import AppError
from core.personas import IDENTITY_FIELDS
from core.schema import account_events, personas, social_accounts


def freeze(session, principal, account, body):
    org = principal.organization_id
    if not account["persona_id"]:
        raise AppError(409, "E_PERSONA_REQUIRED", "Bind a persona first.")
    if account["persona_confirmed_at"]:
        raise AppError(409, "E_PERSONA_CONFIRMED", "Persona was already confirmed.")
    persona = cmd.get(session, personas, org, account["persona_id"], active=True)
    cmd.check_version(persona, body.persona_expected_version)
    snapshot = {k: persona[k] for k in IDENTITY_FIELDS}
    snapshot.update(id=str(persona["id"]), version=persona["version"])
    if persona["locked_at"] is None:
        cmd.change(session, personas, persona, locked_at=cmd.now())
    cmd.event(
        session, principal, account["id"], "persona.confirmed", body.reason, {"snapshot": snapshot}
    )
    return {"persona_confirmed_at": cmd.now(), "persona_snapshot": snapshot}


def confirm(session, principal, identifier, body):
    account = cmd.get(session, social_accounts, principal.organization_id, identifier, active=True)
    cmd.check_version(account, body.expected_version)
    if not account["external_id"]:
        raise AppError(
            409, "E_REGISTRATION_REQUIRED", "Use a registration event for a new account."
        )
    cmd.change(session, social_accounts, account, **freeze(session, principal, account, body))
    return accounts.result(session, principal.organization_id, identifier)


def revise(session, principal, identifier, body):
    from core.account_states import guard_anchor_removal

    org = principal.organization_id
    account = cmd.get(session, social_accounts, org, identifier, active=True)
    cmd.check_version(account, body.expected_version)
    if account["lifecycle_state"] == "retire":
        raise AppError(409, "E_TRANSITION", "Create a replacement for a retired account.")
    guard_anchor_removal(session, org, account)
    accounts.ensure_no_pending_work(session, org, identifier)
    persona = cmd.get(session, personas, org, body.persona_id, active=True)
    cmd.check_version(persona, body.persona_expected_version)
    if persona["locked_at"] or body.persona_id == account["persona_id"]:
        raise AppError(409, "E_PERSONA_REVISION", "Bind a new, unconfirmed persona revision.")
    cmd.event(
        session,
        principal,
        identifier,
        "persona.revised",
        body.reason,
        {"previous_snapshot": account["persona_snapshot"], "new_persona_id": body.persona_id},
    )
    cmd.change(
        session,
        social_accounts,
        account,
        persona_id=body.persona_id,
        persona_confirmed_at=None,
        persona_snapshot=None,
        lifecycle_state="registering",
        status="disconnected",
        authorization_confirmed_at=None,
        last_incident_at=cmd.now(),
    )
    return accounts.result(session, org, identifier)


def registration_event(session, principal, identifier, body):
    if not settings().enable_simulation_events:
        raise AppError(403, "E_SIMULATION_DISABLED", "Simulation events are disabled.")
    org = principal.organization_id
    account = cmd.get(session, social_accounts, org, identifier, active=True)
    event_body = body.model_dump(
        mode="json", exclude={"expected_version", "persona_expected_version"}
    )
    digest = hashlib.sha256(
        json.dumps([str(identifier), event_body], sort_keys=True).encode()
    ).hexdigest()
    prior = (
        session.execute(
            select(account_events).where(
                account_events.c.organization_id == org,
                account_events.c.external_event_id == body.event_id,
            )
        )
        .mappings()
        .first()
    )
    if prior:
        if prior["event_hash"] != digest:
            raise AppError(
                409, "E_EVENT_CONFLICT", "Event identity was already used with different data."
            )
        return accounts.result(session, org, identifier)
    cmd.check_version(account, body.expected_version)
    if body.registered_at.tzinfo is None or body.registered_at > cmd.now():
        raise AppError(
            422, "E_EVENT_TIME", "Registration time must be timezone-aware and not in the future."
        )
    if account["lifecycle_state"] != "registering" or account["registered_at"] is not None:
        raise AppError(409, "E_REGISTRATION_STATE", "Account is not awaiting a registration event.")
    if account["external_id"] and account["external_id"] != body.external_id:
        raise AppError(409, "E_ACCOUNT_IDENTITY", "External account identity cannot change.")
    values = freeze(session, principal, account, body)
    cmd.change(
        session,
        social_accounts,
        account,
        external_id=body.external_id,
        registered_at=body.registered_at,
        **values,
    )
    cmd.event(
        session,
        principal,
        identifier,
        "registration.simulated",
        body.reason,
        {"source": body.source, "registered_at": body.registered_at},
        external_event_id=body.event_id,
        event_hash=digest,
    )
    return accounts.result(session, org, identifier)
