"""Public contract invariants and independently generated HMAC compatibility vector."""

import hashlib
import hmac
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from api.publication_contracts import AdmissionRequest, PublicationResultEvent
from core.errors import AppError
from core.integration_failures import normalize_ingest_error, recovery_for
from core.result_signatures import sign_result, verify_result


@pytest.fixture
def event():
    post = "synthetic-post"
    now = "2026-11-18T09:00:00Z"
    return {
        "protocol_version": 1,
        "event_id": str(uuid4()),
        "admission_id": str(uuid4()),
        "executor_id": str(uuid4()),
        "revision": 1,
        "occurred_at": now,
        "dispatch_id": str(uuid4()),
        "outcome": "verified_post",
        "publication": {
            "reference": {
                "organization_id": str(uuid4()),
                "contento_workspace_id": "opaque-workspace",
                "core_account_id": str(uuid4()),
                "contento_social_account_id": "opaque-account",
                "contento_publication_id": "opaque-publication",
            },
            "publisher_status": "PUBLISHED",
            "observed_at": now,
            "platform_post_id": post,
            "published_at": now,
            "verification": {
                "status": "verified",
                "method": "provider_get",
                "platform_post_id": post,
                "verified_at": now,
                "source": "synthetic-get",
            },
        },
    }


def test_verified_post_requires_exact_same_external_post(event):
    assert PublicationResultEvent.model_validate(event).outcome == "verified_post"
    event["publication"]["verification"]["platform_post_id"] = "another-post"
    with pytest.raises(ValidationError):
        PublicationResultEvent.model_validate(event)


@pytest.mark.parametrize(
    "change",
    ["no_get", "no_post_id", "no_time", "no_dispatch", "failed_status", "unknown_with_get"],
)
def test_result_cannot_claim_success_without_evidence(event, change):
    if change == "no_get":
        event["publication"]["verification"] = {"status": "not_checked"}
    if change == "no_post_id":
        event["publication"]["platform_post_id"] = None
    if change == "no_time":
        event["publication"]["published_at"] = None
    if change == "no_dispatch":
        event["dispatch_id"] = None
    if change == "failed_status":
        event["publication"]["publisher_status"] = "FAILED"
    if change == "unknown_with_get":
        event["outcome"] = "unknown"
    with pytest.raises(ValidationError):
        PublicationResultEvent.model_validate(event)


def test_published_without_get_remains_unknown(event):
    event["publication"]["verification"] = {"status": "unavailable"}
    event["outcome"] = "unknown"
    parsed = PublicationResultEvent.model_validate(event)
    assert parsed.outcome == "unknown"
    event["outcome"] = "no_post"
    with pytest.raises(ValidationError):
        PublicationResultEvent.model_validate(event)


def test_absence_requires_evidence_not_only_failed_status(event):
    event.update(outcome="no_post", dispatch_id=None)
    event["publication"].update(
        publisher_status="FAILED",
        platform_post_id=None,
        published_at=None,
        verification={"status": "not_checked"},
    )
    with pytest.raises(ValidationError):
        PublicationResultEvent.model_validate(event)
    event["no_post_evidence"] = {
        "kind": "not_dispatched",
        "checked_at": event["occurred_at"],
        "source": "synthetic-journal",
    }
    assert PublicationResultEvent.model_validate(event).outcome == "no_post"
    event["no_post_evidence"]["kind"] = "provider_absence"
    with pytest.raises(ValidationError):
        PublicationResultEvent.model_validate(event)
    event["no_post_evidence"]["provider_status"] = "expired"
    assert PublicationResultEvent.model_validate(event).no_post_evidence.kind == "provider_absence"


@pytest.mark.parametrize(
    "field,value",
    [
        ("protocol_version", True),
        ("protocol_version", 2),
        ("revision", True),
        ("revision", 0),
        ("revision", "1"),
    ],
)
def test_protocol_and_revision_are_explicit_integers(event, field, value):
    event[field] = value
    with pytest.raises(ValidationError):
        PublicationResultEvent.model_validate(event)


def test_caller_cannot_supply_reserve_amount_or_override_eligibility(event):
    body = {
        "reference": event["publication"]["reference"],
        "media": {"kind": "video_job", "script_id": "s", "video_job_id": "v"},
        "executor_id": event["executor_id"],
    }
    assert AdmissionRequest.model_validate(body).media.kind == "video_job"
    for key, value in [("units", 0), ("eligible", True), ("budget_state", "committed")]:
        with pytest.raises(ValidationError):
            AdmissionRequest.model_validate({**body, key: value})


