"""Internal encrypted-secret provider. No public plaintext read endpoint."""

import base64
import hmac
import json
import re
import uuid
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import insert, select, update

from core import commands as cmd
from core.config import settings
from core.errors import AppError
from core.schema import encrypted_cookies, secret_references, secret_values


def unavailable():
    return AppError(503, "E_SECRET_STORAGE_UNAVAILABLE", "Secret storage is unavailable.")


def keyring():
    config = settings()
    try:
        raw = (
            json.loads(config.secret_keyring_json.get_secret_value())
            if config.secret_keyring_json
            else {}
        )
        if not isinstance(raw, dict) or "legacy" in raw:
            raise ValueError()
        if config.cookie_encryption_key:
            raw["legacy"] = config.cookie_encryption_key.get_secret_value()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", config.secret_active_key_id):
            raise ValueError()
        keys = {}
        for name, key in raw.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
                raise ValueError()
            keys[name] = Fernet(key.encode("ascii"))
        if config.secret_active_key_id not in keys:
            raise ValueError()
        return config.secret_active_key_id, keys
    except (ValueError, TypeError, AttributeError, UnicodeError):
        raise unavailable() from None


def fingerprint_key():
    value = settings().import_fingerprint_key
    try:
        raw = base64.b64decode(value.get_secret_value(), altchars=b"-_", validate=True)
        if len(raw) != 32:
            raise ValueError()
        return raw
    except (ValueError, TypeError, AttributeError):
        raise unavailable() from None


def secret_payload(body, version):
    if version != "secret-v2":
        raise AppError(409, "E_IDEMPOTENCY_CONFLICT", "Key was used for a different request type.")
    values = body.model_dump(mode="json", exclude_unset=True, exclude={"value"})
    values["value_fingerprint"] = hmac.digest(
        fingerprint_key(), body.value.get_secret_value().encode(), "sha256"
    ).hex()
    return values


class SecretProvider(Protocol):
    def read(self, session, org, reference_id, purpose): ...
    def store(self, session, org, reference_id, purpose, value): ...


