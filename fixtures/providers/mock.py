"""Local provider fixtures for stage 0.8. All effects live in this process."""

import base64
import hashlib
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from core.errors import AppError

Provider = Literal["sms", "profile", "content-review"]
Scenario = Literal["success", "rejected", "timeout"]
ReadonlyScenario = Literal["success", "missing", "timeout"]
COVER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNoAAAAggCBd81ytgAAAABJRU5ErkJggg=="
)
COVER_HASH = hashlib.sha256(COVER).hexdigest()


class JobSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request_id: UUID
    scenario: Scenario = "success"


class Receipt(BaseModel):
    request_id: UUID
    provider: Provider
    scenario: Scenario
    state: Literal["pending", "delivered", "ready", "reviewed", "rejected", "unknown"]
    evidence: str | None = None
    synthetic: Literal[True] = True


SUCCESS = {
    "sms": ("delivered", "fixture-message"),
    "profile": ("ready", "fixture-profile"),
    "content-review": ("reviewed", "fixture-cover"),
}


def create_app():
    app = FastAPI(title="Stage 0.8 · Synthetic providers", version="1")
    jobs: dict[tuple[str, UUID], Receipt] = {}
    lock = Lock()

    @app.exception_handler(AppError)
    async def app_error(request, exc):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message, "request_id": str(uuid4())}},
            status_code=exc.status,
        )

    @app.exception_handler(RequestValidationError)
    async def bad_request(request, exc):
        return await app_error(request, AppError(422, "E_VALIDATION", "Invalid fixture input."))

    @app.get("/health")
    def health():
        return {"mode": "synthetic"}

    def job(provider, request_id):
        if (receipt := jobs.get((provider, request_id))) is None:
            raise AppError(404, "E_NOT_FOUND", "Fixture job not found.")
        return receipt

    @app.post("/fixtures/{provider}/jobs", response_model=Receipt)
    def start(provider: Provider, spec: JobSpec):
        with lock:
            key = (provider, spec.request_id)
            existing = jobs.get(key)
            if existing is not None:
                if existing.scenario != spec.scenario:
                    raise AppError(409, "E_IDEMPOTENCY_CONFLICT", "Different fixture scenario.")
                return existing
            if len(jobs) >= 4096:
                raise AppError(503, "E_FIXTURE_CAPACITY", "Restart the lab to clear its fixtures.")
            jobs[key] = Receipt(
                provider=provider,
                request_id=spec.request_id,
                scenario=spec.scenario,
                state="pending",
            )
            return jobs[key]

    @app.get("/fixtures/{provider}/jobs/{request_id}", response_model=Receipt)
    def read(provider: Provider, request_id: UUID):
        with lock:
            return job(provider, request_id)

    @app.post("/fixtures/{provider}/jobs/{request_id}/advance", response_model=Receipt)
    def advance(provider: Provider, request_id: UUID):
        """Advance the fixture clock once. Reading a receipt never advances it."""
        with lock:
            row = job(provider, request_id)
            if row.state == "pending":
                state, evidence = {
                    "success": SUCCESS[provider],
                    "rejected": ("rejected", None),
                    "timeout": ("unknown", None),
                }[row.scenario]
                row = Receipt(**{**row.model_dump(), "state": state, "evidence": evidence})
                jobs[(provider, request_id)] = row
            return row

    def check_fixture(identity, expected, scenario):
        if identity != expected or scenario == "missing":
            raise AppError(404, "E_NOT_FOUND", "Fixture object not found.")
        if scenario == "timeout":
            raise AppError(504, "E_FIXTURE_TIMEOUT", "Simulated upstream timeout.")

    @app.get("/graph/posts/{post_id}")
    def graph_post(post_id: str, scenario: ReadonlyScenario = "success"):
        check_fixture(post_id, "fixture-post", scenario)
        return {"id": post_id, "media_type": "IMAGE", "media_url": "/cdn/fixture-cover.png"}

    @app.get(
        "/cdn/{asset}", response_class=Response, responses={200: {"content": {"image/png": {}}}}
    )
    def cdn(asset: str, scenario: ReadonlyScenario = "success"):
        check_fixture(asset, "fixture-cover.png", scenario)
        return Response(COVER, media_type="image/png", headers={"ETag": f'"{COVER_HASH}"'})

    return app


app = create_app()
