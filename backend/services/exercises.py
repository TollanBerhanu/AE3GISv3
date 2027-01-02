"""Exercises: writing them, a student's tries, and who sees what.

An exercise belongs to a staff member's topology. A student works on it in
their lesson copy: ``home`` leads from the copy to the topology whose exercises
it has. Their tries belong to the exercise and to them (``ExerciseTry``), so
resetting the copy, or unpublishing the lesson (which removes the copy), keeps
them. They go with the exercise, its topology or the student's account.

**What a student sees** is ``student_view`` and nothing else: titles,
instructions, whether a goal has a hint, a hint they opened, the explanation of
a goal they met (of every goal once they submitted), and their own answers.
Checks, accepted answers, solutions, the lab setup, unopened hints and
unearned explanations never leave the server for a student. They are in no
topology JSON (so in no record, export or copy), no job, event or log, and the
agent's tools read ``agent_view``, which never has more than the student's.

**A try** runs from Start to Submit. Starting over makes another and keeps the ones
before, with what the instructor said about them (``KEEP_TRIES``).
Everything that changes one goes through ``_edit``, which re-reads the row under
a lock: a check that finishes while the student opens a hint loses neither.

Runs in the lab (setup, checks, "Try it now", "Test this exercise") are
``services.exercise_runs``.
"""

from __future__ import annotations

import copy
import threading
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session, object_session

from api.errors import Conflict, Forbidden, Invalid, NotFound
from db.models import (
    STAFF_ROLES,
    AppSetting,
    Class,
    Exercise,
    ExerciseTry,
    Topology,
    User,
    utcnow,
)
from domain import exercise_values
from domain import exercises as domain
from services import jobs
from services.accounts import Identity, class_paused_at, student_ids_of, teacher_of

if TYPE_CHECKING:
    from services.jobs import JobRunner

Json = dict[str, Any]

# Whoever has no account (accounts off).
NOBODY = ""

# Tries kept per student and exercise: the first one and the newest. Nobody gets here
# by working; it bounds what starting over again and again can store.
KEEP_TRIES = 20

# An instructor goes through a try goal by goal. The student is told once, when they
# have been done for this long.
FEEDBACK_AFTER = timedelta(seconds=20)

# Tries are read, changed and written back whole; requests (threads) and checks
# (the loop) both do it.
_LOCK = threading.Lock()


# ── whose exercises, whose tries ────────────────────────────────────


def home(db: Session, topo: Topology) -> Topology | None:
    """The topology whose exercises ``topo`` has: its lesson for a student's
    lesson copy (None once that is no longer published), else itself."""
    if topo.source_id is None:
        return topo
    source = db.get(Topology, topo.source_id)
    return source if source is not None and source.published else None


def tryer(topo: Topology) -> str:
    """Whose tries a topology shows: its owner's."""
    return topo.owner_id or NOBODY


def for_topology(db: Session, topo: Topology) -> list[Exercise]:
    """The exercises a topology shows, as they are for the person whose tries it shows."""
    source = home(db, topo)
    if source is None:
        return []
    found = db.scalars(
        select(Exercise)
        .where(Exercise.topology_id == source.id)
        .order_by(Exercise.created_at, Exercise.id)
    )
    return [theirs(ex, tryer(topo)) for ex in found]


class Theirs:
    """An exercise as it is for one person: with their own values in place of every
    ``{{name}}`` (``domain.exercise_values``). Anything else is the exercise's."""

    def __init__(self, ex: Exercise, values: dict[str, str]) -> None:
        self._ex = ex
        self.values = values
        self.instructions = exercise_values.fill(ex.instructions or "", values)
        self.goals = [exercise_values.fill_goal(g, values) for g in ex.goals or []]
        self.setup = exercise_values.fill(ex.setup, values)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ex, name)


def _secret(db: Session) -> str:
    """What this server's values follow from (made by migration 0017)."""
    return db.get(AppSetting, "exercise_secret").value


def theirs(
    ex: Exercise | Theirs, person: str, t: ExerciseTry | None = None, *, anew: bool = False
) -> Exercise | Theirs:
    """The exercise as one person has it: what they read, and what their lab and their
    answers are held to. Everything about a try goes through here.

    A try (``t``, else their latest) keeps the values it began with, whatever its author
    changes about them: they are in the student's lab. ``anew``: as the next one begins."""
    if isinstance(ex, Theirs) or not ex.per_student:
        return ex
    db = object_session(ex)
    mine = values_of(db, ex.topology_id, ex.per_student, person)
    if not anew:
        mine = _kept(mine, ex.per_student, t or latest_try(db, ex, person))
    return Theirs(ex, mine)


def _kept(mine: dict[str, str], specs: list[Json], t: ExerciseTry | None) -> dict[str, str]:
    """``mine``, but for what this try began with."""
    had = (t.own_values or {}) if t is not None else {}
    fits = (s for s in specs if s["name"] in had and exercise_values.still_fits(s, had[s["name"]]))
    return {**mine, **{s["name"]: had[s["name"]] for s in fits}}


