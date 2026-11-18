"""Versioned HMAC delivery authentication; workspace authorization stays at the receiver."""

import hashlib
import hmac
import re
from datetime import datetime
from uuid import UUID

from core.errors import AppError

RESULT_PATH = "/v1/integrations/contento/results"
DELIVERY_WINDOW_SECONDS = 300
MAX_BODY_BYTES = 1048576


def signing_bytes(*, key_id: UUID, sent_at: str, body: bytes) -> bytes:
    if not isinstance(key_id, UUID):
        raise AppError(401, "E_EVENT_SIGNATURE", "Invalid result delivery authentication.")
    if not isinstance(sent_at, str) or not re.fullmatch(r"0|[1-9][0-9]{0,11}", sent_at):
        raise AppError(401, "E_EVENT_SIGNATURE", "Invalid result delivery authentication.")
    if not isinstance(body, bytes) or len(body) > MAX_BODY_BYTES:
        raise AppError(413, "E_EVENT_SIZE", "Result delivery is too large.")
    return f"contento-core.v1\nPOST\n{RESULT_PATH}\n{key_id}\n{sent_at}\n".encode("ascii") + body


def sign_result(*, secret: bytes, key_id: UUID, sent_at: str, body: bytes) -> str:
    if not isinstance(secret, bytes) or len(secret) != 32:
        raise ValueError("A dedicated 32-byte result signing key is required")
    return (
        "v1="
        + hmac.new(
            secret, signing_bytes(key_id=key_id, sent_at=sent_at, body=body), hashlib.sha256
        ).hexdigest()
    )


def verify_result(
    *, secret: bytes, key_id: UUID, sent_at: str, signature: str, body: bytes, now: datetime
) -> None:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Receiver clock must be timezone-aware")
    expected = sign_result(secret=secret, key_id=key_id, sent_at=sent_at, body=body)
    if (
        not isinstance(signature, str)
        or not re.fullmatch(r"v1=[a-f0-9]{64}", signature)
        or not hmac.compare_digest(expected, signature)
    ):
        raise AppError(401, "E_EVENT_SIGNATURE", "Invalid result delivery authentication.")
    if abs(now.timestamp() - int(sent_at)) >= DELIVERY_WINDOW_SECONDS:
        raise AppError(401, "E_EVENT_TIME", "Sign this delivery again with the current time.")
