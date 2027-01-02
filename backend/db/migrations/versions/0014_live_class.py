"""The live class: pausing it, messages, and a student asking for help.

``classes.paused_at``, ``users.help_at``, ``users.tutorial`` (how far a student is in
the one they follow), ``exercise_tries.pauses`` (what a pause
took off a try's clock) and ``class_messages``.

Revision ID: 0014_live_class
Revises: 0013_submission_of
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_live_class"
down_revision = "0013_submission_of"
branch_labels = None
depends_on = None

COLUMNS = (
    ("classes", "paused_at", sa.DateTime),
    ("users", "help_at", sa.DateTime),
    ("users", "tutorial", sa.JSON),
    ("exercise_tries", "pauses", sa.JSON),
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table, name, kind in COLUMNS:
        if name not in {c["name"] for c in inspector.get_columns(table)}:
            op.add_column(table, sa.Column(name, kind(), nullable=True))
    if "class_messages" not in inspector.get_table_names():
        op.create_table(
            "class_messages",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "class_id",
                sa.String(),
                sa.ForeignKey("classes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("user_id", sa.String(), nullable=True),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_class_messages_class_id", "class_messages", ["class_id"])


def downgrade() -> None:
    op.drop_table("class_messages")
    for table, name, _ in COLUMNS:
        op.drop_column(table, name)
