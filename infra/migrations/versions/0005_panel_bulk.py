"""Persona city and server-side bulk preview receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("personas", sa.Column("city", sa.String(120), nullable=True))
    op.create_table(
        "bulk_previews",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("api_key_id", UUID(as_uuid=True), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("results", JSONB, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "api_key_id"], ["api_keys.organization_id", "api_keys.id"]
        ),
    )
    op.create_index("ix_bulk_previews_organization_id", "bulk_previews", ["organization_id"])


def downgrade():
    op.drop_table("bulk_previews")
    op.drop_column("personas", "city")
