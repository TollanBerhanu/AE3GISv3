"""Sidecars and helpers on the fake engine: lifecycle, teardown order, sweeps."""

import asyncio
import json

import pytest

from domain.pcap import PcapSplitter
from engine.base import EngineState, HelperSpec, SidecarSpec
from engine.fake import FakeEngine
from tests.conftest import TWO_SUBNETS


def _deployed(client, wait_jobs, topology) -> EngineState:
    client.post(f"/api/v1/topologies/{topology['id']}/deploy")
    wait_jobs()
    rec = client.get(f"/api/v1/topologies/{topology['id']}").json()
    return EngineState.from_dict(rec["engine_state"])


def _spec(command, node="hA", purpose="capture", job="job1", owner="me") -> SidecarSpec:
    return SidecarSpec(
        node_id=node,
        image="ae3gis.local/nettools",
        command=command,
        purpose=purpose,
        job_id=job,
        owner=owner,
    )


def test_capture_sidecar_streams_a_pcap_until_signalled(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.capture_pps = 1000

    async def run():
        sc = await fake_engine.start_sidecar(state, _spec(["tcpdump", "-i", "eth0", "-w", "-"]))
        out, err = bytearray(), bytearray()
        pump = asyncio.ensure_future(sc.pump(out.extend, err.extend))
        await asyncio.sleep(0.05)
        await sc.signal("SIGINT")
        return await pump, bytes(out), bytes(err)

    code, out, err = client.portal.call(run)
    recs = PcapSplitter().feed(out)
    assert code == 0 and recs and b"packets captured" in err
    assert b"listening on eth0" in err


def _driver(spec: dict, purpose="driver", job="job1") -> HelperSpec:
    return HelperSpec(
        image="ae3gis.local/nettools",
        command=["ae3gis-netns"],
        purpose=purpose,
        job_id=job,
        owner="me",
        pid_host=True,
        cap_add=("SYS_ADMIN",),
        files={"/ae3gis/spec.json": json.dumps(spec).encode()},
    )


def _events(out: bytes) -> list[dict]:
    return [json.loads(line) for line in out.decode().splitlines() if line.strip()]


def test_driver_client_without_a_listening_server_is_refused(
    client, wait_jobs, topology, fake_engine
):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.fail_listen = {"hB"}

    async def run():
        pids = await fake_engine.node_pids(state)
        spec = {
            "mode": "run",
            "procs": [
                {
                    "id": "f1.s",
                    "pid": pids["hB"],
                    "role": "server",
                    "port": 5201,
                    "argv": ["iperf3", "-s"],
                },
                {
                    "id": "f1.c",
                    "pid": pids["hA"],
                    "role": "client",
                    "argv": ["iperf3", "-c", "10.0.2.5", "-t", "1"],
                },
            ],
        }
        helper = await fake_engine.start_helper(_driver(spec))
        out = bytearray()
        return await helper.pump(out.extend, lambda _b: None), _events(bytes(out))

    code, evts = client.portal.call(run)
    ready = next(e for e in evts if e["k"] == "servers_ready")
    assert code == 0 and ready["failed"] == ["f1.s"]
    assert any("Connection refused" in e.get("line", "") for e in evts if e.get("p") == "f1.c")
    assert evts[-1]["k"] == "done"


def test_driver_probes(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.unreachable = {"hB"}

    async def run():
        pids = await fake_engine.node_pids(state)
        probes = [{"node": n, "pid": pids[n], "target": "10.0.1.1"} for n in ("hA", "hB")]
        helper = await fake_engine.start_helper(
            _driver({"mode": "probe", "timeout_s": 2, "probes": probes}, purpose="probe")
        )
        out = bytearray()
        await helper.pump(out.extend, lambda _b: None)
        return _events(bytes(out))

    evts = client.portal.call(run)
    assert [(e["node"], e["ok"]) for e in evts if e["k"] == "probe"] == [
        ("hA", True),
        ("hB", False),
    ]
    assert evts[-1] == {"k": "done", "ok": 1, "failed": 1, "elapsed": 0.01}


def test_destroy_removes_sidecars_before_the_lab(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)

    async def start():
        await fake_engine.start_sidecar(state, _spec(["sleep", "infinity"], purpose="probe"))
        await fake_engine.start_sidecar(
            state, _spec(["sleep", "infinity"], node="rA", purpose="probe")
        )

    client.portal.call(start)
    assert len(fake_engine.sidecars) == 2
    client.post(f"/api/v1/topologies/{topology['id']}/destroy")
    wait_jobs()
    kinds = [c[0] for c in fake_engine.calls]
    assert kinds == ["remove_sidecar", "remove_sidecar", "destroy"]
    assert fake_engine.sidecars == {}


def test_sweeps_by_owner_and_purge(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)

    async def run():
        await fake_engine.start_sidecar(state, _spec(["sleep"], owner="old"))
        await fake_engine.start_sidecar(state, _spec(["sleep"], owner="other"))
        assert {s.owner for s in await fake_engine.list_sidecars(lab_hash=state.lab_hash)} == {
            "old",
            "other",
        }
        assert await fake_engine.remove_sidecars(owner="old") == 1
        await fake_engine.purge(state.lab_hash)
        return await fake_engine.list_sidecars()

    assert client.portal.call(run) == []


def test_startup_sweeps_this_backends_sidecars(tmp_path):
    from fastapi.testclient import TestClient

    from main import create_app
    from tests.conftest import make_settings

    engine = FakeEngine()
    settings = make_settings(tmp_path, instance_id="inst1")
    app = create_app(settings, engine)
    with TestClient(app) as c:
        tid = c.post("/api/v1/topologies", json={"name": "t", "data": TWO_SUBNETS}).json()["id"]
        c.post(f"/api/v1/topologies/{tid}/deploy")
        c.portal.call(app.state.runner.wait_idle)
        state = EngineState.from_dict(c.get(f"/api/v1/topologies/{tid}").json()["engine_state"])

        async def start():
            await engine.start_sidecar(state, _spec(["sleep"], owner="inst1"))
            await engine.start_sidecar(state, _spec(["sleep"], owner="someone-else"))

        c.portal.call(start)
    # A new process with the same instance id removes only its own leftovers.
    with TestClient(create_app(make_settings(tmp_path, instance_id="inst1"), engine)):
        assert [s.spec.owner for s in engine.sidecars.values()] == ["someone-else"]


def test_interfaces_pids_containers_and_runtime_info(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)

    async def run():
        ifaces = await fake_engine.node_interfaces(state, "rA")
        pids = await fake_engine.node_pids(state)
        await fake_engine.start_sidecar(state, _spec(["sleep"]))
        refs = await fake_engine.list_containers()
        info = await fake_engine.node_runtime_info(state)
        return ifaces, pids, refs, info

    ifaces, pids, refs, info = client.portal.call(run)
    assert [(i.name, i.collision_domain) for i in ifaces] == [("eth0", "cd0"), ("eth1", "cd4")]
    assert set(pids) == {"rA", "swA", "hA", "rB", "swB", "hB"} and len(set(pids.values())) == 6
    nodes = [r for r in refs if r.labels.get("app") == "kathara"]
    assert len(nodes) == 6 and all(r.labels["lab_hash"] == state.lab_hash for r in nodes)
    [sidecar] = [r for r in refs if r.labels.get("ae3gis.sidecar") == "1"]
    assert sidecar.labels["ae3gis.purpose"] == "capture"
    assert {i.node_id for i in info} == {"rA", "swA", "hA", "rB", "swB", "hB"}


def test_exec_stream_runs_a_command_and_captures_output(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.exec_results["ip -o addr"] = (0, "eth0 inet 10.0.0.1/24\n")

    async def run():
        ex = await fake_engine.exec_stream(state, "hA", ["sh", "-lc", "ip -o addr"])
        out, err = bytearray(), bytearray()
        code = await ex.pump(out.extend, err.extend)
        return code, bytes(out), bytes(err)

    code, out, err = client.portal.call(run)
    assert code == 0 and b"10.0.0.1/24" in out and not err
    assert ("exec", "ip -o addr") in fake_engine.calls


def test_exec_stream_reports_a_nonzero_exit(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.exec_results["false"] = (3, "")

    async def run():
        ex = await fake_engine.exec_stream(state, "hA", ["sh", "-lc", "false"])
        return await ex.pump(lambda _b: None, lambda _b: None)

    assert client.portal.call(run) == 3


def test_exec_stream_stops_a_long_command_on_signal(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.exec_results["tail -f log"] = (None, "following\n")

    async def run():
        ex = await fake_engine.exec_stream(state, "hA", ["sh", "-lc", "tail -f log"])
        out = bytearray()
        pump = asyncio.ensure_future(ex.pump(out.extend, lambda _b: None))
        await asyncio.sleep(0.02)
        await ex.signal("SIGINT")
        return await pump, bytes(out)

    code, out = client.portal.call(run)
    assert code == -1 and b"following" in out


def test_exec_stream_refuses_a_node_that_is_not_running(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)

    async def run():
        await fake_engine.exec_stream(state, "nope", ["sh", "-lc", "echo hi"])

    with pytest.raises(LookupError):
        client.portal.call(run)


def test_exec_output_buffers_a_commands_output(client, wait_jobs, topology, fake_engine):
    state = _deployed(client, wait_jobs, topology)
    fake_engine.web_ui_pages["hA"] = "<html>ok</html>"

    async def run():
        return await fake_engine.exec_output(state, "hA", ["curl", "-s", "http://127.0.0.1:8000/"])

    code, out, err = client.portal.call(run)
    assert code == 0 and b"<html>ok</html>" in out and err == b""
    assert ("exec_output", "curl -s http://127.0.0.1:8000/") in fake_engine.calls


def test_exec_output_refuses_a_stopped_node(client, wait_jobs, topology, fake_engine):
    import pytest

    state = _deployed(client, wait_jobs, topology)

    async def run():
        await fake_engine.exec_output(state, "ghost", ["echo", "hi"])

    with pytest.raises(LookupError):
        client.portal.call(run)


def test_long_stream_pumps_leave_the_default_executor_free():
    """50 commands that run for as long as a background run lasts must not take
    every thread of asyncio's default executor (the backend would stop answering)."""
    import concurrent.futures
    import threading

    from engine.docker_sidecar import DockerExec

    release = threading.Event()

    class Blocking:
        def __iter__(self):
            release.wait(10)
            return iter(())

        def close(self):
            pass

    class Api:
        def exec_inspect(self, _id):
            return {"ExitCode": 0}

    class Client:
        api = Api()

    async def main():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=2))
        execs = [
            DockerExec(Client(), f"e{i}", Blocking(), "n", f"x{i}", "c", "/tmp/p")
            for i in range(50)
        ]
        pumps = [asyncio.ensure_future(e.pump(lambda _d: None, lambda _d: None)) for e in execs]
        await asyncio.sleep(0.05)
        # Something else needing a worker thread still gets one at once.
        assert await asyncio.wait_for(asyncio.to_thread(lambda: "free"), timeout=2) == "free"
        release.set()
        assert await asyncio.wait_for(asyncio.gather(*pumps), timeout=5) == [0] * 50

    asyncio.run(main())


def test_a_helper_finds_the_backends_data_volume(monkeypatch):
    from engine.kathara import engine as kathara_engine

    class Api:
        def __init__(self, containers, hostnames):
            self._containers = containers
            self._hostnames = hostnames

        def containers(self):
            return self._containers

        def inspect_container(self, cid):
            return {"Config": {"Hostname": self._hostnames.get(cid, "")}}

    class Client:
        def __init__(self, api):
            self.api = api

    vol = {"Type": "volume", "Name": "ae3gis-data", "Destination": "/app/data"}
    other = {"Type": "volume", "Name": "other-data", "Destination": "/app/data"}
    find = kathara_engine.find_data_mount
    # Outside a container the path is the host's own.
    monkeypatch.setattr(kathara_engine.os.path, "exists", lambda p: False)
    assert find(Client(Api([], {})), "/srv/ae3gis/data/artifacts") == (
        "/srv/ae3gis/data/artifacts",
        "/srv/ae3gis/data/artifacts",
    )
    monkeypatch.setattr(kathara_engine.os.path, "exists", lambda p: p == "/.dockerenv")
    one = Client(Api([{"Id": "a", "Mounts": [vol]}], {}))
    assert find(one, "/app/data/artifacts") == ("ae3gis-data", "/app/data")
    # Two instances mount a volume there: ours is the one with our hostname.
    monkeypatch.setattr(kathara_engine.socket, "gethostname", lambda: "ae3gis-backend")
    two = Client(
        Api(
            [{"Id": "x", "Mounts": [other]}, {"Id": "y", "Mounts": [vol]}],
            {"x": "someone-else", "y": "ae3gis-backend"},
        )
    )
    assert find(two, "/app/data/artifacts") == ("ae3gis-data", "/app/data")
    bind = {"Type": "bind", "Source": "/home/u/data", "Destination": "/app/data"}
    assert find(Client(Api([{"Id": "b", "Mounts": [bind]}], {})), "/app/data/x") == (
        "/home/u/data",
        "/app/data",
    )
    # The dev compose: the code bound at /app (listed first), the data volume
    # at /app/data. The files are on the volume, the deepest mount.
    code = {"Type": "bind", "Source": "/Users/u/repo/backend", "Destination": "/app"}
    dev = Client(Api([{"Id": "d", "Mounts": [code, vol]}], {}))
    assert find(dev, "/app/data/artifacts/job") == ("ae3gis-data", "/app/data")
    # Two such instances: ours by hostname, then its deepest mount.
    both = Client(
        Api(
            [{"Id": "x", "Mounts": [code, other]}, {"Id": "y", "Mounts": [code, vol]}],
            {"x": "someone-else", "y": "ae3gis-backend"},
        )
    )
    assert find(both, "/app/data/artifacts/job") == ("ae3gis-data", "/app/data")
    with pytest.raises(LookupError):
        find(Client(Api([{"Id": "c", "Mounts": []}], {})), "/app/data/artifacts")
