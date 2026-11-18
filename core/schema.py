"""PostgreSQL schema. Tenant-scoped relations use composite foreign keys."""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

metadata = sa.MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)


def identity():
    return sa.Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def created():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def tenant():
    return sa.Column(
        "organization_id",
        UUID(as_uuid=True),
        sa.ForeignKey("organizations.id"),
        nullable=False,
        index=True,
    )


def local_identity():
    return sa.UniqueConstraint("organization_id", "id")


def local_fk(column, table):
    return sa.ForeignKeyConstraint(
        ["organization_id", column], [f"{table}.organization_id", f"{table}.id"]
    )


organizations = sa.Table(
    "organizations",
    metadata,
    identity(),
    sa.Column("name", sa.String(200), nullable=False),
    created(),
)

api_keys = sa.Table(
    "api_keys",
    metadata,
    identity(),
    tenant(),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("scopes", ARRAY(sa.String(80)), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    created(),
    local_identity(),
)

personas = sa.Table(
    "personas",
    metadata,
    identity(),
    tenant(),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("description", sa.Text, nullable=False, server_default=""),
    sa.Column("is_virtual", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("country", sa.String(2)),
    sa.Column("city", sa.String(120)),
    sa.Column("timezone", sa.String(100)),
    sa.Column("locale", sa.String(35)),
    sa.Column("asn", sa.BigInteger),
    sa.Column("network_country", sa.String(2)),
    sa.Column("device_timezone", sa.String(100)),
    sa.Column("device_locale", sa.String(35)),
    created(),
    local_identity(),
)

secret_references = sa.Table(
    "secret_references",
    metadata,
    identity(),
    tenant(),
    sa.Column("provider", sa.String(40), nullable=False),
    sa.Column("reference", sa.String(500), nullable=False),
    sa.Column("purpose", sa.String(80), nullable=False),
    created(),
    local_identity(),
    sa.UniqueConstraint("organization_id", "provider", "reference"),
)

encrypted_cookies = sa.Table(
    "encrypted_cookies",
    metadata,
    identity(),
    tenant(),
    sa.Column("secret_ref_id", UUID(as_uuid=True), nullable=False, unique=True),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False),
    created(),
    local_fk("secret_ref_id", "secret_references"),
)

social_accounts = sa.Table(
    "social_accounts",
    metadata,
    identity(),
    tenant(),
    sa.Column("persona_id", UUID(as_uuid=True)),
    sa.Column("credential_ref_id", UUID(as_uuid=True)),
    sa.Column("platform", sa.String(30), nullable=False),
    sa.Column("external_id", sa.String(200), nullable=False),
    sa.Column("display_name", sa.String(200), nullable=False),
    sa.Column("login", sa.String(200)),
    sa.Column("status", sa.String(30), nullable=False, server_default="disconnected"),
    sa.Column("authorization_confirmed_at", sa.DateTime(timezone=True)),
    created(),
    local_identity(),
    local_fk("persona_id", "personas"),
    local_fk("credential_ref_id", "secret_references"),
    sa.UniqueConstraint("organization_id", "platform", "external_id"),
    sa.UniqueConstraint("organization_id", "platform", "login"),
    sa.CheckConstraint("platform IN ('instagram','youtube','tiktok')", name="platform"),
    sa.CheckConstraint(
        "status IN ('disconnected','connected','needs_attention','disabled')", name="status"
    ),
    sa.CheckConstraint(
        "status <> 'connected' OR (authorization_confirmed_at IS NOT NULL AND credential_ref_id IS NOT NULL)",
        name="connected_authorized",
    ),
)

assets = sa.Table(
    "assets",
    metadata,
    identity(),
    tenant(),
    sa.Column("object_key", sa.String(500), nullable=False),
    sa.Column("sha256", sa.String(64), nullable=False),
    sa.Column("mime_type", sa.String(100), nullable=False),
    sa.Column("byte_size", sa.BigInteger, nullable=False),
    created(),
    local_identity(),
    sa.UniqueConstraint("organization_id", "object_key"),
    sa.CheckConstraint("byte_size > 0", name="positive_size"),
    sa.CheckConstraint("sha256 ~ '^[a-f0-9]{64}$'", name="sha256"),
)

publications = sa.Table(
    "publications",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("asset_id", UUID(as_uuid=True), nullable=False),
    sa.Column("caption", sa.Text, nullable=False, server_default=""),
    sa.Column("scheduled_at", sa.DateTime(timezone=True)),
    sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
    sa.Column("external_post_id", sa.String(200)),
    sa.Column("verified_at", sa.DateTime(timezone=True)),
    sa.Column("error_code", sa.String(100)),
    created(),
    local_identity(),
    local_fk("account_id", "social_accounts"),
    local_fk("asset_id", "assets"),
    sa.CheckConstraint(
        "status IN ('draft','scheduled','processing','unknown','published','failed','cancelled')",
        name="status",
    ),
    sa.CheckConstraint(
        "status <> 'published' OR (external_post_id IS NOT NULL AND verified_at IS NOT NULL)",
        name="verified_result",
    ),
    sa.UniqueConstraint("organization_id", "account_id", "external_post_id"),
)
sa.Index("ix_publications_schedule", publications.c.status, publications.c.scheduled_at)

tasks = sa.Table(
    "tasks",
    metadata,
    identity(),
    tenant(),
    sa.Column("publication_id", UUID(as_uuid=True)),
    sa.Column("kind", sa.String(40), nullable=False),
    sa.Column("status", sa.String(30), nullable=False, server_default="queued"),
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column(
        "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    sa.Column("lease_until", sa.DateTime(timezone=True)),
    sa.Column("payload", JSONB, nullable=False, server_default="{}"),
    created(),
    local_identity(),
    local_fk("publication_id", "publications"),
    sa.CheckConstraint(
        "kind IN ('publish','reconcile','collect_metrics','manual_review')", name="kind"
    ),
    sa.CheckConstraint(
        "status IN ('queued','running','completed','failed','cancelled')", name="status"
    ),
    sa.CheckConstraint("attempts >= 0", name="attempts"),
)
sa.Index("ix_tasks_dispatch", tasks.c.status, tasks.c.available_at)

metric_snapshots = sa.Table(
    "metric_snapshots",
    metadata,
    identity(),
    tenant(),
    sa.Column("publication_id", UUID(as_uuid=True), nullable=False),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("metrics", JSONB, nullable=False),
    created(),
    local_fk("publication_id", "publications"),
    sa.UniqueConstraint("organization_id", "publication_id", "observed_at"),
)

audit_events = sa.Table(
    "audit_events",
    metadata,
    identity(),
    tenant(),
    sa.Column("api_key_id", UUID(as_uuid=True)),
    sa.Column("request_id", sa.String(36), nullable=False),
    sa.Column("action", sa.String(100), nullable=False),
    sa.Column("entity_id", UUID(as_uuid=True)),
    sa.Column("details", JSONB, nullable=False, server_default="{}"),
    created(),
    local_fk("api_key_id", "api_keys"),
)

idempotency_requests = sa.Table(
    "idempotency_requests",
    metadata,
    identity(),
    tenant(),
    sa.Column("api_key_id", UUID(as_uuid=True), nullable=False),
    sa.Column("key", sa.String(128), nullable=False),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("status_code", sa.Integer, nullable=False),
    sa.Column("response", JSONB, nullable=False),
    created(),
    local_fk("api_key_id", "api_keys"),
    sa.UniqueConstraint("organization_id", "api_key_id", "key"),
)

webhook_endpoints = sa.Table(
    "webhook_endpoints",
    metadata,
    identity(),
    tenant(),
    sa.Column("url", sa.String(1000), nullable=False),
    sa.Column("secret_ref_id", UUID(as_uuid=True), nullable=False),
    sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.false()),
    created(),
    local_identity(),
    local_fk("secret_ref_id", "secret_references"),
    sa.CheckConstraint("url LIKE 'https://%'", name="https"),
)

outbox_events = sa.Table(
    "outbox_events",
    metadata,
    identity(),
    tenant(),
    sa.Column("event_type", sa.String(100), nullable=False),
    sa.Column("aggregate_id", UUID(as_uuid=True), nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("delivered_at", sa.DateTime(timezone=True)),
    created(),
)
sa.Index(
    "ix_outbox_undelivered",
    outbox_events.c.created_at,
    postgresql_where=outbox_events.c.delivered_at.is_(None),
)


# Stage 1/A. Keep existing table/credential identities during the additive migration.
def version_columns():
    return [
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


for table in (personas, social_accounts, secret_references):
    for column in version_columns():
        table.append_column(column)
    table.append_constraint(sa.CheckConstraint("version > 0", name="positive_version"))
for table in (personas, social_accounts):
    table.append_column(sa.Column("notes", sa.Text, nullable=False, server_default=""))
    table.append_column(sa.Column("archived_at", sa.DateTime(timezone=True)))
personas.append_column(sa.Column("locked_at", sa.DateTime(timezone=True)))
secret_references.append_column(sa.Column("revoked_at", sa.DateTime(timezone=True)))
encrypted_cookies.append_column(
    sa.Column("key_id", sa.String(80), nullable=False, server_default="legacy")
)
idempotency_requests.append_column(
    sa.Column("fingerprint_version", sa.String(40), nullable=False, server_default="legacy-v1")
)
social_accounts.c.external_id.nullable = True
for column in [
    sa.Column("lifecycle_state", sa.String(30), nullable=False, server_default="registering"),
    sa.Column("persona_confirmed_at", sa.DateTime(timezone=True)),
    sa.Column("persona_snapshot", JSONB),
    sa.Column("registered_at", sa.DateTime(timezone=True)),
    sa.Column("last_incident_at", sa.DateTime(timezone=True)),
    sa.Column("replaces_account_id", UUID(as_uuid=True)),
]:
    social_accounts.append_column(column)
social_accounts.append_constraint(local_fk("replaces_account_id", "social_accounts"))
social_accounts.append_constraint(sa.UniqueConstraint("organization_id", "replaces_account_id"))
social_accounts.append_constraint(
    sa.CheckConstraint(
        "lifecycle_state IN ('registering','warmup','active','active_anchor','quarantine','reanimate','retire')",
        name="lifecycle_state",
    )
)
social_accounts.append_constraint(
    sa.CheckConstraint(
        "persona_confirmed_at IS NULL OR (persona_id IS NOT NULL AND persona_snapshot IS NOT NULL)",
        name="confirmed_persona",
    )
)

secret_values = sa.Table(
    "secret_values",
    metadata,
    identity(),
    tenant(),
    sa.Column("secret_ref_id", UUID(as_uuid=True), nullable=False, unique=True),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False),
    sa.Column("key_id", sa.String(80), nullable=False),
    created(),
    local_fk("secret_ref_id", "secret_references"),
)

resources = sa.Table(
    "resources",
    metadata,
    identity(),
    tenant(),
    sa.Column("protocol", sa.String(10), nullable=False),
    sa.Column("host", sa.String(253), nullable=False),
    sa.Column("port", sa.Integer, nullable=False),
    sa.Column("credential_ref_id", UUID(as_uuid=True)),
    sa.Column("owner_account_id", UUID(as_uuid=True)),
    created(),
    local_identity(),
    local_fk("credential_ref_id", "secret_references"),
    local_fk("owner_account_id", "social_accounts"),
    sa.UniqueConstraint("protocol", "host", "port"),
    sa.CheckConstraint("protocol IN ('http','https','socks5')", name="protocol"),
    sa.CheckConstraint("port BETWEEN 1 AND 65535", name="port"),
)
resource_assignments = sa.Table(
    "resource_assignments",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("resource_id", UUID(as_uuid=True), nullable=False),
    sa.Column("released_at", sa.DateTime(timezone=True)),
    created(),
    local_fk("account_id", "social_accounts"),
    local_fk("resource_id", "resources"),
)
for column in (resource_assignments.c.account_id, resource_assignments.c.resource_id):
    sa.Index(
        f"uq_resource_assignments_current_{column.name}",
        column,
        unique=True,
        postgresql_where=resource_assignments.c.released_at.is_(None),
    )

account_events = sa.Table(
    "account_events",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("kind", sa.String(80), nullable=False),
    sa.Column("reason", sa.String(500), nullable=False),
    sa.Column("actor_key_id", UUID(as_uuid=True)),
    sa.Column("external_event_id", UUID(as_uuid=True)),
    sa.Column("event_hash", sa.String(64)),
    sa.Column("details", JSONB, nullable=False, server_default="{}"),
    created(),
    local_fk("account_id", "social_accounts"),
    local_fk("actor_key_id", "api_keys"),
    sa.UniqueConstraint("organization_id", "external_event_id"),
)
sa.Index("ix_account_events_account_time", account_events.c.account_id, account_events.c.created_at)

networks = sa.Table(
    "networks",
    metadata,
    tenant(),
    sa.PrimaryKeyConstraint("organization_id"),
    sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
    sa.Column("activated_at", sa.DateTime(timezone=True)),
    *version_columns(),
    sa.CheckConstraint("status IN ('draft','active','degraded')", name="status"),
    sa.CheckConstraint("version > 0", name="positive_version"),
)

budget_policies = sa.Table(
    "budget_policies",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("operation", sa.String(40), nullable=False),
    sa.Column("channel", sa.String(40), nullable=False),
    sa.Column("limit", sa.Integer, nullable=False),
    *version_columns(),
    created(),
    local_identity(),
    local_fk("account_id", "social_accounts"),
    sa.UniqueConstraint("organization_id", "account_id", "operation", "channel"),
    sa.CheckConstraint('"limit" > 0', name="positive_limit"),
    sa.CheckConstraint("version > 0", name="positive_version"),
    sa.CheckConstraint("operation IN ('publish','collect_metrics','test')", name="operation"),
)
budget_entries = sa.Table(
    "budget_entries",
    metadata,
    identity(),
    tenant(),
    sa.Column("policy_id", UUID(as_uuid=True), nullable=False),
    sa.Column("operation_key", sa.String(128), nullable=False),
    sa.Column("units", sa.Integer, nullable=False),
    sa.Column("status", sa.String(20), nullable=False, server_default="reserved"),
    sa.Column("committed_at", sa.DateTime(timezone=True)),
    *version_columns(),
    created(),
    local_fk("policy_id", "budget_policies"),
    sa.UniqueConstraint("organization_id", "operation_key"),
    sa.CheckConstraint("units > 0", name="positive_units"),
    sa.CheckConstraint("version > 0", name="positive_version"),
    sa.CheckConstraint("status IN ('reserved','unknown','committed','released')", name="status"),
    sa.CheckConstraint("(status = 'committed') = (committed_at IS NOT NULL)", name="commit_time"),
)
sa.Index(
    "ix_budget_entries_policy_status_time",
    budget_entries.c.policy_id,
    budget_entries.c.status,
    budget_entries.c.committed_at,
)

bulk_previews = sa.Table(
    "bulk_previews",
    metadata,
    identity(),
    tenant(),
    sa.Column("api_key_id", UUID(as_uuid=True), nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("results", JSONB, nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("consumed_at", sa.DateTime(timezone=True)),
    created(),
    local_fk("api_key_id", "api_keys"),
)

# Contento SSO. Local development tenants are deliberately not backfilled.
workspace_bindings = sa.Table(
    "workspace_bindings",
    metadata,
    tenant(),
    sa.PrimaryKeyConstraint("organization_id"),
    sa.Column("workspace_id", sa.String(200), nullable=False, unique=True),
    sa.Column("issuer", sa.String(500), nullable=False),
    sa.Column("name", sa.String(200), nullable=False),
    created(),
)
user_grants = sa.Table(
    "user_grants",
    metadata,
    identity(),
    tenant(),
    sa.Column("contento_user_id", sa.String(200), nullable=False),
    sa.Column("scopes", ARRAY(sa.String(80)), nullable=False),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    created(),
    local_identity(),
    sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
    sa.UniqueConstraint("organization_id", "contento_user_id"),
)
oauth_flows = sa.Table(
    "oauth_flows",
    metadata,
    sa.Column("state_hash", sa.String(64), primary_key=True),
    sa.Column("browser_hash", sa.String(64), nullable=False),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False),
    sa.Column("key_id", sa.String(80), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("consumed_at", sa.DateTime(timezone=True)),
    created(),
)
user_sessions = sa.Table(
    "user_sessions",
    metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    tenant(),
    sa.Column("user_id", UUID(as_uuid=True), nullable=False),
    sa.Column("grant_version", sa.Integer, nullable=False),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False),
    sa.Column("key_id", sa.String(80), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    created(),
    local_fk("user_id", "user_grants"),
)
for table, user_column, key_column in (
    (audit_events, "user_id", "api_key_id"),
    (idempotency_requests, "user_id", "api_key_id"),
    (bulk_previews, "user_id", "api_key_id"),
    (account_events, "actor_user_id", "actor_key_id"),
):
    table.append_column(sa.Column(user_column, UUID(as_uuid=True)))
    table.append_constraint(local_fk(user_column, "user_grants"))
    table.c[key_column].nullable = True
    table.append_constraint(
        sa.CheckConstraint(
            f"NOT ({key_column} IS NOT NULL AND {user_column} IS NOT NULL)", name="one_actor_type"
        )
    )
    if table in (idempotency_requests, bulk_previews):
        table.append_constraint(
            sa.CheckConstraint(
                f"{key_column} IS NOT NULL OR {user_column} IS NOT NULL", name="actor_required"
            )
        )
idempotency_requests.append_constraint(sa.UniqueConstraint("organization_id", "user_id", "key"))


# Stage 0 v1.7: references to Contento-owned entities, never another publication queue.
networks.append_column(sa.Column("planned_size", sa.Integer))
networks.append_column(
    sa.Column("degraded_below_percent", sa.Integer, nullable=False, server_default="60")
)
networks.append_constraint(
    sa.CheckConstraint("planned_size IS NULL OR planned_size > 0", name="positive_planned_size")
)
networks.append_constraint(
    sa.CheckConstraint("degraded_below_percent BETWEEN 1 AND 100", name="degradation_percent")
)

contento_account_links = sa.Table(
    "contento_account_links",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("contento_account_id", sa.String(200), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    created(),
    local_identity(),
    local_fk("account_id", "social_accounts"),
    sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
    sa.CheckConstraint("contento_account_id ~ '^[^[:space:]]+$'", name="external_id_nonempty"),
)
for column in (
    contento_account_links.c.account_id,
    contento_account_links.c.contento_account_id,
):
    sa.Index(
        f"uq_contento_links_active_{column.name}",
        contento_account_links.c.organization_id,
        column,
        unique=True,
        postgresql_where=contento_account_links.c.revoked_at.is_(None),
    )

contento_media_references = sa.Table(
    "contento_media_references",
    metadata,
    identity(),
    tenant(),
    sa.Column("script_id", sa.String(200), nullable=False),
    sa.Column("source_kind", sa.String(30), nullable=False),
    sa.Column("source_job_id", sa.String(200), nullable=False),
    created(),
    local_identity(),
    sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
    sa.UniqueConstraint("organization_id", "source_kind", "source_job_id"),
    sa.CheckConstraint("source_kind IN ('video_job','render_job')", name="source_kind"),
    sa.CheckConstraint(
        "script_id ~ '^[^[:space:]]+$' AND source_job_id ~ '^[^[:space:]]+$'",
        name="external_ids_nonempty",
    ),
)

contento_publication_references = sa.Table(
    "contento_publication_references",
    metadata,
    identity(),
    tenant(),
    sa.Column("contento_publication_id", sa.String(200), nullable=False),
    sa.Column("account_link_id", UUID(as_uuid=True), nullable=False),
    sa.Column("media_reference_id", UUID(as_uuid=True), nullable=False),
    created(),
    local_identity(),
    local_fk("account_link_id", "contento_account_links"),
    local_fk("media_reference_id", "contento_media_references"),
    sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
    sa.UniqueConstraint("organization_id", "contento_publication_id"),
    sa.CheckConstraint("contento_publication_id ~ '^[^[:space:]]+$'", name="external_id_nonempty"),
)

# Approved v1.8: a dedicated workspace key authenticates a server report source.
execution_sources = sa.Table(
    "execution_sources",
    metadata,
    identity(),
    tenant(),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("api_key_id", UUID(as_uuid=True), nullable=False, unique=True),
    sa.Column("kind", sa.String(40), nullable=False, server_default="contento_container"),
    sa.Column("mode", sa.String(20), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    created(),
    *version_columns(),
    local_identity(),
    local_fk("api_key_id", "api_keys"),
    sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
    sa.CheckConstraint("kind = 'contento_container'", name="source_kind"),
    sa.CheckConstraint("mode IN ('synthetic','live')", name="source_mode"),
    sa.CheckConstraint("version > 0", name="positive_version"),
    sa.CheckConstraint("length(btrim(name)) > 0", name="name_nonempty"),
)

resource_assignments.append_constraint(
    sa.UniqueConstraint(
        "organization_id",
        "id",
        "account_id",
        "resource_id",
        name="uq_resource_assignment_observation_binding",
    )
)
execution_observation_records = sa.Table(
    "execution_observation_records",
    metadata,
    identity(),
    tenant(),
    sa.Column("source_id", UUID(as_uuid=True), nullable=False),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("resource_id", UUID(as_uuid=True), nullable=False),
    sa.Column("assignment_id", UUID(as_uuid=True), nullable=False),
    sa.Column("credential_ref_id", UUID(as_uuid=True)),
    sa.Column("credential_version", sa.Integer),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column(
        "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("network", JSONB(none_as_null=True)),
    sa.Column("container", JSONB(none_as_null=True)),
    sa.Column("error_code", sa.String(40)),
    sa.Column("payload_hash", sa.String(64), nullable=False),
    local_identity(),
    local_fk("source_id", "execution_sources"),
    local_fk("account_id", "social_accounts"),
    local_fk("resource_id", "resources"),
    local_fk("credential_ref_id", "secret_references"),
    sa.ForeignKeyConstraint(
        ["organization_id", "assignment_id", "account_id", "resource_id"],
        [
            f"resource_assignments.{c}"
            for c in ("organization_id", "id", "account_id", "resource_id")
        ],
        name="fk_observation_assignment_binding",
    ),
    sa.CheckConstraint("status IN ('success','error')", name="observation_status"),
    sa.CheckConstraint(
        "(credential_ref_id IS NULL AND credential_version IS NULL) OR "
        "(credential_ref_id IS NOT NULL AND credential_version IS NOT NULL AND credential_version > 0)",
        name="credential_pair",
    ),
    sa.CheckConstraint(
        "(status = 'success' AND network IS NOT NULL AND container IS NOT NULL AND error_code IS NULL) OR "
        "(status = 'error' AND network IS NULL AND container IS NULL AND error_code IS NOT NULL)",
        name="observation_outcome",
    ),
    sa.CheckConstraint(
        "error_code IS NULL OR error_code IN ('connection_failed','authentication_failed','timeout',"
        "'network_facts_unavailable','container_facts_unavailable')",
        name="observation_error",
    ),
    sa.CheckConstraint("payload_hash ~ '^[a-f0-9]{64}$'", name="payload_hash"),
)
sa.Index(
    "ix_observation_latest",
    execution_observation_records.c.organization_id,
    execution_observation_records.c.account_id,
    execution_observation_records.c.source_id,
    execution_observation_records.c.observed_at,
)

# Stage 0 v1.9: storage contract only; no second publisher or active dispatch handler.
publication_signing_keys = sa.Table(
    "publication_signing_keys",
    metadata,
    identity(),
    tenant(),
    sa.Column("secret_ref_id", UUID(as_uuid=True), nullable=False),
    sa.Column("secret_version", sa.Integer, nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    created(),
    local_identity(),
    local_fk("secret_ref_id", "secret_references"),
    sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
    sa.UniqueConstraint("organization_id", "secret_ref_id", "secret_version"),
    sa.CheckConstraint("secret_version > 0", name="positive_secret_version"),
)
budget_entries.append_constraint(local_identity())
execution_observation_records.append_constraint(
    sa.UniqueConstraint(
        "organization_id",
        "id",
        "account_id",
        "source_id",
        name="uq_observation_admission_binding",
    )
)
publication_admissions = sa.Table(
    "publication_admissions",
    metadata,
    identity(),
    tenant(),
    sa.Column("publication_ref_id", UUID(as_uuid=True), nullable=False, unique=True),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("executor_id", UUID(as_uuid=True), nullable=False),
    sa.Column("observation_id", UUID(as_uuid=True), nullable=False),
    sa.Column("budget_entry_id", UUID(as_uuid=True), nullable=False, unique=True),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("resource_binding", JSONB, nullable=False),
    sa.Column("phase", sa.String(30), nullable=False, server_default="reserved"),
    sa.Column(
        "reserved_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    sa.Column("dispatch_id", UUID(as_uuid=True), unique=True),
    sa.Column("dispatch_authorized_at", sa.DateTime(timezone=True)),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    sa.Column("latest_result_revision", sa.Integer, nullable=False, server_default="0"),
    *version_columns(),
    local_identity(),
    local_fk("publication_ref_id", "contento_publication_references"),
    local_fk("account_id", "social_accounts"),
    local_fk("executor_id", "execution_sources"),
    local_fk("budget_entry_id", "budget_entries"),
    sa.ForeignKeyConstraint(
        ["organization_id", "observation_id", "account_id", "executor_id"],
        [
            f"execution_observation_records.{c}"
            for c in ("organization_id", "id", "account_id", "source_id")
        ],
        name="fk_admission_observation_binding",
    ),
    sa.CheckConstraint(
        "phase IN ('reserved','dispatch_authorized','awaiting_result','confirmed','not_published','revoked')",
        name="admission_phase",
    ),
    sa.CheckConstraint("version > 0 AND latest_result_revision >= 0", name="admission_versions"),
    sa.CheckConstraint(
        "(dispatch_id IS NULL) = (dispatch_authorized_at IS NULL)", name="dispatch_pair"
    ),
    sa.CheckConstraint(
        "phase NOT IN ('dispatch_authorized','awaiting_result','confirmed') OR dispatch_id IS NOT NULL",
        name="dispatch_required",
    ),
    sa.CheckConstraint(
        "phase NOT IN ('reserved','revoked') OR dispatch_id IS NULL", name="unstarted_phase"
    ),
    sa.CheckConstraint("phase <> 'revoked' OR revoked_at IS NOT NULL", name="revocation_time"),
    sa.CheckConstraint("request_hash ~ '^[a-f0-9]{64}$'", name="request_hash"),
)
publication_result_receipts = sa.Table(
    "publication_result_receipts",
    metadata,
    identity(),
    tenant(),
    sa.Column("admission_id", UUID(as_uuid=True), nullable=False),
    sa.Column("signing_key_id", UUID(as_uuid=True), nullable=False),
    sa.Column("revision", sa.Integer, nullable=False),
    sa.Column("outcome", sa.String(30), nullable=False),
    sa.Column("disposition", sa.String(20), nullable=False),
    sa.Column("body", sa.Text, nullable=False),
    sa.Column("body_sha256", sa.String(64), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column(
        "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    local_identity(),
    local_fk("admission_id", "publication_admissions"),
    local_fk("signing_key_id", "publication_signing_keys"),
    sa.UniqueConstraint("organization_id", "admission_id", "revision"),
    sa.CheckConstraint("revision > 0", name="positive_revision"),
    sa.CheckConstraint("outcome IN ('verified_post','no_post','unknown')", name="result_outcome"),
    sa.CheckConstraint("disposition IN ('applied','outdated')", name="result_disposition"),
    sa.CheckConstraint("octet_length(body) BETWEEN 2 AND 1048576", name="body_size"),
    sa.CheckConstraint("body_sha256 ~ '^[a-f0-9]{64}$'", name="body_sha256"),
)


# Stage 0 storage contracts. All references to accounts and tasks are workspace-local.
def workspace_binding_fk():
    return sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"])


account_profiles = sa.Table(
    "account_profiles",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("profile_ref", sa.String(200), nullable=False),
    created(),
    workspace_binding_fk(),
    local_fk("account_id", "social_accounts"),
    sa.UniqueConstraint("organization_id", "account_id"),
    sa.UniqueConstraint("organization_id", "profile_ref"),
    sa.UniqueConstraint("organization_id", "account_id", "id"),
    sa.CheckConstraint("length(trim(profile_ref)) > 0", name="nonempty_profile_ref"),
)

profile_sessions = sa.Table(
    "profile_sessions",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("profile_id", UUID(as_uuid=True), nullable=False),
    sa.Column("ended_at", sa.DateTime(timezone=True)),
    created(),
    sa.ForeignKeyConstraint(
        ["organization_id", "account_id", "profile_id"],
        ["account_profiles.organization_id", "account_profiles.account_id", "account_profiles.id"],
    ),
    sa.CheckConstraint("ended_at IS NULL OR ended_at >= created_at", name="session_time"),
)
sa.Index(
    "uq_profile_session_open",
    "organization_id",
    "profile_id",
    unique=True,
    postgresql_where=profile_sessions.c.ended_at.is_(None),
    _table=profile_sessions,
)

account_plans = sa.Table(
    "account_plans",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("starts_on", sa.Date, nullable=False),
    sa.Column("ends_on", sa.Date, nullable=False),
    created(),
    workspace_binding_fk(),
    local_fk("account_id", "social_accounts"),
    sa.UniqueConstraint("organization_id", "account_id", "id"),
    sa.CheckConstraint("ends_on >= starts_on", name="plan_dates"),
)

account_plan_days = sa.Table(
    "account_plan_days",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("plan_id", UUID(as_uuid=True), nullable=False),
    sa.Column("day_number", sa.SmallInteger, nullable=False),
    sa.Column("unit_limit", sa.Integer, nullable=False),
    sa.ForeignKeyConstraint(
        ["organization_id", "account_id", "plan_id"],
        ["account_plans.organization_id", "account_plans.account_id", "account_plans.id"],
    ),
    sa.UniqueConstraint("organization_id", "plan_id", "day_number"),
    sa.UniqueConstraint("organization_id", "account_id", "id"),
    sa.CheckConstraint("day_number BETWEEN 1 AND 14 AND unit_limit >= 0", name="day_budget"),
)

account_job_records = sa.Table(
    "account_job_records",
    metadata,
    identity(),
    tenant(),
    sa.Column("account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("plan_day_id", UUID(as_uuid=True)),
    sa.Column("task_id", UUID(as_uuid=True), nullable=False),
    sa.Column("activity", sa.String(80), nullable=False),
    sa.Column("outcome", sa.String(20), nullable=False, server_default="pending"),
    sa.Column("resolved_at", sa.DateTime(timezone=True)),
    created(),
    workspace_binding_fk(),
    local_fk("account_id", "social_accounts"),
    local_fk("task_id", "tasks"),
    sa.ForeignKeyConstraint(
        ["organization_id", "account_id", "plan_day_id"],
        [
            "account_plan_days.organization_id",
            "account_plan_days.account_id",
            "account_plan_days.id",
        ],
    ),
    sa.UniqueConstraint("organization_id", "task_id"),
    sa.CheckConstraint("length(trim(activity)) > 0", name="activity_required"),
    sa.CheckConstraint(
        "outcome IN ('pending','completed','skipped','failed') AND ((outcome = 'pending') = (resolved_at IS NULL))",
        name="resolved_outcome",
    ),
)

account_pair_assessments = sa.Table(
    "account_pair_assessments",
    metadata,
    identity(),
    tenant(),
    sa.Column("first_account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("second_account_id", UUID(as_uuid=True), nullable=False),
    sa.Column("score", sa.SmallInteger, nullable=False),
    sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
    created(),
    workspace_binding_fk(),
    sa.ForeignKeyConstraint(
        ["organization_id", "first_account_id"],
        ["social_accounts.organization_id", "social_accounts.id"],
        name="fk_pair_first_account_id",
    ),
    sa.ForeignKeyConstraint(
        ["organization_id", "second_account_id"],
        ["social_accounts.organization_id", "social_accounts.id"],
        name="fk_pair_second_account_id",
    ),
    sa.UniqueConstraint("organization_id", "first_account_id", "second_account_id", "assessed_at"),
    sa.CheckConstraint("first_account_id < second_account_id", name="canonical_pair"),
    sa.CheckConstraint("score BETWEEN 0 AND 100", name="score_range"),
)
