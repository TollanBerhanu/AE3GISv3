"""The demo's labs: devices one can type in, without containers. What they print
follows from the lab, so its tutorial and its exercise can be done for real."""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

import pytest

from domain import pulse
from domain.pcap import PcapSplitter
from domain.plan import build_lab_plan
from engine.demo.engine import DemoEngine
from engine.demo.frames import matcher, ping
from engine.demo.shell import Shell, Streams
from services import pulse as pulse_service
from tests.conftest import TWO_SUBNETS
from tests.test_capture_api import _capturing, _start, _until

PRESET = json.loads((Path(__file__).parents[1] / "presets/two-subnet-demo.json").read_text())


@pytest.fixture
def fake_engine() -> DemoEngine:
    engine = DemoEngine()
    engine.start_s = 0
    return engine


class Lab:
    """A deployed lab to run lines in, each as a command of its own shell."""

    def __init__(self, data: dict) -> None:
        self.engine = DemoEngine()
        self.engine.start_s = 0
        self.plan = build_lab_plan(data, "demo")

    async def up(self) -> Lab:
        self.state = await self.engine.deploy(self.plan, lambda _line: None)
        self.devices = self.engine.devices[self.state.lab_hash]
        self.net = self.engine.nets[self.state.lab_hash]
        return self

    async def run(self, node: str, line: str, *, within: float = 10) -> tuple[int, str]:
        said: list[str] = []
        stop = asyncio.Event()
        timer = asyncio.get_running_loop().call_later(within, stop.set)
        code = await Shell(self.devices[node]).run(line, Streams(said.append, said.append, stop))
        timer.cancel()
        return code, "".join(said)


def lab(test):
    """Run an async test on the two-subnet lab."""

    def play():
        async def go():
            await test(await Lab(TWO_SUBNETS).up())

        asyncio.run(go())

    play.__name__ = test.__name__
    return play


# ── the network ──


@lab
async def test_a_packet_crosses_both_routers(lab):
    code, said = await lab.run("hA", "ping -c 1 10.0.2.5")
    assert code == 0 and "ttl=62" in said and "0% packet loss" in said
    _, said = await lab.run("hA", "traceroute -n 10.0.2.5")
    assert re.findall(r"^ ?\d+  (\S+)", said, re.M) == ["10.0.1.1", "10.255.0.2", "10.0.2.5"]


@lab
async def test_addresses_and_routes_are_the_plans(lab):
    _, said = await lab.run("hA", "ip -brief address show eth0")
    assert re.match(r"eth0@if\d+ +UP +10\.0\.1\.5/24", said)
    _, said = await lab.run("hA", "ip route")
    assert said.splitlines()[0] == "default via 10.0.1.1 dev eth0"
    _, said = await lab.run("rA", "ip route get 10.0.2.5")
    assert said.startswith("10.0.2.5 via 10.255.0.2 dev eth1 src 10.255.0.1")


@lab
async def test_a_changed_route_changes_what_answers(lab):
    assert (await lab.run("hA", "ip route del default"))[0] == 0
    assert (await lab.run("hA", "ping -c 1 10.0.2.5")) == (
        2,
        "ping: connect: Network is unreachable\n",
    )
    await lab.run("hA", "ip route add default via 10.0.1.1")
    assert (await lab.run("hA", "ping -c 1 10.0.2.5"))[0] == 0
    # No way back: the packet arrives, and nothing is heard.
    await lab.run("rB", "ip route del 10.0.1.0/24")
    code, said = await lab.run("hA", "ping -c 1 10.0.2.5")
    assert code == 1 and "100% packet loss" in said and "Unreachable" not in said


@lab
async def test_who_says_it_is_unreachable(lab):
    _, said = await lab.run("hA", "ping -c 1 10.0.1.77")
    assert "From 10.0.1.5 icmp_seq=1 Destination Host Unreachable" in said
    _, said = await lab.run("hA", "ping -c 1 192.0.2.1")
    assert "From 10.0.1.1 icmp_seq=1 Destination Net Unreachable" in said
    await lab.run("hB", "ip link set eth0 down")
    _, said = await lab.run("hA", "ping -c 1 10.0.2.5")
    assert "From 10.255.0.2 icmp_seq=1 Destination Host Unreachable" in said


@lab
async def test_link_conditions_delay_and_lose(lab):
    [link] = [x for x in lab.plan.links() if x["connection_id"] == "c5"]
    pids = await lab.engine.node_pids(lab.state)
    end = link["endpoints"][0]
    tc = ["tc", "qdisc", "replace", "dev", end["interface"], "root", "netem"]
    assert lab.engine.tc(pids[end["node"]], [*tc, "delay", "40ms"]) == (0, "")
    _, said = await lab.run("hA", "ping -c 1 10.0.2.5")
    assert 40 <= float(re.search(r"time=([\d.]+)", said).group(1)) < 50
    lab.engine.tc(pids[end["node"]], [*tc, "loss", "100%"])
    assert "100% packet loss" in (await lab.run("hA", "ping -c 1 10.0.2.5"))[1]
    clear = ["tc", "qdisc", "del", "dev", end["interface"], "root"]
    assert lab.engine.tc(pids[end["node"]], clear) == (0, "")
    assert (await lab.run("hA", "ping -c 1 10.0.2.5"))[0] == 0


