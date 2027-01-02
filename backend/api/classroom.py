"""The caller's class (staff): sign-up, the join code, and the students.

An instructor manages their own class and students; an admin also sees and
manages every student (each listed with their instructor), and any class
(``?instructor=``).

``/class/live`` is the class at work (``services.class_live``): what the instructor
watches, a word to everybody, a pause. ``/class/now`` is what a student hears of it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from api.deps import get_db, get_engine, get_runner, get_settings
from api.errors import Conflict
from api.schemas import (
    ClassMessageIn,
    ClassNowOut,
    ClassPauseIn,
    ClassPauseOut,
    ClassSettingsIn,
    ClassSettingsOut,
    FeedbackReadIn,
    HelpIn,
    LiveClassOut,
    StopLabsIn,
    StopLabsOut,
    StudentOut,
    StudentsOut,
    TemporaryPasswordOut,
    TutorialStepIn,
)
from auth import current_identity, require_staff
from config import Settings
from db.models import Class
from engine.base import DeploymentEngine
from services import accounts, class_live, exercises, topologies
from services.accounts import Identity
from services.jobs import JobRunner

router = APIRouter(prefix="/api/v1/class", tags=["class"])

OF_INSTRUCTOR = Query(None, description="An admin: the class of this staff member, not their own.")


@router.get("", response_model=ClassSettingsOut)
def get_class(
    instructor: str | None = OF_INSTRUCTOR,
    db: Session = Depends(get_db),
    identity: Identity = Depends(require_staff),
):
    # With accounts off there is none: closed, without a code.
    cls = class_live.class_for(db, identity, instructor) if identity.user_id else None
    return accounts.class_settings(cls)


@router.put("", response_model=ClassSettingsOut)
def update_class(
    body: ClassSettingsIn,
    instructor: str | None = OF_INSTRUCTOR,
    db: Session = Depends(get_db),
    identity: Identity = Depends(require_staff),
):
    """Open or close sign-up to your class (opening it the first time makes a
    join code), rotate its join code (students already signed up are
    unaffected), or switch the agent's tutor on or off for your students."""
    return accounts.update_class_settings(
        db,
        class_live.class_for(db, identity, instructor),
        signup_open=body.signup_open,
        rotate_join_code=body.rotate_join_code,
        tutor_enabled=body.tutor_enabled,
    )


@router.get("/students", response_model=StudentsOut)
def list_students(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    identity: Identity = Depends(require_staff),
):
    """Your students (an admin: every student, with their instructor)."""
    students = [StudentOut(**s) for s in accounts.list_students(db, identity)]
    return StudentsOut(students=students, max_labs=settings.student_max_labs)


@router.post("/students/{user_id}/reset-password", response_model=TemporaryPasswordOut)
def reset_password(
    user_id: str, db: Session = Depends(get_db), identity: Identity = Depends(require_staff)
):
    """A temporary password (shown once) for a student who forgot theirs: their
    current sign-ins end, and they choose a new one when they next sign in."""
    return TemporaryPasswordOut(password=accounts.reset_password(db, identity, user_id))


@router.delete("/students/{user_id}", status_code=204)
async def remove_student(
    user_id: str,
    db: Session = Depends(get_db),
    engine: DeploymentEngine = Depends(get_engine),
    runner: JobRunner = Depends(get_runner),
    identity: Identity = Depends(require_staff),
):
    """Remove a student with their topologies, saved and submitted labs. 409
    ``student_has_labs`` while any of their labs is up (destroy them first)."""
    user, topos = accounts.student_for_removal(db, identity, user_id)
    refs: list[str] = []
    for topo in topos:
        refs.extend(runner.checkpoints.images(topo))
        topologies.delete(db, topo)
        runner.checkpoints.forget(topo.id)
    accounts.delete_user(db, user)
    runner.submissions.schedule_prune()
    await engine.remove_images(refs)
    return Response(status_code=204)


# ── the class at work ───────────────────────────────────────────────


def live_class(
    instructor: str | None = OF_INSTRUCTOR,
    db: Session = Depends(get_db),
    identity: Identity = Depends(require_staff),
) -> Class:
    return class_live.class_for(db, identity, instructor)


