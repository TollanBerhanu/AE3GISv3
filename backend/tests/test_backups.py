"""Copies of the database: when they are made, how many stay, and putting one back."""

from __future__ import annotations

import gzip
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from db.migrations import head_revision
from engine.fake import FakeEngine
from main import create_app
from scripts import backup as script
from services import backups
from tests.conftest import make_settings


def _names(path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [n for (n,) in db.execute("SELECT name FROM t ORDER BY name")]


def _write(path, *names: str, wal: bool = False) -> None:
    with closing(sqlite3.connect(path)) as db:
        if wal:
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS t (name TEXT)")
        db.executemany("INSERT INTO t VALUES (?)", [(n,) for n in names])
        db.commit()


def test_a_copy_holds_what_was_only_in_the_write_ahead_log(tmp_path):
    db_path, where = tmp_path / "a.db", tmp_path / "backups"
    with closing(sqlite3.connect(db_path)) as live:
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("CREATE TABLE t (name TEXT)")
        live.execute("INSERT INTO t VALUES ('kept')")
        live.commit()
        made = backups.create(db_path, where, backups.MANUAL)
    assert [p.name for p in where.iterdir()] == [made.path.name]
    assert made.path.stat().st_mode & 0o077 == 0
    (tmp_path / "out.db").write_bytes(gzip.decompress(made.path.read_bytes()))
    assert _names(tmp_path / "out.db") == ["kept"]


def test_the_newest_of_each_kind_stay(tmp_path):
    db_path, where = tmp_path / "a.db", tmp_path / "backups"
    _write(db_path, "x")
    manual = backups.create(db_path, where, backups.MANUAL)
    daily = [backups.create(db_path, where, backups.DAILY, keep=2) for _ in range(4)]
    (where / "notes.txt").write_text("mine")
    assert [b.path for b in backups.listing(where)] == [
        daily[3].path,
        daily[2].path,
        manual.path,
    ]


def test_restoring_replaces_the_database_and_keeps_what_was_there(tmp_path):
    db_path, where = tmp_path / "a.db", tmp_path / "backups"
    _write(db_path, "old", wal=True)
    copy = backups.create(db_path, where, backups.MANUAL)
    with closing(sqlite3.connect(db_path)) as still_open:  # its log stays beside it
        still_open.execute("INSERT INTO t VALUES ('new')")
        still_open.commit()
        before = backups.restore(copy.path, db_path, where)
        assert _names(db_path) == ["old"]
    assert _names(db_path) == ["old"]
    backups.restore(before.path, db_path, where)
    assert _names(db_path) == ["new", "old"]


# Named: a gzip file holds the time it was made, and a test's name has to be the same
# in every process that runs the tests.
@pytest.mark.parametrize(
    "content",
    [b"not gzip", gzip.compress(b"not a database" * 500)],
    ids=["not gzip", "not a database"],
)
def test_a_damaged_copy_changes_nothing(tmp_path, content):
    db_path, where = tmp_path / "a.db", tmp_path / "backups"
    _write(db_path, "mine")
    bad = tmp_path / "bad.db.gz"
    bad.write_bytes(content)
    with pytest.raises((OSError, ValueError)):
        backups.restore(bad, db_path, where)
    assert _names(db_path) == ["mine"] and not where.exists()
    assert not list(tmp_path.glob("*.restoring"))


def _start(settings) -> None:
    create_app(settings, FakeEngine())


def test_only_an_upgrade_is_copied_first(tmp_path):
    settings = make_settings(tmp_path, backup_keep=3)
    _start(settings)  # a new database: nothing to copy
    _start(settings)  # the same version
    assert backups.listing(settings.backups_dir) == []
    with closing(sqlite3.connect(settings.database_path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            head_revision(),
        )
        db.execute("UPDATE alembic_version SET version_num = '0011_exercises'")
        db.execute("ALTER TABLE exercises DROP COLUMN results_at_submit")
        db.commit()
    _start(settings)
    (made,) = backups.listing(settings.backups_dir)
    assert made.kind == backups.UPGRADE
    restored = tmp_path / "restored.db"
    backups.restore(made.path, restored, settings.backups_dir)
    with closing(sqlite3.connect(restored)) as db:
        assert (
            db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0011_exercises"
        )


def _wait_for(there, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while not there() and time.monotonic() < end:
        time.sleep(0.02)
    assert there()


def test_the_app_makes_one_a_day(tmp_path):
    settings = make_settings(tmp_path, backup_keep=3)
    with TestClient(create_app(settings, FakeEngine())):
        _wait_for(lambda: backups.listing(settings.backups_dir))
    (first,) = backups.listing(settings.backups_dir)
    assert first.kind == backups.DAILY
    with TestClient(create_app(settings, FakeEngine())):
        time.sleep(0.2)
    assert len(backups.listing(settings.backups_dir)) == 1
    yesterday = (datetime.now(UTC) - timedelta(hours=25)).strftime(backups._STAMP)
    first.path.rename(first.path.with_name(f"ae3gis-{yesterday}-daily.db.gz"))
    with TestClient(create_app(settings, FakeEngine())):
        _wait_for(lambda: len(backups.listing(settings.backups_dir)) == 2)


def test_the_script(tmp_path, monkeypatch, capsys):
    settings = make_settings(tmp_path)
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    _write(settings.database_path, "one")
    assert script.main(["list"]) == 0 and "No copies" in capsys.readouterr().out
    assert script.main(["create"]) == 0
    (made,) = backups.listing(settings.backups_dir)
    _write(settings.database_path, "two")
    assert script.main(["restore", made.path.name]) == 0
    assert "before-restore" in capsys.readouterr().out
    assert _names(settings.database_path) == ["one"]
    assert script.main(["restore", "nope"]) == 1
