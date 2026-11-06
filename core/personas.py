from sqlalchemy import insert, select

from core import commands as cmd
from core.errors import AppError
from core.schema import personas, social_accounts

IDENTITY_FIELDS = (
    "name",
    "description",
    "is_virtual",
    "country",
    "city",
    "timezone",
    "locale",
    "asn",
    "network_country",
    "device_timezone",
    "device_locale",
)


def create(session, principal, body):
    row = (
        session.execute(
            insert(personas)
            .values(organization_id=principal.organization_id, **body.model_dump())
            .returning(personas)
        )
        .mappings()
        .one()
    )
    return cmd.result(row, 201)


def edit(session, principal, identifier, values, expected=None, *, notes=False):
    row = cmd.get(session, personas, principal.organization_id, identifier, active=True)
    if expected is not None:
        cmd.check_version(row, expected)
    if row["locked_at"] is not None and not notes:
        raise AppError(
            409, "E_PERSONA_LOCKED", "Confirmed persona is immutable; create a revision."
        )
    if not values:
        raise AppError(422, "E_VALIDATION", "At least one change is required.")
    return cmd.result(cmd.change(session, personas, row, **values))


def archive(session, principal, identifier, body):
    row = cmd.get(session, personas, principal.organization_id, identifier, active=True)
    cmd.check_version(row, body.expected_version)
    if session.scalar(
        select(social_accounts.c.id)
        .where(
            social_accounts.c.organization_id == principal.organization_id,
            social_accounts.c.persona_id == identifier,
            social_accounts.c.archived_at.is_(None),
        )
        .limit(1)
    ):
        raise AppError(409, "E_PERSONA_IN_USE", "Archive or revise linked accounts first.")
    return cmd.result(cmd.change(session, personas, row, archived_at=cmd.now()))
