import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import boto3
import redis
from botocore.config import Config
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.staticfiles import StaticFiles

from api.contracts import IdentityOut
from api.dependencies import require_scope
from api.middleware import GatewayMiddleware
from api.openapi import install as install_openapi
from api.routes import (
    accounts,
    activity,
    auth,
    budgets,
    bulk,
    observations,
    personas,
    publishing,
    resources,
    secrets,
)
from core.auth import Principal
from core.config import settings
from core.db import make_engine
from core.errors import AppError

logger = logging.getLogger("gateway")


@asynccontextmanager
async def lifespan(app):
    app.state.engine = make_engine()
    yield
    app.state.engine.dispose()


app = FastAPI(
    title="Publishing Core Gateway",
    version="0.2.0",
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


@app.exception_handler(IntegrityError)
async def constraint_error(request, exc):
    # Never expose SQL, parameter values or constraint names containing user data.
    return error_response(
        request, 409, "E_DATA_CONFLICT", "Operation conflicts with existing data."
    )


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
                == "0010"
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


@app.get("/v1/whoami", tags=["foundation"], response_model=IdentityOut)
def whoami(
    request: Request, principal: Annotated[Principal, Depends(require_scope("identity:read"))]
):
    return {
        "organization_id": str(principal.organization_id),
        "key_id": str(principal.key_id) if principal.key_id else None,
        "user_id": principal.user_id,
        "contento_user_id": principal.contento_user_id,
        "workspace_id": principal.workspace_id,
        "workspace_name": principal.workspace_name,
        "auth_kind": "contento" if principal.user_id else "api_key",
        "csrf_token": getattr(request.state, "csrf_token", None),
        "scopes": sorted(principal.scopes),
    }


routers = (
    auth.router,
    personas.router,
    accounts.router,
    activity.router,
    resources.router,
    secrets.router,
    budgets.router,
    bulk.router,
    observations.router,
    publishing.router,
)
for router in routers:
    app.include_router(router)

install_openapi(app, routers)

# The Docker build packages the UI. Development uses Vite's same-origin API proxy.
web_dist = Path(__file__).resolve().parents[1] / "apps" / "web" / "dist"
if web_dist.is_dir():
    app.mount("/", StaticFiles(directory=web_dist, html=True), name="panel")
