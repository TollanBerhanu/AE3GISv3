"""exercises.ai_try: how the last AI student got on with an exercise.

Revision ID: 0016_ai_student
Revises: 0015_source_fingerprint
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_ai_student"
down_revision = "0015_source_fingerprint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("exercises")}
    if "ai_try" not in columns:
        op.add_column("exercises", sa.Column("ai_try", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("exercises", "ai_try")
