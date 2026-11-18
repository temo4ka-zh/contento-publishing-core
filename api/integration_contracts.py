"""Stage 0 data types, not mounted endpoints or the complete service contract.

Contento's Workspace/SocialAccount/Publication IDs are Prisma String/CUID values;
Core IDs are UUIDs. Treat remote IDs as opaque strings, never convert them to UUID.
Contento distribution selects Script + exactly one VideoJob/RenderJob, not Asset:
apps/api/src/routes/distribution.ts and packages/db/prisma/schema.prisma.

Contento PUBLISHED is separate from GET verification: its Instagram publisher
records acceptance before a best-effort permalink read. Evidence here is only a
syntactically valid claim. Authentication, workspace ownership, evidence freshness
and actual provider GET execution must be checked by the future service boundary.
These models perform no network, database, publication or authorization action.
"""

import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictInt,
    StringConstraints,
    model_validator,
)
from pydantic.json_schema import models_json_schema

# Wire-size bounds, not a CUID-format requirement or an account-count limit.
ExternalId = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=200, pattern=r"^\S+$")
]
Label = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=200)]
NumericValue = StrictInt | Annotated[FiniteFloat, Field(strict=True)]


class ContractType(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkspaceReference(ContractType):
    organization_id: UUID
    contento_workspace_id: ExternalId


class AccountReference(WorkspaceReference):
    core_account_id: UUID
    contento_social_account_id: ExternalId


class PublicationReference(AccountReference):
    contento_publication_id: ExternalId


class VideoMediaReference(ContractType):
    kind: Literal["video_job"]
    script_id: ExternalId
    video_job_id: ExternalId


class RenderMediaReference(ContractType):
    kind: Literal["render_job"]
    script_id: ExternalId
    render_job_id: ExternalId


MediaReference = Annotated[VideoMediaReference | RenderMediaReference, Field(discriminator="kind")]


class ContentoMediaReference(WorkspaceReference):
    """Source-job reference; media.kind is not the video/image/carousel format."""

    media: MediaReference


class UnverifiedResult(ContractType):
    status: Literal["not_checked", "unavailable"] = "not_checked"
    checked_at: AwareDatetime | None = None


class ProviderGetEvidence(ContractType):
    status: Literal["verified"]
    method: Literal["provider_get"]
    platform_post_id: ExternalId
    verified_at: AwareDatetime
    source: Label


VerificationEvidence = Annotated[
    UnverifiedResult | ProviderGetEvidence, Field(discriminator="status")
]
ContentoPublicationStatus = Literal[
    "PAUSED", "PENDING", "PUBLISHING", "UNKNOWN", "PUBLISHED", "FAILED", "CANCELLED"
]


class PublicationObservation(ContractType):
    reference: PublicationReference
    publisher_status: ContentoPublicationStatus
    observed_at: AwareDatetime
    platform_post_id: ExternalId | None = None
    published_at: AwareDatetime | None = None
    verification: VerificationEvidence = Field(default_factory=UnverifiedResult)

    @model_validator(mode="after")
    def matching_evidence(self):
        if (
            isinstance(self.verification, ProviderGetEvidence)
            and self.platform_post_id != self.verification.platform_post_id
        ):
            raise ValueError("GET evidence must reference the same external post")
        return self

    @property
    def has_verified_result_claim(self) -> bool:
        """Structural completeness only; NOT permission or proof of provider execution."""
        return self.publisher_status == "PUBLISHED" and isinstance(
            self.verification, ProviderGetEvidence
        )


class MetricObservation(ContractType):
    """One value with availability and its original measurement timestamp.

    Error/partial observations may retain a known older value, but must preserve
    measured_at. checked_at is the latest observation/check, not a replacement
    measurement date. Missing values stay null; no implicit zero is introduced.
    """

    reference: PublicationReference
    metric: Label
    availability: Literal["available", "partial", "unavailable", "error", "unsupported", "pending"]
    value: NumericValue | None = None
    measured_at: AwareDatetime | None = None
    checked_at: AwareDatetime
    source: Label

    @model_validator(mode="after")
    def explicit_measurement(self):
        if self.availability == "available" and self.value is None:
            raise ValueError("Available metric requires an explicit value")
        if self.value is not None and self.measured_at is None:
            raise ValueError("A retained or current value requires its measurement timestamp")
        return self


EXPORTED_TYPES = (
    WorkspaceReference,
    AccountReference,
    PublicationReference,
    ContentoMediaReference,
    PublicationObservation,
    MetricObservation,
)


def contract_schema() -> dict:
    _, schema = models_json_schema(
        [(model, "validation") for model in EXPORTED_TYPES],
        title="Stage 0 Contento integration data types",
        description=(
            "Foundation types only, not a mounted API, authorization policy or complete service "
            "contract. Verification evidence is an untrusted claim until independently authenticated "
            "and checked. Admission, delivery and cancellation rules remain separate decisions."
        ),
    )
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}


def schema_json() -> str:
    return json.dumps(contract_schema(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"


if __name__ == "__main__":
    print(schema_json(), end="")
