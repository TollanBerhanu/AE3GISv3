"""A recording's activity blocks, run: commands, loops, steps, traffic, waits.

Each block runs as one coroutine (``BlockRun.run``) and writes what it does to
the recording's ledger (``domain.datasets.ledger``): every command it starts
in a node, with when it started and ended; every connection its traffic made.

A ``group`` block (a command on several devices, or with ``{target}``) starts
one command per device with ``exec_detached``: nothing streams back, so a
thousand devices hold no thread or socket. One that should end by itself
ends once no device still runs its marked command (``marked.running_marked``,
checked every few seconds); cutting it kills the marked processes in every
device.

Commands run with the engine's ``exec_stream`` (``docker exec`` in the node),
marked ``AE3GIS_BG=ds-<recording>-<block>`` (``services.marked``): cutting a
block removes the stream and kills its marked processes, so a loop, a server
or whatever it detached really ends, and the ledger's end time is taken after
that. Traffic runs through its own netns driver (iperf3 or everyday requests in
the nodes' network namespaces, as traffic runs do), whose events carry exact
process times; iperf3 itself names each connection's ports, and everyday
traffic reports every connection it makes.

The recording loop decides when a block starts and when it is cut
(``cut(reason)``): ``deadline`` (its ``for`` time is up: it ran as asked,
status ``ok``), ``end`` (the recording's activity is over) or ``stop``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import Settings
from domain.datasets.ledger import conn_from_everyday, conns_from_iperf
from domain.datasets.recipe import group_command
from domain.traffic import everyday
from domain.traffic.iperf3 import Iperf3StreamParser
from engine.base import EngineState
from services import marked
from services.netns_driver import NetnsDriver
from services.traffic import client_proc, driver_spec, server_proc, split_proc

OUTPUT_KEEP = 4000  # bytes of each command's latest output kept for the live view
GROUP_POLL_S = 5.0  # longest gap between checks that a group's members finished
DRIVER_STOP_S = 15.0


class LedgerWriter:
    """Append-only ``ledger.ndjson``, flushed per line (any thread). Keeps the
    events too: the live view's state and the end-of-run summary read them."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh = path.open("a")
        self._lock = threading.Lock()
        self.events: list[dict[str, Any]] = []

    def write(self, event: dict[str, Any]) -> None:
        with self._lock:
            if event.get("e") != "conn":  # read back from the file, by the build
                self.events.append(event)
            self._fh.write(json.dumps(event) + "\n")
            self._fh.flush()

    def close(self) -> None:
        with self._lock, contextlib.suppress(OSError):
            self._fh.close()


@dataclass
class RecordingContext:
    engine: Any
    state: EngineState
    settings: Settings
    job_id: str
    owner: str
    ledger: LedgerWriter
    directory: Path
    publish: Callable[[dict[str, Any]], None]  # live messages (thread-safe)
    pids: dict[str, int] = field(default_factory=dict)
    driver_image: str = ""
    names: list[list[str]] = field(default_factory=list)  # the lab's (host name, address)
    titles: dict[str, str] = field(default_factory=dict)  # node id -> its name


def marker(job_id: str, block_id: str) -> str:
    return f"ds-{job_id}-{block_id}"


