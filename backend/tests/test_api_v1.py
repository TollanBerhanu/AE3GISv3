import copy

import pytest
from fastapi.testclient import TestClient

from config import Settings
from engine.fake import FakeEngine
from main import create_app
from services import deployment
from tests.conftest import TWO_SUBNETS, make_settings

EMPTY = {"name": "T", "sites": [], "siteConnections": []}


def test_health_and_catalog(client):
    h = client.get("/api/v1/system/health").json()
    assert h["status"] == "ok" and h["engine"] == "fake" and h["engine_ok"] is True
    assert h["auth_required"] is False
    assert "router" in client.get("/api/v1/catalog").json()["types"]


def test_crud_roundtrip_with_versions(client):
    r = client.post("/api/v1/topologies", json={"name": "T", "data": EMPTY})
    assert r.status_code == 201
    rec = r.json()
    tid, version = rec["id"], rec["version"]
    assert version == 1 and rec["engine_state"] is None and rec["diagnostics"] == []

    assert client.get(f"/api/v1/topologies/{tid}").status_code == 200
    r = client.put(f"/api/v1/topologies/{tid}", json={"name": "Renamed", "version": version})
    assert r.status_code == 200 and r.json()["name"] == "Renamed" and r.json()["version"] == 2

    # a stale version is refused
    r = client.put(f"/api/v1/topologies/{tid}", json={"name": "Again", "version": 1})
    assert r.status_code == 409
    assert r.json()["code"] == "version_conflict" and r.json()["current_version"] == 2
    # If-Match works the same way; no version at all still writes (last writer wins)
    assert (
        client.put(
            f"/api/v1/topologies/{tid}", json={"name": "Via header"}, headers={"If-Match": '"2"'}
        ).status_code
        == 200
    )
    assert client.put(f"/api/v1/topologies/{tid}", json={"name": "No version"}).status_code == 200

    summaries = client.get("/api/v1/topologies").json()
    assert summaries[0]["id"] == tid and summaries[0]["version"] == 4
    assert client.delete(f"/api/v1/topologies/{tid}").status_code == 204
    assert client.get(f"/api/v1/topologies/{tid}").status_code == 404
    assert client.get(f"/api/v1/topologies/{tid}").json()["code"] == "not_found"


def test_unknown_fields_round_trip(client):
    data = copy.deepcopy(TWO_SUBNETS)
    data["brandNewTopLevelKey"] = "kept"
    data["sites"][0]["subnets"][0]["containers"][0]["future"] = {"nested": True}
    tid = client.post("/api/v1/topologies", json={"name": "Opaque", "data": data}).json()["id"]
    got = client.get(f"/api/v1/topologies/{tid}").json()["data"]
    assert got["brandNewTopLevelKey"] == "kept"
    assert got["sites"][0]["subnets"][0]["containers"][0]["future"] == {"nested": True}


def test_save_never_rejected_but_reports_diagnostics(client):
    data = copy.deepcopy(TWO_SUBNETS)
    data["sites"][0]["subnets"][0]["containers"][2]["ip"] = "10.0.1.1"  # duplicate of the router
    r = client.post("/api/v1/topologies", json={"name": "Bad", "data": data})
    assert r.status_code == 201
    codes = {d["code"] for d in r.json()["diagnostics"]}
    assert "ip.duplicate" in codes
    v = client.post("/api/v1/topologies/validate", json={"data": data}).json()
    assert v["summary"]["errors"] >= 1
    tid = r.json()["id"]
    assert client.post(f"/api/v1/topologies/{tid}/validate").json()["summary"] == v["summary"]