def values_in_lab(db: Session, topo: Topology, specs: list[Json]) -> dict[str, str]:
    """The author's own values, for a test on their lab: of the try they are in the
    middle of there, if they are, so that both ask the same of it."""
    person = tryer(topo)
    going = db.scalars(
        select(ExerciseTry)
        .join(Exercise, Exercise.id == ExerciseTry.exercise_id)
        .where(
            Exercise.topology_id == topo.id,
            ExerciseTry.user_id == person,
            ExerciseTry.submitted_at.is_(None),
        )
        .order_by(ExerciseTry.started_at.desc())
    ).first()
    return _kept(values_of(db, topo.id, specs, person), specs, going)


def values_in(ex: Exercise | Theirs) -> dict[str, str]:
    return ex.values if isinstance(ex, Theirs) else {}


def values_of(db: Session, topology_id: str, specs: list[Json], person: str) -> dict[str, str]:
    """A person's values in the exercises of a topology."""
    if not specs:
        return {}
    return exercise_values.values_for(
        specs, secret=_secret(db), topology_id=topology_id, person=person
    )


def get_for(db: Session, topo: Topology, exercise_id: str) -> Exercise:
    """An exercise of the topology (or of the lesson it is a copy of)."""
    found = next((e for e in for_topology(db, topo) if e.id == exercise_id), None)
    if found is None:
        raise NotFound("Exercise")
    return found


def check_tryer(identity: Identity, topo: Topology) -> None:
    """Only the topology's owner works on its exercises; staff reading a
    student's copy see the student's try and leave it alone."""
    if identity.user_id is not None and identity.user_id != topo.owner_id:
        raise Forbidden("Only the student can work on their exercise", code="not_owner")


def check_authored(db: Session, topo: Topology) -> Topology:
    """Exercises are written on a staff member's own topology (the caller is
    staff and may edit it: ``api.access.owned_topology`` + ``require_staff``)."""
    owner = db.get(User, topo.owner_id) if topo.owner_id else None
    if topo.source_id or (owner is not None and owner.role not in STAFF_ROLES):
        raise Conflict(
            "Exercises belong to an instructor's own topology, not to a student's",
            code="not_authorable",
        )
    return topo


# ── writing ─────────────────────────────────────────────────────────


# What its author writes (``api.schemas.ExerciseIn``).
FIELDS = (
    "title",
    "instructions",
    "goals",
    "setup",
    "per_student",
    "time_limit_min",
    "tutor_allowed",
    "results_at_submit",
)


def author_view(ex: Exercise) -> Json:
    """Everything, for whoever writes it."""
    return {
        **{k: getattr(ex, k) for k in FIELDS},
        "id": ex.id,
        "topology_id": ex.topology_id,
        "setup": ex.setup or {"steps": [], "traffic": []},
        "per_student": ex.per_student or [],
        "version": ex.version,
        "created_at": ex.created_at,
        "updated_at": ex.updated_at,
        "working": object_session(ex).scalar(
            select(func.count())
            .select_from(ExerciseTry)
            .join(User, User.id == ExerciseTry.user_id)
            .where(
                ExerciseTry.exercise_id == ex.id,
                ExerciseTry.submitted_at.is_(None),
                User.role == "student",
            )
        ),
    }


def create(db: Session, topo: Topology, body: Json, *, limit: int) -> Exercise:
    if len(for_topology(db, topo)) >= limit:
        raise Conflict(
            f"A topology can have {limit} exercises; delete one first", code="exercise_limit"
        )
    ex = Exercise(topology_id=topo.id, version=1, **{k: body[k] for k in FIELDS})
    db.add(ex)
    db.commit()
    db.refresh(ex)
    return ex


def update(db: Session, ex: Exercise, body: Json, *, expected: int | None) -> Exercise:
    """Save it. Students see it at once; what they met stays met unless the way
    that goal is checked changed (``domain.exercises.goal_key``)."""
    with _LOCK:
        db.refresh(ex)
        if expected is not None and expected != ex.version:
            raise Conflict(
                "This exercise was changed elsewhere; reopen it before saving",
                code="version_conflict",
                current_version=ex.version,
            )
        for k in FIELDS:
            setattr(ex, k, body[k])
        ex.version += 1
        db.commit()
    db.refresh(ex)
    return ex


def delete(db: Session, ex: Exercise) -> None:
    """With every student's tries at it."""
    db.delete(ex)
    db.commit()


def copy_all(db: Session, source_id: str, target_id: str) -> None:
    """A staff member's duplicate of a topology gets its exercises, without
    anyone's tries. Goal ids stay: they mean nothing outside their exercise."""
    for ex in db.scalars(
        select(Exercise).where(Exercise.topology_id == source_id).order_by(Exercise.created_at)
    ):
        db.add(copy_one(ex, target_id))
    db.commit()


def copy_one(ex: Exercise, target_id: str) -> Exercise:
    return Exercise(
        topology_id=target_id,
        version=1,
        created_at=ex.created_at,  # their order
        **{k: copy.deepcopy(getattr(ex, k)) for k in FIELDS},
    )


# ── tries ───────────────────────────────────────────────────────────


def tries_of(db: Session, exercise_ids: list[str], user_id: str) -> dict[str, list[ExerciseTry]]:
    out: dict[str, list[ExerciseTry]] = defaultdict(list)
    for t in db.scalars(
        select(ExerciseTry)
        .where(ExerciseTry.exercise_id.in_(exercise_ids), ExerciseTry.user_id == user_id)
        .order_by(ExerciseTry.number)
    ):
        out[t.exercise_id].append(t)
    return out


