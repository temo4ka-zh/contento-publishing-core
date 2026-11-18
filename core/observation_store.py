"""Trusted report intake and current assessment; no collector or publisher here."""

import hashlib
import json
from datetime import UTC

from sqlalchemy import insert, select

from core import commands as cmd
from core.errors import AppError
from core.execution_observations import ExecutionBinding, ExecutionObservation, assess_observation
from core.resources import current_assignment
from core.schema import (
    api_keys,
    resources,
    social_accounts,
    workspace_bindings,
)
from core.schema import (
    execution_observation_records as reports,
)
from core.schema import (
    execution_sources as sources,
)
from core.secrets import require_reference

REPORT_SCOPES = frozenset({"observations:write"})
SOURCE_FIELDS = (
    "id",
    "organization_id",
    "name",
    "api_key_id",
    "kind",
    "mode",
    "version",
    "revoked_at",
    "created_at",
)


def key_problem(key, now):
    if key["revoked_at"] is not None or key["expires_at"] <= now:
        return "E_SOURCE_KEY_INACTIVE"
    if frozenset(key["scopes"]) != REPORT_SCOPES:
        return "E_SOURCE_KEY_SCOPE"
    return None


def source_result(row, status=200):
    return cmd.result({k: row[k] for k in SOURCE_FIELDS}, status)


def create_source(session, principal, body):
    org = principal.organization_id
    if (
        session.scalar(
            select(workspace_bindings.c.organization_id).where(
                workspace_bindings.c.organization_id == org
            )
        )
        is None
    ):
        raise AppError(
            409, "E_WORKSPACE_UNBOUND", "Bind the organization to a Contento workspace first."
        )
    key = cmd.get(session, api_keys, org, body.api_key_id)
    problem = key_problem(key, cmd.now())
    if problem:
        raise AppError(409, problem, "Use an active dedicated observation key for this workspace.")
    row = (
        session.execute(
            insert(sources).values(organization_id=org, **body.model_dump()).returning(sources)
        )
        .mappings()
        .one()
    )
    return source_result(row, 201)


def revoke_source(session, principal, identifier, body):
    row = cmd.get(session, sources, principal.organization_id, identifier)
    cmd.check_version(row, body.expected_version)
    if row["revoked_at"] is None:
        row = cmd.change(session, sources, row, revoked_at=cmd.now())
    return source_result(row)


def trusted_sender(session, principal, binding):
    """Run before HTTP replay lookup AND inside the mutation transaction."""
    denied = AppError(
        403,
        "E_OBSERVATION_SOURCE",
        "A registered active source key for this workspace is required.",
    )
    if principal.key_id is None or binding.organization_id != principal.organization_id:
        raise denied
    source = (
        session.execute(
            select(sources).where(
                sources.c.organization_id == principal.organization_id,
                sources.c.id == binding.executor_id,
                sources.c.api_key_id == principal.key_id,
            )
        )
        .mappings()
        .first()
    )
    if source is None or source["revoked_at"] is not None:
        raise denied
    key = cmd.get(session, api_keys, principal.organization_id, principal.key_id)
    if key_problem(key, cmd.now()):
        raise denied
    return source


def current_binding(session, org, account_id, source_id):
    assignment = current_assignment(session, org, account_id)
    if assignment is None:
        return None
    resource = cmd.get(session, resources, org, assignment["resource_id"])
    credential = (
        require_reference(session, org, resource["credential_ref_id"], "proxy_credentials")
        if resource["credential_ref_id"]
        else None
    )
    return ExecutionBinding(
        organization_id=org,
        account_id=account_id,
        executor_id=source_id,
        resource_id=resource["id"],
        assignment_id=assignment["id"],
        credential_ref_id=credential["id"] if credential else None,
        credential_version=credential["version"] if credential else None,
    )