@router.get("/live", response_model=LiveClassOut)
def get_live(db: Session = Depends(get_db), cls: Class = Depends(live_class)):
    """Your class right now: who is here, the lab each has up, the exercise they are
    at, goal by goal, and why somebody may need you (``attention``). For polling."""
    return class_live.view(db, cls)


@router.put("/live/pause", response_model=ClassPauseOut)
async def pause_class(
    body: ClassPauseIn,
    runner: JobRunner = Depends(get_runner),
    cls: Class = Depends(live_class),
):
    """Pause the class or let it go on. While it is paused its students' labs are
    frozen, the clocks of their exercises stand still, and what they do in a lab or
    an exercise is 409 ``class_paused``. It ends by itself after
    ``AE3GIS_CLASS_PAUSE_MAX_MINUTES``."""
    return await (runner.classes.pause if body.paused else runner.classes.resume)(cls.id)


@router.post("/live/stop-labs", response_model=StopLabsOut, status_code=202)
async def stop_labs(
    body: StopLabsIn,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    identity: Identity = Depends(current_identity),
    cls: Class = Depends(live_class),
):
    """Stop every lab of your students, a few at a time, in the background. They are
    told (``/class/now``). 409 ``already_stopping``."""
    by = identity.user_id
    return StopLabsOut(stopping=runner.classes.stop_labs(db, cls.id, save=body.save, by=by))


@router.post("/live/messages", response_model=LiveClassOut, status_code=201)
def send_message(
    body: ClassMessageIn, db: Session = Depends(get_db), cls: Class = Depends(live_class)
):
    """Tell the class something, or one student (which answers their call for help).
    It shows on their screen within seconds, and for 12 hours to who comes later."""
    class_live.say(db, cls, body.text, body.student_id)
    return class_live.view(db, cls)


@router.delete("/live/messages/{message_id}", status_code=204)
def take_back_message(
    message_id: int, db: Session = Depends(get_db), cls: Class = Depends(live_class)
):
    class_live.take_back(db, cls, message_id)
    return Response(status_code=204)


@router.delete("/live/help/{user_id}", status_code=204)
def helped(user_id: str, db: Session = Depends(get_db), cls: Class = Depends(live_class)):
    """You have been to this student: their call for help is answered."""
    class_live.helped(db, cls, user_id)
    return Response(status_code=204)


@router.get("/now", response_model=ClassNowOut)
def get_now(
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(current_identity),
):
    """For a student: what their instructor said, to them and about what they handed
    in, whether the class is paused, their labs somebody else stopped, and who has a
    terminal open in their lab. Staff hear of stopped labs and raised hands."""
    return class_live.now_for(db, identity, request.app.state.terminals)


@router.put("/now/help", response_model=ClassNowOut)
def ask_for_help(
    request: Request,
    body: HelpIn,
    db: Session = Depends(get_db),
    identity: Identity = Depends(current_identity),
):
    """Ask your instructor for help, or say that you don't need it any more."""
    class_live.ask_for_help(db, identity, body.asking)
    return class_live.now_for(db, identity, request.app.state.terminals)


@router.put("/now/feedback", response_model=ClassNowOut)
def read_feedback(
    request: Request,
    body: FeedbackReadIn,
    db: Session = Depends(get_db),
    identity: Identity = Depends(current_identity),
):
    """A student read what their instructor said about one of their tries."""
    if not identity.is_student or not identity.user_id:
        raise Conflict("Only a student gets feedback on their work", code="not_a_student")
    exercises.read_feedback(db, identity.user_id, body.exercise_id, body.number, until=body.until)
    return class_live.now_for(db, identity, request.app.state.terminals)


@router.put("/now/tutorial", status_code=204)
def follow_tutorial(
    body: TutorialStepIn,
    db: Session = Depends(get_db),
    identity: Identity = Depends(current_identity),
):
    """A student ran a step of a tutorial: how far they are, for their instructor."""
    class_live.follow_tutorial(db, identity, body.title, body.run, body.total)
    return Response(status_code=204)
