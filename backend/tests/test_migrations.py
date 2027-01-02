import pytest
import sqlalchemy as sa
from alembic import command

from db.migrations import alembic_config


def _rows(conn, sql):
    return [tuple(r) for r in conn.execute(sa.text(sql))]


def test_0003_keeps_jobs_and_allows_jobs_without_a_topology(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0002_jobs_events_version")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version) "
                "VALUES ('t1', 'T', '{}', 'idle', 1), ('t2', 'U', '{}', 'idle', 1)"
            )
        )
        c.execute(
            sa.text(
                "INSERT INTO jobs (id, topology_id, kind, status, steps, created_at) VALUES "
                "('j1', 't1', 'deploy', 'succeeded', '[]', CURRENT_TIMESTAMP), "
                "('j2', 't1', 'deploy', 'running', '[]', CURRENT_TIMESTAMP), "
                "('j3', 't2', 'destroy', 'failed', '[]', CURRENT_TIMESTAMP)"
            )
        )

    command.upgrade(cfg, "head")

    with engine.begin() as c:
        assert _rows(c, "SELECT id, subject, status FROM jobs ORDER BY id") == [
            ("j1", "topology:t1", "succeeded"),
            ("j2", "topology:t1", "failed"),  # nothing survives a restart
            ("j3", "topology:t2", "failed"),
        ]
        c.execute(
            sa.text(
                "INSERT INTO jobs (id, topology_id, subject, kind, status, steps, created_at) "
                "VALUES ('j4', NULL, 'image:x', 'build', 'queued', '[]', CURRENT_TIMESTAMP)"
            )
        )

    # The ON DELETE CASCADE survived the table rebuild.
    with engine.connect() as c:
        c.exec_driver_sql("PRAGMA foreign_keys=ON")
        c.execute(sa.text("DELETE FROM topologies WHERE id = 't1'"))
        c.commit()
        assert _rows(c, "SELECT id FROM jobs ORDER BY id") == [("j3",), ("j4",)]

    # Running it again is a no-op.
    command.upgrade(cfg, "head")


def test_0004_adds_a_result_column_and_keeps_the_cascade(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0003_job_subject")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version) "
                "VALUES ('t1', 'T', '{}', 'idle', 1)"
            )
        )
        c.execute(
            sa.text(
                "INSERT INTO jobs (id, topology_id, subject, kind, status, steps, created_at) "
                "VALUES ('j1', 't1', 'topology:t1', 'deploy', 'succeeded', '[]', "
                "CURRENT_TIMESTAMP)"
            )
        )

    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # idempotent

    with engine.connect() as c:
        assert _rows(c, "SELECT id, result FROM jobs") == [("j1", None)]
        c.exec_driver_sql("PRAGMA foreign_keys=ON")
        c.execute(sa.text("DELETE FROM topologies WHERE id = 't1'"))
        c.commit()
        assert _rows(c, "SELECT id FROM jobs") == []


def test_0005_adds_the_registries_table(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0004_job_result")
    command.upgrade(cfg, "head")
    engine = sa.create_engine(url)
    columns = {c["name"] for c in sa.inspect(engine).get_columns("registries")}
    assert columns == {"id", "kind", "namespace", "url", "created_at", "synced_at", "snapshot"}
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO registries (id, namespace, url, created_at) "
                "VALUES ('r1', 'lab', 'lab', CURRENT_TIMESTAMP)"
            )
        )
        with pytest.raises(sa.exc.IntegrityError):
            with c.begin_nested():
                c.execute(
                    sa.text(
                        "INSERT INTO registries (id, namespace, url, created_at) "
                        "VALUES ('r2', 'lab', 'lab', CURRENT_TIMESTAMP)"
                    )
                )
        assert _rows(c, "SELECT id, kind FROM registries") == [("r1", "dockerhub")]
    command.upgrade(cfg, "head")  # a no-op


def test_0007_adds_accounts_and_keeps_topologies_and_the_cascade(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0006_topology_saved_state")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version) "
                "VALUES ('t1', 'T', '{}', 'idle', 3)"
            )
        )
        c.execute(
            sa.text(
                "INSERT INTO jobs (id, topology_id, subject, kind, status, steps, created_at) "
                "VALUES ('j1', 't1', 'topology:t1', 'deploy', 'succeeded', '[]', "
                "CURRENT_TIMESTAMP)"
            )
        )

    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # idempotent

    inspector = sa.inspect(engine)
    assert {"users", "sessions", "app_settings"} <= set(inspector.get_table_names())
    with engine.begin() as c:
        # Existing topologies are the instructor's, unpublished, not copies.
        assert _rows(c, "SELECT id, version, owner_id, published, source_id FROM topologies") == [
            ("t1", 3, None, 0, None)
        ]
    with engine.connect() as c:
        c.exec_driver_sql("PRAGMA foreign_keys=ON")
        c.execute(sa.text("DELETE FROM topologies WHERE id = 't1'"))
        c.commit()
        assert _rows(c, "SELECT id FROM jobs") == []


