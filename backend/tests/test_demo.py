"""The demo (``AE3GIS_DEMO``): a class under way that anyone can sign in to."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from config import DEMO_PASSWORD, Settings
from engine.demo.engine import DemoEngine
from main import create_app
from tests.conftest import bearer, make_settings


@pytest.fixture(scope="module")
def demo():
    engine = DemoEngine()
    engine.start_s = 0
    app = create_app(Settings(demo=True), engine)
    with TestClient(app) as client:
        client.portal.call(app.state.runner.wait_idle)
        yield client


def signed_in(client, username: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return bearer(r.json()["token"])


def test_the_sign_in_page_learns_who_one_can_be(demo):
    health = demo.get("/api/v1/system/health").json()
    assert health["engine"] == "fake" and health["auth_required"]
    assert [s["role"] for s in health["demo"]] == ["instructor", "student", "admin"]
    for s in health["demo"]:
        me = demo.get("/api/v1/auth/me", headers=signed_in(demo, s["username"])).json()["user"]
        assert (me["role"], me["must_change_password"]) == (s["role"], False)


def test_an_admin_with_a_password_of_its_own_is_not_for_visitors():
    settings = Settings(demo=True, admin_password="only-for-me")
    app = create_app(settings, DemoEngine())
    with TestClient(app) as client:
        roles = [s["role"] for s in client.get("/api/v1/system/health").json()["demo"]]
    assert roles == ["instructor", "student"]


def test_a_class_under_way(demo):
    teacher = signed_in(demo, "rivera")
    mine = demo.get("/api/v1/topologies", headers=teacher).json()
    [lesson] = [t for t in mine if t["published"]]
    results = lesson["results"]
    assert (results["submitted"], results["to_read"]) == (2, 1)
    running = {t["owner"]["username"] for t in mine if t["status"] == "deployed"}
    assert running == {"sam", "jordan", "kim"}

    path = f"/api/v1/exercises/{results['exercises'][0]['id']}/progress"
    rows = {s["username"]: s for s in demo.get(path, headers=teacher).json()["students"]}
    tries = {name: [t for t in (s["first"], s["latest"]) if t] for name, s in rows.items()}
    met = {name: [t["met"] for t in ts] for name, ts in tries.items()}
    assert met == {"alex": [], "jordan": [3], "kim": [], "noor": [6], "sam": [2, 5]}
    assert 14 * 60 <= tries["sam"][-1]["time_s"] <= 17 * 60

    # What Sam handed in can be opened, and its lab is as Sam left it.
    r = demo.post(f"{path}/{rows['sam']['id']}/tries/2/lab", headers=teacher)
    assert r.status_code in (200, 201), r.text


def test_the_class_is_there(demo):
    room = demo.get("/api/v1/class/live", headers=signed_in(demo, "rivera")).json()
    found = {s["username"]: s for s in room["students"]}
    assert {n for n, s in found.items() if s["here"]} >= {"sam", "jordan", "kim"}
    assert not found["noor"]["here"]
    assert found["kim"]["attention"]["kind"] == "help"
    assert found["kim"]["tutorial"]["run"] < found["kim"]["tutorial"]["total"]
    assert found["jordan"]["exercise"]["met"] == 3 and found["jordan"]["attention"] is None
    assert found["sam"]["exercise"]["submitted_at"]


def test_the_visitor_has_everything_to_do(demo):
    student = signed_in(demo, "alex")
    seen = demo.get("/api/v1/topologies", headers=student).json()
    assert [(t["name"], t["published"]) for t in seen] == [("Two-Subnet Demo", True)]


def test_every_start_is_afresh(tmp_path, monkeypatch):
    monkeypatch.setenv("AE3GIS_DATA_DIR", str(tmp_path))
    first, second = Settings(demo=True), Settings(demo=True)
    assert len({first.data_dir, second.data_dir, tmp_path}) == 3
    assert not list(tmp_path.iterdir())


def test_no_demo_no_sign_ins(tmp_path):
    with TestClient(create_app(make_settings(tmp_path), DemoEngine())) as client:
        assert client.get("/api/v1/system/health").json()["demo"] is None
