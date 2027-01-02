"""Exercises: writing them, a student's tries, checks in the lab, what the class
did, and above all what a student can never read (fake engine)."""

from __future__ import annotations

import asyncio
import copy
import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.schemas import ExerciseIn
from db.models import Exercise, ExerciseTry
from domain import exercises as domain
from domain import pulse
from engine.fake import FakeEngine
from main import create_app
from services import exercise_runs, exercises
from services import pulse as pulse_service
from tests.agent_helpers import call_tool, identity_of
from tests.conftest import ADMIN_PASSWORD, TWO_SUBNETS, Classroom, make_settings

# Every secret an exercise holds, each findable by "SECRET".
EXERCISE = {
    "title": "Close telnet",
    "instructions": "Something is **open** that shouldn't be.",
    "goals": [
        {
            "id": "g1",
            "title": "Host A answers host B",
            "kind": "check",
            "check": {"type": "reach", "node": "hB", "to": "hA"},
            "hint": "SECRET hint one",
            "explanation": "SECRET why one",
        },
        {
            "id": "g2",
            "title": "Telnet is off",
            "kind": "check",
            "check": {
                "type": "command",
                "node": "hA",
                "command": "SECRET-status telnet",
                "contains": "SECRET stopped",
            },
            "solution": [{"node": "hA", "command": "SECRET-stop telnet"}],
            "explanation": "SECRET why two",
        },
        {
            "id": "g3",
            "title": "Which port was it?",
            "kind": "answer",
            "answers": ["23 SECRET", "telnet SECRET"],
            "hint": "SECRET hint three",
            "explanation": "SECRET why three",
        },
        {
            "id": "g4",
            "title": "Why is telnet a bad idea?",
            "kind": "written",
            "explanation": "SECRET why four",
        },
    ],
    "setup": {
        "steps": [
            {"node": "hA", "command": "SECRET-start telnet"},
            {"node": "hB", "command": "while :; do SECRET-attack; done", "keep": True},
        ]
    },
}
CHECK = "SECRET-status telnet"
MET = (0, "telnetd: secret   STOPPED\n")


def plain(**extra) -> dict:
    """One command goal, no lab setup."""
    goal = {
        "id": "g",
        "title": "Do it",
        "kind": "check",
        "check": {"type": "command", "node": "hA", "command": "do-it"},
    }
    return {"title": "Plain", "goals": [goal], **extra}


class School:
    """An instructor's published lesson with one exercise, and students in it."""

    def __init__(self, room: Classroom, engine: FakeEngine, exercise: dict | None = None):
        self.room, self.engine, self.client = room, engine, room.client
        self.tess = room.teacher("tess")
        self.lesson = room.create(self.tess, "Lesson")["id"]
        self.ex = self.create(exercise or EXERCISE)["id"]
        self.publish()

    def create(self, exercise: dict) -> dict:
        r = self.client.post(
            f"/api/v1/topologies/{self.lesson}/exercises", json=exercise, headers=self.tess
        )
        assert r.status_code == 201, r.text
        return r.json()

    def publish(self, on: bool = True) -> None:
        r = self.client.put(
            f"/api/v1/topologies/{self.lesson}/published",
            json={"published": on},
            headers=self.tess,
        )
        assert r.status_code == 200, r.text
        self.room.wait()

    def opened_by(self, name: str, *, deploy: bool = True) -> Student:
        who = self.room.student(name, teacher="tess")
        r = self.client.post(f"/api/v1/topologies/{self.lesson}/copy", headers=who)
        assert r.status_code in (200, 201), r.text
        s = Student(self, name, who, r.json()["id"])
        if deploy:
            s.deploy()
        return s

    def progress(self) -> dict:
        r = self.client.get(f"/api/v1/exercises/{self.ex}/progress", headers=self.tess)
        assert r.status_code == 200, r.text
        return {s["username"]: s for s in r.json()["students"]}

    def edit(self, change) -> None:
        body = self.client.get(f"/api/v1/exercises/{self.ex}", headers=self.tess).json()
        change(body)
        r = self.client.put(f"/api/v1/exercises/{self.ex}", json=body, headers=self.tess)
        assert r.status_code == 200, r.text


class Student:
    def __init__(self, school: School, name: str, headers: dict, topology_id: str):
        self.school, self.name, self.headers, self.id = school, name, headers, topology_id
        self.client = school.client

    def lab(self, action: str) -> None:
        r = self.client.post(f"/api/v1/topologies/{self.id}/{action}", headers=self.headers)
        assert r.status_code == 202, r.text
        self.school.room.wait()

    def deploy(self) -> None:
        self.lab("deploy")

    def url(self, path: str = "") -> str:
        return f"/api/v1/topologies/{self.id}/exercises/{self.school.ex}{path}"

    def view(self) -> dict:
        r = self.client.get(self.url(), headers=self.headers)
        assert r.status_code == 200, r.text
        return r.json()

    def post(self, path: str, body: dict | None = None, status: int = 200) -> dict:
        r = self.client.post(self.url(path), json=body, headers=self.headers)
        assert r.status_code == status, r.text
        return r.json()

    def do(self, path: str, body: dict | None = None) -> dict:
        """Post and wait for what it started."""
        self.post(path, body)
        self.school.room.wait()
        return self.view()

    def submit(self) -> dict:
        """Whatever the last look at the lab finds."""
        return self.do("/submit", {"anyway": True})

    def goals(self) -> dict[str, dict]:
        return {g["id"]: g for g in self.view()["goals"]}


@pytest.fixture
def school(classroom, fake_engine) -> School:
    return School(classroom, fake_engine)


# ── the pure part ───────────────────────────────────────────────────────


def test_answers_ignore_case_and_spaces_only():
    assert domain.accepts(["10.0.1.5", "Host A"], "  host   a ")
    assert not domain.accepts(["10.0.1.5"], "10.0.1.50")
    assert not domain.accepts(["", " "], "")


def test_only_what_decides_a_goal_changes_its_key():
    goal = EXERCISE["goals"][1]
    assert domain.goal_key(goal) == domain.goal_key({**goal, "title": "x", "hint": "y"})
    other = copy.deepcopy(goal)
    other["check"]["contains"] = "running"
    assert domain.goal_key(goal) != domain.goal_key(other)


def test_an_answer_is_compared_again_when_what_is_accepted_changes(school):
    """Adding a spelling takes nothing from who had it right, and credits who wrote that."""
    ana, ben = school.opened_by("ana", deploy=False), school.opened_by("ben", deploy=False)
    for who, text in ((ana, "23 secret"), (ben, "TCP 23")):
        who.deploy()
        who.do("/start")
        who.post("/goals/g3/answer", {"answer": text})
    met_at = ana.goals()["g3"]["met_at"]
    assert met_at and ben.goals()["g3"]["outcome"] == "unmet"

    school.edit(lambda e: e["goals"][2].update(answers=["23 SECRET", "tcp 23"]))
    assert ana.goals()["g3"]["met_at"] == met_at and ana.goals()["g3"]["met"]
    assert ben.goals()["g3"]["met"]
    row = school.progress()["ana"]["tries"][0]["goals"][2]
    assert (row["met"], row["tries"]) == (True, 1)
    # A submitted try keeps what it was worth, whatever is accepted later.
    assert ben.submit()["goals"][2]["met"]
    # Taken off the list, it is not right any more: it can be answered again.
    school.edit(lambda e: e["goals"][2].update(answers=["telnet"]))
    g3 = ana.goals()["g3"]
    assert (g3["met"], g3["outcome"], g3["answer"]) == (False, "unmet", "23 secret")
    assert ben.goals()["g3"]["met"]


def test_an_answer_the_instructor_took_stays_when_what_is_accepted_changes():
    goal = {"id": "g", "kind": "answer", "answers": ["22"]}
    taken = {"key": domain.goal_key(goal), "answer": "ssh", "met_at": "t", "met_by": "instructor"}
    assert domain.met({**goal, "answers": ["22", "tcp/22"]}, taken)
    pick = {"id": "g", "kind": "choice", "choices": ["Telnet", "SSH"], "answers": ["SSH"]}
    picked = {"key": domain.goal_key(pick), "answer": "SSH", "met_at": "t", "met_by": "answer"}
    # Picked among other choices: neither right nor wrong now.
    new = {**pick, "choices": ["Telnet", "SSH v2"], "answers": ["SSH v2"]}
    assert not domain.met(new, picked) and "outcome" not in domain.current(new, picked)


def test_time_per_goal_counts_from_the_one_before():
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    at = lambda m: t0 + timedelta(minutes=m)  # noqa: E731
    took = domain.goal_times(t0, [("b", at(12)), ("a", at(5)), ("c", None)])
    assert took == {"a": 300, "b": 420}
    assert domain.over_by(t0, at(31), 30) == 60
    assert domain.over_by(t0, at(29), 30) == 0 == domain.over_by(t0, at(99), None)


# ── a try, start to submit ──────────────────────────────────────────────


