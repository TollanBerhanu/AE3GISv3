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
    "groups": [
        {"id": "a", "name": "Subnet A", "members": {"subnets": ["subA"]}},
        {
            "id": "edge",
            "name": "B edge",
            "members": {"subnets": ["subB"]},
            "listen": "edge",
            "filter": {"mode": "except", "protocols": ["arp"]},
            "headers_only": True,
        },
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
    # Subnet A on every device (its router before its switch, each link
    # once); subnet B only where it meets the rest (its router's uplink).
    assert [(c["id"], c["dir"], c["bpf"], c["snaplen"]) for c in rec["captures"]] == [
        ("subnet-a:ra-eth0", "pcaps/subnet-a/ra-eth0", "", 0),
        ("subnet-a:ra-eth1", "pcaps/subnet-a/ra-eth1", "", 0),
        ("subnet-a:ha-eth0", "pcaps/subnet-a/ha-eth0", "", 0),
        ("b-edge:rb-eth1", "pcaps/b-edge/rb-eth1", "not (arp)", 128),
    ]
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
    assert all(p["packets"] > 0 and p["files"] >= 1 for p in res["points"])
    assert {p["status"] for p in res["points"]} == {"stopped"}
    groups = {g["id"]: g for g in res["groups"]}
    assert (groups["a"]["points"], groups["a"]["members"]) == (3, 3)
    assert groups["edge"]["listen"] == "edge" and groups["edge"]["bpf"] == "not (arp)"
    assert [g["folder"] for g in out["groups"]] == ["subnet-a", "b-edge"]
    # The capture went through one helper writing chunks itself.
    [helper] = [h for h in fake_engine.started_helpers if h.purpose == "capture"]
    assert helper.volumes and not fake_engine.started_sidecars
    store_dir = app.state.artifacts.dir(rec["id"])
    assert list((store_dir / "pcaps/subnet-a/ha-eth0").glob("*.pcap"))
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
        "groups/subnet-a/flows.csv",
        "groups/subnet-a/flows.parquet",
        "groups/subnet-a/windows.csv",
        "groups/subnet-a/counts.csv",
        "groups/b-edge/flows.csv",
    } <= names
    flows_file = next(f for f in build["files"] if f["name"] == "groups/subnet-a/flows.csv")
    assert flows_file["group"] == "a"
    rows = list(csv.DictReader(io.StringIO(client.get(flows_file["url"]).text)))
    assert rows and {r["capture_point"] for r in rows} == {"ra-eth0", "ra-eth1", "ha-eth0"}
    # The fake capture is each node pinging its neighbour from the start: one
    # long ICMP flow per point that began before any activity, so none can
    # claim it and the ICMP rule labels it. (The activity tiers are covered on
    # a crafted capture in test_datasets_worker.)
    assert {(r["label"], r["label_tier"]) for r in rows} == {("ping", "rule")}
    [ga, gb] = build["result"]["groups"]
    assert ga["counts"]["flows"]["ping"] == len(rows) == ga["rows"]["flows"]
    assert build["result"]["counts"]["flows"]["ping"] == len(rows) + gb["rows"]["flows"]
    assert build["result"]["labels"] == ["recon", "polling", "bulk", "ping", "normal"]
    windows_url = next(
        f["url"] for f in build["files"] if f["name"] == "groups/subnet-a/windows.csv"
    )
    header = client.get(windows_url).text.splitlines()[0].split(",")
    assert {"label", "labels", "pkts_recon", "pkts_ping", "pkts_normal"} <= set(header)

    z = client.get(f"{V1}/datasets/builds/{build['id']}/download")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    listed = zf.namelist()
    top = listed[0].split("/")[0]
    assert top.startswith("Demo-dataset-")
    assert f"{top}/README.md" in listed and f"{top}/recording/ledger.ndjson" in listed
    pcaps = [n for n in listed if n.startswith(f"{top}/pcaps/")]
    assert {n.split("/")[2] for n in pcaps} == {"subnet-a", "b-edge"} and len(pcaps) >= 4
    assert f"{top}/groups/b-edge/flows.parquet" in listed
    readme = zf.read(f"{top}/README.md").decode()
    assert "# Demo dataset" in readme and "| Host A: scan | `step2-recon` | command |" in readme
    assert "| B edge | `b-edge` | 3 | the group's edge | not (arp) |" in readme
    light = client.get(f"{V1}/datasets/builds/{build['id']}/download?pcaps=false")
    assert not any("/pcaps/" in n for n in zipfile.ZipFile(io.BytesIO(light.content)).namelist())
    # One group's share: its tables and pcaps, the shared files, the recording.
    one = client.get(f"{V1}/datasets/builds/{build['id']}/download?group=edge")
    names = zipfile.ZipFile(io.BytesIO(one.content)).namelist()
    top1 = names[0].split("/")[0]
    assert top1.endswith("-b-edge") and f"{top1}/README.md" in names
    assert not any("subnet-a" in n for n in names)
    assert any(n.startswith(f"{top1}/pcaps/b-edge/") for n in names)
    tables = client.get(f"{V1}/datasets/builds/{build['id']}/download?tables_only=true")
    names = zipfile.ZipFile(io.BytesIO(tables.content)).namelist()
    assert not any("/pcaps/" in n or "/recording/" in n for n in names)
    assert any(n.endswith("groups/subnet-a/flows.csv") for n in names)
    nope = client.get(f"{V1}/datasets/builds/{build['id']}/download?group=ghost")
    assert nope.status_code == 404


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
    assert {f["name"] for f in b["files"]} == {
        "README.md",
        "manifest.json",
        "groups/subnet-a/flows.csv",
        "groups/b-edge/flows.csv",
    }
    flows_url = next(f["url"] for f in b["files"] if f["name"] == "groups/b-edge/flows.csv")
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