def test_0008_adds_retired_at(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0007_accounts")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version) "
                "VALUES ('t1', 'T', '{}', 'idle', 1)"
            )
        )
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # idempotent
    with engine.begin() as c:
        assert _rows(c, "SELECT id, retired_at FROM topologies") == [("t1", None)]


def test_0015_adds_the_fingerprint_and_can_be_taken_back(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0014_live_class")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version, source_id, "
                "source_version) VALUES ('t1', 'T', '{}', 'idle', 1, 'l1', 3)"
            )
        )
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # idempotent
    with engine.begin() as c:
        kept = "SELECT source_id, source_version, source_fingerprint FROM topologies"
        assert _rows(c, kept) == [("l1", 3, None)]
    command.downgrade(cfg, "0014_live_class")
    columns = {c["name"] for c in sa.inspect(engine).get_columns("topologies")}
    assert "source_fingerprint" not in columns and "source_version" in columns


def test_0009_makes_the_instructor_the_admin_with_its_class(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0008_topology_retired")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO users (id, username, password_hash, role, created_at) VALUES "
                "('i1', 'instructor', 'h', 'instructor', CURRENT_TIMESTAMP), "
                "('s1', 'alice', 'h', 'student', CURRENT_TIMESTAMP), "
                "('s2', 'bob', 'h', 'student', CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            sa.text(
                "INSERT INTO app_settings (key, value) VALUES "
                "('class.join_code', '\"kq7m-x3fa\"'), ('class.signup_open', 'true'), "
                "('other', '1')"
            )
        )
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version, owner_id) VALUES "
                "('t1', 'Mine', '{}', 'idle', 1, NULL), ('t2', 'Hers', '{}', 'idle', 1, 's1')"
            )
        )

    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # idempotent

    with engine.begin() as c:
        assert _rows(c, "SELECT id, role, env_managed FROM users ORDER BY id") == [
            ("i1", "admin", 1),
            ("s1", "student", 0),
            ("s2", "student", 0),
        ]
        ((class_id, join_code, signup_open),) = _rows(
            c, "SELECT id, join_code, signup_open FROM classes WHERE instructor_id = 'i1'"
        )
        assert (join_code, signup_open) == ("kq7m-x3fa", 1)
        assert _rows(c, "SELECT DISTINCT class_id FROM users WHERE role = 'student'") == [
            (class_id,)
        ]
        assert _rows(c, "SELECT id, owner_id FROM topologies ORDER BY id") == [
            ("t1", "i1"),
            ("t2", "s1"),
        ]
        # The class's old settings are gone; the secret is a later migration's.
        assert set(_rows(c, "SELECT key FROM app_settings")) == {("other",), ("exercise_secret",)}


def test_0009_without_accounts_changes_no_data(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0008_topology_retired")
    engine = sa.create_engine(url)
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version) "
                "VALUES ('t1', 'T', '{}', 'idle', 1)"
            )
        )
    command.upgrade(cfg, "head")
    with engine.begin() as c:
        assert _rows(c, "SELECT id, owner_id FROM topologies") == [("t1", None)]
        assert _rows(c, "SELECT count(*) FROM classes") == [(0,)]


def test_0011_adds_exercises_and_can_be_taken_back(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "0010_agent")
    engine = sa.create_engine(url)
    before = set(sa.inspect(engine).get_table_names())
    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO topologies (id, name, data, status, version, published) "
                "VALUES ('t1', 'T', '{}', 'idle', 1, 1)"
            )
        )

    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # a no-op
    assert set(sa.inspect(engine).get_table_names()) - before == {
        "exercises",
        "exercise_tries",
        "class_messages",  # 0014
    }
    with engine.connect() as c:
        c.exec_driver_sql("PRAGMA foreign_keys=ON")
        c.execute(
            sa.text(
                "INSERT INTO exercises (id, topology_id, title, instructions, goals, version, "
                "created_at, updated_at) VALUES ('e1', 't1', 'E', '', '[]', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        row = (
            "INSERT INTO exercise_tries (id, exercise_id, user_id, number, started_at, progress) "
            "VALUES ('{}', 'e1', 'u1', 1, CURRENT_TIMESTAMP, '{{}}')"
        )
        c.execute(sa.text(row.format("a1")))
        with pytest.raises(sa.exc.IntegrityError), c.begin_nested():
            c.execute(sa.text(row.format("a2")))  # one try of each number
        c.execute(sa.text("DELETE FROM topologies WHERE id = 't1'"))
        assert _rows(c, "SELECT id FROM exercises") == _rows(c, "SELECT id FROM exercise_tries")
        assert _rows(c, "SELECT id FROM exercises") == []
        c.rollback()

    command.downgrade(cfg, "0010_agent")
    assert set(sa.inspect(engine).get_table_names()) == before
    with engine.connect() as c:
        assert _rows(c, "SELECT id, published FROM topologies") == [("t1", 1)]
