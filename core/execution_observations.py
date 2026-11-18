"""Contract and pure checks for authenticated executor observations.

This module collects no measurements and grants no publication permission.
The future receiver must authenticate the sender, look up the current binding
and obtain its own clock before invoking assess_observation. A sender-supplied
executor ID is not authentication. Container facts never impersonate a phone.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    field_validator,
    model_validator,
)

from core.persona_consistency import PersonaAttributes

OBSERVATION_LIFETIME = timedelta(minutes=15)


class ObservationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ExecutionBinding(ObservationModel):
    """Expected values come from Core's trusted state, never the submitted report."""

    organization_id: UUID
    account_id: UUID
    executor_id: UUID
    resource_id: UUID
    assignment_id: UUID
    credential_ref_id: UUID | None
    credential_version: int | None = Field(strict=True, ge=1)

    @model_validator(mode="after")
    def complete_credential_reference(self):
        if (self.credential_ref_id is None) != (self.credential_version is None):
            raise ValueError("Credential identity and version must both be present or both null")
        return self


class NetworkFacts(ObservationModel):
    exit_ip: IPvAnyAddress
    country: str = Field(min_length=2, max_length=2)
    asn: int = Field(strict=True, ge=1, le=4294967295)
    # Provenance label/version of the selected diagnostic source, not its secret.
    source: str = Field(min_length=1, max_length=200, pattern=r"^\S(?:.*\S)?$")

    @field_validator("country")
    @classmethod
    def valid_country(cls, value):
        return PersonaAttributes.valid_country(value)


class ContainerFacts(ObservationModel):
    """These are properties of the shared server, not persona requirements."""

    timezone: str = Field(min_length=1, max_length=100)
    locale: str = Field(min_length=2, max_length=35)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        return PersonaAttributes.valid_timezone(value)

    @field_validator("locale")
    @classmethod
    def valid_locale(cls, value):
        return PersonaAttributes.valid_locale(value)


ObservationError = Literal[
    "connection_failed",
    "authentication_failed",
    "timeout",
    "network_facts_unavailable",
    "container_facts_unavailable",
]


class ExecutionObservation(ObservationModel):
    """A typed report is still only a claim until checked at the trusted boundary."""

    observation_id: UUID
    binding: ExecutionBinding
    source_kind: Literal["contento_container"]
    observed_at: AwareDatetime
    status: Literal["success", "error"]
    network: NetworkFacts | None = None
    container: ContainerFacts | None = None
    error_code: ObservationError | None = None

    @model_validator(mode="after")
    def consistent_outcome(self):
        if self.status == "success":
            if self.network is None or self.container is None or self.error_code is not None:
                raise ValueError("A successful report requires both fact groups and no error")
        elif self.error_code is None or self.network is not None or self.container is not None:
            raise ValueError("An error report requires an error code and no successful fact groups")
        return self


AssessmentStatus = Literal[
    "usable",
    "missing_resource",
    "missing",
    "untrusted_source",
    "binding_mismatch",
    "resource_changed",
    "clock_invalid",
    "stale",
    "report_error",
]


@dataclass(frozen=True)
class ObservationAssessment:
    status: AssessmentStatus
    expires_at: datetime | None = None

    @property
    def usable(self) -> bool:
        """Only usability of this observation; never a publication authorization."""
        return self.status == "usable"


def assess_observation(
    observation: ExecutionObservation | None,
    *,
    expected_binding: ExecutionBinding | None,
    authenticated_executor_id: UUID | None,
    now: datetime,
) -> ObservationAssessment:
    """Evaluate against trusted current state; do not cache a grant from this result.

    Callers must authenticate and authorize the sender for this workspace. The
    authenticated ID must come from that verified principal, not JSON. Expected
    binding and clock must be read by Core. New admission must re-evaluate current
    facts; replay/delivery timestamps cannot extend the 15-minute measurement age.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Core clock must be timezone-aware")
    if expected_binding is None:
        return ObservationAssessment("missing_resource")
    if observation is None:
        return ObservationAssessment("missing")
    if (
        authenticated_executor_id is None
        or authenticated_executor_id != observation.binding.executor_id
    ):
        return ObservationAssessment("untrusted_source")
    actual = observation.binding
    if (
        actual.organization_id != expected_binding.organization_id
        or actual.account_id != expected_binding.account_id
        or actual.executor_id != expected_binding.executor_id
    ):
        return ObservationAssessment("binding_mismatch")
    if (
        actual.resource_id != expected_binding.resource_id
        or actual.assignment_id != expected_binding.assignment_id
        or actual.credential_ref_id != expected_binding.credential_ref_id
        or actual.credential_version != expected_binding.credential_version
    ):
        return ObservationAssessment("resource_changed")
    if observation.observed_at > now:
        return ObservationAssessment("clock_invalid")
    expires_at = observation.observed_at + OBSERVATION_LIFETIME
    if now >= expires_at:
        return ObservationAssessment("stale", expires_at)
    if observation.status == "error":
        return ObservationAssessment("report_error", expires_at)
    return ObservationAssessment("usable", expires_at)


def export_schema() -> str:
    return (
        json.dumps(
            ExecutionObservation.model_json_schema(),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    print(export_schema(), end="")
