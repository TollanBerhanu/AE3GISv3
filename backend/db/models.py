"""SQLAlchemy models.

``Topology.data`` is opaque JSON owned by the frontend; the backend never
strips or reshapes it. ``engine_state`` holds the deployment engine's own
bookkeeping (see ``engine.base.EngineState``). ``version`` increments on every
content change and backs optimistic concurrency on PUT.

Jobs record every long-running operation with ordered steps. A job's
``subject`` is what it serialises on (``topology:<id>``, ``image:<ref>``,
``source:<name>``, ``registry:<id>``, ``capture:…``, ``traffic:<id>``); ``topology_id`` is set
for jobs that belong to a topology. Events are
an append-only log per topology that the UI, reconcile, and a future agent can
read.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    false,
)

from db.session import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator):
    """A UTC time, stored naive (SQLite keeps no zone) and read back aware, so
    the API sends ``…+00:00`` and a browser shows its own local time (a naive
    value is read as local time there: hours off outside UTC)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


def new_id() -> str:
    return uuid.uuid4().hex


TOPOLOGY_STATUSES = ("idle", "deploying", "deployed", "destroying", "error")
JOB_KINDS = (
    "deploy",
    "destroy",
    "checkpoint",
    "submission",
    "restore",
    "purge",
    "build",
    "sync_source",
    "sync_registry",
    "capture",
    "traffic",
    "monitor",
    "benchmark",
    "scenario",
    "background",
    "agent",
)
JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class Topology(Base):
    __tablename__ = "topologies"

    id = Column(String, primary_key=True, default=new_id)
    name = Column(String, nullable=False)
    data = Column(JSON, nullable=False)
    engine_state = Column(JSON, nullable=True)
    status = Column(String, default="idle", nullable=False)
    version = Column(Integer, default=1, nullable=False)
    # The lab's nodes as last saved by a "save & destroy" (``domain.saved_state``):
    # one committed image per node, used instead of the catalog image on the next
    # deploy. None: deploys start fresh.
    saved_state = Column(JSON, nullable=True)
    # Accounts (see ``services.accounts``): the user who owns the topology
    # (None only with accounts off; the environment's admin adopts those rows
    # when accounts are turned on). A staff member's published topologies are
    # visible to their students, who work on a copy: ``source_id`` /
    # ``source_version`` name the published topology and the version the copy
    # was taken from, ``source_fingerprint`` what that version said and built
    # (``domain.lesson_update``; None for a copy from before 0015). No foreign keys
    # (migration 0007): the services keep these consistent.
    owner_id = Column(String, nullable=True, index=True)
    published = Column(Boolean, default=False, server_default=false(), nullable=False)
    source_id = Column(String, nullable=True)
    source_version = Column(Integer, nullable=True)
    source_fingerprint = Column(JSON, nullable=True)
    # A student's copy whose lesson was unpublished or deleted: hidden at once,
    # its lab destroyed and the row deleted in the background (services.lessons).
    retired_at = Column(UtcDateTime, nullable=True)
    # The try whose submitted lab this is, opened by the student's instructor
    # (services.submissions). Never in ``data``, which a published topology's
    # students read and a duplicate carries along.
    submission_of = Column(String, nullable=True)
    created_at = Column(UtcDateTime, default=utcnow)
    updated_at = Column(UtcDateTime, default=utcnow, onupdate=utcnow)


class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True, default=new_id)
    topology_id = Column(String, ForeignKey("topologies.id", ondelete="CASCADE"), nullable=True)
    # What the job serialises on; see the module docstring. Always set by
    # services.jobs.create_job (nullable only for rows older than 0003).
    subject = Column(String, nullable=True)
    kind = Column(String, nullable=False)
    # The job's inputs, e.g. {"ref": ..., "fresh": false} for a build.
    params = Column(JSON, nullable=True)
    status = Column(String, default="queued", nullable=False)
    # [{name, status, message, started_at, ended_at}]
    steps = Column(JSON, default=list, nullable=False)
    error = Column(Text, nullable=True)
    # What the job produced, e.g. a capture's packet counts or a traffic run's
    # summary. Bulk output (pcaps, time series) lives in its artifacts directory.
    result = Column(JSON, nullable=True)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)
    started_at = Column(UtcDateTime, nullable=True)
    finished_at = Column(UtcDateTime, nullable=True)

    __table_args__ = (
        Index("ix_jobs_topology_created", "topology_id", "created_at"),
        Index("ix_jobs_subject_created", "subject", "created_at"),
    )

    @property
    def is_active(self) -> bool:
        return self.status in ("queued", "running")


