"""No-DB checks for boundary types; not service/API or provider acceptance."""

import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from api.integration_contracts import (
    EXPORTED_TYPES,
    AccountReference,
    ContentoMediaReference,
    MetricObservation,
    PublicationObservation,
    WorkspaceReference,
    schema_json,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = json.loads((ROOT / "fixtures/contracts/stage0-types.json").read_text())
REFERENCE = {
    "organization_id": "00000000-0000-4000-8000-000000000001",
    "contento_workspace_id": "csyntheticworkspace000001",
    "core_account_id": "00000000-0000-4000-8000-000000000002",
    "contento_social_account_id": "csyntheticaccount00000001",
    "contento_publication_id": "csyntheticpublication001",
}
NOW = "2026-11-17T12:01:00Z"


def publication(**updates):
    return {"reference": REFERENCE, "publisher_status": "PUBLISHED", "observed_at": NOW, **updates}


def metric(**updates):
    return {
        "reference": REFERENCE,
        "metric": "views",
        "availability": "unavailable",
        "checked_at": NOW,
        "source": "synthetic.contento.analytics",
        **updates,
    }


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example["name"])
def test_examples_validate_and_roundtrip(example):
    model = {item.__name__: item for item in EXPORTED_TYPES}[example["model"]]
    parsed = model.model_validate(example["payload"])
    assert model.model_validate_json(parsed.model_dump_json()) == parsed


def test_schema_snapshot_matches_export():
    assert (ROOT / "docs/contracts/stage0-types.schema.json").read_text() == schema_json()


def test_external_identifiers_are_opaque_and_core_identifiers_are_uuid():
    parsed = WorkspaceReference(
        organization_id=REFERENCE["organization_id"],
        contento_workspace_id="future-contento-id:123",
    )
    assert isinstance(parsed.organization_id, UUID)
    assert parsed.contento_workspace_id == "future-contento-id:123"
    with pytest.raises(ValidationError):
        WorkspaceReference(
            organization_id="csyntheticworkspace000001", contento_workspace_id="remote-id"
        )


@pytest.mark.parametrize("invalid", ["", " ", " id", "id\n", "x" * 201, 123, True, None])
def test_external_identifiers_reject_empty_unbounded_or_coerced_values(invalid):
    with pytest.raises(ValidationError):
        WorkspaceReference(
            organization_id=REFERENCE["organization_id"], contento_workspace_id=invalid
        )


def test_remote_identifiers_are_not_accepted_as_core_account_id():
    body = {key: value for key, value in REFERENCE.items() if key != "contento_publication_id"}
    body["core_account_id"] = body["contento_social_account_id"]
    with pytest.raises(ValidationError):
        AccountReference.model_validate(body)


@pytest.mark.parametrize(
    "media",
    [
        {"kind": "video_job", "script_id": "script", "render_job_id": "render"},
        {
            "kind": "video_job",
            "script_id": "script",
            "video_job_id": "video",
            "render_job_id": "render",
        },
        {"kind": "render_job", "script_id": "script"},
        {"kind": "asset", "asset_id": "asset"},
    ],
)
def test_media_rejects_missing_ambiguous_or_wrong_source(media):
    with pytest.raises(ValidationError):
        ContentoMediaReference(
            organization_id=REFERENCE["organization_id"],
            contento_workspace_id=REFERENCE["contento_workspace_id"],
            media=media,
        )


def test_published_and_external_id_do_not_implicitly_supply_get_evidence():
    parsed = PublicationObservation.model_validate(publication(platform_post_id="post"))
    assert parsed.verification.status == "not_checked"
    assert not parsed.has_verified_result_claim


def test_get_evidence_is_complete_and_refers_to_same_post():
    evidence = {
        "status": "verified",
        "method": "provider_get",
        "platform_post_id": "post",
        "verified_at": NOW,
        "source": "synthetic.instagram.media_read",
    }
    parsed = PublicationObservation.model_validate(
        publication(platform_post_id="post", verification=evidence)
    )
    assert parsed.has_verified_result_claim  # A claim, not proof of trusted execution.
    for field in evidence:
        incomplete = deepcopy(evidence)
        del incomplete[field]
        with pytest.raises(ValidationError):
            PublicationObservation.model_validate(
                publication(platform_post_id="post", verification=incomplete)
            )
    with pytest.raises(ValidationError):
        PublicationObservation.model_validate(
            publication(platform_post_id="different-post", verification=evidence)
        )


@pytest.mark.parametrize(
    "status", ["PAUSED", "PENDING", "PUBLISHING", "UNKNOWN", "FAILED", "CANCELLED"]
)
def test_contento_states_preserved_without_claiming_success(status):
    parsed = PublicationObservation.model_validate(publication(publisher_status=status))
    assert parsed.publisher_status == status
    assert not parsed.has_verified_result_claim


@pytest.mark.parametrize("naive", ["2026-11-17T12:01:00", "2026-11-17"])
def test_observation_dates_require_timezone(naive):
    with pytest.raises(ValidationError):
        PublicationObservation.model_validate(publication(observed_at=naive))
    with pytest.raises(ValidationError):
        MetricObservation.model_validate(metric(checked_at=naive))


def test_missing_value_stays_null_while_measured_zero_is_valid():
    missing = MetricObservation.model_validate(metric())
    assert missing.value is None and missing.measured_at is None
    assert missing.model_dump(mode="json")["value"] is None
    zero = MetricObservation.model_validate(
        metric(availability="available", value=0, measured_at=NOW)
    )
    assert zero.value == 0
    with pytest.raises(ValidationError):
        MetricObservation.model_validate(metric(availability="available"))
    with pytest.raises(ValidationError):
        MetricObservation.model_validate(metric(availability="available", value=0))


@pytest.mark.parametrize("invalid", [True, "0", float("nan"), float("inf")])
def test_metric_value_is_numeric_and_finite(invalid):
    with pytest.raises(ValidationError):
        MetricObservation.model_validate(
            metric(availability="available", value=invalid, measured_at=NOW)
        )


def test_retained_metric_keeps_its_measurement_time_separate_from_latest_check():
    earlier = "2026-11-16T09:00:00+03:00"
    parsed = MetricObservation.model_validate(
        metric(availability="error", value=12, measured_at=earlier)
    )
    assert parsed.measured_at < parsed.checked_at
    assert parsed.value == 12
    assert parsed.availability == "error"


def test_integer_counter_is_not_rounded_to_a_double():
    counter = 2**53 + 1
    parsed = MetricObservation.model_validate(
        metric(availability="available", value=counter, measured_at=NOW)
    )
    assert type(parsed.value) is int
    assert parsed.value == counter
    assert MetricObservation.model_validate_json(parsed.model_dump_json()).value == counter


def test_unknown_fields_do_not_silently_establish_trust():
    with pytest.raises(ValidationError):
        PublicationObservation.model_validate(publication(trusted=True))
