"""Dataset recordings and builds end to end on the fake engine: a recipe plays
stage by stage, its ledger and pcaps land, a build follows with labelled
flows and features, and the bundle downloads."""

from __future__ import annotations

import csv
import io
import json
import time
import zipfile

import pytest

from tests.conftest import STUDENT_PASSWORD  # noqa: F401  (documents the classroom fixture)

pytest.importorskip("nfstream")

V1 = "/api/v1"


def _deploy(client, wait_jobs, topology):
    client.post(f"{V1}/topologies/{topology['id']}/deploy")
    wait_jobs()


def _until(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if value := pred():
            return value
        time.sleep(0.02)
    raise AssertionError("condition never became true")


RECIPE = {
    "name": "Demo dataset",
    "recipe_id": "rc1",
    "points": [
        {"id": "hosta", "target": {"kind": "node", "node_id": "hA"}},
        {"id": "linkb", "target": {"kind": "link", "connection_id": "c4", "endpoint": "to"}},
    ],
    "blocks": [
        {
            "id": "poll",
            "name": "Polling",
            "kind": "loop",
            "node": "hB",
            "command": "poll",
            "every_s": 1,
            "timing": {"run": "until_end"},
            "label": "benign",
            "class_name": "poll",
        },
        {
            "id": "bulk",
            "name": "Bulk",
            "kind": "traffic",
            "flows": [{"id": "f1", "client": "hA", "server": "hB"}],
            "timing": {"start": "with", "run": "for", "seconds": 1},
            "label": "benign",
            "class_name": "bulk",
        },
        {"id": "pause", "name": "Pause", "kind": "wait", "timing": {"run": "for", "seconds": 0.3}},
        {
            "id": "scan",
            "name": "Scan",
            "kind": "command",
            "node": "hA",
            "command": "scan",
            "label": "attack",
            "class_name": "recon",
        },
    ],
    "warmup_s": 0.6,
    "tail_s": 0,
    "labeling": {"rules": [{"label": "benign", "class_name": "ping", "protocol": "icmp"}]},
    "outputs": {"window_s": 0.5},
}


def _record(client, topology, body=None):
    return client.post(f"{V1}/topologies/{topology['id']}/datasets/recordings", json=body or RECIPE)


def test_record_then_build_then_download(client, topology, wait_jobs, fake_engine, app):
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "2 hosts up\n")
    r = _record(client, topology)
    assert r.status_code == 202, r.text
    rec = r.json()
    assert [c["id"] for c in rec["captures"]] == ["ha-eth0", "hb-eth0"]
    wait_jobs()

    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded", out["job"]
    res = out["result"]
    assert res["stopped_by"] == "completed" and res["packets"] > 0
    blocks = {b["id"]: b for b in res["blocks"]}
    assert {k: b["status"] for k, b in blocks.items()} == {
        "poll": "cut",
        "bulk": "ok",
        "pause": "ok",
        "scan": "ok",
    }
    # Stages: poll and bulk together, then pause, then scan.
    assert abs(blocks["bulk"]["start_s"] - blocks["poll"]["start_s"]) < 0.5
    assert blocks["pause"]["start_s"] >= blocks["bulk"]["end_s"] - 0.05
    assert blocks["scan"]["start_s"] >= blocks["pause"]["end_s"] - 0.05
    assert all(p["packets"] > 0 and p["file"] for p in res["points"])
    assert [f["name"] for f in out["pcap_files"]] == [p["file"] for p in res["points"]]

    store = app.state.artifacts
    ledger = [
        json.loads(x) for x in store.path(rec["id"], "ledger.ndjson").read_text().splitlines()
    ]
    conns = [e for e in ledger if e["e"] == "conn"]
    assert {c["role"] for c in conns} == {"data", "control"}
    assert all(c["block"] == "bulk" and c["server_node"] == "hB" for c in conns)
    procs = [e for e in ledger if e["e"] == "proc" and e["block"] == "scan"]
    assert [p["state"] for p in procs] == ["start", "end"] and procs[1]["exit"] == 0
    # The marked commands ran marked, and their markers were swept.
    assert any("AE3GIS_BG=ds-" in c[1] for c in fake_engine.calls if c[0] == "exec_output")

    [build] = out["builds"]
    assert build["status"] == "succeeded", build["job"]
    names = {f["name"] for f in build["files"]}
    assert {
        "README.md",
        "manifest.json",
        "labels.json",
        "flows.csv",
        "flows.parquet",
        "windows.csv",
        "counts.csv",
    } <= names
    flows_url = next(f["url"] for f in build["files"] if f["name"] == "flows.csv")
    rows = list(csv.DictReader(io.StringIO(client.get(flows_url).text)))
    assert rows and {r["capture_point"] for r in rows} == {"ha-eth0", "hb-eth0"}
    # The fake capture is each node pinging its neighbour from the start: one
    # long ICMP flow per point that began before any block, so no block can
    # claim it and the ICMP rule labels it. (The activity tiers are covered on
    # a crafted capture in test_datasets_worker.)
    assert {(r["label"], r["label_class"], r["label_tier"]) for r in rows} == {
        ("benign", "ping", "rule")
    }
    assert build["result"]["counts"]["flows"]["benign"] == len(rows)

    z = client.get(f"{V1}/datasets/builds/{build['id']}/download")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    listed = zf.namelist()
    top = listed[0].split("/")[0]
    assert top.startswith("Demo-dataset-")
    assert f"{top}/README.md" in listed and f"{top}/recording/ledger.ndjson" in listed
    assert sum(n.startswith(f"{top}/pcaps/") for n in listed) == 2
    readme = zf.read(f"{top}/README.md").decode()
    assert "# Demo dataset" in readme and "| Scan | `scan` | command |" in readme
    light = client.get(f"{V1}/datasets/builds/{build['id']}/download?pcaps=false")
    assert not any("/pcaps/" in n for n in zipfile.ZipFile(io.BytesIO(light.content)).namelist())


