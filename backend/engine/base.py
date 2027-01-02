"""The deployment-engine seam.

Services speak ``LabPlan`` in and ``EngineState`` out. Concrete engines
(Kathara today, a fake for tests/dev) implement this protocol and are injected
into the app, never imported by routers.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from domain.plan import LabPlan

Progress = Callable[[str], None]


@dataclass
class EngineState:
    """What an engine needs to find a deployed lab again, persisted as JSON."""

    engine: str
    lab_name: str
    lab_hash: str = ""
    user_prefix: str = ""
    nodes: dict[str, str] = field(default_factory=dict)  # node id -> machine name
    # The plan's links as deployed (``LabPlan.links()``: collision domain,
    # connection id, endpoints with interface names). Captures resolve targets
    # against this, not a plan recomputed from data edited since the deploy.
    links: list[dict[str, Any]] = field(default_factory=list)
    deployed_version: int | None = None
    # node id -> the catalog image it was planned with (before a saved state
    # swapped in its snapshot): what "save & destroy" records as the base.
    base_images: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> EngineState | None:
        if not raw or not isinstance(raw, dict):
            return None
        return cls(
            engine=str(raw.get("engine", "")),
            lab_name=str(raw.get("lab_name", "")),
            lab_hash=str(raw.get("lab_hash", "") or ""),
            user_prefix=str(raw.get("user_prefix", "") or ""),
            nodes=dict(raw.get("nodes") or {}),
            links=list(raw.get("links") or []),
            deployed_version=raw.get("deployed_version"),
            base_images=dict(raw.get("base_images") or {}),
        )


@dataclass
class NodeStatus:
    node_id: str
    name: str
    state: str  # "running" | "stopped" | "paused"


@dataclass
class NodeLog:
    """The tail of a node's container output after it stopped unexpectedly."""

    node_id: str
    name: str
    exit_code: int | None
    log: str

    def summary(self) -> str:
        lines = [ln.strip() for ln in self.log.splitlines() if ln.strip()]
        code = "?" if self.exit_code is None else self.exit_code
        return f"{self.name} exited ({code})" + (f": {lines[-1]}" if lines else "")


@dataclass
class ImageInfo:
    """A local image as the Docker daemon reports it."""

    ref: str
    id: str
    labels: dict[str, str] = field(default_factory=dict)
    created: str | None = None
    size: int | None = None
    arch: str | None = None


@dataclass
class BuildSpec:
    """Build ``context/dockerfile`` and tag it ``ref`` with ``labels``."""

    ref: str
    context: Path
    dockerfile: str = "Dockerfile"
    args: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    pull: bool = False  # refresh the base image
    no_cache: bool = False


@dataclass
class BuildSupport:
    ok: bool
    detail: str
    platform: str  # e.g. "linux/arm64"


class BuildError(RuntimeError):
    """An image build failed; the message is the most useful error line."""


def normalize_ref(ref: str) -> str:
    """``name`` → ``name:latest`` (registry ports and digests left alone)."""
    ref = ref.strip()
    if "@" in ref or ":" in ref.rsplit("/", 1)[-1]:
        return ref
    return f"{ref}:latest"


@dataclass
class LabRef:
    """A lab that exists on the engine's backend right now (for reconcile)."""

    lab_hash: str
    user_prefix: str
    machines: list[str]
    running: int
    total: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── sidecars: helper containers inside a node's network namespace ──────


@dataclass
class NodeInterface:
    """An interface of a running node, as the engine attached it."""

    name: str  # e.g. "eth0"
    collision_domain: str


@dataclass
class SidecarSpec:
    """Run ``command`` in ``image`` inside ``node_id``'s network namespace.

    The sidecar sees the node's interfaces and sends from its addresses and
    routes, whatever image the node runs. ``purpose`` (capture), ``job_id``
    and ``owner`` (the backend instance) are
    stamped as labels so sidecars can be found and removed later.
    """

    node_id: str
    image: str
    command: list[str]
    purpose: str
    job_id: str
    owner: str
    cap_add: tuple[str, ...] = ("NET_RAW", "NET_ADMIN")