def test_a_build_without_the_captured_files_fails_and_says_why(
    client, topology, wait_jobs, fake_engine, app
):
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    rec = _record(client, topology).json()
    wait_jobs()
    # The helper wrote its chunks where the backend does not read (a wrong mount).
    for f in (app.state.artifacts.dir(rec["id"]) / "pcaps").rglob("*.pcap"):
        f.unlink()
    r = client.post(f"{V1}/datasets/recordings/{rec['id']}/builds", json={})
    assert r.status_code == 202, r.text
    wait_jobs()
    b = client.get(f"{V1}/datasets/builds/{r.json()['id']}").json()
    assert b["status"] == "failed"
    assert "packets, but none of its pcap files are" in b["job"]["error"]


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
            {
                "groups": [],
                "capture": [{"id": "p", "target": {"kind": "link", "connection_id": "nope"}}],
            },
            409,
            "empty_group",
        ),
        ({"groups": []}, 422, "no_groups"),
        ({"options": {"duration_s": 999999}}, 422, "too_long"),
        (
            {"groups": [{"name": "Bad", "members": {"nodes": ["hA"]}, "filter": {"ports": ["x"]}}]},
            422,
            None,  # the request itself is refused
        ),
    ],
)
def test_bad_recipes(client, topology, wait_jobs, patch, status, code):
    _deploy(client, wait_jobs, topology)
    r = _record(client, topology, _recipe(**patch))
    assert r.status_code == status and (code is None or r.json()["code"] == code), r.text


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


def test_group_activity_runs_detached_on_every_member(client, topology, wait_jobs, fake_engine):
    _deploy(client, wait_jobs, topology)
    recipe = _recipe(
        groups=[
            {"id": "hosts", "name": "Hosts", "members": {"types": ["workstation"]}},
            {"id": "routers", "name": "Routers", "members": {"types": ["router"]}},
        ],
        background=[
            {
                "id": "browse",
                "kind": "repeat",
                "group": "hosts",
                "to_group": "routers",
                "command": "ping -c1 {target}",
                "every_s": 1,
                "label": "browsing",
            }
        ],
        steps=[],
        options={"warmup_s": 0, "tail_s": 0, "duration_s": 1, "window_s": 0.5},
    )
    rec = _record(client, topology, recipe).json()
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded", out["job"]
    [block] = out["result"]["blocks"]
    assert block["kind"] == "group" and block["devices"] == 2 and block["status"] == "cut"
    started = {node: argv for node, argv in fake_engine.detached}
    assert set(started) == {"hA", "hB"}
    line = started["hA"][-1]
    assert started["hA"][:2] == ["env", f"AE3GIS_BG=ds-{rec['id']}-bg1-browsing"]
    assert line.startswith("set -- ") and "ping -c1 ${target}" in line
    assert {"10.0.1.1", "10.0.2.1"} <= set(line.split(";")[0].split())
    # One start and one end per member in the ledger; the members were swept.
    ledger = client.get(f"{V1}/jobs/{rec['id']}/artifacts/ledger.ndjson").text.splitlines()
    procs = [json.loads(x) for x in ledger if '"proc"' in x]
    assert sorted((p["node"], p["state"]) for p in procs) == [
        ("hA", "end"),
        ("hA", "start"),
        ("hB", "end"),
        ("hB", "start"),
    ]
    swept = [c[1] for c in fake_engine.calls if c[0] == "exec_output"]
    assert any(f"ds-{rec['id']}-bg1-browsing" in c for c in swept)


