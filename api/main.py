import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal

import boto3
import redis
from botocore.config import Config
from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, text, update
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from api.middleware import GatewayMiddleware
from core.account_import import (
    AccountImport,
    account_metadata,
    account_query,
    cookie_cipher,
    import_payload,
    save_import,
)
from core.auth import Principal, authenticate
from core.config import settings
from core.db import make_engine
from core.errors import AppError
from core.idempotency import mutate_once
from core.persona_consistency import PersonaAttributes, consistency_report
from core.schema import personas, social_accounts

logger = logging.getLogger("gateway")


@asynccontextmanager
async def lifespan(app):
    app.state.engine = make_engine()
    yield
    app.state.engine.dispose()


app = FastAPI(
    title="Publishing Core Gateway",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if settings().enable_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings().enable_docs else None,
)
app.add_middleware(GatewayMiddleware)


def error_response(request, status, code, message):
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request.state.request_id}},
        status_code=status,
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )


@app.exception_handler(AppError)
async def app_error(request, exc):
    return error_response(request, exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic errors can embed raw inputs: never echo them to clients or logs.
    return error_response(request, 422, "E_VALIDATION", "Request does not match the schema.")


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return error_response(request, exc.status_code, "E_HTTP", str(exc.detail))


@app.exception_handler(Exception)
async def unexpected_error(request, exc):
    logger.error(
        "request_failed request_id=%s error_type=%s", request.state.request_id, type(exc).__name__
    )
    return error_response(request, 500, "E_INTERNAL", "Internal server error.")


def get_session(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


Db = Annotated[Session, Depends(get_session)]
bearer = HTTPBearer(auto_error=False)


def require_scope(scope):
    def dependency(
        session: Db, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
    ):
        principal = authenticate(session, credentials.credentials) if credentials else None
        if principal is None:
            raise AppError(401, "E_UNAUTHORIZED", "A valid API key is required.")
        if scope not in principal.scopes:
            raise AppError(403, "E_FORBIDDEN", "API key does not have the required scope.")
        return principal

    return dependency


@app.get("/health/live", tags=["operations"])
def live():
    return {"status": "ok"}


@app.get("/health/ready", tags=["operations"])
def ready(request: Request):
    config = settings()
    checks = {}
    try:
        with request.app.state.engine.connect() as connection:
            checks["postgres"] = (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0003"
            )
    except Exception:
        checks["postgres"] = False
    try:
        with redis.Redis.from_url(
            config.redis_url, socket_connect_timeout=2, socket_timeout=2
        ) as client:
            checks["redis"] = client.ping()
    except Exception:
        checks["redis"] = False
    try:
        client = boto3.client(
            "s3",
            endpoint_url=config.s3_endpoint,
            aws_access_key_id=config.s3_access_key.get_secret_value(),
            aws_secret_access_key=config.s3_secret_key.get_secret_value(),
            region_name="us-east-1",
            config=Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 0}),
        )
        client.head_bucket(Bucket=config.s3_bucket)
        checks["s3"] = True
    except Exception:
        checks["s3"] = False
    return JSONResponse(
        {"status": "ready" if all(checks.values()) else "not_ready", "checks": checks},
        status_code=200 if all(checks.values()) else 503,
    )


@app.get("/v1/whoami", tags=["foundation"])
def whoami(principal: Annotated[Principal, Depends(require_scope("identity:read"))]):
    return {
        "organization_id": str(principal.organization_id),
        "key_id": str(principal.key_id),
        "scopes": sorted(principal.scopes),
    }


class AccountMetadata(BaseModel):
    id: uuid.UUID
    platform: str
    external_id: str
    login: str | None
    display_name: str
    persona_id: uuid.UUID | None
    status: str
    created_at: datetime
    has_cookies: bool


@app.post("/v1/accounts/import", status_code=201, tags=["accounts"])
def import_accounts(
    body: AccountImport,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:import"))],
    idempotency_key: Annotated[str | None, Header()] = None,
):
    cipher, digest_key = cookie_cipher()
    response, status, replayed = mutate_once(
        session,
        principal,
        idempotency_key,
        request.method,
        request.url.path,
        import_payload(body, digest_key),
        request.state.request_id,
        "accounts.imported",
        lambda: save_import(session, principal, body, cipher),
    )
    return JSONResponse(
        response, status_code=status, headers={"Idempotency-Replayed": str(replayed).lower()}
    )


