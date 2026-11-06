from typing import Annotated

from fastapi import APIRouter, Depends, Request

from api.contracts import BulkApply, BulkApplyOut, BulkPreview, BulkPreviewOut
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from core import bulk_accounts
from core.auth import Principal

router = APIRouter(tags=["bulk accounts"], dependencies=[Depends(require_scope("accounts:read"))])
Write = Annotated[Principal, Depends(require_scope("accounts:transition"))]


@router.post("/v1/accounts/bulk/preview", response_model=BulkPreviewOut)
def preview(
    body: BulkPreview,
    request: Request,
    session: Db,
    principal: Write,
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "bulk.previewed",
        lambda: bulk_accounts.preview(session, principal, body),
    )


@router.post("/v1/accounts/bulk/apply", response_model=BulkApplyOut)
def apply(
    body: BulkApply,
    request: Request,
    session: Db,
    principal: Write,
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "bulk.applied",
        lambda: bulk_accounts.apply(session, principal, body),
        audit_details=lambda result: {
            "preview_id": result["preview_id"],
            "applied": result["applied"],
            "rejections": [
                {"account_id": r["account_id"], "code": r["error"]["code"]}
                for r in result["items"]
                if r["outcome"] == "rejected"
            ],
        },
    )
