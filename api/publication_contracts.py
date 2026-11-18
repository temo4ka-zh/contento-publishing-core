"""Stage 0 wire contract. Types do not authorize dispatch or prove external effects."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator, model_validator

from api.contracts import Command, Version
from api.integration_contracts import (
    ContractType,
    Label,
    MediaReference,
    ProviderGetEvidence,
    PublicationObservation,
    PublicationReference,
)
from core.execution_observations import ExecutionBinding
from core.integration_failures import FailureCode

AdmissionPhase = Literal[
    "reserved", "dispatch_authorized", "awaiting_result", "confirmed", "not_published", "revoked"
]
BudgetState = Literal["reserved", "unknown", "committed", "released"]


class AdmissionRequest(ContractType):
    reference: PublicationReference
    media: MediaReference
    executor_id: UUID


class DispatchCheck(Version):
    pass


class AdmissionRevoke(Command):
    pass


class AdmissionReceipt(ContractType):
    id: UUID
    reference: PublicationReference
    executor_id: UUID
    binding: ExecutionBinding
    observation_id: UUID
    budget_entry_id: UUID
    budget_state: BudgetState
    phase: AdmissionPhase
    version: int = Field(strict=True, ge=1)
    reserved_at: AwareDatetime
    dispatch_id: UUID | None = None
    dispatch_authorized_at: AwareDatetime | None = None
    revoked_at: AwareDatetime | None = None
    latest_result_revision: int = Field(default=0, strict=True, ge=0)

    @model_validator(mode="after")
    def coherent_receipt(self):
        if (self.binding.organization_id, self.binding.account_id, self.binding.executor_id) != (
            self.reference.organization_id,
            self.reference.core_account_id,
            self.executor_id,
        ):
            raise ValueError("Receipt must describe one workspace, account and executor")
        if (self.dispatch_id is None) != (self.dispatch_authorized_at is None):
            raise ValueError("Dispatch identity and timestamp must be supplied together")
        if (
            self.phase in {"dispatch_authorized", "awaiting_result", "confirmed"}
            and self.dispatch_id is None
        ):
            raise ValueError("This phase requires a dispatch boundary")
        expected = {
            "reserved": "reserved",
            "dispatch_authorized": "reserved",
            "awaiting_result": "unknown",
            "confirmed": "committed",
            "not_published": "released",
            "revoked": "released",
        }
        if self.budget_state != expected[self.phase]:
            raise ValueError("Budget state contradicts the known execution phase")
        if self.phase in {"reserved", "revoked"} and self.dispatch_id is not None:
            raise ValueError("A possibly sent publication cannot be treated as an unstarted one")
        if self.phase == "revoked" and self.revoked_at is None:
            raise ValueError("Revocation requires its timestamp")
        return self


class NoPostEvidence(ContractType):
    kind: Literal["not_dispatched", "provider_absence"]
    checked_at: AwareDatetime
    source: Label
    provider_status: Literal["rejected", "error", "expired"] | None = None

    @model_validator(mode="after")
    def coherent_evidence(self):
        if (self.kind == "provider_absence") != (self.provider_status is not None):
            raise ValueError("Provider absence requires its definitive provider status")
        return self


class PublicationResultEvent(ContractType):
    protocol_version: Literal[1]
    event_id: UUID
    admission_id: UUID
    executor_id: UUID
    revision: int = Field(strict=True, ge=1)
    occurred_at: AwareDatetime
    dispatch_id: UUID | None
    publication: PublicationObservation
    outcome: Literal["verified_post", "no_post", "unknown"]
    no_post_evidence: NoPostEvidence | None = None
    failure_code: FailureCode | None = None

    @field_validator("protocol_version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Protocol version must be an integer")
        return value

    @model_validator(mode="after")
    def coherent_result(self):
        observation = self.publication
        verified = observation.has_verified_result_claim
        if self.outcome == "verified_post":
            if not verified or observation.published_at is None or self.dispatch_id is None:
                raise ValueError(
                    "Success requires dispatch, post identity, publication time and matching GET evidence"
                )
            if self.no_post_evidence or self.failure_code:
                raise ValueError("Confirmed post cannot also be absent or failed")
        elif self.outcome == "no_post":
            if self.no_post_evidence is None or observation.publisher_status not in {
                "FAILED",
                "CANCELLED",
            }:
                raise ValueError("A released result requires explicit absence evidence")
            if (
                observation.platform_post_id is not None
                or observation.published_at is not None
                or verified
            ):
                raise ValueError("Absence cannot claim a published post")
        elif (
            isinstance(observation.verification, ProviderGetEvidence)
            or self.no_post_evidence is not None
            or self.dispatch_id is None
        ):
            raise ValueError("Unknown outcome requires a dispatch boundary and no definitive proof")
        return self


class ResultReceipt(ContractType):
    event_id: UUID
    admission_id: UUID
    status: Literal["applied", "duplicate", "outdated"]
    applied_revision: int = Field(strict=True, ge=1)
    received_at: AwareDatetime


class SignedResultDelivery(ContractType):
    """Reconciliation transports the unchanged webhook body, not a reserialized event."""

    body: str = Field(min_length=2, max_length=1048576)
    key_id: UUID
    sent_at: str = Field(pattern=r"^(0|[1-9][0-9]{0,11})$")
    signature: str = Field(pattern=r"^v1=[a-f0-9]{64}$")
