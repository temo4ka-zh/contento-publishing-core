from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from api.contracts import BudgetPolicy, PolicyOut, ReservationOut, Reserve, Settle, UsageOut
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from core import budgets
from core.auth import Principal

router = APIRouter(tags=["budgets"])


@router.post("/v1/budgets/policies", response_model=PolicyOut)
def policy(
    body: BudgetPolicy,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("budgets:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "budget.policy_updated",
        lambda: budgets.set_policy(session, principal, body),
    )


@router.get("/v1/budgets/{policy_id}/usage", response_model=UsageOut)
def usage(
    policy_id: UUID,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("budgets:read"))],
):
    return budgets.get_usage(session, principal.organization_id, policy_id)


@router.post("/v1/budgets/reservations", status_code=201, response_model=ReservationOut)
def reserve(
    body: Reserve,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("budgets:use"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "budget.reserved",
        lambda: budgets.reserve(session, principal, body),
    )


@router.post("/v1/budgets/reservations/{reservation_id}/settle", response_model=ReservationOut)
def settle(
    reservation_id: UUID,
    body: Settle,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("budgets:use"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "budget.settled",
        lambda: budgets.settle(session, principal, reservation_id, body),
    )
