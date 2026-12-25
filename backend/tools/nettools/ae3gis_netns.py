#!/usr/bin/env python3
"""AE3GIS netns driver: run processes inside node network namespaces.

One helper container (host PID namespace, CAP_SYS_ADMIN for ``setns``,
CAP_SYS_PTRACE to open namespaces of nodes holding capabilities it lacks) drives a whole
traffic run: each process is started with ``setns`` into the network
namespace of a node's process, so it sends from the node's addresses and
routes whatever image the node runs, without a container per flow. The tool
binaries come from this image. Processes' CPU is charged to this container.

This process is the only writer to stdout, so events never interleave. The
spec is a JSON file (``--spec``):

``run``::

    {"mode": "run", "ramp_s": 0, "ready_timeout_s": 10, "grace_s": 10,
     "procs": [{"id": "f1.server", "pid": 1234, "role": "server", "port": 5201,
                "argv": ["iperf3", "-s", ...]},
               {"id": "f1.client", "pid": 5678, "role": "client", "retries": 3,
                "argv": ["iperf3", "-c", ...]}]}

Servers start first; they are ready when their port shows up as LISTEN in
``/proc/<pid>/net/tcp`` or ``tcp6`` (dual-stack listeners only appear in the
latter). Clients then start, spread over ``ramp_s`` (client i at i/n of it;
behind schedule, at once); a client that fails within its first seconds is
restarted up to ``retries`` times. Once every client has been started,
``clients_started`` says so: a caller measuring the run starts its window
there, not at a fixed time after the request (thousands of processes take a
while to start). SIGINT/SIGTERM: clients get SIGINT (iperf3 then prints its
end), servers follow, stragglers are killed after ``grace_s``.

Run processes start through ``nsenter --net=/proc/<pid>/ns/net`` (BusyBox:
``setns``, then ``exec``), which lets Python spawn them with ``posix_spawn``:
about 2000 a second, against about 40 a second for a fork that runs ``setns``
in Python before ``exec``. Probes keep the latter (the benchmarks' "network
ready" times were measured with it).

``probe``: ping each ``target`` from each node until it answers or
``timeout_s`` passes (the "network ready" check)::

    {"mode": "probe", "timeout_s": 300, "parallel": 64, "interval_s": 1,
     "probes": [{"node": "h1", "pid": 1234, "target": "10.0.1.1"}]}

``capture``: one tcpdump per capture point, in its node's network namespace,
writing pcap files itself into ``dir`` (a directory on a volume the backend
reads too) and starting a new file every ``-G`` seconds, so no packet goes
through this process or the backend::

    {"mode": "capture", "stats_every_s": 5, "grace_s": 10,
     "points": [{"id": "p1", "pid": 1234, "dir": "/data/…/pc1-eth0",
                 "argv": ["tcpdump", "-i", "eth0", …, "-w", "/data/…/%Y%m%dT%H%M%S.pcap"]}]}

A point is ``ready`` once tcpdump says it is listening. Every
``stats_every_s`` each tcpdump gets SIGUSR1 (it prints its counters to
stderr) and one ``stats`` event carries every point's ``[packets, dropped,
bytes, files]`` (bytes and files from its directory). SIGINT/SIGTERM: every
tcpdump gets SIGINT (it flushes and prints its totals), stragglers are killed
after ``grace_s``, then a last ``stats`` and ``done``.

``commands``: run each short command once in its node's network namespace, at
most ``parallel`` at a time (``tc`` for link conditions)::

    {"mode": "commands", "parallel": 32,
     "commands": [{"id": "c1", "pid": 1234, "argv": ["tc", "qdisc", ...]}]}

Events (one JSON object per line): ``started`` {p, t, attempt}, ``out`` / ``err``
{p, line}, ``exit`` {p, code, t}, ``retry`` {p, attempt}, ``listening`` {p},
``servers_ready`` {n, failed}, ``clients_started`` {n, failed, never_started,
t}, ``probe`` {node, target, ok, t, attempts}, ``ready`` {p, t}, ``stats``
{t, points: {id: [packets, dropped, bytes, files]}}, ``result`` {p, code,
output}, ``error`` {code, message}, ``done`` {...}.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import signal
import sys
import time
from collections.abc import Awaitable, Callable

PROC = "/proc"
RETRY_WINDOW_S = 10.0
LINE_LIMIT = 1 << 20


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def listening_ports(tcp_text: str) -> set[int]:
    """Local ports in LISTEN state (st 0A) in a /proc/net/tcp{,6} table."""
    ports: set[int] = set()
    for line in tcp_text.splitlines()[1:]:
        parts = line.split()
        if len(parts) > 3 and parts[3] == "0A":
            ports.add(int(parts[1].rsplit(":", 1)[1], 16))
    return ports


def is_listening(pid: int, port: int, proc: str = PROC) -> bool:
    for table in ("tcp", "tcp6"):
        try:
            with open(f"{proc}/{pid}/net/{table}") as fh:
                if port in listening_ports(fh.read()):
                    return True
        except OSError:
            pass
    return False


async def spawn_in(pid: int, argv: list[str], **kwargs) -> asyncio.subprocess.Process:
    """Start ``argv`` in the network namespace of ``pid``."""
    fd = os.open(f"{PROC}/{pid}/ns/net", os.O_RDONLY)
    try:
        return await asyncio.create_subprocess_exec(
            *argv,
            preexec_fn=lambda: os.setns(fd, os.CLONE_NEWNET),
            start_new_session=True,
            **kwargs,
        )
    finally:
        os.close(fd)


async def spawn_nsenter(pid: int, argv: list[str], **kwargs) -> asyncio.subprocess.Process:
    """Start ``argv`` in the network namespace of ``pid`` through ``nsenter``,
    which execs it in place (same PID). No ``preexec_fn`` and no new session,
    so Python can use ``posix_spawn``; ``close_fds`` is moot as Python opens
    every descriptor close-on-exec."""
    return await asyncio.create_subprocess_exec(
        "nsenter", f"--net={PROC}/{pid}/ns/net", *argv, close_fds=False, **kwargs
    )


Spawner = Callable[..., Awaitable[asyncio.subprocess.Process]]


class Proc:
    def __init__(self, spec: dict) -> None:
        self.id: str = spec["id"]
        self.pid: int = int(spec["pid"])
        self.argv: list[str] = list(spec["argv"])
        self.role: str = spec.get("role", "client")
        self.port: int | None = spec.get("port")
        self.retries: int = int(spec.get("retries", 0))
        self.process: asyncio.subprocess.Process | None = None
        self.attempt = 0
        self.code: int | None = None
        self.finished = asyncio.Event()
        self.spawned = asyncio.Event()  # its first start was attempted

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def signal(self, sig: int) -> None:
        if self.running:
            with contextlib.suppress(ProcessLookupError):
                self.process.send_signal(sig)


async def _pipe(proc: Proc, stream: asyncio.StreamReader, kind: str) -> None:
    while True:
        try:
            line = await stream.readline()
        except ValueError:  # a line over LINE_LIMIT: skip it
            continue
        if not line:
            return
        emit({"k": kind, "p": proc.id, "line": line.decode("utf-8", "replace").rstrip("\n")})


async def supervise(proc: Proc, stop: asyncio.Event, spawn: Spawner = spawn_in) -> None:
    """Run ``proc`` to completion, restarting an early failure if allowed."""
    while True:
        proc.attempt += 1
        started = time.monotonic()
        try:
            proc.process = await spawn(
                proc.pid,
                proc.argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=LINE_LIMIT,
            )
        except Exception as exc:  # the node is gone, or setns refused
            emit({"k": "err", "p": proc.id, "line": f"cannot start: {exc}"})
            proc.code = -2
            emit({"k": "exit", "p": proc.id, "code": proc.code, "t": round(time.time(), 3)})
            proc.spawned.set()
            proc.finished.set()
            return
        emit({"k": "started", "p": proc.id, "t": round(time.time(), 3), "attempt": proc.attempt})
        proc.spawned.set()
        await asyncio.gather(
            _pipe(proc, proc.process.stdout, "out"), _pipe(proc, proc.process.stderr, "err")
        )
        code = await proc.process.wait()
        early = time.monotonic() - started < RETRY_WINDOW_S
        if code != 0 and early and proc.attempt <= proc.retries and not stop.is_set():
            emit({"k": "retry", "p": proc.id, "attempt": proc.attempt + 1})
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=1.0)
            if not stop.is_set():
                continue
        proc.code = code
        emit({"k": "exit", "p": proc.id, "code": code, "t": round(time.time(), 3)})
        proc.finished.set()
        return


async def _wait(procs: list, timeout: float) -> list:
    """Wait for ``procs`` to finish; return those still running after ``timeout``."""
    pending = [p for p in procs if not p.finished.is_set()]
    if pending:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                asyncio.gather(*(p.finished.wait() for p in pending)), timeout=timeout
            )
    return [p for p in procs if not p.finished.is_set()]


async def self_test(pid: int, spawn: Spawner = spawn_in) -> str | None:
    """Why this container cannot enter node namespaces, or None if it can."""
    try:
        p = await spawn(pid, ["true"])
        await p.wait()
        return None if p.returncode == 0 else f"exit {p.returncode}"
    except Exception as exc:  # PermissionError surfaces as SubprocessError
        return f"{type(exc).__name__}: {exc}"


async def pick_spawner(pid: int) -> tuple[Spawner | None, str | None]:
    """``nsenter`` if it can enter ``pid``'s namespace, else ``setns`` in a
    fork; (None, why) if neither can."""
    if await self_test(pid, spawn_nsenter) is None:
        return spawn_nsenter, None
    problem = await self_test(pid, spawn_in)
    return (spawn_in, None) if problem is None else (None, problem)


async def run(spec: dict, stop: asyncio.Event, spawn: Spawner | None = None) -> int:
    procs = [Proc(p) for p in spec.get("procs", [])]
    servers = [p for p in procs if p.role == "server"]
    clients = [p for p in procs if p.role != "server"]
    grace = float(spec.get("grace_s", 10))
    if procs and spawn is None:
        spawn, problem = await pick_spawner(procs[0].pid)
        if spawn is None:
            emit(
                {
                    "k": "error",
                    "code": "setns",
                    "message": "Cannot enter node network namespaces "
                    f"({problem}); the driver needs the host PID namespace, "
                    "CAP_SYS_ADMIN and CAP_SYS_PTRACE, and on AppArmor/SELinux "
                    "hosts a security_opt (AE3GIS_DRIVER_SECURITY_OPT)",
                }
            )
            return 3
        emit({"k": "spawner", "name": "nsenter" if spawn is spawn_nsenter else "setns"})
    spawn = spawn or spawn_nsenter
    tasks = [asyncio.ensure_future(supervise(p, stop, spawn)) for p in servers]

    # Servers first, each ready once its port is listening.
    deadline = time.monotonic() + float(spec.get("ready_timeout_s", 10))
    waiting = [p for p in servers if p.port]
    while waiting and not stop.is_set() and time.monotonic() < deadline:
        for p in list(waiting):
            if p.finished.is_set():
                waiting.remove(p)
            elif is_listening(p.pid, p.port):
                emit({"k": "listening", "p": p.id})
                waiting.remove(p)
        if waiting:
            await asyncio.sleep(0.1)
    failed = [p.id for p in servers if p.port and (p.finished.is_set() or p in waiting)]
    emit({"k": "servers_ready", "n": len(servers) - len(failed), "failed": failed})

    # Then clients, spread over the ramp: client i at i/n of it, or at once
    # when behind (starting thousands takes a while).
    ramp = float(spec.get("ramp_s", 0))
    started: list[Proc] = []
    t0 = time.monotonic()
    for i, p in enumerate(clients):
        if stop.is_set():
            break
        due = t0 + ramp * i / len(clients) - time.monotonic()
        if due > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=due)
            if stop.is_set():
                break
        else:
            await asyncio.sleep(0)  # let the ones already scheduled start
        tasks.append(asyncio.ensure_future(supervise(p, stop, spawn)))
        started.append(p)

    # Every client started (or failed to): from here the run is at full load.
    pending = asyncio.ensure_future(asyncio.gather(*(p.spawned.wait() for p in started)))
    stopper = asyncio.ensure_future(stop.wait())
    await asyncio.wait({pending, stopper}, return_when=asyncio.FIRST_COMPLETED)
    for f in (pending, stopper):
        f.cancel()
    unspawned = [p.id for p in started if p.spawned.is_set() and p.process is None]
    emit(
        {
            "k": "clients_started",
            "n": sum(1 for p in started if p.process is not None),
            "failed": unspawned,
            "never_started": [p.id for p in clients if not p.spawned.is_set()],
            "t": round(time.time(), 3),
        }
    )

    # Until every client is done, or a stop.
    stopper = asyncio.ensure_future(stop.wait())
    everyone = asyncio.ensure_future(asyncio.gather(*(p.finished.wait() for p in started)))
    await asyncio.wait({stopper, everyone}, return_when=asyncio.FIRST_COMPLETED)
    for f in (stopper, everyone):
        f.cancel()

    # Wind down: clients first (SIGINT makes iperf3 print its end), then servers.
    for p in started:
        p.signal(signal.SIGINT)
    for p in await _wait(started, grace):
        p.signal(signal.SIGKILL)
    left = await _wait(servers, grace if not stop.is_set() else 3.0)
    for p in left:
        p.signal(signal.SIGINT)
    for p in await _wait(left, 3.0):
        p.signal(signal.SIGKILL)
    await _wait(procs, 5.0)
    for t in tasks:
        if not t.done():
            t.cancel()
    emit(
        {
            "k": "done",
            "exited": {p.id: p.code for p in procs if p.code is not None},
            "never_started": [p.id for p in clients if p not in started],
        }
    )
    return 0


async def probe(spec: dict, stop: asyncio.Event) -> int:
    probes = spec.get("probes", [])
    timeout = float(spec.get("timeout_s", 300))
    interval = float(spec.get("interval_s", 1))
    sem = asyncio.Semaphore(int(spec.get("parallel", 64)))
    t0 = time.monotonic()

    async def ping(pid: int, target: str) -> bool:
        async with sem:
            try:
                p = await spawn_in(
                    pid,
                    ["ping", "-c", "1", "-W", "1", target],
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                return await p.wait() == 0
            except Exception:
                return False

    async def one(pr: dict) -> bool:
        attempts = 0
        while True:
            attempts += 1
            ok = await ping(int(pr["pid"]), pr["target"])
            elapsed = round(time.monotonic() - t0, 3)
            if ok or stop.is_set() or elapsed >= timeout:
                emit(
                    {
                        "k": "probe",
                        "node": pr["node"],
                        "target": pr["target"],
                        "ok": ok,
                        "t": elapsed,
                        "attempts": attempts,
                    }
                )
                return ok
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=interval)

    results = await asyncio.gather(*(one(p) for p in probes))
    emit(
        {
            "k": "done",
            "ok": sum(results),
            "failed": len(results) - sum(results),
            "elapsed": round(time.monotonic() - t0, 3),
        }
    )
    return 0


# ── capture ──────────────────────────────────────────────────────────────

_COUNTER = re.compile(r"(\d+) packets? (captured|received by filter|dropped by kernel)")
_COUNTER_LINE = re.compile(
    r"^(?:tcpdump: )?\d+ packets? (?:captured|received by filter|dropped by kernel)"
)
_COUNTER_NAMES = {
    "captured": "captured",
    "received by filter": "received",
    "dropped by kernel": "dropped",
}


def tcpdump_counters(line: str) -> dict[str, int]:
    """tcpdump's counters in ``line``, by name: its totals at exit, one per line
    (``"12 packets captured"``), and its SIGUSR1 report, all on one line
    (``"tcpdump: 12 packets captured, 12 packets received by filter, 0 packets
    dropped by kernel"``). Empty for any other line."""
    line = line.strip()
    if not _COUNTER_LINE.match(line):
        return {}
    return {_COUNTER_NAMES[m.group(2)]: int(m.group(1)) for m in _COUNTER.finditer(line)}


def dir_usage(path: str) -> tuple[int, int]:
    """(bytes, files) of the pcap files in ``path``."""
    total = files = 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.name.endswith(".pcap") and entry.is_file(follow_symlinks=False):
                    with contextlib.suppress(OSError):
                        total += entry.stat(follow_symlinks=False).st_size
                        files += 1
    except OSError:
        pass
    return total, files


class Point:
    """One capture point's tcpdump."""

    def __init__(self, spec: dict) -> None:
        self.id: str = spec["id"]
        self.pid: int = int(spec["pid"])
        self.dir: str = spec["dir"]
        self.argv: list[str] = list(spec["argv"])
        self.process: asyncio.subprocess.Process | None = None
        self.ready = False
        self.code: int | None = None
        self.counters: dict[str, int] = {"captured": 0, "received": 0, "dropped": 0}
        self.errors = 0
        self.finished = asyncio.Event()

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def signal(self, sig: int) -> None:
        if self.running:
            with contextlib.suppress(ProcessLookupError):
                self.process.send_signal(sig)

    def stats(self) -> list[int]:
        size, files = dir_usage(self.dir)
        return [self.counters["captured"], self.counters["dropped"], size, files]


ERRORS_KEPT = 20  # stderr lines passed on per point (the rest are counted)


async def _watch(point: Point, spawn: Spawner) -> None:
    try:
        os.makedirs(point.dir, exist_ok=True)
        point.process = await spawn(
            point.pid,
            point.argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            limit=LINE_LIMIT,
        )
    except Exception as exc:
        emit({"k": "err", "p": point.id, "line": f"cannot start: {exc}"})
        point.code = -2
        emit({"k": "exit", "p": point.id, "code": point.code, "t": round(time.time(), 3)})
        point.finished.set()
        return
    emit({"k": "started", "p": point.id, "t": round(time.time(), 3), "attempt": 1})
    assert point.process.stderr is not None
    while True:
        try:
            raw = await point.process.stderr.readline()
        except ValueError:
            continue
        if not raw:
            break
        line = raw.decode("utf-8", "replace").rstrip("\n")
        counters = tcpdump_counters(line)
        if counters:
            point.counters.update(counters)
        elif "listening on" in line:
            if not point.ready:
                point.ready = True
                emit({"k": "ready", "p": point.id, "t": round(time.time(), 3)})
        elif line.strip():
            point.errors += 1
            if point.errors <= ERRORS_KEPT:
                emit({"k": "err", "p": point.id, "line": line})
    point.code = await point.process.wait()
    emit({"k": "exit", "p": point.id, "code": point.code, "t": round(time.time(), 3)})
    point.finished.set()


def _stats(points: list[Point]) -> None:
    emit({"k": "stats", "t": round(time.time(), 3), "points": {p.id: p.stats() for p in points}})


async def capture(spec: dict, stop: asyncio.Event, spawn: Spawner | None = None) -> int:
    points = [Point(p) for p in spec.get("points", [])]
    every = max(float(spec.get("stats_every_s", 5)), 0.2)
    grace = float(spec.get("grace_s", 10))
    if points and spawn is None:
        spawn, problem = await pick_spawner(points[0].pid)
        if spawn is None:
            emit(
                {
                    "k": "error",
                    "code": "setns",
                    "message": f"Cannot enter node network namespaces ({problem})",
                }
            )
            return 3
    spawn = spawn or spawn_nsenter
    tasks = [asyncio.ensure_future(_watch(p, spawn)) for p in points]
    everyone = asyncio.ensure_future(asyncio.gather(*(p.finished.wait() for p in points)))
    while not stop.is_set() and not everyone.done():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(stop.wait()), timeout=every)
        if stop.is_set():
            break
        for p in points:
            p.signal(signal.SIGUSR1)
        await asyncio.sleep(min(0.3, every / 4))  # their reports come back on stderr
        _stats(points)
    everyone.cancel()
    for p in points:
        p.signal(signal.SIGINT)
    for p in await _wait(points, grace):
        p.signal(signal.SIGKILL)
    await _wait(points, 5.0)
    for t in tasks:
        if not t.done():
            t.cancel()
    _stats(points)
    emit({"k": "done", "exited": {p.id: p.code for p in points if p.code is not None}})
    return 0


