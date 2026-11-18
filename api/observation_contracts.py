"""HTTP contract for trusted observation sources; not a publication authorization."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from api.contracts import Input
from core.execution_observations import ExecutionObservation


class SourceCreate(Input):
    name: str = Field(min_length=1, max_length=200)
    api_key_id: UUID
    mode: Literal["synthetic", "live"]


class SourceOut(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    api_key_id: UUID
    kind: Literal["contento_container"]
    mode: Literal["synthetic", "live"]
    version: int
    revoked_at: datetime | None
    created_at: datetime


class SourceList(BaseModel):
    items: list[SourceOut]
    limit: int
    offset: int


class ObservationReceipt(BaseModel):
    id: UUID
    source_id: UUID
    account_id: UUID
    observed_at: datetime
    received_at: datetime
    observed_status: Literal["success", "error"]


class ObservationReadout(BaseModel):
    executor_id: UUID
    source_mode: Literal["synthetic", "live"]
    state: Literal[
        "usable",
        "missing_resource",
        "missing",
        "untrusted_source",
        "binding_mismatch",
        "resource_changed",
        "clock_invalid",
        "stale",
        "report_error",
        "source_revoked",
        "resource_unavailable",
        "synthetic",
    ]
    usable: bool
    expires_at: datetime | None
    observation: ExecutionObservation | None
