"""Exercises on a topology: writing them, working on them, and the class's progress.

Two halves that never meet: what a student may call answers with ``ExerciseView``
(built by ``services.exercises.student_view``, which leaves out checks, answers,
solutions, unopened hints and unearned explanations); everything that shows those
is behind ``authored``: staff, on a topology of their own.

A setup or a check runs in the background: the view says ``busy`` until it is done.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from api.access import can_own, owned_topology
from api.deps import get_db, get_runner, get_settings
from api.errors import NotFound
from api.schemas import (
    AiTryOut,
    CheckResultOut,
    ExerciseAnswerIn,
    ExerciseDetail,
    ExerciseIn,
    ExerciseProgressOut,
    ExerciseSubmitIn,
    ExerciseTestOut,
    ExerciseUpdate,
    ExerciseView,
    GoalReviewIn,
    TopologyRecord,
    TryGoalIn,
)
from api.topologies import record_out
from auth import current_identity, require_staff
from config import Settings
from db.models import Exercise, Topology
from services import exercises, topologies
from services.accounts import Identity
from services.jobs import JobRunner

router = APIRouter(prefix="/api/v1", tags=["exercises"])

HERE = "/topologies/{topology_id}/exercises"


# ── working on them ─────────────────────────────────────────────────


@router.get(HERE, response_model=list[ExerciseView])
def list_exercises(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
):
    """The topology's exercises (a lesson copy's: the lesson's), with its owner's
    current try at each."""
    return exercises.student_views(db, runner, topo)


def working_on(
    exercise_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(current_identity),
    topo: Topology = Depends(owned_topology),
) -> Exercise:
    """The exercise, for the one person who works on it here: the topology's owner."""
    exercises.check_tryer(identity, topo)
    return exercises.get_for(db, topo, exercise_id)


def _view(db: Session, runner: JobRunner, topo: Topology, ex: Exercise) -> dict:
    db.expire_all()
    found = exercises.student_views(db, runner, topo, [ex.id])
    if not found:
        raise NotFound("Exercise")
    return found[0]


@router.get(HERE + "/{exercise_id}", response_model=ExerciseView)
def get_exercise(
    exercise_id: str,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
):
    return _view(db, runner, topo, exercises.get_for(db, topo, exercise_id))


@router.post(HERE + "/{exercise_id}/start", response_model=ExerciseView)
async def start_exercise(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
    ex: Exercise = Depends(working_on),
):
    """Start the clock, or, after submitting, a new try (the ones before are kept). An
    exercise with a lab setup runs that first (``busy``), and runs it again when the
    lab was deployed since; when only what it had running there ended, that starts
    again (``needs_setup_again`` says when either is due). 409 ``bad_state`` when it
    needs a lab that isn't up, ``traffic_active`` when the setup has traffic and
    someone's own run is on, ``job_active`` while another exercise prepares the lab."""
    runner.exercises.start(db, topo, ex)
    return _view(db, runner, topo, ex)


@router.post(HERE + "/{exercise_id}/check", response_model=ExerciseView)
async def check_exercise(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
    ex: Exercise = Depends(working_on),
):
    """Check every lab goal that isn't met yet, and those met that have to hold until
    Submit (``busy`` until done; another click joins it). Any other goal once met stays met. One that could not be checked says so
    (``outcome`` ``error``) and doesn't count as a try. 409 ``results_at_submit``
    when the exercise shows its results only then."""
    runner.exercises.check(db, topo, ex)
    return _view(db, runner, topo, ex)


@router.post(HERE + "/{exercise_id}/goals/{goal_id}/answer", response_model=ExerciseView)
def answer_goal(
    goal_id: str,
    body: ExerciseAnswerIn,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
    ex: Exercise = Depends(working_on),
):
    """Answer a question: a short answer or the choices picked (one per line; 422
    ``not_a_choice`` for any other) are compared at once, a written one is kept for
    the instructor (and can be changed until they mark it met). With
    ``results_at_submit`` every answer can be changed, and nothing says whether it is
    right, until then. An empty one takes the answer back."""
    t = exercises.running_try(db, ex, exercises.tryer(topo))
    exercises.answer(db, ex, t, goal_id, body.answer)
    return _view(db, runner, topo, ex)