def test_import_json(client):
    payload = b'{"name":"Imp","topology":{"sites":[],"siteConnections":[]}}'
    r = client.post(
        "/api/v1/topologies/import-json", files={"file": ("t.json", payload, "application/json")}
    )
    assert r.status_code == 201 and r.json()["name"] == "Imp"
    r = client.post(
        "/api/v1/topologies/import-json",
        files={"file": ("t.json", b"not json", "application/json")},
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_json"


def test_plan_export_and_context(client, topology):
    tid = topology["id"]
    plan = client.get(f"/api/v1/topologies/{tid}/plan").json()["plan"]
    assert {n["id"] for n in plan["nodes"]} == {"rA", "swA", "hA", "rB", "swB", "hB"}

    spec = client.get(f"/api/v1/topologies/{tid}/export?format=labspec").json()
    assert (
        spec["labspec_version"] == 1 and spec["topology"]["id"] == tid and len(spec["nodes"]) == 6
    )

    r = client.get(f"/api/v1/topologies/{tid}/export?format=kathara")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    r = client.get(f"/api/v1/topologies/{tid}/export?format=containerlab")
    assert r.status_code == 200 and r.headers["content-disposition"].endswith('containerlab.zip"')
    assert client.get(f"/api/v1/topologies/{tid}/export?format=nope").status_code == 422

    ctx = client.get(f"/api/v1/topologies/{tid}/context").json()
    assert (
        ctx["topology"]["id"] == tid
        and ctx["runtime"]["status"] == "idle"
        and "nodes" in ctx["plan"]
    )


def test_presets_list_and_load(client):
    presets = client.get("/api/v1/presets").json()["presets"]
    assert {p["id"] for p in presets} >= {"two-subnet-demo", "ics-scenario-b"}
    r = client.post("/api/v1/presets/two-subnet-demo/load")
    assert r.status_code == 201 and r.json()["name"]
    assert client.get("/api/v1/presets/../etc").status_code == 404


def test_auth_open_by_default_and_enforced_when_configured(tmp_path):
    with TestClient(create_app(make_settings(tmp_path), FakeEngine())) as c:
        assert c.post("/api/v1/topologies", json={"name": "T", "data": EMPTY}).status_code == 201

    settings = Settings(
        data_dir=tmp_path / "b",
        db_path=tmp_path / "b" / "t.db",
        engine="fake",
        instructor_token="s3cret",
    )
    with TestClient(create_app(settings, FakeEngine())) as c:
        assert c.get("/api/v1/topologies").status_code == 401
        assert c.get("/api/v1/topologies").json()["code"] == "unauthorized"
        assert c.post("/api/v1/topologies", json={"name": "T", "data": EMPTY}).status_code == 401
        assert (
            c.get("/api/v1/topologies", headers={"Authorization": "Bearer nope"}).status_code == 401
        )
        assert (
            c.get("/api/v1/topologies", headers={"Authorization": "Bearer s3cret"}).status_code
            == 200
        )
        assert c.get("/api/v1/topologies?token=s3cret").status_code == 200
        assert c.get("/api/v1/system/health").json()["auth_required"] is True


def test_interfaces_come_from_the_deployed_state(client, topology, wait_jobs):
    tid = topology["id"]
    assert client.get(f"/api/v1/topologies/{tid}/interfaces").json() == {
        "deployed": False,
        "mapping": "none",
        "nodes": {},
        "links": [],
    }
    client.post(f"/api/v1/topologies/{tid}/deploy")
    wait_jobs()
    body = client.get(f"/api/v1/topologies/{tid}/interfaces").json()
    assert body["deployed"] and body["mapping"] == "deployed"
    assert body["nodes"]["hA"] == [
        {
            "name": "eth0",
            "collision_domain": "cd1",
            "connection_id": "c2",
            "peer_node_id": "swA",
            "ip": "10.0.1.5",
        }
    ]
    wan = next(link for link in body["links"] if link["connection_id"] == "c5")
    assert (wan["from"], wan["to"], wan["kind"]) == ("rA", "rB", "subnet")

    # Editing the topology after the deploy doesn't move the deployed mapping.
    rec = client.get(f"/api/v1/topologies/{tid}").json()
    rec["data"]["sites"][0]["subnets"][0]["connections"].reverse()
    client.put(f"/api/v1/topologies/{tid}", json={"data": rec["data"]})
    again = client.get(f"/api/v1/topologies/{tid}/interfaces").json()
    assert again["nodes"]["hA"] == body["nodes"]["hA"]


def test_runtime_lists_activity_and_destroy_stops_it_first(client, topology, wait_jobs):
    tid = topology["id"]
    client.post(f"/api/v1/topologies/{tid}/deploy")
    wait_jobs()
    assert client.get(f"/api/v1/topologies/{tid}/runtime").json()["activity"] == []
    job = client.post(f"/api/v1/topologies/{tid}/destroy").json()
    wait_jobs()
    steps = client.get(f"/api/v1/jobs/{job['id']}").json()["steps"]
    assert [s["name"] for s in steps] == ["stop", "undeploy", "verify"]
    assert steps[0]["message"] == "Nothing running"


def test_ics_scenario_b_preset_loads_and_is_valid(client):
    # The shipped ICS scenario loads cleanly and carries the web-UI ports.
    r = client.post("/api/v1/presets/ics-scenario-b/load")
    assert r.status_code == 201, r.text
    data = r.json()["data"]
    procsim = next(
        c
        for site in data["sites"]
        for sn in site["subnets"]
        for c in sn["containers"]
        if c["id"] == "process-sim"
    )
    assert procsim["webUiPort"] == 8000
    # It ships the tutorials, and every command cell targets a real node.
    node_ids = {
        c["id"] for site in data["sites"] for sn in site["subnets"] for c in sn["containers"]
    }
    assert "engws" in node_ids  # the authorized workstation for the educational tutorial
    titles = {t["title"] for t in data["tutorials"]}
    assert {"IEC-104 attack walkthrough", "Industroyer, step by step"} <= titles
    for tutorial in data["tutorials"]:
        assert tutorial["cells"], "tutorial has cells"
        for cell in tutorial["cells"]:
            if cell["kind"] == "command":
                assert cell["containerId"] in node_ids, cell["containerId"]
    # It validates with no blocking errors (warnings like mirror-before-sync are fine).
    v = client.post("/api/v1/topologies/validate", json={"data": data}).json()
    assert not any(d["severity"] == "error" for d in v["diagnostics"])


def test_ics_scenario_b2_purdue_preset_loads_and_is_valid(client):
    # The revised Purdue/DMZ Industroyer scenario loads cleanly.
    r = client.post("/api/v1/presets/ics-scenario-b2-industroyer-purdue/load")
    assert r.status_code == 201, r.text
    data = r.json()["data"]
    containers = {
        c["id"]: c for site in data["sites"] for sn in site["subnets"] for c in sn["containers"]
    }
    # Internet edge + four Purdue zones, two boundary firewalls, the external
    # adversary and the full DMZ-crossing cast.
    subnet_ids = {sn["id"] for site in data["sites"] for sn in site["subnets"]}
    assert subnet_ids == {"edge", "it-lan", "dmz-lan", "ot-lan", "process"}
    assert {
        "external",
        "fw-it",
        "fw-ot",
        "iot",
        "it-fileserver",
        "gateway",
        "historian",
        "ew",
        "rtu",
    } <= set(containers)
    assert containers["process-sim"]["webUiPort"] == 8000
    assert containers["hmi"]["webUiPort"] == 8080
    # It ships the tutorial, and every command cell targets a real node.
    titles = {t["title"] for t in data["tutorials"]}
    assert "Industroyer — an ICS kill-chain case study" in titles
    for tutorial in data["tutorials"]:
        assert tutorial["cells"], "tutorial has cells"
        for cell in tutorial["cells"]:
            if cell["kind"] == "command":
                assert cell["containerId"] in containers, cell["containerId"]
        # The lab-setup block (headless steps + background traffic) targets real nodes too.
        setup = tutorial.get("setup") or {}
        for step in setup.get("steps", []):
            assert step["containerId"] in containers, step["containerId"]
        for row in setup.get("traffic", []):
            for node_id in [*row.get("from", []), *row.get("to", [])]:
                assert node_id in containers, node_id
    # It validates with no blocking errors (the mirror-before-sync warning is expected).
    v = client.post("/api/v1/topologies/validate", json={"data": data}).json()
    assert not any(d["severity"] == "error" for d in v["diagnostics"])


def test_ics_scenario_b3_preset_loads_and_is_valid(client):
    # The simplified, diversified-intrusion scenario loads cleanly.
    r = client.post("/api/v1/presets/ics-scenario-b3-industroyer/load")
    assert r.status_code == 201, r.text
    data = r.json()["data"]
    containers = {
        c["id"]: c for site in data["sites"] for sn in site["subnets"] for c in sn["containers"]
    }
    # Four Purdue zones (no internet edge: the attacker starts on iot).
    subnet_ids = {sn["id"] for site in data["sites"] for sn in site["subnets"]}
    assert subnet_ids == {"it-lan", "dmz-lan", "ot-lan", "process"}
    assert "external" not in containers
    assert {
        "fw-it",
        "fw-ot",
        "iot",
        "it-fileserver",
        "gateway",
        "historian",
        "ew",
        "rtu",
    } <= set(containers)
    assert containers["process-sim"]["webUiPort"] == 8000
    assert containers["hmi"]["webUiPort"] == 8080
    titles = {t["title"] for t in data["tutorials"]}
    assert "Industroyer — four ways into the plant" in titles
    for tutorial in data["tutorials"]:
        assert tutorial["cells"], "tutorial has cells"
        for cell in tutorial["cells"]:
            if cell["kind"] == "command":
                assert cell["containerId"] in containers, cell["containerId"]
        setup = tutorial.get("setup") or {}
        for step in setup.get("steps", []):
            assert step["containerId"] in containers, step["containerId"]
        for row in setup.get("traffic", []):
            for node_id in [*row.get("from", []), *row.get("to", [])]:
                assert node_id in containers, node_id
    v = client.post("/api/v1/topologies/validate", json={"data": data}).json()
    assert not any(d["severity"] == "error" for d in v["diagnostics"])


def test_summaries_say_which_topologies_hold_a_lab(client, topology, wait_jobs, fake_engine):
    """The library's Running section: a deployed lab holds containers; a deploy
    that failed (status error, cleaned up: no engine state) does not."""
    client.post(f"/api/v1/topologies/{topology['id']}/deploy")
    wait_jobs()
    other = client.post(
        "/api/v1/topologies", json={"name": "Other", "data": copy.deepcopy(TWO_SUBNETS)}
    ).json()
    fake_engine.fail_deploy = True
    client.post(f"/api/v1/topologies/{other['id']}/deploy")
    wait_jobs()
    rows = {t["id"]: t for t in client.get("/api/v1/topologies").json()}
    assert (rows[topology["id"]]["status"], rows[topology["id"]]["holds_lab"]) == ("deployed", True)
    assert (rows[other["id"]]["status"], rows[other["id"]]["holds_lab"]) == ("error", False)


def test_times_are_sent_as_utc(client, topology, wait_jobs):
    # SQLite keeps no zone; a time sent without one is read as local time by a
    # browser, hours off outside UTC.
    from datetime import datetime

    rec = client.get(f"/api/v1/topologies/{topology['id']}").json()
    job = client.post(f"/api/v1/topologies/{topology['id']}/deploy").json()
    wait_jobs()
    job = client.get(f"/api/v1/jobs/{job['id']}").json()
    for value in (rec["created_at"], rec["updated_at"], job["created_at"], job["finished_at"]):
        assert datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset().total_seconds() == 0


@pytest.mark.parametrize(
    ("preset", "blocks", "groups"),
    [
        (
            "dataset-demo-office-under-attack",
            ["a1-benign", "a2-benign", "a3", "a4-recon", "a5", "a6-dos", "a7"],
            ["Servers", "Office uplink"],
        ),
        (
            "dataset-demo-simple",
            ["a1-benign", "a2", "a3", "a4-recon", "a5-dos", "a6"],
            ["Clients", "Servers", "Benign network"],
        ),
    ],
)
def test_dataset_demo_presets_load_with_a_recipe_that_expands(client, preset, blocks, groups):
    from domain.datasets.recipe import expand
    from domain.topology import iter_containers

    r = client.post(f"/api/v1/presets/{preset}/load")
    assert r.status_code == 201
    rec = r.json()
    assert not [d for d in rec["diagnostics"] if d["severity"] == "error"]
    data = rec["data"]
    names = {c["id"]: c["name"] for _, _, c in iter_containers(data)}
    (recipe,) = data["datasets"]
    out = expand(
        recipe, known=set(names), deployed=set(names), max_blocks=200, names=names, data=data
    )
    assert [b["id"] for b in out["blocks"]] == blocks
    assert [g["name"] for g in out["groups"]] == groups


def _destroys_missing(monkeypatch, fake_engine, times):
    """The engine's first ``times`` destroys leave the lab running."""
    monkeypatch.setattr(deployment, "DESTROY_RETRY_S", (0.0, 0.0, 0.0))
    real, calls = fake_engine.destroy, []

    async def destroy(state):
        calls.append(1)
        if len(calls) > times:
            await real(state)

    monkeypatch.setattr(fake_engine, "destroy", destroy)
    return calls


def test_a_node_left_by_destroy_is_removed_again(
    client, topology, wait_jobs, fake_engine, monkeypatch
):
    tid = topology["id"]
    client.post(f"/api/v1/topologies/{tid}/deploy")
    wait_jobs()
    calls = _destroys_missing(monkeypatch, fake_engine, times=2)
    job = client.post(f"/api/v1/topologies/{tid}/destroy").json()
    wait_jobs()
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "succeeded"
    assert len(calls) == 3
    assert client.get(f"/api/v1/topologies/{tid}").json()["status"] == "idle"


def test_a_node_destroy_never_removes_fails_it(
    client, topology, wait_jobs, fake_engine, monkeypatch
):
    tid = topology["id"]
    client.post(f"/api/v1/topologies/{tid}/deploy")
    wait_jobs()
    calls = _destroys_missing(monkeypatch, fake_engine, times=99)
    job = client.post(f"/api/v1/topologies/{tid}/destroy").json()
    wait_jobs()
    done = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert done["status"] == "failed"
    assert "Still running" in done["error"]
    assert len(calls) == 1 + len(deployment.DESTROY_RETRY_S)
    assert client.get(f"/api/v1/topologies/{tid}").json()["status"] == "error"
