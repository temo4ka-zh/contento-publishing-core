"""Browser-only OAuth endpoints; no Contento tokens reach the browser."""

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse, RedirectResponse

from api.contracts import AuthConfigOut, LogoutOut
from api.dependencies import Db
from core import contento_auth as service
from core.config import settings
from core.errors import AppError

router = APIRouter(tags=["authentication"])


def cookie(response, name, value, ttl):
    response.set_cookie(
        name,
        value,
        max_age=ttl,
        httponly=True,
        secure=settings().public_origin.startswith("https://"),
        samesite="lax",
        path="/",
    )


@router.get("/auth/config", response_model=AuthConfigOut)
def config():
    return {
        "sso_enabled": settings().contento_sso_enabled,
        "service_login_enabled": settings().service_login_enabled,
    }


@router.get("/auth/contento/login", status_code=302, response_class=RedirectResponse)
def login(request: Request, session: Db):
    # Login throttling is shared across workers. Only caller IP is used, never forwarded headers.
    import redis

    from core.auth import hash_token

    service.configuration()
    try:
        with redis.Redis.from_url(
            settings().redis_url, socket_timeout=2, socket_connect_timeout=2
        ) as cache:
            key = "sso-login:" + hash_token(request.client.host if request.client else "unknown")
            count = cache.eval(
                "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],60) end; return n",
                1,
                key,
            )
            if count > 30:
                raise AppError(429, "E_LOGIN_RATE", "Too many sign-in attempts. Retry later.")
    except redis.RedisError:
        raise AppError(503, "E_LOGIN_UNAVAILABLE", "Sign-in is temporarily unavailable.") from None
    url, browser = service.begin_login(session)
    response = RedirectResponse(url, status_code=302)
    cookie(response, service.FLOW_COOKIE, browser, 600)
    return response


@router.get(
    "/auth/contento/callback",
    status_code=303,
    response_class=RedirectResponse,
    openapi_extra={
        "parameters": [
            {
                "name": name,
                "in": "query",
                "required": False,
                "schema": {"type": "string", "maxLength": 256},
            }
            for name in ("state", "iss", "code", "error")
        ]
    },
)
def callback(request: Request, session: Db):
    query = request.query_params
    try:
        if len(query.multi_items()) != len(query):
            raise AppError(401, "E_OAUTH_STATE", "Duplicate OAuth parameters.")
        opaque, ttl = service.finish_login(
            session,
            state=query.get("state"),
            browser=request.cookies.get(service.FLOW_COOKIE),
            issuer=query.get("iss"),
            code=query.get("code"),
            denied=query.get("error"),
            request_id=request.state.request_id,
        )
        # Switching workspaces replaces and revokes this browser's previous local session.
        previous = request.cookies.get(service.SESSION_COOKIE)
        if previous:
            from sqlalchemy import update

            from core.auth import hash_token
            from core.commands import now
            from core.schema import user_sessions

            session.execute(
                update(user_sessions)
                .where(user_sessions.c.token_hash == hash_token(previous))
                .values(revoked_at=now())
            )
            session.commit()
        response = RedirectResponse("/", status_code=303)
        cookie(response, service.SESSION_COOKIE, opaque, ttl)
    except AppError as error:
        session.rollback()
        response = RedirectResponse("/?login_error=" + error.code, status_code=303)
    response.delete_cookie(service.FLOW_COOKIE, path="/")
    return response


@router.post("/auth/logout", response_model=LogoutOut)
def logout(request: Request, session: Db):
    service.logout(session, request)
    response = JSONResponse({"logged_out": True})
    response.delete_cookie(service.SESSION_COOKIE, path="/")
    return response
