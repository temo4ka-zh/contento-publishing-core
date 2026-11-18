from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

from core.auth import authenticate
from core.errors import AppError
from core.idempotency import mutate_once


def get_session(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


Db = Annotated[Session, Depends(get_session)]
IdempotencyKey = Annotated[str | None, Header()]
bearer = HTTPBearer(auto_error=False)


def require_scope(scope):
    def dependency(
        request: Request,
        session: Db,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        if credentials:
            principal = authenticate(session, credentials.credentials)
        elif request.cookies.get("publishing_session"):
            from core.contento_auth import authenticate_session

            principal = authenticate_session(session, request)
        else:
            principal = None
        if principal is None:
            raise AppError(
                401, "E_UNAUTHORIZED", "A valid API key or Contento session is required."
            )
        if scope not in principal.scopes:
            raise AppError(403, "E_FORBIDDEN", "Principal does not have the required scope.")
        return principal

    dependency.required_scope = scope
    return dependency


def execute(request, session, principal, key, body, action, operation, **options):
    payload = body.model_dump(mode="json", exclude_unset=True) if body is not None else {}
    response, status, replayed = mutate_once(
        session,
        principal,
        key,
        request.method,
        request.url.path,
        payload,
        request.state.request_id,
        action,
        operation,
        audit_details=options.pop(
            "audit_details",
            {"reason": body.reason} if body is not None and hasattr(body, "reason") else {},
        ),
        **options,
    )
    return JSONResponse(
        response, status_code=status, headers={"Idempotency-Replayed": str(replayed).lower()}
    )
