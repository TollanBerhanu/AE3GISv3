"""A lesson changes while students work in their copies: what there is to take, and what
taking it leaves alone."""

from __future__ import annotations

import copy

import pytest

from db.models import Topology
from domain.lesson_update import changes, fingerprint, with_text
from tests.conftest import TWO_SUBNETS

V1 = "/api/v1/topologies"


def _lesson(**over) -> dict:
    data = copy.deepcopy(TWO_SUBNETS)
    data["description"] = "Two networks"
    data["tutorials"] = [{"id": "t1", "title": "Intro", "cells": []}]
    return {**data, **over}


def _subnet(data: dict) -> dict:
    return data["sites"][0]["subnets"][0]


# ── what counts as a change ─────────────────────────────────────────


def _change(edit, name: str = "Lab") -> dict | None:
    now = _lesson()
    edit(now)
    return changes(fingerprint("Lab", _lesson()), fingerprint(name, now))


def test_moving_devices_and_what_the_editor_tidies_is_no_change():
    def drawn(d):
        d["sites"][0].update(position={"x": 9, "y": 9}, layout={"mode": "tree"})
        _subnet(d).update(position={"x": 1, "y": 2}, purdueLevel=3)
        for c in _subnet(d)["containers"]:
            c["position"] = {"x": 3, "y": 4}
        d.update(layout={"mode": "grid"}, view={"version": 2})

    def tidied(d):
        d["sites"][0]["subnetConnections"][0]["id"] = "c-new"
        del d["siteConnections"], d["sites"][0]["location"]
        d.update(scenarios=[], traffic={"flows": [{"client": "hA"}]})

    assert _change(drawn) is None
    assert _change(tidied) is None
    # Recipes are the staff's: students would be told of nothing they can see.
    assert _change(lambda d: d.update(datasets=[{"id": "r"}])) is None

    # The API keeps a delay as 20.0, the browser as 20.
    slow = _lesson()
    _subnet(slow)["connections"][0]["conditions"] = {"delayMs": 20.0}
    saved_again = copy.deepcopy(slow)
    _subnet(saved_again)["connections"][0]["conditions"] = {"delayMs": 20}
    assert changes(fingerprint("Lab", slow), fingerprint("Lab", saved_again)) is None


def test_words_are_told_from_the_lab():
    words = _change(lambda d: d["tutorials"][0].update(title="Introduction"))
    assert (words["kind"], words["parts"]) == ("text", ["tutorials"])
    assert _change(lambda d: d.pop("description"))["parts"] == ["description"]
    assert _change(lambda d: None, name="Lab 2")["parts"] == ["name"]
    for edit in (
        lambda d: _subnet(d)["containers"][0].update(image="nginx"),
        lambda d: _subnet(d)["containers"].pop(),
        lambda d: _subnet(d)["connections"][0].update(conditions={"lossPct": 5}),
    ):
        assert _change(edit)["kind"] == "lab"

    # The same news until the lesson changes again, wherever its devices are moved.
    def retold(d):
        d["tutorials"][0].update(title="Introduction")
        d["sites"][0]["position"] = {"x": 50, "y": 0}

    assert _change(retold)["id"] == words["id"]
    assert _change(lambda d: d["tutorials"][0].update(title="Start"))["id"] != words["id"]


def test_new_words_leave_what_the_student_made_of_their_copy():
    old = fingerprint("Lab", _lesson())
    mine = _lesson(description="My notes", traffic={"flows": [1]})
    _subnet(mine)["containers"].pop()
    now = _lesson(
        description="Two networks, one router each",
        tutorials=[{"id": "t1", "title": "New"}],
        scenarios=[{"id": "s1"}],
        traffic={"flows": []},
    )
    name, data = with_text("Lab", mine, old, "Lab, part 1", now)
    assert name == "Lab, part 1"
    assert data["sites"] == mine["sites"] and data["traffic"] == {"flows": [1]}
    assert data["description"] == "My notes"
    assert data["tutorials"][0]["title"] == "New" and data["scenarios"] == [{"id": "s1"}]
    # A tutorial that the lesson no longer has goes; a name they gave it stays.
    del now["tutorials"]
    name, data = with_text("My lab", mine, old, "Lab, part 1", now)
    assert name == "My lab" and "tutorials" not in data


# ── a class ─────────────────────────────────────────────────────────


