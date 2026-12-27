"""exercises.results_at_submit: students see what they met only after Submit.

Revision ID: 0012_exercise_results
Revises: 0011_exercises
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_exercise_results"
down_revision = "0011_exercises"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("exercises")}
    if "results_at_submit" not in columns:
        op.add_column(
            "exercises",
            sa.Column("results_at_submit", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    op.drop_column("exercises", "results_at_submit")
