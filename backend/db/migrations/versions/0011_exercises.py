"""Exercises on a topology, and each student's tries at them.

Two new tables, nothing else changes: ``exercises`` (goals with their checks and
answers, which must never travel in a topology's JSON) and ``exercise_tries``.

An AE3GIS from before this revision refuses a database that has it (Alembic
does not know the revision). To go back, restore a copy of the database from
before the upgrade, or run ``alembic downgrade 0010_agent`` with this version,
which drops both tables.

Revision ID: 0011_exercises
Revises: 0010_agent
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_exercises"
down_revision = "0010_agent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())

    if "exercises" not in tables:
        op.create_table(
            "exercises",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "topology_id",
                sa.String(),
                sa.ForeignKey("topologies.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("title", sa.String(), nullable=False),
            sa.Column("instructions", sa.Text(), nullable=False),
            sa.Column("goals", sa.JSON(), nullable=False),
            sa.Column("setup", sa.JSON(), nullable=True),
            sa.Column("time_limit_min", sa.Integer(), nullable=True),
            sa.Column("tutor_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_exercises_topology_id", "exercises", ["topology_id"])

    if "exercise_tries" not in tables:
        op.create_table(
            "exercise_tries",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "exercise_id",
                sa.String(),
                sa.ForeignKey("exercises.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=False),
            sa.Column("submitted_at", sa.DateTime(), nullable=True),
            sa.Column("setup_at", sa.DateTime(), nullable=True),
            sa.Column("progress", sa.JSON(), nullable=False),
            sa.Column("goals", sa.JSON(), nullable=True),
            sa.Column("time_limit_min", sa.Integer(), nullable=True),
        )
        op.create_index("ix_exercise_tries_user_id", "exercise_tries", ["user_id"])
        op.create_index(
            "ix_exercise_tries_unique",
            "exercise_tries",
            ["exercise_id", "user_id", "number"],
            unique=True,
        )


def downgrade() -> None:
    op.drop_table("exercise_tries")
    op.drop_table("exercises")
