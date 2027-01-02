"""exercises.per_student: values that are different for each student, and the secret of
this server they follow from. exercise_tries.own_values: a submitted try's.

Revision ID: 0017_per_student
Revises: 0016_ai_student
"""

from __future__ import annotations

import secrets

import sqlalchemy as sa
from alembic import op

revision = "0017_per_student"
down_revision = "0016_ai_student"
branch_labels = None
depends_on = None

KEY = "exercise_secret"
settings = sa.table("app_settings", sa.column("key", sa.String), sa.column("value", sa.JSON))


def upgrade() -> None:
    bind = op.get_bind()
    for table, name in (("exercises", "per_student"), ("exercise_tries", "own_values")):
        if name not in {c["name"] for c in sa.inspect(bind).get_columns(table)}:
            op.add_column(table, sa.Column(name, sa.JSON(), nullable=True))
    if bind.execute(sa.select(settings.c.key).where(settings.c.key == KEY)).first() is None:
        bind.execute(settings.insert().values(key=KEY, value=secrets.token_hex(32)))


def downgrade() -> None:
    op.get_bind().execute(settings.delete().where(settings.c.key == KEY))
    op.drop_column("exercise_tries", "own_values")
    op.drop_column("exercises", "per_student")