class PostgresSecretProvider:
    def store(self, session, org, reference_id, purpose, value):
        key_id, keys = keyring()
        envelope = {
            "organization_id": str(org),
            "reference_id": str(reference_id),
            "purpose": purpose,
        }
        envelope["cookies" if purpose == "account_cookies" else "value"] = value
        ciphertext = keys[key_id].encrypt(json.dumps(envelope, sort_keys=True).encode())
        table = encrypted_cookies if purpose == "account_cookies" else secret_values
        old = session.scalar(
            select(table.c.id).where(
                table.c.organization_id == org, table.c.secret_ref_id == reference_id
            )
        )
        if old:
            session.execute(
                update(table).where(table.c.id == old).values(ciphertext=ciphertext, key_id=key_id)
            )
        else:
            session.execute(
                insert(table).values(
                    organization_id=org,
                    secret_ref_id=reference_id,
                    ciphertext=ciphertext,
                    key_id=key_id,
                )
            )

    def read(self, session, org, reference_id, purpose):
        reference = require_reference(session, org, reference_id, purpose)
        table = encrypted_cookies if purpose == "account_cookies" else secret_values
        row = (
            session.execute(
                select(table).where(
                    table.c.organization_id == org, table.c.secret_ref_id == reference["id"]
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise unavailable()
        _, keys = keyring()
        try:
            envelope = json.loads(keys[row["key_id"]].decrypt(row["ciphertext"]))
            if envelope["organization_id"] != str(org) or envelope["reference_id"] != str(
                reference_id
            ):
                raise ValueError()
            # Pre-0004 cookie envelopes had no purpose. Only that legacy format is accepted.
            if envelope.get("purpose") != purpose and not (
                purpose == "account_cookies"
                and row["key_id"] == "legacy"
                and "purpose" not in envelope
            ):
                raise ValueError()
            return envelope["cookies" if purpose == "account_cookies" else "value"]
        except (InvalidToken, KeyError, ValueError, TypeError):
            raise unavailable() from None


provider: SecretProvider = PostgresSecretProvider()


def require_reference(session, org, identifier, purpose):
    row = cmd.get(session, secret_references, org, identifier)
    if row["purpose"] != purpose or row["provider"] != "encrypted_postgres":
        raise AppError(409, "E_SECRET_PURPOSE", "Secret is not suitable for this operation.")
    if row["revoked_at"] is not None:
        raise AppError(409, "E_SECRET_REVOKED", "Secret has been revoked.")
    return row


def metadata(row):
    return {
        k: row[k]
        for k in ("id", "purpose", "provider", "version", "revoked_at", "created_at", "updated_at")
    }


def create_value(session, org, purpose, value):
    identifier = uuid.uuid4()
    row = (
        session.execute(
            insert(secret_references)
            .values(
                id=identifier,
                organization_id=org,
                provider="encrypted_postgres",
                reference=str(identifier),
                purpose=purpose,
            )
            .returning(secret_references)
        )
        .mappings()
        .one()
    )
    provider.store(session, org, identifier, purpose, value)
    return row


def create(session, principal, body):
    row = create_value(
        session, principal.organization_id, body.purpose, body.value.get_secret_value()
    )
    return cmd.result(metadata(row), 201)


def replace_or_revoke(session, principal, identifier, body, revoke=False):
    from core.account_states import incident
    from core.schema import resource_assignments, resources, social_accounts

    org = principal.organization_id
    row = cmd.get(session, secret_references, org, identifier)
    cmd.check_version(row, body.expected_version)
    if row["purpose"] == "account_cookies" and not revoke:
        raise AppError(
            409,
            "E_SECRET_PURPOSE",
            "Cookie replacement requires a validated cookie import contract.",
        )
    require_reference(session, org, identifier, row["purpose"])
    if not revoke:
        provider.store(session, org, identifier, row["purpose"], body.value.get_secret_value())
    changed = cmd.change(
        session, secret_references, row, **({"revoked_at": cmd.now()} if revoke else {})
    )
    indirect = (
        select(resource_assignments.c.account_id)
        .join(resources, resources.c.id == resource_assignments.c.resource_id)
        .where(
            resources.c.credential_ref_id == identifier,
            resources.c.organization_id == org,
            resource_assignments.c.released_at.is_(None),
        )
    )
    accounts = (
        session.execute(
            select(social_accounts).where(
                social_accounts.c.organization_id == org,
                social_accounts.c.archived_at.is_(None),
                (social_accounts.c.credential_ref_id == identifier)
                | social_accounts.c.id.in_(indirect),
            )
        )
        .mappings()
        .all()
    )
    for account in accounts:
        incident(
            session,
            principal,
            account,
            "secret.revoked" if revoke else "secret.replaced",
            body.reason,
        )
    return cmd.result(metadata(changed))


def rotate(session, org):
    """Caller holds organization lock. Per-tenant transaction is resumable after a failure."""
    active, _ = keyring()
    count = 0
    for table, purpose_filter in ((encrypted_cookies, "account_cookies"), (secret_values, None)):
        rows = (
            session.execute(
                select(table, secret_references.c.purpose, secret_references.c.revoked_at)
                .join(secret_references, table.c.secret_ref_id == secret_references.c.id)
                .where(table.c.organization_id == org, table.c.key_id != active)
            )
            .mappings()
            .all()
        )
        for row in rows:
            # Revoked data is still encrypted and retained; rotation must cover it too.
            _, keys = keyring()
            try:
                envelope = json.loads(keys[row["key_id"]].decrypt(row["ciphertext"]))
                if envelope["organization_id"] != str(org) or envelope["reference_id"] != str(
                    row["secret_ref_id"]
                ):
                    raise ValueError()
                purpose = purpose_filter or row["purpose"]
                if (
                    envelope.get(
                        "purpose", purpose if row["key_id"] == "legacy" and purpose_filter else None
                    )
                    != purpose
                ):
                    raise ValueError()
                provider.store(
                    session,
                    org,
                    row["secret_ref_id"],
                    purpose,
                    envelope["cookies" if purpose_filter else "value"],
                )
            except (InvalidToken, KeyError, ValueError, TypeError):
                raise unavailable() from None
            count += 1
    return count
