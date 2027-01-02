"""The live class: who is working on what, a word to everybody, and a pause.

``view`` is what the instructor watches (polled every few seconds): each student,
the lab they have up, the exercise they are at and why they may need help
(``domain.class_live.attention``). ``now`` is the other side, what a student's
browser asks for just as often: what the instructor said, to the class or about an
exercise they handed in, and whether the class is paused.

**A pause** stops three things for a class's students. Their labs freeze (every node
stands still where it is, ``DeploymentEngine.pause_nodes``), the clocks of their
exercises stop (the pause is written into each open try when it ends,
``ExerciseTry.pauses``), and the API refuses what would change a lab or an exercise
(``api.access.owned_topology`` → 409 ``class_paused``; saving a drawing still works).
Saying it comes first and freezing second, and the other way round at the end, so
that nobody works in a lab that is about to stand still. A lab that was still starting
is frozen when it is up (``hold``).

A forgotten pause would lock students out at home, so it ends by itself after
``Settings.class_pause_max_minutes``. It lives in the database and in Docker, not in
this process: a restart changes nothing about it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete as sql_delete
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from api.errors import Conflict, Forbidden, Invalid, NotFound
from db.models import (
    STAFF_ROLES,
    Class,
    ClassMessage,
    Exercise,
    ExerciseTry,
    Job,
    Topology,
    User,
    utcnow,
)
from domain import class_live as domain
from domain import exercises as exercise_domain
from engine.base import EngineState
from services import deployment, exercises
from services.accounts import LAB_STATUSES, Identity, class_of, class_paused_at

if TYPE_CHECKING:
    from services.jobs import JobRunner
    from services.terminals import Terminals

log = logging.getLogger(__name__)

Json = dict[str, Any]

MESSAGE_MAX = 500
# Older ones are forgotten when a new one is sent.
KEEP_MESSAGES = 50
# What a student who comes in later still gets to read.
NEWS_FOR = timedelta(hours=12)
# And one who only signs up now: what this class was told, not the one before it.
NEWCOMERS_TOO = timedelta(hours=2)
# Labs saved and stopped at once: saving commits every node's disk.
STOP_AT_ONCE = 3
WATCH_EVERY_S = 30
# A node that a save holds right now can't be frozen: look again.
FREEZE_TRIES = 3
FREEZE_RETRY_S = 1.0


# ── whose class ─────────────────────────────────────────────────────


def class_for(db: Session, identity: Identity, instructor_id: str | None = None) -> Class:
    """The caller's class, or for an admin the one of ``instructor_id``."""
    if not identity.user_id:
        raise Conflict("Accounts are off on this instance; there is no class", code="accounts_off")
    wanted = instructor_id or identity.user_id
    if wanted != identity.user_id:
        if not identity.is_admin:
            raise Forbidden("Only an admin can look at another class", code="admin_only")
        teacher = db.get(User, wanted)
        if teacher is None or teacher.role not in STAFF_ROLES:
            raise NotFound("Instructor")
    cls = class_of(db, wanted)
    db.commit()
    return cls


def refuse_while_paused(db: Session, identity: Identity) -> None:
    if identity.is_student and class_paused_at(db, identity.user_id) is not None:
        raise Conflict("Your instructor has paused the class", code="class_paused")


# ── what the instructor sees ────────────────────────────────────────


def view(db: Session, cls: Class) -> Json:
    now = utcnow()
    students = list(
        db.scalars(
            select(User)
            .where(User.class_id == cls.id, User.role == "student")
            .order_by(User.username)
        )
    )
    ids = [u.id for u in students]
    labs, (tries, unread) = _labs(db, ids), _tries(db, cls, ids, now)
    rows = []
    for u in students:
        row: Json = {
            "id": u.id,
            "username": u.username,
            "last_seen_at": u.last_seen_at,
            "here": domain.here(u.last_seen_at, now),
            "help_at": domain.asks(u.help_at, now),
            "lab": labs.get(u.id),
            "exercise": tries.get(u.id),
            "to_read": unread.get(u.id),
            "tutorial": _following(u.tutorial, now),
        }
        row["attention"] = domain.attention(row, now)
        rows.append(row)
    return {
        "instructor_id": cls.instructor_id,
        "now": now,
        "paused_at": cls.paused_at,
        "students": rows,
        "messages": _messages(db, cls),
    }


