"""An AI student tries an exercise in a lab of its own: what it can see and do, what its
author gets to read, and that nothing of it stays behind (fake engine, scripted model)."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from db.models import Exercise, ExerciseTry, Topology
from engine.fake import FakeEngine
from main import create_app
from services.agent.llm import ProviderError, Turn
from services.agent.llm.fake import FakeProvider, call, reply
from tests.conftest import ADMIN_PASSWORD, Classroom, make_settings
from tests.test_exercises import CHECK, EXERCISE, MET, School, plain


@pytest.fixture(autouse=True)
def _fresh_script():
    FakeProvider.reset()
    yield
    FakeProvider.reset()


def _school(tmp_path: Path, engine: FakeEngine, exercise: dict | None = None, **settings):
    settings = {"admin_password": ADMIN_PASSWORD, "agent_provider": "fake", **settings}
    app = create_app(make_settings(tmp_path, **settings), engine)
    return app, exercise


@pytest.fixture
def school(tmp_path: Path, fake_engine: FakeEngine):
    app, _ = _school(tmp_path, fake_engine)
    with TestClient(app) as c:
        yield School(Classroom(c, app), fake_engine)


def url(school: School, path: str = "") -> str:
    return f"/api/v1/exercises/{school.ex}/ai-try{path}"


def start(school: School, status: int = 202, headers: dict | None = None) -> dict:
    r = school.client.post(url(school), headers=headers or school.tess)
    assert r.status_code == status, r.text
    return r.json()


def report(school: School) -> dict | None:
    r = school.client.get(url(school), headers=school.tess)
    assert r.status_code == 200, r.text
    return r.json()


def tried(school: School, *script) -> dict:
    """Let it work through ``script`` and read its report."""
    FakeProvider.script.extend(script)
    start(school)
    school.room.wait()
    out = report(school)
    assert out is not None and not out["running"], out
    return out


def told() -> str:
    """Everything the model was ever given."""
    return json.dumps(
        [
            [c["system"], [[m.role, m.content] for m in c["history"]], c["tools"]]
            for c in FakeProvider.calls
        ]
    )


def finish(**remarks: str) -> Turn:
    goals = [
        {"goal": int(k[1:]), "verdict": v.split(":")[0], "note": v.partition(":")[2]}
        for k, v in remarks.items()
    ]
    return reply("", call("finish", overall="It can be done.", goals=goals))


def nothing_left(school: School) -> None:
    with school.room.app.state.session_factory() as db:
        assert [t.name for t in db.query(Topology)] == ["Lesson"]
        assert [e.id for e in db.query(Exercise)] == [school.ex]
        assert db.query(ExerciseTry).count() == 0
    assert not school.engine.labs


def test_it_works_like_a_student_and_reports(school, fake_engine):
    fake_engine.exec_results[CHECK] = (0, "telnetd: running")
    fake_engine.exec_results["ps"] = (0, "1 telnetd\n")

    def close_it(_):
        fake_engine.exec_results[CHECK] = MET
        return reply(
            "Telnet is on.", call("run_command", device="Host A", command="stop", keep_running=True)
        )

    out = tried(
        school,
        reply("Looking around.", call("run_command", device="[hA]", command="ps")),
        reply("", call("check_my_work")),
        close_it,
        reply("", call("check_my_work"), call("open_hint", goal=3)),
        reply("", call("answer", goal=3, answer="22"), call("answer", goal=3, answer="23 secret")),
        reply("", call("answer", goal=4, answer="It is not encrypted.")),
        finish(
            g1="clear", g2="unclear:“off” could mean stopped or removed", g3="clear", g4="clear"
        ),
    )
    assert (out["ended"], out["problem"], out["stage"]) == ("finished", None, "done")
    assert (out["met"], out["total"], out["overall"]) == (3, 4, "It can be done.")
    g1, g2, g3, g4 = out["goals"]
    assert g1["met"] and g2["met"] and (g2["verdict"], g2["tries"]) == ("unclear", 2)
    assert g2["note"] == "“off” could mean stopped or removed"
    assert (g3["met"], g3["hint"], g3["tries"], g3["answer"]) == (True, True, 2, "23 secret")
    assert (g4["met"], g4["answer"]) == (False, "It is not encrypted.")
    steps = [(s["kind"], s["where"], s["text"], s["ok"]) for s in out["steps"]]
    assert ("say", "", "Looking around.", None) in steps
    assert ("command", "Host A", "ps", True) in steps and (
        "command",
        "Host A",
        "stop",
        True,
    ) in steps
    assert ("check", "", "1 of 4 goals met", False) in steps
    assert ("answer", "Which port was it?", "22", False) in steps
    assert next(s for s in out["steps"] if s["text"] == "ps")["output"] == "1 telnetd\n"
    assert out["model"] and out["exercise_version"] == 1 and out["finished_at"]
    nothing_left(school)


def test_it_never_sees_what_a_student_does_not(school, fake_engine):
    fake_engine.exec_results[CHECK] = (0, "telnetd: running")
    tried(
        school,
        reply("", call("check_my_work"), call("answer", goal=3, answer="22")),
        reply("", call("open_hint", goal=2), call("answer", goal=1, answer="done")),
        finish(g1="clear"),
    )
    seen = told()
    assert "Telnet is off" in seen and "has no hint" in seen
    assert "has a hint (open_hint)" in seen
    # Its first goal is met by then, which earns the explanation a student sees as well.
    assert "SECRET" not in seen.replace("SECRET why one", "")


def test_a_hint_is_for_who_tried(school, fake_engine):
    fake_engine.unreachable.add("hB")
    hint = lambda: reply("", call("open_hint", goal=1))  # noqa: E731
    out = tried(
        school,
        hint(),
        reply("", call("check_my_work")),
        hint(),
        reply("", call("answer", goal=4, answer="No encryption")),
        reply("", call("check_my_work")),
        finish(g1="stuck:how?"),
    )
    results = [c["history"][-1].content["results"][0]["text"] for c in FakeProvider.calls[1:]]
    assert "not_tried" in results[0] and results[2] == "SECRET hint one"
    # A written answer reads as what it is: the instructor's, not a goal missed.
    assert "4. Why is telnet a bad idea? (written) [answered]" in results[4]
    assert out["goals"][0]["hint"] and [s["kind"] for s in out["steps"]].count("hint") == 1


def test_choices_are_shown_and_one_of_them_is_the_answer(tmp_path, fake_engine):
    goal = {
        "id": "g",
        "title": "Which is safer?",
        "kind": "choice",
        "choices": ["Telnet", "SSH"],
        "answers": ["SSH"],
    }
    app, _ = _school(tmp_path, fake_engine)
    with TestClient(app) as c:
        school = School(Classroom(c, app), fake_engine, {"title": "Pick", "goals": [goal]})
        out = tried(
            school,
            reply("", call("answer", goal=1, answer="FTP")),
            reply("", call("answer", goal=1, answer="SSH")),
            finish(g1="clear"),
        )
    assert "pick one: Telnet | SSH" in FakeProvider.calls[0]["history"][0].content["text"]
    assert "not_a_choice" in told()
    assert out["met"] == 1


def test_results_at_submit_stay_sealed_until_it_hands_in(tmp_path, fake_engine):
    sealed = {**copy.deepcopy(EXERCISE), "results_at_submit": True}
    fake_engine.exec_results[CHECK] = MET
    app, _ = _school(tmp_path, fake_engine)
    with TestClient(app) as c:
        school = School(Classroom(c, app), fake_engine, sealed)
        out = tried(
            school,
            reply("", call("answer", goal=3, answer="23 secret"), call("check_my_work")),
            finish(g3="clear"),
        )
    results = FakeProvider.calls[1]["history"][-1].content["results"]
    assert results[0]["text"] == "Saved." and "results_at_submit" in results[1]["text"]
    assert "shows once it is handed in" in told()
    assert out["met"] == 3
    assert next(s for s in out["steps"] if s["kind"] == "answer")["ok"] is None


def test_it_ends_whatever_the_model_does(tmp_path, fake_engine):
    look = reply("", call("run_command", device="hA", command="ls"))
    app, _ = _school(tmp_path, fake_engine, agent_max_steps=2)
    with TestClient(app) as c:
        school = School(Classroom(c, app), fake_engine, plain())
        # Out of steps: one more turn, for the report.
        out = tried(school, look, look, finish(g1="stuck:ran out of time"))
        assert (out["ended"], out["goals"][0]["verdict"]) == ("limit", "stuck")
        assert "Time is up" in told()
        out = tried(school, look, look, look)
        assert (out["ended"], out["goals"][0]["verdict"], out["overall"]) == ("limit", None, "")
        # It only talks: told once that this does nothing, then it is over.
        out = tried(school, reply("I am done."), reply("Really."))
        assert out["ended"] == "silent" and out["goals"][0]["tries"] == 1

        declined = Turn(text="", tool_calls=[], stop_reason="refusal", refusal="not this")
        out = tried(school, look, declined)
        assert out["ended"] == "problem" and "declined" in out["problem"]
        # What it did until then stays readable.
        assert out["steps"][0]["text"] == "ls" and len(out["goals"]) == 1

        def down(_):
            raise ProviderError("The model server does not answer")

        out = tried(school, down)
        assert (out["ended"], out["problem"]) == ("problem", "The model server does not answer")
        nothing_left(school)


def test_a_lab_that_cannot_be_set_up_is_the_report(school, fake_engine):
    fake_engine.exec_results["SECRET-start telnet"] = (1, "SECRET no such thing")
    out = tried(school)
    assert out["ended"] == "problem" and "SECRET" not in out["problem"]
    assert not FakeProvider.calls
    nothing_left(school)
    fake_engine.fail_deploy = True
    out = tried(school)
    assert out["ended"] == "problem" and "couldn't be deployed" in out["problem"]
    nothing_left(school)


def test_stopping_it(school, fake_engine):
    FakeProvider.delay = 30
    assert start(school)["running"]
    # A second click joins it.
    assert start(school)["running"]
    end = time.monotonic() + 10
    while not FakeProvider.calls and time.monotonic() < end:
        time.sleep(0.02)
    assert report(school)["stage"] == "work"
    # Its lab is up, and in nobody's list.
    assert len(school.engine.labs) == 1
    for who in (school.tess, school.room.admin):
        r = school.client.get("/api/v1/topologies", headers=who)
        assert "AI student" not in r.text
    r = school.client.post(url(school, "/stop"), headers=school.tess)
    assert r.status_code == 200
    school.room.wait()
    out = report(school)
    assert (out["ended"], out["running"], len(out["goals"])) == ("stopped", False, 4)
    nothing_left(school)


def test_who_may_and_what_others_see(school, fake_engine):
    ana = school.opened_by("ana")
    for who in (ana.headers, school.room.teacher("uma")):
        for method, path in (("POST", ""), ("GET", ""), ("POST", "/stop")):
            r = school.client.request(method, url(school, path), headers=who)
            assert r.status_code in (403, 404), r.text
    assert report(school) is None

    before = ana.view()
    start(school)
    school.room.wait()
    assert (report(school)["ended"], report(school)["outdated"]) == ("finished", False)
    assert ana.view()["goals"] == before["goals"]
    # An edit afterwards shows that the report is about an older exercise.
    school.edit(lambda e: e.update(title="Close telnet now"))
    detail = school.client.get(f"/api/v1/exercises/{school.ex}", headers=school.tess).json()
    assert detail["version"] == 2 and report(school)["exercise_version"] == 1
    assert report(school)["outdated"]
    assert "ai_try" not in json.dumps(detail)


def test_it_needs_a_model(classroom, fake_engine):
    school = School(classroom, fake_engine)
    assert start(school, 409)["code"] == "agent_off"
