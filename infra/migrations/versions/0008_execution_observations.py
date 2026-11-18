"""Persist workspace-bound trusted sources and immutable observation reports."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def identity():
    return [
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False),
    ]


def local_fk(column, table):
    return sa.ForeignKeyConstraint(
        ["organization_id", column], [f"{table}.organization_id", f"{table}.id"]
    )


def upgrade():
    op.create_table(
        "execution_sources",
        *identity(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("api_key_id", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("kind", sa.String(40), nullable=False, server_default="contento_container"),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
        local_fk("api_key_id", "api_keys"),
        sa.UniqueConstraint("organization_id", "id"),
        sa.CheckConstraint("kind = 'contento_container'", name="source_kind"),
        sa.CheckConstraint("mode IN ('synthetic','live')", name="source_mode"),
        sa.CheckConstraint("version > 0", name="positive_version"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="name_nonempty"),
    )
    op.create_unique_constraint(
        "uq_resource_assignment_observation_binding",
        "resource_assignments",
        ["organization_id", "id", "account_id", "resource_id"],
    )
    op.create_table(
        "execution_observation_records",
        *identity(),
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
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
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
        sa.UniqueConstraint("organization_id", "id"),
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
    for table in ("execution_sources", "execution_observation_records"):
        op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])
    op.create_index(
        "ix_observation_latest",
        "execution_observation_records",
        ["organization_id", "account_id", "source_id", "observed_at"],
    )


def downgrade():
    conn = op.get_bind()
    if any(
        conn.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})"))
        for table in ("execution_sources", "execution_observation_records")
    ):
        raise RuntimeError(
            "Execution observations exist; preserve them in a reviewed backup before downgrade."
        )
    op.drop_table("execution_observation_records")
    op.drop_table("execution_sources")
    op.drop_constraint(
        "uq_resource_assignment_observation_binding", "resource_assignments", type_="unique"
    )
