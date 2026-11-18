"""Synthetic contract checks only: no collector, DB, auth server or external calls."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from core.execution_observations import (
    OBSERVATION_LIFETIME,
    ExecutionBinding,
    ExecutionObservation,
    assess_observation,
    export_schema,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = json.loads((ROOT / "fixtures/contracts/execution-observation.json").read_text())
MEASURED = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)


def observation(**changes):
    payload = deepcopy(EXAMPLE["payload"])
    payload.update(changes)
    return ExecutionObservation.model_validate(payload)


def assess(report, **changes):
    arguments = {
        "expected_binding": observation().binding,
        "authenticated_executor_id": observation().binding.executor_id,
        "now": MEASURED + timedelta(minutes=1),
    }
    arguments.update(changes)
    return assess_observation(report, **arguments)


def test_documented_schema_and_example_roundtrip():
    assert (
        ROOT / "docs/contracts/execution-observation.schema.json"
    ).read_text() == export_schema()
    parsed = observation()
    assert ExecutionObservation.model_validate_json(parsed.model_dump_json()) == parsed
    assert OBSERVATION_LIFETIME == timedelta(minutes=15)


@pytest.mark.parametrize(
    ("age", "status"),
    [
        (timedelta(microseconds=-1), "clock_invalid"),
        (timedelta(0), "usable"),
        (timedelta(minutes=15, microseconds=-1), "usable"),
        (timedelta(minutes=15), "stale"),
        (timedelta(days=1), "stale"),
    ],
)
def test_measurement_age_boundary(age, status):
    result = assess(observation(), now=MEASURED + age)
    assert result.status == status
    assert result.usable is (status == "usable")


def test_replaying_the_same_report_cannot_refresh_measurement_age():
    report = observation()
    first = assess(report, now=MEASURED + timedelta(seconds=1))
    replay = assess(
        ExecutionObservation.model_validate_json(report.model_dump_json()),
        now=MEASURED + timedelta(minutes=16),
    )
    assert first.usable and not replay.usable
    assert first.expires_at == replay.expires_at == MEASURED + timedelta(minutes=15)


def test_timezone_offsets_compare_absolute_time():
    report = observation(observed_at="2026-11-18T13:00:00+03:00")
    assert assess(report, now=MEASURED).usable
    assert assess(report, now=MEASURED + timedelta(minutes=15)).status == "stale"


def test_missing_report_resource_and_source_are_not_success():
    report = observation()
    assert assess(None).status == "missing"
    assert assess(report, expected_binding=None).status == "missing_resource"
    assert assess(report, authenticated_executor_id=None).status == "untrusted_source"
    assert assess(report, authenticated_executor_id=UUID(int=99)).status == "untrusted_source"


@pytest.mark.parametrize("field", ["organization_id", "account_id", "executor_id"])
def test_claims_cannot_be_reused_for_another_trusted_binding(field):
    report = observation()
    expected = report.binding.model_copy(update={field: UUID(int=99)})
    result = assess(report, expected_binding=expected)
    assert result.status == "binding_mismatch"
    assert not result.usable


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("resource_id", UUID(int=99)),
        ("assignment_id", UUID(int=99)),
        ("credential_ref_id", UUID(int=99)),
        ("credential_version", 2),
    ],
)
def test_replacement_reassignment_or_secret_change_invalidates_facts(field, value):
    report = observation()
    expected = report.binding.model_copy(update={field: value})
    assert assess(report, expected_binding=expected).status == "resource_changed"


def test_container_facts_describe_server_without_mutating_persona():
    payload = deepcopy(EXAMPLE["payload"])
    payload["container"] = {"timezone": "Etc/UTC", "locale": "en-US"}
    report = ExecutionObservation.model_validate(payload)
    original = report.model_dump_json()
    assert assess(report).usable
    assert report.model_dump_json() == original
    # No persona fields, state changes or implicit conversion into phone observations.


def test_reported_failure_blocks_even_while_previous_success_is_fresh():
    success = observation()
    failure = observation(status="error", network=None, container=None, error_code="timeout")
    assert assess(success).usable
    assert assess(failure).status == "report_error"


def test_no_secret_proxy_is_valid_with_explicit_null_credential_pair():
    payload = deepcopy(EXAMPLE["payload"])
    payload["binding"].update(credential_ref_id=None, credential_version=None)
    report = ExecutionObservation.model_validate(payload)
    assert assess(report, expected_binding=report.binding).usable


@pytest.mark.parametrize("field", ["credential_ref_id", "credential_version"])
def test_incomplete_credential_identity_is_rejected(field):
    payload = deepcopy(EXAMPLE["payload"]["binding"])
    payload[field] = None
    with pytest.raises(ValidationError):
        ExecutionBinding.model_validate(payload)


@pytest.mark.parametrize(
    "changes",
    [
        {"network": None},
        {"container": None},
        {"error_code": "timeout"},
        {"status": "error"},
        {"status": "error", "network": None, "container": None, "error_code": "raw exception"},
        {"source_kind": "phone"},
        {"observed_at": "2026-11-18T10:00:00"},
        {"expires_at": "2030-01-01T00:00:00Z"},
        {"proxy_password": "must-not-be-in-report"},
        {"persona_timezone": "Europe/Moscow"},
    ],
)
def test_unverifiable_or_ambiguous_claims_are_rejected(changes):
    with pytest.raises(ValidationError):
        observation(**changes)


@pytest.mark.parametrize(
    ("group", "field", "value"),
    [
        ("network", "exit_ip", "not-an-ip"),
        ("network", "country", "ZZ"),
        ("network", "asn", True),
        ("network", "asn", "64496"),
        ("network", "asn", 0),
        ("network", "asn", 4294967296),
        ("network", "source", " "),
        ("container", "timezone", "../etc/passwd"),
        ("container", "locale", "invalid_locale"),
    ],
)
def test_fact_types_and_ranges(group, field, value):
    payload = deepcopy(EXAMPLE["payload"])
    payload[group][field] = value
    with pytest.raises(ValidationError):
        ExecutionObservation.model_validate(payload)


def test_naive_core_clock_cannot_accidentally_approve():
    with pytest.raises(ValueError, match="timezone-aware"):
        assess(observation(), now=MEASURED.replace(tzinfo=None))