class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    topology_id = Column(String, nullable=True, index=True)
    job_id = Column(String, nullable=True)
    ts = Column(UtcDateTime, default=utcnow, nullable=False)
    level = Column(String, default="info", nullable=False)  # info | warning | error
    type = Column(String, nullable=False)  # e.g. job.step, deploy.finished, reconcile.stale
    message = Column(Text, nullable=False)
    data = Column(JSON, nullable=True)


class Registry(Base):
    """A Docker Hub namespace whose standard images join the catalog.

    ``snapshot`` is what its last successful sync saw (see
    ``catalog.registry.Snapshot``); the catalog is merged from it at startup and
    after every change, without touching the network.
    """

    __tablename__ = "registries"

    id = Column(String, primary_key=True, default=new_id)
    kind = Column(String, default="dockerhub", nullable=False)
    namespace = Column(String, nullable=False, unique=True)
    # What the user entered (e.g. https://hub.docker.com/u/<namespace>).
    url = Column(String, nullable=False)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)
    synced_at = Column(UtcDateTime, nullable=True)
    snapshot = Column(JSON, nullable=True)


USER_ROLES = ("admin", "instructor", "student")
STAFF_ROLES = ("admin", "instructor")


class User(Base):
    """An account: an admin or instructor (staff) or a student.

    One admin comes from the environment (``env_managed``, see
    ``services.accounts.bootstrap_admin``); admins create the other staff.
    Students sign themselves up into a class with its join code (``class_id``;
    no foreign key, migration 0009: the services keep it consistent).
    """

    __tablename__ = "users"

    id = Column(String, primary_key=True, default=new_id)
    username = Column(String, nullable=False, unique=True)
    password_hash = Column(String, nullable=False)
    role = Column(String, nullable=False)  # one of USER_ROLES
    # A student's class (None for staff).
    class_id = Column(String, nullable=True, index=True)
    # The admin whose password is the environment's (exactly one row, with accounts on).
    env_managed = Column(Boolean, default=False, server_default=false(), nullable=False)
    # A temporary password (new account, reset) is to be replaced at the next sign-in.
    must_change_password = Column(Boolean, default=False, server_default=false(), nullable=False)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)
    last_seen_at = Column(UtcDateTime, nullable=True)
    # A student who asked their instructor for help, and when.
    help_at = Column(UtcDateTime, nullable=True)
    # The tutorial step a student ran last: {title, run, total, at} (services.class_live).
    tutorial = Column(JSON, nullable=True)


class Class(Base):
    """A staff member's class: the join code students sign up with, and whether
    sign-up is open. One per staff member for now (``instructor_id`` unique);
    students point at it with ``User.class_id``."""

    __tablename__ = "classes"

    id = Column(String, primary_key=True, default=new_id)
    instructor_id = Column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    join_code = Column(String, nullable=True, unique=True)
    signup_open = Column(Boolean, default=False, server_default=false(), nullable=False)
    # The agent's read-only tutor for this class's students (off until switched on).
    tutor_enabled = Column(Boolean, default=False, server_default=false(), nullable=False)
    # Since when its students' labs and exercise clocks stand still (None: they
    # don't; see services.class_live).
    paused_at = Column(UtcDateTime, nullable=True)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)


class ClassMessage(Base):
    """What the instructor told the class, or one student of it (``user_id``)."""

    __tablename__ = "class_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    class_id = Column(
        String, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = Column(String, nullable=True)
    text = Column(Text, nullable=False)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)


SESSION_PURPOSES = ("browser", "api")


class UserSession(Base):
    """A signed-in browser, or an API token a user made for an external agent
    (``purpose`` ``api``, with a ``label``). The token is only ever stored hashed."""

    __tablename__ = "sessions"

    token_hash = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = Column(String, default="browser", server_default="browser", nullable=False)
    label = Column(String, nullable=True)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)
    expires_at = Column(UtcDateTime, nullable=False)
    last_seen_at = Column(UtcDateTime, nullable=True)