class Copy:
    """Alice's copy of a lesson, and the lesson."""

    def __init__(self, classroom) -> None:
        self.cls, self.c = classroom, classroom.client
        self.lesson = classroom.create(classroom.admin, "Lesson", _lesson())["id"]
        self.publish(True)
        self.alice = classroom.student("alice")
        self.id = self.c.post(f"{V1}/{self.lesson}/copy", headers=self.alice).json()["id"]

    def publish(self, published: bool) -> None:
        r = self.c.put(
            f"{V1}/{self.lesson}/published", json={"published": published}, headers=self.cls.admin
        )
        assert r.status_code == 200

    def teach(self, **change) -> dict:
        """Save the lesson with this in its data."""
        data = {**self.c.get(f"{V1}/{self.lesson}", headers=self.cls.admin).json()["data"]}
        r = self.c.put(
            f"{V1}/{self.lesson}", json={"data": {**data, **change}}, headers=self.cls.admin
        )
        assert r.status_code == 200, r.text
        return r.json()

    def call(self, method: str, path: str = "", **kw):
        return self.c.request(method, f"{V1}/{self.id}{path}", headers=self.alice, **kw)

    def job(self, path: str, **kw) -> dict:
        r = self.call("POST", path, **kw)
        assert r.status_code == 202, r.text
        self.cls.wait()
        return self.c.get(f"/api/v1/jobs/{r.json()['id']}", headers=self.alice).json()

    @property
    def record(self) -> dict:
        return self.call("GET").json()

    @property
    def update(self) -> str | None:
        """What is offered, the same everywhere it is asked."""
        rows = self.c.get(V1, headers=self.alice).json()
        listed = next(r for r in rows if r["id"] == self.id)
        seen = [self.record["update"], listed["update"], self.call("GET", "/runtime").json()]
        seen[2] = seen[2]["update"]
        assert seen[0] == seen[1] == seen[2]
        assert listed["update_available"] is (seen[0] is not None)
        return seen[0]["kind"] if seen[0] else None


@pytest.fixture
def mine(classroom) -> Copy:
    return Copy(classroom)


REWORDED = [{"id": "t1", "title": "Intro, reworded", "cells": []}]


def _smaller() -> dict:
    """The lesson's sites without one of its hosts."""
    data = _lesson()
    _subnet(data)["containers"].pop()
    _subnet(data)["connections"].pop()
    return data["sites"]


def test_new_words_are_taken_while_the_lab_runs(mine, fake_engine):
    own = mine.record
    own["data"]["sites"][0]["name"] = "My site"
    r = mine.call("PUT", json={"data": own["data"], "version": own["version"]})
    assert r.status_code == 200
    assert mine.job("/deploy")["status"] == "succeeded"
    before, labs = mine.record, copy.deepcopy(list(fake_engine.labs))

    mine.teach(tutorials=REWORDED)
    assert mine.update == "text"
    r = mine.call("PUT", "/lesson-text")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["tutorials"] == REWORDED
    assert r.json()["version"] == before["version"] + 1
    after = mine.record
    assert after["data"]["sites"] == before["data"]["sites"]
    assert (after["status"], after["engine_state"]) == ("deployed", before["engine_state"])
    assert list(fake_engine.labs) == labs and mine.update is None

    # Once more, from another tab: nothing happens.
    assert mine.call("PUT", "/lesson-text").json()["version"] == after["version"]


def test_new_words_leave_a_saved_lab(mine):
    mine.job("/deploy")
    mine.job("/destroy?save=true")
    saved = mine.record["saved"]
    mine.teach(tutorials=REWORDED)
    assert mine.call("PUT", "/lesson-text").json()["saved"] == saved and saved["nodes"] == 6


def test_new_words_can_be_read_in_a_pause(mine):
    c, admin = mine.c, mine.cls.admin
    mine.teach(tutorials=REWORDED)
    c.put("/api/v1/class/live/pause", json={"paused": True}, headers=admin)
    assert mine.call("POST", "/deploy").json()["code"] == "class_paused"
    assert mine.call("PUT", "/lesson-text").json()["data"]["tutorials"] == REWORDED


