"""Programmatic Alembic runner (``run_migrations``) plus the migration scripts."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

_HERE = Path(__file__).resolve().parent


def alembic_config(database_url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_HERE))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def head_revision() -> str:
    """The revision this version of AE3GIS needs."""
    return str(ScriptDirectory(str(_HERE)).get_current_head())


def run_migrations(database_url: str) -> None:
    """Bring the database at ``database_url`` to the latest revision."""
    command.upgrade(alembic_config(database_url), "head")
