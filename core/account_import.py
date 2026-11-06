"""Import account metadata and encrypt cookies in the same database transaction."""

import base64
import hmac
import json
import re
import uuid
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy import insert, or_, select
from sqlalchemy.exc import IntegrityError

from core.config import settings
from core.errors import AppError
from core.schema import encrypted_cookies, personas, secret_references, social_accounts
from core.secrets import create_value, fingerprint_key


class Cookie(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(min_length=1, max_length=256)
    value: SecretStr = Field(max_length=16384)
    domain: str = Field(min_length=1, max_length=253)
    path: str = Field(default="/", pattern=r"^/", max_length=2048)
    expires: float = Field(default=-1, ge=-1)
    httpOnly: bool = False
    secure: bool = False
    sameSite: Literal["Strict", "Lax", "None"] = "Lax"

    @field_validator("domain")
    @classmethod
    def valid_domain(cls, value):
        value = value.lower()
        if not re.fullmatch(r"\.?[a-z0-9]+(?:[-.][a-z0-9]+)*", value):
            raise ValueError("Invalid cookie domain")
        return value


class ImportedAccount(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    platform: Literal["instagram", "youtube", "tiktok"]
    external_id: str = Field(min_length=1, max_length=200)
    login: str = Field(min_length=1, max_length=200)
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    persona_id: uuid.UUID | None = None
    cookies: list[Cookie] = Field(min_length=1, max_length=500)

    @field_validator("login")
    @classmethod
    def normalize_login(cls, value):
        if any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError("Login must not contain whitespace")
        value = value.casefold()
        if len(value) > 200:
            raise ValueError("Normalized login is too long")
        return value

    @model_validator(mode="after")
    def valid_cookies(self):
        domains = {
            "instagram": ("instagram.com",),
            "youtube": ("youtube.com", "google.com"),
            "tiktok": ("tiktok.com",),
        }[self.platform]
        seen = set()
        for cookie in self.cookies:
            domain = cookie.domain.lstrip(".")
            if not any(domain == d or domain.endswith("." + d) for d in domains):
                raise ValueError("Cookie domain does not match platform")
            key = (cookie.name, cookie.domain, cookie.path)
            if key in seen:
                raise ValueError("Duplicate cookie")
            seen.add(key)
        return self


class AccountImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[ImportedAccount] = Field(min_length=1, max_length=100)


def cookie_cipher():
    value = settings().cookie_encryption_key
    try:
        if not value:
            raise ValueError()
        key = value.get_secret_value().encode("ascii")
        cipher = Fernet(key)
        raw = base64.urlsafe_b64decode(key)
    except (ValueError, TypeError, UnicodeError):
        raise AppError(
            503, "E_SECRET_STORAGE_UNAVAILABLE", "Cookie storage key is not configured correctly."
        ) from None
    digest_key = hmac.digest(raw, b"contento-cookie-import-fingerprint-v1", "sha256")
    return cipher, digest_key


def serialized_cookies(item):
    return [
        {**c.model_dump(exclude={"value"}), "value": c.value.get_secret_value()}
        for c in item.cookies
    ]


def import_payload(body, digest_key):
    # Idempotency must detect changed cookies without persisting an unkeyed secret hash.
    return {
        "items": [
            {
                **item.model_dump(mode="json", exclude={"cookies"}),
                "cookie_fingerprint": hmac.digest(
                    digest_key,
                    json.dumps(serialized_cookies(item), sort_keys=True).encode(),
                    "sha256",
                ).hex(),
            }
            for item in body.items
        ]
    }


def import_payload_for_version(body, version):
    if version == "legacy-v1":
        _, digest_key = cookie_cipher()
    elif version == "import-v2":
        digest_key = fingerprint_key()
    else:
        raise AppError(409, "E_IDEMPOTENCY_CONFLICT", "Key was used for a different request type.")
    return import_payload(body, digest_key)


def save_import(session, principal, body):
    org = principal.organization_id
    ids, logins = set(), set()
    for item in body.items:
        identity = (item.platform, item.external_id)
        login = (item.platform, item.login)
        if identity in ids or login in logins:
            raise AppError(409, "E_ACCOUNT_EXISTS", "Duplicate account in import.")
        ids.add(identity)
        logins.add(login)
        if item.persona_id and not session.scalar(
            select(personas.c.id).where(
                personas.c.id == item.persona_id,
                personas.c.organization_id == org,
                personas.c.archived_at.is_(None),
            )
        ):
            raise AppError(404, "E_NOT_FOUND", "Persona not found.")
        if session.scalar(
            select(social_accounts.c.id).where(
                social_accounts.c.organization_id == org,
                social_accounts.c.platform == item.platform,
                or_(
                    social_accounts.c.external_id == item.external_id,
                    social_accounts.c.login == item.login,
                ),
            )
        ):
            raise AppError(409, "E_ACCOUNT_EXISTS", "Account already exists.")
    result = []
    try:
        for item in body.items:
            identifier = uuid.uuid4()
            secret = create_value(session, org, "account_cookies", serialized_cookies(item))
            ref = secret["id"]
            session.execute(
                insert(social_accounts).values(
                    id=identifier,
                    organization_id=org,
                    platform=item.platform,
                    external_id=item.external_id,
                    display_name=item.display_name or item.login,
                    login=item.login,
                    persona_id=item.persona_id,
                    credential_ref_id=ref,
                    status="disconnected",
                )
            )
            result.append(
                {
                    "id": str(identifier),
                    "platform": item.platform,
                    "login": item.login,
                    "status": "disconnected",
                    "has_cookies": True,
                }
            )
    except IntegrityError:
        # Includes concurrent imports; the enclosing session rolls back the entire batch.
        raise AppError(
            409, "E_ACCOUNT_CONFLICT", "Account import conflicts with existing data."
        ) from None
    return {"items": result}, 201, None


def account_metadata(row):
    return {
        k: row[k]
        for k in (
            "id",
            "platform",
            "external_id",
            "login",
            "display_name",
            "persona_id",
            "status",
            "created_at",
            "has_cookies",
            "credential_ref_id",
            "version",
            "updated_at",
            "archived_at",
            "notes",
            "lifecycle_state",
            "persona_confirmed_at",
            "registered_at",
            "last_incident_at",
            "replaces_account_id",
            "city",
            "resource_id",
        )
    }


def account_query(org):
    from core.schema import resource_assignments

    has_cookies = (
        select(encrypted_cookies.c.id)
        .join(secret_references, secret_references.c.id == encrypted_cookies.c.secret_ref_id)
        .where(
            secret_references.c.revoked_at.is_(None),
            encrypted_cookies.c.organization_id == org,
            encrypted_cookies.c.secret_ref_id == social_accounts.c.credential_ref_id,
        )
        .exists()
    )
    resource_id = (
        select(resource_assignments.c.resource_id)
        .where(
            resource_assignments.c.organization_id == org,
            resource_assignments.c.account_id == social_accounts.c.id,
            resource_assignments.c.released_at.is_(None),
        )
        .correlate(social_accounts)
        .scalar_subquery()
    )
    return (
        select(
            social_accounts,
            has_cookies.label("has_cookies"),
            personas.c.city,
            resource_id.label("resource_id"),
        )
        .outerjoin(
            personas,
            (personas.c.id == social_accounts.c.persona_id) & (personas.c.organization_id == org),
        )
        .where(social_accounts.c.organization_id == org)
    )


def replacement_payload(body, version):
    if version != "cookies-v2":
        raise AppError(409, "E_IDEMPOTENCY_CONFLICT", "Key was used for a different request type.")
    return {
        **body.model_dump(mode="json", exclude={"cookies"}),
        "cookie_fingerprint": hmac.digest(
            fingerprint_key(),
            json.dumps(serialized_cookies(body), sort_keys=True).encode(),
            "sha256",
        ).hex(),
    }


def replace_cookies(session, principal, identifier, body):
    from pydantic import ValidationError
    from sqlalchemy import update

    from core import accounts
    from core import commands as cmd
    from core.account_states import incident

    org = principal.organization_id
    account = cmd.get(session, social_accounts, org, identifier, active=True)
    cmd.check_version(account, body.expected_version)
    if not account["external_id"] or not account["login"] or account["lifecycle_state"] == "retire":
        raise AppError(
            409,
            "E_ACCOUNT_IDENTITY",
            "Cookie replacement requires an existing account identity and login.",
        )
    try:
        validated = ImportedAccount(
            platform=account["platform"],
            external_id=account["external_id"],
            login=account["login"],
            cookies=body.cookies,
        )
    except ValidationError:
        raise AppError(422, "E_VALIDATION", "Cookies do not match the account platform.") from None
    if account["credential_ref_id"]:
        old = cmd.get(session, secret_references, org, account["credential_ref_id"])
        if old["purpose"] != "account_cookies":
            raise AppError(409, "E_SECRET_PURPOSE", "Account uses a different credential type.")
        if old["revoked_at"] is None:
            cmd.change(session, secret_references, old, revoked_at=cmd.now())
    reference = create_value(session, org, "account_cookies", serialized_cookies(validated))
    session.execute(
        update(social_accounts)
        .where(social_accounts.c.id == identifier, social_accounts.c.organization_id == org)
        .values(credential_ref_id=reference["id"])
    )
    incident(session, principal, account, "cookies.replaced", body.reason)
    cmd.event(
        session,
        principal,
        identifier,
        "credentials.referenced",
        body.reason,
        {"previous_ref": account["credential_ref_id"], "new_ref": reference["id"]},
    )
    return accounts.result(session, org, identifier)
