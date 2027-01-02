"""The fake engine's helper containers: a collector, a netns driver and the
dataset capture helper.

They print what the real helpers (``tools/nettools/ae3gis_collect.py`` and
``ae3gis_netns.py``) print, driven by the fake engine's labs instead of a
kernel, so the monitor, traffic, benchmark and dataset services run unchanged
on ``AE3GIS_ENGINE=fake``. The capture helper really writes pcap chunks (pings
between each point's node and its peer) where the spec says, as tcpdump would.

The collector's host memory falls by ``FakeEngine.fake_mem_per_node`` for
every running node (plus a fixed base), so marginal-memory math has a known
answer; nodes in ``oom_nodes`` report a new OOM kill every sweep.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import time
import uuid
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from domain.pcap import global_header, record
from engine import fake_tools as tools
from engine.base import HelperSpec

if TYPE_CHECKING:
    from engine.fake import FakeEngine

GiB = 1024**3


def fake_container_id(key: str) -> str:
    """A stable 64-hex container id for a fake node/sidecar/helper."""
    return hashlib.sha256(key.encode()).hexdigest()


def arg(argv: list[str], flag: str, default: str | None = None) -> str | None:
    return (
        argv[argv.index(flag) + 1] if flag in argv and argv.index(flag) + 1 < len(argv) else default
    )


class FakeHelper:
    """A helper whose output is produced by a task instead of a container."""

    def __init__(self, engine: FakeEngine, spec: HelperSpec) -> None:
        self.engine = engine
        self.spec = spec
        self.node_id = ""
        self.name = f"ae3gis-{spec.purpose}-{spec.job_id[:8]}-{uuid.uuid4().hex[:4]}"
        self.id = fake_container_id(self.name)
        self.status = "running"
        self.signalled = asyncio.Event()
        self._out: asyncio.Queue[tuple[str, bytes] | int] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self.exit_code: int | None = None

    def emit(self, stream: str, data: bytes) -> None:
        self._out.put_nowait((stream, data))

    def line(self, obj: dict[str, Any]) -> None:
        self.emit("stdout", (json.dumps(obj, separators=(",", ":")) + "\n").encode())

    def exit(self, code: int) -> None:
        if self.exit_code is None:
            self.exit_code = code
            self.status = "exited"
            self._out.put_nowait(code)

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._guarded())

    async def _guarded(self) -> None:
        try:
            fail = self.engine.fail_helper.get(self.spec.purpose)
            if fail:
                self.emit("stderr", (fail + "\n").encode())
                self.exit(1)
                return
            await self.run()
        except asyncio.CancelledError:
            self.exit(-1)

    async def run(self) -> None:
        await self.signalled.wait()
        self.exit(0)

    async def sleep(self, seconds: float) -> bool:
        """Sleep unless signalled first; True if signalled."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.signalled.wait(), timeout=max(seconds, 0.001))
        return self.signalled.is_set()

    # Sidecar protocol
    async def pump(
        self, on_stdout: Callable[[bytes], None], on_stderr: Callable[[bytes], None]
    ) -> int:
        try:
            while True:
                item = await self._out.get()
                if isinstance(item, int):
                    return item
                stream, data = item
                (on_stdout if stream == "stdout" else on_stderr)(data)
        except asyncio.CancelledError:
            await self.remove()
            raise

    async def signal(self, sig: str = "SIGINT") -> None:
        self.signalled.set()

    async def exec(self, cmd: list[str], timeout: float = 5.0) -> tuple[int, str]:
        if "--version" in " ".join(cmd):
            return 0, "iperf 3.19.1 (fake)\n"
        return 0, ""

    async def remove(self) -> None:
        self.engine.helpers.pop(self.name, None)
        self.engine.calls.append(("remove_helper", self.name))
        self.signalled.set()
        if self._task and not self._task.done():
            self._task.cancel()
        self.exit(-1)


