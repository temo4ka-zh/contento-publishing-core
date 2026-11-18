import hashlib
import json
import re

from sqlalchemy import insert, select, text

from core.errors import AppError
from core.schema import audit_events, idempotency_requests, organizations


def mutate_once(
    session,
    principal,
    key,
    method,
    path,
    payload,
    request_id,
    action,
    operation,
    *,
    fingerprint_version="plain-v1",
    payload_for_version=None,
    audit_details=None,
):
    """Commit effect, audit and response together. Replays never rerun the operation."""
    if not key or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise AppError(400, "E_IDEMPOTENCY_KEY", "Provide an 8–128 character Idempotency-Key.")
    actor = "key" if principal.key_id else "user"
    lock_key = (
        f"{principal.organization_id}:{principal.key_id}:{key}"
        if principal.key_id
        else f"{principal.organization_id}:{actor}:{principal.actor_id}:{key}"
    )
    lock_id = int.from_bytes(hashlib.sha256(lock_key.encode()).digest()[:8], signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
    criteria = (
        (idempotency_requests.c.organization_id == principal.organization_id)
        & (
            (idempotency_requests.c.api_key_id == principal.key_id)
            if principal.key_id
            else (idempotency_requests.c.user_id == principal.user_id)
        )
        & (idempotency_requests.c.key == key)
    )
    prior = session.execute(select(idempotency_requests).where(criteria)).mappings().first()
    version = prior["fingerprint_version"] if prior else fingerprint_version
    fingerprint_payload = payload_for_version(version) if payload_for_version else payload
    digest = hashlib.sha256(
        json.dumps(
            [method, path, fingerprint_payload], sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    if prior:
        if prior["request_hash"] != digest:
            raise AppError(
                409, "E_IDEMPOTENCY_CONFLICT", "This key was already used for a different request."
            )
        session.commit()
        return prior["response"], prior["status_code"], True
    # One writer per organization: all domain checks see the last committed state.
    # Order is always idempotency lock, organization lock, domain writes.
    session.execute(
        select(organizations.c.id)
        .where(organizations.c.id == principal.organization_id)
        .with_for_update()
    ).scalar_one()
    body, status_code, entity_id = operation()
    session.execute(
        insert(audit_events).values(
            organization_id=principal.organization_id,
            api_key_id=principal.key_id,
            user_id=principal.user_id,
            request_id=request_id,
            action=action,
            entity_id=entity_id,
            details=audit_details(body) if callable(audit_details) else audit_details or {},
        )
    )
    session.execute(
        insert(idempotency_requests).values(
            organization_id=principal.organization_id,
            api_key_id=principal.key_id,
            user_id=principal.user_id,
            key=key,
            request_hash=digest,
            fingerprint_version=fingerprint_version,
            status_code=status_code,
            response=body,
        )
    )
    session.commit()
    return body, status_code, False
