from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select

from api.contracts import (
    AccountCreate,
    AccountEdit,
    AccountList,
    AccountOut,
    Command,
    ConfirmPersona,
    CookieReplace,
    HistoryOut,
    Lifecycle,
    NetworkCommand,
    NetworkOut,
    RegistrationEvent,
    RevisePersona,
    Transition,
)
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from core import account_states, accounts, persona_policy
from core import commands as cmd
from core.account_import import (
    AccountImport,
    account_metadata,
    account_query,
    import_payload_for_version,
    replace_cookies,
    replacement_payload,
    save_import,
)
from core.auth import Principal
from core.schema import account_events, personas, social_accounts

router = APIRouter(tags=["accounts"])
Read = Annotated[Principal, Depends(require_scope("accounts:read"))]


@router.post("/v1/accounts/import", status_code=201)
def import_accounts(
    body: AccountImport,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:import"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "accounts.imported",
        lambda: save_import(session, principal, body),
        fingerprint_version="import-v2",
        payload_for_version=lambda version: import_payload_for_version(body, version),
    )


@router.get("/v1/accounts/{account_id}", response_model=AccountOut)
def detail(account_id: UUID, session: Db, principal: Read):
    return accounts.read(session, principal.organization_id, account_id)


@router.get("/v1/accounts", response_model=AccountList)
def listing(
    session: Db,
    principal: Read,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    include_archived: bool = False,
    lifecycle_state: Lifecycle | None = None,
    anchor: bool | None = None,
    city: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
):
    query = account_query(principal.organization_id)
    if not include_archived:
        query = query.where(social_accounts.c.archived_at.is_(None))
    city_query = query.with_only_columns(personas.c.city).where(personas.c.city.is_not(None))
    if lifecycle_state:
        query = query.where(social_accounts.c.lifecycle_state == lifecycle_state)
    if anchor is not None:
        query = query.where((social_accounts.c.lifecycle_state == "active_anchor") == anchor)
    if city is not None:
        query = query.where(func.lower(personas.c.city) == city.strip().lower())
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.execute(
        query.order_by(social_accounts.c.id).limit(limit).offset(offset)
    ).mappings()
    return {
        "items": [account_metadata(row) for row in rows],
        "limit": limit,
        "offset": offset,
        "total": total,
        "cities": list(session.scalars(city_query.distinct().order_by(personas.c.city))),
    }


@router.get("/v1/accounts/{account_id}/history", response_model=HistoryOut)
def history(
    account_id: UUID,
    session: Db,
    principal: Read,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    cmd.get(session, social_accounts, principal.organization_id, account_id)
    rows = session.execute(
        select(account_events)
        .where(
            account_events.c.organization_id == principal.organization_id,
            account_events.c.account_id == account_id,
        )
        .order_by(account_events.c.created_at, account_events.c.id)
        .limit(limit)
        .offset(offset)
    ).mappings()
    return {"items": [dict(r) for r in rows], "limit": limit, "offset": offset}


@router.get("/v1/network", response_model=NetworkOut)
def network(session: Db, principal: Read):
    return account_states.network_status(session, principal.organization_id)


@router.post("/v1/network/activate", response_model=NetworkOut)
def activate(
    body: NetworkCommand,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:admin"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "network.activated",
        lambda: account_states.activate_network(session, principal, body),
    )


@router.post("/v1/accounts", status_code=201, response_model=AccountOut)
def create(
    body: AccountCreate,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "accounts.create",
        lambda: accounts.create(session, principal, body),
    )


@router.patch("/v1/accounts/{account_id}", status_code=200, response_model=AccountOut)
def edit(
    account_id: UUID,
    body: AccountEdit,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "accounts.edit",
        lambda: accounts.edit(session, principal, account_id, body),
    )


@router.post("/v1/accounts/{account_id}/archive", status_code=200, response_model=AccountOut)
def archive(
    account_id: UUID,
    body: Command,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "accounts.archive",
        lambda: accounts.archive(session, principal, account_id, body),
    )


@router.post(
    "/v1/accounts/{account_id}/confirm-persona", status_code=200, response_model=AccountOut
)
def confirm(
    account_id: UUID,
    body: ConfirmPersona,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:confirm"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "persona_policy.confirm",
        lambda: persona_policy.confirm(session, principal, account_id, body),
    )


@router.post("/v1/accounts/{account_id}/revise-persona", status_code=200, response_model=AccountOut)
def revise(
    account_id: UUID,
    body: RevisePersona,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:admin"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "persona_policy.revise",
        lambda: persona_policy.revise(session, principal, account_id, body),
    )


@router.post(
    "/v1/accounts/{account_id}/registration-events", status_code=200, response_model=AccountOut
)
def registration_event(
    account_id: UUID,
    body: RegistrationEvent,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:events"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "persona_policy.registration_event",
        lambda: persona_policy.registration_event(session, principal, account_id, body),
    )


@router.post("/v1/accounts/{account_id}/transitions", status_code=200, response_model=AccountOut)
def transition(
    account_id: UUID,
    body: Transition,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:transition"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "account_states.transition",
        lambda: account_states.transition(session, principal, account_id, body),
    )


@router.post("/v1/accounts/{account_id}/cookies", response_model=AccountOut)
def cookies(
    account_id: UUID,
    body: CookieReplace,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("secrets:admin"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "account.cookies_replaced",
        lambda: replace_cookies(session, principal, account_id, body),
        fingerprint_version="cookies-v2",
        payload_for_version=lambda version: replacement_payload(body, version),
    )
