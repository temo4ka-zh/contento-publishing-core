"""Add optional persona consistency attributes."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

COLUMNS = (
    ("country", sa.String(2)),
    ("timezone", sa.String(100)),
    ("locale", sa.String(35)),
    ("asn", sa.BigInteger()),
    ("network_country", sa.String(2)),
    ("device_timezone", sa.String(100)),
    ("device_locale", sa.String(35)),
)


def upgrade():
    for name, kind in COLUMNS:
        op.add_column("personas", sa.Column(name, kind, nullable=True))


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column("personas", name)
