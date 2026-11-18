"""Add stage 0 storage for admissions and signed result receipts; no executor."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0009"
down_revision = "0008"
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


def tenant_constraints():
    return [
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.UniqueConstraint("organization_id", "id"),
    ]


def timestamp(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


TABLES = ("publication_signing_keys", "publication_admissions", "publication_result_receipts")


def upgrade():
    op.create_table(
        "publication_signing_keys",
        *identity(),
        sa.Column("secret_ref_id", UUID(as_uuid=True), nullable=False),
        sa.Column("secret_version", sa.Integer, nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        timestamp("created_at"),
        *tenant_constraints(),
        local_fk("secret_ref_id", "secret_references"),
        sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
        sa.UniqueConstraint("organization_id", "secret_ref_id", "secret_version"),
        sa.CheckConstraint("secret_version > 0", name="positive_secret_version"),
    )
    op.create_unique_constraint(
        "uq_budget_entries_organization_id_id", "budget_entries", ["organization_id", "id"]
    )
    op.create_unique_constraint(
        "uq_observation_admission_binding",
        "execution_observation_records",
        ["organization_id", "id", "account_id", "source_id"],
    )
    op.create_table(
        "publication_admissions",
        *identity(),
        sa.Column("publication_ref_id", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("account_id", UUID(as_uuid=True), nullable=False),
        sa.Column("executor_id", UUID(as_uuid=True), nullable=False),
        sa.Column("observation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("budget_entry_id", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("resource_binding", JSONB, nullable=False),
        sa.Column("phase", sa.String(30), nullable=False, server_default="reserved"),
        timestamp("reserved_at"),
        sa.Column("dispatch_id", UUID(as_uuid=True), unique=True),
        sa.Column("dispatch_authorized_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("latest_result_revision", sa.Integer, nullable=False, server_default="0"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        timestamp("updated_at"),
        *tenant_constraints(),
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
        sa.CheckConstraint(
            "version > 0 AND latest_result_revision >= 0", name="admission_versions"
        ),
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
    op.create_table(
        "publication_result_receipts",
        *identity(),
        sa.Column("admission_id", UUID(as_uuid=True), nullable=False),
        sa.Column("signing_key_id", UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("outcome", sa.String(30), nullable=False),
        sa.Column("disposition", sa.String(20), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("body_sha256", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        timestamp("received_at"),
        *tenant_constraints(),
        local_fk("admission_id", "publication_admissions"),
        local_fk("signing_key_id", "publication_signing_keys"),
        sa.UniqueConstraint("organization_id", "admission_id", "revision"),
        sa.CheckConstraint("revision > 0", name="positive_revision"),
        sa.CheckConstraint(
            "outcome IN ('verified_post','no_post','unknown')", name="result_outcome"
        ),
        sa.CheckConstraint("disposition IN ('applied','outdated')", name="result_disposition"),
        sa.CheckConstraint("octet_length(body) BETWEEN 2 AND 1048576", name="body_size"),
        sa.CheckConstraint("body_sha256 ~ '^[a-f0-9]{64}$'", name="body_sha256"),
    )
    for table in TABLES:
        op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])


def downgrade():
    conn = op.get_bind()
    if any(conn.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")) for table in TABLES):
        raise RuntimeError(
            "Publication receipts or signing keys exist; preserve them in a reviewed backup before downgrade."
        )
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_constraint(
        "uq_observation_admission_binding", "execution_observation_records", type_="unique"
    )
    op.drop_constraint("uq_budget_entries_organization_id_id", "budget_entries", type_="unique")
