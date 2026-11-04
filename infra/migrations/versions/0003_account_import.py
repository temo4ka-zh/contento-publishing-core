"""Account logins and encrypted cookie storage."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("social_accounts", sa.Column("login", sa.String(200)))
    op.create_unique_constraint(
        "uq_social_accounts_organization_id_platform_login",
        "social_accounts",
        ["organization_id", "platform", "login"],
    )
    op.create_table(
        "encrypted_cookies",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("secret_ref_id", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "secret_ref_id"],
            ["secret_references.organization_id", "secret_references.id"],
        ),
    )
    op.create_index(
        "ix_encrypted_cookies_organization_id", "encrypted_cookies", ["organization_id"]
    )


def downgrade():
    op.drop_table("encrypted_cookies")
    op.drop_constraint(
        "uq_social_accounts_organization_id_platform_login", "social_accounts", type_="unique"
    )
    op.drop_column("social_accounts", "login")