class AgentChat(Base):
    """A conversation with the agent. ``mode`` is ``full`` (staff) or ``tutor``
    (a student); ``topology_id`` is the topology it was started on, if any.
    Read access follows the topology rule (``services.agent.access``)."""

    __tablename__ = "agent_chats"

    id = Column(String, primary_key=True, default=new_id)
    owner_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    topology_id = Column(
        String, ForeignKey("topologies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title = Column(String, nullable=False, default="New chat")
    mode = Column(String, nullable=False, default="full")
    # Risky tool calls run without asking (deletes always ask).
    auto_approve = Column(Boolean, default=False, server_default=false(), nullable=False)
    last_job_id = Column(String, nullable=True)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)
    updated_at = Column(UtcDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class AgentMessage(Base):
    """One turn of a chat, append-only. ``content`` is provider-neutral (what the
    UI renders and any provider can replay); ``provider_raw`` is the provider's
    own record of an assistant turn (replayed unchanged to that provider)."""

    __tablename__ = "agent_messages"
    __table_args__ = (Index("ix_agent_messages_chat_seq", "chat_id", "seq", unique=True),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(String, ForeignKey("agent_chats.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    role = Column(String, nullable=False)  # user | assistant | tool | note
    content = Column(JSON, nullable=False)
    provider_raw = Column(JSON, nullable=True)
    job_id = Column(String, nullable=True)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)


class Exercise(Base):
    """An exercise on a staff member's topology: goals its students work toward
    in their copies. A table of its own, never the topology's JSON, because that
    is copied to every student and this holds the checks and answers
    (``services.exercises`` decides what a student sees)."""

    __tablename__ = "exercises"

    id = Column(String, primary_key=True, default=new_id)
    topology_id = Column(
        String, ForeignKey("topologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title = Column(String, nullable=False)
    instructions = Column(Text, nullable=False, default="")
    # [{id, title, kind, check, hold, answers, choices, hint, explanation, solution}]
    # (api.schemas.ExerciseGoal)
    goals = Column(JSON, nullable=False)
    # {steps: [{node, command, keep}], traffic: [...]}: run when a student starts.
    setup = Column(JSON, nullable=True)
    # [{name, kind, …}]: what differs per student (``domain.exercise_values``).
    per_student = Column(JSON, nullable=True)
    # Minutes; past it a try counts as over time, nothing is locked. None: no limit.
    time_limit_min = Column(Integer, nullable=True)
    # Whether the AI tutor may help while a student is working on it.
    tutor_allowed = Column(Boolean, default=False, server_default=false(), nullable=False)
    # Students learn what they met only once they submit.
    results_at_submit = Column(Boolean, default=False, server_default=false(), nullable=False)
    # How the last AI student got on with it (``services.ai_student``).
    ai_try = Column(JSON, nullable=True)
    version = Column(Integer, default=1, nullable=False)
    created_at = Column(UtcDateTime, default=utcnow, nullable=False)
    updated_at = Column(UtcDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ExerciseTry(Base):
    """One go at an exercise, from Start to Submit. It belongs to the exercise and
    the student, not to the student's copy, so it outlives an unpublished lesson.
    All of a student's tries are kept (``services.exercises.KEEP_TRIES``).
    ``user_id`` is ``""`` with accounts off (no foreign key: the services keep it consistent)."""

    __tablename__ = "exercise_tries"
    __table_args__ = (
        Index("ix_exercise_tries_unique", "exercise_id", "user_id", "number", unique=True),
    )

    id = Column(String, primary_key=True, default=new_id)
    exercise_id = Column(String, ForeignKey("exercises.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(String, nullable=False, index=True)
    number = Column(Integer, nullable=False)
    started_at = Column(UtcDateTime, default=utcnow, nullable=False)
    submitted_at = Column(UtcDateTime, nullable=True)
    # When the exercise's lab setup last ran (another deploy needs it again).
    setup_at = Column(UtcDateTime, nullable=True)
    # goal id -> its progress (domain.exercises).
    progress = Column(JSON, nullable=False, default=dict)
    # Set by submitting: the goals and the time limit as they were then.
    goals = Column(JSON, nullable=True)
    time_limit_min = Column(Integer, nullable=True)
    # And this student's ``per_student`` values, by name.
    own_values = Column(JSON, nullable=True)
    # [[from, to], ...] (iso): while the class was paused, which doesn't count.
    pauses = Column(JSON, nullable=True)


class AppSetting(Base):
    """Instance settings changed from the UI, by key."""

    __tablename__ = "app_settings"

    key = Column(String, primary_key=True)
    value = Column(JSON, nullable=True)
