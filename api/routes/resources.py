from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from api.contracts import AccountOut, ResourceAssign, ResourceCreate, ResourceList, ResourceOut
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from core import resources as service
from core.auth import Principal
from core.schema import resources

router = APIRouter(tags=["resources"])


@router.post("/v1/resources", status_code=201, response_model=ResourceOut)
def create(
    body: ResourceCreate,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("resources:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "resource.created",
        lambda: service.create(session, principal, body),
    )


@router.get("/v1/resources", response_model=ResourceList)
def listing(
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("resources:read"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    rows = session.execute(
        select(resources)
        .where(resources.c.organization_id == principal.organization_id)
        .order_by(resources.c.created_at, resources.c.id)
        .limit(limit)
        .offset(offset)
    ).mappings()
    return {"items": [dict(r) for r in rows], "limit": limit, "offset": offset}


@router.post("/v1/accounts/{account_id}/resource", response_model=AccountOut)
def assign(
    account_id: UUID,
    body: ResourceAssign,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("resources:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "resource.assigned",
        lambda: service.assign(session, principal, account_id, body),
    )


@router.post("/v1/accounts/{account_id}/replace-resource", response_model=AccountOut)
def replace(
    account_id: UUID,
    body: ResourceAssign,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("resources:admin"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "resource.replaced",
        lambda: service.assign(session, principal, account_id, body, replace=True),
    )
