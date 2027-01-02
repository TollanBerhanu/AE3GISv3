"""Values that are different for each student: everything about a student's exercise, from
what they read to what their lab is checked for, is about theirs (fake engine)."""

from __future__ import annotations

import copy
import json

import pytest
from pydantic import ValidationError

from api.schemas import ExerciseIn
from db.models import Exercise, Topology
from domain import exercise_values as values
from services import exercises
from tests.agent_helpers import call_tool, identity_of
from tests.test_exercises import School

PORT = {"name": "port", "kind": "number", "min": 8000, "max": 8999}
FLAG = {"name": "flag", "kind": "code", "length": 12}
WHO = {"name": "who", "kind": "pick", "options": ["alpha", "bravo", "charlie"]}
OWN = {
    "title": "Your own port",
    "instructions": "Host A has to answer on port **{{port}}**. Ask {{nobody}}.".replace(
        "{{nobody}}", "{{.Names}}"
    ),
    "goals": [
        {
            "id": "g1",
            "title": "Host A answers on port {{port}}",
            "kind": "check",
            "check": {"type": "reach", "node": "hB", "to": "hA", "port": "{{port}}"},
            "hint": "Listen on {{port}}",
        },
        {"id": "g2", "title": "What is the flag?", "kind": "answer", "answers": ["{{flag}}"]},
        {
            "id": "g3",
            "title": "The flag is published",
            "kind": "check",
            "check": {
                "type": "command",
                "node": "hA",
                "command": "cat page",
                "contains": "{{flag}}",
            },
            "solution": [{"node": "hA", "command": "publish {{flag}}"}],
        },
    ],
    "setup": {
        "steps": [
            {"node": "hA", "command": "hide {{flag}}"},
            {"node": "hB", "command": "knock {{port}}", "keep": True},
        ]
    },
    "per_student": [PORT, FLAG],
}


@pytest.fixture
def school(classroom, fake_engine) -> School:
    return School(classroom, fake_engine, OWN)


def theirs(school: School) -> dict[str, dict]:
    """Every student's values as they are now."""
    with school.room.app.state.session_factory() as db:
        ex = db.get(Exercise, school.ex)
        return {
            name: exercises.values_of(db, ex.topology_id, ex.per_student, row["id"])
            for name, row in school.progress().items()
        }


# ── the pure part ───────────────────────────────────────────────────────


def of(person: str, *specs, secret="s", topology="t") -> dict:
    return values.values_for(list(specs), secret=secret, topology_id=topology, person=person)


def test_a_value_is_the_same_each_time_and_someone_elses_is_another():
    assert of("ana", PORT, FLAG) == of("ana", FLAG, PORT)
    for changed in (of("ben", FLAG), of("ana", FLAG, secret="x"), of("ana", FLAG, topology="x")):
        assert changed != of("ana", FLAG)


def test_every_kind_stays_in_its_bounds_and_uses_all_of_them():
    dice = {"name": "n", "kind": "number", "min": 1, "max": 6}
    people = [f"p{i}" for i in range(300)]
    assert {of(p, dice)["n"] for p in people} == set("123456")
    assert {of(p, WHO)["who"] for p in people} == set(WHO["options"])
    codes = {of(p, FLAG)["flag"] for p in people}
    assert len(codes) == 300 and {len(c) for c in codes} == {12}
    assert set("".join(codes)) == set(values.CODE_LETTERS)