def latest_try(db: Session, ex: Exercise, user_id: str) -> ExerciseTry | None:
    return db.scalars(
        select(ExerciseTry)
        .where(ExerciseTry.exercise_id == ex.id, ExerciseTry.user_id == user_id)
        .order_by(ExerciseTry.number.desc())
    ).first()


def running_try(db: Session, ex: Exercise, user_id: str) -> ExerciseTry:
    t = latest_try(db, ex, user_id)
    if t is None:
        raise Conflict("Start the exercise first", code="not_started")
    if t.submitted_at is not None:
        raise Conflict("You have submitted this exercise", code="submitted")
    return t


def begin(
    db: Session,
    ex: Exercise,
    user_id: str,
    *,
    setup_at: datetime | None,
    values: dict[str, str] | None = None,
) -> ExerciseTry:
    """A new try, its clock starting now; the one in progress if there is one
    (a second click). ``values``: the student's own, where a lab was prepared with them."""
    with _LOCK:
        db.expire_all()
        before = tries_of(db, [ex.id], user_id).get(ex.id, [])
        last = before[-1] if before else None
        if last is not None and last.submitted_at is None:
            if setup_at is not None:
                last.setup_at = setup_at
            db.commit()
            return last
        for old in before[1 : 2 - KEEP_TRIES]:
            db.delete(old)
        t = ExerciseTry(
            exercise_id=ex.id,
            user_id=user_id,
            number=(last.number if last else 0) + 1,
            started_at=utcnow(),
            setup_at=setup_at,
            progress={},
            own_values=values
            if values is not None
            else values_of(db, ex.topology_id, ex.per_student or [], user_id),
        )
        db.add(t)
        db.commit()
        db.refresh(t)
        return t


def _edit(db: Session, try_id: str, change: Callable[[ExerciseTry, Json], None]) -> bool:
    """Read the try afresh, change its progress, write it back. False: it is gone."""
    with _LOCK:
        db.expire_all()
        t = db.get(ExerciseTry, try_id)
        if t is None:
            return False
        progress = copy.deepcopy(t.progress or {})
        change(t, progress)
        t.progress = progress
        db.commit()
        return True


def _still_running(t: ExerciseTry) -> None:
    if t.submitted_at is not None:
        raise Conflict("You have submitted this exercise", code="submitted")


def _goal(ex: Exercise, goal_id: str, kinds: tuple[str, ...] | None = None) -> Json:
    goal = next((g for g in ex.goals or [] if g["id"] == goal_id), None)
    if goal is None or (kinds and goal["kind"] not in kinds):
        raise NotFound("Goal")
    return goal


def record_checks(
    db: Session,
    try_id: str,
    goals: list[Json],
    found: dict[str, Json],
    *,
    at: datetime | None = None,
    count: bool = True,
    fresh: bool = False,
) -> None:
    """What a check of ``goals`` (as they were when it started) found: goal id ->
    ``{"status": "met" | "unmet" | "error", "reason": …}``. Dropped for a try
    submitted meanwhile. The result carries the key of the goal it checked, so it
    doesn't count for one that was edited meanwhile. For a goal that was met it says
    whether it still holds. ``at``: when the student asked, if that is what counts
    (Submit); ``count``: whether an unmet goal is one more try; ``fresh``: what an
    earlier look found doesn't count, only this one."""
    now = (at or utcnow()).isoformat()

    def change(t: ExerciseTry, progress: Json) -> None:
        if t.submitted_at is not None:
            return
        for goal in goals:
            res = found.get(goal["id"])
            if res is None:
                continue
            p = domain.current(goal, progress.get(goal["id"]))
            if fresh and p.get("met_by") != "instructor":
                p = {k: v for k, v in p.items() if k not in domain.STALE}
            if p.get("met_at"):
                if res["status"] != "error":
                    p.update(held="yes" if res["status"] == "met" else "no", held_at=now)
                    p.pop("held_reason", None)
                elif p.get("held") != "no":  # not seeing it doesn't bring it back
                    p.update(held="error", held_reason=res.get("reason") or "failed", held_at=now)
                progress[goal["id"]] = p
                continue
            p.update(key=domain.goal_key(goal), checked_at=now)
            p.pop("outcome", None)
            p.pop("reason", None)
            if res["status"] == "met":
                p.update(met_at=now, met_by="check", tries=p.get("tries", 0) + 1)
            elif res["status"] == "unmet":
                p.update(outcome="unmet", tries=p.get("tries", 0) + int(count))
            else:  # it could not run: not a try, and never a failed goal
                p.update(outcome="error", reason=res.get("reason") or "failed")
            progress[goal["id"]] = p

    _edit(db, try_id, change)