def _following(tutorial: Json | None, now: datetime) -> Json | None:
    at = exercise_domain.parse((tutorial or {}).get("at"))
    return {**tutorial, "at": at} if at is not None and now - at <= domain.TODAY else None


def _labs(db: Session, ids: list[str]) -> dict[str, Json]:
    """Each student's lab: the one that is up, else one that failed to start. Without
    the topologies' JSON, which is large and not needed here."""
    found: dict[str, Json] = {}
    rank = {s: i for i, s in enumerate(("deployed", "deploying", "destroying", "error"))}
    for tid, owner, name, status, source in db.execute(
        select(
            Topology.id, Topology.owner_id, Topology.name, Topology.status, Topology.source_id
        ).where(
            Topology.owner_id.in_(ids),
            Topology.status.in_((*LAB_STATUSES, "error")),
            Topology.retired_at.is_(None),
        )
    ):
        if owner not in found or rank[status] < rank[found[owner]["status"]]:
            found[owner] = {"id": tid, "name": name, "status": status, "lesson_id": source}
    return found


def _tries(
    db: Session, cls: Class, ids: list[str], now: datetime
) -> tuple[dict[str, Json], dict[str, Json]]:
    """The exercise each student is at: the try something last happened in. And the
    newest thing they handed in that waits to be read, wherever they have gone since."""
    unread: dict[str, tuple[datetime, Json]] = {}
    found: dict[str, tuple[datetime, Exercise, ExerciseTry]] = {}
    for ex, t in db.execute(
        select(Exercise, ExerciseTry)
        .join(Exercise, Exercise.id == ExerciseTry.exercise_id)
        .join(Topology, Topology.id == Exercise.topology_id)
        .where(ExerciseTry.user_id.in_(ids), Topology.owner_id == cls.instructor_id)
    ):
        answers = exercises.to_read(ex, t)
        if answers and (t.user_id not in unread or t.submitted_at > unread[t.user_id][0]):
            about = {"id": ex.id, "title": ex.title, "number": t.number, "answers": answers}
            unread[t.user_id] = (t.submitted_at, about)
        moved = t.submitted_at or domain.last_moved(t.started_at, t.progress or {})
        if now - moved <= domain.TODAY and (t.user_id not in found or moved > found[t.user_id][0]):
            found[t.user_id] = (moved, ex, t)
    out: dict[str, Json] = {}
    for user_id, (moved, ex, t) in found.items():
        pauses = exercises.pauses_of(t, cls.paused_at, now)
        seen = exercises.try_out(ex, t, cls.paused_at)
        out[user_id] = {
            "id": ex.id,
            "title": ex.title,
            "topology_id": ex.topology_id,
            "number": t.number,
            "started_at": t.started_at,
            "submitted_at": t.submitted_at,
            "elapsed_s": round(
                exercise_domain.worked_s(t.started_at, t.submitted_at or now, pauses)
            ),
            "time_limit_min": t.time_limit_min if t.submitted_at else ex.time_limit_min,
            "over_by_s": seen["over_by_s"],
            "quiet_s": round(exercise_domain.worked_s(moved, now, pauses)),
            "met": seen["met"],
            "total": seen["total"],
            "goals": [
                {k: g[k] for k in ("id", "title", "kind", "met", "tries", "outcome", "to_read")}
                for g in seen["goals"]
            ],
        }
    return out, {user_id: about for user_id, (_, about) in unread.items()}


# ── a word to the class ─────────────────────────────────────────────


