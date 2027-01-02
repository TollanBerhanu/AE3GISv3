"""Labs kept at Submit: when one is saved, who can open it, and when it goes."""

from __future__ import annotations

import asyncio
import json

import pytest

from domain import saved_state
from engine.docker_volumes import remove_image
from tests.test_exercises import School, Student, plain


@pytest.fixture
def school(classroom, fake_engine) -> School:
    fake_engine.exec_results["do-it"] = (0, "")
    return School(classroom, fake_engine, plain())


def hand_in(s: Student) -> None:
    s.do("/start")
    assert s.submit()["current_try"]["submitted_at"]


def lab_of(school: School, name: str = "ana", number: int = 1) -> dict | None:
    return school.progress()[name]["tries"][number - 1]["lab"]


def open_lab(school: School, name: str = "ana", number: int = 1, status: int = 200, who=None):
    uid = school.progress()[name]["id"]
    r = school.client.post(
        f"/api/v1/exercises/{school.ex}/progress/{uid}/tries/{number}/lab",
        headers=who or school.tess,
    )
    assert r.status_code == status, r.text
    return r.json()


def call(school: School, method: str, path: str, status: int, who=None, **kw):
    r = school.client.request(method, f"/api/v1{path}", headers=who or school.tess, **kw)
    assert r.status_code == status, r.text
    school.room.wait()
    return r.json() if r.content else None


def copies(school: School) -> set[str]:
    """The repositories that hold snapshot images."""
    return {ref.rsplit(":", 1)[0] for ref in school.engine.snapshots}


def repo(topology_id: str) -> str:
    return saved_state.repository(topology_id)


def records(school: School) -> list:
    return list(school.room.app.state.settings.submissions_dir.glob("*"))