def answer(db: Session, ex: Exercise, t: ExerciseTry, goal_id: str, text: str) -> None:
    """A short answer or a choice (one per line) is compared at once; a written one
    waits for a person. Until results show, any can be changed, and an empty one
    takes it back."""
    goal = _goal(theirs(ex, t.user_id, t), goal_id, (*domain.COMPARED, "written"))
    text = text.strip()
    if goal["kind"] == "choice":
        choices = domain.picked(goal, text)
        if choices is None:
            raise Invalid("Pick from this question's choices", code="not_a_choice")
        text = "\n".join(choices)
    hidden = bool(ex.results_at_submit)
    now = utcnow().isoformat()

    def change(row: ExerciseTry, progress: Json) -> None:
        _still_running(row)
        p = domain.current(goal, progress.get(goal_id))
        if hidden and p.get("met_by") != "instructor":
            p = {k: v for k, v in p.items() if k not in (*domain.STALE, "tries")}
        if p.get("met_at") and not hidden:
            raise Conflict("This goal is already met", code="goal_met")
        p.update(key=domain.goal_key(goal), answer=text, answered_at=now)
        if not text:
            for k in ("answer", "answered_at", "outcome"):
                p.pop(k, None)
        elif goal["kind"] in domain.COMPARED and not p.get("met_at"):
            p["tries"] = p.get("tries", 0) + 1
            if domain.right(goal, text):
                p.pop("outcome", None)
                p.update(met_at=now, met_by="answer")
            else:
                p["outcome"] = "unmet"
        progress[goal_id] = p

    _edit(db, t.id, change)


def open_hint(db: Session, ex: Exercise, t: ExerciseTry, goal_id: str) -> None:
    goal = _goal(ex, goal_id)
    if not (goal.get("hint") or "").strip():
        raise NotFound("Hint")

    def change(row: ExerciseTry, progress: Json) -> None:
        _still_running(row)
        progress.setdefault(goal_id, {}).setdefault("hint_at", utcnow().isoformat())

    _edit(db, t.id, change)


def pauses_of(
    t: ExerciseTry, paused_at: datetime | None, now: datetime | None = None
) -> domain.Pauses:
    """What doesn't count on a try's clock: the class's pauses so far, and the one it
    is in (``paused_at``)."""
    pauses = domain.read_pauses(t.pauses)
    if paused_at is not None and t.submitted_at is None:
        pauses.append((paused_at, now or utcnow()))
    return pauses


def add_pause(db: Session, class_id: str, since: datetime, until: datetime) -> None:
    """A class went on: take its pause off every try that was open (the caller commits)."""
    with _LOCK:
        for t in db.scalars(
            select(ExerciseTry)
            .where(
                ExerciseTry.submitted_at.is_(None),
                ExerciseTry.user_id.in_(select(User.id).where(User.class_id == class_id)),
            )
            .execution_options(populate_existing=True)
        ):
            at = max(since, t.started_at)
            t.pauses = [*(t.pauses or []), [at.isoformat(), until.isoformat()]]
        db.flush()


def submit(db: Session, ex: Exercise, t: ExerciseTry, *, at: datetime | None = None) -> bool:
    """Stop the clock (``at``: when the student pressed Submit) and keep the goals as
    they are now. A second click is the same (False: nothing was submitted by this one)."""
    ended = False
    ex = theirs(ex, t.user_id, t)

    def change(row: ExerciseTry, progress: Json) -> None:
        nonlocal ended
        if row.submitted_at is not None:
            return
        ended = True
        row.submitted_at = at or utcnow()
        # As they count now: what is kept of the goals can't compare an answer again.
        for g in ex.goals or []:
            if g["id"] in progress:
                progress[g["id"]] = domain.current(g, progress[g["id"]])
        row.goals = domain.snapshot(ex.goals or [])
        row.own_values = values_in(ex)
        row.time_limit_min = ex.time_limit_min

    return _edit(db, t.id, change) and ended


def numbered_try(db: Session, ex: Exercise, user_id: str, number: int) -> ExerciseTry:
    t = db.scalar(
        select(ExerciseTry).where(
            ExerciseTry.exercise_id == ex.id,
            ExerciseTry.user_id == user_id,
            ExerciseTry.number == number,
        )
    )
    if t is None:
        raise NotFound("Try")
    return t


def review(
    db: Session,
    ex: Exercise,
    user_id: str,
    number: int,
    goal_id: str,
    *,
    met: bool | None,
    comment: str | None,
) -> None:
    """The instructor marks a goal met (or not) and leaves a comment."""
    t = numbered_try(db, ex, user_id, number)
    goal = next((g for g in _goals_of(ex, t) if g["id"] == goal_id), None)
    if goal is None:
        raise NotFound("Goal")
    now = utcnow().isoformat()

    def change(row: ExerciseTry, progress: Json) -> None:
        p = domain.current(goal, progress.get(goal_id))
        p.update(key=goal.get("key") or domain.goal_key(goal), reviewed_at=now)
        if comment is not None:
            p["comment"] = comment.strip()
        if met is True and not p.get("met_at"):
            p.pop("outcome", None)
            p.pop("reason", None)
            p.update(met_at=now, met_by="instructor")
        elif met is True and domain.lost(goal, p):
            p["met_by"] = "instructor"
        elif met is False and p.get("held") == "no" and p.get("met_by") == "instructor":
            p["met_by"] = "check"  # as it was: met earlier, not at Submit
        elif met is False:
            p.pop("met_at", None)
            p.pop("met_by", None)
        progress[goal_id] = p

    _edit(db, t.id, change)