@router.post(HERE + "/{exercise_id}/goals/{goal_id}/hint", response_model=ExerciseView)
def open_hint(
    goal_id: str,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
    ex: Exercise = Depends(working_on),
):
    """Open a goal's hint; the instructor sees that it was."""
    t = exercises.running_try(db, ex, exercises.tryer(topo))
    exercises.open_hint(db, ex, t, goal_id)
    return _view(db, runner, topo, ex)


@router.post(HERE + "/{exercise_id}/submit", response_model=ExerciseView)
async def submit_exercise(
    body: ExerciseSubmitIn | None = None,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
    ex: Exercise = Depends(working_on),
):
    """Stop the clock. The view then has every goal's hint and explanation.

    The lab is looked at once more first (``busy`` until done): goals not met yet,
    and met ones with ``hold``. If one isn't met, no longer holds (``lost``) or
    couldn't be looked at again, nothing is submitted and the clock goes on, until
    it is sent with ``anyway``. A try with nothing to look at ends at once. With
    ``results_at_submit`` every lab goal is looked at, and only one that couldn't be
    keeps the try going."""
    runner.exercises.submit(db, topo, ex, anyway=bool(body and body.anyway))
    return _view(db, runner, topo, ex)


# ── writing them (staff, on their own topology) ─────────────────────


def authored(
    db: Session = Depends(get_db),
    _: Identity = Depends(require_staff),
    topo: Topology = Depends(owned_topology),
) -> Topology:
    return exercises.check_authored(db, topo)


@router.post(HERE, response_model=ExerciseDetail, status_code=201)
def create_exercise(
    body: ExerciseIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    topo: Topology = Depends(authored),
):
    """A new exercise. On a published lesson its students see it at once. 409
    ``not_authorable`` on a student's topology."""
    ex = exercises.create(db, topo, body.model_dump(), limit=settings.exercise_max_per_topology)
    return exercises.author_view(ex)


@router.post("/topologies/{topology_id}/exercise-check", response_model=CheckResultOut)
async def try_goal(
    body: TryGoalIn,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(authored),
):
    """Run one goal's check now, saved or not, on your own running lab."""
    if body.goal.check is None:
        raise NotFound("Check")
    sent = body.model_dump()
    return await runner.exercises.try_goal(db, topo, sent["goal"], sent["per_student"])


@router.post(
    "/topologies/{topology_id}/exercise-test", response_model=ExerciseTestOut, status_code=202
)
async def test_exercise(
    body: ExerciseIn,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(authored),
):
    """Prove that every goal can be met, on your own running lab (which it
    changes): the setup, then goal by goal the solution and its check. Read it back
    with GET until ``running`` is false."""
    return runner.exercises.test(db, topo, body.model_dump())


@router.get("/topologies/{topology_id}/exercise-test", response_model=ExerciseTestOut | None)
def get_test(runner: JobRunner = Depends(get_runner), topo: Topology = Depends(authored)):
    """The topology's last test (null: none since the server started)."""
    return runner.exercises.test_state(topo.id)


def _own_exercise(
    exercise_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(require_staff),
) -> Exercise:
    """A staff member's exercise: whoever may edit its topology."""
    ex = db.get(Exercise, exercise_id)
    topo = db.get(Topology, ex.topology_id) if ex else None
    if topo is None or not can_own(db, identity, topo):
        raise NotFound("Exercise")
    return ex


@router.get("/exercises/{exercise_id}", response_model=ExerciseDetail)
def get_detail(ex: Exercise = Depends(_own_exercise)):
    """The whole exercise, answers and all."""
    return exercises.author_view(ex)


@router.put("/exercises/{exercise_id}", response_model=ExerciseDetail)
def update_exercise(
    body: ExerciseUpdate,
    db: Session = Depends(get_db),
    ex: Exercise = Depends(_own_exercise),
):
    """Save it; students see it at once. What they met stays met, except goals
    whose check or accepted answers changed. 409 ``version_conflict``."""
    data = body.model_dump(exclude={"version"})
    return exercises.author_view(exercises.update(db, ex, data, expected=body.version))


