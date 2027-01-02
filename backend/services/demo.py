"""The demo (``AE3GIS_DEMO``, ``./start.sh --demo``): a class already under way, for
someone who wants to look around. Labs are simulated (``engine.demo``), everything else
is the real app, and it all starts afresh with the backend.

The class: a published lesson with an exercise, and students who handed it in, are at
it now, are still in its tutorial and ask for help, or aren't there. What the students' labs hold was typed in them, so every
check, comment and submitted lab is as it would be for real.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from config import DEMO_PASSWORD, Settings
from db.models import Exercise, ExerciseTry, Topology, User, utcnow
from domain import passwords
from engine.base import EngineState
from services import accounts, class_live, deployment, exercises, marked, presets, topologies
from services.jobs import JobRunner

log = logging.getLogger(__name__)

Json = dict[str, Any]
INSTRUCTOR = "rivera"
VISITOR = "alex"  # the student a visitor is: nothing done yet
LESSON = "two-subnet-demo"
DRAFT = "ics-scenario-b"  # something larger to look at
HERE = ("sam", "jordan", "kim")  # with a lab of their own, and always in the room
LOOKS_EVERY_S = 60  # well within what counts as being there (domain.class_live.here)
# What the others have done: (goal, minutes into the try, what was answered).
Steps = list[tuple[str, float, str]]
NOOR: Steps = [
    ("reach", 2, ""),
    ("code", 6, "HERON-42"),
    ("web", 11, ""),
    ("hops", 14, "Two"),
    ("hello", 19, ""),
    (
        "why",
        24,
        "Host B is in another network, so Host A can't find it on its own link. It sends the "
        "packet to its gateway, and the gateway knows where to go next.",
    ),
]
SAM_FIRST: Steps = [("reach", 3, ""), ("hops", 9, "One"), ("code", 16, "HERON-42")]
SAM: Steps = [
    ("reach", 1, ""),
    ("web", 4, ""),
    ("hello", 7, ""),
    ("hops", 9, "Two"),
    ("code", 10, "HERON-42"),
    ("why", 15, "Because without a gateway it only knows the devices on its own switch."),
]
JORDAN: Steps = [("reach", 2, ""), ("code", 7, "HERON-42"), ("web", 10, "")]


def sign_ins(settings: Settings) -> list[Json]:
    """Who a visitor can be. An admin with a password of its own isn't for visitors."""
    found = [
        ("instructor", INSTRUCTOR, "A class, a lesson, and work to read"),
        ("student", VISITOR, "A lesson to open, with a tutorial and an exercise"),
    ]
    if settings.bootstrap_password == DEMO_PASSWORD:
        name = settings.bootstrap_username or "admin"
        found.append(("admin", name, "Everyone's topologies, staff and the host"))
    return [{"role": r, "username": n, "password": DEMO_PASSWORD, "about": a} for r, n, a in found]


def fill(db: Session) -> list[str]:
    """The accounts, the lesson and the finished work. Returns the students whose labs
    are to come (``play``); none when it was filled before."""
    if db.scalar(select(User).where(User.username == INSTRUCTOR)) is not None:
        return []
    teacher, _ = accounts.create_staff(db, username=INSTRUCTOR, role="instructor")
    hashed = passwords.hash_password(DEMO_PASSWORD)
    teacher.password_hash, teacher.must_change_password = hashed, False
    who = accounts.identity_of(db, teacher)
    group = accounts.class_of(db, teacher.id)
    accounts.update_class_settings(db, group, signup_open=True)
    for name in (VISITOR, "jordan", "kim", "noor", "sam"):
        db.add(User(username=name, password_hash=hashed, role="student", class_id=group.id))
    db.commit()

    presets.create(db, who, DRAFT)
    lesson, _ = presets.create(db, who, LESSON)
    topologies.set_published(db, lesson, True)
    [ex] = exercises.for_topology(db, lesson)
    now = utcnow()
    noor = _user(db, "noor")  # was here yesterday
    topologies.copy_for(db, accounts.identity_of(db, noor), lesson)
    noor.last_seen_at = now - timedelta(days=1, hours=1)
    _done(db, ex, noor, NOOR, now - timedelta(days=1, hours=2), minutes=25)
    said = "Exactly. And what tells the gateway where to go next?"
    exercises.review(db, ex, noor.id, 1, "why", met=True, comment=said)
    _done(db, ex, _user(db, "sam"), SAM_FIRST, now - timedelta(days=1), minutes=18)
    kim, tutorial = _user(db, "kim"), lesson.data["tutorials"][0]
    steps = [c for c in tutorial["cells"] if c["kind"] == "command"]
    class_live.follow_tutorial(db, accounts.identity_of(db, kim), tutorial["title"], 2, len(steps))
    kim.help_at = now
    db.commit()
    return list(HERE)