def _goals_of(ex: Exercise, t: ExerciseTry | None) -> list[Json]:
    """The goals a try is about: as submitted, else as they are now for whose it is."""
    if t is None:
        return ex.goals or []
    if t.submitted_at is not None and t.goals is not None:
        return t.goals
    return theirs(ex, t.user_id, t).goals or []


# ── what a student sees ─────────────────────────────────────────────


def student_view(
    ex: Exercise,
    tries: list[ExerciseTry],
    *,
    busy: Json | None = None,
    problem: str | None = None,
    deployed_at: datetime | None = None,
    ended: bool = False,
    paused_at: datetime | None = None,
) -> Json:
    """The exercise as whoever works on it sees it: never a check, an accepted
    answer, a solution or the setup's commands. ``deployed_at``: since when the
    lab on screen is up (None: it is not). ``ended``: what the setup had running in
    it isn't any more. ``paused_at``: since when their class is paused."""
    t = tries[-1] if tries else None
    submitted = t is not None and t.submitted_at is not None
    hidden = bool(ex.results_at_submit) and not submitted
    now_by_id = {g["id"]: g for g in ex.goals or []}
    goals = []
    for g in _goals_of(ex, t):
        now = now_by_id.get(g["id"], {})
        p = domain.current(g, (t.progress or {}).get(g["id"])) if t else {}
        met = domain.met(g, p)
        # A goal that isn't true any more was met all the same: what it taught stays.
        earned = met or submitted or bool(p.get("met_at"))
        unseen = met and p.get("held") == "error"
        code = p.get("held_reason") if unseen else p.get("reason")
        failed = unseen or p.get("outcome") == "error"
        outcome = "error" if failed else p.get("outcome")
        if hidden:  # only that a goal couldn't be looked at, which tells nothing
            met, earned = False, False
            outcome = "error" if failed else None
        hint = (now.get("hint") or "").strip()
        goals.append(
            {
                "id": g["id"],
                "title": g["title"],
                "kind": g["kind"],
                "has_hint": bool(hint),
                "hint": hint if hint and (p.get("hint_at") or submitted) else None,
                "explanation": ((now.get("explanation") or "").strip() or None) if earned else None,
                "hold": bool(g.get("hold")) and not hidden,
                "lost": domain.lost(g, p) and not hidden,
                "met": met,
                "met_at": None if hidden else p.get("met_at"),
                "outcome": outcome,
                "problem": domain.REASONS.get(code or "", domain.REASONS["failed"])
                if failed
                else None,
                "answer": p.get("answer"),
                "choices": g.get("choices") or [],
                "pick_many": g["kind"] == "choice" and domain.picks_many(g),
                "comment": p.get("comment") or None,
                "reviewed": domain.reviewed(p),
                "new": domain.unseen(p),
            }
        )
    limit = t.time_limit_min if submitted else ex.time_limit_min
    current = None
    if t is not None:
        now, past = utcnow(), domain.read_pauses(t.pauses)
        end = t.submitted_at or now
        current = {
            "number": t.number,
            "started_at": t.started_at,
            "submitted_at": t.submitted_at,
            "over_by_s": domain.over_by(t.started_at, end, limit, pauses_of(t, paused_at, now)),
            "paused_s": round(domain.paused_s(t.started_at, end, past)),
            "paused_at": None if submitted else paused_at,
        }
    # The setup runs again on a lab deployed since it last ran, or where what it had
    # running has ended.
    stale = bool(
        t is not None
        and not submitted
        and domain.has_setup(ex.setup)
        and deployed_at is not None
        and (ended or t.setup_at is None or t.setup_at < deployed_at)
    )
    return {
        "id": ex.id,
        "version": ex.version,
        "title": ex.title,
        "instructions": ex.instructions or "",
        "time_limit_min": limit,
        "tutor_allowed": bool(ex.tutor_allowed),
        "results_at_submit": bool(ex.results_at_submit),
        "needs_lab": domain.needs_lab(ex.goals or [], ex.setup),
        "has_setup": domain.has_setup(ex.setup),
        "needs_setup_again": stale,
        "goals": goals,
        "current_try": current,
        "earlier": [_earlier(ex, old) for old in reversed(tries[:-1])],
        "busy": busy,
        "problem": problem,
        "now": utcnow(),
    }


def _earlier(ex: Exercise, t: ExerciseTry) -> Json:
    """A try they handed in before the one on screen: what they wrote and what was
    said about it. Without the hints and explanations, which starting over closed."""
    goals = []
    for g in _goals_of(ex, t):
        p = domain.current(g, (t.progress or {}).get(g["id"]))
        goals.append(
            {
                **{k: g[k] for k in ("id", "title", "kind")},
                "met": domain.met(g, p),
                "answer": p.get("answer"),
                "comment": p.get("comment") or None,
                "new": domain.unseen(p),
            }
        )
    return {
        "number": t.number,
        "started_at": t.started_at,
        "submitted_at": t.submitted_at,
        "met": sum(g["met"] for g in goals),
        "total": len(goals),
        "goals": goals,
    }


# ── what the instructor said ────────────────────────────────────────