# ── commands ─────────────────────────────────────────────────────────────


async def commands(spec: dict, stop: asyncio.Event, spawn: Spawner | None = None) -> int:
    todo = spec.get("commands", [])
    if todo and spawn is None:
        spawn, problem = await pick_spawner(int(todo[0]["pid"]))
        if spawn is None:
            emit(
                {
                    "k": "error",
                    "code": "setns",
                    "message": f"Cannot enter node network namespaces ({problem})",
                }
            )
            return 3
    spawn = spawn or spawn_nsenter
    sem = asyncio.Semaphore(int(spec.get("parallel", 32)))

    async def one(cmd: dict) -> bool:
        async with sem:
            if stop.is_set():
                return False
            try:
                p = await spawn(
                    int(cmd["pid"]),
                    cmd["argv"],
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                out, _ = await p.communicate()
                code, output = p.returncode, out.decode("utf-8", "replace").strip()
            except Exception as exc:  # the node is gone
                code, output = -2, f"cannot start: {exc}"
        emit({"k": "result", "p": cmd["id"], "code": code, "output": output})
        return code == 0

    ok = await asyncio.gather(*(one(c) for c in todo))
    emit({"k": "done", "ok": sum(ok), "failed": len(ok) - sum(ok)})
    return 0


async def amain(args) -> int:
    with open(args.spec) as fh:
        spec = json.load(fh)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    if spec.get("mode") == "probe":
        return await probe(spec, stop)
    if spec.get("mode") == "capture":
        return await capture(spec, stop)
    if spec.get("mode") == "commands":
        return await commands(spec, stop)
    return await run(spec, stop)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--spec", default="/ae3gis/spec.json")
    return asyncio.run(amain(ap.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