def report_hash(body):
    normalized = body.model_copy(update={"observed_at": body.observed_at.astimezone(UTC)})
    return hashlib.sha256(
        json.dumps(
            normalized.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def receipt(row, status):
    data = {k: row[k] for k in ("id", "source_id", "account_id", "observed_at", "received_at")}
    data["observed_status"] = row["status"]
    return cmd.result(data, status)


def receive(session, principal, body):
    source = trusted_sender(session, principal, body.binding)
    org, binding = principal.organization_id, body.binding
    digest = report_hash(body)
    prior = (
        session.execute(
            select(reports).where(
                reports.c.organization_id == org, reports.c.id == body.observation_id
            )
        )
        .mappings()
        .first()
    )
    if prior:
        if prior["payload_hash"] != digest:
            raise AppError(
                409, "E_OBSERVATION_CONFLICT", "This observation ID already has a different report."
            )
        return receipt(prior, 200)
    cmd.get(session, social_accounts, org, binding.account_id, active=True)
    expected = current_binding(session, org, binding.account_id, source["id"])
    if expected is None or expected != binding:
        raise AppError(
            409,
            "E_OBSERVATION_BINDING",
            "The report does not match the current account resource binding.",
        )
    received_at = cmd.now()
    if body.observed_at > received_at:
        raise AppError(422, "E_OBSERVATION_TIME", "The observation time cannot be in the future.")
    row = (
        session.execute(
            insert(reports)
            .values(
                id=body.observation_id,
                organization_id=org,
                source_id=source["id"],
                account_id=binding.account_id,
                resource_id=binding.resource_id,
                assignment_id=binding.assignment_id,
                credential_ref_id=binding.credential_ref_id,
                credential_version=binding.credential_version,
                observed_at=body.observed_at,
                received_at=received_at,
                status=body.status,
                network=body.network.model_dump(mode="json") if body.network else None,
                container=body.container.model_dump(mode="json") if body.container else None,
                error_code=body.error_code,
                payload_hash=digest,
            )
            .returning(reports)
        )
        .mappings()
        .one()
    )
    return receipt(row, 201)


def report_model(row):
    if row is None:
        return None
    return ExecutionObservation(
        observation_id=row["id"],
        binding=ExecutionBinding(
            **{
                k: row[k]
                for k in (
                    "organization_id",
                    "account_id",
                    "resource_id",
                    "assignment_id",
                    "credential_ref_id",
                    "credential_version",
                )
            },
            executor_id=row["source_id"],
        ),
        source_kind="contento_container",
        observed_at=row["observed_at"],
        status=row["status"],
        network=row["network"],
        container=row["container"],
        error_code=row["error_code"],
    )


def read(session, principal, account_id, executor_id):
    org = principal.organization_id
    cmd.get(session, social_accounts, org, account_id)
    source = cmd.get(session, sources, org, executor_id)
    key = cmd.get(session, api_keys, org, source["api_key_id"])
    latest = (
        session.execute(
            select(reports)
            .where(
                reports.c.organization_id == org,
                reports.c.account_id == account_id,
                reports.c.source_id == executor_id,
            )
            .order_by(
                reports.c.observed_at.desc(),
                (reports.c.status == "error").desc(),
                reports.c.received_at.desc(),
                reports.c.id.desc(),
            )
            .limit(1)
        )
        .mappings()
        .first()
    )
    observation = report_model(latest)
    result = {
        "executor_id": executor_id,
        "source_mode": source["mode"],
        "usable": False,
        "expires_at": None,
        "observation": observation,
    }
    if source["revoked_at"] is not None:
        return {**result, "state": "source_revoked"}
    now = cmd.now()
    if key_problem(key, now):
        return {**result, "state": "untrusted_source"}
    try:
        expected = current_binding(session, org, account_id, source["id"])
    except AppError as exc:
        if exc.code not in {"E_SECRET_REVOKED", "E_SECRET_PURPOSE"}:
            raise
        return {**result, "state": "resource_unavailable"}
    assessment = assess_observation(
        observation, expected_binding=expected, authenticated_executor_id=source["id"], now=now
    )
    state = (
        "synthetic" if assessment.usable and source["mode"] == "synthetic" else assessment.status
    )
    return {
        **result,
        "state": state,
        "usable": state == "usable",
        "expires_at": assessment.expires_at,
    }