def test_a_student_works_through_an_exercise(school, fake_engine):
    ana = school.opened_by("ana")
    seen = ana.view()
    assert seen["current_try"] is None and seen["has_setup"] and seen["needs_lab"]
    assert [g["met"] for g in seen["goals"]] == [False] * 4

    # Start sets the lab up first: the step, then what keeps running.
    view = ana.do("/start")
    assert view["current_try"]["number"] == 1 and view["busy"] is None
    assert ("exec", "SECRET-start telnet") in fake_engine.calls
    assert fake_engine.marked_alive["hB"] == {f"ex-{school.ex[:12]}"}

    # Telnet still runs: the lab goal isn't met, the other one is.
    fake_engine.exec_results[CHECK] = (0, "telnetd: running")
    ana.do("/check")
    goals = ana.goals()
    assert goals["g1"]["met"] and goals["g1"]["explanation"] == "SECRET why one"
    assert goals["g2"]["outcome"] == "unmet" and goals["g2"]["explanation"] is None

    # In any order; matched ignoring case and spaces; a met goal stays met.
    ana.post("/goals/g3/answer", {"answer": "22"})
    assert ana.goals()["g3"]["outcome"] == "unmet"
    ana.post("/goals/g3/answer", {"answer": " TELNET  secret"})
    assert ana.goals()["g3"]["met"]
    ana.post("/goals/g3/answer", {"answer": "again"}, status=409)
    fake_engine.exec_results[CHECK] = MET
    fake_engine.unreachable.add("hB")  # g1 would fail now
    ana.do("/check")
    assert [g["met"] for g in ana.view()["goals"]] == [True, True, True, False]

    # Written: kept for the instructor, changeable until they mark it.
    ana.post("/goals/g4/answer", {"answer": "It is in clear text"})
    ana.post("/goals/g4/answer", {"answer": "Anyone can read it"})
    assert ana.goals()["g4"]["answer"] == "Anyone can read it"
    assert not school.progress()["ana"]["tries"][0]["goals"][3]["to_read"]  # still writing

    done = ana.submit()
    assert done["current_try"]["submitted_at"]
    assert ana.post("/submit")["current_try"] == done["current_try"]  # a second click
    # Now every explanation and hint shows, met or not.
    assert [g["explanation"] for g in done["goals"]] == [
        f"SECRET why {n}" for n in ("one", "two", "three", "four")
    ]
    assert done["goals"][0]["hint"] == "SECRET hint one"
    for path, body in (("/check", None), ("/goals/g4/answer", {"answer": "x"})):
        r = ana.client.post(ana.url(path), json=body, headers=ana.headers)
        assert (r.status_code, r.json()["code"]) == (409, "submitted")


def test_a_lesson_says_how_many_exercises_it_has(school):
    ana = school.opened_by("ana", deploy=False)
    rows = ana.client.get("/api/v1/topologies", headers=ana.headers).json()
    assert {r["id"]: r["exercises"] for r in rows} == {school.lesson: 1, ana.id: 1}