# ── the shell ──


@lab
async def test_words_quotes_and_what_is_filled_in(lab):
    async def says(line):
        return (await lab.run("hA", line))[1]

    assert await says('X=1; echo "a  b" $X \'$X\' "$(echo hi)"') == "a  b 1 $X hi\n"
    assert await says("cd /srv && pwd; false || echo no; false && echo never") == "/srv\nno\n"
    assert await says("(cd /tmp; pwd); pwd") == "/tmp\n/\n"
    assert await says("echo one > /tmp/f; echo two >> /tmp/f; cat /tmp/f | wc -l") == "2\n"
    assert await says("ls /nope 2>/dev/null; echo $?") == "2\n"
    assert await says("ls /nope > /tmp/all 2>&1; cat /tmp/all") == (
        "ls: cannot access '/nope': No such file or directory\n"
    )
    assert await says("echo /tmp/*") == "/tmp/all /tmp/f\n"


@lab
async def test_what_it_cannot_do_it_says(lab):
    code, said = await lab.run("hA", "zeek -i eth0")
    assert code == 127 and "not in this demo" in said
    code, said = await lab.run("hA", "for i in 1 2; do echo $i; done")
    assert code == 2 and said.count("aren't simulated") == 1
    code, said = await lab.run("hA", "ping --flood 10.0.2.5")
    assert code == 2 and "isn't simulated" in said


@lab
async def test_a_web_server_runs_until_it_is_ended(lab):
    await lab.run("hB", "mkdir -p /srv/site && echo secret > /srv/site/notes.txt")
    assert (await lab.run("hA", "curl -s http://10.0.2.5:8080/"))[0] == 7
    await lab.run("hB", "cd /srv/site && (nohup python3 -m http.server 8080 >/dev/null 2>&1 &)")
    assert "http.server" in (await lab.run("hB", "ps"))[1]
    assert "notes.txt" in (await lab.run("hA", "curl -s http://10.0.2.5:8080/"))[1]
    await lab.run("hB", 'echo "hello from B" > /srv/site/index.html')
    assert await lab.run("hA", "curl -s http://10.0.2.5:8080/") == (0, "hello from B\n")
    assert (await lab.run("hB", "pkill -f http.server"))[0] == 0
    code, said = await lab.run("hA", "curl http://10.0.2.5:8080/")
    assert code == 7 and "Connection refused" in said


@lab
async def test_only_a_runs_own_commands_are_ended(lab):
    from services import marked

    argv = {m: marked.marked_argv(m, "ping 10.0.2.5") for m in ("run-1", "run-2")}
    await lab.engine.exec_detached(lab.state, [("hA", a) for a in argv.values()])
    await lab.run("hA", "ping 10.0.2.5 &")
    await asyncio.sleep(0.05)
    await marked.kill_marked(lab.engine, lab.state, ["hA"], "run-1")
    left = {p.marker for p in lab.devices["hA"].procs.values()}
    assert left == {"run-2", None}
    assert await marked.running_marked(lab.engine, lab.state, ["hA"], "run-2") == {"hA"}
    await lab.engine.destroy(lab.state)
    await asyncio.sleep(0.05)
    assert not lab.devices["hA"].procs


def test_capture_filters():
    frame = ping("10.0.1.5", "10.0.2.5", 1)
    assert all(matcher([f])(frame) for f in ("", "icmp", "host 10.0.2.5 and not tcp", "ip"))
    assert not any(matcher([f])(frame) for f in ("tcp port 80", "src host 10.0.2.5", "udp"))
    with pytest.raises(ValueError):
        matcher(["vlan 3"])


# ── through the app ──


@pytest.fixture
def demo(client, wait_jobs) -> str:
    """The demo's preset, deployed."""
    tid = client.post("/api/v1/presets/two-subnet-demo/load").json()["id"]
    assert client.post(f"/api/v1/topologies/{tid}/deploy").status_code == 202
    wait_jobs()
    assert client.get(f"/api/v1/topologies/{tid}").json()["status"] == "deployed"
    return tid


class Typing:
    def __init__(self, ws) -> None:
        self.ws, self.seen = ws, ""

    def until(self, end: str) -> str:
        """What is shown up to and including ``end``."""
        for _ in range(200):
            if end in self.seen:
                break
            message = self.ws.receive()
            if message["type"] == "websocket.close":
                assert end == "<closed>", self.seen
                return self.seen
            self.seen += message.get("text") or message["bytes"].decode()
        at = self.seen.index(end) + len(end)
        shown, self.seen = self.seen[:at], self.seen[at:]
        return shown

    def type(self, text: str) -> None:
        self.ws.send_text(text)