@router.delete("/exercises/{exercise_id}", status_code=204)
async def delete_exercise(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    ex: Exercise = Depends(_own_exercise),
):
    """Delete it with every student's tries and the labs they submitted."""
    runner.ai_student.stop(ex)
    exercises.delete(db, ex)
    runner.submissions.schedule_prune()
    return Response(status_code=204)


# ── an AI student tries it ──────────────────────────────────────────


@router.post("/exercises/{exercise_id}/ai-try", response_model=AiTryOut, status_code=202)
async def start_ai_try(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    identity: Identity = Depends(require_staff),
    ex: Exercise = Depends(_own_exercise),
):
    """Let an AI with a student's view of the saved exercise try it, in a lab of its own
    that is deployed for this and removed afterwards. Read it back with GET until
    ``running`` is false. While one is at it, this returns that one. 409 ``agent_off``
    without a model, ``ai_student_busy`` when enough are at work on this host."""
    return runner.ai_student.start(db, identity, db.get(Topology, ex.topology_id), ex)


@router.get("/exercises/{exercise_id}/ai-try", response_model=AiTryOut | None)
def get_ai_try(runner: JobRunner = Depends(get_runner), ex: Exercise = Depends(_own_exercise)):
    """The AI student at work on it, else the last one's report (null: none yet)."""
    return runner.ai_student.state(ex)


@router.post("/exercises/{exercise_id}/ai-try/stop", response_model=AiTryOut | None)
async def stop_ai_try(
    runner: JobRunner = Depends(get_runner), ex: Exercise = Depends(_own_exercise)
):
    """Stop it where it is; what it did so far stays readable, and its lab goes."""
    return runner.ai_student.stop(ex)


# ── how the class is doing ──────────────────────────────────────────


@router.get("/exercises/{exercise_id}/progress", response_model=ExerciseProgressOut)
def get_progress(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    ex: Exercise = Depends(_own_exercise),
):
    """Every student of the class: goals met, when, tries, hints opened, answers, and
    whether the lab they submitted was kept."""
    return exercises.class_progress(db, runner, db.get(Topology, ex.topology_id), ex)


@router.put("/exercises/{exercise_id}/progress/{user_id}/goals/{goal_id}", status_code=204)
def review_goal(
    user_id: str,
    goal_id: str,
    body: GoalReviewIn,
    db: Session = Depends(get_db),
    ex: Exercise = Depends(_own_exercise),
):
    """Mark a student's goal met (or not) and leave them a comment."""
    student = exercises.student_of(db, db.get(Topology, ex.topology_id), user_id)
    exercises.review(db, ex, student, body.number, goal_id, met=body.met, comment=body.comment)
    return Response(status_code=204)


@router.post(
    "/exercises/{exercise_id}/progress/{user_id}/tries/{number}/lab", response_model=TopologyRecord
)
async def open_submitted_lab(
    user_id: str,
    number: int,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    identity: Identity = Depends(current_identity),
    ex: Exercise = Depends(_own_exercise),
):
    """The lab as a student submitted it, as a topology of the caller's own (the same
    one each time, until they delete it): deploying it resumes the devices as they
    were, and nothing done there reaches the student. 409 ``lab_not_saved``, or
    ``lab_images_gone`` when its images were removed from the host."""
    student = exercises.student_of(db, db.get(Topology, ex.topology_id), user_id)
    t = exercises.numbered_try(db, ex, student, number)
    topo = await runner.submissions.open(db, identity, ex, t)
    return record_out(db, topo, topologies.diagnostics_for(topo.data))


@router.delete("/exercises/{exercise_id}/progress/{user_id}", status_code=204)
async def clear_progress(
    user_id: str,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    ex: Exercise = Depends(_own_exercise),
):
    """Forget a student's tries, and the labs they submitted, so they start from nothing."""
    exercises.clear_tries(
        db, ex, exercises.student_of(db, db.get(Topology, ex.topology_id), user_id)
    )
    runner.submissions.schedule_prune()
    return Response(status_code=204)