def _feedback(ex: Exercise, t: ExerciseTry) -> Json | None:
    """What the student hasn't read yet of their instructor's look at a try."""
    goals = _goals_of(ex, t)
    now = {g["id"]: domain.current(g, (t.progress or {}).get(g["id"])) for g in goals}
    fresh = [p for p in now.values() if domain.unseen(p)]
    at = max((domain.parse(p["reviewed_at"]) for p in fresh), default=None)
    if at is None or utcnow() - at < FEEDBACK_AFTER:
        return None
    told = t.submitted_at is not None or not ex.results_at_submit
    return {
        "exercise_id": ex.id,
        "title": ex.title,
        "topology_id": ex.topology_id,
        "number": t.number,
        "at": at,
        "met": sum(domain.met(g, now[g["id"]]) for g in goals) if told else None,
        "total": len(goals),
        "comments": sum(bool(p.get("comment")) for p in fresh),
    }


def feedback_for(db: Session, user_id: str, teacher_id: str) -> list[Json]:
    """The tries their instructor looked at since this student last read what was said,
    the newest first. Only of lessons they can open."""
    rows = db.execute(
        select(Exercise, ExerciseTry)
        .join(Exercise, Exercise.id == ExerciseTry.exercise_id)
        .join(Topology, Topology.id == Exercise.topology_id)
        .where(
            ExerciseTry.user_id == user_id,
            Topology.owner_id == teacher_id,
            Topology.published.is_(True),
        )
    )
    found = [f for f in (_feedback(ex, t) for ex, t in rows) if f is not None]
    return sorted(found, key=lambda f: f["at"], reverse=True)


def read_feedback(
    db: Session, user_id: str, exercise_id: str, number: int, *, until: datetime
) -> None:
    """They read what their instructor said about a try, up to a moment: what was said
    since is still new."""
    ex = db.get(Exercise, exercise_id)
    if ex is None:
        raise NotFound("Exercise")

    def change(_: ExerciseTry, progress: Json) -> None:
        for p in progress.values():
            at = domain.parse(p.get("reviewed_at"))
            if at is not None and at <= until:
                p["seen_at"] = p["reviewed_at"]

    _edit(db, numbered_try(db, ex, user_id, number).id, change)


def work_by_topology(db: Session, topology_ids: set[str], user_id: str) -> dict[str, Json]:
    """For a student, per lesson: how many of its exercises they handed in or are at for
    the first time, the goals met in that first try (the one their instructor goes by),
    and how many tries have something new from their instructor. Lessons they have started
    none of are left out."""
    found = db.scalars(select(Exercise).where(Exercise.topology_id.in_(topology_ids))).all()
    tries = tries_of(db, [ex.id for ex in found], user_id)
    out: dict[str, Json] = {}
    for ex in found:
        mine = tries.get(ex.id)
        if not mine:
            continue
        row = out.setdefault(
            ex.topology_id,
            {"handed_in": 0, "in_progress": 0, "met": 0, "total": 0, "feedback": 0},
        )
        row["feedback"] += sum(_feedback(ex, t) is not None for t in mine)
        done = next((t for t in mine if t.submitted_at is not None), None)
        row["in_progress"] += done is None
        if done is not None:
            seen = _earlier(ex, done)
            row["handed_in"] += 1
            row["met"] += seen["met"]
            row["total"] += seen["total"]
    return out


def to_read(ex: Exercise, t: ExerciseTry) -> int:
    """How many answers of a submitted try wait for the instructor."""
    if t.submitted_at is None or all(g["kind"] != "written" for g in ex.goals or []):
        return 0
    return sum(
        domain.to_read(g, (t.progress or {}).get(g["id"]), handed_in=True) for g in _goals_of(ex, t)
    )


def count_by_topology(db: Session, topology_ids: set[str]) -> dict[str, int]:
    """How many exercises each topology has (none: left out)."""
    if not topology_ids:
        return {}
    rows = db.execute(
        select(Exercise.topology_id, func.count())
        .where(Exercise.topology_id.in_(topology_ids))
        .group_by(Exercise.topology_id)
    )
    return dict(rows.all())


def results_by_topology(db: Session, topology_ids: set[str]) -> dict[str, Json]:
    """For the instructor, per lesson and for each of its exercises: how many students
    handed it in, and how many written answers nobody has read. Lessons whose exercises
    nobody has started are left out."""
    found = db.scalars(
        select(Exercise)
        .where(Exercise.topology_id.in_(topology_ids))
        .order_by(Exercise.created_at, Exercise.id)
    ).all()
    of_students = (
        ExerciseTry.exercise_id.in_([ex.id for ex in found]),
        ExerciseTry.user_id.in_(select(User.id).where(User.role == "student")),
    )
    started: set[str] = set()
    handed_in: dict[str, set[str]] = defaultdict(set)
    for ex_id, user_id, at in db.execute(
        select(ExerciseTry.exercise_id, ExerciseTry.user_id, ExerciseTry.submitted_at).where(
            *of_students
        )
    ):
        started.add(ex_id)
        if at is not None:
            handed_in[ex_id].add(user_id)
    # Only these have anything to read; what a try holds is large enough to skip the rest.
    by_id = {ex.id: ex for ex in found if any(g["kind"] == "written" for g in ex.goals or [])}
    unread: dict[str, int] = defaultdict(int)
    for t in db.scalars(
        select(ExerciseTry).where(
            *of_students,
            ExerciseTry.exercise_id.in_(list(by_id)),
            ExerciseTry.submitted_at.is_not(None),
        )
    ):
        unread[t.exercise_id] += to_read(by_id[t.exercise_id], t)
    lessons: dict[str, list[Exercise]] = defaultdict(list)
    for ex in found:
        lessons[ex.topology_id].append(ex)
    return {
        tid: {
            "submitted": len(set().union(*(handed_in[ex.id] for ex in exs))),
            "to_read": sum(unread[ex.id] for ex in exs),
            "exercises": [
                {
                    "id": ex.id,
                    "title": ex.title,
                    "submitted": len(handed_in[ex.id]),
                    "to_read": unread[ex.id],
                }
                for ex in exs
            ],
        }
        for tid, exs in lessons.items()
        if any(ex.id in started for ex in exs)
    }


