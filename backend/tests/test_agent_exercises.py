"""The agent writes exercises for their author: read one whole, draft it into the form,
prove it in the lab. Never saved by it, and never for a student."""

from __future__ import annotations

import copy
import json

import pytest

from services.agent.prompts import context_note
from services.agent.tools import tools_for
from tests.agent_helpers import call_tool, identity_of
from tests.test_exercises import CHECK, EXERCISE, MET, School, plain

TOOLS = {"read_exercise", "draft_exercise", "test_exercise"}


@pytest.fixture
def school(classroom, fake_engine) -> School:
    return School(classroom, fake_engine)


def caller(school: School, headers: dict):
    me = school.client.get("/api/v1/auth/me", headers=headers).json()["user"]
    return identity_of(school.room.app, me["id"])


def use(school: School, name: str, headers: dict | None = None, **args):
    who = caller(school, headers or school.tess)
    return call_tool(school.client, school.room.app, name, who, **args)


def test_only_staff_have_them(school):
    ana = school.opened_by("ana", deploy=False)
    student, tess = caller(school, ana.headers), caller(school, school.tess)
    assert not TOOLS & {t.name for t in tools_for(student, "tutor")}
    assert TOOLS <= {t.name for t in tools_for(tess, "full")}
    # The form is in a browser.
    assert TOOLS - {t.name for t in tools_for(tess, "full", surface="mcp")} == {"draft_exercise"}


def test_reading_one_whole_is_for_its_author(school):
    r = use(school, "read_exercise", exercise_id=school.ex)
    assert not r.is_error and "SECRET-stop telnet" in r.text and '"23 SECRET"' in r.text
    ana = school.opened_by("ana", deploy=False)
    for headers in (ana.headers, school.room.teacher("uma")):
        r = use(school, "read_exercise", headers, exercise_id=school.ex)
        assert r.is_error and "SECRET" not in r.text


def test_reading_one_brings_what_an_ai_student_found(school):
    from db.models import Exercise

    with school.room.app.state.session_factory() as db:
        db.get(Exercise, school.ex).ai_try = {
            "ended": "finished",
            "met": 1,
            "total": 2,
            "exercise_version": 1,
            "problem": None,
            "overall": "Say which port.",
            "goals": [
                {"title": "Telnet is off", "met": False, "hint": True}
                | {"verdict": "unclear", "note": "“off” could mean removed"}
            ],
        }
        db.commit()
    text = use(school, "read_exercise", exercise_id=school.ex).text
    assert "met 1 of 2 goals, on version 1" in text and "Say which port." in text
    assert "Telnet is off (not met, unclear, opened the hint) “off” could mean removed" in text


def test_a_draft_goes_into_the_form_and_nowhere_else(school):
    r = use(school, "draft_exercise", topology_id=school.lesson, exercise=plain())
    assert not r.is_error, r.text
    assert "not saved" in r.text and "nothing proves it: Do it" in r.text
    (action,) = r.ui
    assert action["type"] == "draft_exercise" and action["topology_id"] == school.lesson
    assert action["exercise_id"] is None and action["exercise"]["goals"][0]["id"] == "g"
    url = f"/api/v1/topologies/{school.lesson}/exercises"
    listed = school.client.get(url, headers=school.tess).json()
    assert [e["id"] for e in listed] == [school.ex]

    # A new version of one: on the version it was read at, which saving then checks.
    r = use(school, "draft_exercise", exercise_id=school.ex, exercise=plain())
    assert (r.ui[0]["exercise_id"], r.ui[0]["version"]) == (school.ex, 1)
    detail = school.client.get(f"/api/v1/exercises/{school.ex}", headers=school.tess).json()
    assert detail["title"] == EXERCISE["title"] and detail["version"] == 1


def test_a_draft_of_what_is_there_already_is_refused(school):
    again = {**plain(), "title": EXERCISE["title"].upper()}
    r = use(school, "draft_exercise", topology_id=school.lesson, exercise=again)
    assert r.is_error and not r.ui and f"[{school.ex}]" in r.text
    assert "on something its exercises don't cover yet" in r.text
    r = use(school, "draft_exercise", exercise_id=school.ex, exercise=again)
    assert not r.is_error


def test_a_draft_that_could_not_work_is_refused(school):
    wrong = copy.deepcopy(plain())
    wrong["goals"][0]["check"]["node"] = "Host A"
    r = use(school, "draft_exercise", topology_id=school.lesson, exercise=wrong)
    assert r.is_error and not r.ui and "Host A [hA]" in r.text
    wrong["goals"][0] = {"id": "g", "title": "Pick", "kind": "choice", "choices": ["a", "b"]}
    r = use(school, "draft_exercise", topology_id=school.lesson, exercise=wrong)
    assert r.is_error and "accepted answer" in r.text
    # Not on a student's copy, whose exercises are the lesson's.
    ana = school.opened_by("ana", deploy=False)
    r = use(school, "draft_exercise", topology_id=ana.id, exercise=plain())
    assert r.is_error and "not_authorable" in r.text


def test_proving_a_draft_in_the_lab(school, fake_engine):
    r = use(school, "test_exercise", topology_id=school.lesson, exercise=EXERCISE)
    assert r.is_error and "bad_state" in r.text
    deploy = f"/api/v1/topologies/{school.lesson}/deploy"
    assert school.client.post(deploy, headers=school.tess).status_code == 202
    school.room.wait()

    fake_engine.exec_results[CHECK] = (0, "telnetd: running")
    r = use(school, "test_exercise", topology_id=school.lesson, exercise=EXERCISE)
    assert not r.is_error and r.data == {"ok": False}
    assert "Telnet is off: failed" in r.text and "telnetd: running" in r.text

    fake_engine.exec_results[CHECK] = MET
    r = use(school, "test_exercise", topology_id=school.lesson, exercise=plain())
    assert "already" in r.text and "deploy it afresh" in r.text
    url = f"/api/v1/topologies/{school.lesson}/exercises"
    assert len(school.client.get(url, headers=school.tess).json()) == 1


def test_the_agent_hears_what_is_in_the_form():
    note = context_note(
        {
            "topology_id": "t1",
            "topology_name": "Lab",
            "exercise": {"id": "e1", "title": "Close telnet", "draft": {"title": "Close it"}},
        },
        username="tess",
        role="instructor",
    )
    assert "in the user's form, not saved: Close telnet [e1]" in note
    form = note.split("<exercise_form>\n")[1].split("\n</exercise_form>")[0]
    assert json.loads(form) == {"title": "Close it"}
    note = context_note(
        {"topology_id": "t1", "exercise": {"id": "e1", "title": "Close telnet"}},
        username="tess",
        role="instructor",
    )
    assert "exercise open: Close telnet [e1]" in note and "form" not in note
