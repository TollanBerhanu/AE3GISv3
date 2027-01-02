"""topologies.submission_of: a student's submitted lab, opened by their instructor.

Revision ID: 0013_submission_of
Revises: 0012_exercise_results
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_submission_of"
down_revision = "0012_exercise_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("topologies")}
    if "submission_of" not in columns:
        op.add_column("topologies", sa.Column("submission_of", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("topologies", "submission_of")
