import hashlib
import json
import re

from sqlalchemy import insert, select, text

from core.errors import AppError
from core.schema import audit_events, idempotency_requests


def mutate_once(session, principal, key, method, path, payload, request_id, action, operation):
    """Commit effect, audit and response together. Replays never rerun the operation."""
    if not key or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise AppError(400, "E_IDEMPOTENCY_KEY", "Provide an 8–128 character Idempotency-Key.")
    digest = hashlib.sha256(
        json.dumps([method, path, payload], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    lock_key = f"{principal.organization_id}:{principal.key_id}:{key}"
    lock_id = int.from_bytes(hashlib.sha256(lock_key.encode()).digest()[:8], signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
    criteria = (
        (idempotency_requests.c.organization_id == principal.organization_id)
        & (idempotency_requests.c.api_key_id == principal.key_id)
        & (idempotency_requests.c.key == key)
    )
    prior = session.execute(select(idempotency_requests).where(criteria)).mappings().first()
    if prior:
        if prior["request_hash"] != digest:
            raise AppError(
                409, "E_IDEMPOTENCY_CONFLICT", "This key was already used for a different request."
            )
        session.commit()
        return prior["response"], prior["status_code"], True
    body, status_code, entity_id = operation()
    session.execute(
        insert(audit_events).values(
            organization_id=principal.organization_id,
            api_key_id=principal.key_id,
            request_id=request_id,
            action=action,
            entity_id=entity_id,
            details={},  # Deliberately omit request bodies, tokens and persona descriptions.
        )
    )
    session.execute(
        insert(idempotency_requests).values(
            organization_id=principal.organization_id,
            api_key_id=principal.key_id,
            key=key,
            request_hash=digest,
            status_code=status_code,
            response=body,
        )
    )
    session.commit()
    return body, status_code, False