def test_filling_in_leaves_everything_else_as_written():
    text = "{{port}} {{ port }} {port} {{other}} {{.Names}} ${x}"
    assert values.fill(text, {"port": "80"}) == "80 {{ port }} {port} {{other}} {{.Names}} ${x}"
    goal = {"choices": ["{{port}}", "80", "443"], "check": {"port": "{{port}}"}, "hold": True}
    assert values.fill_goal(goal, {"port": "80"}) == {
        "choices": ["80", "443"],  # still one thing to pick
        "check": {"port": 80},
        "hold": True,
    }
    assert goal["check"]["port"] == "{{port}}"  # the original is as it was


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"title": "Port {{port}}"}, "title is the same for everyone"),
        ({"instructions": "{{prot}}"}, "{{prot}} isn't one of"),
        ({"per_student": []}, "{{port}} isn't one of"),  # a port has to be a number
        ({"per_student": [PORT, FLAG, PORT]}, "same name"),
        ({"per_student": [{**WHO, "name": "port"}, FLAG]}, "is a port: make it a number"),
        ({"per_student": [{**PORT, "max": 70000}, FLAG]}, "from 1 to 65535"),
        ({"per_student": [{**PORT, "max": 8000}, FLAG]}, "above the lowest"),
        ({"per_student": [PORT, FLAG, {**WHO, "options": ["a", "a"]}]}, "two different"),
        ({"per_student": [PORT, FLAG, {**WHO, "options": ["a", "$(reboot)"]}]}, "match pattern"),
        ({"per_student": [PORT, FLAG, {**WHO, "name": "a b"}]}, "match pattern"),
    ],
)
def test_what_cannot_be_filled_in_is_refused(change, says):
    with pytest.raises(ValidationError) as why:
        ExerciseIn(**{**OWN, **change})
    assert says in str(why.value)


def test_without_values_braces_are_ordinary_text():
    goal = {"id": "g", "title": "Why {{x}}?", "kind": "written"}
    assert ExerciseIn(title="A {{title}}", goals=[goal]).goals[0].title == "Why {{x}}?"


# ── in a class ──────────────────────────────────────────────────────────


def test_each_student_reads_and_is_checked_for_their_own(school, fake_engine):
    ana, ben = school.opened_by("ana"), school.opened_by("ben")
    mine, other = theirs(school)["ana"], theirs(school)["ben"]
    assert mine["flag"] != other["flag"] and mine["port"] != other["port"]

    view = ana.view()
    assert view["instructions"] == (
        f"Host A has to answer on port **{mine['port']}**. Ask {{{{.Names}}}}."
    )
    assert view["goals"][0]["title"] == f"Host A answers on port {mine['port']}"
    # Nothing says that there are values, and the flag is theirs to find.
    assert mine["flag"] not in json.dumps(view) and "per_student" not in json.dumps(view)

    for who, own in ((ana, mine), (ben, other)):
        fake_engine.calls.clear()
        fake_engine.detached.clear()
        who.do("/start")
        assert ("exec", f"hide {own['flag']}") in fake_engine.calls
        assert f"knock {own['port']}" in json.dumps(fake_engine.detached)

    fake_engine.no_answer.add(("10.0.1.5", int(mine["port"])))  # only ana's port is closed
    fake_engine.exec_results["cat page"] = (0, f"here: {mine['flag']}")
    for who in (ana, ben):
        who.do("/check")
    assert [g["met"] for g in ana.view()["goals"]] == [False, False, True]
    assert [g["met"] for g in ben.view()["goals"]] == [True, False, False]

    ana.post("/goals/g2/answer", {"answer": other["flag"]})  # passed on
    assert not ana.goals()["g2"]["met"]
    ana.post("/goals/g2/answer", {"answer": mine["flag"]})
    assert ana.goals()["g2"]["met"]
    ana.post("/goals/g1/hint")
    assert ana.goals()["g1"]["hint"] == f"Listen on {mine['port']}"


def test_the_instructor_sees_whose_values_are_whose_before_and_after_submit(school, fake_engine):
    ana = school.opened_by("ana")
    mine = theirs(school)["ana"]
    ana.do("/start")
    ana.post("/goals/g2/answer", {"answer": mine["flag"]})

    def seen() -> dict:
        row = school.progress()["ana"]["tries"][0]
        assert row["values"] == mine
        assert row["goals"][0]["title"] == f"Host A answers on port {mine['port']}"
        return {g["id"]: g["met"] for g in row["goals"]}

    assert seen()["g2"]
    live = school.client.get("/api/v1/class/live", headers=school.tess).json()
    assert str(live).count("{{") == 0
    fake_engine.exec_results["cat page"] = (0, mine["flag"])
    ana.submit()
    assert seen() == {"g1": True, "g2": True, "g3": True}
    # Another range gives everyone another number; what was handed in stays as it was.
    school.edit(lambda e: e["per_student"][0].update(min=100, max=199))
    assert 100 <= int(theirs(school)["ana"]["port"]) <= 199
    assert seen() == {"g1": True, "g2": True, "g3": True}
    assert ana.view()["goals"][0]["title"] == f"Host A answers on port {mine['port']}"
    # Starting over is with the new one.
    ana.do("/start")
    assert ana.view()["goals"][0]["title"].split()[-1] == theirs(school)["ana"]["port"]