class BlockRun:
    """One block, running. ``status`` once it ended: ok | failed | timeout |
    error | cut."""

    def __init__(self, ctx: RecordingContext, block: dict[str, Any]) -> None:
        self.ctx = ctx
        self.block = block
        self.id = str(block["id"])
        self.value = marker(ctx.job_id, self.id)
        self._cut = asyncio.Event()
        self.cut_reason: str | None = None
        self.status: str | None = None
        self.outputs: dict[str, bytearray] = {}

    def cut(self, reason: str) -> None:
        if self.cut_reason is None:
            self.cut_reason = reason
        self._cut.set()

    @property
    def was_cut(self) -> bool:
        return self._cut.is_set()

    def _cut_status(self) -> str:
        return "ok" if self.cut_reason == "deadline" else "cut"

    # ── ledger ──
    def _proc(self, proc: str, node: str, state: str, **extra: Any) -> None:
        self.ctx.ledger.write(
            {
                "e": "proc",
                "block": self.id,
                "proc": proc,
                "node": node,
                "state": state,
                "t": extra.pop("t", None) or time.time(),
                **extra,
            }
        )

    def _output(self, proc: str) -> Callable[[bytes], None]:
        buf = self.outputs.setdefault(proc, bytearray())

        def on_data(data: bytes) -> None:  # the pump's thread
            buf.extend(data)
            del buf[:-OUTPUT_KEEP]
            self.ctx.publish(
                {
                    "type": "output",
                    "block": self.id,
                    "proc": proc,
                    "text": data.decode("utf-8", "replace"),
                }
            )

        return on_data

    # ── kinds ──
    async def run(self) -> str:
        kind = self.block["kind"]
        try:
            if kind in ("command", "loop"):
                self.status = await self._command(
                    "p0", self.block["node"], self.block["command"], cap=self._cap()
                )
            elif kind == "steps":
                self.status = await self._steps()
            elif kind == "traffic":
                self.status = await self._traffic()
            elif kind == "group":
                self.status = await self._group()
            else:  # wait
                await self._cut.wait()
                self.status = self._cut_status()
        except Exception as exc:  # recorded, never fatal to the recording
            self.status = "error"
            self.ctx.publish(
                {
                    "type": "output",
                    "block": self.id,
                    "proc": "",
                    "text": f"{type(exc).__name__}: {exc}\n",
                }
            )
        return self.status or "error"

    def _cap(self) -> float | None:
        """A command that should end by itself gets the scenario step cap."""
        if self.block["timing"]["run"] == "done":
            return float(self.ctx.settings.scenario_step_max_seconds)
        return None

    async def _command(self, proc: str, node: str, command: str, *, cap: float | None) -> str:
        ctx = self.ctx
        self._proc(proc, node, "start", command=command)
        on_data = self._output(proc)
        try:
            stream = await ctx.engine.exec_stream(
                ctx.state, node, marked.marked_argv(self.value, command)
            )
        except LookupError as exc:
            on_data(f"{exc}\n".encode())
            self._proc(proc, node, "end", status="error", exit=None)
            return "error"
        pump = asyncio.ensure_future(stream.pump(on_data, on_data))
        cut = asyncio.ensure_future(self._cut.wait())
        status, code = "cut", None
        try:
            done, _ = await asyncio.wait(
                {pump, cut}, timeout=cap, return_when=asyncio.FIRST_COMPLETED
            )
            if pump in done and not pump.cancelled() and pump.exception() is None:
                code = pump.result()
                status = "ok" if code == 0 else "failed"
            elif pump in done:
                status = "error"
            elif cut in done:
                status = self._cut_status()
            else:
                status = "timeout"
        finally:
            cut.cancel()
            if not pump.done():
                await stream.remove()
                with contextlib.suppress(BaseException):
                    await pump
            # Whatever the command left behind (detached, nohup) goes too.
            await marked.kill_marked(ctx.engine, ctx.state, [node], self.value)
            self._proc(proc, node, "end", status=status, exit=code)
        return status

    async def _group(self) -> str:
        """One detached command per member; runs until every member's command
        exited (``done``) or until cut, then every member's marked processes
        are killed."""
        ctx = self.ctx
        members: list[str] = list(self.block["members"])
        procs = [f"m{i}" for i in range(len(members))]
        cmds = [
            (node, marked.marked_argv(self.value, group_command(self.block, i)))
            for i, node in enumerate(members)
        ]
        for proc, node in zip(procs, members, strict=True):
            self._proc(proc, node, "start", command=self.block["template"])
        errors = await ctx.engine.exec_detached(
            ctx.state, cmds, parallel=ctx.settings.dataset_exec_parallel
        )
        started = []
        failed = 0
        for proc, node, err in zip(procs, members, errors, strict=True):
            if err is None:
                started.append((proc, node))
            else:
                failed += 1
                self._proc(proc, node, "end", status="error", exit=None)
                if failed <= 5:
                    self._output(proc)(f"{node}: {err}\n".encode())
        self.ctx.publish(
            {
                "type": "output",
                "block": self.id,
                "proc": "",
                "text": f"Started on {len(started)} of {len(members)} devices\n",
            }
        )
        if not started:
            return "error"
        if self.block["timing"]["run"] == "done":
            status, started = await self._until_members_exit(started)
        else:
            await self._cut.wait()
            status = self._cut_status()
        await marked.kill_marked(ctx.engine, ctx.state, [n for _, n in started], self.value)
        t = time.time()
        for proc, node in started:
            self._proc(proc, node, "end", status=status, exit=None, t=t)
        return status if not failed else "failed"

    async def _until_members_exit(
        self, started: list[tuple[str, str]]
    ) -> tuple[str, list[tuple[str, str]]]:
        """Wait until no member still runs the block's marked command (checked
        at growing intervals, at most every ``GROUP_POLL_S``), it is cut, or the
        step cap passes. Returns the status and the members still running;
        each member that finished gets its ledger end when it was seen gone."""
        ctx = self.ctx
        cap = self._cap()
        deadline = time.monotonic() + cap if cap else None
        left = list(started)
        wait = 1.0
        cut = asyncio.ensure_future(self._cut.wait())
        try:
            while left:
                await asyncio.wait({cut}, timeout=wait)
                if cut.done():
                    return self._cut_status(), left
                wait = min(wait + 1.0, GROUP_POLL_S)
                running = await marked.running_marked(
                    ctx.engine, ctx.state, [n for _, n in left], self.value
                )
                t = time.time()
                for proc, node in left:
                    if node not in running:
                        self._proc(proc, node, "end", status="ok", exit=None, t=t)
                left = [(proc, node) for proc, node in left if node in running]
                if left and deadline is not None and time.monotonic() > deadline:
                    return "timeout", left
            return "ok", left
        finally:
            cut.cancel()

    async def _steps(self) -> str:
        worst = "ok"
        for step in self.block["steps"]:
            if self.was_cut:
                break
            status = await self._command(
                f"s{step['index']}",
                step["node"],
                step["command"],
                cap=float(self.ctx.settings.scenario_step_max_seconds),
            )
            if status in ("failed", "timeout", "error") and worst == "ok":
                worst = status
            if status == "cut":
                return "cut"
        if self.was_cut and self.cut_reason != "deadline":
            return "cut"
        return worst

    async def _traffic(self) -> str:
        ctx = self.ctx
        flows: list[dict[str, Any]] = self.block.get("planned_flows") or []
        by_id = {f["id"]: f for f in flows}
        timing = self.block["timing"]
        duration = int(timing["seconds"]) if timing["run"] == "for" else None
        spec = driver_spec(
            flows, ctx.pids, duration=duration, interval=1.0, ramp=0.0, names=ctx.names
        )
        load = [f["id"] for f in flows if not everyday.is_everyday(f)]
        tally = everyday.Tally(flows)
        parsers = {
            **{client_proc(fid): Iperf3StreamParser(fid, "client") for fid in load},
            **{server_proc(fid): Iperf3StreamParser(fid, "server") for fid in load},
        }
        crashed: list[bool] = []
        raw = (ctx.directory / f"traffic-{self.id}.ndjson").open("a")
        lock = threading.Lock()

        def on_event(evt: dict[str, Any]) -> None:  # the driver's output thread
            proc = evt.get("p")
            with lock:
                if proc == everyday.PROC and evt.get("k") == "out":
                    line = str(evt.get("line") or "")
                    raw.write(line + "\n")
                    if (conn := tally.read(line)) is not None:
                        self._everyday_conn(by_id, conn)
                    return
                raw.write(json.dumps(evt) + "\n")
            if proc == everyday.PROC and evt.get("k") == "exit":
                crashed.append(evt.get("code") not in (0, -2))  # -2: stopped while starting
            if not proc or proc not in parsers:
                return
            fid, role = split_proc(proc)
            flow = by_id[fid]
            node = flow["client"] if role == "client" else flow["server"]
            k = evt.get("k")
            if k == "started":
                self._proc(
                    proc, node, "start", t=evt.get("t"), command=" ".join(spec_argv.get(proc, []))
                )
            elif k == "exit":
                code = evt.get("code")
                self._proc(
                    proc,
                    node,
                    "end",
                    t=evt.get("t"),
                    exit=code,
                    status="ok" if code == 0 else "failed",
                )
            elif k == "out":
                parser = parsers[proc]
                had = parser.start is not None
                parser.feed((str(evt.get("line") or "") + "\n").encode())
                if not had and parser.start is not None:
                    pair = {"client_start": parser.start, "server_start": None}
                    if role == "server":
                        pair = {"client_start": None, "server_start": parser.start}
                    for c in conns_from_iperf(block=self.id, flow=flow, **pair):
                        ctx.ledger.write(c.to_dict())

        spec_argv = {p["id"]: p["argv"] for p in spec["procs"]}
        driver = NetnsDriver(
            ctx.engine,
            ctx.settings,
            image=ctx.driver_image,
            job_id=ctx.job_id,
            owner=ctx.owner,
            lab_hash=ctx.state.lab_hash,
            purpose="driver",
        )
        for pair in tally.pairs.values():
            self._proc(pair.flow["id"], pair.flow["client"], "start", command="everyday traffic")
        if everyday.stretch([p.flow for p in tally.pairs.values()]) > 1:
            self._output("")(b"Too many busy pairs: slowed to spare the host\n")
        try:
            await driver.start(spec, on_event)
            await driver.wait_ready(spec["ready_timeout_s"] + 30)
            done = asyncio.ensure_future(driver.done_event().wait())
            cut = asyncio.ensure_future(self._cut.wait())
            try:
                await asyncio.wait({done, cut}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                done.cancel()
                cut.cancel()
            if not driver.done_event().is_set():
                await driver.stop(DRIVER_STOP_S)
            if driver.error or any(crashed):
                return "failed"
            if tally.pairs and not any(p.answered for p in tally.pairs.values()):
                return "failed" if tally.requests() else self._cut_status()
            if self.was_cut:
                return self._cut_status()
            failed = [p for p in parsers.values() if p.errors and p.start is None]
            return "failed" if failed and len(failed) == len(parsers) else "ok"
        finally:
            await driver.remove()
            with lock:
                raw.close()
                for conn in tally.still_open():
                    self._everyday_conn(by_id, conn)
            self._everyday_end(tally)

    def _everyday_conn(self, flows: dict[str, dict[str, Any]], row: dict[str, Any]) -> None:
        conn = conn_from_everyday(block=self.id, flow=flows[row["f"]], row=row)
        self.ctx.ledger.write(conn.to_dict())

    def _everyday_end(self, tally: everyday.Tally) -> None:
        """Each pair's end, and which receivers never answered, by name."""
        note = everyday.silent_text(tally.silent(), lambda n: self.ctx.titles.get(n, n))
        if note:
            self._output("")(f"{note}\n".encode())
        t = time.time()
        for pair in tally.pairs.values():
            ok = pair.answered or not pair.requests
            self._proc(
                pair.flow["id"],
                pair.flow["client"],
                "end",
                status="ok" if ok else "failed",
                exit=None,
                t=t,
                **({"note": note} if note else {}),
            )