def _messages(db: Session, cls: Class) -> list[Json]:
    rows = db.execute(
        select(ClassMessage, User.username)
        .outerjoin(User, User.id == ClassMessage.user_id)
        .where(ClassMessage.class_id == cls.id, ClassMessage.created_at >= utcnow() - NEWS_FOR)
        .order_by(ClassMessage.id.desc())
        .limit(20)
    )
    return [
        {"id": m.id, "text": m.text, "at": m.created_at, "to": to if m.user_id else None}
        for m, to in rows
    ]


def say(db: Session, cls: Class, text: str, student_id: str | None) -> None:
    text = text.strip()
    if not text or len(text) > MESSAGE_MAX:
        raise Invalid(f"A message has 1 to {MESSAGE_MAX} characters", code="bad_message")
    if student_id is not None:
        student = _student(db, cls, student_id)
        student.help_at = None  # answered
    db.add(ClassMessage(class_id=cls.id, user_id=student_id, text=text))
    db.flush()
    kept = select(ClassMessage.id).where(ClassMessage.class_id == cls.id)
    kept = kept.order_by(ClassMessage.id.desc()).limit(KEEP_MESSAGES)
    db.execute(
        sql_delete(ClassMessage)
        .where(ClassMessage.class_id == cls.id, ClassMessage.id.not_in(kept))
        .execution_options(synchronize_session=False)
    )
    db.commit()


def take_back(db: Session, cls: Class, message_id: int) -> None:
    db.execute(
        sql_delete(ClassMessage).where(
            ClassMessage.id == message_id, ClassMessage.class_id == cls.id
        )
    )
    db.commit()


def helped(db: Session, cls: Class, student_id: str) -> None:
    _student(db, cls, student_id).help_at = None
    db.commit()