def test_who_is_working_keeps_the_values_that_are_in_their_lab(school, fake_engine):
    ana = school.opened_by("ana")
    was = theirs(school)["ana"]
    ana.do("/start")
    ana.post("/goals/g2/answer", {"answer": was["flag"]})
    version = ana.view()["version"]
    ben = school.opened_by("ben")  # hasn't started

    def working() -> int:
        url = f"/api/v1/exercises/{school.ex}"
        return school.client.get(url, headers=school.tess).json()["working"]

    assert working() == 1

    def change(e):
        e["per_student"][0].update(min=100, max=199)
        e["per_student"][1].update(length=8)
        e["per_student"].append({"name": "extra", "kind": "number", "min": 1, "max": 9})
        e["instructions"] += " Extra: {{extra}}"

    school.edit(change)
    now = theirs(school)["ana"]
    assert now["port"] != was["port"] and now["flag"] != was["flag"]
    view = ana.view()
    assert view["version"] > version
    assert view["goals"][0]["title"] == f"Host A answers on port {was['port']}"
    assert view["instructions"].endswith(f"Extra: {now['extra']}")  # a new one they get at once
    assert ana.goals()["g2"]["met"]
    row = school.progress()["ana"]["tries"][0]
    assert row["values"] == {**was, "extra": now["extra"]} and row["met"] == 1
    # A fresh lab is prepared for the try they are in, not for the next one.
    ana.lab("destroy")
    ana.deploy()
    fake_engine.calls.clear()
    ana.do("/start")
    assert ("exec", f"hide {was['flag']}") in fake_engine.calls
    fake_engine.exec_results["cat page"] = (0, was["flag"])
    assert [g["met"] for g in ana.do("/check")["goals"]] == [True, True, True]
    ana.submit()
    assert working() == 0
    assert ben.view()["instructions"].endswith(theirs(school)["ben"]["extra"])
    # The next one is with the new values, in the lab as in the words.
    fake_engine.calls.clear()
    ana.do("/start")
    assert ("exec", f"hide {now['flag']}") in fake_engine.calls
    assert ana.view()["goals"][0]["title"] == f"Host A answers on port {now['port']}"


def test_a_value_that_became_something_else_is_replaced(school):
    """A code can't be a port: the goal could never be checked."""
    ana = school.opened_by("ana")
    was = theirs(school)["ana"]
    ana.do("/start")
    number = {"name": "flag", "kind": "number", "min": 8000, "max": 8999}

    def change(e):
        e["per_student"] = [PORT, number]
        e["goals"][0]["check"]["port"] = "{{flag}}"

    school.edit(change)
    now = theirs(school)["ana"]
    row = school.progress()["ana"]["tries"][0]
    assert row["values"] == {"port": was["port"], "flag": now["flag"]} and now["flag"].isdigit()
    outcome = ana.do("/check")["goals"][0]
    assert outcome["problem"] is None


def test_what_goes_on_fitting():
    port = {"kind": "number", "min": 1, "max": 65535}
    assert [values.still_fits(port, v) for v in ("80", "70000", "k7m")] == [True, False, False]
    assert values.still_fits({"kind": "number", "min": 1, "max": 99999}, "70000")
    assert values.still_fits({"kind": "pick", "options": ["a"]}, "b")