class FakeCollector(FakeHelper):
    """Prints ``ae3gis-collect`` sweeps for every fake container."""

    NCPU = 8
    CLK_TCK = 100

    def __init__(self, engine: FakeEngine, spec: HelperSpec) -> None:
        super().__init__(engine, spec)
        self.cpu = [0] * 8
        self.psi_total = 0
        self.oom: dict[str, int] = {}  # node -> OOM kills so far (grows while in oom_nodes)
        self.last = time.monotonic()
        # --procs (the live lab view): counters move only where there is traffic.
        self.procs_mode = "--procs" in spec.command
        self.btime = int(time.time()) - 3600
        self.pid_seq = 1000
        self.flow: dict[tuple[str, str], int] = {}  # (node, iface) -> packets so far
        self.pids: dict[tuple[str, str], tuple[int, int]] = {}  # (node, cmdline) -> pid, start

    async def run(self) -> None:
        interval = self.engine.monitor_interval or float(arg(self.spec.command, "--interval", "1"))
        while True:
            self.line(self.sweep())
            if await self.sleep(interval):
                break
        self.exit(0)

    def _oom(self, nid: str) -> int:
        """Like memory.events: a node in ``oom_nodes`` loses a process every sweep."""
        if nid in self.engine.oom_nodes:
            self.oom[nid] = self.oom.get(nid, 0) + 1
        return self.oom.get(nid, 0)

    def sweep(self) -> dict[str, Any]:
        eng = self.engine
        now = time.monotonic()
        dt = max(now - self.last, 1e-3)
        self.last = now
        nodes = [
            (lab, nid, i) for lab in eng.labs.values() for i, nid in enumerate(sorted(lab.running))
        ]
        tools = list(eng.sidecars.values()) + list(eng.helpers.values())
        busy = min(0.05 + 0.002 * len(nodes), 0.95)
        ticks = dt * self.NCPU * self.CLK_TCK
        self.cpu[0] += int(ticks * busy * 0.7)
        self.cpu[2] += int(ticks * busy * 0.3)
        self.cpu[3] += int(ticks * (1 - busy))
        self.psi_total += int(dt * 1e6 * busy * 0.01)
        used = 1 * GiB + eng.fake_mem_per_node * len(nodes) + 5_000_000 * len(tools)
        total = 8 * GiB
        links = sum(len(lab.plan.collision_domains) if lab.plan else 0 for lab in eng.labs.values())
        containers: dict[str, list[Any]] = {}
        moving = self._busy_nodes() if self.procs_mode else set()
        for lab, nid, i in nodes:
            if self.procs_mode:
                containers[eng.node_container_id(lab.state.lab_hash, nid)[:12]] = [
                    0,
                    1_500_000,
                    0,
                    None,
                    1,
                    0,
                    self._pulse_ifaces(lab, nid, moving, dt),
                    [1, self._pulse_procs(lab, nid)],
                ]
                continue
            age = now - lab.started
            ifaces = {
                iface.name: [int(age * 1000 * (1 + i % 4))] * 2
                + [0, 0]
                + [int(age * 1000 * (1 + i % 4))] * 2
                + [0, 0]
                for n in (lab.plan.nodes if lab.plan else [])
                if n.id == nid
                for iface in n.interfaces
            }
            for counters in ifaces.values():  # packets: bytes / 1000
                counters[1] = counters[0] // 1000
                counters[5] = counters[4] // 1000
            containers[eng.node_container_id(lab.state.lab_hash, nid)[:12]] = [
                int(age * 1e6 * 0.01 * (1 + i % 5)),
                1_500_000 + (i % 3) * 100_000,
                0,
                None,
                1,
                self._oom(nid),
                ifaces,
            ]
        for tool in tools:
            containers[tool.id[:12]] = [int(now * 1e4) % 10**9, 5_000_000, 0, None, 2, 0, {}]
        n_containers = len(nodes) + len(tools)
        return {
            **({"btime": self.btime} if self.procs_mode else {}),
            "v": 1,
            "t": round(time.time(), 3),
            "sweep_ms": round(0.5 + 0.01 * n_containers, 1),
            "ncpu": self.NCPU,
            "clk_tck": self.CLK_TCK,
            "page": 4096,
            "host": {
                "cpu": list(self.cpu),
                "mem": {"MemTotal": total, "MemFree": total - used, "MemAvailable": total - used},
                "load": [round(len(nodes) / 100, 2)] * 3,
                "disk": [
                    60 * GiB,
                    60 * GiB - 20 * GiB - eng.fake_disk_per_node * len(nodes),
                ],
                "psi": {
                    "cpu": {"some": [round(busy, 2), self.psi_total], "full": [0.0, 0]},
                    "memory": {"some": [0.0, 0], "full": [0.0, 0]},
                    "io": {"some": [0.0, 0], "full": [0.0, 0]},
                },
                "procs": 150 + 3 * n_containers,
            },
            "infra": {
                "dockerd": [1, 150_000_000 + 1_000_000 * n_containers, int(now * 10)],
                "containerd": [1, 80_000_000, int(now * 5)],
                "containerd-shim": [n_containers, 15_000_000 * n_containers, n_containers],
                "vde_switch": [links, 600_000 * links, links],
            },
            "c": containers,
        }

    # ── --procs ──
    def _busy_nodes(self) -> set[str]:
        return set(self.engine.fake_traffic_nodes) | {e.node_id for e in self.engine.running_execs}

    def _pulse_ifaces(self, lab: Any, nid: str, busy: set[str], dt: float) -> dict[str, list[int]]:
        """A link moves (10 packets/s each way) while either of its ends is busy."""
        out: dict[str, list[int]] = {}
        for link in lab.plan.links() if lab.plan else []:
            moving = self.engine.moving(lab, link, busy)
            for ep in link["endpoints"]:
                if ep["node"] != nid:
                    continue
                key = (nid, ep["interface"])
                self.flow[key] = self.flow.get(key, 0) + (max(1, round(10 * dt)) if moving else 0)
                packets = self.flow[key]
                out[ep["interface"]] = [
                    packets * 1000,
                    packets,
                    0,
                    0,
                    packets * 1000,
                    packets,
                    0,
                    0,
                ]
        return out

    def _next_pid(self) -> int:
        self.pid_seq += 1
        return self.pid_seq

    def _pulse_procs(self, lab: Any, nid: str) -> list[list[Any]]:
        running = self.engine.node_processes(lab, nid)
        node = f"{lab.state.lab_hash}/{nid}"
        ticks = int((time.time() - self.btime) * self.CLK_TCK)
        keep: dict[tuple[str, str], tuple[int, int]] = {}
        rows: list[list[Any]] = []
        for name, cmdline in running:
            key = (node, cmdline)
            keep[key] = self.pids.get(key) or (self._next_pid(), ticks)
            pid, start = keep[key]
            rows.append([pid, 1, start, name, cmdline])
        self.pids = {k: v for k, v in self.pids.items() if k[0] != node} | keep
        return rows