def test_submitting_keeps_the_lab_and_leaves_it_running(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    assert lab_of(school) is None
    ana.submit()
    lab = lab_of(school)
    assert lab["status"] == "saved" and lab["saved_at"] and lab["error"] is None
    rec = call(school, "GET", f"/topologies/{ana.id}", 200, ana.headers)
    assert rec["status"] == "deployed" and rec["saved"] is None
    # It is not one of the student's checkpoints, and takes no room among them.
    assert call(school, "GET", f"/topologies/{ana.id}/checkpoints", 200, ana.headers) == []
    assert "lab" not in ana.view() and copies(school) != {repo(ana.id)}


def test_the_instructor_opens_what_was_handed_in(school, fake_engine):
    ana = school.opened_by("ana")
    hand_in(ana)
    before = call(school, "GET", f"/topologies/{ana.id}", 200, ana.headers)
    # The student carries on; the copy doesn't.
    data = {**before["data"], "sites": []}
    call(
        school,
        "PUT",
        f"/topologies/{ana.id}",
        200,
        ana.headers,
        json={"name": before["name"], "data": data},
    )
    ana.lab("destroy")

    opened = open_lab(school)
    assert opened["name"] == opened["data"]["name"] == "ana: Plain"
    assert opened["owner"]["username"] == "tess"
    assert opened["id"] != ana.id and opened["status"] == "idle" and opened["saved"]["nodes"] == 6
    assert opened["data"]["sites"] == before["data"]["sites"] and not opened["source_id"]
    call(school, "POST", f"/topologies/{opened['id']}/deploy", 202)
    (lab,) = fake_engine.labs.values()
    assert {n.image.rsplit(":", 1)[0] for n in lab.plan.nodes} == {repo(opened["id"])}
    assert call(school, "GET", f"/topologies/{ana.id}", 200, ana.headers)["status"] == "idle"
    # The same one again, and it is nobody else's.
    assert open_lab(school)["id"] == opened["id"]
    call(school, "GET", f"/topologies/{opened['id']}", 404, ana.headers)


def test_an_opened_lab_says_whose_it_is(school):
    ana = school.opened_by("ana")
    hand_in(ana)
    opened = open_lab(school)
    of = {
        "topology_id": school.lesson,
        "exercise_id": school.ex,
        "title": "Plain",
        "user_id": school.room.ids["ana"],
        "username": "ana",
        "number": 1,
    }
    url = f"/topologies/{opened['id']}"
    assert opened["submission"] == of == call(school, "GET", url, 200)["submission"]
    listed = {t["id"]: t for t in call(school, "GET", "/topologies", 200)}
    assert listed[opened["id"]]["submission"] == of
    assert listed[school.lesson]["submission"] is None
    assert call(school, "POST", f"{url}/copy", 201)["submission"] is None
    # Shown to the class, it no longer tells whose work it was.
    call(school, "PUT", f"{url}/published", 200, json={"published": True})
    seen = {t["id"]: t for t in call(school, "GET", "/topologies", 200, ana.headers)}
    assert seen[opened["id"]]["submission"] is None
    call(school, "PUT", f"{url}/published", 200, json={"published": False})
    # And nothing of it is left once the try is gone.
    call(school, "DELETE", f"/exercises/{school.ex}/progress/{of['user_id']}", 204)
    assert call(school, "GET", url, 200)["submission"] is None


def test_what_the_instructor_does_there_leaves_the_copy(school):
    hand_in(school.opened_by("ana"))
    kept = copies(school)
    opened = open_lab(school)
    url = f"/topologies/{opened['id']}"
    call(school, "POST", f"{url}/deploy", 202)
    call(school, "POST", f"{url}/destroy", 202)
    assert call(school, "GET", url, 200)["saved"] is None
    assert [c["name"] for c in call(school, "GET", f"{url}/checkpoints", 200)] == ["As submitted"]
    # Opened again, it starts from what was submitted; a save of their own stays.
    assert open_lab(school)["saved"]["nodes"] == 6
    call(school, "POST", f"{url}/deploy", 202)
    call(school, "POST", f"{url}/destroy?save=true", 202)
    saved = call(school, "GET", url, 200)["saved"]
    assert open_lab(school)["saved"] == saved
    # Deleted, it takes its own images along, and can be opened afresh.
    call(school, "DELETE", url, 204)
    assert copies(school) == kept
    assert open_lab(school)["id"] != opened["id"]


def test_only_whoever_teaches_it_opens_a_lab(school):
    ana = school.opened_by("ana")
    hand_in(ana)
    open_lab(school, who=ana.headers, status=403)
    open_lab(school, who=school.room.teacher("tom"), status=404)
    assert open_lab(school, who=school.room.admin)["owner"]["username"] == "admin"
    open_lab(school, number=2, status=404)


def test_the_first_try_and_the_latest_keep_a_lab(school, fake_engine):
    ana = school.opened_by("ana")
    for _ in range(2):
        hand_in(ana)
    # One that couldn't be saved doesn't cost them the one before it.
    fake_engine.fail_snapshot = RuntimeError("disk full")
    hand_in(ana)
    assert [lab_of(school, number=n)["status"] for n in (1, 2, 3)] == ["saved", "saved", "failed"]
    fake_engine.fail_snapshot = None
    hand_in(ana)
    labs = [lab_of(school, number=n)["status"] for n in (1, 2, 3, 4)]
    assert labs == ["saved", "dropped", "failed", "saved"] and len(copies(school)) == 2
    open_lab(school, number=2, status=409)
    assert open_lab(school, number=4)["name"] == "ana: Plain (try 4)"
    # And all of them go with the tries.
    uid = school.progress()["ana"]["id"]
    call(school, "DELETE", f"/exercises/{school.ex}/progress/{uid}", 204)
    assert records(school) == []


def test_a_lab_that_was_saved_and_destroyed_is_handed_in_as_saved(school, fake_engine):
    ana = school.opened_by("ana")
    ana.do("/start")
    ana.lab("destroy?save=true")
    ana.submit()
    assert lab_of(school)["status"] == "saved"
    # Their own save is still theirs, and goes without the copy.
    call(school, "DELETE", f"/topologies/{ana.id}/saved-state", 204, ana.headers)
    assert open_lab(school)["saved"]["nodes"] == 6


def test_without_a_lab_there_is_nothing_to_open(school):
    ana = school.opened_by("ana")
    ana.do("/start")
    ana.lab("destroy")
    ana.submit()
    assert lab_of(school) == {"status": "none", "saved_at": None, "error": None}
    assert open_lab(school, status=409)["code"] == "lab_not_saved"


def test_a_failed_save_does_not_undo_the_submission(school, fake_engine):
    ana = school.opened_by("ana")
    fake_engine.fail_snapshot = RuntimeError("disk full")
    hand_in(ana)
    lab = lab_of(school)
    assert lab["status"] == "failed" and "disk full" in lab["error"]
    assert school.progress()["ana"]["tries"][0]["submitted_at"]
    rec = call(school, "GET", f"/topologies/{ana.id}", 200, ana.headers)
    assert rec["status"] == "deployed"


def test_the_lab_waits_for_its_copy(school, fake_engine, monkeypatch):
    """Not the student: the try is over at once. Destroying waits, and says why."""
    ana = school.opened_by("ana")
    ana.do("/start")
    gate, snapshot = asyncio.Event(), fake_engine.snapshot_nodes

    async def slow(*args):
        await gate.wait()
        return await snapshot(*args)

    monkeypatch.setattr(fake_engine, "snapshot_nodes", slow)
    ana.post("/submit", {"anyway": True})
    for _ in range(200):
        if ana.view()["current_try"]["submitted_at"]:
            break
    assert ana.view()["current_try"]["submitted_at"]
    assert lab_of(school)["status"] == "saving"
    r = school.client.post(f"/api/v1/topologies/{ana.id}/destroy", headers=ana.headers)
    assert r.status_code == 409 and "copied for the instructor" in r.json()["detail"]
    assert "being copied" in ana.post("/start", status=409)["detail"]
    # Its try goes meanwhile: so does the copy, once it is made.
    uid = school.progress()["ana"]["id"]
    r = school.client.delete(f"/api/v1/exercises/{school.ex}/progress/{uid}", headers=school.tess)
    assert r.status_code == 204
    school.client.portal.call(gate.set)
    school.room.wait()
    assert not copies(school) and not records(school)


def test_the_next_exercise_waits_for_the_copy_when_it_changes_the_lab(
    school, fake_engine, monkeypatch
):
    """Its preparation would be in the copy, or fail on a node paused for it."""
    setup = {"steps": [{"node": "hA", "command": "break-it"}], "traffic": []}
    fake_engine.exec_results["break-it"] = (0, "")
    changes = school.create(plain(setup=setup))["id"]
    looks = school.create(plain())["id"]
    ana = school.opened_by("ana")
    ana.do("/start")
    gate, snapshot = asyncio.Event(), fake_engine.snapshot_nodes

    async def slow(*args):
        await gate.wait()
        return await snapshot(*args)

    monkeypatch.setattr(fake_engine, "snapshot_nodes", slow)
    ana.post("/submit", {"anyway": True})
    for _ in range(200):
        if ana.view()["current_try"]["submitted_at"]:
            break

    def start(ex: str):
        url = f"/api/v1/topologies/{ana.id}/exercises/{ex}/start"
        return school.client.post(url, headers=ana.headers)

    try:
        r = start(changes)
        assert r.status_code == 409 and "being copied" in r.json()["detail"]
        assert start(looks).status_code == 200
    finally:
        school.client.portal.call(gate.set)
    school.room.wait()
    assert lab_of(school)["status"] == "saved"
    assert start(changes).status_code == 200
    school.room.wait()


def test_a_save_cut_off_by_a_restart_says_so(school):
    hand_in(school.opened_by("ana"))
    (path,) = records(school)
    path.write_text(json.dumps({"try_id": path.stem, "status": "saving"}))
    assert "restarted" in lab_of(school)["error"]


def test_images_removed_from_the_host_are_reported(school, fake_engine):
    hand_in(school.opened_by("ana"))
    school.client.portal.call(fake_engine.remove_images, list(fake_engine.snapshots))
    assert open_lab(school, status=409)["code"] == "lab_images_gone"


def test_copies_outlive_the_lesson_and_go_with_their_try(school):
    ana, bob = school.opened_by("ana"), school.opened_by("bob")
    hand_in(ana)
    hand_in(bob)
    school.publish(False)
    assert lab_of(school)["status"] == "saved" and len(copies(school)) == 2
    ids = {n: s["id"] for n, s in school.progress().items()}
    call(school, "DELETE", f"/exercises/{school.ex}/progress/{ids['ana']}", 204)
    assert len(copies(school)) == len(records(school)) == 1
    call(school, "DELETE", f"/class/students/{ids['bob']}", 204)
    assert not copies(school) and not records(school)


@pytest.mark.parametrize("what", ["exercise", "topology"])
def test_copies_go_with_the_exercise_and_the_topology(school, what):
    hand_in(school.opened_by("ana"))
    mine = open_lab(school)
    path = f"/exercises/{school.ex}" if what == "exercise" else f"/topologies/{school.lesson}"
    call(school, "DELETE", path, 204)
    # What the instructor opened is theirs.
    assert copies(school) == {repo(mine["id"])} and not records(school)


def test_nobody_but_students_hands_in(classroom, fake_engine):
    fake_engine.exec_results["do-it"] = (0, "")
    school = School(classroom, fake_engine, plain())
    tess = Student(school, "tess", school.tess, school.lesson)
    tess.deploy()
    hand_in(tess)
    assert not copies(school) and not records(school)


def test_removing_one_name_leaves_an_image_to_the_others():
    """By id, Docker removes an image with its last name left on it."""

    class Images:
        def __init__(self, names: set[str]) -> None:
            self.names = names

        def get(self, _ref):
            return type("Image", (), {"id": "sha256:1", "tags": sorted(self.names)})

        def remove(self, ref):
            if ref == "sha256:1":
                self.names.clear()
            self.names.discard(ref)

    images = Images({"a:1", "b:1"})
    remove_image(type("Client", (), {"images": images}), "a:1")
    assert images.names == {"b:1"}
