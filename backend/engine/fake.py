"""In-memory DeploymentEngine for tests: deploys succeed instantly and every node
reports running. ``AE3GIS_ENGINE=fake`` runs the engine built on this one,
``engine.demo``, whose devices can be typed in. Test hooks:

- ``fail_deploy`` / ``fail_destroy``: raise instead of deploying/destroying.
- ``fail_after_create``: create the lab, then raise (a deploy that dies part-way).
- ``crash_nodes``: node id -> container output; those nodes exit right after start.
- ``pull_gate`` / ``build_gate``: an ``asyncio.Event`` that pulls / builds wait on.
- ``fail_build``: image ref -> error message.
- ``fail_sidecar``: sidecar purpose -> stderr text; that sidecar exits 1 at once.
- ``exec_results``: command line -> (exit code, stdout[, stderr]) for ``exec_stream`` (the
  scenario runner); unknown commands echo themselves and exit 0 (a background
  run's, which carry its marker, and a dataset recording's loops keep running),
  a ``None`` exit code models a command that runs until the step is stopped.
- ``capture_packets``: frames every capture sidecar emits (default: pings at
  ``capture_pps``).
- ``fail_helper``: helper purpose -> stderr text; that helper exits 1 at once.
- ``monitor_interval``: seconds between collector sweeps (default: its
  ``--interval``); ``fake_mem_per_node``: host memory each running node takes;
  ``oom_nodes``: nodes whose cgroup reports an OOM kill.
- ``fake_traffic_nodes`` / ``fake_procs``: the live lab view (collector
  ``--procs``): nodes whose links carry traffic, and node id -> [(name,
  command line)] it runs. A long-running ``exec_stream`` shows up as both.
- ``traffic_interval``: seconds between iperf3 intervals of the fake driver;
  ``fail_listen``: nodes whose traffic servers never listen; ``unreachable``:
  nodes whose readiness probes (and exercises' reach checks) fail; ``unstarted_clients``: how many of a
  run's last clients the driver never gets to start.
- ``qdiscs``: (node id, interface) -> the ``tc`` line in effect there (link
  conditions); ``no_netem``: the kernel refuses them all.

A capture sidecar behaves like tcpdump: it streams a pcap and prints its
totals when signalled. Helpers (``start_helper``: the collector and the netns
driver) are in ``engine/fake_helpers.py``. ``calls`` records sidecar and
helper removals and lab teardown in order.

Images under ``ae3gis.local/`` (built by AE3GIS, never pulled) are absent until
built; other refs follow ``present_images``. ``build_delay`` paces the simulated
build output so the UI can show progress.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from domain.pcap import global_header, record
from domain.plan import LabPlan
from engine import fake_tools as tools
from engine.base import (
    BuildError,
    BuildSpec,
    BuildSupport,
    ContainerRef,
    EngineState,
    HelperSpec,
    ImageInfo,
    LabRef,
    NodeInterface,
    NodeLog,
    NodeRuntimeInfo,
    NodeStatus,
    Progress,
    SidecarInfo,
    SidecarSpec,
    normalize_ref,
)
from engine.docker_sidecar import helper_labels, sidecar_labels
from engine.fake_helpers import (
    FakeCapture,
    FakeCollector,
    FakeDriver,
    FakeHelper,
    fake_container_id,
)
from engine.kathara.naming import lab_hash as hash_for_name

if TYPE_CHECKING:
    from fastapi import WebSocket

LOCAL_PREFIX = "ae3gis.local/"


@dataclass
class _Lab:
    state: EngineState
    running: set[str] = field(default_factory=set)
    plan: LabPlan | None = None
    started: float = field(default_factory=time.monotonic)


class FakeSidecar:
    """A sidecar whose output is produced by a task instead of a container."""

    def __init__(self, engine: FakeEngine, spec: SidecarSpec, lab: _Lab) -> None:
        self.engine = engine
        self.spec = spec
        self.lab = lab
        self.node_id = spec.node_id
        machine = lab.state.nodes.get(spec.node_id, spec.node_id)
        self.name = f"ae3gis-{spec.purpose}-{spec.job_id[:8]}-{machine}-{uuid.uuid4().hex[:4]}"
        self.id = fake_container_id(self.name)
        self.status = "running"
        self.signalled = asyncio.Event()
        self._out: asyncio.Queue[tuple[str, bytes] | int] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self.exit_code: int | None = None

    # producer side
    def emit(self, stream: str, data: bytes) -> None:
        self._out.put_nowait((stream, data))

    def exit(self, code: int) -> None:
        if self.exit_code is None:
            self.exit_code = code
            self.status = "exited"
            self._out.put_nowait(code)

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        try:
            fail = self.engine.fail_sidecar.get(self.spec.purpose)
            if fail:
                self.emit("stderr", (fail + "\n").encode())
                self.exit(1)
                return
            tool = self.spec.command[0] if self.spec.command else ""
            if tool == "tcpdump":
                await self._tcpdump()
            else:
                await self.signalled.wait()
                self.exit(0)
        except asyncio.CancelledError:
            self.exit(-1)

    async def _tcpdump(self) -> None:
        argv = self.spec.command
        iface = argv[argv.index("-i") + 1] if "-i" in argv else "eth0"
        limit = int(argv[argv.index("-c") + 1]) if "-c" in argv else None
        self.emit("stderr", tools.tcpdump_banner(iface))
        self.emit("stdout", global_header())
        src, dst = self.engine._ping_pair(self.lab, self.node_id, iface)
        count = 0
        frames = self.engine.capture_packets
        if frames is not None:
            for frame in frames[:limit] if limit else frames:
                self.emit("stdout", record(time.time(), frame))
                count += 1
        else:
            seq = 0
            while not self.signalled.is_set() and (limit is None or count < limit):
                seq += 1
                self.emit("stdout", tools.ping_records(src, dst, seq, time.time()))
                count += 2
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self.signalled.wait(), timeout=2 / max(self.engine.capture_pps, 0.001)
                    )
        if limit is None or count < limit:
            await self.signalled.wait()
        self.emit("stderr", tools.tcpdump_totals(count))
        self.exit(0)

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
        joined = " ".join(cmd)
        if "--version" in joined:
            return 0, "iperf 3.19.1 (fake)\ntcpdump version 4.99.5 (fake)\n"
        return 0, ""

    async def remove(self) -> None:
        self.engine.sidecars.pop(self.name, None)
        self.engine.calls.append(("remove_sidecar", self.name))
        self.signalled.set()
        if self._task and not self._task.done():
            self._task.cancel()
        self.exit(-1)


class FakeExec:
    """A command running in a node (``exec_stream``), output produced by a task.

    What it prints and its exit code come from ``engine.exec_results`` keyed on
    the command line; an unknown command echoes itself and exits 0. A result
    whose exit code is ``None`` models a command that runs until the step is
    stopped (``signal``/``remove``).
    """

    def __init__(self, engine: FakeEngine, node_id: str, argv: list[str], lab: _Lab) -> None:
        self.engine = engine
        self.node_id = node_id
        self.argv = argv
        machine = lab.state.nodes.get(node_id, node_id)
        self.name = f"fake-exec-{machine}-{uuid.uuid4().hex[:4]}"
        self.signalled = asyncio.Event()
        self._out: asyncio.Queue[tuple[str, bytes] | int] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self.exit_code: int | None = None

    @property
    def env(self) -> dict[str, str]:
        """Variables set by a leading ``env NAME=value …``."""
        out: dict[str, str] = {}
        if self.argv[:1] == ["env"]:
            for word in self.argv[1:]:
                if "=" not in word:
                    break
                name, _, value = word.partition("=")
                out[name] = value
        return out

    @property
    def command(self) -> str:
        """The command line: ``["sh", "-lc", line]`` -> ``line`` (after any
        leading ``env NAME=value``), else the argv."""
        argv = self.argv[1 + len(self.env) :] if self.argv[:1] == ["env"] else self.argv
        if len(argv) >= 3 and argv[0] in ("sh", "bash") and argv[1] in ("-lc", "-c"):
            return argv[2]
        return " ".join(argv)

    def emit(self, stream: str, data: bytes) -> None:
        self._out.put_nowait((stream, data))

    def exit(self, code: int) -> None:
        if self.exit_code is None:
            self.exit_code = code
            self._out.put_nowait(code)

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        try:
            self.engine.calls.append(("exec", self.command))
            # A background run's command (it carries the run's marker) keeps
            # running, as the loops and pollers it stands for do; so does a
            # dataset recording's loop (``ds-`` marker, a ``while`` line).
            # Anything else echoes itself and exits 0.
            marker = self.env.get("AE3GIS_BG")
            looping = marker is not None and (
                not marker.startswith("ds-") or self.command.startswith("while ")
            )
            default = (None, "") if looping else (0, self.command + "\n")
            code, output, *errors = self.engine.exec_results.get(self.command, default)
            if output:
                self.emit("stdout", output if isinstance(output, bytes) else output.encode())
            if errors:
                self.emit("stderr", errors[0].encode())
            if code is None:  # runs until stopped
                self.engine.running_execs.append(self)
                await self.signalled.wait()
                code = -1
            self.exit(code)
        except asyncio.CancelledError:
            self.exit(-1)
        finally:
            if self in self.engine.running_execs:
                self.engine.running_execs.remove(self)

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

    async def remove(self) -> None:
        self.signalled.set()
        if self._task and not self._task.done():
            self._task.cancel()
        self.exit(-1)


class FakeEngine:
    name = "fake"

    def __init__(self) -> None:
        self.labs: dict[str, _Lab] = {}
        self.fail_deploy: Exception | None = None
        self.fail_after_create: Exception | None = None
        self.fail_destroy: Exception | None = None
        self.crash_nodes: dict[str, str] = {}
        self.present_images: set[str] | None = None  # None = everything present
        self.pulled: list[str] = []
        # The platform each pull asked for (None: the host's).
        self.pull_platforms: dict[str, str | None] = {}
        self.pull_gate: asyncio.Event | None = None
        self.built: dict[str, ImageInfo] = {}  # normalized ref -> image
        self.builds: list[BuildSpec] = []
        self.build_gate: asyncio.Event | None = None
        self.fail_build: dict[str, str] = {}
        self.build_delay = 0.0
        self.platform = "linux/amd64"
        self.can_build = True
        self.sidecars: dict[str, FakeSidecar] = {}
        self.fail_sidecar: dict[str, str] = {}
        # ``exec_stream`` output: command line -> (exit code, stdout). A ``None``
        # exit code models a command that runs until the step is stopped.
        self.exec_results: dict[str, tuple[Any, ...]] = {}
        # ``exec_output`` web-UI relay: node id -> the HTML its view returns.
        self.web_ui_pages: dict[str, str] = {}
        self.capture_packets: list[bytes] | None = None
        self.capture_pps = 20.0
        # The dataset capture helper: nodes whose capture cannot start, or
        # stops after its first chunk.
        self.capture_fail_nodes: set[str] = set()
        self.capture_die_nodes: set[str] = set()
        # ``exec_detached``: every (node id, argv) started, and nodes refusing.
        self.detached: list[tuple[str, list[str]]] = []
        self.fail_detached: set[str] = set()
        # Marked detached commands still running: node id -> marker values. A
        # loop (``while :``) or a command in ``detached_running`` keeps running
        # until a kill script removes it; anything else ends at once.
        self.marked_alive: dict[str, set[str]] = {}
        self.detached_running: set[str] = set()
        self.traffic_interval = 0.0
        self.calls: list[tuple[str, str]] = []
        self.started_sidecars: list[SidecarSpec] = []
        self.helpers: dict[str, FakeHelper] = {}
        self.started_helpers: list[HelperSpec] = []
        self.fail_helper: dict[str, str] = {}
        self.monitor_interval: float | None = None
        self.fake_mem_per_node = 10_000_000
        self.fake_disk_per_node = 1_000_000  # what each node writes to Docker's disk
        # The fake network's capacity per traffic run (b/s): above it every
        # flow delivers its share. None: everything gets through.
        self.traffic_capacity_bps: float | None = None
        self.oom_nodes: set[str] = set()
        # The live lab view: see the module docstring. ``running_execs`` is kept
        # by FakeExec (the long-running ones count as traffic and as a process).
        self.fake_traffic_nodes: set[str] = set()
        self.fake_procs: dict[str, list[tuple[str, str]]] = {}
        self.running_execs: list[FakeExec] = []
        self.fail_listen: set[str] = set()  # nodes whose traffic servers never listen
        self.unreachable: set[str] = set()  # nodes whose readiness probes fail
        # An exercise's reach checks: (address, port or 0) that don't answer.
        self.no_answer: set[tuple[str, int]] = set()
        self.qdiscs: dict[tuple[str, str], str] = {}  # link conditions in effect
        self.no_netem = False
        self.unstarted_clients = 0  # a run's last clients the fake driver never starts
        self._pids: dict[tuple[str, str], int] = {}
        # Saved state: snapshots committed (ref -> node id), images removed, and
        # a failure to raise from ``snapshot_nodes``.
        self.snapshots: dict[str, str] = {}
        # Lab hash -> nodes that stand still: their class is paused, or a save left
        # them so (as when the backend died during it).
        self.paused: dict[str, set[str]] = {}
        self.fail_pause: Exception | None = None
        self.removed_images: list[str] = []
        self.fail_snapshot: Exception | None = None

    @staticmethod
    def _hash(state: EngineState) -> str:
        # Same fallback as the Kathara engine: a provisional state has only a name.
        return state.lab_hash or hash_for_name(state.lab_name)

    async def is_available(self) -> tuple[bool, str]:
        return True, "fake engine"

    async def deploy(self, plan: LabPlan, on_progress: Progress) -> EngineState:
        if self.fail_deploy:
            raise self.fail_deploy
        state = EngineState(
            engine=self.name,
            lab_name=plan.name,
            lab_hash=hash_for_name(plan.name),
            user_prefix="fake",
            nodes={n.id: n.machine_name for n in plan.nodes},
        )
        running = {nid for nid in state.nodes if nid not in self.crash_nodes}
        self.labs[state.lab_hash] = _Lab(state=state, running=running, plan=plan)
        if self.fail_after_create:
            raise self.fail_after_create
        on_progress(f"Started {len(plan.nodes)} machines")
        return state

    async def destroy(self, state: EngineState) -> None:
        if self.fail_destroy:
            raise self.fail_destroy
        await self.remove_sidecars(lab_hash=self._hash(state))
        self.calls.append(("destroy", self._hash(state)))
        self.qdiscs = {k: v for k, v in self.qdiscs.items() if k[0] not in state.nodes}
        self.labs.pop(self._hash(state), None)
        self.paused.pop(self._hash(state), None)

    async def status(self, state: EngineState) -> list[NodeStatus]:
        lab = self.labs.get(self._hash(state))
        frozen = self.paused.get(self._hash(state), set())

        def seen(nid: str) -> str:
            if not lab or nid not in lab.running:
                return "stopped"
            return "paused" if nid in frozen else "running"

        return [NodeStatus(node_id=nid, name=m, state=seen(nid)) for nid, m in state.nodes.items()]

    async def resolve_container(self, state: EngineState, node_id: str) -> str:
        lab = self.labs.get(self._hash(state))
        if not lab or node_id not in lab.running:
            raise LookupError(f"Device '{node_id}' is not running")
        return f"fake_{state.nodes.get(node_id, node_id)}"

    async def node_logs(self, state: EngineState, tail: int = 30) -> list[NodeLog]:
        lab = self.labs.get(self._hash(state))
        if not lab:
            return []
        return [
            NodeLog(node_id=nid, name=m, exit_code=1, log=self.crash_nodes.get(nid, ""))
            for nid, m in lab.state.nodes.items()
            if nid not in lab.running
        ]

    async def list_labs(self) -> list[LabRef]:
        return [
            LabRef(
                lab_hash=h,
                user_prefix=lab.state.user_prefix,
                machines=sorted(lab.state.nodes.values()),
                running=len(lab.running),
                total=len(lab.state.nodes),
            )
            for h, lab in self.labs.items()
        ]

    async def purge(self, lab_hash: str) -> None:
        await self.remove_sidecars(lab_hash=lab_hash)
        self.labs.pop(lab_hash, None)

    def _local(self, ref: str) -> ImageInfo | None:
        built = self.built.get(normalize_ref(ref))
        if built is not None:
            return built
        if ref.startswith(LOCAL_PREFIX):
            return None
        if self.present_images is None or ref in self.present_images:
            return ImageInfo(ref=ref, id=f"sha256:{abs(hash(ref)):x}")
        return None

    async def images_present(self, images: list[str]) -> dict[str, bool]:
        return {i: self._local(i) is not None for i in images}

    async def inspect_images(self, refs: list[str]) -> dict[str, ImageInfo | None]:
        return {r: self._local(r) for r in refs}

    async def build_support(self) -> BuildSupport:
        detail = "fake builder" if self.can_build else "builds disabled"
        return BuildSupport(self.can_build, detail, self.platform)

    async def build_image(self, spec: BuildSpec, on_line: Progress) -> None:
        if self.build_gate is not None:
            await self.build_gate.wait()
        self.builds.append(spec)
        lines = [
            '#0 building with "default" instance using docker driver',
            f"#1 [internal] load build definition from {spec.dockerfile}",
            "#2 [1/3] FROM docker.io/library/ubuntu:24.04",
            "#3 [2/3] RUN apt-get update && apt-get install -y --no-install-recommends tools",
            "#4 [3/3] COPY . /opt/app",
            "#5 exporting to image",
        ]
        for line in lines:
            on_line(line)
            if self.build_delay:
                await asyncio.sleep(self.build_delay)
        if spec.ref in self.fail_build:
            on_line(f"ERROR: {self.fail_build[spec.ref]}")
            raise BuildError(self.fail_build[spec.ref])
        on_line(f"#5 naming to {normalize_ref(spec.ref)} done")
        self.built[normalize_ref(spec.ref)] = ImageInfo(
            ref=spec.ref,
            id=f"sha256:{len(self.builds):064x}",
            labels=dict(spec.labels),
            created=datetime.now(UTC).isoformat(),
            size=180_000_000,
            arch=self.platform.split("/")[-1],
        )

    async def pull_image(
        self, image: str, on_progress: Progress, platform: str | None = None
    ) -> None:
        if self.pull_gate is not None:
            await self.pull_gate.wait()
        self.pulled.append(image)
        self.pull_platforms[image] = platform
        on_progress(f"{image}: Pull complete")
        if self.present_images is not None:
            self.present_images.add(image)

    # ── saved state ──
    async def snapshot_nodes(
        self, state: EngineState, repository: str, tag_suffix: str, on_progress: Progress
    ) -> dict[str, str]:
        if self.fail_snapshot:
            raise self.fail_snapshot
        lab = self.labs.get(self._hash(state))
        if lab is None:
            return {}
        out: dict[str, str] = {}
        for nid, mname in lab.state.nodes.items():
            ref = f"{repository}:{mname}-{tag_suffix}"
            self.snapshots[ref] = nid
            self.built[normalize_ref(ref)] = ImageInfo(ref=ref, id=f"sha256:{abs(hash(ref)):x}")
            on_progress(f"Saved {mname}")
            out[nid] = ref
        return out

    async def end_interrupted_save(self, state: EngineState) -> int:
        return len(self.paused.pop(self._hash(state), ()))

    async def pause_nodes(self, state: EngineState) -> int:
        if self.fail_pause:
            raise self.fail_pause
        lab = self.labs.get(self._hash(state))
        frozen = self.paused.setdefault(self._hash(state), set())
        new = (lab.running if lab else set()) - frozen
        frozen |= new
        return len(new)

    async def unpause_nodes(self, state: EngineState) -> int:
        if self.fail_pause:
            raise self.fail_pause
        return len(self.paused.pop(self._hash(state), ()))

    async def snapshot_refs(self, repository: str) -> list[str]:
        return sorted(r for r in self.snapshots if r.startswith(f"{repository}:"))

    async def tag_images(self, tags: dict[str, str]) -> None:
        for ref, new in tags.items():
            if ref not in self.snapshots:
                raise LookupError(f"No such image: {ref}")
            self.snapshots[new] = self.snapshots[ref]
            self.built[normalize_ref(new)] = ImageInfo(
                ref=new, id=self.built[normalize_ref(ref)].id
            )

    async def remove_images(self, refs: list[str]) -> None:
        in_use = {n.image for lab in self.labs.values() if lab.plan for n in lab.plan.nodes}
        for ref in refs:
            if ref in in_use:
                continue
            self.removed_images.append(ref)
            self.snapshots.pop(ref, None)
            self.built.pop(normalize_ref(ref), None)

    # ── sidecars ──
    def _lab_for(self, state: EngineState) -> _Lab:
        lab = self.labs.get(self._hash(state))
        if lab is None:
            raise LookupError("Lab is not deployed")
        return lab

    def _ping_pair(self, lab: _Lab, node_id: str, iface: str) -> tuple[str, str]:
        """Addresses for synthetic pings on a node interface: its IP and its peer's."""
        mine, peer = "10.0.0.1", "10.0.0.2"
        if lab.plan is None:
            return mine, peer
        cd = next(
            (
                i.collision_domain
                for n in lab.plan.nodes
                if n.id == node_id
                for i in n.interfaces
                if i.name == iface
            ),
            None,
        )
        for n in lab.plan.nodes:
            for i in n.interfaces:
                if i.collision_domain == cd and i.ip:
                    if n.id == node_id:
                        mine = i.ip
                    else:
                        peer = i.ip
        return mine, peer

    async def node_interfaces(self, state: EngineState, node_id: str) -> list[NodeInterface]:
        lab = self._lab_for(state)
        if node_id not in lab.running:
            raise LookupError(f"Device '{node_id}' is not running")
        node = next((n for n in (lab.plan.nodes if lab.plan else []) if n.id == node_id), None)
        return [
            NodeInterface(i.name, i.collision_domain) for i in (node.interfaces if node else [])
        ]

    async def start_sidecar(self, state: EngineState, spec: SidecarSpec) -> FakeSidecar:
        lab = self._lab_for(state)
        if spec.node_id not in lab.running:
            raise LookupError(f"Device '{spec.node_id}' is not running")
        sidecar = FakeSidecar(self, spec, lab)
        self.sidecars[sidecar.name] = sidecar
        self.started_sidecars.append(spec)
        sidecar.start()
        return sidecar

    async def open_terminal(
        self, websocket: WebSocket, state: EngineState, node_id: str, container: str
    ) -> None:
        await websocket.send_text("Terminals need a real lab.\r\n")

    async def exec_stream(self, state: EngineState, node_id: str, argv: list[str]) -> FakeExec:
        lab = self._lab_for(state)
        if node_id not in lab.running:
            raise LookupError(f"Device '{node_id}' is not running")
        ex = FakeExec(self, node_id, argv, lab)
        ex.start()
        return ex

    async def exec_output(
        self, state: EngineState, node_id: str, argv: list[str], *, timeout: float = 10.0
    ) -> tuple[int, bytes, bytes]:
        lab = self._lab_for(state)
        if node_id not in lab.running:
            raise LookupError(f"Device '{node_id}' is not running")
        self.calls.append(("exec_output", " ".join(argv)))
        # A canned HTTP response so the web-UI relay is exercisable without Docker:
        # any argv that looks like a curl to the node answers with a tiny page.
        if any("curl" in a for a in argv) or any("http" in a for a in argv):
            body = self.web_ui_pages.get(
                node_id, f"<html><body>fake web ui: {node_id}</body></html>"
            )
            raw = (
                "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                f"Content-Length: {len(body.encode())}\r\n\r\n{body}"
            )
            return 0, raw.encode(), b""
        if argv[:2] == ["sh", "-c"] and (played := self._marked_script(node_id, argv[-1])):
            return played
        result = self.exec_results.get(" ".join(argv), (0, ""))
        code, out = result[0] or 0, result[1]
        return code, out if isinstance(out, bytes) else str(out).encode(), b""

    async def exec_detached(
        self, state: EngineState, commands: list[tuple[str, list[str]]], *, parallel: int = 16
    ) -> list[str | None]:
        lab = self._lab_for(state)
        out: list[str | None] = []
        for node_id, argv in commands:
            if node_id not in lab.running or node_id in self.fail_detached:
                out.append(f"Device '{node_id}' is not running")
                continue
            self.detached.append((node_id, list(argv)))
            self.calls.append(("exec_detached", f"{node_id} {' '.join(argv)}"))
            marks = ("AE3GIS_BG=", "AE3GIS_EX=")
            marker = next((a.split("=", 1)[1] for a in argv if a.startswith(marks)), None)
            command = argv[-1] if argv else ""
            if marker and ("while :" in command or command in self.detached_running):
                self.marked_alive.setdefault(node_id, set()).add(marker)
            out.append(None)
        return out

    def _marked_script(self, node_id: str, script: str) -> tuple[int, bytes, bytes] | None:
        """Play ``services.marked``'s kill and count scripts against
        ``marked_alive`` (None: not one of them)."""
        alive = self.marked_alive.get(node_id, set())
        if "'^AE3GIS_EX='" in script and "kill " in script:  # an exercise's lab setup
            alive -= {v for v in alive if v.startswith("ex-")}
            return 0, b"", b""
        if "AE3GIS_BG=" not in script or "/proc/" not in script:
            return None
        if m := re.search(r"grep -qxF 'AE3GIS_BG=([^']*)'", script):
            hits = {v for v in alive if v == m.group(1)}
        elif m := re.search(r"grep -q '\^AE3GIS_BG=([^']*)'", script):
            start = m.group(1).replace("\\.", ".")
            hits = {v for v in alive if v.startswith(start)}
        else:
            hits = {v for v in alive if not v.startswith("ex-")}
        if "kill " in script:
            alive -= hits
            return 0, b"", b""
        return 0, f"{len(hits)}\n".encode(), b""

    async def data_mount(self, path: str) -> tuple[str, str]:
        return path, path

    async def list_sidecars(
        self, *, lab_hash: str | None = None, owner: str | None = None
    ) -> list[SidecarInfo]:
        return [
            SidecarInfo(
                name=sc.name,
                node_id=sc.node_id,
                job_id=sc.spec.job_id,
                purpose=sc.spec.purpose,
                lab_hash=sc.lab.state.lab_hash,
                owner=sc.spec.owner,
                status=sc.status,
            )
            for sc in list(self.sidecars.values())
            if (lab_hash is None or sc.lab.state.lab_hash == lab_hash)
            and (owner is None or sc.spec.owner == owner)
        ] + [
            SidecarInfo(
                name=h.name,
                node_id="",
                job_id=h.spec.job_id,
                purpose=h.spec.purpose,
                lab_hash=h.spec.lab_hash,
                owner=h.spec.owner,
                status=h.status,
            )
            for h in list(self.helpers.values())
            if (lab_hash is None or h.spec.lab_hash == lab_hash)
            and (owner is None or h.spec.owner == owner)
        ]

    async def remove_sidecars(
        self, *, lab_hash: str | None = None, job_id: str | None = None, owner: str | None = None
    ) -> int:
        if not (lab_hash or job_id or owner):
            raise ValueError("remove_sidecars needs a filter")
        doomed: list[FakeSidecar | FakeHelper] = [
            sc
            for sc in list(self.sidecars.values())
            if (lab_hash is None or sc.lab.state.lab_hash == lab_hash)
            and (job_id is None or sc.spec.job_id == job_id)
            and (owner is None or sc.spec.owner == owner)
        ]
        doomed += [
            h
            for h in list(self.helpers.values())
            if (lab_hash is None or h.spec.lab_hash == lab_hash)
            and (job_id is None or h.spec.job_id == job_id)
            and (owner is None or h.spec.owner == owner)
        ]
        for sc in doomed:
            await sc.remove()
        return len(doomed)

    # ── helpers ──
    def node_container_id(self, lab_hash: str, node_id: str) -> str:
        return fake_container_id(f"{lab_hash}/{node_id}")

    async def start_helper(self, spec: HelperSpec) -> FakeHelper:
        kinds: dict[str, type[FakeHelper]] = {
            "collector": FakeCollector,
            "driver": FakeDriver,
            "probe": FakeDriver,
            "check": FakeDriver,
            "capture": FakeCapture,
            "links": FakeDriver,
        }
        helper = kinds.get(spec.purpose, FakeHelper)(self, spec)
        self.helpers[helper.name] = helper
        self.started_helpers.append(spec)
        helper.start()
        return helper

    async def node_pids(self, state: EngineState) -> dict[str, int]:
        lab = self._lab_for(state)
        h = lab.state.lab_hash
        for nid in sorted(lab.running):
            self._pids.setdefault((h, nid), 10_000 + len(self._pids))
        return {
            nid: self._pids[(h, nid)] for nid in sorted(lab.running - self.paused.get(h, set()))
        }

    def node_address(self, pid: int) -> str | None:
        """The first planned IP of the node a fake pid belongs to."""
        node = self.node_for_pid(pid)
        for lab in self.labs.values():
            for n in lab.plan.nodes if lab.plan else []:
                if n.id == node:
                    return next((i.ip for i in n.interfaces if i.ip), None)
        return None

    def lab_for_pid(self, pid: int) -> _Lab | None:
        for (h, nid), p in self._pids.items():
            lab = self.labs.get(h)
            if p == pid and lab is not None and nid in lab.running:
                return lab
        return None

    def node_for_pid(self, pid: int) -> str | None:
        """The running node a fake pid belongs to (helpers resolve their spec)."""
        for (h, nid), p in self._pids.items():
            lab = self.labs.get(h)
            if p == pid and lab is not None and nid in lab.running:
                return nid
        return None

    # ── what the helpers ask: how the network behaves ──
    # (``engine.demo`` works it out from the lab; here the test hooks decide)
    def reaches(self, pid: int, address: str, port: int) -> bool:
        """An exercise's reach check."""
        return (address, port) not in self.no_answer and self.node_for_pid(
            pid
        ) not in self.unreachable

    def carry(self, pid: int, address: str, port: int = 0, protocol: str = "tcp") -> bool:
        """Some traffic from a node to an address: does it get there?"""
        return True

    def tc(self, pid: int, argv: list[str]) -> tuple[int, str]:
        """A ``tc`` line in a node: exit code and output."""
        key = (self.node_for_pid(pid) or "", argv[argv.index("dev") + 1] if "dev" in argv else "")
        if "netem" in argv:
            if self.no_netem:
                return 2, "Error: Specified qdisc kind is unknown."
            self.qdiscs[key] = " ".join(argv)
        elif self.qdiscs.pop(key, None) is None:
            return 2, "Error: Cannot delete qdisc with handle of zero."
        return 0, ""

    def moving(self, lab: _Lab, link: dict[str, Any], busy: set[str]) -> bool:
        """Whether a link carries traffic now; ``busy``: nodes that send some."""
        return any(ep["node"] in busy for ep in link["endpoints"])

    def node_processes(self, lab: _Lab, node_id: str) -> list[tuple[str, str]]:
        """(name, command line) of what was started in a node."""
        return list(self.fake_procs.get(node_id, [])) + [
            ("sh", f"sh -lc {e.command}") for e in self.running_execs if e.node_id == node_id
        ]

    def tap(
        self, lab: _Lab | None, node_id: str, iface: str, on_frame: Callable[[bytes], None]
    ) -> Callable[[], None] | None:
        """Hear the frames on an interface's link; returns how to stop. None: this
        engine has no frames, so a capture makes up pings."""
        return None

    def captures(self, argv: list[str], frame: bytes) -> bool:
        """Whether a tcpdump command line's filter keeps a frame."""
        return True

    async def list_containers(self) -> list[ContainerRef]:
        out = [
            ContainerRef(
                id=self.node_container_id(h, nid),
                name=f"fake_{lab.state.nodes.get(nid, nid)}",
                status="running",
                labels={
                    "app": "kathara",
                    "lab_hash": h,
                    "name": lab.state.nodes.get(nid, nid),
                    "user": lab.state.user_prefix,
                },
            )
            for h, lab in self.labs.items()
            for nid in sorted(lab.running)
        ]
        out += [
            ContainerRef(
                id=sc.id,
                name=sc.name,
                status=sc.status,
                labels=sidecar_labels(sc.spec, sc.lab.state.lab_hash),
            )
            for sc in self.sidecars.values()
        ]
        out += [
            ContainerRef(id=h.id, name=h.name, status=h.status, labels=helper_labels(h.spec))
            for h in self.helpers.values()
        ]
        return out

    async def node_runtime_info(self, state: EngineState) -> list[NodeRuntimeInfo]:
        lab = self._lab_for(state)
        nodes = lab.plan.nodes if lab.plan else []
        return [
            NodeRuntimeInfo(
                node_id=n.id,
                machine=n.machine_name,
                container=f"fake_{n.machine_name}",
                image_ref=n.image,
                image_id=(self._local(n.image) or ImageInfo(ref=n.image, id="")).id,
                arch=self.platform.split("/")[-1],
            )
            for n in nodes
        ]

    async def environment(self) -> dict[str, Any]:
        return {
            "engine": self.name,
            "kathara": {"version": None, "network_plugin": {"name": "fake"}},
            "docker": {
                "server_version": "fake",
                "api_version": None,
                "os": "Fake OS",
                "os_type": "linux",
                "kernel": "0.0-fake",
                "arch": self.platform.split("/")[-1],
                "ncpu": 8,
                "mem_total": 8_000_000_000,
                "cgroup_version": "2",
                "cgroup_driver": "fake",
                "storage_driver": "fake",
                "default_runtime": "fake",
                "name": "fake",
            },
        }


def make_engine(name: str, *, docker_timeout_s: float = 300):
    """Engine factory used by the app (``Settings.engine``)."""
    if name == "fake":
        from engine.demo.engine import DemoEngine

        return DemoEngine()
    from engine.kathara.engine import KatharaEngine

    return KatharaEngine(docker_timeout_s=docker_timeout_s)
