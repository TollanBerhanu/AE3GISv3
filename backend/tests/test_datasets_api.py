"""Dataset recordings and builds end to end on the fake engine: a recipe's
background runs from the start, its steps one after another, its ledger and
pcaps land, a build follows with labelled flows and features, and the bundle
downloads. A recipe saved in the topology records by id."""

from __future__ import annotations

import copy
import csv
import io
import json
import time
import zipfile

import pytest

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
    "id": "rc1",
    "name": "Demo dataset",
    "capture": [
        {"id": "hosta", "target": {"kind": "node", "node_id": "hA"}},
        {"id": "linkb", "target": {"kind": "link", "connection_id": "c4", "endpoint": "to"}},
    ],
    "background": [
        {
            "id": "poll",
            "kind": "repeat",
            "node": "hB",
            "command": "poll",
            "every_s": 1,
            "label": "polling",
        },
        {
            "id": "bulk",
            "kind": "traffic",
            "label": "bulk",
            "flows": [{"id": "f1", "client": "hA", "server": "hB"}],
        },
    ],
    "steps": [
        {"id": "pause", "kind": "wait", "seconds": 0.3},
        {"id": "scan", "kind": "command", "node": "hA", "command": "scan", "label": "recon"},
    ],
    "labels": [{"name": "recon"}, {"name": "polling"}],
    "default_label": "normal",
    "rules": [{"label": "ping", "protocol": "icmp"}],
    "options": {"warmup_s": 0.6, "tail_s": 0, "window_s": 0.5},
}


def _recipe(**patch):
    r = copy.deepcopy(RECIPE)
    r.update(patch)
    return r


def _record(client, topology, recipe=None, **body):
    payload = body or {"recipe": recipe or RECIPE}
    return client.post(f"{V1}/topologies/{topology['id']}/datasets/recordings", json=payload)


def test_record_then_build_then_download(client, topology, wait_jobs, fake_engine, app):
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "2 hosts up\n")
    r = _record(client, topology)
    assert r.status_code == 202, r.text
    rec = r.json()
    assert [c["id"] for c in rec["captures"]] == ["ha-eth0", "hb-eth0"]
    assert rec["recipe_id"] == "rc1"
    wait_jobs()

    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded", out["job"]
    res = out["result"]
    assert res["stopped_by"] == "completed" and res["packets"] > 0
    blocks = {b["id"]: b for b in res["blocks"]}
    assert {k: (b["status"], b["label"]) for k, b in blocks.items()} == {
        "bg1-polling": ("cut", "polling"),
        "bg2-bulk": ("cut", "bulk"),
        "step1": ("ok", ""),
        "step2-recon": ("ok", "recon"),
    }
    assert blocks["step2-recon"]["name"] == "Host A: scan"
    # The background together from the start, then one step after another.
    assert abs(blocks["bg2-bulk"]["start_s"] - blocks["bg1-polling"]["start_s"]) < 0.5
    assert blocks["step1"]["start_s"] >= blocks["bg2-bulk"]["start_s"] - 0.05
    assert blocks["step2-recon"]["start_s"] >= blocks["step1"]["end_s"] - 0.05
    assert all(p["packets"] > 0 and p["file"] for p in res["points"])
    assert [f["name"] for f in out["pcap_files"]] == [p["file"] for p in res["points"]]
    # The recipe as recorded: what the editor sent, and the label order.
    assert out["recipe"]["source"]["name"] == "Demo dataset"
    # Listed labels first, then the ones only activities and rules use.
    assert out["recipe"]["labeling"]["labels"] == ["recon", "polling", "bulk", "ping"]

    store = app.state.artifacts
    ledger = [
        json.loads(x) for x in store.path(rec["id"], "ledger.ndjson").read_text().splitlines()
    ]
    conns = [e for e in ledger if e["e"] == "conn"]
    assert {c["role"] for c in conns} == {"data", "control"}
    assert all(c["block"] == "bg2-bulk" and c["server_node"] == "hB" for c in conns)
    procs = [e for e in ledger if e["e"] == "proc" and e["block"] == "step2-recon"]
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
    # long ICMP flow per point that began before any activity, so none can
    # claim it and the ICMP rule labels it. (The activity tiers are covered on
    # a crafted capture in test_datasets_worker.)
    assert {(r["label"], r["label_tier"]) for r in rows} == {("ping", "rule")}
    assert build["result"]["counts"]["flows"]["ping"] == len(rows)
    assert build["result"]["labels"] == ["recon", "polling", "bulk", "ping", "normal"]
    windows_url = next(f["url"] for f in build["files"] if f["name"] == "windows.csv")
    header = client.get(windows_url).text.splitlines()[0].split(",")
    assert {"label", "labels", "pkts_recon", "pkts_ping", "pkts_normal"} <= set(header)

    z = client.get(f"{V1}/datasets/builds/{build['id']}/download")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    listed = zf.namelist()
    top = listed[0].split("/")[0]
    assert top.startswith("Demo-dataset-")
    assert f"{top}/README.md" in listed and f"{top}/recording/ledger.ndjson" in listed
    assert sum(n.startswith(f"{top}/pcaps/") for n in listed) == 2
    readme = zf.read(f"{top}/README.md").decode()
    assert "# Demo dataset" in readme and "| Host A: scan | `step2-recon` | command |" in readme
    light = client.get(f"{V1}/datasets/builds/{build['id']}/download?pcaps=false")
    assert not any("/pcaps/" in n for n in zipfile.ZipFile(io.BytesIO(light.content)).namelist())


