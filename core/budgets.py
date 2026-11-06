"""Transactional rolling 24-hour budgets; unresolved outcomes keep their reservation."""

from datetime import timedelta

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, insert, select

from core import commands as cmd
from core.errors import AppError
from core.schema import budget_entries, budget_policies, social_accounts


def public(row):
    return {k: v for k, v in row.items() if k != "organization_id"}


def usage(session, org, policy):
    instant = cmd.now()
    window = instant - timedelta(hours=24)
    held, committed = session.execute(
        select(
            func.coalesce(
                func.sum(budget_entries.c.units).filter(
                    budget_entries.c.status.in_(["reserved", "unknown"])
                ),
                0,
            ),
            func.coalesce(
                func.sum(budget_entries.c.units).filter(
                    (budget_entries.c.status == "committed")
                    & (budget_entries.c.committed_at > window)
                ),
                0,
            ),
        ).where(budget_entries.c.organization_id == org, budget_entries.c.policy_id == policy["id"])
    ).one()
    return {
        "policy": public(policy),
        "held": held,
        "committed": committed,
        "available": max(0, policy["limit"] - held - committed),
        "window_started_at": window,
        "as_of": instant,
    }


def set_policy(session, principal, body):
    org = principal.organization_id
    account = cmd.get(session, social_accounts, org, body.account_id, active=True)
    if account["lifecycle_state"] == "retire":
        raise AppError(409, "E_TRANSITION", "A retired account cannot receive budget policies.")
    row = (
        session.execute(
            select(budget_policies).where(
                budget_policies.c.organization_id == org,
                budget_policies.c.account_id == body.account_id,
                budget_policies.c.operation == body.operation,
                budget_policies.c.channel == body.channel,
            )
        )
        .mappings()
        .first()
    )
    if row:
        cmd.check_version(row, body.expected_version)
        used = usage(session, org, row)
        if body.limit < used["held"] + used["committed"]:
            raise AppError(409, "E_BUDGET_IN_USE", "Limit cannot be lower than existing usage.")
        row = cmd.change(session, budget_policies, row, limit=body.limit)
    else:
        if body.expected_version != 0:
            raise AppError(409, "E_VERSION_CONFLICT", "New policy requires expected_version=0.")
        row = (
            session.execute(
                insert(budget_policies)
                .values(organization_id=org, **body.model_dump(exclude={"expected_version"}))
                .returning(budget_policies)
            )
            .mappings()
            .one()
        )
    return cmd.result(public(row))


def reserve(session, principal, body):
    org = principal.organization_id
    prior = (
        session.execute(
            select(budget_entries).where(
                budget_entries.c.organization_id == org,
                budget_entries.c.operation_key == body.operation_key,
            )
        )
        .mappings()
        .first()
    )
    if prior:
        if prior["policy_id"] != body.policy_id or prior["units"] != body.units:
            raise AppError(
                409, "E_OPERATION_CONFLICT", "Operation key already used with different data."
            )
        return cmd.result(public(prior), 201)
    policy = cmd.get(session, budget_policies, org, body.policy_id)
    account = cmd.get(session, social_accounts, org, policy["account_id"], active=True)
    if account["lifecycle_state"] == "retire":
        raise AppError(409, "E_TRANSITION", "Cannot reserve for a retired account.")
    # 'test' can run on drafts. Real-operation accounting needs eligible metadata,
    # and still does not grant external execution or prove platform authorization.
    if policy["operation"] != "test":
        from core.resources import require_assignment

        if not account["persona_confirmed_at"] or account["lifecycle_state"] not in {
            "active",
            "active_anchor",
        }:
            raise AppError(
                409, "E_ACCOUNT_NOT_READY", "Account is not eligible for this operation."
            )
        require_assignment(session, org, account["id"])
    if usage(session, org, policy)["available"] < body.units:
        raise AppError(
            409, "E_BUDGET_EXHAUSTED", "Insufficient budget in the rolling 24-hour window."
        )
    row = (
        session.execute(
            insert(budget_entries)
            .values(organization_id=org, **body.model_dump())
            .returning(budget_entries)
        )
        .mappings()
        .one()
    )
    return cmd.result(public(row), 201)


def settle(session, principal, identifier, body):
    row = cmd.get(session, budget_entries, principal.organization_id, identifier)
    cmd.check_version(row, body.expected_version)
    if row["status"] in {"committed", "released"}:
        raise AppError(409, "E_RESERVATION_FINAL", "A settled reservation cannot change outcome.")
    row = cmd.change(
        session,
        budget_entries,
        row,
        status=body.result,
        committed_at=cmd.now() if body.result == "committed" else None,
    )
    return cmd.result(public(row))


def get_usage(session, org, identifier):
    return jsonable_encoder(usage(session, org, cmd.get(session, budget_policies, org, identifier)))
