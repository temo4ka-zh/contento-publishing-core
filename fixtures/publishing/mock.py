"""Synthetic HTTP counterparts for stage 0. No DB, network calls or real publisher.

Known fixture credentials are public test values, never production credentials.
In-memory state is deliberately not a durable outbox implementation.
"""

import hashlib
import json
import re
from copy import deepcopy
from datetime import UTC, datetime
from threading import RLock
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.responses import JSONResponse

from api.publication_contracts import (
    AdmissionReceipt,
    AdmissionRequest,
    AdmissionRevoke,
    DispatchCheck,
    PublicationResultEvent,
    ResultReceipt,
    SignedResultDelivery,
)
from core.errors import AppError
from core.result_signatures import RESULT_PATH, sign_result, verify_result

MOCK_TOKEN = "mock-only-no-real-access"
MOCK_SIGNING_SECRET = bytes(range(32))
PREFIX = "/v1/integrations/contento"


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result: Literal["success", "reject", "unknown"] = "success"
    eligible: bool = True
    fresh_observation: bool = True
    connection_active: bool = True
    resource_unchanged: bool = True
    signing_key_active: bool = True


class World:
    def __init__(self):
        self.org, self.account, self.executor, self.key_id = (uuid4() for _ in range(4))
        self.workspace = "synthetic-workspace"
        self.binding = dict(
            organization_id=self.org,
            account_id=self.account,
            executor_id=self.executor,
            resource_id=uuid4(),
            assignment_id=uuid4(),
            credential_ref_id=None,
            credential_version=None,
        )
        self.scenario = Scenario()
        self.lock = RLock()
        self.clock = lambda: datetime.now(UTC)
        self.admissions = {}
        self.by_publication = {}
        self.requests = {}
        self.commands = {}
        self.deliveries = {}
        self.events = {}
        self.revisions = {}
        self.accepted_post_ids = {}
        self.simulated_posts = 0
        self.simulated_sends = 0

    def template(self):
        return {
            "reference": {
                "organization_id": str(self.org),
                "contento_workspace_id": self.workspace,
                "core_account_id": str(self.account),
                "contento_social_account_id": "synthetic-social-account",
                "contento_publication_id": "synthetic-publication",
            },
            "media": {
                "kind": "video_job",
                "script_id": "synthetic-script",
                "video_job_id": "synthetic-video",
            },
            "executor_id": str(self.executor),
        }

    def authorize(self, request):
        if request.headers.get("authorization") != "Bearer " + MOCK_TOKEN:
            raise AppError(401, "E_UNAUTHORIZED", "Use only the documented mock token.")

    def eligible(self):
        if not self.scenario.eligible:
            raise AppError(409, "E_ACCOUNT_NOT_READY", "Mock account is not eligible.")
        if not self.scenario.connection_active:
            raise AppError(409, "E_CONNECTION_UNAVAILABLE", "Mock connection is unavailable.")
        if not self.scenario.fresh_observation:
            raise AppError(409, "E_OBSERVATION_INVALID", "Mock observation is stale.")
        if not self.scenario.resource_unchanged:
            raise AppError(409, "E_RESOURCE_CHANGED", "Mock resource binding changed.")

    def get(self, identifier):
        if identifier not in self.admissions:
            raise AppError(404, "E_NOT_FOUND", "Mock admission not found.")
        return self.admissions[identifier]

    def replace(self, row, **changes):
        row = AdmissionReceipt.model_validate(
            {**row.model_dump(), **changes, "version": row.version + 1}
        )
        self.admissions[row.id] = row
        return row

    def mutation(self, request, body, operation):
        key = request.headers.get("idempotency-key", "")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
            raise AppError(400, "E_IDEMPOTENCY_KEY", "Provide the operation idempotency key.")
        digest = hashlib.sha256(
            json.dumps(
                [request.method, request.url.path, body.model_dump(mode="json")], sort_keys=True
            ).encode()
        ).hexdigest()
        if key in self.commands:
            old_hash, result, status = self.commands[key]
            if digest != old_hash:
                raise AppError(409, "E_IDEMPOTENCY_CONFLICT", "Mock command key conflicts.")
            return JSONResponse(
                deepcopy(result), status_code=status, headers={"Idempotency-Replayed": "true"}
            )
        result, status = operation()
        data = result.model_dump(mode="json")
        self.commands[key] = digest, data, status
        return JSONResponse(data, status_code=status, headers={"Idempotency-Replayed": "false"})

    def reserve(self, body):
        r = body.reference
        if (
            r.organization_id,
            r.contento_workspace_id,
            r.core_account_id,
            r.contento_social_account_id,
            body.executor_id,
        ) != (self.org, self.workspace, self.account, "synthetic-social-account", self.executor):
            raise AppError(403, "E_EVENT_WORKSPACE", "Mock request belongs to another binding.")
        publication = r.contento_publication_id
        if publication in self.by_publication:
            row = self.get(self.by_publication[publication])
            if self.requests[row.id] != body:
                raise AppError(
                    409, "E_RESULT_CONFLICT", "Publication identity cannot change its inputs."
                )
            return row, 201
        if sum(r.budget_state != "released" for r in self.admissions.values()) >= 10:
            raise AppError(409, "E_BUDGET_EXHAUSTED", "Synthetic budget is exhausted.")
        row = AdmissionReceipt(
            id=uuid4(),
            reference=r,
            executor_id=body.executor_id,
            binding=self.binding,
            observation_id=uuid4(),
            budget_entry_id=uuid4(),
            budget_state="reserved",
            phase="reserved",
            version=1,
            reserved_at=self.clock(),
        )
        self.admissions[row.id], self.by_publication[publication], self.requests[row.id] = (
            row,
            row.id,
            body,
        )
        return row, 201

    def dispatch(self, row, body):
        if row.version != body.expected_version:
            raise AppError(409, "E_VERSION_CONFLICT", "Read the current admission version.")
        if row.phase != "reserved":
            raise AppError(
                409, "E_DISPATCH_ALREADY_AUTHORIZED", "A new send cannot be inferred from a retry."
            )
        return self.replace(
            row,
            phase="dispatch_authorized",
            dispatch_id=uuid4(),
            dispatch_authorized_at=self.clock(),
        ), 200

    def revoke(self, row, body):
        if row.version != body.expected_version:
            raise AppError(409, "E_VERSION_CONFLICT", "Read the current admission version.")
        changes = {"revoked_at": self.clock()}
        if row.phase == "reserved":
            changes.update(phase="revoked", budget_state="released")
        elif row.phase in {"dispatch_authorized", "awaiting_result"}:
            changes.update(phase="awaiting_result", budget_state="unknown")
        return self.replace(row, **changes), 200

    def make_event(self, row, outcome, revision):
        now = self.clock()
        observation = {
            "reference": row.reference.model_dump(),
            "observed_at": now,
            "publisher_status": "UNKNOWN",
            "verification": {"status": "not_checked"},
        }
        extra = {}
        if outcome == "verified_post":
            post = "synthetic-post-" + row.reference.contento_publication_id
            observation.update(
                publisher_status="PUBLISHED",
                platform_post_id=post,
                published_at=now,
                verification={
                    "status": "verified",
                    "method": "provider_get",
                    "platform_post_id": post,
                    "verified_at": now,
                    "source": "synthetic-provider-get",
                },
            )
        elif outcome == "no_post":
            observation["publisher_status"] = "FAILED"
            extra = {
                "no_post_evidence": {
                    "kind": "provider_absence",
                    "checked_at": now,
                    "source": "synthetic-provider",
                    "provider_status": "rejected",
                },
                "failure_code": "E_PROVIDER_REJECTED",
            }
        else:
            extra["failure_code"] = "E_EXTERNAL_OUTCOME_UNKNOWN"
        return PublicationResultEvent(
            protocol_version=1,
            event_id=uuid4(),
            admission_id=row.id,
            executor_id=row.executor_id,
            revision=revision,
            occurred_at=now,
            dispatch_id=row.dispatch_id,
            publication=observation,
            outcome=outcome,
            **extra,
        )

    def simulate_send(self, row):
        publication = row.reference.contento_publication_id
        if publication in self.deliveries:
            return {"state": "already_executed", "external_calls": 0}
        if row.phase != "dispatch_authorized" or row.revoked_at:
            raise AppError(409, "E_ADMISSION_REVOKED", "Mock publication was not admitted.")
        self.simulated_sends += 1
        if self.scenario.result != "reject":
            self.simulated_posts += 1
        outcome = {"success": "verified_post", "reject": "no_post", "unknown": "unknown"}[
            self.scenario.result
        ]
        event = self.make_event(row, outcome, 1)
        # Save before returning. Restart durability is a stage 4 implementation, not this mock.
        self.deliveries[publication] = event.model_dump_json()
        return {
            "state": "synthetic_result_saved",
            "external_calls": 0,
            "notification_delivered": False,
        }

    def signed_delivery(self, publication):
        body = self.deliveries.get(publication)
        if body is None:
            raise AppError(
                404, "E_RESULT_NOT_FOUND", "No stored mock result; this is not proof of absence."
            )
        sent_at = str(int(self.clock().timestamp()))
        return SignedResultDelivery(
            body=body,
            key_id=self.key_id,
            sent_at=sent_at,
            signature=sign_result(
                secret=MOCK_SIGNING_SECRET, key_id=self.key_id, sent_at=sent_at, body=body.encode()
            ),
        )

    def accept(self, event, raw):
        row = self.get(event.admission_id)
        if (
            event.publication.reference != row.reference
            or event.executor_id != row.executor_id
            or event.dispatch_id != row.dispatch_id
        ):
            raise AppError(403, "E_EVENT_WORKSPACE", "Result does not match its admitted binding.")
        if event.event_id in self.events:
            previous, receipt = self.events[event.event_id]
            if previous != raw:
                raise AppError(
                    409, "E_RESULT_CONFLICT", "Event identity conflicts with its immutable body."
                )
            return receipt.model_copy(update={"status": "duplicate"})
        revision_key = row.id, event.revision
        if revision_key in self.revisions:
            raise AppError(409, "E_RESULT_CONFLICT", "Result revision already has another event.")
        outdated = event.revision < row.latest_result_revision
        if not outdated:
            if row.phase in {"confirmed", "not_published", "revoked"}:
                same_fact = (
                    row.phase == "confirmed"
                    and event.outcome == "verified_post"
                    and self.accepted_post_ids.get(row.id) == event.publication.platform_post_id
                ) or (row.phase in {"not_published", "revoked"} and event.outcome == "no_post")
                if not same_fact:
                    raise AppError(
                        409,
                        "E_RESULT_CONFLICT",
                        "Finalized fact cannot be replaced by a contradictory result.",
                    )
            phase, budget = {
                "verified_post": ("confirmed", "committed"),
                "no_post": ("not_published", "released"),
                "unknown": ("awaiting_result", "unknown"),
            }[event.outcome]
            row = self.replace(
                row, phase=phase, budget_state=budget, latest_result_revision=event.revision
            )
            if event.outcome == "verified_post":
                self.accepted_post_ids[row.id] = event.publication.platform_post_id
        receipt = ResultReceipt(
            event_id=event.event_id,
            admission_id=row.id,
            status="outdated" if outdated else "applied",
            applied_revision=row.latest_result_revision,
            received_at=self.clock(),
        )
        self.events[event.event_id] = raw, receipt
        self.revisions[revision_key] = event.event_id
        return receipt


