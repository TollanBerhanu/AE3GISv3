"""The shipped presets: valid as they are, and their answers never reach a student."""

from __future__ import annotations

import json

import pytest

from api.schemas import ExerciseIn
from config import BASE_DIR
from domain.topology import find_container
from services.presets import PRESETS_DIR

V1 = "/api/v1"
FILES = sorted(PRESETS_DIR.glob("*.json"))
WITH_EXERCISES = [f for f in FILES if json.loads(f.read_text()).get("exercises")]


def _nodes_of(ex: ExerciseIn) -> set[str]:
    used = {s.node for s in ex.setup.steps}
    for t in ex.setup.traffic:
        used |= {*t.senders, *t.receivers}
    for g in ex.goals:
        used |= {s.node for s in g.solution}
        if g.check:
            used |= {g.check.node, *([g.check.to] if g.check.type == "reach" else [])}
    return used


@pytest.mark.parametrize("path", WITH_EXERCISES, ids=lambda p: p.stem)
def test_an_exercise_is_whole_and_names_devices_that_exist(path):
    preset = json.loads(path.read_text())
    for raw in preset["exercises"]:
        ex = ExerciseIn(**raw)
        missing = {n for n in _nodes_of(ex) if not find_container(preset["topology"], n)}
        assert not missing
        # What a student has to do in the lab comes with the way to do it, or is
        # there from the start and mustn't be broken.
        for g in ex.goals:
            assert g.kind != "check" or g.solution or g.hold, g.title


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_a_tutorial_names_devices_that_exist(path):
    topology = json.loads(path.read_text())["topology"]
    for tutorial in topology.get("tutorials", []):
        for cell in tutorial["cells"]:
            if cell["kind"] == "command":
                assert find_container(topology, cell["containerId"]), cell["id"]


def _secrets(preset: dict) -> list[str]:
    goals = [g for ex in preset["exercises"] for g in ex["goals"]]
    found = [g["hint"] for g in goals if g.get("hint")]
    found += [s["command"] for g in goals for s in g.get("solution", [])]
    # A tutorial of the same preset may show a command too; those are for students.
    public = json.dumps(preset["topology"])
    return [s for s in found if json.dumps(s)[1:-1] not in public]


@pytest.mark.parametrize("path", WITH_EXERCISES, ids=lambda p: p.stem)
def test_staff_get_the_exercises_and_students_never_do(classroom, path):
    c, tess = classroom.client, classroom.teacher("tess")
    ana = classroom.student("ana", teacher="tess")
    preset = json.loads(path.read_text())

    def listed(headers):
        rows = c.get(f"{V1}/presets", headers=headers).json()["presets"]
        return next(p for p in rows if p["id"] == path.stem)

    def loaded(headers):
        r = c.post(f"{V1}/presets/{path.stem}/load", headers=headers)
        assert r.status_code == 201, r.text
        exercises = c.get(f"{V1}/topologies/{r.json()['id']}/exercises", headers=headers)
        return r, exercises

    count = len(preset["exercises"])
    assert listed(tess)["exercise_count"] == count
    assert listed(tess)["tutorial_count"] == len(preset["topology"].get("tutorials", []))
    _, exercises = loaded(tess)
    assert [e["title"] for e in exercises.json()] == [e["title"] for e in preset["exercises"]]

    assert listed(ana)["exercise_count"] == 0 and listed(ana)["guide_url"] is None
    record, exercises = loaded(ana)
    assert exercises.json() == []
    seen = (
        record.text
        + c.get(f"{V1}/presets/{path.stem}", headers=ana).text
        + c.get(f"{V1}/presets", headers=ana).text
    )
    for secret in _secrets(preset):
        assert json.dumps(secret)[1:-1] not in seen


def test_a_preset_made_into_a_lesson_can_be_worked_on(classroom):
    c, tess = classroom.client, classroom.teacher("tess")
    ana = classroom.student("ana", teacher="tess")
    lesson = c.post(f"{V1}/presets/two-subnet-demo/load", headers=tess).json()["id"]
    c.put(f"{V1}/topologies/{lesson}/published", json={"published": True}, headers=tess)
    copy = c.post(f"{V1}/topologies/{lesson}/copy", headers=ana).json()["id"]
    (ex,) = c.get(f"{V1}/topologies/{copy}/exercises", headers=ana).json()
    assert ex["title"] == "Share a page across two subnets" and ex["has_setup"]
    assert all(g["hint"] is None for g in ex["goals"])


def test_a_beginner_learns_how_from_the_hints_and_not_what(client):
    (exercise,) = json.loads((PRESETS_DIR / "two-subnet-demo.json").read_text())["exercises"]
    hints = {g["id"]: g.get("hint", "") for g in exercise["goals"]}
    assert "echo" in hints["hello"] and "ls /srv" in hints["code"]
    for goal in exercise["goals"]:
        answers = [goal.get("check", {}).get("contains", ""), *goal.get("answers", [])]
        assert not any(a and a in hints[goal["id"]] for a in answers)


def test_the_list_starts_with_the_place_to_start(client):
    presets = client.get(f"{V1}/presets").json()["presets"]
    assert presets[0]["id"] == "two-subnet-demo"
    guides = [p["guide_url"] for p in presets if p["guide_url"]]
    assert guides and all((BASE_DIR.parent / g.split("/blob/main/")[1]).is_file() for g in guides)


def test_a_preset_that_is_not_there(client):
    assert client.get(f"{V1}/presets/nope").status_code == 404
    assert client.post(f"{V1}/presets/nope/load").status_code == 404