def test_a_saved_recipe_records_by_id_or_name(client, topology, wait_jobs, fake_engine):
    data = dict(topology["data"])
    data["datasets"] = [_recipe(id="saved-1", name="Saved one")]
    r = client.put(
        f"{V1}/topologies/{topology['id']}", json={"data": data, "version": topology["version"]}
    )
    assert r.status_code == 200, r.text
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    for key in ("saved-1", "Saved one"):
        rec = _record(client, topology, recipe_id=key)
        assert rec.status_code == 202, rec.text
        assert rec.json()["name"] == "Saved one"
        wait_jobs()
    missing = _record(client, topology, recipe_id="nope")
    assert missing.status_code == 422 and missing.json()["code"] == "unknown_recipe"
    both = client.post(
        f"{V1}/topologies/{topology['id']}/datasets/recordings",
        json={"recipe": RECIPE, "recipe_id": "saved-1"},
    )
    assert both.status_code == 422


def test_rebuild_with_other_labels_and_options(client, topology, wait_jobs, fake_engine):
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    rec = _record(client, topology).json()
    wait_jobs()
    r = client.post(
        f"{V1}/datasets/recordings/{rec['id']}/builds",
        json={
            "labeled": False,
            "options": {"flows": True, "windows": False, "counts": False, "formats": ["csv"]},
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
    # Other label order, default and rules: the activities keep their labels.
    r = client.post(
        f"{V1}/datasets/recordings/{rec['id']}/builds",
        json={
            "labels": [{"name": "polling"}, {"name": "recon"}],
            "default_label": "other",
            "rules": [{"label": "icmp-noise", "protocol": "icmp"}],
        },
    )
    assert r.status_code == 202, r.text
    wait_jobs()
    b2 = client.get(f"{V1}/datasets/builds/{r.json()['id']}").json()
    assert b2["result"]["labels"] == ["polling", "recon", "bulk", "icmp-noise", "other"]
    assert b2["result"]["counts"]["flows"]["icmp-noise"] > 0
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert [x["id"] for x in out["builds"]][0] == b2["id"] and len(out["builds"]) == 3
    # A rule naming an unknown node is refused.
    bad = client.post(
        f"{V1}/datasets/recordings/{rec['id']}/builds",
        json={"rules": [{"label": "x", "from_nodes": ["ghost"]}]},
    )
    assert bad.status_code == 422 and bad.json()["code"] == "unknown_node"


POLL_ONLY = {
    "background": [RECIPE["background"][0]],
    "steps": [],
    "options": {"warmup_s": 0.6, "tail_s": 0, "duration_s": 120},
}


def test_stop_keeps_what_was_recorded_and_still_builds(client, topology, wait_jobs, fake_engine):
    _deploy(client, wait_jobs, topology)
    rec = _record(client, topology, _recipe(**POLL_ONLY)).json()

    def polling() -> bool:
        live = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()["live_state"]
        return bool(live) and live["blocks"]["bg1-polling"]["status"] == "running"

    _until(polling)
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

    rec = _record(client, topology, _recipe(**POLL_ONLY)).json()
    again = _record(client, topology, _recipe(**POLL_ONLY))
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
            {"steps": [{"id": "x", "kind": "command", "node": "ghost", "command": "id"}]},
            422,
            "unknown_node",
        ),
        ({"steps": [], "options": {}}, 422, "no_end"),
        (
            {"capture": [{"id": "p", "target": {"kind": "link", "connection_id": "nope"}}]},
            409,
            "link_not_deployed",
        ),
        ({"options": {"duration_s": 99999}}, 422, "too_long"),
    ],
)
def test_bad_recipes(client, topology, wait_jobs, patch, status, code):
    _deploy(client, wait_jobs, topology)
    r = _record(client, topology, _recipe(**patch))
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
        f"{V1}/topologies/{topo['id']}/datasets/recordings",
        json={"recipe": RECIPE},
        headers=student,
    )
    assert r.status_code == 403 and r.json()["code"] == "staff_only"
    r = classroom.client.get(f"{V1}/topologies/{topo['id']}/datasets/recordings", headers=student)
    assert r.status_code == 403
