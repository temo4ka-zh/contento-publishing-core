import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from core.config import settings
from core.schema import api_keys

SCOPES = frozenset(
    {
        "identity:read",
        "publishing:read",
        "publishing:admit",
        "publishing:admin",
        "observations:read",
        "observations:write",
        "observations:admin",
        "personas:read",
        "personas:write",
        "accounts:import",
        "accounts:read",
        "accounts:write",
        "accounts:confirm",
        "accounts:admin",
        "accounts:events",
        "accounts:transition",
        "secrets:read",
        "secrets:write",
        "secrets:admin",
        "resources:read",
        "resources:write",
        "resources:admin",
        "budgets:read",
        "budgets:write",
        "budgets:use",
    }
)


@dataclass(frozen=True)
class Principal:
    key_id: UUID | None
    organization_id: UUID
    scopes: frozenset[str]
    user_id: UUID | None = None
    workspace_id: str | None = None
    contento_user_id: str | None = None
    workspace_name: str | None = None

    @property
    def actor_id(self):
        return self.key_id or self.user_id


def hash_token(token: str) -> str:
    return hmac.new(
        settings().api_key_pepper.get_secret_value().encode(), token.encode(), hashlib.sha256
    ).hexdigest()


def generate_token() -> str:
    return "pub_" + secrets.token_urlsafe(32)


def authenticate(session, token: str) -> Principal | None:
    if not token.startswith("pub_") or len(token) > 100:
        return None
    row = (
        session.execute(select(api_keys).where(api_keys.c.token_hash == hash_token(token)))
        .mappings()
        .first()
    )
    if not row or row["revoked_at"] or row["expires_at"] <= datetime.now(UTC):
        return None
    return Principal(row["id"], row["organization_id"], frozenset(row["scopes"]))