class FakeDriver(FakeHelper):
    """Prints ``ae3gis-netns`` events. ``run``: servers listen (unless their node
    is in ``fail_listen``), then each client drives its server with iperf3-like
    output every ``traffic_interval`` seconds until its duration ends or the
    driver is signalled. Client and server procs pair up by id
    (``<flow>.c`` / ``<flow>.s``). ``probe``: every target answers unless the
    probing node is in ``unreachable``. ``commands``: ``tc`` lines are kept in
    ``FakeEngine.qdiscs``, or refused as a kernel without NetEm would; an
    exercise's reach check answers by ``FakeEngine.no_answer``."""

    def __init__(self, engine: FakeEngine, spec: HelperSpec) -> None:
        super().__init__(engine, spec)
        self.spec_doc = json.loads(spec.files.get("/ae3gis/spec.json", b"{}"))
        self._served: set[str] = set()  # servers a client connected to
        self._next_port = 40000  # client ports handed out, as a kernel would

    def out(self, proc: str, data: bytes) -> None:
        for line in data.decode().splitlines():
            self.line({"k": "out", "p": proc, "line": line})

    async def run(self) -> None:
        if self.spec_doc.get("mode") == "probe":
            await self._probe()
        elif self.spec_doc.get("mode") == "commands":
            self._commands()
        else:
            await self._run()
        self.exit(0)

    def _commands(self) -> None:
        for c in self.spec_doc.get("commands", []):
            argv = c["argv"]
            if argv[0] == "python3":  # an exercise's reach check
                up = self.engine.reaches(int(c["pid"]), argv[-2], int(argv[-1]))
                output = f"reach:{'yes' if up else 'no'}"
                self.line({"k": "result", "p": c["id"], "code": 0, "output": output})
                continue
            code, output = self.engine.tc(int(c["pid"]), argv)
            self.line({"k": "result", "p": c["id"], "code": code, "output": output})
        self.line({"k": "done"})

    async def _probe(self) -> None:
        ok = failed = 0
        for p in self.spec_doc.get("probes", []):
            node = self.engine.node_for_pid(int(p["pid"]))
            reachable = node is not None and node not in self.engine.unreachable
            ok += reachable
            failed += not reachable
            self.line(
                {
                    "k": "probe",
                    "node": p["node"],
                    "target": p["target"],
                    "ok": reachable,
                    "t": 0.01 if reachable else float(self.spec_doc.get("timeout_s", 1)),
                    "attempts": 1,
                }
            )
        self.line({"k": "done", "ok": ok, "failed": failed, "elapsed": 0.01})

    async def _run(self) -> None:
        procs = self.spec_doc.get("procs", [])
        servers = {p["id"]: p for p in procs if p.get("role") == "server"}
        clients = [p for p in procs if p.get("role") != "server" and p["id"] != "everyday"]
        daily = [p for p in procs if p["id"] == "everyday"]
        failed: list[str] = []
        for s in servers.values():
            self.line({"k": "started", "p": s["id"], "t": round(time.time(), 3), "attempt": 1})
            if self.engine.node_for_pid(int(s["pid"])) in self.engine.fail_listen:
                self.out(
                    s["id"],
                    tools.iperf_error("unable to start listener for connections: Address in use"),
                )
                self.line({"k": "exit", "p": s["id"], "code": 1, "t": round(time.time(), 3)})
                failed.append(s["id"])
            else:
                self.line({"k": "listening", "p": s["id"]})
        self.line({"k": "servers_ready", "n": len(servers) - len(failed), "failed": failed})
        offered = sum(tools.IperfArgs(c["argv"]).bitrate for c in clients)
        cap = self.engine.traffic_capacity_bps
        share = min(1.0, cap / offered) if cap and offered else 1.0
        cut = len(clients) - min(len(clients), self.engine.unstarted_clients)
        clients, unstarted = clients[:cut], [c["id"] for c in clients[cut:]]
        tasks = [
            asyncio.ensure_future(self._client(c, servers.get(c["id"][:-2] + ".s"), failed, share))
            for c in clients
        ]
        tasks += [asyncio.ensure_future(self._everyday(p)) for p in daily]
        await asyncio.sleep(0)  # each client emits "started"
        self.line(
            {
                "k": "clients_started",
                "n": len(clients),
                "failed": [],
                "never_started": unstarted,
                "t": round(time.time(), 3),
            }
        )
        await asyncio.gather(*tasks)
        for s in servers.values():
            if s["id"] not in failed and s["id"] not in self._served:
                self.line({"k": "exit", "p": s["id"], "code": 0, "t": round(time.time(), 3)})
        self.line({"k": "done", "exited": {}, "never_started": unstarted})

    async def _client(
        self,
        c: dict[str, Any],
        server: dict[str, Any] | None,
        failed: list[str],
        share: float = 1.0,
    ) -> None:
        cid, sid = c["id"], (server or {}).get("id")
        now = lambda: round(time.time(), 3)  # noqa: E731
        self.line({"k": "started", "p": cid, "t": now(), "attempt": 1})
        args = tools.IperfArgs(c["argv"])
        args.bitrate *= share  # what the fake network lets through
        reached = args.host is None or self.engine.carry(int(c["pid"]), args.host, args.port)
        if server is None or sid in failed or not reached:
            self.out(
                cid,
                tools.iperf_error(
                    "unable to connect to server - server may have stopped running or use a "
                    "different port, firewall issue, etc.: Connection refused"
                ),
            )
            self.line({"k": "exit", "p": cid, "code": 1, "t": now()})
            return
        self._served.add(sid)
        host = self.engine.node_address(int(c["pid"])) or "0.0.0.0"
        port, self._next_port = self._next_port, self._next_port + max(args.parallel, 1) + 1
        self.out(cid, tools.iperf_start(args, client=True, client_host=host, client_port=port))
        self.out(sid, tools.iperf_start(args, client=False, client_host=host, client_port=port))
        interval = self.engine.traffic_interval
        until_stopped = args.duration == 0
        i = 0
        while until_stopped or i < args.duration:
            if await self.sleep(max(interval, 0.01 if until_stopped else 0)):
                break
            i += 1
            if args.host:
                proto = "udp" if args.udp else "tcp"
                self.engine.carry(int(c["pid"]), args.host, args.port, proto)
            self.out(cid, tools.iperf_interval(args, i, client=True))
            self.out(sid, tools.iperf_interval(args, i, client=False))
        interrupted = self.signalled.is_set()
        if interrupted:
            self.out(
                cid,
                tools.iperf_error("interrupt - the client has terminated by signal Interrupt(2)"),
            )
            self.out(sid, tools.iperf_error("the client has terminated"))
        self.out(cid, tools.iperf_end(args, float(i), client=True, interrupted=interrupted))
        self.out(sid, tools.iperf_end(args, float(i), client=False, interrupted=False))
        self.line({"k": "exit", "p": cid, "code": 0, "t": now()})
        self.line({"k": "exit", "p": sid, "code": 0, "t": now()})

    async def _everyday(self, proc: dict[str, Any]) -> None:
        """What ``ae3gis-everyday`` prints: one request per pair and
        ``traffic_interval``, answered unless the receiver is in ``fail_listen``."""
        spec = self.spec_doc["everyday"]
        self.line({"k": "started", "p": proc["id"], "t": round(time.time(), 3), "attempt": 1})
        dead = {
            i.ip
            for lab in self.engine.labs.values()
            for node in (lab.plan.nodes if lab.plan else [])
            for i in node.interfaces
            if node.id in self.engine.fail_listen
        }
        n = tick = 0
        while not spec["duration_s"] or tick < spec["duration_s"]:
            tick += 1
            for f in spec["flows"]:
                n, port, t = n + 1, 42000 + n % 20000, time.time()
                src = [self.engine.node_address(int(f["pid"])) or "0.0.0.0", port]
                proto = "udp" if f["service"] == "dns" else "tcp"
                ok = f["address"] not in dead and self.engine.carry(
                    int(f["pid"]), f["address"], f["port"], proto
                )
                req = {"e": "req", "f": f["id"], "t": t, "what": f["service"], "ok": ok}
                req |= {"ms": 1.5, "bytes": 300, "note": "ok"} if ok else {"why": "refused"}
                for row in (
                    {"e": "conn", "f": f["id"], "n": n, "proto": proto, "src": src,
                     "dst": [f["address"], f["port"]], "start": t},
                    req,
                    {"e": "closed", "f": f["id"], "n": n, "end": time.time()},
                ):  # fmt: skip
                    self.out(proc["id"], json.dumps(row).encode())
            if await self.sleep(max(self.engine.traffic_interval, 0.01)):
                break
        self.line({"k": "exit", "p": proc["id"], "code": 0, "t": round(time.time(), 3)})


