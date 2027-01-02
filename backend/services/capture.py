"""Live packet capture on a deployed node interface or link, as a job.

A capture runs ``tcpdump -w -`` in a sidecar sharing the node's network
namespace (engine seam), so it works whatever image the node runs
(``CaptureSession``; dataset recordings run several at once). The pcap
stream is relayed into ``artifacts/<job>/capture.pcap`` one whole record at a
time, so the file is a valid capture at every moment (downloads and the live
Wireshark stream read only up to ``committed``). Packet summaries go to the
job's live channel for the browser, rate-limited; the pcap always has
everything. What Modbus and IEC-104 packets say, and the last value of every point they
name, come along (``domain/process_values.py``), from all packets and not only the listed.

Jobs: kind ``capture``, subject ``capture:<topology>:<node>:<interface>`` (a
second request for the same interface returns the running job), stoppable:
stopping keeps the pcap and finishes the job as ``succeeded``. Steps:
``images`` (the tool image) → ``attach`` (checks the interface, starts the
sidecar, records the environment) → ``capture``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

import catalog
from api.errors import Conflict
from db.models import Job, Topology
from domain.links import TargetError, resolve_target
from domain.packets import summarize
from domain.pcap import PcapError, PcapSplitter, Record
from domain.process_values import Said, Watcher
from engine.base import EngineState, SidecarSpec
from services import deployment, environment, events, jobs
from services.jobs import JobRunner
from services.live import Channel

log = logging.getLogger(__name__)

KIND = "capture"
PCAP_NAME = "capture.pcap"
RUN_NAME = "run.json"
DEFAULT_SNAPLEN = 262144
STDERR_KEEP = 16_384
PUBLISH_EVERY_S = 0.25
BATCH_MAX = 200
RECENT_KEPT = 200
COMMANDS_KEPT = 200  # of the commands before those

# Relays of running captures, by job id: downloads and the live Wireshark
# stream read the pcap only up to what a relay has committed.
_ACTIVE: dict[str, PcapRelay] = {}


def subject(topology_id: str, node_id: str, interface: str) -> str:
    return f"capture:{topology_id}:{node_id}:{interface}"


def active_relay(job_id: str) -> PcapRelay | None:
    return _ACTIVE.get(job_id)


class Shown:
    """What a view that opens now starts from: the last packets, the commands before them,
    and every value."""

    def __init__(self) -> None:
        self.watcher = Watcher()
        self._recent: deque[tuple[int, Record, Said | None]] = deque(maxlen=RECENT_KEPT)
        self._commands: deque[tuple[int, Record, Said | None]] = deque(maxlen=COMMANDS_KEPT)

    def add(self, n: int, rec: Record, linktype: int | None) -> Said | None:
        said = self.watcher.look(rec.ts, rec.data, linktype)
        self._recent.append((n, rec, said))
        if said and said.command:
            self._commands.append((n, rec, said))
        return said

    def packets(self) -> list[tuple[int, Record, Said | None]]:
        first = self._recent[0][0] if self._recent else 0
        return [c for c in self._commands if c[0] < first] + list(self._recent)


def listed(
    packets: list[tuple[int, Record, Said | None]], linktype: int | None
) -> list[dict[str, Any]]:
    return [
        summarize(n, r.ts, r.data, r.origlen, linktype, said).to_dict() for n, r, said in packets
    ]


# ── the relay (runs on the sidecar's pump thread) ─────────────────────


class PcapRelay:
    """Splits the pcap stream into records, appends them to the file, counts,
    enforces the caps and batches packet summaries for the live channel."""

    def __init__(
        self,
        path: Path,
        channel: Channel | None,
        loop: asyncio.AbstractEventLoop,
        *,
        max_bytes: int,
        max_packets: int | None,
        ui_max_pps: int,
    ) -> None:
        self.path = path
        self._fh = path.open("wb")
        self._channel = channel
        self._loop = loop
        self._splitter = PcapSplitter()
        self._lock = threading.Lock()
        self.max_bytes = max_bytes
        self.max_packets = max_packets
        self.ui_max_pps = ui_max_pps
        self.committed = 0  # file bytes that are whole, flushed records
        self.packets = 0
        self.wire_bytes = 0
        self.undecoded = 0
        self.limit_hit: str | None = None
        self.error: str | None = None
        self.done = False
        self.stopped = asyncio.Event()  # set (on the loop) when a cap is hit
        # Set (on the loop) once tcpdump is capturing: the pcap header arrived
        # or it printed its "listening on" banner.
        self.ready = asyncio.Event()
        self._stderr = bytearray()
        self._batch: list[dict[str, Any]] = []
        # Kept whether or not anyone watches, for a live view opened mid-capture.
        self._shown = Shown() if channel else None
        self._window = (0.0, 0)  # (second started, packets decoded in it)
        self._last_publish = 0.0

    @property
    def linktype(self) -> int | None:
        return self._splitter.linktype

    def _mark_ready(self) -> None:
        if not self.ready.is_set():
            self._loop.call_soon_threadsafe(self.ready.set)

    def _hit(self, why: str) -> None:
        if self.limit_hit is None:
            self.limit_hit = why
            self._loop.call_soon_threadsafe(self.stopped.set)

    def on_stdout(self, chunk: bytes) -> None:
        with self._lock:
            if self.limit_hit or self.done:
                return
            had_header = self._splitter.header is not None
            try:
                records = self._splitter.feed(chunk)
            except PcapError as exc:
                self.error = str(exc)
                self._hit("corrupt")
                return
            if not had_header and self._splitter.header is not None:
                self._fh.write(self._splitter.header)
                self.committed += len(self._splitter.header)
                self._mark_ready()
            watching = self._channel is not None and self._channel.subscribers > 0
            now = time.monotonic()
            for rec in records:
                if self.committed + len(rec.raw) > self.max_bytes:
                    self._hit("limit:size")
                    break
                self._fh.write(rec.raw)
                self.committed += len(rec.raw)
                self.packets += 1
                self.wire_bytes += rec.origlen
                said = self._shown and self._shown.add(self.packets, rec, self.linktype)
                if watching:
                    start, count = self._window
                    if now - start >= 1.0:
                        start, count = now, 0
                    # A command is what one watches for: a busy link must not hide it.
                    most = self.ui_max_pps * (2 if said and said.command else 1)
                    if count < most:
                        self._batch.append(
                            summarize(
                                self.packets, rec.ts, rec.data, rec.origlen, self.linktype, said
                            ).to_dict()
                        )
                        count += 1
                    else:
                        self.undecoded += 1
                    self._window = (start, count)
                if self.max_packets and self.packets >= self.max_packets:
                    self._hit("limit:packets")
                    break
            self._fh.flush()
            if self._batch and (
                now - self._last_publish >= PUBLISH_EVERY_S or len(self._batch) >= BATCH_MAX
            ):
                self._publish_locked(now)

    def on_stderr(self, chunk: bytes) -> None:
        with self._lock:
            if b"listening on" in chunk or b"listening on" in bytes(self._stderr[-32:]) + chunk:
                self._mark_ready()
            self._stderr.extend(chunk)
            if len(self._stderr) > STDERR_KEEP:
                del self._stderr[: len(self._stderr) - STDERR_KEEP]

    def _publish_locked(self, now: float) -> None:
        batch, self._batch = self._batch, []
        self._last_publish = now
        if self._channel is None:
            return
        news = self._shown.watcher.take_news() if self._shown else {}
        self._channel.publish_threadsafe(
            {"type": "packets", "items": batch, "undecoded": self.undecoded, **news}
        )

    def so_far(self) -> dict[str, Any]:
        with self._lock:
            packets = self._shown.packets() if self._shown else []
        return {"recent": listed(packets, self.linktype), **self.process()}

    def process(self) -> dict[str, Any]:
        """Every value so far and how many commands."""
        with self._lock:
            return self._shown.watcher.everything() if self._shown else {}

    def flush_live(self) -> None:
        with self._lock:
            watching = self._channel is not None and self._channel.subscribers > 0
            if self._batch or (watching and self._shown and self._shown.watcher.news):
                self._publish_locked(time.monotonic())

    @property
    def stderr(self) -> str:
        with self._lock:
            return self._stderr.decode("utf-8", "replace")

    def close(self) -> None:
        self.flush_live()
        with self._lock:
            self.done = True
            with contextlib.suppress(OSError):
                self._fh.close()


_TCPDUMP_TOTALS = {
    "captured": re.compile(r"(\d+) packets? captured"),
    "received_by_filter": re.compile(r"(\d+) packets? received by filter"),
    "dropped_by_kernel": re.compile(r"(\d+) packets? dropped by kernel"),
}


def tcpdump_totals(stderr: str) -> dict[str, int]:
    out = {}
    for key, rx in _TCPDUMP_TOTALS.items():
        m = rx.search(stderr)
        if m:
            out[key] = int(m.group(1))
    return out


def last_error_line(stderr: str) -> str:
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
    lines = [ln for ln in lines if not ln.startswith("tcpdump: listening on")]
    return lines[-1] if lines else "tcpdump exited"


def tcpdump_argv(interface: str, snaplen: int, bpf: str) -> list[str]:
    argv = [
        "tcpdump",
        "-i",
        interface,
        "-n",
        "-U",
        "--immediate-mode",
        "-B",
        "4096",
        "-s",
        str(snaplen or DEFAULT_SNAPLEN),
        "-w",
        "-",
    ]
    if bpf.strip():
        # One argument after "--": never a shell, never parsed as an option.
        argv += ["--", bpf.strip()]
    return argv


# ── one capture point: a tcpdump sidecar relayed into a pcap ───────────


class CaptureSession:
    """``tcpdump`` on one node interface (a sidecar in the node's network
    namespace), its pcap stream relayed into ``path``.

    A capture job runs one; a dataset recording runs one per capture point,
    started together. ``endpoint`` is a resolved ``domain.links.Endpoint``
    (as a dict). Without a ``channel`` no packet summaries are made.
    """

    def __init__(
        self,
        engine: Any,
        state: EngineState,
        endpoint: dict[str, Any],
        path: Path,
        *,
        image: str,
        job_id: str,
        owner: str,
        purpose: str = "capture",
        snaplen: int = 0,
        bpf: str = "",
        max_bytes: int,
        max_packets: int | None = None,
        channel: Channel | None = None,
        ui_max_pps: int = 0,
    ) -> None:
        self.engine = engine
        self.state = state
        self.endpoint = endpoint
        self.path = path
        self.image = image
        self.job_id = job_id
        self.owner = owner
        self.purpose = purpose
        self.snaplen = snaplen
        self.bpf = bpf
        self.max_bytes = max_bytes
        self.max_packets = max_packets
        self.channel = channel
        self.ui_max_pps = ui_max_pps
        self.relay: PcapRelay | None = None
        self.sidecar: Any = None
        self.pump: asyncio.Future | None = None
        self.exit_code: int | None = None

    @property
    def label(self) -> str:
        return f"{self.endpoint['machine']} {self.endpoint['interface']}"

    async def check_attached(self) -> None:
        """The interface is still on the collision domain it was deployed on."""
        ep = self.endpoint
        attached = {i.name: i for i in await self.engine.node_interfaces(self.state, ep["node_id"])}
        live = attached.get(ep["interface"])
        if live is None or (
            live.collision_domain and live.collision_domain != ep["collision_domain"]
        ):
            raise RuntimeError(
                f"{ep['machine']} {ep['interface']} is no longer attached to "
                f"{ep['collision_domain']} (redeploy the topology)"
            )

    async def start(self) -> None:
        """Open the pcap, start the sidecar and pump its output into the relay."""
        self.relay = PcapRelay(
            self.path,
            self.channel,
            asyncio.get_running_loop(),
            max_bytes=self.max_bytes,
            max_packets=self.max_packets,
            ui_max_pps=self.ui_max_pps,
        )
        self.sidecar = await self.engine.start_sidecar(
            self.state,
            SidecarSpec(
                node_id=self.endpoint["node_id"],
                image=self.image,
                command=tcpdump_argv(self.endpoint["interface"], self.snaplen, self.bpf),
                purpose=self.purpose,
                job_id=self.job_id,
                owner=self.owner,
            ),
        )
        self.pump = asyncio.ensure_future(
            self.sidecar.pump(self.relay.on_stdout, self.relay.on_stderr)
        )

    async def wait_ready(self, timeout: float) -> bool:
        """True once tcpdump captures; False if it exited first or ``timeout`` passed."""
        assert self.relay is not None and self.pump is not None
        ready = asyncio.ensure_future(self.relay.ready.wait())
        try:
            await asyncio.wait(
                {ready, self.pump}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            ready.cancel()
        return self.relay.ready.is_set() and not self.pump.done()

    async def tool_version(self) -> str:
        with contextlib.suppress(Exception):
            _, text = await self.sidecar.exec(["tcpdump", "--version"])
            return text.splitlines()[0].strip() if text else ""
        return ""

    async def stop(self, grace: float = 5.0) -> int | None:
        """SIGINT tcpdump (it flushes and prints its totals), wait up to
        ``grace``, then remove the sidecar if it is still there."""
        pump = self.pump
        if pump is None:
            return None
        if not pump.done():
            with contextlib.suppress(Exception):
                await self.sidecar.signal("SIGINT")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(pump), timeout=grace)
        if pump.done() and not pump.cancelled():
            self.exit_code = pump.result()
        await self.abort()
        return self.exit_code

    async def abort(self) -> None:
        """Remove the sidecar now and wait for its pump (idempotent)."""
        if self.pump is not None and not self.pump.done():
            await self.sidecar.remove()
            with contextlib.suppress(BaseException):
                await self.pump

    async def remove(self) -> None:
        if self.sidecar is not None:
            with contextlib.suppress(Exception):
                await self.sidecar.remove()

    def stats(self) -> dict[str, Any]:
        relay = self.relay
        if relay is None:
            return {"packets": 0, "bytes": 0, "file_bytes": 0}
        return {"packets": relay.packets, "bytes": relay.wire_bytes, "file_bytes": relay.committed}

    def close(self) -> None:
        if self.relay is not None:
            self.relay.close()


# ── starting (request side) ──────────────────────────────────────────


def start_capture(db: Session, runner: JobRunner, topo: Topology, req: dict[str, Any]):
    """Create (or return the running) capture job; (job, created)."""
    settings = runner.settings
    assert settings is not None
    with runner.admission:
        db.refresh(topo)
        if topo.status != "deployed":
            raise Conflict(
                "Deploy the topology before capturing", code="bad_state", status=topo.status
            )
        links, mapping = deployment.deployed_links(topo)
        try:
            ep = resolve_target(links, req["target"])
        except TargetError as exc:
            raise Conflict(str(exc), code=exc.code) from None
        subj = subject(topo.id, ep.node_id, ep.interface)
        existing = jobs.active_for_subject(db, subj)
        if existing is not None:
            return existing, False
        running = sum(
            1 for _ in db.query(Job.id).filter(Job.kind == KIND, Job.status.in_(jobs.ACTIVE))
        )
        if running >= settings.max_active_captures:
            raise Conflict(
                f"{running} captures are already running (the limit is "
                f"{settings.max_active_captures}); stop one first",
                code="too_many_captures",
            )
        limits = {
            "max_seconds": min(
                req.get("max_seconds") or settings.capture_max_seconds, settings.capture_max_seconds
            ),
            "max_bytes": min(
                req.get("max_bytes") or settings.capture_max_bytes, settings.capture_max_bytes
            ),
            "max_packets": req.get("max_packets") or None,
        }
        node_ids = [ep.node_id] + ([ep.peer_node_id] if ep.peer_node_id else [])
        params = {
            "target": req["target"],
            "endpoint": ep.to_dict(),
            "mapping": mapping,
            "filter": (req.get("filter") or "").strip(),
            "snaplen": req.get("snaplen") or 0,
            "limits": limits,
            "label": req.get("label") or f"{ep.machine} {ep.interface}",
            "node_ids": node_ids,
            "connection_ids": [ep.connection_id] if ep.connection_id else [],
        }
        job = jobs.create_job(db, KIND, subject=subj, topology_id=topo.id, params=params)
        events.record(
            db,
            type="capture.requested",
            message=f"Capture requested on {ep.machine} {ep.interface}",
            topology_id=topo.id,
            job_id=job.id,
        )
        db.commit()
    db.refresh(job)
    runner.submit(job.id)
    return job, True


# ── the job ───────────────────────────────────────────────────────────


def _load(runner: JobRunner, job_id: str) -> tuple[dict[str, Any], Topology, EngineState | None]:
    with runner.session_factory() as db:
        job = db.get(Job, job_id)
        topo = db.get(Topology, job.topology_id)
        db.expunge(topo)
        return dict(job.params or {}), topo, EngineState.from_dict(topo.engine_state)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    tmp.replace(path)


async def run_capture(runner: JobRunner, job_id: str) -> None:
    settings, store, hub = runner.settings, runner.artifacts, runner.live
    assert settings is not None and store is not None and hub is not None
    engine = runner.engine
    channel = hub.open(job_id)
    params, topo, state = _load(runner, job_id)
    ep = params["endpoint"]
    limits = params.get("limits") or {}
    run_path = store.path(job_id, RUN_NAME, create_dir=True)
    started = datetime.now(UTC)
    relay: PcapRelay | None = None
    session: CaptureSession | None = None
    env: dict[str, Any] = {}
    stopped_by: str | None = None
    exit_code: int | None = None
    try:
        async with runner.step(job_id, "images"):
            tool = catalog.tool_image("capture")
            assert runner.images is not None
            await runner.images.ensure_images(
                runner, job_id, [tool], stale_event="capture.images_stale", rebuild_stale=True
            )

        async with runner.step(job_id, "attach", message=f"{ep['machine']} {ep['interface']}"):
            if topo.status != "deployed" or state is None:
                raise RuntimeError("The topology is not deployed")
            session = CaptureSession(
                engine,
                state,
                ep,
                store.path(job_id, PCAP_NAME),
                image=tool,
                job_id=job_id,
                owner=settings.ensure_instance_id(),
                snaplen=params.get("snaplen") or 0,
                bpf=params.get("filter") or "",
                max_bytes=int(limits.get("max_bytes") or settings.capture_max_bytes),
                max_packets=limits.get("max_packets"),
                channel=channel,
                ui_max_pps=settings.capture_ui_max_pps,
            )
            await session.check_attached()
            await session.start()
            relay = session.relay
            assert relay is not None
            _ACTIVE[job_id] = relay
            runner.log(job_id, f"Sidecar {session.sidecar.name}")
            versions = {}
            if version := await session.tool_version():
                versions["tcpdump"] = version
            env = await environment.snapshot(
                engine, settings, topo, state, tool_ref=tool, tool_versions=versions
            )
            _write_json(
                run_path,
                {"kind": KIND, "params": params, "environment": env, "started_at": started},
            )

        async with runner.step(
            job_id, "capture", message=f"Capturing on {ep['machine']} {ep['interface']}"
        ):
            pump = session.pump
            assert pump is not None
            stop = asyncio.ensure_future(runner.stop_event(job_id).wait())
            capped = asyncio.ensure_future(relay.stopped.wait())
            deadline = time.monotonic() + float(
                limits.get("max_seconds") or settings.capture_max_seconds
            )
            last = (time.monotonic(), 0, 0)
            try:
                while True:
                    done, _ = await asyncio.wait(
                        {pump, stop, capped}, timeout=1.0, return_when=asyncio.FIRST_COMPLETED
                    )
                    now = time.monotonic()
                    t0, p0, b0 = last
                    pps = (relay.packets - p0) / max(now - t0, 1e-6)
                    bps = (relay.wire_bytes - b0) * 8 / max(now - t0, 1e-6)
                    last = (now, relay.packets, relay.wire_bytes)
                    relay.flush_live()
                    channel.publish(
                        {
                            "type": "status",
                            "packets": relay.packets,
                            "bytes": relay.wire_bytes,
                            "file_bytes": relay.committed,
                            "pps": round(pps, 1),
                            "bps": round(bps),
                            "undecoded": relay.undecoded,
                        },
                        replay=False,
                    )
                    runner.progress(
                        job_id,
                        "capture",
                        f"{relay.packets} packets · {relay.committed / 1e6:.1f} MB",
                        min_interval=2.0,
                    )
                    if pump in done:
                        stopped_by = "sidecar_exit"
                        break
                    if stop in done:
                        stopped_by = runner.stop_code(job_id) or "user"
                        break
                    if capped in done:
                        stopped_by = relay.limit_hit or "limit"
                        break
                    if now >= deadline:
                        stopped_by = "limit:time"
                        break
                exit_code = await session.stop()
            finally:
                for task in (stop, capped):
                    task.cancel()
                await session.abort()
            if relay.error:
                raise RuntimeError(f"The capture stream broke: {relay.error}")
            if stopped_by == "sidecar_exit" and exit_code not in (0, None) and relay.packets == 0:
                raise RuntimeError(last_error_line(relay.stderr))
            runner.progress(
                job_id, "capture", f"{relay.packets} packets · {relay.committed / 1e6:.1f} MB"
            )
    finally:
        if session is not None:
            await session.remove()
        result = _result(params, relay, started, stopped_by, exit_code)
        _ACTIVE.pop(job_id, None)
        if relay is not None:
            relay.close()
        with contextlib.suppress(Exception):
            runner.set_result(job_id, result)
        with contextlib.suppress(Exception):
            _write_json(
                run_path,
                {
                    "kind": KIND,
                    "params": params,
                    "environment": env,
                    "started_at": started,
                    "result": result,
                },
            )
        channel.close({"type": "end", "result": result})
        hub.prune()


def _result(
    params: dict[str, Any],
    relay: PcapRelay | None,
    started: datetime,
    stopped_by: str | None,
    exit_code: int | None,
) -> dict[str, Any]:
    ended = datetime.now(UTC)
    totals = tcpdump_totals(relay.stderr) if relay else {}
    return {
        "endpoint": params.get("endpoint"),
        "filter": params.get("filter") or "",
        "snaplen": params.get("snaplen") or DEFAULT_SNAPLEN,
        "packets": relay.packets if relay else 0,
        "bytes": relay.wire_bytes if relay else 0,
        "file_bytes": relay.committed if relay else 0,
        "undecoded": relay.undecoded if relay else 0,
        "dropped_by_kernel": totals.get("dropped_by_kernel"),
        "received_by_filter": totals.get("received_by_filter"),
        "started_at": started.isoformat(),
        "ended_at": ended.isoformat(),
        "duration_s": round((ended - started).total_seconds(), 3),
        "stopped_by": stopped_by,
        "exit_code": exit_code,
        "pcap": PCAP_NAME if relay and relay.committed else None,
    }


def register(runner: JobRunner) -> None:
    runner.register(KIND, run_capture, cancellable=True, stoppable=True)