@runtime_checkable
class Sidecar(Protocol):
    name: str
    node_id: str

    async def pump(
        self, on_stdout: Callable[[bytes], None], on_stderr: Callable[[bytes], None]
    ) -> int:
        """Feed the sidecar's output to the callbacks until it exits; return its
        exit code. Callbacks may run on a worker thread. Cancelling removes it."""
        ...

    async def signal(self, sig: str = "SIGINT") -> None: ...

    async def exec(self, cmd: list[str], timeout: float = 5.0) -> tuple[int, str]:
        """Run a command in the sidecar; (exit code, combined output)."""
        ...

    async def remove(self) -> None:
        """Force-remove the sidecar (idempotent)."""
        ...


@runtime_checkable
class ExecStream(Protocol):
    """A command running in a lab node via ``docker exec``, its output streamed.

    Same control surface as a ``Sidecar`` (``pump``/``signal``/``remove``) so the
    scenario job loop can drive either. Unlike a sidecar it has no container of
    its own and adds no mounts or extra namespaces: it runs in the node's own
    filesystem and process space, so ``remove`` just releases the stream.
    """

    name: str
    node_id: str

    async def pump(
        self, on_stdout: Callable[[bytes], None], on_stderr: Callable[[bytes], None]
    ) -> int:
        """Feed the command's output to the callbacks until it exits; return its
        exit code. Callbacks may run on a worker thread."""
        ...

    async def signal(self, sig: str = "SIGINT") -> None: ...

    async def remove(self) -> None:
        """Stop reading and release the stream (idempotent)."""
        ...


class Shell(Protocol):
    """An interactive shell in a node and its terminal, whoever looks at it
    (``services/terminals.py``). It prints prompt markers (``engine/terminal.py``),
    ``SHELL_OVER`` once it has ended. Its terminal stays open after that for as long as
    programs it left in the background use it: closed, every line they print fails."""

    async def read(self) -> bytes:
        """What was printed next, or nothing once the terminal is closed. What isn't
        read makes the programs wait."""
        ...

    def write(self, data: bytes) -> None: ...

    def resize(self, cols: int, rows: int) -> None: ...

    async def hang_up(self, *, if_idle: bool = False) -> bool:
        """End the shell and what runs in the foreground; the background goes on.
        ``if_idle``: not while there is anything in the background. False when it wasn't
        done (that, or the node can't be reached now)."""
        ...

    async def close(self) -> None:
        """Free what this process holds for it. The last call."""
        ...


@dataclass
class HelperSpec:
    """Run ``command`` in ``image`` as a helper container outside every node.

    Helpers watch or drive a whole lab from one container: the monitor's
    collector (``pid_host`` + ``cgroupns_host`` + the host cgroup tree bound
    read-only) and the traffic driver (``pid_host`` + ``CAP_SYS_ADMIN`` +
    ``CAP_SYS_PTRACE``, it enters node network namespaces with ``setns``). ``files`` (path -> bytes)
    are written into the container before it starts (specs too large for
    argv). Labelled like sidecars, so the same sweeps remove them.
    """

    image: str
    command: list[str]
    purpose: str  # collector | driver | probe | capture | links
    job_id: str
    owner: str
    lab_hash: str = ""
    pid_host: bool = False
    cgroupns_host: bool = False
    cap_add: tuple[str, ...] = ()
    security_opt: tuple[str, ...] = ()
    binds: dict[str, str] = field(default_factory=dict)  # host path -> container path (ro)
    # Writable mounts: a named volume or host path -> container path (the
    # capture helper writes pcaps into the backend's data volume).
    volumes: dict[str, str] = field(default_factory=dict)
    files: dict[str, bytes] = field(default_factory=dict)
    nofile: int | None = None


