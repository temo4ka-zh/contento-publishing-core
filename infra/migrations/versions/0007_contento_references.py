"""Add Contento references without changing legacy publications or workspace data."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def columns():
    return [
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False),
    ]


def constraints():
    return [
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["organization_id"], ["workspace_bindings.organization_id"]),
        sa.UniqueConstraint("organization_id", "id"),
    ]


def stamp():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade():
    op.add_column("networks", sa.Column("planned_size", sa.Integer))
    op.add_column(
        "networks",
        sa.Column("degraded_below_percent", sa.Integer, nullable=False, server_default="60"),
    )
    op.create_check_constraint(
        "positive_planned_size", "networks", "planned_size IS NULL OR planned_size > 0"
    )
    op.create_check_constraint(
        "degradation_percent", "networks", "degraded_below_percent BETWEEN 1 AND 100"
    )
    op.create_table(
        "contento_account_links",
        *columns(),
        sa.Column("account_id", UUID(as_uuid=True), nullable=False),
        sa.Column("contento_account_id", sa.String(200), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        stamp(),
        *constraints(),
        sa.ForeignKeyConstraint(
            ["organization_id", "account_id"],
            ["social_accounts.organization_id", "social_accounts.id"],
        ),
        sa.CheckConstraint("contento_account_id ~ '^[^[:space:]]+$'", name="external_id_nonempty"),
    )
    for column in ("account_id", "contento_account_id"):
        op.create_index(
            f"uq_contento_links_active_{column}",
            "contento_account_links",
            ["organization_id", column],
            unique=True,
            postgresql_where=sa.text("revoked_at IS NULL"),
        )
    op.create_table(
        "contento_media_references",
        *columns(),
        sa.Column("script_id", sa.String(200), nullable=False),
        sa.Column("source_kind", sa.String(30), nullable=False),
        sa.Column("source_job_id", sa.String(200), nullable=False),
        stamp(),
        *constraints(),
        sa.UniqueConstraint("organization_id", "source_kind", "source_job_id"),
        sa.CheckConstraint("source_kind IN ('video_job','render_job')", name="source_kind"),
        sa.CheckConstraint(
            "script_id ~ '^[^[:space:]]+$' AND source_job_id ~ '^[^[:space:]]+$'",
            name="external_ids_nonempty",
        ),
    )
    op.create_table(
        "contento_publication_references",
        *columns(),
        sa.Column("contento_publication_id", sa.String(200), nullable=False),
        sa.Column("account_link_id", UUID(as_uuid=True), nullable=False),
        sa.Column("media_reference_id", UUID(as_uuid=True), nullable=False),
        stamp(),
        *constraints(),
        sa.ForeignKeyConstraint(
            ["organization_id", "account_link_id"],
            ["contento_account_links.organization_id", "contento_account_links.id"],
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "media_reference_id"],
            ["contento_media_references.organization_id", "contento_media_references.id"],
        ),
        sa.UniqueConstraint("organization_id", "contento_publication_id"),
        sa.CheckConstraint(
            "contento_publication_id ~ '^[^[:space:]]+$'", name="external_id_nonempty"
        ),
    )
    for table in TABLES:
        op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])


TABLES = (
    "contento_account_links",
    "contento_media_references",
    "contento_publication_references",
)


def downgrade():
    conn = op.get_bind()
    if any(
        conn.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")) for table in TABLES
    ) or conn.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM networks "
            "WHERE planned_size IS NOT NULL OR degraded_below_percent <> 60)"
        )
    ):
        raise RuntimeError(
            "Contento references or network settings exist; preserve them in a reviewed backup "
            "before downgrade."
        )
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_constraint(op.f("ck_networks_degradation_percent"), "networks", type_="check")
    op.drop_constraint(op.f("ck_networks_positive_planned_size"), "networks", type_="check")
    op.drop_column("networks", "degraded_below_percent")
    op.drop_column("networks", "planned_size")
