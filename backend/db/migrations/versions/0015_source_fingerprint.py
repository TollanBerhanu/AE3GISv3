"""topologies.source_fingerprint: what the lesson a student copied said and built, to
tell new words from a new lab.

Revision ID: 0015_source_fingerprint
Revises: 0014_live_class
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_source_fingerprint"
down_revision = "0014_live_class"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("topologies")}
    if "source_fingerprint" not in columns:
        op.add_column("topologies", sa.Column("source_fingerprint", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("topologies", "source_fingerprint")
