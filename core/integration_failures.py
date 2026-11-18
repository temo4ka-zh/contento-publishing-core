"""Integration error vocabulary; an HTTP status is never evidence of a side effect."""

from dataclasses import dataclass
from typing import Literal

# Contento main 465e38b, apps/api/src/lib/factory-ingest/contract.ts.
# Keep Contento quota separate from Core's publication budget.
INGEST_ERROR_CODES = frozenset(
    {
        "E_VALIDATION",
        "E_UNSUPPORTED_TYPE",
        "E_CAPTION_LONG",
        "E_BAD_HASHTAG",
        "E_TOO_MANY_HASHTAGS",
        "E_TOO_MANY_MENTIONS",
        "E_AUDIO_LICENSE",
        "E_COVER_MISSING",
        "E_ACCOUNT_UNKNOWN",
        "E_ACCOUNT_DISCONNECTED",
        "E_ACCOUNT_NOT_READY",
        "E_WINDOW_INVALID",
        "E_QUOTA_EXCEEDED",
        "E_DUP_EXTERNAL_ID",
        "E_IDEMPOTENCY_CONFLICT",
        "E_IDEMPOTENCY_IN_PROGRESS",
        "E_RATE_LIMITED",
        "E_UNAUTHORIZED",
        "E_FORBIDDEN_SCOPE",
        "E_TOO_LATE",
        "E_NOT_FOUND",
        "E_MEDIA_UNREACHABLE",
        "E_SIZE",
        "E_HASH_MISMATCH",
        "E_CONTAINER",
        "E_CODEC",
        "E_DIMENSION",
        "E_DURATION",
        "E_FPS",
        "E_COVER_INVALID",
        "E_DUP_HASH",
        "E_REVIEW_TIMEOUT",
        "E_WINDOW_EXPIRED",
        "E_PLATFORM_REJECT",
        "E_RATE_PLATFORM",
        "E_INTERNAL",
    }
)


def normalize_ingest_error(payload: object, *, request_id: str) -> dict:
    """Adapt the existing ingest envelope without echoing upstream messages/secrets.

    This is a data adapter only. It does not decide if a post happened or schedule retries.
    """
    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if not isinstance(code, str) or code not in INGEST_ERROR_CODES:
        code = "E_UPSTREAM_ERROR"
        message = "Contento returned an unrecognized error."
    elif code == "E_QUOTA_EXCEEDED":
        message = "Contento quota is exhausted; this is separate from the Core publication budget."
    else:
        message = (
            "Contento did not accept or complete the ingest operation; inspect its error code."
        )
    return {"error": {"code": code, "message": message, "request_id": request_id}}


FailureCode = Literal[
    "E_INTEGRATION_NOT_READY",
    "E_ADMISSION_UNAVAILABLE",
    "E_ACCOUNT_NOT_READY",
    "E_CONNECTION_UNAVAILABLE",
    "E_RESOURCE_CHANGED",
    "E_OBSERVATION_INVALID",
    "E_BUDGET_EXHAUSTED",
    "E_ADMISSION_REVOKED",
    "E_DISPATCH_ALREADY_AUTHORIZED",
    "E_PROVIDER_REJECTED",
    "E_EXTERNAL_OUTCOME_UNKNOWN",
    "E_RESULT_NOT_FOUND",
    "E_RESULT_CONFLICT",
    "E_EVENT_SIGNATURE",
    "E_EVENT_TIME",
    "E_EVENT_WORKSPACE",
]


@dataclass(frozen=True)
class Recovery:
    next_action: Literal["retry_check", "reconcile", "retry_notification", "none"]
    hold_budget: bool
    may_repeat_publication: bool = False


def recovery_for(
    *,
    operation: Literal["admission", "dispatch", "notification", "reconciliation"],
    effect: Literal["not_started", "possible", "verified_post", "verified_absent"],
) -> Recovery:
    """Do not turn a delivery retry, timeout or missing receipt into another post."""
    if operation not in {"admission", "dispatch", "notification", "reconciliation"}:
        raise ValueError("Unknown integration operation")
    if effect not in {"not_started", "possible", "verified_post", "verified_absent"}:
        raise ValueError("Unknown side-effect evidence")
    if operation == "notification":
        return Recovery("retry_notification", effect in {"not_started", "possible"})
    if effect == "possible":
        return Recovery("reconcile", True)
    if effect in {"verified_post", "verified_absent"}:
        return Recovery("none", False)
    return Recovery("retry_check" if operation in {"admission", "dispatch"} else "reconcile", True)
