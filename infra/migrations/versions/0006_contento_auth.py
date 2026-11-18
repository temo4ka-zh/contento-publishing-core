"""Workspace bindings and user principals; legacy key identities remain intact."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, UUID

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def stamp():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def tenant():
    return sa.Column(
        "organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
    )


def upgrade():
    op.create_table(
        "workspace_bindings",
        tenant(),
        sa.PrimaryKeyConstraint("organization_id"),
        sa.Column("workspace_id", sa.String(200), nullable=False, unique=True),
        sa.Column("issuer", sa.String(500), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        stamp(),
    )
    op.create_table(
        "user_grants",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        tenant(),
        sa.Column("contento_user_id", sa.String(200), nullable=False),
        sa.Column("scopes", ARRAY(sa.String(80)), nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        stamp(),
        sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
        sa.UniqueConstraint("organization_id", "id"),
        sa.UniqueConstraint("organization_id", "contento_user_id"),
    )
    op.create_table(
        "oauth_flows",
        sa.Column("state_hash", sa.String(64), primary_key=True),
        sa.Column("browser_hash", sa.String(64), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("key_id", sa.String(80), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        stamp(),
    )
    op.create_table(
        "user_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        tenant(),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("grant_version", sa.Integer, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("key_id", sa.String(80), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        stamp(),
        sa.ForeignKeyConstraint(
            ["organization_id", "user_id"], ["user_grants.organization_id", "user_grants.id"]
        ),
    )
    for table in ("workspace_bindings", "user_grants", "user_sessions"):
        op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])
    for table, user, key in ACTORS:
        op.add_column(table, sa.Column(user, UUID(as_uuid=True)))
        op.create_foreign_key(
            f"fk_{table}_organization_id_{user}_user_grants",
            table,
            "user_grants",
            ["organization_id", user],
            ["organization_id", "id"],
        )
        op.create_check_constraint(
            f"ck_{table}_one_actor_type", table, f"NOT ({key} IS NOT NULL AND {user} IS NOT NULL)"
        )
        if table in ("idempotency_requests", "bulk_previews"):
            op.alter_column(table, key, nullable=True)
            op.create_check_constraint(
                f"ck_{table}_actor_required", table, f"{key} IS NOT NULL OR {user} IS NOT NULL"
            )
    op.create_unique_constraint(
        "uq_idempotency_requests_organization_id_user_id_key",
        "idempotency_requests",
        ["organization_id", "user_id", "key"],
    )


ACTORS = [
    ("audit_events", "user_id", "api_key_id"),
    ("idempotency_requests", "user_id", "api_key_id"),
    ("bulk_previews", "user_id", "api_key_id"),
    ("account_events", "actor_user_id", "actor_key_id"),
]


def downgrade():
    # Do not silently erase user audit/history to make an incompatible downgrade succeed.
    conn = op.get_bind()
    if conn.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM workspace_bindings)")) or any(
        conn.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {t} WHERE {u} IS NOT NULL)"))
        for t, u, _ in ACTORS
    ):
        raise RuntimeError(
            "SSO actor records exist; export/restore a reviewed backup before downgrade."
        )
    op.drop_constraint(
        "uq_idempotency_requests_organization_id_user_id_key",
        "idempotency_requests",
        type_="unique",
    )
    for table, user, key in reversed(ACTORS):
        if table in ("idempotency_requests", "bulk_previews"):
            op.drop_constraint(f"ck_{table}_actor_required", table, type_="check")
            op.alter_column(table, key, nullable=False)
        op.drop_constraint(f"ck_{table}_one_actor_type", table, type_="check")
        op.drop_constraint(
            f"fk_{table}_organization_id_{user}_user_grants", table, type_="foreignkey"
        )
        op.drop_column(table, user)
    for table in ("user_sessions", "oauth_flows", "user_grants", "workspace_bindings"):
        op.drop_table(table)