@app.get("/v1/accounts/{account_id}", tags=["accounts"], response_model=AccountMetadata)
def get_account(
    account_id: uuid.UUID,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:read"))],
):
    row = (
        session.execute(
            account_query(principal.organization_id).where(social_accounts.c.id == account_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        raise AppError(404, "E_NOT_FOUND", "Account not found.")
    return account_metadata(row)


@app.get("/v1/accounts", tags=["accounts"])
def list_accounts(
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:read"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    rows = session.execute(
        account_query(principal.organization_id)
        .order_by(social_accounts.c.id)
        .limit(limit)
        .offset(offset)
    ).mappings()
    return {"items": [account_metadata(row) for row in rows], "limit": limit, "offset": offset}


class PersonaInput(PersonaAttributes):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    is_virtual: bool = True


@app.post("/v1/personas", status_code=201, tags=["foundation-reference"])
def create_persona(
    body: PersonaInput,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("personas:write"))],
    idempotency_key: Annotated[str | None, Header()] = None,
):
    values = body.model_dump(exclude_none=True)

    def operation():
        identifier = uuid.uuid4()
        session.execute(
            insert(personas).values(
                id=identifier, organization_id=principal.organization_id, **values
            )
        )
        return {"id": str(identifier), **values}, 201, identifier

    response, status, replayed = mutate_once(
        session,
        principal,
        idempotency_key,
        request.method,
        request.url.path,
        values,
        request.state.request_id,
        "persona.created",
        operation,
    )
    return JSONResponse(
        response, status_code=status, headers={"Idempotency-Replayed": str(replayed).lower()}
    )


@app.get("/v1/personas", tags=["foundation-reference"])
def list_personas(
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("personas:read"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    rows = session.execute(
        select(personas)
        .where(personas.c.organization_id == principal.organization_id)
        .order_by(personas.c.created_at, personas.c.id)
        .limit(limit)
        .offset(offset)
    ).mappings()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


class ConsistencyWarning(BaseModel):
    code: str
    message: str


class ConsistencyReport(BaseModel):
    status: Literal["warning", "incomplete", "consistent"]
    warnings: list[ConsistencyWarning]
    unverified: list[str]


@app.get(
    "/v1/personas/{persona_id}/consistency", tags=["personas"], response_model=ConsistencyReport
)
def persona_consistency(
    persona_id: uuid.UUID,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("personas:read"))],
):
    persona = (
        session.execute(
            select(personas).where(
                personas.c.id == persona_id,
                personas.c.organization_id == principal.organization_id,
            )
        )
        .mappings()
        .first()
    )
    if persona is None:
        raise AppError(404, "E_NOT_FOUND", "Persona not found.")
    return consistency_report(persona)


@app.patch("/v1/personas/{persona_id}/attributes", tags=["personas"])
def update_persona_attributes(
    persona_id: uuid.UUID,
    body: PersonaAttributes,
    request: Request,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("personas:write"))],
    idempotency_key: Annotated[str | None, Header()] = None,
):
    values = body.model_dump(exclude_unset=True)
    if not values:
        raise AppError(422, "E_VALIDATION", "At least one attribute is required.")

    def operation():
        row = (
            session.execute(
                update(personas)
                .where(
                    personas.c.id == persona_id,
                    personas.c.organization_id == principal.organization_id,
                )
                .values(**values)
                .returning(personas)
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AppError(404, "E_NOT_FOUND", "Persona not found.")
        result = dict(row)
        result["id"] = str(result["id"])
        result["organization_id"] = str(result["organization_id"])
        result["created_at"] = result["created_at"].isoformat()
        return result, 200, persona_id

    response, status, replayed = mutate_once(
        session,
        principal,
        idempotency_key,
        request.method,
        request.url.path,
        values,
        request.state.request_id,
        "persona.attributes_updated",
        operation,
    )
    return JSONResponse(
        response, status_code=status, headers={"Idempotency-Replayed": str(replayed).lower()}
    )