def test_rebuild_with_other_options(client, topology, wait_jobs, fake_engine):
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    rec = _record(client, topology).json()
    wait_jobs()
    r = client.post(
        f"{V1}/datasets/recordings/{rec['id']}/builds",
        json={
            "labeling": {"enabled": False},
            "outputs": {"flows": True, "windows": False, "counts": False, "formats": ["csv"]},
        },
    )
    assert r.status_code == 202, r.text
    wait_jobs()
    b = client.get(f"{V1}/datasets/builds/{r.json()['id']}").json()
    assert b["status"] == "succeeded" and not b["labeled"]
    assert {f["name"] for f in b["files"]} == {"README.md", "manifest.json", "flows.csv"}
    flows_url = next(f["url"] for f in b["files"] if f["name"] == "flows.csv")
    header = client.get(flows_url).text.splitlines()[0]
    assert "label" not in header.split(",") and "capture_point" in header
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert [x["id"] for x in out["builds"]][0] == b["id"] and len(out["builds"]) == 2
    # A rule naming an unknown node is refused.
    bad = client.post(
        f"{V1}/datasets/recordings/{rec['id']}/builds",
        json={"labeling": {"rules": [{"label": "benign", "from_nodes": ["ghost"]}]}},
    )
    assert bad.status_code == 422 and bad.json()["code"] == "unknown_node"


def test_stop_keeps_what_was_recorded_and_still_builds(client, topology, wait_jobs, fake_engine):
    _deploy(client, wait_jobs, topology)
    body = {**RECIPE, "duration_s": 120, "blocks": [RECIPE["blocks"][0]]}
    rec = _record(client, topology, body).json()
    _until(
        lambda: (
            client.get(f"{V1}/datasets/recordings/{rec['id']}").json()["live_state"]
            and client.get(f"{V1}/datasets/recordings/{rec['id']}").json()["live_state"]["blocks"][
                "poll"
            ]["status"]
            == "running"
        )
    )
    assert client.post(f"{V1}/jobs/{rec['id']}/stop").status_code == 202
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded" and out["result"]["stopped_by"] == "user"
    assert out["result"]["blocks"][0]["status"] == "cut"
    assert out["builds"][0]["status"] == "succeeded"
    assert not fake_engine.running_execs  # the loop is gone