def submissions_of(db: Session, try_ids: set[str]) -> dict[str, Json]:
    """Whose submitted lab each of these tries is, and for which exercise."""
    if not try_ids:
        return {}
    rows = db.execute(
        select(ExerciseTry, Exercise, User.username)
        .join(Exercise, Exercise.id == ExerciseTry.exercise_id)
        .join(User, User.id == ExerciseTry.user_id)
        .where(ExerciseTry.id.in_(try_ids))
    )
    return {
        t.id: {
            "topology_id": ex.topology_id,
            "exercise_id": ex.id,
            "title": ex.title,
            "user_id": t.user_id,
            "username": name,
            "number": t.number,
        }
        for t, ex, name in rows
    }


def student_views(
    db: Session, runner: JobRunner, topo: Topology, exercise_ids: list[str] | None = None
) -> list[Json]:
    found = [e for e in for_topology(db, topo) if exercise_ids is None or e.id in exercise_ids]
    who = tryer(topo)
    tries = tries_of(db, [e.id for e in found], who)
    up = jobs.last_deploy_finished(db, topo.id) if topo.status == "deployed" else None
    runs = runner.exercises
    paused = class_paused_at(db, who)
    return [
        student_view(
            e,
            tries.get(e.id, []),
            busy=runs.busy(e.id, who) if runs else None,
            problem=runs.problem(e.id, who) if runs else None,
            deployed_at=up,
            ended=bool(runs and up and runs.ended(db, topo.id, e)),
            paused_at=paused,
        )
        for e in found
    ]


def _told(v: Json) -> bool:
    """Whether this student is told which goals are met."""
    return not v["results_at_submit"] or bool((v["current_try"] or {}).get("submitted_at"))


def agent_view(views: list[Json]) -> list[Json]:
    """What the agent and the tutor get: what is on the student's screen, and that a
    goal has a hint they haven't opened (never what it says). ``met`` is None while
    the student isn't told."""
    return [
        {
            "id": v["id"],
            "title": v["title"],
            "instructions": v["instructions"],
            "state": _state(v),
            "goals": [
                {
                    **{k: g[k] for k in ("title", "kind", "hint", "explanation", "answer")},
                    **{k: g[k] for k in ("comment", "problem", "lost", "choices", "pick_many")},
                    "met": g["met"] if _told(v) else None,
                    "unopened_hint": g["has_hint"] and g["hint"] is None,
                    "waits": bool(
                        g["kind"] == "written"
                        and g["answer"]
                        and not g["met"]
                        and not g["reviewed"]
                    ),
                }
                for g in v["goals"]
            ],
        }
        for v in views
    ]