def test_a_point_that_cannot_start_is_reported_not_fatal(client, topology, wait_jobs, fake_engine):
    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    fake_engine.capture_fail_nodes = {"hA"}
    rec = _record(client, topology).json()
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded"
    status = {p["name"]: p["status"] for p in out["result"]["points"]}
    assert status["ha-eth0"] == "failed" and status["ra-eth0"] == "stopped"
    assert out["result"]["groups"][0]["failed_points"] == 1
    # Every point of a group failing fails the recording.
    fake_engine.capture_fail_nodes = {"rB"}
    rec = _record(client, topology).json()
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "failed" and "B edge did not start" in out["job"]["error"]


def test_a_nearly_full_disk_stops_the_recording(client, topology, wait_jobs, fake_engine, app):
    _deploy(client, wait_jobs, topology)
    rec = _record(client, topology, _recipe(**POLL_ONLY)).json()
    app.state.settings.dataset_min_free_bytes = 10**18  # after admission
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{rec['id']}").json()
    assert out["status"] == "succeeded" and out["result"]["stopped_by"] == "limit:disk"
    assert out["builds"][0]["status"] == "succeeded"
    again = _record(client, topology, _recipe(**POLL_ONLY))
    assert again.status_code == 409 and again.json()["code"] == "low_disk"


def test_little_free_disk_warns_instead_of_refusing(client, topology, wait_jobs, app):
    _deploy(client, wait_jobs, topology)
    app.state.settings.dataset_warn_free_bytes = 10**18
    app.state.settings.dataset_max_bytes = 10**18
    short = {**POLL_ONLY, "options": {"warmup_s": 0, "tail_s": 0, "duration_s": 1}}
    res = _record(client, topology, _recipe(**short))
    assert res.status_code == 202
    warnings = res.json()["warnings"]
    assert len(warnings) == 2 and "of disk is free on the server" in warnings[0]
    assert "byte budget" in warnings[1]
    wait_jobs()
    out = client.get(f"{V1}/datasets/recordings/{res.json()['id']}").json()
    assert out["status"] == "succeeded" and out["warnings"] == warnings


def test_filters_are_checked_before_recording(client, topology):
    url = f"{V1}/topologies/{topology['id']}/datasets/filters/check"
    recipe = _recipe(
        groups=[
            {
                "id": "a",
                "name": "A",
                "members": {"subnets": ["subA"]},
                "filter": {
                    "mode": "only",
                    "protocols": ["tcp"],
                    "peers": [{"kind": "subnet", "id": "subB"}],
                    "ports": ["502"],
                    "direction": "out",
                },
            }
        ]
    )
    r = client.post(url, json={"recipe": recipe, "group": "a", "display": "modbus"})
    assert r.status_code == 200, r.text
    out = r.json()
    # Protocols and ports are one list; peers ANDed to it.
    assert out["compiled"] == "(tcp or port 502) and (net 10.0.2.0/24)"
    assert out["direction"] == "out" and out["error"] == ""
    assert out["bpf"]["ok"] is True and "display" in out
    bad = client.post(url, json={"bpf": "tcp port"}).json()["bpf"]
    if bad["checked"]:
        assert bad["ok"] is False and bad["error"]
    missing = client.post(url, json={"recipe": recipe, "group": "nope"}).json()
    assert missing["error"] == "No group 'nope'"


def test_a_rebuild_can_change_display_filters(client, topology, wait_jobs, fake_engine):
    import shutil

    _deploy(client, wait_jobs, topology)
    fake_engine.exec_results["scan"] = (0, "")
    rec = _record(client, topology).json()
    wait_jobs()
    url = f"{V1}/datasets/recordings/{rec['id']}/builds"
    bad = client.post(url, json={"display_filters": {"ghost": "icmp"}})
    assert bad.status_code == 422 and bad.json()["code"] == "unknown_group"
    r = client.post(url, json={"display_filters": {"a": "icmp.type == 8"}})
    assert r.status_code == 202, r.text
    wait_jobs()
    b = client.get(f"{V1}/datasets/builds/{r.json()['id']}").json()
    assert b["options"]["display_filters"] == {"a": "icmp.type == 8", "edge": ""}
    if shutil.which("tshark") is None:
        assert b["status"] == "failed" and "tshark is not installed" in b["job"]["error"]
    else:
        assert b["status"] == "succeeded"
