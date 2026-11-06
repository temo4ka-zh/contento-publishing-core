"""Proxy metadata registry, exclusive ownership and assignment; no network execution."""

from sqlalchemy import insert, select, update

from core import accounts
from core import commands as cmd
from core.errors import AppError
from core.schema import resource_assignments, resources, social_accounts
from core.secrets import require_reference


def create(session, principal, body):
    if body.credential_ref_id:
        require_reference(
            session, principal.organization_id, body.credential_ref_id, "proxy_credentials"
        )
    row = (
        session.execute(
            insert(resources)
            .values(organization_id=principal.organization_id, **body.model_dump())
            .returning(resources)
        )
        .mappings()
        .one()
    )
    return cmd.result(row, 201)


def current_assignment(session, org, account_id):
    return (
        session.execute(
            select(resource_assignments).where(
                resource_assignments.c.organization_id == org,
                resource_assignments.c.account_id == account_id,
                resource_assignments.c.released_at.is_(None),
            )
        )
        .mappings()
        .first()
    )


def require_assignment(session, org, account_id):
    assignment = current_assignment(session, org, account_id)
    if assignment is None:
        raise AppError(409, "E_RESOURCE_REQUIRED", "Assign a network resource first.")
    resource = cmd.get(session, resources, org, assignment["resource_id"])
    if resource["credential_ref_id"]:
        require_reference(session, org, resource["credential_ref_id"], "proxy_credentials")
    return resource


def assign(session, principal, identifier, body, *, replace=False):
    from core.account_states import incident

    org = principal.organization_id
    account = cmd.get(session, social_accounts, org, identifier, active=True)
    cmd.check_version(account, body.expected_version)
    if account["lifecycle_state"] == "retire":
        raise AppError(409, "E_TRANSITION", "A retired account cannot receive resources.")
    resource = cmd.get(session, resources, org, body.resource_id)
    if resource["credential_ref_id"]:
        require_reference(session, org, resource["credential_ref_id"], "proxy_credentials")
    if resource["owner_account_id"] not in (None, identifier):
        raise AppError(409, "E_RESOURCE_OWNED", "Resource belongs to another account.")
    old = current_assignment(session, org, identifier)
    if (old is None and replace) or (old is not None and not replace):
        raise AppError(
            409, "E_RESOURCE_ASSIGNMENT", "Use the appropriate assignment or replacement command."
        )
    if old and old["resource_id"] == body.resource_id:
        raise AppError(409, "E_RESOURCE_ASSIGNMENT", "Resource is already assigned.")
    if old:
        session.execute(
            update(resource_assignments)
            .where(resource_assignments.c.id == old["id"])
            .values(released_at=cmd.now())
        )
    session.execute(
        update(resources)
        .where(resources.c.id == body.resource_id)
        .values(owner_account_id=identifier)
    )
    session.execute(
        insert(resource_assignments).values(
            organization_id=org, account_id=identifier, resource_id=body.resource_id
        )
    )
    details = {
        "resource_id": body.resource_id,
        "previous_resource_id": old["resource_id"] if old else None,
    }
    if replace:
        incident(session, principal, account, "resource.replaced", body.reason)
    else:
        cmd.change(session, social_accounts, account)
    cmd.event(session, principal, identifier, "resource.assigned", body.reason, details)
    return accounts.result(session, org, identifier)
