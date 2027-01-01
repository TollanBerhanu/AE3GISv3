"""Copies of the database: before a migration changes it, and once a day.

The database holds what cannot be made again: accounts, topologies, exercises and
students' tries. Copies are gzipped files in ``data/backups``, made with SQLite's
backup API (a consistent copy of a database in use), newest ``backup_keep`` of each
kind kept. ``scripts/backup.py`` lists, makes and restores them (docs/HOSTING.md).

Not in them: Docker images, so saved labs, checkpoints and submitted labs, and the
files of captures, recordings and builds.
"""

from __future__ import annotations

import asyncio
import gzip
import logging
import os
import re
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from config import Settings

log = logging.getLogger(__name__)

DAILY = "daily"
UPGRADE = "before-upgrade"
RESTORE = "before-restore"
MANUAL = "manual"
KINDS = (DAILY, UPGRADE, RESTORE, MANUAL)

EVERY = timedelta(hours=24)
LOOK_EVERY_S = 3600.0
_STAMP = "%Y%m%dT%H%M%S%fZ"
_NAME = re.compile(rf"^ae3gis-(\d{{8}}T\d{{12}}Z)-({'|'.join(KINDS)})\.db\.gz$")


@dataclass(frozen=True)
class Backup:
    path: Path
    made_at: datetime
    kind: str
    size: int


def listing(directory: Path) -> list[Backup]:
    """The copies in ``directory``, newest first (other files are left out)."""
    found = []
    for path in directory.glob("*.db.gz") if directory.is_dir() else ():
        if m := _NAME.match(path.name):
            made = datetime.strptime(m[1], _STAMP).replace(tzinfo=UTC)
            found.append(Backup(path, made, m[2], path.stat().st_size))
    return sorted(found, key=lambda b: b.made_at, reverse=True)


def create(db_path: Path, directory: Path, kind: str, *, keep: int = 0) -> Backup:
    """Copy the database, then drop the oldest copies of this ``kind`` beyond
    ``keep`` (0: drop none). A copy that fails half-way leaves nothing behind."""
    directory.mkdir(parents=True, exist_ok=True)
    made = datetime.now(UTC)
    path = directory / f"ae3gis-{made.strftime(_STAMP)}-{kind}.db.gz"
    plain, packed = path.with_suffix(".tmp"), path.with_suffix(".gz.tmp")
    try:
        with closing(sqlite3.connect(db_path)) as src, closing(sqlite3.connect(plain)) as dst:
            src.backup(dst)
        with plain.open("rb") as raw, gzip.open(packed, "wb", compresslevel=6) as out:
            shutil.copyfileobj(raw, out, 1 << 20)
        # Accounts' password hashes are in it.
        packed.chmod(0o600)
        os.replace(packed, path)
    finally:
        plain.unlink(missing_ok=True)
        packed.unlink(missing_ok=True)
    if keep > 0:
        for old in [b for b in listing(directory) if b.kind == kind][keep:]:
            old.path.unlink(missing_ok=True)
    return Backup(path, made, kind, path.stat().st_size)


def restore(backup: Path, db_path: Path, directory: Path) -> Backup | None:
    """Put a copy in the database's place; returns the copy made of what was there.
    The backend must be stopped: it would go on with what it knew before."""
    plain = db_path.with_name(db_path.name + ".restoring")
    try:
        with gzip.open(backup, "rb") as packed, plain.open("wb") as out:
            shutil.copyfileobj(packed, out, 1 << 20)
        with closing(sqlite3.connect(plain)) as src:
            try:
                verdict = src.execute("PRAGMA integrity_check").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                verdict = str(exc)
            if verdict != "ok":
                raise ValueError(f"{backup.name} is damaged: {verdict}")
            before = create(db_path, directory, RESTORE) if db_path.exists() else None
            # Through SQLite, not by replacing the file: a write-ahead log of the
            # old database left beside it would otherwise be applied to the new one.
            with closing(sqlite3.connect(db_path)) as dst:
                src.backup(dst)
        return before
    finally:
        plain.unlink(missing_ok=True)


def before_upgrade(settings: Settings, *, head: str) -> Backup | None:
    """A copy of a database that is about to be migrated to ``head``. A failure
    stops the start: better than an upgrade with no way back."""
    db_path = settings.database_path
    if settings.backup_keep <= 0 or not db_path.exists():
        return None
    with closing(sqlite3.connect(db_path)) as db:
        tables = {n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not tables:
            return None
        row = (
            db.execute("SELECT version_num FROM alembic_version").fetchone()
            if "alembic_version" in tables
            else None
        )
    if row and row[0] == head:
        return None
    made = create(db_path, settings.backups_dir, UPGRADE, keep=settings.backup_keep)
    log.info("Database copied to %s before upgrading it", made.path)
    return made


async def daily(settings: Settings) -> None:
    """Runs as long as the app: a copy whenever the newest daily one is a day old."""
    if settings.backup_keep <= 0:
        return
    while True:
        try:
            last = next((b for b in listing(settings.backups_dir) if b.kind == DAILY), None)
            if last is None or datetime.now(UTC) - last.made_at >= EVERY:
                await asyncio.to_thread(
                    create,
                    settings.database_path,
                    settings.backups_dir,
                    DAILY,
                    keep=settings.backup_keep,
                )
        except Exception as exc:
            log.warning("The daily copy of the database failed: %s", exc)
        await asyncio.sleep(LOOK_EVERY_S)