def test_new_words_alone_are_refused_where_they_make_no_sense(mine):
    mine.teach(tutorials=REWORDED, sites=_smaller())
    assert mine.update == "lab"
    r = mine.call("PUT", "/lesson-text")
    assert r.status_code == 409 and r.json()["code"] == "lab_changed"

    own = mine.cls.create(mine.alice, "my own")["id"]
    for method, path in (("PUT", "lesson-text"), ("POST", "destroy?reset=true")):
        r = mine.c.request(method, f"{V1}/{own}/{path}", headers=mine.alice)
        assert r.status_code == 409 and r.json()["code"] == "no_source"
    bob = mine.cls.student("bob")
    assert mine.c.put(f"{V1}/{mine.id}/lesson-text", headers=bob).status_code == 404
    assert mine.c.put(f"{V1}/{mine.lesson}/lesson-text", headers=bob).status_code == 403


def test_a_new_lab_is_taken_in_one_go(mine, fake_engine):
    mine.job("/deploy")
    point = mine.job("/checkpoints", json={"name": "Mine"})["result"]["checkpoint_id"]
    mine.teach(tutorials=REWORDED, sites=_smaller())
    assert mine.call("POST", "/reset").json()["code"] == "bad_state"

    done = mine.job("/destroy?reset=true&save=true")
    assert done["status"] == "succeeded", done
    assert [s["name"] for s in done["steps"]] == ["stop", "undeploy", "verify", "reset"]
    now = mine.record
    assert now["status"] == "idle" and now["saved"] is None and not fake_engine.labs
    assert now["data"]["sites"] == _smaller() and now["data"]["tutorials"] == REWORDED
    assert mine.update is None
    assert [c["id"] for c in mine.call("GET", "/checkpoints").json()] == [point]


def test_going_back_asks_again_only_for_another_lab(mine):
    mine.job("/deploy")
    old = mine.job("/checkpoints", json={"name": "First"})["result"]["checkpoint_id"]
    back = f"/checkpoints/{old}/restore"
    mine.teach(tutorials=REWORDED)
    mine.call("PUT", "/lesson-text")
    assert mine.job(back)["status"] == "succeeded"
    assert mine.update is None and mine.record["data"]["tutorials"] == REWORDED

    mine.teach(sites=_smaller())
    mine.job("/destroy?reset=true")
    assert mine.update is None
    assert mine.job(back)["status"] == "succeeded"
    assert mine.update == "lab"
    # The instructor takes it back: there is nothing to get.
    mine.teach(sites=_lesson()["sites"])
    assert mine.update is None


def test_a_checkpoint_says_whether_it_brings_other_devices(mine):
    mine.job("/deploy")
    mine.job("/checkpoints", json={"name": "First"})

    def same() -> bool:
        return mine.call("GET", "/checkpoints").json()[0]["same_lab"]

    data = mine.record["data"]
    data["sites"][0]["position"] = {"x": 500, "y": 0}
    mine.call("PUT", json={"data": data})
    assert same() is True
    mine.call("PUT", json={"data": {**data, "sites": _smaller()}})
    assert same() is False


def test_a_copy_from_before_fingerprints_counts_as_another_lab(mine):
    with mine.cls.app.state.session_factory() as db:
        db.get(Topology, mine.id).source_fingerprint = None
        db.commit()
    assert mine.update is None  # the version it has is the lesson's
    mine.teach(tutorials=REWORDED)
    assert mine.update == "lab"
    assert mine.call("POST", "/reset").status_code == 200 and mine.update is None
    mine.teach(tutorials=[])
    assert mine.update == "text"


def test_saving_a_lesson_says_how_many_have_an_older_one(mine):
    bob = mine.cls.student("bob")
    assert mine.teach(tutorials=REWORDED)["copies_behind"] == 1
    mine.c.post(f"{V1}/{mine.lesson}/copy", headers=bob)
    sites = copy.deepcopy(_lesson()["sites"])
    sites[0]["position"] = {"x": 70, "y": 7}
    assert mine.teach(sites=sites)["copies_behind"] == 1  # bob's is new
    assert mine.teach(tutorials=[])["copies_behind"] == 2
    mine.call("PUT", "/lesson-text")
    assert mine.teach()["copies_behind"] == 1
    # The instructor sees whose; a topology nobody was given says nothing.
    rows = mine.c.get(V1, headers=mine.cls.admin).json()
    behind = {r["owner"]["username"] for r in rows if r["update_available"]}
    assert behind == {"bob"}
    mine.publish(False)
    assert mine.teach(description="x")["copies_behind"] is None