def create_app():
    app = FastAPI(
        title="Synthetic Contento/Core contract lab",
        description="No external calls. In-memory fixtures, not a real publisher.",
    )
    world = World()
    app.state.world = world

    @app.exception_handler(AppError)
    async def error(request, exc):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message, "request_id": str(uuid4())}},
            status_code=exc.status,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse(
            {
                "error": {
                    "code": "E_VALIDATION",
                    "message": "Mock request does not match the schema.",
                    "request_id": str(uuid4()),
                }
            },
            status_code=422,
        )

    @app.get("/health")
    def health():
        return {"mode": "synthetic", "external_calls": 0}

    @app.get("/__mock/fixture")
    def fixture():
        return {"api_token": MOCK_TOKEN, "request": world.template(), "mode": "synthetic"}

    @app.post("/__mock/scenario")
    def scenario(body: Scenario, request: Request):
        world.authorize(request)
        with world.lock:
            world.scenario = body
        return body

    @app.get("/__mock/state")
    def state():
        with world.lock:
            return {
                "external_calls": 0,
                "simulated_posts": world.simulated_posts,
                "simulated_sends": world.simulated_sends,
                "held": sum(
                    r.budget_state in {"reserved", "unknown"} for r in world.admissions.values()
                ),
                "committed": sum(r.budget_state == "committed" for r in world.admissions.values()),
                "admissions": [r.model_dump(mode="json") for r in world.admissions.values()],
            }

    @app.post(PREFIX + "/admissions", response_model=AdmissionReceipt, status_code=201)
    def reserve(body: AdmissionRequest, request: Request):
        world.authorize(request)
        with world.lock:
            world.eligible()
            return world.mutation(request, body, lambda: world.reserve(body))

    @app.get(PREFIX + "/admissions/{id}", response_model=AdmissionReceipt)
    def read(id: UUID, request: Request):
        world.authorize(request)
        with world.lock:
            return world.get(id)

    @app.post(PREFIX + "/admissions/{id}/dispatch", response_model=AdmissionReceipt)
    def dispatch(id: UUID, body: DispatchCheck, request: Request):
        world.authorize(request)
        with world.lock:
            world.eligible()
            row = world.get(id)
            if row.revoked_at:
                raise AppError(
                    409, "E_ADMISSION_REVOKED", "Dispatch is revoked, including cached requests."
                )
            return world.mutation(request, body, lambda: world.dispatch(row, body))

    @app.post(PREFIX + "/admissions/{id}/revoke", response_model=AdmissionReceipt)
    def revoke(id: UUID, body: AdmissionRevoke, request: Request):
        world.authorize(request)
        with world.lock:
            return world.mutation(request, body, lambda: world.revoke(world.get(id), body))

    @app.post("/__mock/publish/{id}")
    def publish(id: UUID, request: Request):
        world.authorize(request)
        with world.lock:
            return world.simulate_send(world.get(id))

    @app.post("/__mock/resolve/{id}")
    def resolve(id: UUID, request: Request):
        world.authorize(request)
        with world.lock:
            row = world.get(id)
            saved = world.deliveries.get(row.reference.contento_publication_id)
            if saved is None:
                raise AppError(404, "E_RESULT_NOT_FOUND", "No mock result to reconcile.")
            old = PublicationResultEvent.model_validate_json(saved)
            if old.outcome == "unknown":
                world.deliveries[row.reference.contento_publication_id] = world.make_event(
                    row, "verified_post", old.revision + 1
                ).model_dump_json()
            return {"resolved": True, "external_calls": 0}

    @app.get(
        "/internal/publishing-core/v1/workspaces/{workspace_id}/publications/{publication_id}/result",
        response_model=SignedResultDelivery,
    )
    def recover(workspace_id: str, publication_id: str, request: Request):
        world.authorize(request)
        with world.lock:
            if workspace_id != world.workspace:
                raise AppError(404, "E_NOT_FOUND", "Workspace not found.")
            return world.signed_delivery(publication_id)

    @app.post(RESULT_PATH, response_model=ResultReceipt)
    async def result(
        request: Request,
        x_contento_key_id: str = Header(),
        x_contento_sent_at: str = Header(),
        x_contento_signature: str = Header(),
        idempotency_key: str = Header(),
    ):
        raw = await request.body()
        with world.lock:
            if x_contento_key_id != str(world.key_id) or not world.scenario.signing_key_active:
                raise AppError(401, "E_EVENT_SIGNATURE", "Mock signing key is not active.")
            verify_result(
                secret=MOCK_SIGNING_SECRET,
                key_id=world.key_id,
                sent_at=x_contento_sent_at,
                signature=x_contento_signature,
                body=raw,
                now=world.clock(),
            )
            try:
                event = PublicationResultEvent.model_validate_json(raw)
            except ValidationError:
                raise AppError(422, "E_VALIDATION", "Invalid result event.") from None
            if idempotency_key != str(event.event_id):
                raise AppError(
                    400, "E_IDEMPOTENCY_KEY", "Result idempotency key must match event identity."
                )
            return world.accept(event, raw)

    return app


app = create_app()
