"""Small transaction helpers shared by stage 1/A services."""

from datetime import UTC, datetime

from fastapi.encoders import jsonable_encoder
from sqlalchemy import insert, select, update

from core.errors import AppError
from core.schema import account_events


def now():
    return datetime.now(UTC)


def get(session, table, org, identifier, *, active=False):
    row = (
        session.execute(
            select(table).where(table.c.organization_id == org, table.c.id == identifier)
        )
        .mappings()
        .first()
    )
    if row is None:
        raise AppError(404, "E_NOT_FOUND", "Object not found.")
    if active and row.get("archived_at") is not None:
        raise AppError(409, "E_ARCHIVED", "Object is archived.")
    return row


def check_version(row, expected):
    if row["version"] != expected:
        raise AppError(409, "E_VERSION_CONFLICT", "Object changed; read the current version.")


def change(session, table, row, **values):
    values.update(version=row["version"] + 1, updated_at=now())
    return (
        session.execute(
            update(table)
            .where(table.c.organization_id == row["organization_id"], table.c.id == row["id"])
            .values(**values)
            .returning(table)
        )
        .mappings()
        .one()
    )


def result(row, status=200):
    return jsonable_encoder(dict(row)), status, row["id"]


def event(session, principal, account_id, kind, reason, details=None, **values):
    session.execute(
        insert(account_events).values(
            organization_id=principal.organization_id,
            account_id=account_id,
            actor_key_id=principal.key_id,
            actor_user_id=principal.user_id,
            kind=kind,
            reason=reason,
            details=jsonable_encoder(details or {}),
            **values,
        )
    )
