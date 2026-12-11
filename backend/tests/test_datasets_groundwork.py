"""What dataset recordings build on: scoped process markers, a lab owned by
its recording (the other drivers refused), captures as reusable sessions, and
dataset artifacts kept out of garbage collection."""

from __future__ import annotations

import os
import time

import pytest

from db.models import Job
from engine.base import EngineState
from engine.fake_tools import IperfArgs, iperf_start
from services import activity, jobs, marked
from services.artifacts import ArtifactStore
from services.capture import CaptureSession
from tests.agent_helpers import call_tool

# ── markers ─────────────────────────────────────────────────────────────


def test_marked_argv_puts_the_marker_in_the_shells_environment():
    assert marked.marked_argv("ds-abc-b1", "nmap -sn 10.0.1.0/24") == [
        "env",
        "AE3GIS_BG=ds-abc-b1",
        "sh",
        "-lc",
        "nmap -sn 10.0.1.0/24",
    ]


@pytest.mark.parametrize("bad", ["", "a b", "x'y", "a;b", "$(id)", "a" * 200])
def test_marker_values_are_restricted(bad):
    with pytest.raises(ValueError):
        marked.marked_argv(bad, "true")
    with pytest.raises(ValueError):
        marked.kill_script(bad)


def test_kill_scripts_match_all_one_or_a_prefix():
    assert "grep -q '^AE3GIS_BG='" in marked.kill_script()
    assert "grep -qxF 'AE3GIS_BG=ds-1-b2'" in marked.kill_script("ds-1-b2")
    # Regex metacharacters allowed in values are escaped for the prefix match.
    assert "grep -q '^AE3GIS_BG=ds-1\\.x'" in marked.kill_script("ds-1.x", prefix=True)
    for script in (marked.kill_script(), marked.kill_script("v1")):
        assert script.startswith("for p in /proc/[0-9]*;") and script.endswith("done; true")


def test_count_scripts_count_one_value():
    script = marked.count_script("ds-1-b2")
    assert "grep -qxF 'AE3GIS_BG=ds-1-b2'" in script and script.endswith('echo "$n"')
    with pytest.raises(ValueError):
        marked.count_script("a b")


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="needs /proc (Linux)")
def test_count_script_sees_a_marked_process():
    import subprocess

    value = f"ds-test-{os.getpid()}"
    child = subprocess.Popen(["env", f"AE3GIS_BG={value}", "sleep", "30"])
    try:
        out = subprocess.run(
            ["sh", "-c", marked.count_script(value)], capture_output=True, text=True, check=True
        )
        assert out.stdout.strip() == "1"
        child.kill()
        child.wait()
        out = subprocess.run(
            ["sh", "-c", marked.count_script(value)], capture_output=True, text=True, check=True
        )
        assert out.stdout.strip() == "0"
    finally:
        child.kill()


def test_background_keeps_its_names():
    from services import background

    assert background.KILL_MARKED == marked.kill_script()
    assert background.marked_argv("abc123", "poll")[:2] == ["env", "AE3GIS_BG=abc123"]


# ── a recording owns its lab ────────────────────────────────────────────


def _deploy(client, wait_jobs, topology):
    client.post(f"/api/v1/topologies/{topology['id']}/deploy")
    wait_jobs()


def _fake_recording(app, topology_id: str, status: str = "running") -> str:
    with app.state.session_factory() as db:
        job = jobs.create_job(
            db,
            activity.RECORDING_KIND,
            subject=f"dataset:{topology_id}",
            topology_id=topology_id,
            params={"label": "Modbus attack", "node_ids": ["hA"], "connection_ids": []},
        )
        job.status = status
        db.commit()
        return job.id


def test_drivers_are_refused_while_a_dataset_records(client, app, wait_jobs, topology):
    tid = topology["id"]
    _deploy(client, wait_jobs, topology)
    rec = _fake_recording(app, tid)

    r = client.post(
        f"/api/v1/topologies/{tid}/traffic/runs",
        json={"flows": [{"id": "f1", "client": "hA", "server": "hB"}], "duration_s": 5},
    )
    assert r.status_code == 409 and r.json()["code"] == "recording_active", r.text
    assert r.json()["job_id"] == rec and "Modbus attack" in r.json()["detail"]

    r = client.post(
        f"/api/v1/topologies/{tid}/scenario/steps/run",
        json={"containerId": "hA", "script": "true"},
    )
    assert r.status_code == 409 and r.json()["code"] == "recording_active", r.text

    r = client.post(
        f"/api/v1/topologies/{tid}/background/runs",
        json={"items": [{"id": "a", "containerId": "hA", "command": "poll"}]},
    )
    assert r.status_code == 409 and r.json()["code"] == "recording_active", r.text

    out = call_tool(client, app, "run_in_node", topology_id=tid, node="hA", command="true")
    assert out.is_error and "recording_active" in out.text

    # Passive jobs are fine: a capture still starts.
    r = client.post(
        f"/api/v1/topologies/{tid}/captures",
        json={"target": {"kind": "interface", "node_id": "hA", "interface": "eth0"}},
    )
    assert r.status_code in (200, 202), r.text
    client.post(f"/api/v1/jobs/{r.json()['id']}/stop")

    # Once the recording is over, the drivers run again.
    with app.state.session_factory() as db:
        db.get(Job, rec).status = "succeeded"
        db.commit()
    r = client.post(
        f"/api/v1/topologies/{tid}/background/runs",
        json={"items": [{"id": "a", "containerId": "hA", "command": "poll"}]},
    )
    assert r.status_code == 202, r.text
    client.post(f"/api/v1/jobs/{r.json()['id']}/stop")
    wait_jobs()