@dataclass
class ContainerRef:
    """A container on the engine's host, as the monitor classifies it."""

    id: str  # full id
    name: str
    status: str
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class SidecarInfo:
    name: str
    node_id: str
    job_id: str
    purpose: str
    lab_hash: str
    owner: str
    status: str


# ── telemetry ─────────────────────────────────────────────────────────


@dataclass
class IfaceCounters:
    rx_bytes: int = 0
    tx_bytes: int = 0
    rx_packets: int = 0
    tx_packets: int = 0
    rx_dropped: int = 0
    tx_dropped: int = 0
    rx_errors: int = 0
    tx_errors: int = 0


@dataclass
class RawStats:
    """One cgroup sample of a node or sidecar (cumulative counters)."""

    target: str  # node id, sidecar name, or container id
    kind: Literal["node", "sidecar", "tool", "other_lab", "other"]
    ts: float  # unix seconds
    cpu_total_ns: int
    system_cpu_ns: int | None
    online_cpus: int | None
    mem_usage: int
    mem_inactive_file: int | None
    mem_limit: int | None
    pids: int | None
    ifaces: dict[str, IfaceCounters] = field(default_factory=dict)
    oom_kills: int | None = None


@dataclass
class NodeRuntimeInfo:
    """What a node actually runs: image, architecture and resource limits."""

    node_id: str
    machine: str
    container: str
    image_ref: str
    image_id: str
    fingerprint: str | None = None
    arch: str | None = None
    nano_cpus: int | None = None
    mem_limit: int | None = None
    cpuset: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@runtime_checkable