def _user(db: Session, name: str) -> User:
    return db.scalars(select(User).where(User.username == name)).one()


def _done(
    db: Session, ex: Exercise, user: User, steps: Steps, began: datetime, *, minutes: float
) -> None:
    """A try from the past, as far as the student got with it."""
    t = exercises.begin(db, ex, user.id, setup_at=began)
    _walk(db, ex, t, steps, began, {})
    exercises.submit(db, ex, t, at=began + timedelta(minutes=minutes))


def _walk(
    db: Session, ex: Exercise, t: ExerciseTry, steps: Steps, began: datetime, found: Json
) -> None:
    """Play a try's steps, each at its minute. ``found``: what the checks said of the
    lab, where there is one."""
    goals = {g["id"]: g for g in ex.goals or []}
    for goal_id, _, said in steps:
        if said:
            exercises.answer(db, ex, t, goal_id, said)
        else:
            result = found.get(goal_id, {"status": "met"})
            exercises.record_checks(db, t.id, [goals[goal_id]], {goal_id: result})
    db.refresh(t)
    progress = {k: dict(p) for k, p in (t.progress or {}).items()}
    for goal_id, minute, _ in steps:
        at = (began + timedelta(minutes=minute)).isoformat()
        p = progress[goal_id]
        p.update({k: at for k in ("met_at", "answered_at") if p.get(k)})
    t.progress, t.started_at = progress, began
    db.commit()


async def attend(runner: JobRunner) -> None:
    """Runs as long as the app: nobody is at the classmates' browsers, which is what
    says that a student is there."""
    while True:
        with runner.session_factory() as db:
            db.execute(update(User).where(User.username.in_(HERE)).values(last_seen_at=utcnow()))
            db.commit()
        await asyncio.sleep(LOOKS_EVERY_S)


async def play(runner: JobRunner, name: str) -> None:
    """A student with a lab of their own: deployed, and for those at the exercise worked
    in, and for ``sam`` handed in."""
    with runner.session_factory() as db:
        student = accounts.identity_of(db, _user(db, name))
        lesson = db.scalars(select(Topology).where(Topology.published.is_(True))).one()
        topo, _ = topologies.copy_for(db, student, lesson)
        job = deployment.start_deploy(db, runner, topo)
        tid, job_id = topo.id, job.id
    await runner.wait(job_id)
    with runner.session_factory() as db:
        topo = db.get(Topology, tid)
        state = EngineState.from_dict(topo.engine_state) if topo else None
        if topo is None or state is None or topo.status != "deployed":
            log.warning("The demo's lab of %s didn't come up", name)
            return
        if name == "kim":  # still in the tutorial
            return
        [ex] = exercises.for_topology(db, db.get(Topology, topo.source_id))
        steps = SAM if name == "sam" else JORDAN
        solved = {goal_id for goal_id, _, _ in steps}
        goals = [g for g in ex.goals if g["id"] in solved]
        lines = [*(ex.setup or {}).get("steps", []), *(s for g in goals for s in _solution(g))]
        ex_id = ex.id
    for line in lines:
        argv = marked.argv_for(line["command"])
        await runner.engine.exec_output(state, line["node"], argv)
    found = await runner.exercises.evaluate(tid, [g for g in goals if g["kind"] == "check"])
    with runner.session_factory() as db:
        ex, topo = db.get(Exercise, ex_id), db.get(Topology, tid)
        t = exercises.begin(db, ex, _user(db, name).id, setup_at=utcnow())
        began = utcnow() - timedelta(minutes=16 if name == "sam" else 12)
        _walk(db, ex, t, steps, began, {k: r.to_dict() for k, r in found.items()})
        if name == "sam" and exercises.submit(db, ex, t):
            runner.submissions.take(db, tid, t)


def _solution(goal: Json) -> list[Json]:
    return goal.get("solution") or []


def start(runner: JobRunner) -> None:
    """Fill the demo (call on the app loop): the accounts at once, the labs beside it."""
    with runner.session_factory() as db:
        to_play = fill(db)
    for name in to_play:
        runner.spawn(play(runner, name), name=f"demo:{name}")
