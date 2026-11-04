"""Import account metadata and encrypt cookies in the same database transaction."""

import base64
import hashlib
import hmac
import json
import re
import uuid
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy import insert, or_, select, text
from sqlalchemy.exc import IntegrityError

from core.config import settings
from core.errors import AppError
from core.schema import encrypted_cookies, personas, secret_references, social_accounts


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


def save_import(session, principal, body, cipher):
    org = principal.organization_id
    # A tenant lock prevents overlapping batches from acquiring unique-index locks
    # in conflicting orders. Different organizations remain independent.
    lock = int.from_bytes(
        hashlib.sha256(f"accounts-import:{org}".encode()).digest()[:8], signed=True
    )
    session.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": lock})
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
                personas.c.id == item.persona_id, personas.c.organization_id == org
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
            identifier, ref = uuid.uuid4(), uuid.uuid4()
            envelope = json.dumps(
                {
                    "organization_id": str(org),
                    "reference_id": str(ref),
                    "cookies": serialized_cookies(item),
                }
            ).encode()
            session.execute(
                insert(secret_references).values(
                    id=ref,
                    organization_id=org,
                    provider="encrypted_postgres",
                    reference=str(ref),
                    purpose="account_cookies",
                )
            )
            session.execute(
                insert(encrypted_cookies).values(
                    id=uuid.uuid4(),
                    organization_id=org,
                    secret_ref_id=ref,
                    ciphertext=cipher.encrypt(envelope),
                )
            )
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
        )
    }


def account_query(org):
    has_cookies = (
        select(encrypted_cookies.c.id)
        .where(
            encrypted_cookies.c.organization_id == org,
            encrypted_cookies.c.secret_ref_id == social_accounts.c.credential_ref_id,
        )
        .exists()
    )
    return select(social_accounts, has_cookies.label("has_cookies")).where(
        social_accounts.c.organization_id == org
    )