@pytest.fixture
def vector():
    value = json.loads(Path("fixtures/contracts/result-signature-vector.json").read_text())
    value["secret"] = bytes.fromhex(value.pop("key_hex"))
    value["key_id"] = UUID(value["key_id"])
    value["body"] = value["body"].encode()
    value.pop("purpose")
    return value


def test_signature_matches_node_crypto_utf8_vector(vector):
    args = {k: v for k, v in vector.items() if k != "signature"}
    assert sign_result(**args) == vector["signature"]
    verify_result(**vector, now=datetime.fromtimestamp(int(vector["sent_at"]), UTC))


@pytest.mark.parametrize(
    "age,accepted",
    [(0, True), (299, True), (300, False), (301, False), (-299, True), (-300, False)],
)
def test_signature_delivery_window_boundaries(vector, age, accepted):
    now = datetime.fromtimestamp(int(vector["sent_at"]), UTC) + timedelta(seconds=age)
    if accepted:
        verify_result(**vector, now=now)
    else:
        with pytest.raises(AppError) as error:
            verify_result(**vector, now=now)
        assert error.value.code == "E_EVENT_TIME"


@pytest.mark.parametrize("change", ["body", "key", "id", "time", "prefix", "path"])
def test_signature_binds_raw_body_identity_time_version_and_destination(vector, change):
    original = deepcopy(vector)
    if change == "body":
        vector["body"] += b" "
    if change == "key":
        vector["secret"] = b"x" * 32
    if change == "id":
        vector["key_id"] = uuid4()
    if change == "time":
        vector["sent_at"] = str(int(vector["sent_at"]) + 1)
    if change == "prefix":
        vector["signature"] = "v2=" + vector["signature"][3:]
    if change == "path":
        data = (
            f"contento-core.v1\nPOST\n/wrong-destination\n{vector['key_id']}\n{vector['sent_at']}\n".encode()
            + vector["body"]
        )
        vector["signature"] = "v1=" + hmac.new(vector["secret"], data, hashlib.sha256).hexdigest()
    with pytest.raises(AppError) as error:
        verify_result(**vector, now=datetime.fromtimestamp(int(original["sent_at"]), UTC))
    assert error.value.code == "E_EVENT_SIGNATURE"


@pytest.mark.parametrize("time", ["", "01", "+1", "1.0", "1\n", "9" * 1000])
def test_malformed_delivery_timestamp_is_not_coerced(vector, time):
    vector["sent_at"] = time
    with pytest.raises(AppError):
        verify_result(**vector, now=datetime.now(UTC))


def test_resigning_old_result_changes_delivery_only(vector):
    old_body = vector["body"]
    args = {**vector, "sent_at": str(int(vector["sent_at"]) + 86400)}
    args["signature"] = sign_result(**{k: v for k, v in args.items() if k != "signature"})
    verify_result(**args, now=datetime.fromtimestamp(int(args["sent_at"]), UTC))
    assert args["body"] == old_body


def test_signature_rejects_oversized_body_before_payload_processing(vector):
    vector["body"] = b"x" * 1048577
    with pytest.raises(AppError) as error:
        verify_result(**vector, now=datetime.now(UTC))
    assert error.value.code == "E_EVENT_SIZE"


def test_normalizer_never_echoes_unknown_upstream_secrets_or_conflates_quotas():
    sensitive = "token=never-echo-this"
    for payload in [
        {"error": sensitive},
        {"error": {"code": sensitive, "message": sensitive}},
        [sensitive],
    ]:
        out = normalize_ingest_error(payload, request_id="trace")
        assert out["error"]["code"] == "E_UPSTREAM_ERROR"
        assert sensitive not in json.dumps(out)
    out = normalize_ingest_error(
        {"error": {"code": "E_QUOTA_EXCEEDED", "message": sensitive, "field": sensitive}},
        request_id="trace",
    )
    assert out["error"]["code"] == "E_QUOTA_EXCEEDED"
    assert sensitive not in json.dumps(out)


@pytest.mark.parametrize("operation", ["admission", "dispatch", "notification", "reconciliation"])
def test_uncertain_effect_never_releases_or_republishes(operation):
    r = recovery_for(operation=operation, effect="possible")
    assert r.hold_budget and not r.may_repeat_publication
    assert r.next_action == ("retry_notification" if operation == "notification" else "reconcile")