class FakeCapture(FakeHelper):
    """Prints ``ae3gis-netns`` capture events and writes each point's pcap
    chunks: pings between its node and its peer at ``capture_pps`` (or the
    engine's ``capture_packets``, once), a new file every ``-G`` seconds.
    Nodes in ``capture_fail_nodes`` cannot start; those in
    ``capture_die_nodes`` stop after their first chunk."""

    def __init__(self, engine: FakeEngine, spec: HelperSpec) -> None:
        super().__init__(engine, spec)
        self.spec_doc = json.loads(spec.files.get("/ae3gis/spec.json", b"{}"))

    async def run(self) -> None:
        points = []
        for p in self.spec_doc.get("points", []):
            argv = list(p["argv"])
            node = self.engine.node_for_pid(int(p["pid"]))
            if node is None or node in self.engine.capture_fail_nodes:
                self.line({"k": "err", "p": p["id"], "line": "cannot start: no such process"})
                self.line({"k": "exit", "p": p["id"], "code": -2, "t": round(time.time(), 3)})
                points.append({"id": p["id"], "dir": p["dir"], "alive": False, "packets": 0})
                continue
            lab = self.engine.lab_for_pid(int(p["pid"]))
            iface = arg(argv, "-i", "eth0") or "eth0"
            src, dst = self.engine._ping_pair(lab, node, iface) if lab else ("10.0.0.1", "10.0.0.2")
            os.makedirs(p["dir"], exist_ok=True)
            pt = {
                "id": p["id"],
                "node": node,
                "dir": p["dir"],
                "pattern": arg(argv, "-w", os.path.join(p["dir"], "%Y%m%dT%H%M%S.pcap")),
                "rotate": float(arg(argv, "-G", "0") or 0),
                "src": src,
                "dst": dst,
                "seq": 0,
                "packets": 0,
                "alive": True,
                "fh": None,
                "untap": None,
                "opened": 0.0,
                "chunks": 0,
            }
            self.line({"k": "started", "p": p["id"], "t": round(time.time(), 3), "attempt": 1})
            self._open(pt)
            pt["untap"] = self.engine.tap(lab, node, iface, partial(self._heard, pt, argv))
            self.line({"k": "ready", "p": p["id"], "t": round(time.time(), 3)})
            frames = self.engine.capture_packets
            if frames is not None:
                for frame in frames:
                    pt["fh"].write(record(time.time(), frame))
                    pt["packets"] += 1
                pt["fh"].flush()
            points.append(pt)
        every = max(float(self.spec_doc.get("stats_every_s", 5)), 0.05)
        tick = min(max(2 / max(self.engine.capture_pps, 0.001), 0.01), every)
        last_stats = time.monotonic()
        while not await self.sleep(tick):
            for pt in points:
                if not pt["alive"]:
                    continue
                now = time.time()
                if pt["rotate"] and now - pt["opened"] >= pt["rotate"]:
                    if pt["node"] in self.engine.capture_die_nodes:
                        self._close(pt)
                        pt["alive"] = False
                        self.line({"k": "exit", "p": pt["id"], "code": 1, "t": round(now, 3)})
                        continue
                    self._close(pt)
                    self._open(pt)
                if self.engine.capture_packets is None and pt["untap"] is None:
                    pt["seq"] += 1
                    pt["fh"].write(tools.ping_records(pt["src"], pt["dst"], pt["seq"], now))
                    pt["fh"].flush()
                    pt["packets"] += 2
            if time.monotonic() - last_stats >= every:
                last_stats = time.monotonic()
                self._stats(points)
        for pt in points:
            if pt.get("untap"):
                pt["untap"]()
            if pt["alive"]:
                self._close(pt)
                pt["alive"] = False
                self.line({"k": "exit", "p": pt["id"], "code": 0, "t": round(time.time(), 3)})
        self._stats(points)
        self.line({"k": "done", "exited": {}})
        self.exit(0)

    def _heard(self, pt: dict[str, Any], argv: list[str], frame: bytes) -> None:
        """A frame that crossed the point's link (an engine that knows them)."""
        if pt["fh"] is not None and self.engine.captures(argv, frame):
            pt["fh"].write(record(time.time(), frame))
            pt["fh"].flush()
            pt["packets"] += 1

    def _open(self, pt: dict[str, Any]) -> None:
        now = time.time()
        name = time.strftime(pt["pattern"], time.localtime(now))
        if pt["chunks"] and os.path.exists(name):  # rotations within one second
            name = name.replace(".pcap", f"-{pt['chunks']}.pcap")
        pt["fh"] = open(name, "ab")  # noqa: SIM115 - closed at rotation or stop
        pt["fh"].write(global_header())
        pt["opened"] = now
        pt["chunks"] += 1

    @staticmethod
    def _close(pt: dict[str, Any]) -> None:
        if pt["fh"] is not None:
            with contextlib.suppress(OSError):
                pt["fh"].close()
            pt["fh"] = None

    def _stats(self, points: list[dict[str, Any]]) -> None:
        out = {}
        for pt in points:
            size = files = 0
            with contextlib.suppress(OSError), os.scandir(pt["dir"]) as it:
                for e in it:
                    if e.name.endswith(".pcap"):
                        size += e.stat().st_size
                        files += 1
            out[pt["id"]] = [pt["packets"], 0, size, files]
        self.line({"k": "stats", "t": round(time.time(), 3), "points": out})
