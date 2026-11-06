from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from api.contracts import Command, SecretCreate, SecretOut, SecretReplace
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from core import commands as cmd
from core import secrets
from core.auth import Principal
from core.schema import secret_references

router = APIRouter(tags=["secrets"])


@router.get("/v1/secrets/{secret_id}", response_model=SecretOut)
def detail(
    secret_id: UUID,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("secrets:read"))],
):
    return secrets.metadata(
        cmd.get(session, secret_references, principal.organization_id, secret_id)
    )


@router.post("/v1/secrets", status_code=201, response_model=SecretOut)
def create(
    body: SecretCreate,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("secrets:write"))],
    idempotency_key: IdempotencyKey = None,
):
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "secret.created",
        lambda: secrets.create(session, principal, body),
        fingerprint_version="secret-v2",
        payload_for_version=lambda version: secrets.secret_payload(body, version),
    )


@router.post("/v1/secrets/{secret_id}/replace", response_model=SecretOut)
def replace(
    secret_id: UUID,
    body: SecretReplace,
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
        "secret.replaced",
        lambda: secrets.replace_or_revoke(session, principal, secret_id, body),
        fingerprint_version="secret-v2",
        payload_for_version=lambda version: secrets.secret_payload(body, version),
    )


@router.post("/v1/secrets/{secret_id}/revoke", response_model=SecretOut)
def revoke(
    secret_id: UUID,
    body: Command,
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
        "secret.revoked",
        lambda: secrets.replace_or_revoke(session, principal, secret_id, body, revoke=True),
    )