def _student(db: Session, cls: Class, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None or user.role != "student" or user.class_id != cls.id:
        raise NotFound("Student")
    return user


# ── what a student hears (and staff: who stopped their lab) ─────────


def now_for(db: Session, identity: Identity, terminals: Terminals) -> Json:
    user = db.get(User, identity.user_id) if identity.user_id else None
    cls = db.get(Class, user.class_id) if user is not None and user.class_id else None
    if user is None or cls is None:
        return {
            "paused_at": None,
            "help_at": None,
            "messages": [],
            "stopped": _stopped_by_others(db, user) if user is not None else [],
            "feedback": [],
            "hands": _hands(db, user) if user is not None else [],
            "visits": [],
        }
    since = max(utcnow() - NEWS_FOR, user.created_at - NEWCOMERS_TOO)
    rows = db.scalars(
        select(ClassMessage)
        .where(
            ClassMessage.class_id == cls.id,
            ClassMessage.created_at >= since,
            or_(ClassMessage.user_id.is_(None), ClassMessage.user_id == user.id),
        )
        .order_by(ClassMessage.id.desc())
        .limit(10)
    )
    return {
        "paused_at": cls.paused_at,
        "help_at": domain.asks(user.help_at, utcnow()),
        "messages": [
            {"id": m.id, "text": m.text, "at": m.created_at, "to_you": m.user_id is not None}
            for m in rows
        ],
        "stopped": _stopped_by_others(db, user, cls.instructor_id),
        "feedback": exercises.feedback_for(db, user.id, cls.instructor_id),
        "hands": [],
        "visits": _visits(db, user, cls.instructor_id, terminals),
    }


def _hands(db: Session, staff: User) -> list[Json]:
    """Who of their class asks for help, the one waiting longest first."""
    rows = db.scalars(
        select(User)
        .join(Class, Class.id == User.class_id)
        .where(Class.instructor_id == staff.id, User.role == "student", User.help_at.is_not(None))
        .order_by(User.help_at)
    )
    now = utcnow()
    return [
        {"id": u.id, "username": u.username, "at": u.help_at}
        for u in rows
        if domain.asks(u.help_at, now)
    ]


def _visits(db: Session, user: User, instructor_id: str, terminals: Terminals) -> list[Json]:
    """Devices of this student's lab that somebody else has a terminal on right now:
    they can change things there, which nobody should wonder about."""
    labs = db.scalars(
        select(Topology.id).where(Topology.owner_id == user.id, Topology.status == "deployed")
    )
    return [
        {"topology_id": tid, "node_id": node, "by_instructor": by == instructor_id}
        for tid in labs
        for by, node in sorted(terminals.visitors(tid, user.id))
    ]


def _stopped_by_others(db: Session, user: User, instructor_id: str | None = None) -> list[Json]:
    """This user's labs that somebody else stopped lately and that are still down,
    the newest first."""
    stops = db.execute(
        select(Job.id, Job.params, Job.finished_at, Topology.id, Topology.name)
        .join(Topology, Topology.id == Job.topology_id)
        .where(
            Topology.owner_id == user.id,
            Topology.retired_at.is_(None),
            Topology.status == "idle",
            Job.kind == "destroy",
            Job.status == "succeeded",
            Job.finished_at >= utcnow() - NEWS_FOR,
        )
        .order_by(Job.finished_at.desc())
    )
    last: dict[str, tuple] = {}  # how each of them went down the last time
    for job_id, params, at, topology_id, name in stops:
        last.setdefault(topology_id, (job_id, params or {}, at, name))
    return [
        {
            "id": job_id,
            "name": name,
            "at": at,
            "saved": bool(params.get("save")),
            "by_instructor": params["by"] == instructor_id,
        }
        for job_id, params, at, name in last.values()
        if params.get("by") not in (None, user.id)
    ]


def ask_for_help(db: Session, identity: Identity, asking: bool) -> None:
    user = db.get(User, identity.user_id) if identity.is_student and identity.user_id else None
    if user is None:
        raise Conflict("Only a student can ask their instructor for help", code="not_a_student")
    if not asking:
        user.help_at = None
    elif domain.asks(user.help_at, utcnow()) is None:  # a second click doesn't start over
        user.help_at = utcnow()
    db.commit()


def follow_tutorial(db: Session, identity: Identity, title: str, run: int, total: int) -> None:
    """How far a student is in a tutorial, which only their browser knows."""
    user = db.get(User, identity.user_id) if identity.is_student and identity.user_id else None
    if user is not None:
        user.tutorial = {"title": title, "run": run, "total": total, "at": utcnow().isoformat()}
        db.commit()


# ── the pause ───────────────────────────────────────────────────────


class ClassLive:
    """Pausing and stopping a class's labs: one at a time per class."""

    def __init__(self, runner: JobRunner) -> None:
        self.runner = runner
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._stopping: set[str] = set()

    def _running(self, class_id: str) -> list[tuple[str, str, EngineState]]:
        """(student, lab, where it is) for every lab of the class that is up."""
        with self.runner.session_factory() as db:
            rows = db.execute(
                select(User.username, Topology.name, Topology.engine_state)
                .join(User, User.id == Topology.owner_id)
                .where(
                    User.class_id == class_id,
                    User.role == "student",
                    Topology.engine_state.is_not(None),
                    Topology.status.in_(("deployed", "error")),
                )
            ).all()
        states = [(who, lab, EngineState.from_dict(raw)) for who, lab, raw in rows]
        return [(who, lab, s) for who, lab, s in states if s is not None]

    async def _each(
        self, class_id: str, act: Callable[[EngineState], Any]
    ) -> tuple[int, list[str]]:
        """Do this to every lab; how many there are, and where it did not work."""
        labs = await asyncio.to_thread(self._running, class_id)
        found = await asyncio.gather(*(act(s) for _, _, s in labs), return_exceptions=True)
        problems = []
        for (who, lab, _), result in zip(labs, found, strict=True):
            if isinstance(result, BaseException):
                log.warning("Class %s: %s's lab '%s': %s", class_id, who, lab, result)
                problems.append(f"{who}: {lab}")
        return len(labs), problems

    async def _freeze(self, state: EngineState) -> None:
        for left in reversed(range(FREEZE_TRIES)):
            try:
                await self.runner.engine.pause_nodes(state)
                if all(s.state != "running" for s in await self.runner.engine.status(state)):
                    return
            except Exception:
                if not left:
                    raise
            await asyncio.sleep(FREEZE_RETRY_S)

    async def pause(self, class_id: str) -> Json:
        async with self._locks[class_id]:
            self._set_paused(class_id, utcnow())
            labs, problems = await self._each(class_id, self._freeze)
        return {"labs": labs, "problems": problems}

    async def resume(self, class_id: str) -> Json:
        async with self._locks[class_id]:
            labs, problems = await self._each(class_id, self.runner.engine.unpause_nodes)
            await asyncio.to_thread(self._end_pause, class_id)
        return {"labs": labs, "problems": problems}

    def _set_paused(self, class_id: str, at: datetime) -> None:
        with self.runner.session_factory() as db:
            cls = db.get(Class, class_id)
            if cls is not None and cls.paused_at is None:
                cls.paused_at = at
                db.commit()

    def _end_pause(self, class_id: str) -> None:
        """The clocks go on: what stood still is taken off every open try."""
        with self.runner.session_factory() as db:
            cls = db.get(Class, class_id)
            if cls is None or cls.paused_at is None:
                return
            exercises.add_pause(db, class_id, cls.paused_at, utcnow())
            cls.paused_at = None
            db.commit()

    async def hold(self, topology_id: str) -> None:
        """A lab just came up: if its student's class is paused, it waits too."""
        with self.runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            user = db.get(User, topo.owner_id) if topo is not None and topo.owner_id else None
            class_id = user.class_id if user is not None else None
        if class_id is None:
            return
        async with self._locks[class_id]:
            with self.runner.session_factory() as db:
                cls, topo = db.get(Class, class_id), db.get(Topology, topology_id)
                state = EngineState.from_dict(topo.engine_state) if topo else None
                if cls is None or cls.paused_at is None or state is None:
                    return
            with contextlib.suppress(Exception):
                await self._freeze(state)

    async def watch(self, limit: timedelta) -> None:
        """Runs as long as the app: a pause nobody ended ends by itself."""
        while True:
            try:
                with self.runner.session_factory() as db:
                    forgotten = list(
                        db.scalars(select(Class.id).where(Class.paused_at <= utcnow() - limit))
                    )
                for class_id in forgotten:
                    log.warning("Class %s was paused for %s: it goes on", class_id, limit)
                    await self.resume(class_id)
            except Exception as exc:
                log.warning("Looking for forgotten pauses failed: %s", exc)
            await asyncio.sleep(WATCH_EVERY_S)

    # ── the end of the class ──
    def stop_labs(self, db: Session, class_id: str, *, save: bool, by: str | None) -> int:
        """Save (if asked) and stop every lab of the class, a few at a time, in the
        background. Returns how many there are to stop. ``by``: who asked for it."""
        if class_id in self._stopping:
            raise Conflict("The labs are being stopped already", code="already_stopping")
        ids = list(
            db.scalars(
                select(Topology.id)
                .join(User, User.id == Topology.owner_id)
                .where(
                    User.class_id == class_id,
                    User.role == "student",
                    Topology.engine_state.is_not(None),
                    Topology.status.in_(("deployed", "error")),
                )
            )
        )
        if ids:
            self._stopping.add(class_id)
            self.runner.spawn(self._stop_all(class_id, ids, save, by), name=f"stop-labs:{class_id}")
        return len(ids)

    async def _stop_all(self, class_id: str, ids: list[str], save: bool, by: str | None) -> None:
        gate = asyncio.Semaphore(STOP_AT_ONCE)

        async def stop(topology_id: str) -> None:
            async with gate:
                with self.runner.session_factory() as db:
                    topo = db.get(Topology, topology_id)
                    if topo is None:
                        return
                    try:
                        job = deployment.start_destroy(
                            db, self.runner, topo, save=save and topo.status == "deployed", by=by
                        )
                    except Conflict as exc:  # the student was faster
                        log.info("Stopping the class's labs: %s stays: %s", topology_id, exc)
                        return
                    job_id = job.id
                await self.runner.wait(job_id)

        try:
            await asyncio.gather(*(stop(i) for i in ids), return_exceptions=True)
        finally:
            self._stopping.discard(class_id)
