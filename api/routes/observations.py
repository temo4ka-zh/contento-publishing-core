"""Workspace-scoped trusted observations, separate from publication admission."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from api.contracts import Command
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from api.observation_contracts import (
    ObservationReadout,
    ObservationReceipt,
    SourceCreate,
    SourceList,
    SourceOut,
)
from core import observation_store as service
from core.auth import Principal
from core.execution_observations import ExecutionObservation
from core.schema import execution_sources

router = APIRouter(tags=["execution-observations"])
Admin = Annotated[Principal, Depends(require_scope("observations:admin"))]
Reader = Annotated[Principal, Depends(require_scope("observations:read"))]
Writer = Annotated[Principal, Depends(require_scope("observations:write"))]


@router.post("/v1/execution-sources", status_code=201, response_model=SourceOut)
def create_source(
    body: SourceCreate,
    request: Request,
    session: Db,
    principal: Admin,
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "observation_source.created",
        lambda: service.create_source(session, principal, body),
    )


@router.get("/v1/execution-sources", response_model=SourceList)
def list_sources(
    session: Db,
    principal: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    rows = session.execute(
        select(execution_sources)
        .where(execution_sources.c.organization_id == principal.organization_id)
        .order_by(execution_sources.c.created_at, execution_sources.c.id)
        .limit(limit)
        .offset(offset)
    ).mappings()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.post("/v1/execution-sources/{source_id}/revoke", response_model=SourceOut)
def revoke_source(
    source_id: UUID,
    body: Command,
    request: Request,
    session: Db,
    principal: Admin,
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "observation_source.revoked",
        lambda: service.revoke_source(session, principal, source_id, body),
    )


@router.post(
    "/v1/execution-observations",
    status_code=201,
    response_model=ObservationReceipt,
    responses={200: {"model": ObservationReceipt, "description": "Already stored observation"}},
)
def receive_observation(
    body: ExecutionObservation,
    request: Request,
    session: Db,
    principal: Writer,
    idempotency_key: IdempotencyKey = None,
):
    # A cached receipt is not a grant; still reject revoked senders before replay lookup.
    service.trusted_sender(session, principal, body.binding)
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "observation.received",
        lambda: service.receive(session, principal, body),
        audit_details=lambda result: {
            "account_id": result["account_id"],
            "source_id": result["source_id"],
        },
    )


@router.get("/v1/accounts/{account_id}/execution-observation", response_model=ObservationReadout)
def read_observation(
    account_id: UUID,
    executor_id: UUID,
    session: Db,
    principal: Reader,
):
    return service.read(session, principal, account_id, executor_id)
