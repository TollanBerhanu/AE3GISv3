"""The live class: who looks stuck, a word to everybody, and a pause that freezes labs
and clocks (fake engine)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from db.models import Class, ClassMessage, ExerciseTry, User
from domain import class_live as domain
from domain import exercises as exercise_domain
from engine.base import EngineState
from tests.conftest import Classroom
from tests.test_exercises import School, plain

NOW = datetime(2027, 1, 4, 10, 0, tzinfo=UTC)


def ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


# ── who looks stuck (pure) ──────────────────────────────────────────


def goal(title: str = "Serve the page", **over) -> dict:
    return {"title": title, "met": False, "tries": 0, "outcome": None, **over}


def student(**over) -> dict:
    exercise = {"submitted_at": None, "over_by_s": 0, "quiet_s": 60, "goals": [goal()]}
    base = {"here": True, "last_seen_at": ago(0), "help_at": None, "lab": {"status": "deployed"}}
    return {**base, "exercise": {**exercise, **over.pop("exercise", {})}, **over}


@pytest.mark.parametrize(
    ("who", "kind", "text"),
    [
        (student(help_at=ago(3)), "help", "Asked for help, 3 min ago"),
        (student(help_at=ago(0)), "help", "Asked for help"),
        (student(lab={"status": "error"}), "lab", "Their lab has a problem"),
        (
            student(exercise={"goals": [goal(tries=2), goal("Close it", tries=4)]}),
            "tries",
            "4 tries at “Close it”",
        ),
        (
            student(exercise={"goals": [goal(outcome="error", tries=9)]}),
            "check",
            "“Serve the page” couldn't be checked",
        ),
        (student(exercise={"over_by_s": 300}), "time", "5 min over time"),
        (student(exercise={"quiet_s": 720}), "quiet", "Nothing new for 12 min"),
        (student(here=False, last_seen_at=ago(6)), "away", "Left 6 min ago"),
    ],
)
def test_why_a_student_may_need_somebody(who, kind, text):
    assert domain.attention(who, NOW) == {"kind": kind, "text": text}


@pytest.mark.parametrize(
    "who",
    [
        student(),
        student(exercise={"goals": [goal(met=True, tries=7)], "quiet_s": 3000}),  # all met
        student(exercise={"submitted_at": ago(5), "over_by_s": 60}),
        {**student(), "exercise": None},
        {**student(here=False, last_seen_at=ago(600)), "exercise": None},
    ],
)
def test_nobody_is_called_stuck_for_being_slow_or_done(who):
    assert domain.attention(who, NOW) is None


def test_a_hand_that_stayed_up_when_they_left_goes_down():
    assert domain.asks(ago(20), NOW) == ago(20)
    assert domain.asks(ago(180), NOW) is None


def test_a_pause_doesnt_count_on_any_clock():
    start, pauses = ago(30), [(ago(25), ago(15)), (ago(5), NOW)]
    assert exercise_domain.worked_s(start, NOW, pauses) == 15 * 60
    assert exercise_domain.over_by(start, NOW, 10, pauses) == 5 * 60
    assert exercise_domain.over_by(start, NOW, 20, pauses) == 0
    times = exercise_domain.goal_times(start, [("a", ago(26)), ("b", ago(10))], pauses)
    assert times == {"a": 4 * 60, "b": 6 * 60}


# ── a class ─────────────────────────────────────────────────────────


@pytest.fixture
def school(classroom: Classroom, fake_engine) -> School:
    return School(classroom, fake_engine, plain(time_limit_min=30))


def call(school: School, method: str, path: str, body: dict | None = None, who=None, status=200):
    r = school.client.request(method, f"/api/v1/class{path}", json=body, headers=who or school.tess)
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def live(school: School) -> dict[str, dict]:
    return {s["username"]: s for s in call(school, "GET", "/live")["students"]}


def states(school: School, who) -> set[str]:
    topo = school.client.get(f"/api/v1/topologies/{who.id}/runtime", headers=who.headers)
    return {n["state"] for n in topo.json()["nodes"]}


def test_the_class_shows_what_everybody_is_at(school, fake_engine):
    ana, bo = school.opened_by("ana"), school.opened_by("bob", deploy=False)
    ana.do("/start")
    fake_engine.exec_results["do-it"] = (1, "no")
    for _ in range(3):
        ana.do("/check")
    seen = live(school)
    assert seen["ana"]["here"] and seen["ana"]["lab"]["status"] == "deployed"
    assert seen["ana"]["lab"]["lesson_id"] == school.lesson
    assert (seen["ana"]["exercise"]["met"], seen["ana"]["exercise"]["total"]) == (0, 1)
    assert seen["ana"]["attention"] == {"kind": "tries", "text": "3 tries at “Do it”"}
    assert seen["bob"]["lab"] is None and seen["bob"]["exercise"] is None
    assert seen["bob"]["attention"] is None
    step = {"title": "First steps", "run": 2, "total": 5}
    call(school, "PUT", "/now/tutorial", step, bo.headers, 204)
    assert live(school)["bob"]["tutorial"].items() >= step.items()
    fake_engine.exec_results["do-it"] = (0, "yes")
    ana.do("/check")
    ana.submit()
    seen = live(school)["ana"]
    assert seen["exercise"]["submitted_at"] and seen["attention"] is None
    assert bo.headers


def test_a_class_is_its_instructors(school):
    ana = school.opened_by("ana", deploy=False)
    tom = school.room.teacher("tom")
    assert call(school, "GET", "/live", who=tom)["students"] == []
    for path in ("/live", f"/live?instructor={school.room.ids['tess']}"):
        call(school, "GET", path, who=ana.headers, status=403)
    other = f"/live?instructor={school.room.ids['tess']}"
    call(school, "GET", other, who=tom, status=403)
    assert call(school, "GET", other, who=school.room.admin)["students"][0]["username"] == "ana"
    # Somebody else's student can't be written to, or helped.
    mine = school.room.ids["ana"]
    call(school, "POST", "/live/messages", {"text": "hi", "student_id": mine}, tom, 404)
    call(school, "DELETE", f"/live/help/{mine}", who=tom, status=404)


def test_messages_and_hands(school):
    ana, bo = school.opened_by("ana", deploy=False), school.opened_by("bob", deploy=False)
    zed = school.room.student("zed", teacher="admin")

    def hears(who) -> list[str]:
        return [m["text"] for m in call(school, "GET", "/now", who=who)["messages"]]

    call(school, "POST", "/live/messages", {"text": "  Five minutes left  "}, status=201)
    assert hears(ana.headers) == hears(bo.headers) == ["Five minutes left"]
    assert hears(zed) == []
    call(school, "PUT", "/now/help", {"asking": True}, ana.headers)
    first = live(school)["ana"]["help_at"]
    call(school, "PUT", "/now/help", {"asking": True}, ana.headers)
    assert live(school)["ana"]["help_at"] == first  # their place in the queue stays
    assert live(school)["ana"]["attention"]["kind"] == "help"
    # A word to her answers it, and only she reads it.
    body = {"text": "Look at the gateway", "student_id": school.room.ids["ana"]}
    sent = call(school, "POST", "/live/messages", body, status=201)["messages"][0]
    assert sent["to"] == "ana"
    assert hears(ana.headers) == ["Look at the gateway", "Five minutes left"]
    assert hears(bo.headers) == ["Five minutes left"]
    assert live(school)["ana"]["help_at"] is None
    call(school, "PUT", "/now/help", {"asking": True}, bo.headers)
    call(school, "DELETE", f"/live/help/{school.room.ids['bob']}", status=204)
    assert call(school, "GET", "/now", who=bo.headers)["help_at"] is None
    call(school, "DELETE", f"/live/messages/{sent['id']}", status=204)
    assert hears(ana.headers) == ["Five minutes left"]
    for text in ("", "  ", "x" * 501):
        call(school, "POST", "/live/messages", {"text": text}, status=422)
    call(school, "PUT", "/now/help", {"asking": True}, school.tess, 409)


def test_who_joins_later_doesnt_get_old_news(school, classroom_app):
    call(school, "POST", "/live/messages", {"text": "Welcome"}, status=201)
    with classroom_app.state.session_factory() as db:
        db.query(ClassMessage).one().created_at -= timedelta(hours=3)  # the class before
        db.commit()
    call(school, "POST", "/live/messages", {"text": "Open the lesson first"}, status=201)
    late = school.opened_by("late", deploy=False)
    said = call(school, "GET", "/now", who=late.headers)["messages"]
    assert [m["text"] for m in said] == ["Open the lesson first"]


# ── the pause ───────────────────────────────────────────────────────


def set_back(app, minutes: float, *, name: str | None = None) -> None:
    """As if the pause, or a try (of this student), had begun earlier."""
    with app.state.session_factory() as db:
        if name is None:
            cls = db.query(Class).filter(Class.paused_at.is_not(None)).one()
            cls.paused_at -= timedelta(minutes=minutes)
        else:
            user = db.query(User).filter(User.username == name).one()
            db.query(ExerciseTry).filter(
                ExerciseTry.user_id == user.id
            ).one().started_at -= timedelta(minutes=minutes)
        db.commit()


def test_a_pause_freezes_labs_and_clocks_and_students_wait(school, classroom_app, fake_engine):
    ana, bo = school.opened_by("ana"), school.opened_by("bob", deploy=False)
    ana.do("/start")
    set_back(classroom_app, 20, name="ana")
    assert call(school, "PUT", "/live/pause", {"paused": True}) == {"labs": 1, "problems": []}
    assert states(school, ana) == {"paused"}
    assert call(school, "GET", "/now", who=ana.headers)["paused_at"]
    for path in ("/check", "/submit", "/goals/g/hint"):
        assert ana.post(path, status=409)["code"] == "class_paused"
    r = school.client.post(f"/api/v1/topologies/{bo.id}/deploy", headers=bo.headers)
    assert (r.status_code, r.json()["code"]) == (409, "class_paused")
    # What they were drawing can still be saved.
    url = f"/api/v1/topologies/{bo.id}"
    record = school.client.get(url, headers=bo.headers).json()
    r = school.client.put(url, json={"data": record["data"]}, headers=bo.headers)
    assert r.status_code == 200, r.text

    set_back(classroom_app, 15)  # 15 minutes of it went by
    t = ana.view()["current_try"]
    assert t["paused_at"] and t["paused_s"] == 0 and t["over_by_s"] == 0
    assert 0 <= live(school)["ana"]["exercise"]["elapsed_s"] - 5 * 60 < 30
    assert call(school, "PUT", "/live/pause", {"paused": False}) == {"labs": 1, "problems": []}
    assert states(school, ana) == {"running"}
    t = ana.view()["current_try"]
    assert t["paused_at"] is None and 0 <= t["paused_s"] - 15 * 60 < 30
    fake_engine.exec_results["do-it"] = (0, "yes")
    ana.do("/check")
    ana.submit()
    first = school.progress()["ana"]["tries"][0]
    assert 0 <= first["time_s"] - 5 * 60 < 30 and 0 <= first["goals"][0]["took_s"] - 5 * 60 < 30


def test_a_lab_that_was_still_starting_waits_too(school, classroom_app, fake_engine):
    ana = school.opened_by("ana", deploy=False)
    plan_deploy = fake_engine.deploy

    async def slow(plan, on_progress):
        state = await plan_deploy(plan, on_progress)
        with classroom_app.state.session_factory() as db:
            db.query(Class).filter(
                Class.instructor_id == school.room.ids["tess"]
            ).one().paused_at = datetime.now(UTC)
            db.commit()
        return state

    fake_engine.deploy = slow
    ana.deploy()
    assert states(school, ana) == {"paused"}


def test_stopping_the_labs_saves_them_also_during_a_pause(school, fake_engine):
    ana, bo = school.opened_by("ana"), school.opened_by("bob")
    call(school, "PUT", "/live/pause", {"paused": True})
    saved_while: list[set[str]] = []
    snapshot = fake_engine.snapshot_nodes

    async def look(state: EngineState, *args):
        saved_while.append({s.state for s in await fake_engine.status(state)})
        return await snapshot(state, *args)

    fake_engine.snapshot_nodes = look
    assert call(school, "POST", "/live/stop-labs", {}, status=202) == {"stopping": 2}
    school.room.wait()
    assert saved_while == [{"running"}, {"running"}]
    assert fake_engine.labs == {}
    for who in (ana, bo):
        url = f"/api/v1/topologies/{who.id}/runtime"
        runtime = school.client.get(url, headers=who.headers).json()
        assert runtime["status"] == "idle" and runtime["saved"]
    assert call(school, "POST", "/live/stop-labs", {}, status=202) == {"stopping": 0}


def test_a_student_hears_who_stopped_their_lab_and_if_it_was_saved(school):
    ana = school.opened_by("ana")
    url = f"/api/v1/topologies/{ana.id}"

    def stop(who, save: bool = False) -> None:
        r = school.client.post(f"{url}/destroy", params={"save": save}, headers=who)
        assert r.status_code == 202, r.text
        school.room.wait()

    def deploy() -> None:
        assert school.client.post(f"{url}/deploy", headers=ana.headers).status_code == 202
        school.room.wait()

    def hears() -> list[tuple]:
        found = call(school, "GET", "/now", who=ana.headers)["stopped"]
        return [(s["name"], s["saved"], s["by_instructor"]) for s in found]

    stop(ana.headers)
    assert hears() == []  # that was ana
    deploy()
    stop(school.room.admin, save=True)
    assert hears() == [("Lesson", True, False)]
    deploy()
    assert hears() == []  # it runs again
    call(school, "POST", "/live/stop-labs", {"save": False}, status=202)
    school.room.wait()
    assert hears() == [("Lesson", False, True)]
    deploy()
    stop(ana.headers)
    assert hears() == []
    # Nobody else's labs.
    bob = school.room.student("bob", teacher="tess")
    assert call(school, "GET", "/now", who=bob)["stopped"] == []
    assert call(school, "GET", "/now")["stopped"] == []


def test_an_instructor_hears_that_an_admin_stopped_their_lab(school):
    c, room = school.client, school.room
    tess = room.teacher("tess")
    url = f"/api/v1/topologies/{room.create(tess, 'Mine')['id']}"
    for who, heard in ((tess, []), (room.admin, [("Mine", True, False)])):
        assert c.post(f"{url}/deploy", headers=tess).status_code == 202
        room.wait()
        assert c.post(f"{url}/destroy", params={"save": True}, headers=who).status_code == 202
        room.wait()
        now = call(school, "GET", "/now")
        assert [(s["name"], s["saved"], s["by_instructor"]) for s in now["stopped"]] == heard
        assert now["messages"] == [] and now["paused_at"] is None


def test_the_labs_of_this_host_say_who_is_in_the_middle_of_something(school):
    ana = school.opened_by("ana")

    def lab():
        labs = school.client.get("/api/v1/system/labs", headers=school.room.admin).json()["labs"]
        return next(x for x in labs if x["topology_id"] == ana.id)

    assert lab()["deployed_at"] and lab()["exercise"] is None
    ana.do("/start")
    assert lab()["exercise"] == "Plain"
    ana.submit()
    assert lab()["exercise"] is None


def test_a_lab_that_cant_be_frozen_is_named(school, fake_engine, monkeypatch):
    monkeypatch.setattr("services.class_live.FREEZE_RETRY_S", 0)
    school.opened_by("ana")
    fake_engine.fail_pause = RuntimeError("daemon busy")
    done = call(school, "PUT", "/live/pause", {"paused": True})
    assert done == {"labs": 1, "problems": ["ana: Lesson"]}
    fake_engine.fail_pause = None
    assert call(school, "PUT", "/live/pause", {"paused": False})["problems"] == []


def test_a_forgotten_pause_ends_by_itself(school, classroom_app):
    ana = school.opened_by("ana")
    call(school, "PUT", "/live/pause", {"paused": True})
    set_back(classroom_app, 90)
    classes = classroom_app.state.runner.classes

    async def one_look():
        import asyncio

        task = asyncio.create_task(classes.watch(timedelta(minutes=60)))
        for _ in range(200):
            await asyncio.sleep(0.01)
            with classroom_app.state.session_factory() as db:
                if not db.query(Class).filter(Class.paused_at.is_not(None)).count():
                    break
        task.cancel()

    school.client.portal.call(one_look)
    assert states(school, ana) == {"running"}
    assert call(school, "GET", "/now", who=ana.headers)["paused_at"] is None


def test_a_class_handed_over_while_paused_goes_on(school):
    ana = school.opened_by("ana")
    call(school, "PUT", "/live/pause", {"paused": True})
    r = school.client.delete(f"/api/v1/users/{school.room.ids['tess']}", headers=school.room.admin)
    assert r.status_code == 204, r.text
    assert states(school, ana) == {"running"}
    assert call(school, "GET", "/now", who=ana.headers)["paused_at"] is None


def test_there_is_no_class_with_accounts_off(client):
    assert client.get("/api/v1/class/live").json()["code"] == "accounts_off"
    assert client.get("/api/v1/class/now").json() == {
        "paused_at": None,
        "help_at": None,
        "messages": [],
        "stopped": [],
        "feedback": [],
        "hands": [],
        "visits": [],
    }


def test_an_answer_waits_to_be_read_wherever_its_student_went(classroom, fake_engine):
    ex = plain()
    ex["goals"].append({"id": "why", "title": "Why?", "kind": "written"})
    school = School(classroom, fake_engine, ex)
    ana = school.opened_by("ana")

    def row() -> dict:
        r = school.client.get("/api/v1/class/live", headers=school.tess)
        return next(s for s in r.json()["students"] if s["username"] == "ana")

    ana.do("/start")
    ana.post("/goals/why/answer", {"answer": "It is in clear text"})
    assert row()["to_read"] is None
    ana.submit()
    waiting = {"id": school.ex, "title": "Plain", "number": 1, "answers": 1}
    assert row()["to_read"] == waiting
    ana.do("/start")  # again, for practice
    assert (row()["exercise"]["number"], row()["to_read"]) == (2, waiting)


def test_staff_hear_who_asks_for_help(classroom):
    client, tess = classroom.client, classroom.teacher("tess")

    def now(who: dict) -> dict:
        return client.get("/api/v1/class/now", headers=who).json()

    lena = classroom.student("lena", teacher="tess")
    assert now(tess)["hands"] == []
    client.put("/api/v1/class/now/help", json={"asking": True}, headers=lena)
    assert [h["username"] for h in now(tess)["hands"]] == ["lena"]
    assert now(lena)["hands"] == [] and now(classroom.teacher("tom"))["hands"] == []


def test_a_student_sees_that_somebody_is_in_their_lab(classroom, open_terminals):
    client, lena = classroom.client, classroom.student("lena", teacher="tess")
    tess, tid = classroom.teacher("tess"), classroom.create(lena)["id"]
    client.post(f"/api/v1/topologies/{tid}/deploy", headers=lena)
    classroom.wait()

    def visits() -> list[dict]:
        return client.get("/api/v1/class/now", headers=lena).json()["visits"]

    def terminal(who: dict):
        token = who["Authorization"].split()[1]
        return client.websocket_connect(f"/api/v1/topologies/ws/{tid}/exec/hA?token={token}")

    with terminal(lena) as ws:
        ws.receive_text(), ws.receive_text()
        assert visits() == []
        with terminal(tess) as theirs:
            theirs.receive_text(), theirs.receive_text()
            assert visits() == [{"topology_id": tid, "node_id": "hA", "by_instructor": True}]
    assert visits() == []