def test_hints_are_free_and_noted(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    assert ana.goals()["g1"]["has_hint"] and ana.goals()["g1"]["hint"] is None
    assert ana.post("/goals/g1/hint")["goals"][0]["hint"] == "SECRET hint one"
    ana.post("/goals/g2/hint", status=404)  # it has none
    row = school.progress()["ana"]["tries"][0]["goals"]
    assert row[0]["hint_at"] and not row[1]["hint_at"]


def test_starting_over_keeps_every_try(school):
    """One between the first and the latest used to vanish with what was said about it."""
    ana = school.opened_by("ana")
    ana.do("/start")
    assert ana.do("/start")["current_try"]["number"] == 1  # a second click
    ana.do("/check")
    ana.submit()
    for number in (2, 3):
        view = ana.do("/start")
        assert view["current_try"]["number"] == number
        assert not any(g["met"] for g in view["goals"])
        if number == 2:
            ana.post("/goals/g4/answer", {"answer": "In clear text"})
            ana.submit()
    tries = school.progress()["ana"]["tries"]
    assert [(t["number"], t["met"], bool(t["submitted_at"])) for t in tries] == [
        (1, 1, True),
        (2, 1, True),  # Submit looked at the lab
        (3, 0, False),
    ]
    # Two tries handed in, of one exercise.
    (student,) = school.client.get("/api/v1/class/students", headers=school.tess).json()["students"]
    assert student["submitted"] == 1
    # What they handed in stays theirs to read, and what was said about it. Without what
    # starting over closed again: the hints and explanations.
    assert review(school, ana, 2, "g4", met=True, comment="Exactly") == 204
    second, first = ana.view()["earlier"]
    assert (first["number"], first["met"], second["number"], second["met"]) == (1, 1, 2, 2)
    g4 = second["goals"][3]
    assert (g4["answer"], g4["comment"], g4["new"]) == ("In clear text", "Exactly", True)
    assert "SECRET" not in json.dumps(ana.view()["earlier"])


def test_only_so_many_tries_are_kept(school, monkeypatch):
    monkeypatch.setattr(exercises, "KEEP_TRIES", 4)
    ana = school.opened_by("ana")
    for _ in range(6):
        ana.do("/start")
        ana.submit()
    assert [t["number"] for t in school.progress()["ana"]["tries"]] == [1, 4, 5, 6]


def review(school, student, number: int, goal: str, **body) -> int:
    uid = school.room.ids[student.name]
    return school.client.put(
        f"/api/v1/exercises/{school.ex}/progress/{uid}/goals/{goal}",
        json={"number": number, **body},
        headers=school.tess,
    ).status_code


def test_a_student_hears_that_their_work_was_looked_at(school, monkeypatch):
    ana, ben = school.opened_by("ana"), school.opened_by("ben", deploy=False)
    ana.do("/start")
    ana.post("/goals/g4/answer", {"answer": "In clear text"})
    ana.do("/check")
    ana.submit()

    def feedback(who=ana) -> list[dict]:
        return school.client.get("/api/v1/class/now", headers=who.headers).json()["feedback"]

    def work(who=ana) -> dict | None:
        rows = school.client.get("/api/v1/topologies", headers=who.headers).json()
        return next(t["work"] for t in rows if t["id"] == school.lesson)

    assert feedback() == [] and work(ben) is None
    assert work() == {"handed_in": 1, "in_progress": 0, "met": 1, "total": 4, "feedback": 0}
    assert not ana.goals()["g4"]["reviewed"]
    assert review(school, ana, 1, "g4", met=False, comment="Who can read it?") == 204
    # Their exercise has it at once; they are called when the instructor is done.
    assert ana.goals()["g4"]["new"] and ana.goals()["g4"]["reviewed"]
    assert feedback() == []
    monkeypatch.setattr(exercises, "FEEDBACK_AFTER", timedelta(0))
    (told,) = feedback()
    assert (told["number"], told["met"], told["total"], told["comments"]) == (1, 1, 4, 1)
    assert told["topology_id"] == school.lesson and feedback(ben) == [] and work()["feedback"] == 1

    # Said after what they read: still new.
    assert review(school, ana, 1, "g2", met=True) == 204
    read = {"exercise_id": school.ex, "number": 1, "until": told["at"]}
    url = "/api/v1/class/now/feedback"
    (told,) = school.client.put(url, json=read, headers=ana.headers).json()["feedback"]
    assert (told["met"], told["comments"]) == (2, 0)
    assert not ana.goals()["g4"]["new"] and ana.goals()["g2"]["new"]
    read["until"] = told["at"]
    assert school.client.put(url, json=read, headers=ana.headers).json()["feedback"] == []
    assert ana.goals()["g4"]["comment"] == "Who can read it?"

    # Practice changes nothing about what their lessons say of them.
    ana.do("/start")
    assert work() == {"handed_in": 1, "in_progress": 0, "met": 2, "total": 4, "feedback": 0}
    ana.submit()
    assert work() == {"handed_in": 1, "in_progress": 0, "met": 2, "total": 4, "feedback": 0}

    # Nobody reads it for somebody else, and it isn't about a lesson they can't open.
    assert school.client.put(url, json=read, headers=ben.headers).status_code == 404
    assert school.client.put(url, json=read, headers=school.tess).status_code == 409
    review(school, ana, 1, "g1", comment="Good")
    assert len(feedback()) == 1
    school.publish(False)
    assert feedback() == []


def test_a_time_limit_marks_and_never_locks(school, classroom_app):
    school.edit(lambda e: e.update(time_limit_min=10))
    ana = school.opened_by("ana")
    ana.do("/start")
    with classroom_app.state.session_factory() as db:
        db.query(ExerciseTry).one().started_at = datetime.now(UTC) - timedelta(minutes=12)
        db.commit()
    assert 118 <= ana.view()["current_try"]["over_by_s"] <= 125
    ana.do("/check")
    assert ana.goals()["g1"]["met"]
    ana.submit()
    # The limit is the one it was submitted under.
    school.edit(lambda e: e.update(time_limit_min=60))
    assert ana.view()["current_try"]["over_by_s"] >= 118
    assert school.progress()["ana"]["tries"][0]["over_by_s"] >= 118


# ── multiple choice ─────────────────────────────────────────────────────

CHOICE = {
    "id": "c1",
    "title": "Which one is encrypted?",
    "kind": "choice",
    "choices": ["Telnet", "SSH", "FTP"],
    "answers": ["ssh"],
    "explanation": "SECRET why",
}
CHOICES = {
    **CHOICE,
    "id": "c2",
    "title": "Which are not?",
    "choices": ["Telnet", "SSH", "FTP"],
    "answers": ["FTP", "Telnet"],
}


def test_a_choice_is_right_only_as_a_whole(classroom, fake_engine):
    school = School(classroom, fake_engine, {"title": "Pick", "goals": [CHOICE, CHOICES]})
    ana = school.opened_by("ana", deploy=False)
    view = ana.do("/start")
    one, many = view["goals"]
    assert one["choices"] == ["Telnet", "SSH", "FTP"]
    assert (one["pick_many"], many["pick_many"]) == (False, True)

    answer = lambda goal, text, status=200: ana.post(  # noqa: E731
        f"/goals/{goal}/answer", {"answer": text}, status=status
    )
    answer("c1", "Telnet")
    assert ana.goals()["c1"]["outcome"] == "unmet"
    assert answer("c1", "Telnet\nSSH", 422)["code"] == "not_a_choice"  # one is right: pick one
    assert answer("c1", "Rlogin", 422)["code"] == "not_a_choice"
    answer("c1", "SSH")
    assert ana.goals()["c1"]["met"] and ana.goals()["c1"]["explanation"] == "SECRET why"

    for wrong in ("Telnet", "Telnet\nSSH\nFTP"):
        answer("c2", wrong)
        assert ana.goals()["c2"]["outcome"] == "unmet"
    answer("c2", "ftp\ntelnet")  # in any order
    assert ana.goals()["c2"]["met"] and ana.goals()["c2"]["answer"] == "Telnet\nFTP"
    row = school.progress()["ana"]["tries"][0]["goals"][1]
    assert (row["met_by"], row["tries"]) == ("answer", 3)

    # A submitted try still says what there was to pick, whatever the author does since.
    ana.submit()
    school.edit(lambda e: e["goals"][1].update(choices=["A", "B"], answers=["A"]))
    kept = ana.goals()["c2"]
    assert kept["met"] and kept["pick_many"] and kept["choices"] == ["Telnet", "SSH", "FTP"]


@pytest.mark.parametrize(
    "bad",
    [
        {"choices": ["Only one"], "answers": ["Only one"]},
        {"choices": ["Same", " same "], "answers": ["Same"]},
        {"answers": []},
        {"answers": ["Rlogin"]},
    ],
)
def test_a_choice_needs_choices_and_a_right_one(school, bad):
    body = {"title": "Pick", "goals": [{**CHOICE, **bad}]}
    url = f"/api/v1/topologies/{school.lesson}/exercises"
    assert school.client.post(url, json=body, headers=school.tess).status_code == 422


# ── results only at Submit ──────────────────────────────────────────────


@pytest.fixture
def sealed(classroom, fake_engine) -> School:
    """An exercise that says nothing before Submit, with one goal of each kind."""
    goals = [*copy.deepcopy(EXERCISE["goals"]), CHOICE]
    goals[0]["hold"] = True
    fake_engine.exec_results[CHECK] = MET
    return School(
        classroom,
        fake_engine,
        {**EXERCISE, "goals": goals, "results_at_submit": True, "tutor_allowed": True},
    )


def test_nothing_says_what_is_met_before_submit(sealed, classroom_app):
    ana = sealed.opened_by("ana")
    assert ana.do("/start")["results_at_submit"]
    seen = []
    for text in ("22", "telnet SECRET", "again"):  # wrong, right, wrong: all look the same
        seen.append(ana.post("/goals/g3/answer", {"answer": text})["goals"][2])
    for text in ("Telnet", "SSH"):
        seen.append(ana.post("/goals/c1/answer", {"answer": text})["goals"][4])
    for g in seen:
        quiet = (g["met"], g["met_at"], g["outcome"], g["problem"], g["explanation"], g["lost"])
        assert quiet == (False, None, None, None, None, False)
    assert ana.post("/check", status=409)["code"] == "results_at_submit"
    # Nor does the tutor, who reads less than the student.
    me = identity_of(classroom_app, sealed.room.ids["ana"])
    says = call_tool(ana.client, classroom_app, "get_exercises", me, topology_id=ana.id).text
    assert "[x]" not in says and "[ ]" not in says and "once it is submitted" in says
    # The instructor sees what they said last: the first answer was changed to a wrong one.
    rows = {g["id"]: g for g in sealed.progress()["ana"]["tries"][0]["goals"]}
    assert not rows["g3"]["met"] and rows["g3"]["answer"] == "again"
    assert rows["c1"]["met"] and rows["c1"]["tries"] == 1
    # An answer can be taken back.
    assert ana.post("/goals/c1/answer", {"answer": ""})["goals"][4]["answer"] is None

    done = ana.submit()
    met = {g["id"]: g["met"] for g in done["goals"]}
    assert met == {"g1": True, "g2": True, "g3": False, "g4": False, "c1": False}
    assert done["goals"][2]["outcome"] == "unmet" and done["goals"][4]["explanation"]


def test_the_tutor_is_told_that_a_tick_is_from_when_it_was_checked(
    classroom, fake_engine, classroom_app
):
    fake_engine.exec_results[CHECK] = MET
    room = School(classroom, fake_engine, {**EXERCISE, "tutor_allowed": True})
    ana = room.opened_by("ana")
    me = identity_of(classroom_app, room.room.ids["ana"])

    def says():
        return call_tool(ana.client, classroom_app, "get_exercises", me, topology_id=ana.id).text

    ana.do("/start")
    assert "was true when it was checked" not in says()
    ana.do("/check")
    assert "[x]" in says() and "was true when it was checked" in says()


def test_sealed_goals_are_what_the_lab_is_like_at_submit(sealed, fake_engine):
    ana = sealed.opened_by("ana")
    ana.do("/start")
    # A goal that couldn't be looked at is the only thing it is held back for.
    fake_engine.exec_results[CHECK] = (127, "not found")
    held = ana.do("/submit")
    assert held["current_try"]["submitted_at"] is None
    assert [g["outcome"] for g in held["goals"]] == [None, "error", None, None, None]
    assert not any(g["met"] for g in held["goals"])
    # g1 was fine at the first press and isn't any more: only the last look counts.
    fake_engine.exec_results[CHECK] = MET
    fake_engine.unreachable.add("hB")
    done = ana.do("/submit")
    assert done["current_try"]["submitted_at"]
    assert [g["met"] for g in done["goals"][:2]] == [False, True]
    assert not done["goals"][0]["lost"]


def test_sealed_goals_without_a_lab_are_not_checked_and_it_says_so(sealed):
    ana = sealed.opened_by("ana")
    ana.do("/start")
    ana.lab("destroy")
    held = ana.do("/submit")
    assert held["current_try"]["submitted_at"] is None
    assert "isn't deployed" in held["goals"][0]["problem"]
    done = ana.submit()
    assert done["current_try"]["submitted_at"] and not any(g["met"] for g in done["goals"])
    assert sealed.progress()["ana"]["tries"][0]["goals"][0]["problem"] == "no_lab"


# ── checks that can't run ───────────────────────────────────────────────


@pytest.fixture
def quick(tmp_path, fake_engine):
    """A school whose checks may take 0.3 s, with a plain exercise."""
    app = create_app(
        make_settings(tmp_path, admin_password=ADMIN_PASSWORD, exercise_check_max_seconds=0.3),
        fake_engine,
    )
    with TestClient(app) as c:
        yield School(Classroom(c, app), fake_engine, plain())


def test_a_check_waits_until_a_new_lab_has_settled(quick, fake_engine):
    """Right after a deploy "can't reach" would be met by a server still starting."""
    quick.edit(
        lambda e: e["goals"][0].update(
            check={"type": "reach", "node": "hB", "to": "hA", "blocked": True}
        )
    )
    settings = quick.room.app.state.settings
    ana = quick.opened_by("ana")
    ana.do("/start")
    settings.exercise_settle_seconds = 1.5
    fake_engine.unreachable.add("hB")  # not up yet
    ana.lab("destroy")
    ana.deploy()
    ana.post("/check")
    fake_engine.unreachable.clear()  # it is, before the lab has settled
    quick.room.wait()
    assert not ana.goals()["g"]["met"]
    settings.exercise_settle_seconds = 0
    fake_engine.unreachable.add("hB")
    assert ana.do("/check")["goals"][0]["met"]


@pytest.mark.parametrize(
    ("result", "says"),
    [((None, ""), "too long"), ((127, "sh: do-it: not found"), "lacks a command")],
)
def test_a_check_that_could_not_run_is_not_a_failed_goal(quick, fake_engine, result, says):
    ana = quick.opened_by("ana")
    ana.do("/start")
    fake_engine.exec_results["do-it"] = result
    goal = ana.do("/check")["goals"][0]
    assert goal["outcome"] == "error" and says in goal["problem"]
    row = quick.progress()["ana"]["tries"][0]["goals"][0]
    assert row["tries"] == 0 and not row["met"]
    # It counts again as soon as it can run.
    fake_engine.exec_results["do-it"] = (0, "")
    assert ana.do("/check")["goals"][0]["met"]


def test_a_stopped_or_missing_device_is_not_a_failed_goal(quick, fake_engine):
    ana = quick.opened_by("ana")
    ana.do("/start")
    next(iter(fake_engine.labs.values())).running.discard("hA")
    goal = ana.do("/check")["goals"][0]
    assert goal["outcome"] == "error" and "isn't running" in goal["problem"]
    assert "Host A" not in goal["problem"]  # which one would tell where it is checked
    # The student deleted the device from their copy and deployed that.
    ana.lab("destroy")
    data = copy.deepcopy(TWO_SUBNETS)
    data["sites"][0]["subnets"][0]["containers"].pop()
    data["sites"][0]["subnets"][0]["connections"].pop()
    r = ana.client.put(f"/api/v1/topologies/{ana.id}", json={"data": data}, headers=ana.headers)
    assert r.status_code == 200, r.text
    ana.deploy()
    goal = ana.do("/check")["goals"][0]
    assert goal["outcome"] == "error" and "doesn't have a device" in goal["problem"]


def test_a_lab_going_down_during_a_check_meets_nothing(quick, fake_engine):
    """``can't reach`` is true of a lab being destroyed: it must not count."""

    def change(e):
        e["goals"] += [
            {
                "id": "blocked",
                "title": "Cut off",
                "kind": "check",
                "check": {"type": "reach", "node": "hB", "to": "hA", "blocked": True},
            }
        ]

    quick.edit(change)
    ana = quick.opened_by("ana")
    ana.do("/start")
    fake_engine.no_answer.add(("10.0.1.5", 0))
    fake_engine.exec_results["do-it"] = (None, "")  # holds the check open
    assert ana.post("/check")["busy"] == {"what": "check"}
    ana.lab("destroy")  # waits for the check too
    goals = ana.goals()
    assert [goals[g]["outcome"] for g in ("g", "blocked")] == ["error", "error"]
    assert not goals["blocked"]["met"]
    r = ana.client.post(ana.url("/check"), headers=ana.headers)
    assert (r.status_code, r.json()["code"]) == (409, "bad_state")
    # The same goal on a lab that stays up is met.
    ana.deploy()
    fake_engine.exec_results["do-it"] = (0, "")
    assert all(g["met"] for g in ana.do("/check")["goals"])


def test_a_second_click_joins_the_check(quick, fake_engine):
    ana = quick.opened_by("ana")
    ana.do("/start")
    # Long enough for three requests on a slow machine.
    quick.room.app.state.settings.exercise_check_max_seconds = 3
    fake_engine.exec_results["do-it"] = (None, "")
    fake_engine.calls.clear()
    assert ana.post("/check")["busy"] and ana.post("/check")["busy"]
    ana.post("/submit", status=409)  # its results would be lost
    quick.room.wait()
    assert fake_engine.calls.count(("exec", "do-it")) == 1
    assert ana.view()["busy"] is None


def test_a_class_checks_together(quick, fake_engine):
    class_ = [quick.opened_by(f"stu{i}") for i in range(12)]
    for s in class_:
        s.post("/start")
    fake_engine.exec_results["do-it"] = (0, "x" * 3_000_000)  # and it prints a lot
    for s in class_:
        s.post("/check")
    quick.room.wait()
    assert all(s.goals()["g"]["met"] for s in class_)


# ── goals that have to hold until Submit ────────────────────────────────


@pytest.fixture
def held(classroom, fake_engine) -> Student:
    """A student who met both goals; the first has to hold until Submit."""
    ex = plain()
    ex["goals"][0]["hold"] = True
    ex["goals"].append(
        {**ex["goals"][0], "id": "once", "title": "Do it once", "hold": False}
        | {"check": {"type": "command", "node": "hB", "command": "once"}}
    )
    school = School(classroom, fake_engine, ex)
    ana = school.opened_by("ana")
    ana.do("/start")
    assert all(g["met"] for g in ana.do("/check")["goals"])
    return ana


def _result(ana: Student) -> tuple[int, str | None]:
    row = ana.school.progress()["ana"]["tries"][0]
    return row["met"], row["goals"][0]["held"]


def test_a_goal_that_holds_is_submitted_at_once(held, fake_engine):
    fake_engine.calls.clear()
    view = held.do("/submit")
    assert view["current_try"]["submitted_at"]
    assert [(g["hold"], g["met"], g["lost"]) for g in view["goals"]] == [
        (True, True, False),
        (False, True, False),
    ]
    assert ("exec", "do-it") in fake_engine.calls and ("exec", "once") not in fake_engine.calls
    assert _result(held) == (2, "yes")


def test_a_goal_broken_later_sends_the_student_back(held, fake_engine):
    fake_engine.exec_results["do-it"] = (1, "")
    fake_engine.exec_results["once"] = (1, "")  # stays met: it doesn't have to hold
    view = held.do("/submit")
    assert view["current_try"]["submitted_at"] is None  # the clock goes on
    assert [(g["met"], g["lost"]) for g in view["goals"]] == [(False, True), (True, False)]
    # Fixed, it is met again by an ordinary check, with the time it was first met.
    first = view["goals"][0]["met_at"]
    fake_engine.exec_results["do-it"] = (0, "")
    goal = held.do("/check")["goals"][0]
    assert (goal["met"], goal["lost"], goal["met_at"]) == (True, False, first)
    assert held.do("/submit")["current_try"]["submitted_at"]


def test_a_check_looks_again_at_what_has_to_hold(held, fake_engine):
    fake_engine.exec_results["do-it"] = (1, "")
    fake_engine.exec_results["once"] = (1, "")
    goals = held.do("/check")["goals"]
    assert [(g["met"], g["lost"]) for g in goals] == [(False, True), (True, False)]


def test_submitting_anyway_tells_the_instructor(held, fake_engine):
    fake_engine.exec_results["do-it"] = (1, "")
    # Straight to "anyway": the look is taken all the same.
    view = held.submit()
    assert view["current_try"]["submitted_at"] and view["goals"][0]["lost"]
    assert _result(held) == (1, "no")
    # The instructor may still count it, and take that back.
    where = f"/api/v1/exercises/{held.school.ex}/progress/{held.school.room.ids['ana']}/goals/g"
    for met, result in ((True, (2, "no")), (False, (1, "no"))):
        body = {"number": 1, "met": met}
        assert held.client.put(where, json=body, headers=held.school.tess).status_code == 204
        assert _result(held) == result


def test_a_goal_that_cannot_be_looked_at_again_is_not_lost(held, fake_engine):
    held.lab("destroy")
    view = held.do("/submit")
    assert view["current_try"]["submitted_at"] is None
    goal = view["goals"][0]
    assert (goal["met"], goal["lost"], goal["outcome"]) == (True, False, "error")
    assert goal["problem"] == "your lab isn't deployed"
    held.deploy()
    fake_engine.exec_results["do-it"] = (127, "")
    assert held.submit()["current_try"]["submitted_at"]
    assert _result(held) == (2, "error")


def test_the_clock_stops_when_submit_is_pressed(held, fake_engine):
    pressed = datetime.now(UTC)
    held.school.room.app.state.settings.exercise_check_max_seconds = 0.4
    fake_engine.exec_results["do-it"] = (None, "")
    ended = datetime.fromisoformat(held.submit()["current_try"]["submitted_at"])
    assert ended - pressed < timedelta(seconds=0.25)


def test_the_switch_can_go_while_students_work(held, fake_engine):
    fake_engine.exec_results["do-it"] = (1, "")
    assert held.do("/submit")["goals"][0]["lost"]
    held.school.edit(lambda e: e["goals"][0].update(hold=False))
    goal = held.view()["goals"][0]
    assert (goal["met"], goal["lost"]) == (True, False)


def test_testing_catches_a_solution_that_breaks_an_earlier_goal(classroom, fake_engine):
    ex = plain()
    ex["goals"][0]["hold"] = True
    ex["goals"].append(
        {
            "id": "breaks",
            "title": "Break it",
            "kind": "written",
            "solution": [{"node": "hA", "command": "break"}],
        }
    )
    school = School(classroom, fake_engine, ex)
    base = _deployed(school)

    def test() -> list[tuple[str, str]]:
        r = school.client.post(f"{base}/exercise-test", json=ex, headers=school.tess)
        assert r.status_code == 202, r.text
        school.room.wait()
        out = school.client.get(f"{base}/exercise-test", headers=school.tess).json()
        return [(g["status"], g["message"]) for g in out["goals"]]

    assert test()[0] == ("ok", "Met from the start, and has to stay so")
    run = fake_engine.exec_stream

    async def breaking(state, node, argv, **kw):
        if "break" in argv[-1]:
            fake_engine.exec_results["do-it"] = (1, "")
        return await run(state, node, argv, **kw)

    fake_engine.exec_stream = breaking
    status, message = test()[0]
    assert status == "failed" and "not any more" in message


def test_without_a_lab_only_questions_can_start(classroom, fake_engine):
    school = School(classroom, fake_engine, plain())
    ana = school.opened_by("ana", deploy=False)
    r = ana.client.post(ana.url("/start"), headers=ana.headers)
    assert (r.status_code, r.json()["code"]) == (409, "bad_state")
    ana.post("/check", status=409)
    quiz = school.create(
        {"title": "Quiz", "goals": [{"id": "q", "title": "?", "kind": "answer", "answers": ["x"]}]}
    )
    school.ex = quiz["id"]
    assert ana.post("/start")["current_try"]["number"] == 1
    assert ana.post("/goals/q/answer", {"answer": "X"})["goals"][0]["met"]


# ── the lab setup ───────────────────────────────────────────────────────


def test_a_failed_setup_starts_no_clock(school, fake_engine):
    ana = school.opened_by("ana")
    fake_engine.exec_results["SECRET-start telnet"] = (1, "SECRET boom")
    view = ana.do("/start")
    assert view["current_try"] is None and "couldn't be set up" in view["problem"]
    # What helps when a command only works once: a fresh lab, not another press.
    assert "deploy it again" in view["problem"]
    assert "SECRET" not in json.dumps(view)
    fake_engine.exec_results.clear()
    view = ana.do("/start")
    assert view["current_try"]["number"] == 1 and view["problem"] is None


def test_a_lab_deployed_again_is_set_up_again_in_the_same_try(school, fake_engine):
    ana = school.opened_by("ana")
    started = ana.do("/start")["current_try"]["started_at"]
    ana.do("/check")
    ana.lab("destroy")
    ana.deploy()
    assert ana.view()["needs_setup_again"]
    fake_engine.calls.clear()
    view = ana.do("/start")
    assert ("exec", "SECRET-start telnet") in fake_engine.calls
    assert not view["needs_setup_again"] and view["goals"][0]["met"]
    assert (view["current_try"]["number"], view["current_try"]["started_at"]) == (1, started)


def test_everyday_traffic_starts_with_the_exercise(classroom, fake_engine):
    traffic = [{"senders": ["hA"], "receivers": ["hB"], "service": "web", "pace": "busy"}]
    school = School(classroom, fake_engine, plain(setup={"traffic": traffic}))
    ana = school.opened_by("ana")
    ana.client.post(ana.url("/start"), headers=ana.headers)
    deadline = time.monotonic() + 5
    while ana.view()["busy"] and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ana.view()["current_try"]["number"] == 1
    runs = ana.client.get(f"/api/v1/topologies/{ana.id}/traffic/runs", headers=ana.headers).json()
    assert [(r["label"], r["live"]) for r in runs] == [("Everyday traffic", True)]
    ana.client.post(f"/api/v1/jobs/{runs[0]['id']}/stop", headers=ana.headers)
    school.room.wait()


def traffic_of(service: str) -> dict:
    row = {"senders": ["hA"], "receivers": ["hB"], "service": service, "pace": "busy"}
    return {"traffic": [row]}


def live_traffic(client, headers, topology_id: str) -> list[str]:
    runs = client.get(f"/api/v1/topologies/{topology_id}/traffic/runs", headers=headers).json()
    return [r["everyday"][0]["service"] for r in runs if r["live"]]


def unbusy(look) -> dict:
    """Poll until it is done (a room.wait() would wait for the traffic too)."""
    deadline = time.monotonic() + 10
    while (state := look()).get("busy") or state.get("running"):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    return state


def test_the_next_exercise_brings_its_own_traffic(classroom, fake_engine):
    school = School(classroom, fake_engine, plain(setup=traffic_of("web")))
    first, second = school.ex, school.create(plain(setup=traffic_of("dns")))["id"]
    quiet = school.create(plain(setup={"steps": [{"node": "hA", "command": "prepare"}]}))["id"]
    ana = school.opened_by("ana")
    for ex, traffic in ((first, ["web"]), (second, ["dns"]), (quiet, [])):
        school.ex = ex
        ana.client.post(ana.url("/start"), headers=ana.headers)
        view = unbusy(ana.view)
        assert view["current_try"]["number"] == 1 and view["problem"] is None
        assert live_traffic(ana.client, ana.headers, ana.id) == traffic


def test_an_unfinished_exercise_gets_back_what_the_next_one_ended(classroom, fake_engine):
    """And nothing else runs again: that would undo the student's work, or fail."""
    steps = [
        {"node": "hA", "command": "mkdir once"},
        {"node": "hB", "command": "attack-loop", "keep": True},
    ]
    school = School(classroom, fake_engine, plain(setup={**traffic_of("web"), "steps": steps}))
    first, second = school.ex, school.create(plain(setup=traffic_of("dns")))["id"]
    questions = school.create(plain())["id"]
    ana = school.opened_by("ana")

    def start(ex: str) -> list[str]:
        school.ex = ex
        fake_engine.calls.clear()
        ana.post("/start")
        view = unbusy(ana.view)
        assert view["problem"] is None and not view["needs_setup_again"]
        assert view["current_try"]["number"] == 1
        return live_traffic(ana.client, ana.headers, ana.id)

    def ended(ex: str) -> bool:
        school.ex = ex
        return ana.view()["needs_setup_again"]

    ran = lambda what: any(what in str(c) for c in fake_engine.calls)  # noqa: E731
    assert start(first) == ["web"] and ran("mkdir once") and ran("attack-loop")
    assert start(questions) == ["web"] and not ended(first)
    assert start(second) == ["dns"] and ended(first) and not ended(second)
    assert start(first) == ["web"] and not ran("mkdir once") and ran("attack-loop")
    assert ended(second) and not ended(first) and not ended(questions)
    # Their traffic is over whoever ended it: the student, its limit, a restart.
    run = ana.client.get(f"/api/v1/topologies/{ana.id}/traffic/runs", headers=ana.headers).json()
    live = next(r["id"] for r in run if r["live"])
    ana.client.post(f"/api/v1/jobs/{live}/stop", headers=ana.headers)
    school.room.wait()
    assert ended(first)
    assert start(first) == ["web"]


def test_one_exercise_at_a_time_prepares_a_lab(classroom, fake_engine):
    setup = {**traffic_of("web"), "steps": [{"node": "hA", "command": "prepare"}]}
    school = School(classroom, fake_engine, plain(setup=setup))
    first, second = school.ex, school.create(plain(setup=traffic_of("dns")))["id"]
    ana = school.opened_by("ana")
    run, go = fake_engine.exec_stream, threading.Event()

    async def held(state, node, argv, **kw):
        if "prepare" in argv[-1]:
            await asyncio.to_thread(go.wait, 10)
        return await run(state, node, argv, **kw)

    fake_engine.exec_stream = held
    try:
        ana.post("/start")
        school.ex = second
        assert ana.post("/start", status=409)["code"] == "job_active"
        assert ana.view()["current_try"] is None
    finally:
        go.set()
    school.ex = first
    assert unbusy(ana.view)["problem"] is None
    assert live_traffic(ana.client, ana.headers, ana.id) == ["web"]
    school.ex = second
    ana.post("/start")
    assert unbusy(ana.view)["current_try"]["number"] == 1
    assert live_traffic(ana.client, ana.headers, ana.id) == ["dns"]


def test_a_run_of_their_own_is_theirs_to_stop(classroom, fake_engine):
    """It is never ended for them, and the exercise never starts without its traffic."""
    school = School(classroom, fake_engine, plain(setup=traffic_of("dns")))
    ana = school.opened_by("ana")
    own = {"everyday": [{"id": "e", **traffic_of("web")["traffic"][0]}], "duration_s": None}
    r = ana.client.post(f"/api/v1/topologies/{ana.id}/traffic/runs", json=own, headers=ana.headers)
    assert r.status_code == 202, r.text
    refused = ana.client.post(ana.url("/start"), headers=ana.headers)
    assert (refused.status_code, refused.json()["code"]) == (409, "traffic_active")
    assert ana.view()["current_try"] is None and ana.view()["busy"] is None
    assert live_traffic(ana.client, ana.headers, ana.id) == ["web"]
    ana.client.post(f"/api/v1/jobs/{r.json()['id']}/stop", headers=ana.headers)
    school.room.wait()
    ana.client.post(ana.url("/start"), headers=ana.headers)
    assert unbusy(ana.view)["current_try"]["number"] == 1
    assert live_traffic(ana.client, ana.headers, ana.id) == ["dns"]


def test_a_run_begun_while_the_lab_is_prepared_fails_the_setup(classroom, fake_engine):
    setup = {**traffic_of("dns"), "steps": [{"node": "hA", "command": "prepare"}]}
    school = School(classroom, fake_engine, plain(setup=setup))
    ana = school.opened_by("ana")
    own = {"everyday": [{"id": "e", **traffic_of("web")["traffic"][0]}], "duration_s": None}
    run = fake_engine.exec_stream

    async def meanwhile(state, node, argv, **kw):
        if "prepare" in argv[-1]:
            await asyncio.to_thread(
                ana.client.post,
                f"/api/v1/topologies/{ana.id}/traffic/runs",
                json=own,
                headers=ana.headers,
            )
        return await run(state, node, argv, **kw)

    fake_engine.exec_stream = meanwhile
    ana.client.post(ana.url("/start"), headers=ana.headers)
    view = unbusy(ana.view)
    assert view["current_try"] is None and "Other traffic" in view["problem"]
    assert live_traffic(ana.client, ana.headers, ana.id) == ["web"]


def test_testing_again_tests_the_traffic_as_it_is_now(classroom, fake_engine):
    school = School(classroom, fake_engine, plain())
    fake_engine.exec_results["do-it"] = (0, "")
    lab = f"/api/v1/topologies/{school.lesson}"
    school.client.post(f"{lab}/deploy", headers=school.tess)
    school.room.wait()

    def look() -> dict:
        return school.client.get(f"{lab}/exercise-test", headers=school.tess).json()

    for service in ("web", "dns"):
        body = plain(setup=traffic_of(service))
        r = school.client.post(f"{lab}/exercise-test", json=body, headers=school.tess)
        assert r.status_code == 202, r.text
        assert unbusy(look)["problem"] is None
        assert live_traffic(school.client, school.tess, school.lesson) == [service]


def test_a_lesson_says_who_handed_in_and_what_is_left_to_read(school):
    def results(who=None) -> dict | None:
        r = school.client.get("/api/v1/topologies", headers=who or school.tess)
        found = {t["id"]: t["results"] for t in r.json()}[school.lesson]
        if found and who is None:
            each = found.pop("exercises")
            assert [e["title"] for e in each] == ["Close telnet", "Plain"]
            assert found["to_read"] == sum(e["to_read"] for e in each)
            assert each[1]["submitted"] == each[1]["to_read"] == 0
        return found

    school.create(plain())
    assert results() is None
    ana, ben = school.opened_by("ana"), school.opened_by("ben")
    ana.do("/start")
    ben.do("/start")
    assert results() == {"submitted": 0, "to_read": 0}
    ana.post("/goals/g4/answer", {"answer": "Anyone can read it"})
    assert results() == {"submitted": 0, "to_read": 0}  # may still be typing
    ana.submit()
    assert results() == {"submitted": 1, "to_read": 1}
    ana.do("/start")  # starting over is the same student
    ana.post("/goals/g4/answer", {"answer": "No encryption"})
    ana.submit()
    assert results() == {"submitted": 1, "to_read": 2}
    for number in (1, 2):
        school.client.put(
            f"/api/v1/exercises/{school.ex}/progress/{school.room.ids['ana']}/goals/g4",
            json={"number": number, "met": number == 2},
            headers=school.tess,
        )
    assert results() == {"submitted": 1, "to_read": 0}
    # The class's business, not a student's; nor is a student's copy a lesson.
    assert results(ana.headers) is None
    mine = school.client.get("/api/v1/topologies", headers=school.tess).json()
    assert all(t["results"] is None for t in mine if t["source_id"])


# ── secrecy ─────────────────────────────────────────────────────────────


def test_nothing_a_student_can_call_tells_the_answers(school, classroom_app, fake_engine):
    """Every GET route, with every id a student has or could learn, the agent's
    tools as them, and every route for writing exercises."""
    school.room.client.put("/api/v1/class", json={"tutor_enabled": True}, headers=school.tess)
    school.edit(lambda e: e.update(tutor_allowed=True))
    ana = school.opened_by("ana")
    ana.do("/start")
    fake_engine.exec_results[CHECK] = (0, "SECRET output")
    ana.do("/check")  # g1 met: its explanation is theirs to read
    ana.post("/goals/g3/answer", {"answer": "nope"})
    earned = "SECRET why one"

    def leaks(text: str) -> bool:
        return "SECRET" in text.replace(earned, "")

    jobs = ana.client.get(f"/api/v1/topologies/{ana.id}/jobs", headers=ana.headers).json()
    ids = {
        "topology_id": [ana.id, school.lesson],
        "exercise_id": [school.ex],
        "job_id": [j["id"] for j in jobs],
        "user_id": [school.room.ids["ana"], school.room.ids["tess"]],
        "goal_id": ["g2"],
        "format": ["labspec"],
    }
    read = 0
    paths = ana.client.get("/api/v1/openapi.json").json()["paths"]
    for path, ops in paths.items():
        if "get" not in ops:
            continue
        urls = [path]
        for name, values in ids.items():
            hole = "{" + name + "}"
            urls = [u.replace(hole, v) for u in urls for v in values] if hole in path else urls
        for url in urls:
            if "{" in url:
                continue
            r = ana.client.get(url, headers=ana.headers)
            read += r.status_code == 200
            assert not leaks(r.text), f"{url}: {r.text[:300]}"
    assert read > 25

    for method, url, body in (
        ("get", f"/api/v1/exercises/{school.ex}", None),
        ("put", f"/api/v1/exercises/{school.ex}", {**EXERCISE, "version": 1}),
        ("delete", f"/api/v1/exercises/{school.ex}", None),
        ("get", f"/api/v1/exercises/{school.ex}/progress", None),
        ("post", f"/api/v1/topologies/{ana.id}/exercises", EXERCISE),
        ("post", f"/api/v1/topologies/{ana.id}/exercise-test", EXERCISE),
        ("get", f"/api/v1/topologies/{ana.id}/exercise-test", None),
        ("post", f"/api/v1/topologies/{ana.id}/exercise-check", {"goal": EXERCISE["goals"][0]}),
    ):
        kw = {"json": body} if body else {}
        r = getattr(ana.client, method)(url, headers=ana.headers, **kw)
        assert (r.status_code, r.json()["code"]) == (403, "staff_only"), url

    # A duplicate of the lesson carries none of it.
    r = ana.client.post(
        f"/api/v1/topologies/{school.lesson}/copy?duplicate=true", headers=ana.headers
    )
    mine = r.json()["id"]
    assert ana.client.get(f"/api/v1/topologies/{mine}/exercises", headers=ana.headers).json() == []

    # The agent's tools, as the student.
    me = identity_of(classroom_app, school.room.ids["ana"])
    for tool, args in (
        ("get_topology", {"include_json": True}),
        ("get_lab_status", {}),
        ("list_activity", {}),
        ("get_exercises", {}),
        *(("get_job", {"job_id": j["id"], "log_lines": 400}) for j in jobs),
    ):
        args = args if tool == "get_job" else {**args, "topology_id": ana.id}
        out = call_tool(ana.client, classroom_app, tool, me, **args)
        assert not out.is_error, out.text
        assert not leaks(out.text + json.dumps(out.data, default=str)), tool


def test_the_tutor_sees_what_the_student_has_in_front_of_them(school, classroom_app, fake_engine):
    school.edit(lambda e: e.update(tutor_allowed=True))
    ana = school.opened_by("ana")
    me = identity_of(classroom_app, school.room.ids["ana"])

    def look() -> str:
        return call_tool(ana.client, classroom_app, "get_exercises", me, topology_id=ana.id).text

    assert "(not started)" in look()
    ana.do("/start")
    ana.post("/goals/g3/answer", {"answer": "nope"})
    ana.post("/goals/g4/answer", {"answer": "Anyone can read it"})
    before = look()
    assert "in progress, 0 min on the clock" in before
    assert before.count("has a hint they haven't opened") == 2  # g1 and g3, never what they say
    assert before.count("has no hint") == 2  # g2 and g4: unsaid, it sent them looking
    assert "they answered: nope" in before and "SECRET" not in before
    assert "their instructor reads it" in before
    ana.post("/goals/g3/hint")
    opened = look()
    assert "hint they opened: SECRET hint three" in opened
    assert "SECRET" not in opened.replace("SECRET hint three", "")
    ana.submit()
    school.client.put(
        f"/api/v1/exercises/{school.ex}/progress/{school.room.ids['ana']}/goals/g4",
        json={"number": 1, "met": False, "comment": "Who is anyone?"},
        headers=school.tess,
    )
    done = look()
    assert "(submitted)" in done and "their instructor wrote: Who is anyone?" in done
    assert "their instructor reads it" not in done


def test_the_tutor_is_told_about_the_exercise_in_progress(school, classroom_app):
    """Without being asked, and without a count while the student isn't told either."""
    from db.models import Topology
    from services.agent.runner import _facts

    ana = school.opened_by("ana")
    me = identity_of(classroom_app, school.room.ids["ana"])

    def facts(who=me) -> list[str]:
        with classroom_app.state.session_factory() as db:
            return _facts(db, classroom_app.state.runner, who, {"topology_id": ana.id})

    about = f"exercise here: Close telnet [{school.ex}]"
    assert facts() == [
        "lab: deployed",
        "links with conditions now: none",
        "tutorials here: 0",
        f"{about} (not started)",
    ]
    ana.do("/start")
    ana.do("/check")
    assert facts()[-1] == f"{about} (in progress, 0 min on the clock, 1 of 4 goals met)"
    school.edit(lambda e: e.update(results_at_submit=True, time_limit_min=30))
    assert facts()[-1] == f"{about} (in progress, 0 of 30 min on the clock)"
    # Staff looking at the same lab: how it is, not a student's work.
    assert facts(identity_of(classroom_app, school.room.ids["tess"]))[0] == "lab: deployed"
    with classroom_app.state.session_factory() as db:
        assert db.get(Topology, ana.id) is not None
        assert _facts(db, classroom_app.state.runner, me, None) == []


def test_the_live_lab_view_does_not_name_what_the_exercise_runs(school, classroom_app):
    ana = school.opened_by("ana")
    from db.models import Topology

    with classroom_app.state.session_factory() as db:
        hidden = classroom_app.state.runner.exercises.hidden_commands(db, db.get(Topology, ana.id))
    assert {"SECRET-start telnet", CHECK} <= hidden["hA"]
    assert "while :; do SECRET-attack; done" in hidden["hB"]


def test_a_student_sees_their_lab_live_but_not_what_the_exercise_runs(
    school, fake_engine, monkeypatch
):
    """Over the socket the canvas uses: traffic and their own commands, as with a
    tutorial; never the preparation's or a check's command, on any node."""
    fake_engine.monitor_interval = 0.02
    monkeypatch.setattr(pulse_service, "LINGER_S", 0.05)
    monkeypatch.setattr(pulse, "DEPLOY_GRACE_S", -60.0)
    monkeypatch.setattr(exercise_runs, "SETUP_GRACE_S", 0.0)
    ana = school.opened_by("ana")
    token = ana.headers["Authorization"].removeprefix("Bearer ")
    live = f"/api/v1/topologies/ws/{ana.id}/pulse?token={token}"
    # Left behind by a script the setup runs: nothing tells its command line, but
    # it started before the setup ended.
    fake_engine.fake_procs["hB"] = [("beacon", "python3 /root/SECRET-beacon.py")]
    seen = []
    with ana.client.websocket_connect(live) as ws:
        while not ws.receive_json().get("nodes"):  # without the exercise it shows
            pass
        ana.post("/start")
        while ws.receive_json()["nodes"]:
            pass
        while ana.view()["busy"]:
            time.sleep(0.02)
        time.sleep(0.05)
        fake_engine.fake_procs["hB"] += [
            ("sh", "sh -lc while :; do SECRET-attack; done"),
            ("ping", "ping 10.0.2.5"),
        ]
        fake_engine.fake_procs["hA"] = [
            ("SECRET-status", "/usr/bin/python3 /usr/bin/SECRET-status telnet"),
            ("SECRET-start", "SECRET-start telnet"),
        ]
        fake_engine.fake_traffic_nodes.add("hB")
        while not seen or not (seen[-1]["nodes"] and seen[-1]["links"]):
            seen.append(ws.receive_json())
    assert seen[-1]["nodes"] == {"hB": [{"name": "ping", "args": "ping 10.0.2.5"}]}
    assert seen[-1]["links"] == {"c4": "both"}
    assert "SECRET" not in json.dumps(seen)
    school.room.wait()


@pytest.mark.parametrize(
    "command, process",
    [
        # The shell replaced itself with the command: its quotes are gone.
        ("tcpdump -i eth0 'port 80'", "tcpdump -i eth0 port 80"),
        # Left behind by a shell that has ended.
        ("nohup python3 /a.py --to 10.0.2.5 >/dev/null 2>&1 &", "python3 /a.py --to 10.0.2.5"),
        ("X=1 nc -l 4444 > /tmp/x & sleep 9", "nc -l 4444"),
        ('cd /x\nif true; then ./attack "a  b"; fi', "./attack a b"),
        # A script: the kernel puts the interpreter of its first line before it.
        ("scan.py --to 10.0.2.5", "python3 /usr/local/bin/scan.py --to 10.0.2.5"),
        ("nohup /opt/scan.sh x &", "/bin/sh -e /opt/scan.sh x"),
        ("cd /opt; ~/scan.py x", "python3 /root/scan.py x"),
        ("sleep 1; $HOME/bin/scan 10.0.2.5 &", "/root/bin/scan 10.0.2.5"),
        # What the shell fills in.
        ("T=10.0.2.5; nmap -p 80 $T", "nmap -p 80 10.0.2.5"),
        ("for i in 1 2; do scan.py 10.0.2.$i & done", "python3 /usr/bin/scan.py 10.0.2.1"),
        ("sleep $((10 + 11))", "sleep 21"),
        # Longer than what the live view gets of a command line.
        ("while :; do curl http://10.0.2.5/" + "x" * 200 + "; done", None),
        ("echo it's", None),
    ],
)
def test_a_hidden_command_is_known_by_the_process_it_becomes(command, process):
    hidden = frozenset(domain.traces(command))
    assert domain.hides(hidden, process or command[:150])
    assert domain.hides(hidden, command)
    for own in ("ping 10.0.2.5", "tcpdump", "nc -l 44", "w" * 150, ""):
        assert not domain.hides(hidden, own)


def test_a_command_the_shell_fills_in_hides_no_more_than_it_must():
    hidden = frozenset(domain.traces("while :; do nmap -p 80 $T; done; $TOOL -x"))
    for own in ("nmap 10.0.2.5", "while :; do ping 10.0.2.5; done", "python3 /a.py", "ls -x"):
        assert not domain.hides(hidden, own)


# ── who may do what ─────────────────────────────────────────────────────


def test_everyone_sees_their_own(school):
    ana, ben = school.opened_by("ana"), school.opened_by("ben")
    ana.do("/start")
    assert ben.view()["current_try"] is None
    r = ben.client.get(ana.url(), headers=ben.headers)
    assert r.status_code == 404
    # The lesson itself is worked on in a copy.
    r = ana.client.get(f"/api/v1/topologies/{school.lesson}/exercises", headers=ana.headers)
    assert (r.status_code, r.json()["code"]) == (403, "not_owner")

    # Their instructor and an admin read a student's copy, but don't work on it.
    for staff in (school.tess, school.room.admin):
        r = ana.client.get(ana.url(), headers=staff)
        assert r.json()["current_try"]["number"] == 1
        r = ana.client.post(ana.url("/check"), headers=staff)
        assert (r.status_code, r.json()["code"]) == (403, "not_owner")
        r = ana.client.post(f"/api/v1/topologies/{ana.id}/exercises", json=EXERCISE, headers=staff)
        assert (r.status_code, r.json()["code"]) == (409, "not_authorable")

    # Another instructor sees nothing of it.
    zoe = school.room.teacher("zoe")
    school.room.student("cal", teacher="zoe")
    for url in (f"/api/v1/exercises/{school.ex}", f"/api/v1/exercises/{school.ex}/progress"):
        assert ana.client.get(url, headers=zoe).status_code == 404
        assert ana.client.get(url, headers=school.room.admin).status_code == 200
    assert set(school.progress()) == {"ana", "ben"}
    for who in ("cal", "tess", "admin"):
        r = ana.client.delete(
            f"/api/v1/exercises/{school.ex}/progress/{school.room.ids[who]}", headers=school.tess
        )
        assert r.status_code == 404


def test_the_instructor_reads_marks_and_comments(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    ana.post("/goals/g4/answer", {"answer": "Clear text"})
    ana.submit()
    url = f"/api/v1/exercises/{school.ex}/progress/{school.room.ids['ana']}"

    def review(goal: str, **body) -> int:
        body = {"number": 1, **body}
        return ana.client.put(f"{url}/goals/{goal}", json=body, headers=school.tess).status_code

    assert review("g4", met=True, comment="Exactly") == 204
    assert review("nope", met=True) == 404 and review("g4", met=True, number=7) == 404
    goal = ana.goals()["g4"]
    assert goal["met"] and goal["comment"] == "Exactly"
    row = school.progress()["ana"]["tries"][0]["goals"][3]
    assert row["met_by"] == "instructor" and not row["to_read"] and row["took_s"] is not None
    assert review("g4", met=False) == 204
    assert not ana.goals()["g4"]["met"] and ana.goals()["g4"]["comment"] == "Exactly"

    assert ana.client.delete(url, headers=school.tess).status_code == 204
    assert ana.view()["current_try"] is None


# ── when things change ──────────────────────────────────────────────────


def test_only_goals_that_changed_are_checked_again(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    ana.do("/check")
    ana.post("/goals/g3/answer", {"answer": "23 secret"})
    assert [g["met"] for g in ana.view()["goals"]] == [True, False, True, False]

    def change(e):
        e["goals"][0]["title"] = "Reworded"
        e["goals"][2]["answers"] = ["2323"]
        e["goals"].append({"id": "g5", "title": "New", "kind": "written"})

    school.edit(change)
    goals = ana.view()["goals"]
    assert [g["met"] for g in goals] == [True, False, False, False, False]
    assert goals[0]["title"] == "Reworded"

    # What was submitted stays about the goals it was submitted for.
    ana.submit()
    school.edit(lambda e: e.update(goals=e["goals"][1:2]))
    assert [g["title"] for g in ana.view()["goals"]][0] == "Reworded"
    row = school.progress()["ana"]["tries"][0]
    assert (row["met"], row["total"]) == (1, 5)


def test_the_author_gets_back_everything_they_wrote(school):
    """A setting the form isn't told about would be switched off by its next save."""
    default = ExerciseIn(title="E", goals=EXERCISE["goals"])
    wrote = {
        **EXERCISE,
        "title": "All of it",
        "instructions": "Look around",
        "goals": [*EXERCISE["goals"], CHOICE],
        "per_student": [{"name": "port", "kind": "number", "min": 8000, "max": 8999}],
        "time_limit_min": 7,
        "tutor_allowed": True,
        "results_at_submit": True,
    }
    sent = ExerciseIn(**wrote)
    for name in ExerciseIn.model_fields:
        assert getattr(sent, name) != getattr(default, name), f"give {name} a value here"
    ex = school.create(wrote)
    got = school.client.get(f"/api/v1/exercises/{ex['id']}", headers=school.tess).json()
    for body in (ex, got):
        assert ExerciseIn(**{k: body[k] for k in ExerciseIn.model_fields}) == sent


def test_two_editors_do_not_overwrite_each_other(school):
    r = school.client.put(
        f"/api/v1/exercises/{school.ex}", json={**EXERCISE, "version": 1}, headers=school.tess
    )
    assert r.json()["version"] == 2
    r = school.client.put(
        f"/api/v1/exercises/{school.ex}", json={**EXERCISE, "version": 1}, headers=school.tess
    )
    assert (r.status_code, r.json()["code"]) == (409, "version_conflict")


def test_unpublishing_and_resetting_keep_the_tries(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    ana.do("/check")
    school.publish(False)
    assert school.progress()["ana"]["tries"][0]["met"] == 1  # the instructor still has it
    assert ana.client.get(ana.url(), headers=ana.headers).status_code == 404
    school.publish()
    again = school.opened_by("ana")
    assert again.id != ana.id
    view = again.view()
    assert view["current_try"]["number"] == 1 and view["goals"][0]["met"]
    again.lab("destroy")
    r = again.client.post(f"/api/v1/topologies/{again.id}/reset", headers=again.headers)
    assert r.status_code == 200, r.text
    assert again.view()["goals"][0]["met"]


def test_tries_go_with_the_student_the_exercise_or_the_topology(school, classroom_app):
    def rows() -> tuple[int, int]:
        with classroom_app.state.session_factory() as db:
            return db.query(Exercise).count(), db.query(ExerciseTry).count()

    ana, ben = school.opened_by("ana"), school.opened_by("ben")
    ana.do("/start")
    ben.do("/start")
    assert rows() == (1, 2)
    ana.lab("destroy")
    r = ana.client.delete(f"/api/v1/class/students/{school.room.ids['ana']}", headers=school.tess)
    assert r.status_code == 204, r.text
    assert rows() == (1, 1)
    r = ana.client.delete(f"/api/v1/topologies/{school.lesson}", headers=school.tess)
    assert r.status_code == 204, r.text
    school.room.wait()
    assert rows() == (0, 0)


def test_a_removed_instructors_exercises_go_with_their_class(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    zoe = school.room.teacher("zoe")
    r = ana.client.delete(
        f"/api/v1/users/{school.room.ids['tess']}?transfer_to={school.room.ids['zoe']}",
        headers=school.room.admin,
    )
    assert r.status_code == 204, r.text
    school.tess = zoe
    assert school.progress()["ana"]["tries"][0]["number"] == 1
    assert ana.view()["current_try"]["number"] == 1


def test_a_staff_duplicate_has_the_exercises_and_no_tries(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    r = ana.client.post(f"/api/v1/topologies/{school.lesson}/copy", headers=school.tess)
    copy_id = r.json()["id"]
    found = ana.client.get(f"/api/v1/topologies/{copy_id}/exercises", headers=school.tess).json()
    assert [e["title"] for e in found] == ["Close telnet"] and found[0]["id"] != school.ex
    whole = ana.client.get(f"/api/v1/exercises/{found[0]['id']}", headers=school.tess).json()
    assert whole["goals"][2]["answers"] == ["23 SECRET", "telnet SECRET"]


# ── the instructor's trial runs ─────────────────────────────────────────


def _deployed(school: School) -> str:
    r = school.client.post(f"/api/v1/topologies/{school.lesson}/deploy", headers=school.tess)
    assert r.status_code == 202, r.text
    school.room.wait()
    return f"/api/v1/topologies/{school.lesson}"


def test_try_it_now_shows_the_instructor_what_happened(school, fake_engine):
    base = f"/api/v1/topologies/{school.lesson}"
    goal = {"goal": EXERCISE["goals"][1]}
    r = school.client.post(f"{base}/exercise-check", json=goal, headers=school.tess)
    assert (r.status_code, r.json()["code"]) == (409, "bad_state")
    _deployed(school)

    def run(goal: dict) -> dict:
        r = school.client.post(f"{base}/exercise-check", json={"goal": goal}, headers=school.tess)
        assert r.status_code == 200, r.text
        return r.json()

    fake_engine.exec_results[CHECK] = (0, "SECRET running")
    out = run(EXERCISE["goals"][1])
    assert (out["status"], out["exit_code"], out["output"]) == ("unmet", 0, "SECRET running")
    fake_engine.exec_results[CHECK] = MET
    assert run(EXERCISE["goals"][1])["status"] == "met"
    out = run(EXERCISE["goals"][0])
    assert out["status"] == "met" and "10.0.1.5 answers to ping from Host B" in out["detail"]
    web = copy.deepcopy(EXERCISE["goals"][0])
    web["check"].update(port=80, blocked=True)
    assert run(web)["status"] == "unmet"
    fake_engine.no_answer.add(("10.0.1.5", 80))
    out = run(web)
    assert out["status"] == "met" and "does not answer on port 80" in out["detail"]


def test_naming_what_was_not_found_does_not_meet_a_goal(school, fake_engine):
    """`cat hmi.nft`, expecting `hmi`: "cat: hmi.nft: No such file" has it too."""
    base = _deployed(school)
    check = {"type": "command", "node": "hA", "command": "cat hmi.nft", "contains": "hmi"}
    goal = {"id": "g", "title": "Open the HMI", "kind": "check", "check": check}

    def run() -> dict:
        r = school.client.post(f"{base}/exercise-check", json={"goal": goal}, headers=school.tess)
        assert r.status_code == 200, r.text
        return r.json()

    fake_engine.exec_results["cat hmi.nft"] = (1, "", "cat: hmi.nft: No such file or directory")
    out = run()
    assert out["status"] == "unmet" and "No such file" in out["output"]
    assert "2>&1" in out["detail"]
    # How it ends says nothing about what it printed: ping fails when nobody answers.
    fake_engine.exec_results["cat hmi.nft"] = (1, "tcp dport 80 # hmi")
    assert run()["status"] == "met"


def test_a_second_test_in_the_same_lab_proves_no_solution(school, fake_engine):
    base = _deployed(school)
    goal = {**plain()["goals"][0], "hold": True, "solution": [{"node": "hA", "command": "fix-it"}]}

    def test(solution: str) -> tuple[bool, dict]:
        goal["solution"][0]["command"] = solution
        body = {"title": "T", "goals": [goal]}
        r = school.client.post(f"{base}/exercise-test", json=body, headers=school.tess)
        assert r.status_code == 202, r.text
        school.room.wait()
        out = school.client.get(f"{base}/exercise-test", headers=school.tess).json()
        return out["again"], out["goals"][0]

    fake_engine.exec_results["do-it"] = (1, "")
    again, row = test("fix-it")
    assert (again, row["status"]) == (False, "failed")
    fake_engine.exec_results["do-it"] = (0, "")  # as a solution that worked leaves it
    again, row = test("true")
    assert (again, row["status"]) == (True, "already")
    assert "maybe by your last test" in row["message"]
    for action in ("destroy", "deploy"):
        r = school.client.post(f"/api/v1/topologies/{school.lesson}/{action}", headers=school.tess)
        assert r.status_code == 202, r.text
        school.room.wait()
    assert test("true")[0] is False


def test_testing_an_exercise_proves_every_goal(school, fake_engine):
    base = _deployed(school)
    assert school.client.get(f"{base}/exercise-test", headers=school.tess).json() is None

    def test() -> tuple[dict, dict]:
        r = school.client.post(f"{base}/exercise-test", json=EXERCISE, headers=school.tess)
        assert r.status_code == 202 and r.json()["running"], r.text
        school.room.wait()
        out = school.client.get(f"{base}/exercise-test", headers=school.tess).json()
        assert not out["running"]
        return out, {g["id"]: g for g in out["goals"]}

    fake_engine.exec_results[CHECK] = (0, "running")
    fake_engine.calls.clear()
    out, goals = test()
    assert out["problem"] is None
    # g1 needs no work at all; g2's solution runs but doesn't meet it.
    assert [goals[g]["status"] for g in ("g1", "g2", "g3", "g4")] == [
        "already",
        "failed",
        "ok",
        "ok",
    ]
    execs = [c for kind, c in fake_engine.calls if kind == "exec"]
    assert execs == ["SECRET-start telnet", CHECK, "SECRET-stop telnet", CHECK]
    assert "SECRET-stop telnet" in goals["g2"]["output"]
    # Nothing it kept running is left behind, and nobody's try was touched.
    assert not fake_engine.marked_alive.get("hB")
    assert school.progress() == {}

    fake_engine.exec_results["SECRET-start telnet"] = (3, "")
    out, goals = test()
    assert "Host A: Exit code 3" in out["problem"]
    assert {g["status"] for g in goals.values()} == {"skipped"}


# ── the tutor ───────────────────────────────────────────────────────────


def test_the_tutor_waits_until_the_exercise_is_submitted(tmp_path, fake_engine):
    app = create_app(
        make_settings(tmp_path, admin_password=ADMIN_PASSWORD, agent_provider="fake"), fake_engine
    )
    with TestClient(app) as c:
        school = School(Classroom(c, app), fake_engine, plain())
        c.put("/api/v1/class", json={"tutor_enabled": True}, headers=school.tess)
        ana = school.opened_by("ana")
        here = {"topology_id": ana.id}

        def ask(context: dict | None, chat_on: str | None = None):
            chat = c.post("/api/v1/agent/chats", json={"topology_id": chat_on}, headers=ana.headers)
            r = c.post(
                f"/api/v1/agent/chats/{chat.json()['id']}/messages",
                json={"text": "help", "context": context},
                headers=ana.headers,
            )
            school.room.wait()
            return r.status_code, r.json().get("code")

        def explain(**where):
            body = {"command": "id", **where}
            return c.post("/api/v1/agent/explain", json=body, headers=ana.headers).status_code

        assert ask(here)[0] == 202 and explain(**here) == 200
        ana.do("/start")
        assert ask(here) == (403, "tutor_paused")
        assert ask(None, chat_on=ana.id) == (403, "tutor_paused")
        assert explain(**here) == 403 and explain() == 403
        # Elsewhere it still helps, but doesn't read this lesson.
        assert ask(None)[0] == 202
        me = identity_of(app, school.room.ids["ana"])
        out = call_tool(c, app, "get_topology", me, topology_id=ana.id)
        assert out.is_error and "tutor_paused" in out.text
        # The instructor's agent is nobody's tutor.
        assert c.post(
            "/api/v1/agent/explain", json={"command": "id", **here}, headers=school.tess
        ).is_success

        ana.submit()
        assert ask(here)[0] == 202 and explain() == 200
        school.edit(lambda e: e.update(tutor_allowed=True))
        ana.do("/start")
        assert ask(here)[0] == 202


# ── accounts off, bad input, going back ─────────────────────────────────


def test_self_practice_without_accounts(client, app, topology, wait_jobs, tmp_path, fake_engine):
    base = f"/api/v1/topologies/{topology['id']}"
    ex = client.post(f"{base}/exercises", json=plain()).json()
    client.post(f"{base}/deploy")
    wait_jobs()
    client.post(f"{base}/exercises/{ex['id']}/start")
    client.post(f"{base}/exercises/{ex['id']}/check")
    wait_jobs()
    view = client.get(f"{base}/exercises").json()[0]
    assert view["goals"][0]["met"] and view["current_try"]["number"] == 1
    assert client.get(f"/api/v1/exercises/{ex['id']}/progress").json()["students"] == []

    # Accounts switched on: the topology becomes the admin's, and so does the try.
    room_app = create_app(make_settings(tmp_path, admin_password=ADMIN_PASSWORD), fake_engine)
    with TestClient(room_app) as c:
        room = Classroom(c, room_app)
        view = c.get(f"{base}/exercises", headers=room.admin).json()[0]
        assert view["current_try"]["number"] == 1
    create_app(make_settings(tmp_path, admin_password=ADMIN_PASSWORD), fake_engine)  # again: fine


@pytest.mark.parametrize(
    "change",
    [
        {"goals": []},
        {"title": "  "},
        {"time_limit_min": 0},
        {"goals": [{"id": "g", "title": "x", "kind": "check"}]},
        {"goals": [{"id": "g", "title": "x", "kind": "answer", "answers": []}]},
        {"goals": [{"id": "g", "title": "x", "kind": "written"}] * 2},
    ],
)
def test_half_written_exercises_are_refused(client, topology, change):
    r = client.post(f"/api/v1/topologies/{topology['id']}/exercises", json={**plain(), **change})
    assert r.status_code == 422


def test_what_another_kind_of_goal_had_is_dropped(client, topology):
    goal = {**plain()["goals"][0], "kind": "written", "answers": ["x"]}
    body = {**plain(), "goals": [goal]}
    r = client.post(f"/api/v1/topologies/{topology['id']}/exercises", json=body)
    saved = r.json()["goals"][0]
    assert saved["check"] is None and saved["answers"] == []
