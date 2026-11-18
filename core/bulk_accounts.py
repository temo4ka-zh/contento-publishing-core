"""Preview and apply local transitions using exactly the individual domain command."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import insert, select, update

from core import account_states
from core import commands as cmd
from core.errors import AppError
from core.schema import bulk_previews, social_accounts


def run_items(session, principal, payload, *, applying=False, prior_errors=None, preview_id=None):
    results = []
    for item in payload["items"]:
        identifier = UUID(item["account_id"])
        result = {
            "account_id": item["account_id"],
            "before": None,
            "target": payload["target"],
            "outcome": "rejected",
            "error": None,
            "account": None,
        }
        savepoint = session.begin_nested()
        try:
            account = cmd.get(
                session, social_accounts, principal.organization_id, identifier, active=True
            )
            result["before"] = account["lifecycle_state"]
            if applying and item["account_id"] in prior_errors:
                failure = prior_errors[item["account_id"]]
                raise AppError(
                    409,
                    failure["code"],
                    failure["message"],
                )
            body = SimpleNamespace(
                expected_version=item["expected_version"],
                target=payload["target"],
                reason=payload["reason"],
            )
            data, _, _ = account_states.transition(session, principal, identifier, body)
            result.update(outcome="applied" if applying else "allowed", account=data)
            savepoint.commit()
        except AppError as error:
            savepoint.rollback()
            result["error"] = {"code": error.code, "message": error.message}
            if applying:
                # Never create a history entry against another tenant's account.
                owned = session.scalar(
                    select(social_accounts.c.id).where(
                        social_accounts.c.id == identifier,
                        social_accounts.c.organization_id == principal.organization_id,
                    )
                )
                if owned:
                    cmd.event(
                        session,
                        principal,
                        identifier,
                        "bulk.rejected",
                        payload["reason"],
                        {
                            "preview_id": str(preview_id),
                            "code": error.code,
                            "target": payload["target"],
                        },
                    )
        results.append(result)
    return results


def preview(session, principal, body):
    payload = body.model_dump(mode="json")
    simulation = session.begin_nested()
    try:
        results = run_items(session, principal, payload)
    finally:
        # Includes versions, incidents, network state and per-account history.
        simulation.rollback()
    expires_at = cmd.now() + timedelta(minutes=15)
    identifier = session.scalar(
        insert(bulk_previews)
        .values(
            organization_id=principal.organization_id,
            api_key_id=principal.key_id,
            user_id=principal.user_id,
            payload=payload,
            results=results,
            expires_at=expires_at,
        )
        .returning(bulk_previews.c.id)
    )
    return (
        jsonable_encoder(
            {
                "preview_id": identifier,
                "expires_at": expires_at,
                "can_apply": any(r["outcome"] == "allowed" for r in results),
                "items": results,
            }
        ),
        200,
        identifier,
    )


def apply(session, principal, body):
    row = cmd.get(session, bulk_previews, principal.organization_id, body.preview_id)
    if row["api_key_id"] != principal.key_id or row["user_id"] != principal.user_id:
        raise AppError(404, "E_NOT_FOUND", "Preview not found.")
    if row["consumed_at"]:
        raise AppError(409, "E_PREVIEW_USED", "Preview has already been applied.")
    if row["expires_at"] <= cmd.now():
        raise AppError(409, "E_PREVIEW_EXPIRED", "Create a new preview.")
    prior_errors = {
        r["account_id"]: r["error"] for r in row["results"] if r["outcome"] == "rejected"
    }
    results = run_items(
        session,
        principal,
        row["payload"],
        applying=True,
        prior_errors=prior_errors,
        preview_id=row["id"],
    )
    session.execute(
        update(bulk_previews).where(bulk_previews.c.id == row["id"]).values(consumed_at=cmd.now())
    )
    applied = sum(r["outcome"] == "applied" for r in results)
    return (
        {
            "preview_id": str(row["id"]),
            "items": results,
            "applied": applied,
            "rejected": len(results) - applied,
        },
        200,
        row["id"],
    )
