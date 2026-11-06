from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import select

from api.contracts import (
    Command,
    ConsistencyReport,
    NoteEdit,
    PersonaCreate,
    PersonaEdit,
    PersonaList,
    PersonaOut,
)
from api.dependencies import Db, IdempotencyKey, execute, require_scope
from core import commands as cmd
from core import personas as service
from core.auth import Principal
from core.persona_consistency import PersonaAttributes, consistency_report
from core.schema import personas

router = APIRouter(tags=["personas"])
Read = Annotated[Principal, Depends(require_scope("personas:read"))]
Write = Annotated[Principal, Depends(require_scope("personas:write"))]


@router.post("/v1/personas", status_code=201, response_model=PersonaOut)
def create(
    body: PersonaCreate,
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
        "persona.created",
        lambda: service.create(session, principal, body),
        payload_for_version=lambda _: body.model_dump(exclude_none=True),
    )


@router.get("/v1/personas", response_model=PersonaList)
def listing(
    session: Db,
    principal: Read,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    include_archived: bool = False,
):
    query = select(personas).where(personas.c.organization_id == principal.organization_id)
    if not include_archived:
        query = query.where(personas.c.archived_at.is_(None))
    rows = session.execute(
        query.order_by(personas.c.created_at, personas.c.id).limit(limit).offset(offset)
    ).mappings()
    return {"items": [dict(r) for r in rows], "limit": limit, "offset": offset}


@router.get("/v1/personas/{persona_id}", response_model=PersonaOut)
def detail(persona_id: UUID, session: Db, principal: Read):
    return dict(cmd.get(session, personas, principal.organization_id, persona_id))


@router.get("/v1/personas/{persona_id}/consistency", response_model=ConsistencyReport)
def consistency(persona_id: UUID, session: Db, principal: Read):
    return consistency_report(cmd.get(session, personas, principal.organization_id, persona_id))


@router.patch("/v1/personas/{persona_id}", response_model=PersonaOut)
def edit(
    persona_id: UUID,
    body: PersonaEdit,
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
        "persona.updated",
        lambda: service.edit(
            session,
            principal,
            persona_id,
            body.model_dump(exclude_unset=True, exclude={"expected_version"}),
            body.expected_version,
        ),
    )


@router.patch("/v1/personas/{persona_id}/notes", response_model=PersonaOut)
def notes(
    persona_id: UUID,
    body: NoteEdit,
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
        "persona.notes_updated",
        lambda: service.edit(
            session, principal, persona_id, {"notes": body.notes}, body.expected_version, notes=True
        ),
    )


@router.post("/v1/personas/{persona_id}/archive", response_model=PersonaOut)
def archive(
    persona_id: UUID,
    body: Command,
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
        "persona.archived",
        lambda: service.archive(session, principal, persona_id, body),
    )


@router.patch("/v1/personas/{persona_id}/attributes", response_model=PersonaOut)
def attributes(
    persona_id: UUID,
    body: PersonaAttributes,
    request: Request,
    session: Db,
    principal: Write,
    idempotency_key: IdempotencyKey = None,
    if_match: Annotated[int | None, Header(ge=1)] = None,
):
    values = body.model_dump(exclude_unset=True)
    payload = {**values, "_if_match": if_match} if if_match is not None else values
    return execute(
        request,
        session,
        principal,
        idempotency_key,
        body,
        "persona.attributes_updated",
        lambda: service.edit(session, principal, persona_id, values, if_match),
        payload_for_version=lambda _: payload,
    )