def test_an_instructor_marks_a_goal_of_a_try_in_progress(school):
    """It counts for the goal as it is for that student."""
    ana = school.opened_by("ana")
    ana.do("/start")
    uid = school.progress()["ana"]["id"]
    r = school.client.put(
        f"/api/v1/exercises/{school.ex}/progress/{uid}/goals/g2",
        json={"number": 1, "met": True},
        headers=school.tess,
    )
    assert r.status_code == 204, r.text
    assert ana.goals()["g2"]["met"]


def test_the_author_tries_it_with_values_of_their_own(school, fake_engine):
    """The same in "Try it now", in the test and when they work on it themselves."""
    c = school.client
    here = f"/api/v1/topologies/{school.lesson}"
    c.post(f"{here}/deploy", headers=school.tess)
    school.room.wait()
    mine = c.get(f"{here}/exercises/{school.ex}", headers=school.tess).json()
    port = mine["goals"][0]["title"].split()[-1]
    assert port.isdigit()

    fake_engine.no_answer.add(("10.0.1.5", int(port)))
    body = {"goal": OWN["goals"][0], "per_student": OWN["per_student"]}
    r = c.post(f"{here}/exercise-check", json=body, headers=school.tess)
    assert r.status_code == 200 and r.json()["status"] == "unmet"
    r = c.post(f"{here}/exercise-check", json={"goal": OWN["goals"][0]}, headers=school.tess)
    assert r.status_code == 422 and "{{port}}" in r.json()["detail"]

    fake_engine.no_answer.clear()
    fake_engine.calls.clear()
    c.post(f"{here}/exercise-test", json=OWN, headers=school.tess)
    school.room.wait()
    ran = [what for kind, what in fake_engine.calls if kind == "exec"]
    flag = next(x for x in ran if x.startswith("hide ")).split()[1]
    assert f"publish {flag}" in ran and "{{" not in str(ran)
    test = c.get(f"{here}/exercise-test", headers=school.tess).json()
    assert f"publish {flag}" in test["goals"][2]["output"]

    # In the middle of their own try, a test goes on asking what the try asks.
    assert c.post(f"{here}/exercises/{school.ex}/start", headers=school.tess).status_code == 200
    school.room.wait()
    changed = copy.deepcopy(OWN)
    changed["per_student"][1]["length"] = 10
    fake_engine.calls.clear()
    c.post(f"{here}/exercise-test", json=changed, headers=school.tess)
    school.room.wait()
    assert ("exec", f"hide {flag}") in fake_engine.calls


def test_a_copy_of_the_topology_has_other_values(school):
    c = school.client
    copied = c.post(f"/api/v1/topologies/{school.lesson}/copy", headers=school.tess).json()["id"]
    (ex,) = c.get(f"/api/v1/topologies/{copied}/exercises", headers=school.tess).json()
    (was,) = c.get(f"/api/v1/topologies/{school.lesson}/exercises", headers=school.tess).json()
    assert ex["title"] == was["title"] and "{{port}}" not in ex["instructions"]
    detail = c.get(f"/api/v1/exercises/{ex['id']}", headers=school.tess).json()
    assert [v["name"] for v in detail["per_student"]] == ["port", "flag"]
    assert "{{port}}" in detail["instructions"]


def test_the_live_view_hides_what_was_really_run(school):
    ana = school.opened_by("ana")
    mine = theirs(school)["ana"]
    app = school.room.app
    with app.state.session_factory() as db:
        topo = db.get(Topology, ana.id)
        hidden = app.state.runner.exercises.hidden_commands(db, topo)
    assert f"hide {mine['flag']}" in hidden["hA"] and f"knock {mine['port']}" in hidden["hB"]


def test_the_tutor_reads_what_the_student_reads(school):
    ana = school.opened_by("ana")
    mine = theirs(school)["ana"]
    me = school.client.get("/api/v1/auth/me", headers=ana.headers).json()["user"]
    who = identity_of(school.room.app, me["id"])
    r = call_tool(school.client, school.room.app, "get_exercises", who, topology_id=ana.id)
    assert f"port {mine['port']}" in r.text and mine["flag"] not in r.text