def _state(v: Json) -> str:
    t = v["current_try"]
    if t is None:
        return "not started"
    if t["submitted_at"]:
        return "submitted"
    now = t["paused_at"] or v["now"]
    minutes = int(((now - t["started_at"]).total_seconds() - t["paused_s"]) // 60)
    limit = f" of {v['time_limit_min']}" if v["time_limit_min"] else ""
    return f"in progress, {minutes}{limit} min on the clock"


def note_lines(views: list[Json]) -> list[str]:
    """A line for each exercise, sent with a student's message to the tutor: without
    it, it asked whether there was an exercise while one was open beside it."""
    lines = []
    for v in views:
        met = sum(g["met"] for g in v["goals"])
        count = f", {met} of {len(v['goals'])} goals met" if v["current_try"] and _told(v) else ""
        lines.append(f"exercise here: {v['title']} [{v['id']}] ({_state(v)}{count})")
    return lines


# ── the tutor while a student is working ────────────────────────────


def tutor_pause(db: Session, identity: Identity, topology_id: str | None) -> Exercise | None:
    """The exercise a student is working on (started, not submitted) that doesn't
    allow the AI tutor: on this topology, or with None on any."""
    if not identity.is_student or not identity.user_id:
        return None
    rows = db.execute(
        select(Exercise, Topology.id)
        .join(ExerciseTry, ExerciseTry.exercise_id == Exercise.id)
        .join(Topology, Topology.source_id == Exercise.topology_id)
        .where(
            ExerciseTry.user_id == identity.user_id,
            ExerciseTry.submitted_at.is_(None),
            Exercise.tutor_allowed.is_(False),
            Topology.owner_id == identity.user_id,
            Topology.retired_at.is_(None),
        )
    ).all()
    return next((ex for ex, tid in rows if topology_id is None or tid == topology_id), None)


def refuse_tutor(db: Session, identity: Identity, topology_id: str | None) -> None:
    ex = tutor_pause(db, identity, topology_id)
    if ex is not None:
        raise Forbidden(
            f"The tutor is off while you work on “{ex.title}”. It's back once you submit it",
            code="tutor_paused",
            exercise_id=ex.id,
        )


# ── what the instructor sees ────────────────────────────────────────


def try_out(ex: Exercise, t: ExerciseTry, paused_at: datetime | None = None) -> Json:
    """One try as the instructor reads it (``paused_at``: the class stands still)."""
    goals = _goals_of(ex, t)
    now = utcnow()
    pauses = pauses_of(t, paused_at, now)
    rows, done = [], []
    for g in goals:
        p = domain.current(g, (t.progress or {}).get(g["id"]))
        # A person's mark says nothing about when the student got there: a
        # written answer counts from when it was handed in, others not at all.
        by_person = p.get("met_by") == "instructor"
        at = p.get("answered_at") if g["kind"] == "written" else p.get("met_at")
        if by_person and g["kind"] != "written":
            at = None
        done.append((g["id"], domain.parse(at)))
        rows.append(
            {
                "id": g["id"],
                "title": g["title"],
                "kind": g["kind"],
                "met": domain.met(g, p),
                "held": p.get("held") if g.get("hold") else None,
                "met_at": p.get("met_at"),
                "met_by": p.get("met_by"),
                "outcome": p.get("outcome"),
                "problem": p.get("reason") if p.get("outcome") == "error" else None,
                "tries": p.get("tries", 0),
                "hint_at": p.get("hint_at"),
                "answer": p.get("answer"),
                "answered_at": p.get("answered_at"),
                "comment": p.get("comment") or None,
                "to_read": domain.to_read(g, p, handed_in=t.submitted_at is not None),
            }
        )
    took = domain.goal_times(t.started_at, done, pauses)
    for row in rows:
        row["took_s"] = took.get(row["id"])
    limit = t.time_limit_min if t.submitted_at is not None else ex.time_limit_min
    last = max((at for _, at in done if at is not None), default=None)
    end = t.submitted_at or last
    return {
        "number": t.number,
        "started_at": t.started_at,
        "submitted_at": t.submitted_at,
        "over_by_s": domain.over_by(t.started_at, t.submitted_at or now, limit, pauses),
        "time_s": round(domain.worked_s(t.started_at, end, pauses)) if end else None,
        "met": sum(r["met"] for r in rows),
        "total": len(rows),
        "values": (t.own_values or {}) if t.submitted_at else values_in(theirs(ex, t.user_id, t)),
        "goals": rows,
    }


def class_progress(db: Session, runner: JobRunner, topo: Topology, ex: Exercise) -> Json:
    """Every student of the class the topology is taught to, with their tries, the
    first one first."""

    paused = db.scalar(select(Class.paused_at).where(Class.instructor_id == topo.owner_id))

    def shown(t: ExerciseTry) -> Json:
        lab = runner.submissions.view(t.id) if t.submitted_at is not None else None
        return {**try_out(ex, t, paused), "lab": lab}

    students = (
        db.execute(
            select(User.id, User.username)
            .where(User.id.in_(student_ids_of(topo.owner_id)))
            .order_by(User.username)
        ).all()
        if topo.owner_id
        else []
    )
    ids = {uid for uid, _ in students}
    tries: dict[str, list[ExerciseTry]] = defaultdict(list)
    for t in db.scalars(
        select(ExerciseTry).where(ExerciseTry.exercise_id == ex.id).order_by(ExerciseTry.number)
    ):
        if t.user_id in ids:
            tries[t.user_id].append(t)
    return {
        "id": ex.id,
        "title": ex.title,
        "time_limit_min": ex.time_limit_min,
        "goals": [{"id": g["id"], "title": g["title"], "kind": g["kind"]} for g in ex.goals or []],
        "students": [
            {
                "id": uid,
                "username": name,
                "tries": [shown(t) for t in tries.get(uid, [])],
            }
            for uid, name in students
        ],
    }


def student_of(db: Session, topo: Topology, user_id: str) -> str:
    """A student of the class the topology is taught to (404 for anyone else)."""
    if topo.owner_id is None or teacher_of(db, user_id) != topo.owner_id:
        raise NotFound("Student")
    return user_id


def clear_tries(db: Session, ex: Exercise, user_id: str) -> None:
    with _LOCK:
        db.execute(
            sql_delete(ExerciseTry).where(
                ExerciseTry.exercise_id == ex.id, ExerciseTry.user_id == user_id
            )
        )
        db.commit()


# ── accounts coming and going ───────────────────────────────────────


def forget_user(db: Session, user_id: str) -> None:
    """The account is being removed (the caller commits)."""
    db.execute(sql_delete(ExerciseTry).where(ExerciseTry.user_id == user_id))


def adopt_tries(db: Session, user_id: str) -> None:
    """Accounts were switched on: self-practice becomes the admin's, like the
    topologies it was done on (the caller commits)."""
    theirs = select(ExerciseTry.exercise_id).where(ExerciseTry.user_id == user_id)
    db.execute(
        sql_update(ExerciseTry)
        .where(ExerciseTry.user_id == NOBODY, ExerciseTry.exercise_id.not_in(theirs))
        .values(user_id=user_id)
        .execution_options(synchronize_session=False)
    )
