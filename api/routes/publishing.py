"""Stage 0 fail-closed contract scaffolds. Real handlers belong to stages 4.3–4.7."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request

from api.dependencies import Db, IdempotencyKey, require_scope
from api.publication_contracts import (
    AdmissionReceipt,
    AdmissionRequest,
    AdmissionRevoke,
    DispatchCheck,
    PublicationResultEvent,
    ResultReceipt,
)
from core.auth import Principal
from core.errors import AppError

router = APIRouter(prefix="/v1/integrations/contento", tags=["publication-contract-scaffolds"])
Admit = Annotated[Principal, Depends(require_scope("publishing:admit"))]
Admin = Annotated[Principal, Depends(require_scope("publishing:admin"))]
Read = Annotated[Principal, Depends(require_scope("publishing:read"))]
CONTRACT_ONLY = {"x-implementation-status": "contract-only", "x-real-effects": False}


def unavailable():
    raise AppError(
        503,
        "E_INTEGRATION_NOT_READY",
        "Stage 0 contract only; publication integration is not enabled.",
    )


@router.post(
    "/admissions", status_code=201, response_model=AdmissionReceipt, openapi_extra=CONTRACT_ONLY
)
def reserve_publication(
    body: AdmissionRequest,
    request: Request,
    session: Db,
    principal: Admit,
    idempotency_key: IdempotencyKey = None,
):
    unavailable()


@router.post(
    "/admissions/{id}/dispatch", response_model=AdmissionReceipt, openapi_extra=CONTRACT_ONLY
)
def check_dispatch(
    id: UUID,
    body: DispatchCheck,
    request: Request,
    session: Db,
    principal: Admit,
    idempotency_key: IdempotencyKey = None,
):
    unavailable()


@router.post(
    "/admissions/{id}/revoke", response_model=AdmissionReceipt, openapi_extra=CONTRACT_ONLY
)
def revoke_publication(
    id: UUID,
    body: AdmissionRevoke,
    request: Request,
    session: Db,
    principal: Admin,
    idempotency_key: IdempotencyKey = None,
):
    unavailable()


@router.get("/admissions/{id}", response_model=AdmissionReceipt, openapi_extra=CONTRACT_ONLY)
def read_admission(id: UUID, session: Db, principal: Read):
    unavailable()


@router.post(
    "/results",
    response_model=ResultReceipt,
    openapi_extra={**CONTRACT_ONLY, "x-authentication": "workspace-result-hmac-v1"},
)
def receive_publication_result(
    body: PublicationResultEvent,
    x_contento_key_id: Annotated[UUID, Header()],
    x_contento_sent_at: Annotated[str, Header(pattern=r"^(0|[1-9][0-9]{0,11})$")],
    x_contento_signature: Annotated[str, Header(pattern=r"^v1=[a-f0-9]{64}$")],
    idempotency_key: IdempotencyKey = None,
):
    unavailable()