def test_the_lab_is_the_recordings(client, topology, wait_jobs, fake_engine):
    tid = topology["id"]
    _deploy(client, wait_jobs, topology)
    bg = client.post(
        f"{V1}/topologies/{tid}/background/runs",
        json={"label": "noise", "items": [{"id": "a", "containerId": "hA", "command": "noise"}]},
    ).json()
    r = _record(client, topology)
    assert r.status_code == 409 and r.json()["code"] == "lab_busy"
    assert r.json()["jobs"] == [{"job_id": bg["id"], "kind": "background", "label": "noise"}]
    client.post(f"{V1}/jobs/{bg['id']}/stop")
    wait_jobs()

    body = {**RECIPE, "duration_s": 120, "blocks": [RECIPE["blocks"][0]]}
    rec = _record(client, topology, body).json()
    again = _record(client, topology, body)
    assert again.status_code == 409 and again.json()["code"] == "recording_active"
    t = client.post(
        f"{V1}/topologies/{tid}/traffic/runs",
        json={"flows": [{"id": "f1", "client": "hA", "server": "hB"}]},
    )
    assert t.status_code == 409 and t.json()["code"] == "recording_active"
    runtime = client.get(f"{V1}/topologies/{tid}/runtime").json()
    assert rec["id"] in [a["job_id"] for a in runtime["activity"]]
    # Destroy stops the recording first; it keeps what it captured.
    client.post(f"{V1}/topologies/{tid}/destroy")
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded" and out["result"]["stopped_by"] == "destroy"
    assert not [s for s in fake_engine.sidecars.values() if s.spec.job_id == rec["id"]]


@pytest.mark.parametrize(
    ("patch", "status", "code"),
    [
        (
            {"blocks": [{"id": "x", "kind": "command", "node": "ghost", "command": "id"}]},
            422,
            "unknown_node",
        ),
        (
            {
                "blocks": [
                    {
                        "id": "x",
                        "kind": "loop",
                        "node": "hA",
                        "command": "id",
                        "timing": {"run": "until_end"},
                    }
                ]
            },
            422,
            "no_end",
        ),
        (
            {"points": [{"id": "p", "target": {"kind": "link", "connection_id": "nope"}}]},
            409,
            "link_not_deployed",
        ),
        (
            {
                "points": [{"id": "p", "target": {"kind": "node", "node_id": "rA"}}] * 1,
                "duration_s": 99999,
            },
            422,
            "too_long",
        ),
    ],
)
def test_bad_recipes(client, topology, wait_jobs, patch, status, code):
    _deploy(client, wait_jobs, topology)
    r = _record(client, topology, {**RECIPE, **patch})
    assert r.status_code == status and r.json()["code"] == code, r.text


def test_not_deployed_and_delete(client, topology, wait_jobs, fake_engine):
    r = _record(client, topology)
    assert r.status_code == 409 and r.json()["code"] == "bad_state"
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    rec = _record(client, topology).json()
    wait_jobs()
    listed = client.get(f"{V1}/topologies/{topology['id']}/datasets/recordings").json()
    assert [x["id"] for x in listed] == [rec["id"]] and listed[0]["recipe"] == {}
    build_id = listed[0]["builds"][0]["id"]
    assert client.delete(f"{V1}/datasets/recordings/{rec['id']}").status_code == 204
    assert client.get(f"{V1}/datasets/recordings/{rec['id']}").status_code == 404
    assert client.get(f"{V1}/datasets/builds/{build_id}").status_code == 404


def test_students_cannot_record(classroom):
    student = classroom.student("alice")
    topo = classroom.create(student)
    r = classroom.client.post(
        f"{V1}/topologies/{topo['id']}/datasets/recordings", json=RECIPE, headers=student
    )
    assert r.status_code == 403 and r.json()["code"] == "staff_only"
    r = classroom.client.get(f"{V1}/topologies/{topo['id']}/datasets/recordings", headers=student)
    assert r.status_code == 403