def test_a_recording_is_activity_and_sees_what_drives_the_lab(client, app, wait_jobs, topology):
    tid = topology["id"]
    _deploy(client, wait_jobs, topology)
    r = client.post(
        f"/api/v1/topologies/{tid}/background/runs",
        json={"label": "poller", "items": [{"id": "a", "containerId": "hA", "command": "poll"}]},
    )
    bg = r.json()["id"]
    with app.state.session_factory() as db:
        busy = activity.busy_for_recording(db, tid)
        assert busy == [{"job_id": bg, "kind": "background", "label": "poller"}]
    client.post(f"/api/v1/jobs/{bg}/stop")
    wait_jobs()

    rec = _fake_recording(app, tid)
    runtime = client.get(f"/api/v1/topologies/{tid}/runtime").json()
    assert [a["job_id"] for a in runtime["activity"]] == [rec]
    with app.state.session_factory() as db:
        assert activity.busy_for_recording(db, tid) == []
        assert activity.recording_for(db, tid).id == rec


# ── captures as sessions ───────────────────────────────────────────────


def test_capture_sessions_start_together_and_stop_cleanly(client, app, wait_jobs, topology):
    tid = topology["id"]
    _deploy(client, wait_jobs, topology)
    runtime = client.get(f"/api/v1/topologies/{tid}/interfaces").json()
    assert runtime["deployed"]
    with app.state.session_factory() as db:
        from db.models import Topology

        topo = db.get(Topology, tid)
        state = EngineState.from_dict(topo.engine_state)
    from domain.links import resolve_target

    store = app.state.artifacts
    endpoints = [
        resolve_target(state.links, {"kind": "interface", "node_id": n, "interface": "eth0"})
        for n in ("hA", "hB")
    ]

    async def go():
        sessions = [
            CaptureSession(
                app.state.engine,
                state,
                ep.to_dict(),
                store.path("rec1", f"capture-{i}.pcap", create_dir=True),
                image="ae3gis.local/nettools",
                job_id="rec1",
                owner="test",
                purpose="dataset",
                max_bytes=10_000_000,
            )
            for i, ep in enumerate(endpoints)
        ]
        for s in sessions:
            await s.check_attached()
            await s.start()
        ready = [await s.wait_ready(5.0) for s in sessions]
        import asyncio

        await asyncio.sleep(0.2)
        codes = [await s.stop() for s in sessions]
        stats = [s.stats() for s in sessions]
        for s in sessions:
            await s.remove()
            s.close()
        return ready, codes, stats

    ready, codes, stats = client.portal.call(go)
    assert ready == [True, True]
    assert codes == [0, 0]
    assert all(st["packets"] > 0 and st["file_bytes"] > 24 for st in stats)
    for i in range(2):
        assert store.path("rec1", f"capture-{i}.pcap").read_bytes()[:4] == b"\xd4\xc3\xb2\xa1"


def test_a_failing_capture_point_is_not_ready(client, app, wait_jobs, topology, fake_engine):
    tid = topology["id"]
    _deploy(client, wait_jobs, topology)
    fake_engine.fail_sidecar["dataset"] = "tcpdump: eth0: No such device exists"
    with app.state.session_factory() as db:
        from db.models import Topology

        state = EngineState.from_dict(db.get(Topology, tid).engine_state)
    from domain.links import resolve_target

    ep = resolve_target(state.links, {"kind": "interface", "node_id": "hA", "interface": "eth0"})

    async def go():
        s = CaptureSession(
            app.state.engine,
            state,
            ep.to_dict(),
            app.state.artifacts.path("rec2", "capture-0.pcap", create_dir=True),
            image="ae3gis.local/nettools",
            job_id="rec2",
            owner="test",
            purpose="dataset",
            max_bytes=10_000_000,
        )
        await s.start()
        ok = await s.wait_ready(5.0)
        await s.stop()
        await s.remove()
        s.close()
        return ok, s.relay.stderr

    ok, stderr = client.portal.call(go)
    assert ok is False and "No such device" in stderr


# ── the fake iperf3 names its connections (exact flow labels) ───────────


def test_fake_iperf_start_names_connections_like_the_real_one():
    import json

    args = IperfArgs(["iperf3", "-c", "10.0.2.5", "-p", "5203", "-P", "2"])
    client = json.loads(iperf_start(args, client=True, client_host="10.0.1.5", client_port=41000))
    server = json.loads(iperf_start(args, client=False, client_host="10.0.1.5", client_port=41000))
    assert [(c["local_port"], c["remote_port"]) for c in client["data"]["connected"]] == [
        (41001, 5203),
        (41002, 5203),
    ]
    assert server["data"]["accepted_connection"] == {"host": "10.0.1.5", "port": 41000}
    assert {c["remote_port"] for c in server["data"]["connected"]} == {41001, 41002}


# ── dataset artifacts are kept ──────────────────────────────────────────


def test_gc_keeps_dataset_jobs(tmp_path, monkeypatch):
    from main import KEPT_ARTIFACT_KINDS

    assert set(KEPT_ARTIFACT_KINDS) == {"dataset_record", "dataset_build"}
    store = ArtifactStore(tmp_path)
    past = time.time() - 90 * 86400
    for job_id in ("rec1", "cap1"):
        p = store.path(job_id, "x.pcap", create_dir=True)
        p.write_bytes(b"x")
        os.utime(p, (past, past))
        os.utime(p.parent, (past, past))
    assert store.gc(30, keep={"rec1"}) == 1
    assert store.list("rec1") and not store.list("cap1")
    assert store.path("rec1", "flows.parquet").suffix == ".parquet"