class DeploymentEngine(Protocol):
    name: str

    async def is_available(self) -> tuple[bool, str]: ...

    async def deploy(self, plan: LabPlan, on_progress: Progress) -> EngineState: ...

    async def destroy(self, state: EngineState) -> None: ...

    async def status(self, state: EngineState) -> list[NodeStatus]: ...

    async def resolve_container(self, state: EngineState, node_id: str) -> str: ...

    async def node_logs(self, state: EngineState, tail: int = 30) -> list[NodeLog]:
        """Output of the lab's nodes whose container has exited (crashed CMD etc.)."""
        ...

    async def list_labs(self) -> list[LabRef]: ...

    async def purge(self, lab_hash: str) -> None: ...

    async def images_present(self, images: list[str]) -> dict[str, bool]: ...

    async def pull_image(
        self, image: str, on_progress: Progress, platform: str | None = None
    ) -> None:
        """Pull ``image``; ``platform`` (e.g. "linux/amd64") picks one other than
        the host's, for images published only for it (run emulated)."""
        ...

    async def inspect_images(self, refs: list[str]) -> dict[str, ImageInfo | None]:
        """Local image details per ref (None when absent)."""
        ...

    async def build_support(self) -> BuildSupport:
        """Whether this host can build images, and for which platform."""
        ...

    async def build_image(self, spec: BuildSpec, on_line: Progress) -> None:
        """Build an image, streaming output lines; raise ``BuildError`` on failure.

        Cancelling the awaiting task must stop the build.
        """
        ...

    # ── saved state ──

    async def snapshot_nodes(
        self, state: EngineState, repository: str, tag_suffix: str, on_progress: Progress
    ) -> dict[str, str]:
        """Commit each of the lab's node containers to ``repository:<machine>-<suffix>``.

        Each node is paused only while its own commit runs, and carries on as
        before (``domain.saved_state``'s PREPARE_SCRIPT and FINISH_SCRIPT run around it).
        The image keeps its base image's config (CMD, entrypoint, labels). Returns
        node id -> image ref; nodes without a container are left out. On failure
        removes what it committed and raises.
        """
        ...

    async def end_interrupted_save(self, state: EngineState) -> int:
        """Let a lab go on whose save died with the backend: nodes left paused carry
        on, and what the save had put aside or created is tidied up. Returns how
        many were paused."""
        ...

    async def pause_nodes(self, state: EngineState) -> int:
        """Freeze every running node: its processes stand still, and nothing of it is
        lost. Returns how many were frozen; one already frozen is left as it is."""
        ...

    async def unpause_nodes(self, state: EngineState) -> int:
        """Let frozen nodes go on where they were. Returns how many did."""
        ...

    async def snapshot_refs(self, repository: str) -> list[str]:
        """Every local image ref in a snapshot repository."""
        ...

    async def tag_images(self, tags: dict[str, str]) -> None:
        """Give local images another name each (``{image there is: new name}``);
        removing one name leaves the image to the others."""
        ...

    async def remove_images(self, refs: list[str]) -> None:
        """Remove local images, best effort (one in use or already gone is skipped)."""
        ...

    # ── sidecars (captures) ──

    async def node_interfaces(self, state: EngineState, node_id: str) -> list[NodeInterface]:
        """The node's interfaces as attached right now (checks the saved link map)."""
        ...

    async def start_sidecar(self, state: EngineState, spec: SidecarSpec) -> Sidecar:
        """Start a sidecar in the node's network namespace, output already attached."""
        ...

    async def exec_stream(self, state: EngineState, node_id: str, argv: list[str]) -> ExecStream:
        """Run ``argv`` in the node (``docker exec``) and stream its output.

        For the scenario runner: an ordinary command in the node's own filesystem
        and process space — no sidecar, no extra namespaces or mounts, so any
        writes stay in the container. The node is resolved by label, like
        ``resolve_container``.
        """
        ...

    async def open_shell(
        self, state: EngineState, node_id: str, container: str, name: str = ""
    ) -> Shell:
        """Start an interactive shell in a node. ``container`` is what
        ``resolve_container`` gave, ``name`` what the design calls the device (its
        prompt says it)."""
        ...

    async def exec_output(
        self, state: EngineState, node_id: str, argv: list[str], *, timeout: float = 10.0
    ) -> tuple[int, bytes, bytes]:
        """Run ``argv`` in the node and return ``(exit_code, stdout, stderr)`` once
        it finishes. The buffered sibling of ``exec_stream``; used by the web-UI
        relay to ``curl`` a node's own HTTP view and hand the bytes back."""
        ...

    async def exec_detached(
        self, state: EngineState, commands: list[tuple[str, list[str]]], *, parallel: int = 16
    ) -> list[str | None]:
        """Start each ``(node_id, argv)`` in its node and return at once, nothing
        attached (no stream, no thread held per command): for commands that run
        until something kills them, many nodes at a time. Per command, ``None``
        once started, else why not. At most ``parallel`` start at once."""
        ...

    async def data_mount(self, path: str) -> tuple[str, str]:
        """How a helper container mounts the backend's ``path`` (a directory in
        its data dir) so both see the same files: ``(source, target)``, a named
        volume or host path and where it appears, ``path`` being the same
        inside the helper. Raises ``LookupError`` if no mount can share it."""
        ...

    async def list_sidecars(
        self, *, lab_hash: str | None = None, owner: str | None = None
    ) -> list[SidecarInfo]: ...

    async def remove_sidecars(
        self, *, lab_hash: str | None = None, job_id: str | None = None, owner: str | None = None
    ) -> int:
        """Force-remove matching sidecars (at least one filter); return how many."""
        ...

    # ── helpers (monitor collector, traffic driver) ──

    async def start_helper(self, spec: HelperSpec) -> Sidecar:
        """Start a helper container, output already attached."""
        ...

    async def node_pids(self, state: EngineState) -> dict[str, int]:
        """Host PID of each running node's container (for ``setns``), by node id."""
        ...

    async def list_containers(self) -> list[ContainerRef]:
        """Every container on the host, running or not (one cheap listing)."""
        ...

    async def node_runtime_info(self, state: EngineState) -> list[NodeRuntimeInfo]: ...

    async def environment(self) -> dict[str, Any]:
        """Facts about the host and the engine, recorded with every run."""
        ...
