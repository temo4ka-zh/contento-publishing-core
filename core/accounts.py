from sqlalchemy import insert, or_, select

from core import commands as cmd
from core.account_import import account_metadata, account_query
from core.errors import AppError
from core.schema import budget_entries, budget_policies, personas, publications, social_accounts


def read(session, org, identifier):
    row = (
        session.execute(account_query(org).where(social_accounts.c.id == identifier))
        .mappings()
        .first()
    )
    if row is None:
        raise AppError(404, "E_NOT_FOUND", "Account not found.")
    return account_metadata(row)


def result(session, org, identifier, status=200):
    return cmd.result(read(session, org, identifier), status)


def create(session, principal, body):
    org = principal.organization_id
    if body.persona_id:
        cmd.get(session, personas, org, body.persona_id, active=True)
    if body.replaces_account_id:
        original = cmd.get(session, social_accounts, org, body.replaces_account_id)
        if original["lifecycle_state"] != "retire":
            raise AppError(409, "E_REPLACEMENT_STATE", "Only a retired account can be replaced.")
    duplicates = []
    if body.external_id:
        duplicates.append(social_accounts.c.external_id == body.external_id)
    if body.login:
        duplicates.append(social_accounts.c.login == body.login)
    if duplicates and session.scalar(
        select(social_accounts.c.id).where(
            social_accounts.c.organization_id == org,
            social_accounts.c.platform == body.platform,
            or_(*duplicates),
        )
    ):
        raise AppError(409, "E_ACCOUNT_EXISTS", "Account already exists.")
    identifier = session.scalar(
        insert(social_accounts)
        .values(organization_id=org, **body.model_dump())
        .returning(social_accounts.c.id)
    )
    cmd.event(
        session,
        principal,
        identifier,
        "account.created",
        "Created local account record",
        {"replaces_account_id": body.replaces_account_id},
    )
    return result(session, org, identifier, 201)


def edit(session, principal, identifier, body):
    org = principal.organization_id
    row = cmd.get(session, social_accounts, org, identifier, active=True)
    cmd.check_version(row, body.expected_version)
    values = body.model_dump(exclude_unset=True, exclude={"expected_version"})
    if "persona_id" in values and values["persona_id"] != row["persona_id"]:
        if row["persona_confirmed_at"]:
            raise AppError(409, "E_PERSONA_LOCKED", "Use administrative persona revision.")
        if values["persona_id"]:
            cmd.get(session, personas, org, values["persona_id"], active=True)
    cmd.change(session, social_accounts, row, **values)
    return result(session, org, identifier)


def ensure_no_pending_work(session, org, identifier):
    pending = session.scalar(
        select(budget_entries.c.id)
        .join(budget_policies, budget_policies.c.id == budget_entries.c.policy_id)
        .where(
            budget_policies.c.organization_id == org,
            budget_policies.c.account_id == identifier,
            budget_entries.c.status.in_(["reserved", "unknown"]),
        )
        .limit(1)
    )
    scheduled = session.scalar(
        select(publications.c.id)
        .where(
            publications.c.organization_id == org,
            publications.c.account_id == identifier,
            publications.c.status.in_(["scheduled", "processing", "unknown"]),
        )
        .limit(1)
    )
    if pending or scheduled:
        raise AppError(409, "E_PENDING_WORK", "Resolve pending work before archiving or revising.")


def archive(session, principal, identifier, body):
    from sqlalchemy import update

    from core.account_states import guard_anchor_removal
    from core.schema import resource_assignments

    org = principal.organization_id
    row = cmd.get(session, social_accounts, org, identifier, active=True)
    cmd.check_version(row, body.expected_version)
    guard_anchor_removal(session, org, row)
    ensure_no_pending_work(session, org, identifier)
    cmd.change(session, social_accounts, row, archived_at=cmd.now(), status="disabled")
    session.execute(
        update(resource_assignments)
        .where(
            resource_assignments.c.organization_id == org,
            resource_assignments.c.account_id == identifier,
            resource_assignments.c.released_at.is_(None),
        )
        .values(released_at=cmd.now())
    )
    cmd.event(session, principal, identifier, "account.archived", body.reason)
    return result(session, org, identifier)