def test_a_terminal_like_a_real_one(client, demo):
    with client.websocket_connect(f"/api/v1/topologies/ws/{demo}/exec/host-a") as ws:
        t = Typing(ws)
        assert "help" in t.until("\x1b]133;D;0\x07root@host_a:/# ")
        t.type(json.dumps({"type": "resize", "cols": 120, "rows": 30}))
        t.type("echo hx\x7fi\r")
        assert "\x1b]133;C\x07hi\r\n" in t.until("\x1b]133;D;0\x07root@host_a:/# ")
        t.type("\x1b[A\x1b[D\x1b[Do\r")  # the last line again, an o before "hi"
        assert "ohi\r\n" in t.until("D;0\x07root@host_a:/# ").partition("133;C")[2]
        t.type("nope\r")
        t.until("\x1b]133;D;127\x07")
        t.type('echo "two\r')
        t.until("> \x1b]133;P;k=s\x07")
        t.type('lines"\r')
        assert "two\r\nlines\r\n" in t.until("D;0\x07root@host_a:/# ")
        t.type("ping 10.0.2.5\r")
        t.until("icmp_seq=1")
        t.type("\x03")
        assert "ping statistics" in t.until("\x1b]133;D;0\x07")
        t.type("cd /s\t\r")
        t.until("root@host_a:/srv# ")
        t.type("exit\r")
        t.until("<closed>")


def test_a_destroyed_lab_ends_its_terminals(client, demo, wait_jobs):
    with client.websocket_connect(f"/api/v1/topologies/ws/{demo}/exec/host-a") as ws:
        t = Typing(ws)
        t.until("# ")
        client.post(f"/api/v1/topologies/{demo}/destroy")
        t.until("<closed>")
    wait_jobs()


def test_the_demos_exercise_can_be_solved(client, demo, wait_jobs):
    """Every solution is played and every check looked at, as on a real lab."""
    exercise = PRESET["exercises"][0]
    path = f"/api/v1/topologies/{demo}/exercise-test"
    r = client.post(path, json=exercise)
    assert r.status_code == 202, r.text
    wait_jobs()
    end = time.monotonic() + 30
    while (out := client.get(path).json())["running"] and time.monotonic() < end:
        time.sleep(0.05)
    assert {g["status"] for g in out["goals"]} <= {"ok", "question"}, out


def test_saved_devices_keep_their_files(client, demo, wait_jobs, fake_engine):
    def files():
        [devices] = fake_engine.devices.values()
        return devices["host-b"].files

    files().write("/srv/notes.txt", "kept")
    client.post(f"/api/v1/topologies/{demo}/destroy?save=true")
    wait_jobs()
    assert not fake_engine.devices
    client.post(f"/api/v1/topologies/{demo}/deploy")
    wait_jobs()
    assert files().read("/srv/notes.txt") == "kept"
    client.post(f"/api/v1/topologies/{demo}/destroy")
    wait_jobs()


def test_a_capture_sees_what_crosses_the_link(client, demo, fake_engine):
    [wan] = [c["id"] for c in PRESET["topology"]["sites"][0]["subnetConnections"]]
    cap = _start(client, demo, target={"kind": "link", "connection_id": wan}, filter="icmp").json()
    _capturing(client, cap["id"])
    [devices] = fake_engine.devices.values()

    async def ping_once():
        said: list[str] = []
        io = Streams(said.append, said.append, asyncio.Event())
        await Shell(devices["host-a"]).run("curl -s 10.0.2.5; ping -c 2 10.0.2.5", io)

    client.portal.call(ping_once)
    _until(
        client,
        lambda: client.get(f"/api/v1/captures/{cap['id']}").json()["stats"]["packets"] == 4,
    )
    client.post(f"/api/v1/jobs/{cap['id']}/stop")
    _until(
        client,
        lambda: client.get(f"/api/v1/captures/{cap['id']}").json()["job"]["status"] == "succeeded",
    )
    pcap = client.get(f"/api/v1/captures/{cap['id']}/pcap").content
    assert len(list(PcapSplitter().feed(pcap))) == 4


def test_links_move_while_a_ping_runs(client, demo, fake_engine, wait_jobs, monkeypatch):
    monkeypatch.setattr(pulse_service, "LINGER_S", 0.05)
    monkeypatch.setattr(pulse_service, "REFRESH_S", 0.05)
    monkeypatch.setattr(pulse, "DEPLOY_GRACE_S", -60.0)  # used the moment it is deployed
    fake_engine.monitor_interval = 0.02
    [devices] = fake_engine.devices.values()

    with client.websocket_connect(f"/api/v1/topologies/ws/{demo}/pulse") as ws:

        def until(pred):
            for _ in range(500):
                msg = ws.receive_json()
                if msg["type"] == "pulse" and pred(msg):
                    return msg
            raise AssertionError("never seen")

        until(lambda m: not m["links"])
        io = Streams(lambda _t: None, lambda _t: None, asyncio.Event())
        shell = Shell(devices["host-a"])
        run = client.portal.start_task_soon(shell.run, "ping 10.0.2.5", io)
        msg = until(lambda m: len(m["links"]) == 5 and m["nodes"])
        assert set(msg["links"].values()) == {"both"}
        assert [p["name"] for p in msg["nodes"]["host-a"]] == ["ping"]
        client.portal.call(io.stop.set)
        run.result(timeout=5)
        until(lambda m: not m["links"] and not m["nodes"])
