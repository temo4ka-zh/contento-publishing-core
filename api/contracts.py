"""Stage 1/A request contracts, defined before the new HTTP handlers."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from core.account_import import Cookie
from core.persona_consistency import PersonaAttributes

Platform = Literal["instagram", "youtube", "tiktok"]
Lifecycle = Literal[
    "registering", "warmup", "active", "active_anchor", "quarantine", "reanimate", "retire"
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Version(Input):
    expected_version: int = Field(ge=1, strict=True)


class Command(Version):
    reason: str = Field(min_length=1, max_length=500)


class PersonaCreate(PersonaAttributes):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    is_virtual: bool = True


class PersonaEdit(PersonaAttributes):
    expected_version: int = Field(ge=1, strict=True)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    is_virtual: bool | None = None

    @model_validator(mode="after")
    def nonnull(self):
        if any(
            getattr(self, k) is None
            for k in self.model_fields_set & {"name", "description", "is_virtual"}
        ):
            raise ValueError("A required field cannot be null")
        if self.model_fields_set == {"expected_version"}:
            raise ValueError("No changes supplied")
        return self


class NoteEdit(Version):
    notes: str = Field(max_length=4000)


class AccountCreate(Input):
    platform: Platform
    external_id: str | None = Field(default=None, min_length=1, max_length=200)
    login: str | None = Field(default=None, min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    persona_id: UUID | None = None
    replaces_account_id: UUID | None = None

    @field_validator("login")
    @classmethod
    def normalize_login(cls, value):
        if value is None:
            return None
        from core.account_import import ImportedAccount

        return ImportedAccount.normalize_login(value)


class AccountEdit(Version):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    persona_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def nonnull(self):
        if any(getattr(self, k) is None for k in self.model_fields_set & {"display_name", "notes"}):
            raise ValueError("A required field cannot be null")
        if self.model_fields_set == {"expected_version"}:
            raise ValueError("No changes supplied")
        return self


class ConfirmPersona(Command):
    persona_expected_version: int = Field(ge=1, strict=True)


class RevisePersona(ConfirmPersona):
    persona_id: UUID


class RegistrationEvent(ConfirmPersona):
    event_id: UUID
    external_id: str = Field(min_length=1, max_length=200)
    registered_at: datetime
    source: Literal["simulation"]


class Transition(Command):
    target: Lifecycle


class SecretCreate(Input):
    purpose: Literal["proxy_credentials", "integration_token"]
    value: SecretStr = Field(min_length=1, max_length=32768)


class SecretReplace(Command):
    value: SecretStr = Field(min_length=1, max_length=32768)


class ResourceCreate(Input):
    protocol: Literal["http", "https", "socks5"]
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535, strict=True)
    credential_ref_id: UUID | None = None

    @field_validator("host")
    @classmethod
    def normalize_host(cls, value):
        import ipaddress
        import re

        value = value.rstrip(".").lower()
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
        try:
            value = value.encode("idna").decode("ascii")
        except UnicodeError:
            raise ValueError("Invalid host") from None
        if len(value) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in value.split(".")
        ):
            raise ValueError("Expected a hostname or IP address, without credentials or path")
        return value


class ResourceAssign(Command):
    resource_id: UUID


class BudgetPolicy(Input):
    account_id: UUID
    operation: Literal["publish", "collect_metrics", "test"]
    channel: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")
    limit: int = Field(ge=1, le=1_000_000, strict=True)
    expected_version: int = Field(ge=0, strict=True)


class Reserve(Input):
    policy_id: UUID
    operation_key: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    units: int = Field(default=1, ge=1, le=1_000_000, strict=True)


class Settle(Command):
    result: Literal["committed", "released", "unknown"]


class NetworkCommand(Input):
    expected_version: int = Field(ge=0, strict=True)
    reason: str = Field(min_length=1, max_length=500)


# Path names are part of the agreed interface, not generated from service function names.
NEW_OPERATIONS = [
    ("GET", "/v1/personas/{persona_id}", "personas:read", None, 200),
    ("PATCH", "/v1/personas/{persona_id}", "personas:write", PersonaEdit, 200),
    ("PATCH", "/v1/personas/{persona_id}/notes", "personas:write", NoteEdit, 200),
    ("POST", "/v1/personas/{persona_id}/archive", "personas:write", Command, 200),
    ("POST", "/v1/accounts", "accounts:write", AccountCreate, 201),
    ("PATCH", "/v1/accounts/{account_id}", "accounts:write", AccountEdit, 200),
    ("POST", "/v1/accounts/{account_id}/archive", "accounts:write", Command, 200),
    ("POST", "/v1/accounts/{account_id}/confirm-persona", "accounts:confirm", ConfirmPersona, 200),
    ("POST", "/v1/accounts/{account_id}/revise-persona", "accounts:admin", RevisePersona, 200),
    (
        "POST",
        "/v1/accounts/{account_id}/registration-events",
        "accounts:events",
        RegistrationEvent,
        200,
    ),
    ("POST", "/v1/accounts/{account_id}/transitions", "accounts:transition", Transition, 200),
    ("GET", "/v1/accounts/{account_id}/history", "accounts:read", None, 200),
    ("POST", "/v1/secrets", "secrets:write", SecretCreate, 201),
    ("GET", "/v1/secrets/{secret_id}", "secrets:read", None, 200),
    ("POST", "/v1/secrets/{secret_id}/replace", "secrets:admin", SecretReplace, 200),
    ("POST", "/v1/secrets/{secret_id}/revoke", "secrets:admin", Command, 200),
    ("POST", "/v1/resources", "resources:write", ResourceCreate, 201),
    ("GET", "/v1/resources", "resources:read", None, 200),
    ("POST", "/v1/accounts/{account_id}/resource", "resources:write", ResourceAssign, 200),
    ("POST", "/v1/accounts/{account_id}/replace-resource", "resources:admin", ResourceAssign, 200),
    ("POST", "/v1/budgets/policies", "budgets:write", BudgetPolicy, 200),
    ("GET", "/v1/budgets/{policy_id}/usage", "budgets:read", None, 200),
    ("POST", "/v1/budgets/reservations", "budgets:use", Reserve, 201),
    ("POST", "/v1/budgets/reservations/{reservation_id}/settle", "budgets:use", Settle, 200),
    ("GET", "/v1/network", "accounts:read", None, 200),
    ("POST", "/v1/network/activate", "accounts:admin", NetworkCommand, 200),
]


class PersonaOut(PersonaCreate):
    id: UUID
    organization_id: UUID
    version: int
    notes: str
    locked_at: datetime | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AccountOut(BaseModel):
    id: UUID
    platform: Platform
    external_id: str | None
    login: str | None
    display_name: str
    persona_id: UUID | None
    status: str
    lifecycle_state: Lifecycle
    version: int
    notes: str
    persona_confirmed_at: datetime | None
    registered_at: datetime | None
    last_incident_at: datetime | None
    replaces_account_id: UUID | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    has_cookies: bool
    credential_ref_id: UUID | None
    city: str | None = None
    resource_id: UUID | None = None


class SecretOut(BaseModel):
    id: UUID
    purpose: str
    provider: str
    version: int
    revoked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ResourceOut(BaseModel):
    id: UUID
    protocol: str
    host: str
    port: int
    credential_ref_id: UUID | None
    owner_account_id: UUID | None
    created_at: datetime


class ResourceList(BaseModel):
    items: list[ResourceOut]
    limit: int
    offset: int


class EventOut(BaseModel):
    id: UUID
    account_id: UUID
    kind: str
    reason: str
    actor_user_id: UUID | None = None
    actor_key_id: UUID | None
    details: dict
    created_at: datetime


class HistoryOut(BaseModel):
    items: list[EventOut]
    limit: int
    offset: int


class PolicyOut(BaseModel):
    id: UUID
    account_id: UUID
    operation: str
    channel: str
    limit: int
    version: int
    created_at: datetime
    updated_at: datetime


class UsageOut(BaseModel):
    policy: PolicyOut
    held: int
    committed: int
    available: int
    window_started_at: datetime
    as_of: datetime


class ReservationOut(BaseModel):
    id: UUID
    policy_id: UUID
    operation_key: str
    units: int
    status: str
    version: int
    created_at: datetime
    updated_at: datetime
    committed_at: datetime | None


class NetworkOut(BaseModel):
    status: str
    version: int
    active_anchors: int
    activated_at: datetime | None


def response_contract(path):
    if path.endswith("/history"):
        return HistoryOut
    if path.startswith("/v1/personas/"):
        return PersonaOut
    if path.startswith("/v1/accounts"):
        return AccountOut
    if path.startswith("/v1/secrets"):
        return SecretOut
    if path == "/v1/resources":
        return ResourceOut
    if path.endswith("/usage"):
        return UsageOut
    if path == "/v1/budgets/policies":
        return PolicyOut
    if path.startswith("/v1/budgets/reservations"):
        return ReservationOut
    return NetworkOut


class ConsistencyWarning(BaseModel):
    code: str
    message: str


class ConsistencyReport(BaseModel):
    status: Literal["warning", "incomplete", "consistent"]
    warnings: list[ConsistencyWarning]
    unverified: list[str]


class PersonaList(BaseModel):
    items: list[PersonaOut]
    limit: int
    offset: int


class AccountList(BaseModel):
    items: list[AccountOut]
    limit: int
    offset: int
    total: int
    cities: list[str]


class IdentityOut(BaseModel):
    organization_id: UUID
    key_id: UUID | None
    scopes: list[str]
    user_id: UUID | None = None
    contento_user_id: str | None = None
    workspace_id: str | None = None
    workspace_name: str | None = None
    auth_kind: Literal["api_key", "contento"] = "api_key"
    csrf_token: str | None = None


class BulkItem(Version):
    account_id: UUID


class BulkPreview(Input):
    items: list[BulkItem] = Field(min_length=1, max_length=100)
    target: Lifecycle
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_accounts(self):
        if len({item.account_id for item in self.items}) != len(self.items):
            raise ValueError("Duplicate account in batch")
        return self


class BulkApply(Input):
    preview_id: UUID


class BulkFailure(BaseModel):
    code: str
    message: str


class BulkResultItem(BaseModel):
    account_id: UUID
    before: Lifecycle | None
    target: Lifecycle
    outcome: Literal["allowed", "applied", "rejected"]
    error: BulkFailure | None = None
    account: AccountOut | None = None


class BulkPreviewOut(BaseModel):
    preview_id: UUID
    expires_at: datetime
    can_apply: bool
    items: list[BulkResultItem]


class BulkApplyOut(BaseModel):
    preview_id: UUID
    applied: int
    rejected: int
    items: list[BulkResultItem]


class CookieReplace(Command):
    # Reuse the import validator, including platform-domain and duplicate-cookie checks.
    cookies: list[Cookie] = Field(min_length=1, max_length=500)


NEW_OPERATIONS.append(
    ("POST", "/v1/accounts/{account_id}/cookies", "secrets:admin", CookieReplace, 200)
)

NEW_OPERATIONS.extend(
    [
        ("POST", "/v1/accounts/bulk/preview", "accounts:transition", BulkPreview, 200),
        ("POST", "/v1/accounts/bulk/apply", "accounts:transition", BulkApply, 200),
    ]
)


class AuthConfigOut(BaseModel):
    sso_enabled: bool
    service_login_enabled: bool


class LogoutOut(BaseModel):
    logged_out: bool
