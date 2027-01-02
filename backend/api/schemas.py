"""Request/response envelopes for /api/v1.

Topology ``data`` stays an opaque dict: the backend persists what the frontend
sends and reports diagnostics about it, but does not model its shape.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from domain.exercise_values import NAME as VALUE_NAME
from domain.exercise_values import problem as value_problem
from domain.exercises import COMPARED, normalize


class Diagnostic(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str
    path: str = ""
    node_id: str | None = None


class DiagnosticsSummary(BaseModel):
    errors: int
    warnings: int


class ValidationResult(BaseModel):
    diagnostics: list[Diagnostic]
    summary: DiagnosticsSummary


TOPOLOGY_NAME_MAX = 200


class TopologyCreate(BaseModel):
    name: str = Field(max_length=TOPOLOGY_NAME_MAX)
    data: dict[str, Any]


class TopologyUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=TOPOLOGY_NAME_MAX)
    data: dict[str, Any] | None = None
    # Optimistic concurrency: the version the client last saw. 409 if it moved.
    version: int | None = None


class ValidateBody(BaseModel):
    data: dict[str, Any]


Role = Literal["admin", "instructor", "student"]
StaffRole = Literal["admin", "instructor"]


class OwnerOut(BaseModel):
    """The user who owns a topology (None on a topology only with accounts off)."""

    id: str
    username: str
    role: Role = "student"


class PersonOut(BaseModel):
    id: str
    username: str


class SubmissionOf(BaseModel):
    """Whose submitted lab a topology is, opened by their instructor from the results
    of an exercise (``topology_id``: the lesson it is on)."""

    topology_id: str
    exercise_id: str
    title: str
    user_id: str
    username: str
    number: int


class ExerciseResults(BaseModel):
    """How many students handed an exercise in, and how many written answers their
    instructor hasn't read."""

    id: str
    title: str
    submitted: int
    to_read: int


class LessonResults(BaseModel):
    """The same over all exercises of a lesson (``submitted``: students, each once)."""

    submitted: int
    to_read: int
    exercises: list[ExerciseResults]


class LessonUpdate(BaseModel):
    """What a student's copy can take from its lesson, which changed since. ``text``: only
    words (``parts``: which, e.g. ``tutorials``), taken with ``PUT .../lesson-text`` while
    the lab runs. ``lab``: devices or links too, taken by starting again (``.../reset``)."""

    kind: Literal["text", "lab"]
    parts: list[str] = []
    # The same until the lesson changes again.
    id: str


class LessonWork(BaseModel):
    """A student's own, over the exercises of a lesson: how many they handed in and
    are at, the goals met in what they handed in last of each, and how many tries
    their instructor said something new about."""

    handed_in: int
    in_progress: int
    met: int
    total: int
    feedback: int


class TopologySummary(BaseModel):
    id: str
    name: str
    status: str
    version: int
    created_at: datetime
    updated_at: datetime
    # Accounts: the owner (None only with accounts off), whether the owner's
    # students can see it, and for a student's copy of a published topology
    # the source and what there is to take from it.
    owner: OwnerOut | None = None
    published: bool = False
    source_id: str | None = None
    update_available: bool = False
    update: LessonUpdate | None = None
    # Whether it holds (or may hold) containers on this host: deploying,
    # deployed, destroying, or a failed deploy that got as far as the engine.
    holds_lab: bool = False
    # What there is to do in it (a copy: its lesson's exercises).
    tutorials: int = 0
    exercises: int = 0
    # Staff, in the list only: how the class is doing on its exercises (None: nobody
    # has started one).
    results: LessonResults | None = None
    # Students, in the list only, on a lesson (None: they haven't started one).
    work: LessonWork | None = None
    # A submitted lab its instructor opened.
    submission: SubmissionOf | None = None

    model_config = {"from_attributes": True}


class SavedStateOut(BaseModel):
    """A topology's saved lab state ("save & destroy"); the next deploy resumes it."""

    created_at: str
    nodes: int


class CheckpointOut(BaseModel):
    """A named point of a lab to go back to: its devices and links, and each node's
    files and firewall rules (``nodes`` of them)."""

    id: str
    name: str
    created_at: datetime
    nodes: int
    # The topology's devices and links are the checkpoint's (wherever they are drawn).
    same_lab: bool = False


class CheckpointIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class TopologyRecord(TopologySummary):
    data: dict[str, Any]
    engine_state: dict[str, Any] | None = None
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    # Set when the next deploy resumes nodes from a saved state.
    saved: SavedStateOut | None = None
    # After saving a lesson: how many students have a copy of an older version, which
    # stays as it is until they take this one.
    copies_behind: int | None = None


class JobStep(BaseModel):
    name: str
    status: str
    message: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    # Other jobs this step waits on (a deploy's images step lists its builds).
    jobs: list[str] = Field(default_factory=list)


class JobOut(BaseModel):
    id: str
    # Set for topology jobs (deploy/destroy); None for image builds and syncs.
    topology_id: str | None = None
    # What the job serialises on: topology:<id> | image:<ref> | source:<name> |
    # registry:<id> | capture:<topology>:<node>:<interface> | traffic:<topology>.
    subject: str | None = None
    kind: str
    status: str
    steps: list[JobStep]
    error: str | None = None
    # The job's inputs (e.g. a capture's target and filter).
    params: dict[str, Any] | None = None
    # What it produced (e.g. a capture's packet counts, a traffic run's summary).
    result: dict[str, Any] | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobLogOut(BaseModel):
    """A line-aligned slice of a job's log. Poll again from ``next_offset``."""

    offset: int
    next_offset: int
    size: int
    text: str
    done: bool


ImageStatus = Literal["ready", "missing", "stale", "unmanaged", "unavailable", "building", "failed"]


class HostBuildOut(BaseModel):
    platform: str
    can_build: bool
    detail: str


class SourceOut(BaseModel):
    name: str
    kind: Literal["git", "path"]
    url: str | None = None
    ref: str | None = None
    path: str
    available: bool
    can_sync: bool
    revision: str | None = None
    detail: str
    active_job: JobOut | None = None
    last_job: JobOut | None = None


class ImageStatusOut(BaseModel):
    ref: str
    display_name: str
    description: str = ""
    stability: Literal["stable", "experimental", "hidden"]
    kind: Literal["build", "registry"]
    source: str | None = None
    status: ImageStatus
    reason: str
    expected_fingerprint: str | None = None
    built_fingerprint: str | None = None
    built_revision: str | None = None
    created: str | None = None
    size: int | None = None
    platforms: list[str] | None = None
    active_job: JobOut | None = None
    last_job: JobOut | None = None


class RegistryImageOut(BaseModel):
    """An image a registry contributes to the catalog."""

    ref: str
    repo: str
    tag: str
    # The node type it is a variant of.
    type: str
    name: str
    platforms: list[str] = Field(default_factory=list)
    # True if the registry defined the type (False: it joined an existing one).
    new_type: bool


class RegistryRejectedOut(BaseModel):
    """A repo marked for AE3GIS whose image does not follow the standard."""

    repo: str
    tag: str
    reasons: list[str]


class RegistryOut(BaseModel):
    id: str
    namespace: str
    url: str
    hub_url: str
    created_at: datetime
    synced_at: datetime | None = None
    # Repositories in the namespace at the last sync, and those without the
    # [ae3gis] marker (never inspected).
    repositories: int = 0
    skipped: int = 0
    # Repos whose labels were not read last time (Docker Hub's pull limit).
    pending: list[str] = Field(default_factory=list)
    pulls_remaining: int | None = None
    loaded: list[RegistryImageOut] = Field(default_factory=list)
    rejected: list[RegistryRejectedOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    active_job: JobOut | None = None
    last_job: JobOut | None = None


class RegistryCreate(BaseModel):
    # A Docker Hub URL (https://hub.docker.com/u/<namespace>) or a namespace.
    url: str = Field(min_length=1, max_length=512)


class ImagesReport(BaseModel):
    host: HostBuildOut
    sources: list[SourceOut]
    registries: list[RegistryOut] = Field(default_factory=list)
    images: list[ImageStatusOut]


class BuildRequest(BaseModel):
    refs: list[str] = Field(min_length=1)
    # Rebuild from scratch: refresh the base image and skip the build cache.
    fresh: bool = False


class NodeState(BaseModel):
    id: str
    name: str
    state: str


class ActivityOut(BaseModel):
    """An open-ended job in progress on the topology."""

    job_id: str
    kind: str  # capture | traffic | monitor | scenario | background
    status: str
    label: str = ""
    node_ids: list[str] = []
    connection_ids: list[str] = []
    started_at: datetime | None = None
    message: str | None = None


class RuntimeOut(BaseModel):
    topology_id: str
    status: str
    version: int
    # The deploy/destroy job, if one is running.
    active_job: JobOut | None = None
    # Captures and traffic runs (they never block deploy or destroy).
    activity: list[ActivityOut] = []
    nodes: list[NodeState]
    # Links running without the conditions the design gives them, and why, by
    # connection id.
    link_errors: dict[str, str] = {}
    # Set when the next deploy resumes nodes from a saved state.
    saved: SavedStateOut | None = None
    # A student's copy whose lesson changed since.
    update_available: bool = False
    update: LessonUpdate | None = None
    # While deployed: when the running lab's deploy finished. Anything run in
    # the lab before it (a tutorial's setup) was run in an earlier lab.
    deployed_at: datetime | None = None


class LinkConditionsIn(BaseModel):
    """A link's network conditions, each way. A field left out (or 0) is not
    limited; ``domain.link_conditions`` checks the values."""

    delayMs: float | None = Field(default=None, description="0 to 10000.")
    jitterMs: float | None = Field(default=None, description="At most the delay.")
    lossPct: float | None = Field(default=None, description="0 to 100.")
    rateMbit: float | None = Field(default=None, description="0.001 to 10000.")


class LinkConditionsUpdate(BaseModel):
    """Connection id -> its conditions, or null for none."""

    connections: dict[str, LinkConditionsIn | None] = Field(min_length=1)


class LinkConditionsOut(BaseModel):
    # The saved topology's version after the change.
    version: int
    # The job applying it to the running lab, if there is one.
    job: JobOut | None = None


class LinkEndpointOut(BaseModel):
    node: str
    machine_name: str
    interface: str
    ip: str | None = None
    prefix_len: str | None = None


class LinkOut(BaseModel):
    collision_domain: str
    # The topology connection it realises; None if the connection had no id.
    connection_id: str | None = None
    kind: str | None = None  # container | subnet | site
    # Resolved end nodes (a subnet/site end becomes its gateway router).
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    endpoints: list[LinkEndpointOut]

    model_config = {"populate_by_name": True, "serialize_by_alias": True}


class InterfaceOut(BaseModel):
    name: str
    collision_domain: str
    connection_id: str | None = None
    peer_node_id: str | None = None
    ip: str | None = None


class DeployedInterfacesOut(BaseModel):
    """The deployed lab's interfaces: what captures can target."""

    deployed: bool
    # deployed: saved at deploy time; recomputed: rebuilt from current data for
    # a lab deployed before links were saved; none: nothing is deployed.
    mapping: Literal["deployed", "recomputed", "none"]
    nodes: dict[str, list[InterfaceOut]]
    links: list[LinkOut]


class OpenTerminalOut(BaseModel):
    """A terminal the caller opened from this browser and can go back to."""

    node_id: str
    # A browser tab has it now; opening it elsewhere takes it over.
    shown: bool


class ArtifactOut(BaseModel):
    name: str
    size: int
    modified_at: datetime
    content_type: str


class EventOut(BaseModel):
    id: int
    topology_id: str | None
    job_id: str | None
    ts: datetime
    level: str
    type: str
    message: str
    data: dict[str, Any] | None = None

    model_config = {"from_attributes": True}


class PlanOut(BaseModel):
    plan: dict[str, Any]
    diagnostics: list[Diagnostic]


class LabOut(BaseModel):
    lab_hash: str
    user_prefix: str
    machines: list[str]
    running: int
    total: int
    classification: Literal["tracked", "orphan"]
    topology_id: str | None = None
    topology_name: str | None = None
    topology_status: str | None = None
    # Whose topology it is (None: an orphan, or accounts off).
    owner: OwnerOut | None = None
    deployed_at: datetime | None = None
    owner_seen_at: datetime | None = None
    # The exercise its student is in the middle of there.
    exercise: str | None = None


class StaleOut(BaseModel):
    topology_id: str
    topology_name: str
    lab_hash: str


class LabsReport(BaseModel):
    labs: list[LabOut]
    stale: list[StaleOut]


class ReconcileResult(BaseModel):
    reset: int
    orphans: int


class PurgeResult(BaseModel):
    lab_hash: str
    topology_id: str | None = None


class DemoSignIn(BaseModel):
    role: Role
    username: str
    password: str
    about: str


class HealthOut(BaseModel):
    status: str
    version: str
    engine: str
    engine_ok: bool
    engine_detail: str
    auth_required: bool
    # Whether students can sign up now (classroom mode, instructor opened it).
    signup_open: bool = False
    # The demo: labs are simulated, and who a visitor can sign in as. None: not a demo.
    demo: list[DemoSignIn] | None = None
    topologies: int


class ContextOut(BaseModel):
    topology: TopologyRecord
    plan: dict[str, Any]
    runtime: RuntimeOut
    events: list[EventOut]


class PresetSummary(BaseModel):
    id: str
    name: str
    description: str = ""
    scenario_count: int = 0
    site_count: int = 0
    tutorial_count: int = 0
    # Staff only: a student who starts from it gets none.
    exercise_count: int = 0
    # A guide for the instructor (staff only).
    guide_url: str | None = None


class PresetList(BaseModel):
    presets: list[PresetSummary]


# ── packet capture ────────────────────────────────────────────────────


class LinkTarget(BaseModel):
    """Capture a whole link (a topology connection) from one of its ends."""

    kind: Literal["link"]
    connection_id: str = Field(min_length=1, max_length=128)
    # Either end sees everything on the link; defaults to the "from" end.
    endpoint: Literal["from", "to"] | None = None


class InterfaceTarget(BaseModel):
    """Capture one interface of a node."""

    kind: Literal["interface"]
    node_id: str = Field(min_length=1, max_length=128)
    interface: str = Field(pattern=r"^eth\d{1,3}$")


CaptureTarget = Annotated[LinkTarget | InterfaceTarget, Field(discriminator="kind")]


def check_bpf(v: str) -> str:
    if any(not ch.isprintable() for ch in v):
        raise ValueError("the filter must be a single line of printable text")
    return v.strip()


def check_snaplen(v: int) -> int:
    if 0 < v < 64:
        raise ValueError("snaplen must be 0 (whole packets) or at least 64")
    return v


class CaptureRequest(BaseModel):
    target: CaptureTarget
    # A tcpdump/BPF filter, e.g. "icmp" or "tcp port 502". Passed as one
    # argument (never through a shell).
    filter: str = Field(default="", max_length=512)
    # Bytes kept per packet; 0 = whole packets. 96–128 keeps headers only.
    snaplen: int = Field(default=0, ge=0, le=262144)
    max_seconds: int | None = Field(default=None, ge=1)
    max_bytes: int | None = Field(default=None, ge=10_000)
    max_packets: int | None = Field(default=None, ge=1)
    label: str = Field(default="", max_length=80)

    @field_validator("filter")
    @classmethod
    def _printable(cls, v: str) -> str:
        return check_bpf(v)

    @field_validator("snaplen")
    @classmethod
    def _snaplen(cls, v: int) -> int:
        return check_snaplen(v)


class CaptureEndpointOut(BaseModel):
    node_id: str
    machine: str
    interface: str
    collision_domain: str
    connection_id: str | None = None
    peer_node_id: str | None = None
    ip: str | None = None


class CaptureStatsOut(BaseModel):
    packets: int = 0
    # Bytes on the wire (original packet lengths).
    bytes: int = 0
    # Size of the pcap file so far.
    file_bytes: int = 0
    # Packets not shown in the live view (rate limit); the pcap has them all.
    undecoded: int = 0
    dropped_by_kernel: int | None = None
    duration_s: float | None = None
    # user | destroy | shutdown | limit:size | limit:packets | limit:time | sidecar_exit
    stopped_by: str | None = None


class CaptureOut(BaseModel):
    id: str  # the capture's job id
    topology_id: str
    label: str
    status: str
    live: bool  # still capturing
    target: dict[str, Any]
    endpoint: CaptureEndpointOut
    filter: str
    snaplen: int
    limits: dict[str, Any]
    stats: CaptureStatsOut
    job: JobOut
    # GET: the pcap so far (add ?follow=true to stream it live).
    pcap_url: str
    # WebSocket for live packet summaries (append ?token= when auth is on).
    ws_path: str


class PacketSummaryOut(BaseModel):
    n: int
    ts: float
    len: int
    caplen: int
    src: str = ""
    dst: str = ""
    proto: str = ""
    sport: int | None = None
    dport: int | None = None
    info: str = ""
    # It tells an industrial device to do something (a Modbus write, an IEC-104 command).
    command: bool = False


class PacketPageOut(BaseModel):
    items: list[PacketSummaryOut]
    # Pass as ``after`` to get the next page.
    next_after: int
    # Packets in the file (so far).
    total: int


class NodeSelector(BaseModel):
    """Nodes by id and/or by type, subnet or role; ``exclude`` applies last."""

    ids: list[str] | None = None
    types: list[str] | None = None
    subnets: list[str] | None = None
    roles: list[Literal["router", "switch", "host"]] | None = None
    exclude: list[str] | None = None


# ── traffic ───────────────────────────────────────────────────────────


class Iperf3Flow(BaseModel):
    """One iperf3 flow: ``client`` sends to ``server`` (reverse: the other way)."""

    generator: Literal["iperf3"] = "iperf3"
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    client: str = Field(min_length=1, max_length=128)  # node id
    server: str = Field(min_length=1, max_length=128)  # node id
    # Where the client connects; defaults to the server node's IP.
    server_address: str | None = Field(default=None, max_length=64)
    protocol: Literal["tcp", "udp"] = "tcp"
    # Target rate, e.g. "50M" (UDP defaults to 1M; TCP to unlimited).
    bitrate: str | None = Field(default=None, pattern=r"^\d+(\.\d+)?[KMGkmg]?$")
    parallel: int = Field(default=1, ge=1, le=16)
    # Bytes per write (TCP) / datagram (UDP).
    length: int | None = Field(default=None, ge=16, le=65507)
    direction: Literal["forward", "reverse", "bidir"] = "forward"
    # Seconds of warm-up left out of the results.
    omit_s: int = Field(default=0, ge=0, le=60)
    # Paced bursts: send bitrate × interval at once, every this many ms.
    burst_interval_ms: int | None = Field(default=None, ge=10, le=60000)

    @model_validator(mode="after")
    def _burst_needs_a_rate(self):
        if self.burst_interval_ms and self.protocol == "tcp" and _unlimited(self.bitrate):
            raise ValueError("burst_interval_ms needs a bitrate")
        return self


def _unlimited(bitrate: str | None) -> bool:
    return not bitrate or float(bitrate.rstrip("KMGkmg") or 0) == 0


class TrafficPattern(BaseModel):
    """Many flows from one line (see domain/traffic/patterns): each client
    sends to a server (``clients_to_servers``), or each node to the next
    ``fanout`` nodes on a ring (``mesh``). Node sets are selectors like a
    monitor's: ``"all"``, a list of ids, or ``{types, subnets, roles…}``;
    clients and mesh nodes default to every host."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,16}$")
    kind: Literal["clients_to_servers", "mesh"]
    clients: Literal["all"] | list[str] | NodeSelector | None = None
    servers: Literal["all"] | list[str] | NodeSelector | None = None
    # clients_to_servers: to one server each (round-robin) or to every server.
    each: Literal["one", "all"] = "one"
    nodes: Literal["all"] | list[str] | NodeSelector | None = None
    fanout: int = Field(default=1, ge=1, le=1000)
    protocol: Literal["tcp", "udp"] = "tcp"
    # Target rate per flow and stream, e.g. "10M"; "0" = as fast as the path allows.
    bitrate: str = Field(pattern=r"^\d+(\.\d+)?[KMGkmg]?$")
    parallel: int = Field(default=1, ge=1, le=16)
    length: int | None = Field(default=None, ge=16, le=65507)
    direction: Literal["forward", "reverse", "bidir"] = "forward"
    omit_s: int = Field(default=0, ge=0, le=60)
    # Paced bursts: each flow sends bitrate × interval at once, every this many ms.
    burst_interval_ms: int | None = Field(default=None, ge=10, le=60000)

    @model_validator(mode="after")
    def _burst_needs_a_rate(self):
        if self.burst_interval_ms and _unlimited(self.bitrate):
            raise ValueError("burst_interval_ms needs a bitrate")
        return self


EverydayService = Literal["web", "dns", "modbus"]
EverydayPace = Literal["quiet", "normal", "busy"]


class EverydayTraffic(BaseModel):
    """Ordinary requests from ``senders`` to the services that really run on
    ``receivers`` (every sender to every receiver but itself): ``web`` pages,
    ``dns`` lookups or ``modbus`` reads (never writes), at random moments the
    way people and SCADA masters make them. Nothing is started on a receiver;
    one that does not answer is reported. Node sets are selectors, as in a
    ``TrafficPattern``."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,16}$")
    senders: Literal["all"] | list[str] | NodeSelector
    receivers: Literal["all"] | list[str] | NodeSelector
    service: EverydayService
    pace: EverydayPace = "normal"
    # The same seed repeats the same pattern; null: a new one every run (told
    # in the run's ``everyday``).
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)


class TrafficRunRequest(BaseModel):
    label: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=2000)
    flows: list[Iperf3Flow] = Field(default_factory=list, max_length=64)
    patterns: list[TrafficPattern] = Field(default_factory=list, max_length=16)
    everyday: list[EverydayTraffic] = Field(default_factory=list, max_length=64)
    # Seconds; null runs until stopped (capped by the server's limit).
    duration_s: int | None = Field(default=30, ge=1)
    # iperf3 report interval (the samples' resolution).
    interval_s: float = Field(default=1.0, ge=0.5, le=60)
    # Clients start spread over this many seconds (servers first, all at once).
    ramp_s: float = Field(default=0.0, ge=0, le=600)

    @model_validator(mode="after")
    def _unique_ids(self):
        ids = [p.id for p in [*self.patterns, *self.everyday]]
        if len(ids) != len(set(ids)):
            raise ValueError("pattern and everyday ids must be unique")
        return self


class FlowSampleOut(BaseModel):
    t: float
    flow_id: str
    direction: Literal["fwd", "rev"]
    side: Literal["sender", "receiver"]
    bps: float
    bytes: int
    seconds: float
    omitted: bool = False
    retransmits: int | None = None
    rtt_ms: float | None = None
    packets: int | None = None
    jitter_ms: float | None = None
    lost_packets: int | None = None
    lost_percent: float | None = None


class TrafficTotalsOut(BaseModel):
    """All flows at one moment: what arrived (receiver-measured) vs. what was asked."""

    t: float
    delivered_bps: float
    # Null when a running flow has no target rate (TCP as fast as it goes).
    offered_bps: float | None = None
    active: int  # clients running


class TrafficSamplesOut(BaseModel):
    flows: list[FlowSampleOut]
    totals: list[TrafficTotalsOut]


class EverydayPairOut(BaseModel):
    """One sender and receiver of everyday traffic, so far."""

    id: str
    client: str  # node id
    server: str  # node id
    service: EverydayService
    port: int
    requests: int
    answered: int
    bytes: int  # of the answers
    ms: float | None = None  # median time to an answer
    # Why the last request had no answer, in words; null when it had one.
    problem: str | None = None


class TrafficRunOut(BaseModel):
    id: str  # the run's job id
    topology_id: str
    label: str
    status: str
    live: bool
    # Every flow (explicit and expanded from patterns); empty in listings.
    flows: list[dict[str, Any]]
    flow_count: int
    patterns: list[dict[str, Any]] = []
    # The everyday traffic asked for ({id, service, pace, seed…}), and how each
    # pair is doing (live while running, at most 200; empty in listings).
    everyday: list[dict[str, Any]] = []
    everyday_pairs: list[EverydayPairOut] = []
    duration_s: int | None
    interval_s: float
    ramp_s: float = 0.0
    # The run's outcome (totals, per-flow summaries, stopped_by, environment fingerprint).
    result: dict[str, Any] | None = None
    job: JobOut
    ws_path: str


# ── scenario runner ─────────────────────────────────────────────────────


class ScenarioStepRequest(BaseModel):
    """One ad-hoc step: a command on a node (``script`` is a shell command line;
    ``args`` are appended, each shell-quoted)."""

    containerId: str = Field(min_length=1, max_length=200)
    script: str = Field(min_length=1, max_length=4000)
    args: list[str] = Field(default_factory=list, max_length=64)
    label: str = Field(default="", max_length=80)


class ScenarioRunRequest(BaseModel):
    """Several ad-hoc steps, run in order as one run (a tutorial's lab setup)."""

    steps: list[ScenarioStepRequest] = Field(min_length=1, max_length=200)
    label: str = Field(default="", max_length=80)
    # The caller's own marker (e.g. ``tutorial-setup:<id>``), returned on the run.
    tag: str = Field(default="", max_length=120)
    # End the run at the first step that does not exit 0 (``stopped_by: failed_step``).
    stop_on_failure: bool = False


class ScenarioPhaseRunRequest(BaseModel):
    label: str = Field(default="", max_length=80)


class ScenarioStepResult(BaseModel):
    index: int
    container_id: str
    command: str
    status: Literal["ok", "failed", "timeout", "error", "stopped", "running"]
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    truncated: bool = False
    started_at: str | None = None
    ended_at: str | None = None


class ScenarioRunOut(BaseModel):
    id: str  # the run's job id
    topology_id: str
    label: str
    tag: str = ""
    status: str
    live: bool
    step_count: int
    node_ids: list[str] = []
    # The planned steps ({index, container_id, command}); empty in listings.
    steps: list[dict[str, Any]] = []
    # The outcome: per-step results, counts, stopped_by.
    result: dict[str, Any] | None = None
    job: JobOut
    ws_path: str


class ScenarioSamplesOut(BaseModel):
    steps: list[ScenarioStepResult]


# ── background runs (a tutorial's background traffic) ─────────────────────


class BackgroundItemRequest(BaseModel):
    """One command kept running on a node until the run is stopped."""

    id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,80}$")
    containerId: str = Field(min_length=1, max_length=200)
    command: str = Field(min_length=1, max_length=4000)


class BackgroundRunRequest(BaseModel):
    items: list[BackgroundItemRequest] = Field(min_length=1, max_length=64)
    label: str = Field(default="", max_length=80)
    # The caller's own marker (e.g. ``tutorial-traffic:<id>``), returned on the run.
    tag: str = Field(default="", max_length=120)

    @field_validator("items")
    @classmethod
    def _unique_items(cls, v: list[BackgroundItemRequest]) -> list[BackgroundItemRequest]:
        ids = [i.id for i in v]
        if len(ids) != len(set(ids)):
            raise ValueError("item ids must be unique")
        return v


class BackgroundItemOut(BaseModel):
    id: str
    container_id: str
    command: str
    # starting: not launched yet; exited: it ended on its own (see exit_code).
    status: Literal["starting", "running", "exited", "error", "stopped"]
    exit_code: int | None = None
    # The last of what it printed (stdout and stderr together).
    output: str = ""
    started_at: str | None = None
    ended_at: str | None = None


class BackgroundRunOut(BaseModel):
    id: str  # the run's job id
    topology_id: str
    label: str
    tag: str = ""
    status: str
    live: bool
    node_ids: list[str] = []
    # Every item and how it is doing (live while running); empty in listings.
    items: list[BackgroundItemOut] = []
    stopped_by: str | None = None
    job: JobOut


# ── monitors ──────────────────────────────────────────────────────────


class MonitorRequest(BaseModel):
    label: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=2000)
    # Which nodes are recorded one by one: all, a list of ids, or a selector.
    # The host and group totals are always recorded.
    nodes: Literal["all"] | list[str] | NodeSelector = "all"
    interval_s: float = Field(default=1.0, ge=0.5, le=60)
    # Seconds; null runs until stopped (capped by the server's limit).
    duration_s: int | None = Field(default=None, ge=1)


class MonitorOut(BaseModel):
    id: str  # the monitor's job id
    topology_id: str
    label: str
    status: str
    live: bool
    interval_s: float
    duration_s: int | None
    selector: Any
    monitored: list[str]
    # The monitor's outcome (host summary, notable nodes, stopped_by…).
    result: dict[str, Any] | None = None
    job: JobOut
    ws_path: str


class MonitorSamplesOut(BaseModel):
    """Recorded rows (see the monitor's CSV files); numbers are per sweep."""

    host: list[dict[str, Any]]
    nodes: list[dict[str, Any]]
    ifaces: list[dict[str, Any]]
    markers: list[dict[str, Any]]


# ── generated topologies and benchmarks ──────────────────────────────


class MixEntry(BaseModel):
    """A share of the hosts (or switches): ``weight`` relative to the others."""

    type: str = Field(min_length=1)
    image: str | None = None  # None: the type's default image
    weight: float = Field(gt=0)


class ServerMixEntry(BaseModel):
    """Servers of one kind: a fixed ``count``, or one per ``per_hosts`` hosts."""

    type: str = Field(min_length=1)
    image: str | None = None
    count: int | None = Field(default=None, ge=0, le=230)
    per_hosts: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _one(self) -> ServerMixEntry:
        if (self.count is None) == (self.per_hosts is None):
            raise ValueError("give either count or per_hosts")
        return self


class PoolEntry(BaseModel):
    """A node type and the images it may run (each drawn with equal odds)."""

    type: str = Field(min_length=1)
    images: list[str] = Field(min_length=1)


class RandomPools(BaseModel):
    """Random topologies: each node draws a pool entry with equal odds, then
    one of its images (see domain/generator)."""

    hosts: list[PoolEntry] = Field(min_length=1)  # every client host
    switches: list[PoolEntry] | None = Field(default=None, min_length=1)  # every switch
    # The core and the client subnets' routers (they must forward traffic).
    routers: list[PoolEntry] | None = Field(default=None, min_length=1)


class GeneratorSpec(BaseModel):
    """The shape of a generated topology (see domain/generator)."""

    servers: int = Field(default=1, ge=0, le=230)
    # Clients per subnet (a /24 each, at most 64 of them) and per access switch.
    hosts_per_subnet: int = Field(default=200, ge=1, le=230)
    hosts_per_switch: int = Field(default=48, ge=1, le=230)
    host_type: str = "workstation"
    server_type: str = "workstation"
    router_type: str = "router"
    switch_type: str = "switch"
    # A mixed topology: hosts and switches split by weight, servers by count or
    # per hosts (replacing ``servers``), the core router's type and image, and
    # the seed that places them.
    host_mix: list[MixEntry] | None = Field(default=None, min_length=1)
    server_mix: list[ServerMixEntry] | None = Field(default=None, min_length=1)
    switch_mix: list[MixEntry] | None = Field(default=None, min_length=1)
    core_type: str | None = None
    core_image: str | None = None
    seed: int = 0
    # A random topology instead (replaces host_mix, switch_mix, core_* per pool).
    random: RandomPools | None = None


class GenerateRequest(GeneratorSpec):
    name: str = Field(default="", max_length=200)
    hosts: int = Field(ge=1, le=14720)


class BenchmarkTopology(BaseModel):
    """What each step deploys: a generated topology of ``scale`` hosts, or an
    existing (idle) topology repeated."""

    generate: GeneratorSpec | None = None
    topology_id: str | None = None

    @model_validator(mode="after")
    def _one(self) -> BenchmarkTopology:
        if (self.generate is None) == (self.topology_id is None):
            raise ValueError("give either generate or topology_id")
        return self


class BenchmarkMonitor(BaseModel):
    interval_s: float = Field(default=5.0, ge=1, le=60)


class BenchmarkTraffic(BaseModel):
    """Each step's load during its hold window (see TrafficPattern)."""

    patterns: list[TrafficPattern] = Field(min_length=1, max_length=16)
    interval_s: float = Field(default=5.0, ge=0.5, le=60)
    ramp_s: float = Field(default=10.0, ge=0, le=600)


class BenchmarkStop(BaseModel):
    """When a step fails and the sweep ends (see domain/benchmark)."""

    deploy_timeout_s: float = Field(default=1800, ge=10)
    ready_timeout_s: float = Field(default=300, ge=5)
    max_mem_pct: float | None = Field(default=90, gt=0, le=100)
    # Share of time every task stalled on memory (PSI "full"), per sweep.
    max_psi_mem_full: float | None = Field(default=10, ge=0, le=100)
    # Docker's disk (where every node's writable layer goes): a full disk fails
    # container starts, so a step over this stops (a climb then retries lower).
    max_disk_pct: float | None = Field(default=90, gt=0, le=100)
    min_delivered_ratio: float | None = Field(default=0.8, ge=0, le=1)
    max_loss_pct: float | None = Field(default=5, ge=0, le=100)
    # A step whose traffic falls short ends the sweep (else it is noted and the sweep goes on).
    stop_on_degraded: bool = True
    # Skip a step whose deploy would, by the last step's memory per node, cross
    # max_mem_pct (deploys cannot be interrupted once they start).
    project_memory: bool = True


class BenchmarkAdaptive(BaseModel):
    """Scales chosen step by step until the host's memory is nearly full
    (generated topologies; replaces ``scale``). Start at ``start`` hosts; after
    each step, project from its marginal memory per node the hosts at which
    memory would reach ``target_mem_pct`` and close ``approach`` of the gap (at
    least ``min_step`` hosts, but never past ×``max_factor``). The climb is
    over once a step's memory peaks at ``reach_mem_pct`` (or a step fails); the
    highest passing scale is then run ``confirm`` more times. A step that fails
    on a host limit is retried lower (``descend``)."""

    start: int = Field(ge=1)
    target_mem_pct: float = Field(default=93, gt=0, le=100)
    reach_mem_pct: float = Field(default=90, gt=0, le=100)
    approach: float = Field(default=0.6, gt=0, le=1)
    max_factor: float = Field(default=2.0, gt=1, le=10)
    min_step: int = Field(default=25, ge=1)
    max_steps: int = Field(default=20, ge=1, le=100)
    confirm: int = Field(default=2, ge=0, le=10)
    # A step that fails on a host limit (memory, a slow or failed deploy…) is
    # retried lower: this fraction of a first step that was too big, else
    # halfway down to the best passing scale. 0 ends the climb instead.
    descend: float = Field(default=0.7, ge=0, lt=1)

    @model_validator(mode="after")
    def _reach_below_target(self) -> BenchmarkAdaptive:
        if self.reach_mem_pct > self.target_mem_pct:
            raise ValueError("reach_mem_pct cannot be above target_mem_pct")
        return self


class MatrixPattern(TrafficPattern):
    """A traffic matrix's pattern: its axes may give the bitrate (and burst)."""

    bitrate: str | None = Field(default=None, pattern=r"^\d+(\.\d+)?[KMGkmg]?$")

    @model_validator(mode="after")
    def _burst_needs_a_rate(self):  # checked per cell, once the axes fill it in
        return self


# What a matrix axis may vary: the pattern (by id) or a pattern field.
MATRIX_AXES = (
    "pattern",
    "bitrate",
    "burst_interval_ms",
    "protocol",
    "length",
    "parallel",
    "direction",
)
MATRIX_MAX_CELLS = 500


class BenchmarkMatrix(BaseModel):
    """Traffic cells on one deployment: every combination of the ``axes``
    values (``pattern``: ids of ``patterns``, default all of them; the others
    override the pattern's field) runs in turn for ``hold_s``, in a seeded
    shuffled order unless ``shuffle`` is off, after a quiet ``gap_s``."""

    patterns: list[MatrixPattern] = Field(min_length=1, max_length=8)
    axes: dict[str, list[Any]] = Field(default_factory=dict)
    # The two axes the report draws as a grid (rows, columns); default: the
    # first two axes other than pattern and protocol.
    grid: list[str] | None = Field(default=None, min_length=2, max_length=2)
    # iperf3's report interval: a multiple of every burst interval keeps the
    # bursts per sample even.
    interval_s: float = Field(default=10, ge=0.5, le=60)
    ramp_s: float = Field(default=5, ge=0, le=600)
    gap_s: float = Field(default=10, ge=0, le=3600)
    shuffle: bool = True
    seed: int = 0
    # Run only these cells (their ids, e.g. "cs·tcp·250K·500ms"); default all.
    cells: list[str] | None = Field(default=None, min_length=1, max_length=MATRIX_MAX_CELLS)

    @model_validator(mode="after")
    def _cells(self) -> BenchmarkMatrix:
        ids = [p.id for p in self.patterns]
        if len(set(ids)) != len(ids):
            raise ValueError("matrix pattern ids must be unique")
        for name, values in self.axes.items():
            if name not in MATRIX_AXES:
                raise ValueError(f"unknown matrix axis {name!r} (one of {', '.join(MATRIX_AXES)})")
            if not values or len({str(v) for v in values}) != len(values):
                raise ValueError(f"matrix axis {name!r} needs distinct values")
        unknown = set(map(str, self.axes.get("pattern") or [])) - set(ids)
        if unknown:
            raise ValueError(f"matrix axis pattern names unknown pattern(s) {sorted(unknown)}")
        if self.grid and not set(self.grid) <= set(self.axes):
            raise ValueError("matrix grid must name two of its axes")
        n = len(self.axes.get("pattern") or ids)
        for name, values in self.axes.items():
            if name != "pattern":
                n *= len(values)
        if n > MATRIX_MAX_CELLS:
            raise ValueError(f"the matrix has {n} cells; at most {MATRIX_MAX_CELLS}")
        # Every cell must be a valid pattern (e.g. a burst needs a bitrate).
        base = {p.id: p.model_dump(exclude_none=True) for p in self.patterns}
        for pid in self.axes.get("pattern") or ids:
            others = [(k, v) for k, v in self.axes.items() if k != "pattern"]
            combos: list[dict[str, Any]] = [{}]
            for k, vs in others:
                combos = [{**c, k: v} for c in combos for v in vs]
            for c in combos:
                TrafficPattern.model_validate({**base[str(pid)], **c})
        return self


class CensusCase(BaseModel):
    type: str = Field(min_length=1)
    image: str = Field(min_length=1)


class BenchmarkCensus(BaseModel):
    """One step per node image: ``per_image`` nodes of a type · image as the
    client hosts of a small generated campus (base router, switches and one
    server around them), deployed, checked and measured alone. ``cases``
    defaults to every catalog type's non-hidden images; workstation ·
    kathara/base always runs first, as the reference. Failures don't stop it."""

    per_image: int = Field(default=5, ge=1, le=50)
    cases: list[CensusCase] | None = Field(default=None, min_length=1, max_length=200)


class BenchmarkRequest(BaseModel):
    label: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=2000)
    # What the benchmark does; inferred from the spec when omitted.
    kind: Literal["sweep", "adaptive", "census", "matrix"] | None = None
    topology: BenchmarkTopology = Field(
        default_factory=lambda: BenchmarkTopology(generate=GeneratorSpec())
    )
    # Hosts per step, increasing (generated topologies only).
    scale: list[int] = Field(default_factory=list, max_length=100)
    # Or let the sweep pick each step's scale until memory is nearly full.
    adaptive: BenchmarkAdaptive | None = None
    # Or survey node images, one step each (no scale, adaptive or traffic).
    census: BenchmarkCensus | None = None
    # Or run traffic cells on one deployment (one scale; no adaptive or traffic).
    matrix: BenchmarkMatrix | None = None
    repetitions: int = Field(default=1, ge=1, le=20)
    cooldown_s: float = Field(default=20, ge=0, le=3600)
    # Before each step's reference window, wait (up to quiet_timeout_s) until
    # host CPU stays under quiet_cpu_pct: Docker keeps tearing the previous
    # step down after its destroy job ends.
    quiet_cpu_pct: float = Field(default=10, gt=0, le=100)
    quiet_timeout_s: float = Field(default=300, ge=0, le=3600)
    settle_s: float = Field(default=20, ge=0, le=3600)
    hold_s: float = Field(default=60, ge=0, le=86400)
    # Seconds the host is measured at rest before the first step (0 = not).
    rest_s: float = Field(default=0, ge=0, le=600)
    monitor: BenchmarkMonitor = Field(default_factory=BenchmarkMonitor)
    traffic: BenchmarkTraffic | None = None
    stop: BenchmarkStop = Field(default_factory=BenchmarkStop)
    # Run although other labs or jobs load the host (recorded with the results).
    allow_busy_host: bool = False
    # Leave the last step's lab deployed for inspection.
    keep_last: bool = False
    # Also copy each traffic run's per-interval samples into the export (big).
    keep_samples: bool = False

    @field_validator("scale")
    @classmethod
    def _increasing(cls, v: list[int]) -> list[int]:
        if any(x < 1 for x in v) or any(b <= a for a, b in zip(v, v[1:], strict=False)):
            raise ValueError("scale must be positive and strictly increasing")
        return v

    @model_validator(mode="after")
    def _adaptive_generates(self) -> BenchmarkRequest:
        if self.adaptive is not None and (self.scale or self.topology.generate is None):
            raise ValueError("adaptive replaces scale and needs a generated topology")
        return self

    @model_validator(mode="after")
    def _kind(self) -> BenchmarkRequest:
        if self.census is not None and (
            self.scale or self.adaptive or self.traffic or self.topology.generate is None
        ):
            raise ValueError("a census takes no scale, adaptive or traffic, and generates")
        if self.matrix is not None and (
            self.census
            or self.adaptive
            or self.traffic
            or (self.topology.generate is not None and len(self.scale) != 1)
        ):
            raise ValueError("a matrix takes one scale and no census, adaptive or traffic")
        inferred = (
            "census"
            if self.census is not None
            else "matrix"
            if self.matrix is not None
            else "adaptive"
            if self.adaptive is not None
            else "sweep"
        )
        if self.kind is not None and self.kind != inferred:
            raise ValueError(f"kind {self.kind!r} does not match the spec (a {inferred})")
        self.kind = inferred
        return self


class BenchmarkOut(BaseModel):
    id: str  # the benchmark's job id
    label: str
    kind: str  # sweep | adaptive | census | matrix
    status: str
    live: bool
    topology_id: str | None
    spec: dict[str, Any]
    # rows (one per step), by_scale, ceiling, reason, stopped_by… (updated after each step)
    result: dict[str, Any] | None = None
    # The running step and what it is doing.
    current: str | None = None
    job: JobOut


# ── accounts ────────────────────────────────────────────────────────


class UserOut(BaseModel):
    # None while accounts are off (every caller is an admin).
    id: str | None = None
    username: str
    role: Role
    # A temporary password: change it (POST /auth/password) before anything else.
    must_change_password: bool = False
    # The environment's admin, whose password only the environment changes.
    env_managed: bool = False


class MeOut(BaseModel):
    user: UserOut
    auth_required: bool


class LoginIn(BaseModel):
    username: str
    password: str


class SignupIn(BaseModel):
    username: str
    password: str
    join_code: str


class SessionOut(BaseModel):
    """A sign-in: send ``token`` as ``Authorization: Bearer`` (``?token=`` on
    GET and WebSocket URLs)."""

    token: str
    expires_at: datetime
    user: UserOut


class PasswordChangeIn(BaseModel):
    current: str
    new: str


class ClassSettingsOut(BaseModel):
    signup_open: bool
    # Students type this to sign up; None until sign-up is first opened.
    join_code: str | None = None
    # The agent's read-only tutor for this class's students.
    tutor_enabled: bool = False


class ClassSettingsIn(BaseModel):
    signup_open: bool | None = None
    rotate_join_code: bool = False
    tutor_enabled: bool | None = None


class StudentLabOut(BaseModel):
    id: str
    name: str
    status: str


class StudentOut(BaseModel):
    id: str
    username: str
    created_at: datetime
    last_seen_at: datetime | None = None
    # The staff member whose class they are in.
    instructor: PersonOut | None = None
    topology_count: int
    # Exercises they handed in (which go with the account).
    submitted: int
    # Their topologies that hold (or may hold) containers on this host.
    labs: list[StudentLabOut]


class StudentsOut(BaseModel):
    students: list[StudentOut]
    # Labs one student may have deployed at once (0 = no limit).
    max_labs: int


class LiveLabOut(BaseModel):
    id: str
    name: str
    status: str
    # The lesson it is a copy of.
    lesson_id: str | None = None


class LiveGoalOut(BaseModel):
    id: str
    title: str
    kind: str
    met: bool
    tries: int
    outcome: str | None = None
    to_read: bool


class LiveExerciseOut(BaseModel):
    """The try something last happened in, today."""

    id: str
    title: str
    # The lesson.
    topology_id: str
    number: int
    started_at: datetime
    submitted_at: datetime | None = None
    # On the clock: without the time the class was paused.
    elapsed_s: int
    time_limit_min: int | None = None
    over_by_s: int
    # Since something last happened in it: a check, an answer, a hint.
    quiet_s: int
    met: int
    total: int
    goals: list[LiveGoalOut]


class AttentionOut(BaseModel):
    """Why a student may need their instructor."""

    kind: Literal["help", "lab", "check", "tries", "time", "quiet", "away"]
    text: str


class TutorialStepIn(BaseModel):
    title: str = Field(max_length=300)
    # Steps of it that ran, and how many it has.
    run: int = Field(ge=0, le=10_000)
    total: int = Field(ge=0, le=10_000)


class LiveTutorialOut(TutorialStepIn):
    # When they ran the last one.
    at: datetime


class UnreadOut(BaseModel):
    """What a student handed in last that has answers nobody has read."""

    id: str
    title: str
    number: int
    answers: int


class LiveStudentOut(BaseModel):
    id: str
    username: str
    last_seen_at: datetime | None = None
    # They have AE3GIS open now.
    here: bool
    help_at: datetime | None = None
    lab: LiveLabOut | None = None
    exercise: LiveExerciseOut | None = None
    to_read: UnreadOut | None = None
    tutorial: LiveTutorialOut | None = None
    attention: AttentionOut | None = None


class ClassMessageOut(BaseModel):
    id: int
    text: str
    at: datetime
    # The one student it was for (null: the class).
    to: str | None = None


class LiveClassOut(BaseModel):
    instructor_id: str
    now: datetime
    paused_at: datetime | None = None
    students: list[LiveStudentOut]
    # The newest first.
    messages: list[ClassMessageOut]


class ClassMessageIn(BaseModel):
    text: str
    # One student; the whole class without.
    student_id: str | None = None


class ClassPauseIn(BaseModel):
    paused: bool


class ClassPauseOut(BaseModel):
    # Labs that were up, and those (student: lab) it did not work on.
    labs: int
    problems: list[str]


class StopLabsIn(BaseModel):
    # Keep what the students did in them: their next deploy goes on from there.
    save: bool = True


class StopLabsOut(BaseModel):
    stopping: int


class StudentMessageOut(BaseModel):
    id: int
    text: str
    at: datetime
    to_you: bool


class StoppedLabOut(BaseModel):
    # The job that stopped it.
    id: str
    name: str
    at: datetime
    # Its state was kept: the next deploy goes on from there.
    saved: bool
    # Else an admin did it.
    by_instructor: bool


class FeedbackOut(BaseModel):
    """A try the student's instructor looked at since they last read what was said."""

    exercise_id: str
    title: str
    # The lesson it belongs to.
    topology_id: str
    number: int
    at: datetime
    # Null: a try in progress whose results show only at Submit.
    met: int | None = None
    total: int
    comments: int


class FeedbackReadIn(BaseModel):
    exercise_id: str
    number: int = Field(ge=1)
    # The ``at`` of what they read: anything said later is still new.
    until: AwareDatetime


class HandOut(BaseModel):
    id: str
    username: str
    at: datetime


class VisitOut(BaseModel):
    """Somebody else has a terminal open on a device of the student's lab."""

    topology_id: str
    node_id: str
    # Else an admin.
    by_instructor: bool


class ClassNowOut(BaseModel):
    """What a student's instructor says, asked for every few seconds. For staff only
    ``stopped`` and ``hands``."""

    paused_at: datetime | None = None
    # Since when they have been asking for help.
    help_at: datetime | None = None
    messages: list[StudentMessageOut]
    # Their labs that somebody else stopped, for 12 hours, the newest first.
    stopped: list[StoppedLabOut]
    # The newest first.
    feedback: list[FeedbackOut]
    # Students of the caller's class who ask for help, longest first.
    hands: list[HandOut] = []
    visits: list[VisitOut] = []


class HelpIn(BaseModel):
    asking: bool


class TemporaryPasswordOut(BaseModel):
    password: str


class StaffOut(BaseModel):
    """An admin or instructor, with their class's size and their own work."""

    id: str
    username: str
    role: StaffRole
    env_managed: bool
    # They have not replaced their temporary password yet.
    must_change_password: bool
    created_at: datetime
    last_seen_at: datetime | None = None
    student_count: int
    signup_open: bool
    join_code: str | None = None
    topology_count: int
    labs: list[StudentLabOut]


class StaffListOut(BaseModel):
    staff: list[StaffOut]


class StaffIn(BaseModel):
    username: str
    role: StaffRole = "instructor"


class StaffCreatedOut(BaseModel):
    """The new account and its temporary password (shown once)."""

    user: StaffOut
    password: str


class RoleIn(BaseModel):
    role: StaffRole


class PublishIn(BaseModel):
    published: bool


# ── API tokens (for external agents over MCP) ─────────────────────────


class ApiTokenIn(BaseModel):
    label: str = Field(default="", max_length=80)


class ApiTokenOut(BaseModel):
    id: str
    label: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None


class ApiTokenCreated(BaseModel):
    # Shown once: only its hash is kept.
    token: str
    info: ApiTokenOut
    mcp_path: str


# ── the agent ─────────────────────────────────────────────────────────


AgentMode = Literal["full", "tutor"]


class AgentStatusOut(BaseModel):
    # Configured on this instance (AE3GIS_AGENT_PROVIDER).
    enabled: bool
    provider: str | None = None
    model: str | None = None
    # What the caller gets: the full agent, the student tutor, or none.
    mode: AgentMode | None = None
    # Why the caller has none (e.g. ``tutor_off``), when they don't.
    reason: str | None = None
    mcp_path: str


class AgentStepContext(BaseModel):
    """The tutorial step a question was asked under."""

    command: str = Field(min_length=1, max_length=8000)
    # The commands before it on the same device, oldest first.
    before: list[Annotated[str, Field(max_length=8000)]] = Field(
        default_factory=list, max_length=20
    )
    # Where the tutorial is open: refused there while an exercise pauses the tutor.
    topology_id: str | None = Field(default=None, max_length=64)
    # The explanation shown with it, if any (Markdown).
    explanation: str | None = Field(default=None, max_length=20_000)


class AgentExerciseContext(BaseModel):
    """The exercise its author has open, and the form as it is, while it isn't saved."""

    id: str | None = Field(default=None, max_length=64)
    title: str = Field(default="", max_length=200)
    draft: dict[str, Any] | None = None

    @field_validator("draft")
    @classmethod
    def _not_huge(cls, v: dict[str, Any] | None):
        if v is not None and len(json.dumps(v)) > 100_000:
            raise ValueError("the exercise is too long to send along")
        return v


class AgentContext(BaseModel):
    """What the user is looking at when they send a message."""

    topology_id: str | None = Field(default=None, max_length=64)
    topology_name: str | None = Field(default=None, max_length=200)
    scope: dict[str, str] | None = None
    selection: list[str] = Field(default_factory=list, max_length=200)
    page: str | None = Field(default=None, max_length=40)
    # Their clock against UTC, so that times are said as they see them.
    utc_offset_min: int | None = Field(default=None, ge=-840, le=840)
    step: AgentStepContext | None = None
    # Staff only; left out for a student.
    exercise: AgentExerciseContext | None = None


class AgentChatIn(BaseModel):
    topology_id: str | None = Field(default=None, max_length=64)
    title: str = Field(default="", max_length=120)


class AgentChatPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    auto_approve: bool | None = None


class AgentChatOut(BaseModel):
    id: str
    title: str
    mode: AgentMode
    topology_id: str | None = None
    topology_name: str | None = None
    auto_approve: bool
    owner: OwnerOut | None = None
    created_at: datetime
    updated_at: datetime
    # The run in progress, if any (connect to its WebSocket).
    active_job_id: str | None = None


class AgentMessageOut(BaseModel):
    id: int
    seq: int
    role: Literal["user", "assistant", "tool", "note"]
    content: dict[str, Any]
    job_id: str | None = None
    created_at: datetime


class AgentApprovalOut(BaseModel):
    call_id: str
    name: str
    input: Any = None


class AgentChatDetail(AgentChatOut):
    messages: list[AgentMessageOut]
    pending_approvals: list[AgentApprovalOut] = Field(default_factory=list)
    # Whether the caller may send to it (only its owner).
    can_send: bool


class AgentSendIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    context: AgentContext | None = None


class AgentSendOut(BaseModel):
    job_id: str
    # True: the message went to the run already in progress (it reads it next turn).
    queued: bool
    message: AgentMessageOut


class AgentExplainIn(BaseModel):
    """A tutorial's command to explain, sent inline: it may not be saved yet."""

    command: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    # The commands before it on the same device, oldest first.
    before: list[Annotated[str, Field(max_length=8000)]] = Field(
        default_factory=list, max_length=20
    )
    # Where the tutorial is open: refused there while an exercise pauses the tutor.
    topology_id: str | None = Field(default=None, max_length=64)


class AgentExplainOut(BaseModel):
    # Markdown: a sentence, then a line per option.
    explanation: str


class AgentDecisionIn(BaseModel):
    approve: bool


# ── datasets (recordings and builds) ───────────────────────────────────


def check_label(v: str) -> str:
    v = v.strip()
    if any(not ch.isprintable() for ch in v):
        raise ValueError("a label is one line of printable text")
    return v


Label = Annotated[str, Field(max_length=64), AfterValidator(check_label)]
# Items' ids are the editor's (stable keys); empty ones are filled in.
ItemId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{0,64}$")]


class NodeTarget(BaseModel):
    """Capture every interface of a node."""

    kind: Literal["node"]
    node_id: str = Field(min_length=1, max_length=128)


DatasetTarget = Annotated[LinkTarget | InterfaceTarget | NodeTarget, Field(discriminator="kind")]


class DatasetCapture(BaseModel):
    """Where a recording captures: a link, a node interface, or a whole node."""

    id: ItemId = ""
    target: DatasetTarget
    # A tcpdump/BPF filter (one argument, never through a shell).
    filter: str = Field(default="", max_length=512)
    # Keep only the first 128 bytes of each packet (headers): smaller pcaps, same flows.
    headers_only: bool = False

    @field_validator("filter")
    @classmethod
    def _printable(cls, v: str) -> str:
        return check_bpf(v)


# Protocol keys a group filter offers (domain.datasets.groups.PROTOCOLS).
DatasetProtocol = Literal[
    "tcp",
    "udp",
    "icmp",
    "arp",
    "dns",
    "http",
    "https",
    "ssh",
    "telnet",
    "ftp",
    "smb",
    "rdp",
    "ntp",
    "snmp",
    "modbus",
    "iec104",
    "s7",
    "dnp3",
    "opcua",
    "mqtt",
    "ospf",
    "igmp",
]


def check_display_filter(v: str) -> str:
    if any(not ch.isprintable() for ch in v):
        raise ValueError("the display filter must be a single line of printable text")
    return v.strip()


class DatasetMembers(BaseModel):
    """A group's devices: the union of ``nodes``, every device of the
    ``subnets`` / ``sites`` / ``types`` / Purdue ``purdue_levels``; then only
    ``only_types`` (when given), minus ``exclude``. ``links`` are captured as
    they are."""

    nodes: list[str] = Field(default_factory=list, max_length=4096)
    links: list[str] = Field(default_factory=list, max_length=1024)
    subnets: list[str] = Field(default_factory=list, max_length=512)
    sites: list[str] = Field(default_factory=list, max_length=128)
    types: list[str] = Field(default_factory=list, max_length=64)
    purdue_levels: list[float] = Field(default_factory=list, max_length=8)
    only_types: list[str] = Field(default_factory=list, max_length=64)
    exclude: list[str] = Field(default_factory=list, max_length=4096)


class DatasetPeer(BaseModel):
    kind: Literal["node", "group", "subnet", "site"]
    id: str = Field(min_length=1, max_length=128)


class DatasetFilter(BaseModel):
    """What a group keeps, as a capture filter: only (or all but) any of the
    ``protocols`` and ``ports`` (one list; a port matches either end), to or
    from the ``peers``, in one ``direction`` (relative to the member's
    interface: at the group's edge, into or out of the group), and ``raw``
    BPF ANDed to it."""

    mode: Literal["all", "only", "except"] = "all"
    protocols: list[DatasetProtocol] = Field(default_factory=list, max_length=32)
    peers: list[DatasetPeer] = Field(default_factory=list, max_length=256)
    ports: list[Annotated[str, Field(pattern=r"^\d{1,5}(-\d{1,5})?$")]] = Field(
        default_factory=list, max_length=64
    )
    direction: Literal["both", "in", "out"] = "both"
    raw: str = Field(default="", max_length=2000)

    @field_validator("raw")
    @classmethod
    def _printable(cls, v: str) -> str:
        return check_bpf(v)


class DatasetGroup(BaseModel):
    """A capture group: devices captured together, into their own folder of
    the dataset. ``listen``: on every link a member is on (``devices``), or
    only where the group meets the rest of the network (``edge``). A
    Wireshark ``display_filter`` is applied when the dataset is built."""

    id: ItemId = ""
    name: str = Field(min_length=1, max_length=80)
    color: str = Field(default="", max_length=32)
    members: DatasetMembers = Field(default_factory=DatasetMembers)
    listen: Literal["devices", "edge"] = "devices"
    filter: DatasetFilter = Field(default_factory=DatasetFilter)
    display_filter: str = Field(default="", max_length=2000)
    headers_only: bool = False

    @field_validator("display_filter")
    @classmethod
    def _printable(cls, v: str) -> str:
        return check_display_filter(v)


class DatasetTargets(BaseModel):
    """A set of devices: these ``nodes``, every member of the capture
    ``groups``, every host of the ``subnets`` (a leg in one counts; routers
    and switches only when named)."""

    nodes: list[str] = Field(default_factory=list, max_length=4096)
    groups: list[str] = Field(default_factory=list, max_length=32)
    subnets: list[str] = Field(default_factory=list, max_length=512)


class DatasetActivity(BaseModel):
    """One item of the recording's timeline.

    - ``command``: runs on every device of ``on``; ``{target}`` in it is the
      address of a device of ``to``: without ``repeat_s`` the command runs
      once per target, in order; with it, again ``repeat_s`` seconds after
      each run, each device cycling through the targets in its own order.
    - ``traffic``: iperf3 from the devices of ``on`` to those of ``to``
      (round-robin), ``protocol`` at ``bitrate`` per flow.
    - ``everyday``: ordinary requests from the devices of ``on`` to the
      services running on those of ``to`` (every pair): ``service`` web pages,
      dns lookups or modbus reads, at a ``pace``, with random gaps that the
      same ``seed`` repeats.
    - ``wait``: ``seconds`` of nothing.

    It starts ``after`` the previous item ends (the items still running till
    the end never hold it back) or ``with`` it, and stops when it ``exit``s
    (a repeating command never does), ``after`` ``seconds``, or at the
    ``end`` of the recording. Its traffic gets ``label``: what its devices
    start while it runs, what a host it reaches over ssh starts, what the
    devices of ``also`` start."""

    id: ItemId = ""
    kind: Literal["command", "traffic", "everyday", "wait"]
    on: DatasetTargets = Field(default_factory=DatasetTargets)
    to: DatasetTargets = Field(default_factory=DatasetTargets)
    command: str = Field(default="", max_length=4000)
    repeat_s: float | None = Field(default=None, ge=0.1, le=3600)
    start: Literal["after", "with"] = "after"
    stop: Literal["exit", "after", "end"] = "exit"
    seconds: float | None = Field(default=None, gt=0, le=172800)
    protocol: Literal["tcp", "udp"] = "tcp"
    bitrate: str = Field(default="1M", pattern=r"^\d+(\.\d+)?[KMGkmg]?$")
    service: EverydayService = "web"
    pace: EverydayPace = "normal"
    seed: int = Field(default=1, ge=0, le=2**31 - 1)
    label: Label = ""
    also: DatasetTargets = Field(default_factory=DatasetTargets)


class DatasetBackground(BaseModel):
    """Before the timeline (read as ``activity``). Something that runs the
    whole recording: a command repeated every
    ``every_s`` (``repeat``), a command kept running (``run``), or iperf3
    ``traffic``. Its traffic gets ``label`` (empty: none). On a ``group`` it
    runs on every member: ``{target}`` in the command is an address of the
    ``to_group``'s members; traffic goes from the members to the
    ``to_group``'s at ``bitrate``."""

    id: ItemId = ""
    kind: Literal["repeat", "run", "traffic"]
    node: str = Field(default="", max_length=128)
    group: str = Field(default="", max_length=64)
    to_group: str = Field(default="", max_length=64)
    command: str = Field(default="", max_length=4000)
    every_s: float = Field(default=2.0, ge=0.1, le=3600)
    flows: list[Iperf3Flow] = Field(default_factory=list, max_length=64)
    protocol: Literal["tcp", "udp"] = "tcp"
    bitrate: str = Field(default="1M", pattern=r"^\d+(\.\d+)?[KMGkmg]?$")
    label: Label = ""


class DatasetStep(BaseModel):
    """Before the timeline (read as ``activity``). One step of the script: a
    command on a node (until it finishes, or at
    most ``seconds``), or a ``wait`` of ``seconds``. Its traffic gets ``label``:
    what its node starts while it runs, what a host it reaches over ssh starts,
    and what the nodes in ``also_from`` start."""

    id: ItemId = ""
    kind: Literal["command", "wait"]
    node: str = Field(default="", max_length=128)
    command: str = Field(default="", max_length=4000)
    seconds: float | None = Field(default=None, gt=0, le=86400)
    label: Label = ""
    also_from: list[str] = Field(default_factory=list, max_length=32)


class DatasetLabel(BaseModel):
    name: Label = Field(min_length=1)
    color: str = Field(default="", max_length=32)


class DatasetRule(BaseModel):
    """Traffic between the devices of ``a`` and those of ``b`` (either way;
    empty: any device), optionally one protocol/port, is ``label`` (for what
    no activity starts). ``from_nodes``/``to_nodes``: the older form."""

    id: str = Field(default="", max_length=64)
    a: DatasetTargets = Field(default_factory=DatasetTargets)
    b: DatasetTargets = Field(default_factory=DatasetTargets)
    from_nodes: list[str] | None = Field(default=None, max_length=64)
    to_nodes: list[str] | None = Field(default=None, max_length=64)
    protocol: Literal["tcp", "udp", "icmp", "icmp6", "ospf", "igmp", "any"] | int = "any"
    port: int | None = Field(default=None, ge=0, le=65535)
    label: Label = Field(min_length=1)


class DatasetOptions(BaseModel):
    warmup_s: float = Field(default=3.0, ge=0, le=120)
    tail_s: float = Field(default=3.0, ge=0, le=120)
    # Seconds to record; null: until the activity ends (required when nothing ends).
    duration_s: float | None = Field(default=None, ge=1)
    window_s: float = Field(default=1.0, ge=0.1, le=3600)
    flows: bool = True
    windows: bool = True
    counts: bool = True
    formats: list[Literal["csv", "parquet"]] = Field(
        default_factory=lambda: ["csv", "parquet"], min_length=1
    )
    idle_timeout_s: int = Field(default=120, ge=1, le=3600)
    splt: int = Field(default=0, ge=0, le=32)  # first-packet features (0: off)
    # A new pcap file every this many minutes (flows are cut at the boundary).
    chunk_minutes: float = Field(default=30.0, ge=0.5, le=1440)


class DatasetRecipe(BaseModel):
    """A dataset recipe, as the editor stores it in ``topology.datasets``:
    where to capture (``groups``), what happens and when (``activity``), the
    labels (in priority order: higher wins), what anything else is called,
    and rules for traffic no activity starts. ``capture``, ``background`` and
    ``steps`` are the older form, read as groups and activity when those are
    empty."""

    id: str = Field(default="", max_length=64)
    name: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=4000)
    groups: list[DatasetGroup] = Field(default_factory=list, max_length=32)
    # Before groups: capture points (read as groups).
    capture: list[DatasetCapture] = Field(default_factory=list, max_length=32)
    activity: list[DatasetActivity] = Field(default_factory=list, max_length=200)
    # Before the timeline: what runs the whole time, then the steps (read as activity).
    background: list[DatasetBackground] = Field(default_factory=list, max_length=32)
    steps: list[DatasetStep] = Field(default_factory=list, max_length=64)
    labels: list[DatasetLabel] = Field(default_factory=list, max_length=64)
    default_label: Label = Field(default="unlabeled", min_length=1)
    rules: list[DatasetRule] = Field(default_factory=list, max_length=64)
    # Build label columns at all.
    labeled: bool = True
    options: DatasetOptions = Field(default_factory=DatasetOptions)


class DatasetRecordingRequest(BaseModel):
    """Record a recipe: sent inline, or one stored in the topology (by id)."""

    recipe: DatasetRecipe | None = None
    recipe_id: str = Field(default="", max_length=64)
    # Build the dataset as soon as the recording ends.
    auto_build: bool = True

    @model_validator(mode="after")
    def _one_recipe(self):
        if (self.recipe is None) == (not self.recipe_id):
            raise ValueError("give either recipe or recipe_id")
        return self


class DatasetBuildRequest(BaseModel):
    """Rebuild a recording; what is left out comes from its recipe."""

    labeled: bool | None = None
    labels: list[DatasetLabel] | None = Field(default=None, max_length=64)
    default_label: Label | None = None
    rules: list[DatasetRule] | None = Field(default=None, max_length=64)
    options: DatasetOptions | None = None
    # Group id -> a Wireshark display filter ("" clears the recipe's).
    display_filters: dict[str, Annotated[str, Field(max_length=2000)]] | None = None


class DatasetFilterCheck(BaseModel):
    """Filters to check before recording: a recipe's ``group`` (its filter
    compiled as the recording would, then checked), a capture (BPF) filter
    and/or a Wireshark display filter."""

    recipe: DatasetRecipe | None = None
    group: str = Field(default="", max_length=64)
    bpf: str | None = Field(default=None, max_length=8000)
    display: str | None = Field(default=None, max_length=2000)


class DatasetFilterVerdict(BaseModel):
    ok: bool
    checked: bool  # False: the tool to check it is missing here
    error: str = ""


class DatasetFilterCheckOut(BaseModel):
    # The group's filter as tcpdump will get it, and its direction (in/out/None).
    compiled: str | None = None
    direction: str | None = None
    error: str = ""  # why the group's filter could not be compiled
    bpf: DatasetFilterVerdict | None = None
    display: DatasetFilterVerdict | None = None


class DatasetFileOut(BaseModel):
    name: str
    size: int
    rows: int | None = None
    description: str = ""
    url: str
    group: str = ""  # the group whose folder it is in (empty: the whole dataset)


class DatasetBuildOut(BaseModel):
    id: str  # the build's job id
    recording_id: str
    topology_id: str
    status: str
    live: bool
    labeled: bool
    # The labeling and outputs this build used.
    options: dict[str, Any] = {}
    # Rows, label counts per table, files, warnings.
    result: dict[str, Any] | None = None
    files: list[DatasetFileOut] = []
    job: JobOut
    ws_path: str
    download_url: str


class DatasetRecordingOut(BaseModel):
    id: str  # the recording's job id
    topology_id: str
    recipe_id: str = ""
    name: str
    status: str
    live: bool
    # Said when it started, e.g. little free disk on the server.
    warnings: list[str] = []
    # The capture points as interfaces: {id, group, name, endpoint, dir, bpf,
    # direction, snaplen} (empty in listings).
    captures: list[dict[str, Any]] = []
    # The groups: {id, name, folder, color, and once it ended points, packets,
    # bytes, dropped_by_kernel, bpf, …}.
    groups: list[dict[str, Any]] = []
    # The normalized recipe (empty in listings).
    recipe: dict[str, Any] = {}
    # Groups, points (not in listings) and blocks with what happened,
    # stopped_by, packets, build_job_id.
    result: dict[str, Any] | None = None
    # While it runs: phase, elapsed, per-group counts, disk free, block states.
    live_state: dict[str, Any] | None = None
    builds: list[DatasetBuildOut] = []
    job: JobOut
    ws_path: str


# ── exercises ──────────────────────────────────────────────────────────

NodeId = Annotated[str, Field(min_length=1, max_length=128)]
GoalId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
CommandLine = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]


PortNumber = Annotated[int, Field(ge=1, le=65535)]
PortValue = Annotated[str, StringConstraints(pattern=r"^\{\{" + VALUE_NAME + r"\}\}$")]


class ReachCheck(BaseModel):
    """``node`` can reach ``to`` (``blocked``: can't): on a TCP port, or by ping."""

    type: Literal["reach"]
    node: NodeId
    to: NodeId
    # Or ``{{name}}``: one of the exercise's ``per_student`` numbers.
    port: PortNumber | PortValue | None = None
    blocked: bool = False

    @model_validator(mode="after")
    def _two_nodes(self):
        if self.node == self.to:
            raise ValueError("pick two different devices")
        return self


class CommandCheck(BaseModel):
    """``command`` on ``node`` succeeds, or, with ``contains``, prints that text
    (ignoring case and extra spaces). Only the command enters the node."""

    type: Literal["command"]
    node: NodeId
    command: CommandLine
    contains: str = Field(default="", max_length=500)


class NodeCommand(BaseModel):
    node: NodeId
    command: CommandLine


class SetupCommand(NodeCommand):
    # Keeps running until the lab is destroyed or the exercise starts again.
    keep: bool = False


class ExerciseTraffic(BaseModel):
    """Everyday traffic while the exercise runs (see ``EverydayTraffic``)."""

    senders: list[NodeId] = Field(min_length=1, max_length=200)
    receivers: list[NodeId] = Field(min_length=1, max_length=200)
    service: EverydayService = "web"
    pace: EverydayPace = "normal"


class ExerciseSetup(BaseModel):
    """What happens in the lab when a student starts, unseen by them."""

    steps: list[SetupCommand] = Field(default_factory=list, max_length=50)
    traffic: list[ExerciseTraffic] = Field(default_factory=list, max_length=16)


GoalKind = Literal["check", "answer", "choice", "written"]
AcceptedAnswer = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


def _one_line(text: str) -> str:
    return " ".join(text.split())


# On one line: an answer names the choices picked, one per line.
AnswerChoice = Annotated[
    str, AfterValidator(_one_line), StringConstraints(min_length=1, max_length=300)
]


class ExerciseGoal(BaseModel):
    id: GoalId
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    kind: GoalKind
    # A ``check`` goal's.
    check: Annotated[ReachCheck | CommandCheck, Field(discriminator="type")] | None = None
    # An ``answer`` goal's: any of them, ignoring case and extra spaces. A ``choice``
    # goal's: the right ones among ``choices``, all of which have to be picked.
    answers: list[AcceptedAnswer] = Field(default_factory=list, max_length=20)
    choices: list[AnswerChoice] = Field(default_factory=list, max_length=12)
    # A ``check`` goal's: checked again when the student submits, for something
    # they mustn't break on the way. Without it a goal stays met once met.
    hold: bool = False
    hint: str = Field(default="", max_length=4000)
    # Shown once the goal is met, or the exercise submitted.
    explanation: str = Field(default="", max_length=8000)
    # The instructor's own way to meet it, run by "Test this exercise".
    solution: list[NodeCommand] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _whole(self):
        if self.kind == "check":
            if self.check is None:
                raise ValueError("say what to check")
        else:
            self.check = None
            self.hold = False
        if self.kind != "choice":
            self.choices = []
        else:
            known = {normalize(c): c for c in self.choices}
            if len(self.choices) < 2 or len(known) != len(self.choices):
                raise ValueError("give at least two different choices")
            right = {normalize(a) for a in self.answers}
            if not right <= known.keys():
                raise ValueError("a right answer has to be one of the choices")
            self.answers = [c for key, c in known.items() if key in right]
        if self.kind not in COMPARED:
            self.answers = []
        elif not self.answers:
            raise ValueError("give at least one accepted answer")
        return self


# Fit to stand in a command as they are.
ValueOption = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^[\w .,:@/+-]+$", max_length=100),
]


class ExerciseValue(BaseModel):
    """Something each student has their own of: a ``number`` from ``min`` to ``max``, a
    random ``code`` of ``length`` letters and digits, or ``pick``: one of ``options``.
    ``{{name}}`` stands for it in the instructions, the goals and the setup's commands."""

    name: Annotated[str, StringConstraints(pattern=rf"^{VALUE_NAME}$")]
    kind: Literal["number", "code", "pick"]
    min: int = Field(default=1, ge=0, le=1_000_000_000)
    max: int = Field(default=100, ge=0, le=1_000_000_000)
    length: int = Field(default=8, ge=4, le=32)
    options: list[ValueOption] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _enough(self):
        if self.kind == "number" and self.max <= self.min:
            raise ValueError("the highest number has to be above the lowest")
        if self.kind == "pick" and len(set(self.options)) < 2:
            raise ValueError("give at least two different ones to pick from")
        return self


class ExerciseIn(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    instructions: str = Field(default="", max_length=20_000)
    goals: list[ExerciseGoal] = Field(min_length=1, max_length=40)
    setup: ExerciseSetup = Field(default_factory=ExerciseSetup)
    per_student: list[ExerciseValue] = Field(default_factory=list, max_length=20)
    time_limit_min: int | None = Field(default=None, ge=1, le=1440)
    tutor_allowed: bool = False
    # Students see what they met, and can check nothing, until they submit.
    results_at_submit: bool = False

    @model_validator(mode="after")
    def _unique_goals(self):
        ids = [g.id for g in self.goals]
        if len(ids) != len(set(ids)):
            raise ValueError("goal ids must be unique")
        return self

    @model_validator(mode="after")
    def _values_known(self):
        wrong = value_problem(
            [v.model_dump() for v in self.per_student],
            title=self.title,
            parts=[
                self.instructions,
                *(g.model_dump() for g in self.goals),
                self.setup.model_dump(),
            ],
            ports=[getattr(g.check, "port", None) for g in self.goals],
        )
        if wrong:
            raise ValueError(wrong)
        return self


class ExerciseUpdate(ExerciseIn):
    # The version this edit started from: 409 ``version_conflict`` if it moved.
    version: int | None = None


class ExerciseDetail(ExerciseIn):
    """The whole exercise, answers and all: for whoever writes it."""

    id: str
    topology_id: str
    version: int
    created_at: datetime
    updated_at: datetime
    # Students who have started it and not submitted.
    working: int = 0


class GoalView(BaseModel):
    """A goal as a student sees it. ``hint`` once they opened it, ``explanation``
    once they met it (both, for every goal, once they submitted)."""

    id: str
    title: str
    kind: GoalKind
    has_hint: bool
    hint: str | None = None
    explanation: str | None = None
    # Checked again at Submit; ``lost``: it was met, and isn't true any more.
    hold: bool = False
    lost: bool = False
    met: bool
    met_at: datetime | None = None
    # The last check: "unmet", or "error" when it could not run (``problem`` says why;
    # on a met goal: it couldn't be checked again at Submit).
    outcome: Literal["unmet", "error"] | None = None
    problem: str | None = None
    # A ``choice`` goal's: the ones picked, one per line.
    answer: str | None = None
    choices: list[str] = Field(default_factory=list)
    # Several are right: pick all that apply.
    pick_many: bool = False
    # The instructor's. ``reviewed``: they looked at it since it was answered; ``new``:
    # since the student last read what they said.
    comment: str | None = None
    reviewed: bool = False
    new: bool = False


class EarlierGoal(BaseModel):
    id: str
    title: str
    kind: GoalKind
    met: bool
    answer: str | None = None
    comment: str | None = None
    new: bool = False


class EarlierTry(BaseModel):
    """A try handed in before the one on screen, to read."""

    number: int
    started_at: datetime
    submitted_at: datetime
    met: int
    total: int
    goals: list[EarlierGoal]


class TryView(BaseModel):
    number: int
    started_at: datetime
    submitted_at: datetime | None = None
    over_by_s: int = 0
    # What the class's pauses took off the clock so far, and the one it is in.
    paused_s: int = 0
    paused_at: datetime | None = None


class ExerciseBusy(BaseModel):
    what: Literal["setup", "check", "submit"]


class ExerciseView(BaseModel):
    """An exercise as whoever works on it sees it. Never what is checked, the
    accepted answers, a solution or the lab setup's commands."""

    id: str
    # Goes up when its author changes it.
    version: int
    title: str
    instructions: str
    time_limit_min: int | None = None
    tutor_allowed: bool
    # Until it is submitted no goal says whether it is met.
    results_at_submit: bool = False
    needs_lab: bool
    has_setup: bool
    # The lab was deployed again since its setup ran, or what the setup had running
    # has ended (another exercise prepared the lab): start sees to it.
    needs_setup_again: bool = False
    goals: list[GoalView]
    current_try: TryView | None = None
    # The newest first.
    earlier: list[EarlierTry] = Field(default_factory=list)
    # A setup or check in progress: ask again until it is null.
    busy: ExerciseBusy | None = None
    problem: str | None = None
    now: datetime


class ExerciseAnswerIn(BaseModel):
    # Choices: one per line. Empty: take the answer back.
    answer: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000)]


class ExerciseSubmitIn(BaseModel):
    # Submit even if a goal isn't met, no longer holds or couldn't be checked.
    anyway: bool = False


class TryGoalIn(BaseModel):
    goal: ExerciseGoal
    # The exercise's, for what the goal says ``{{name}}`` of: the caller's own are used.
    per_student: list[ExerciseValue] = Field(default_factory=list, max_length=20)


class CheckResultOut(BaseModel):
    status: Literal["met", "unmet", "error"]
    reason: str = ""
    detail: str = ""
    exit_code: int | None = None
    output: str = ""


class ExerciseTestGoal(BaseModel):
    id: str
    status: Literal["waiting", "running", "ok", "already", "failed", "error", "skipped"]
    message: str = ""
    output: str = ""


class ExerciseTestOut(BaseModel):
    running: bool
    # This lab still has what an earlier test's solutions did in it.
    again: bool = False
    started_at: datetime
    finished_at: datetime | None = None
    problem: str | None = None
    goals: list[ExerciseTestGoal]


class AiTryStep(BaseModel):
    at: datetime
    # say: what it told itself between tools.
    kind: Literal["say", "command", "read", "check", "answer", "hint"]
    text: str
    # The device, or the goal answered.
    where: str = ""
    output: str = ""
    # None: nothing tells (a written answer, results shown at Submit only).
    ok: bool | None = None


class AiTryGoal(BaseModel):
    id: str
    title: str
    kind: GoalKind
    met: bool
    tries: int = 0
    hint: bool = False
    answer: str | None = None
    # What the AI student says about it (None: it never got to its report).
    verdict: Literal["clear", "unclear", "stuck"] | None = None
    note: str = ""


class AiTryOut(BaseModel):
    """An AI student's go at an exercise (``services.ai_student``)."""

    running: bool
    stage: Literal["deploy", "setup", "work", "submit", "done"]
    started_at: datetime
    finished_at: datetime | None = None
    # The exercise it tried, and whether that was changed since.
    exercise_version: int
    outdated: bool = False
    model: str = ""
    # finished: handed in with a report. limit: out of time or steps. silent: it
    # stopped doing anything. problem: see ``problem``.
    ended: Literal["finished", "limit", "silent", "stopped", "problem"] | None = None
    problem: str | None = None
    overall: str = ""
    met: int = 0
    total: int
    # From the clock's start to handing in.
    time_s: int | None = None
    goals: list[AiTryGoal] = []
    steps: list[AiTryStep] = []
    # Tokens, by kind.
    usage: dict[str, int] = {}


class ProgressGoal(BaseModel):
    id: str
    title: str
    kind: GoalKind
    met: bool
    met_at: datetime | None = None
    met_by: Literal["check", "answer", "instructor"] | None = None
    # A goal checked again at Submit: did it still hold? "error": nobody could tell.
    held: Literal["yes", "no", "error"] | None = None
    outcome: Literal["unmet", "error"] | None = None
    problem: str | None = None
    tries: int = 0
    hint_at: datetime | None = None
    answer: str | None = None
    answered_at: datetime | None = None
    comment: str | None = None
    # A written answer waiting for the instructor.
    to_read: bool = False
    # Seconds from the goal met before it (the first: from the start).
    took_s: int | None = None


class SubmittedLab(BaseModel):
    """The copy of a student's lab kept at Submit (``none``: there was no lab;
    ``dropped``: the first and the latest try keep theirs, this was one between)."""

    status: Literal["saving", "saved", "none", "failed", "dropped"]
    # Before the submission when the student had saved and destroyed the lab.
    saved_at: datetime | None = None
    error: str | None = None


class ProgressTry(BaseModel):
    number: int
    started_at: datetime
    submitted_at: datetime | None = None
    over_by_s: int = 0
    # Start to submit; while in progress, to the last goal met.
    time_s: int | None = None
    met: int
    total: int
    # The student's own of the exercise's ``per_student``, by name.
    values: dict[str, str] = Field(default_factory=dict)
    goals: list[ProgressGoal]
    # Null while in progress, and for tries submitted before labs were kept.
    lab: SubmittedLab | None = None


class StudentProgress(BaseModel):
    id: str
    username: str
    # In order, the first one first (empty: not started).
    tries: list[ProgressTry]


class GoalTitle(BaseModel):
    id: str
    title: str
    kind: GoalKind


class ExerciseProgressOut(BaseModel):
    id: str
    title: str
    time_limit_min: int | None = None
    goals: list[GoalTitle]
    students: list[StudentProgress]


class GoalReviewIn(BaseModel):
    # Which of the student's tries.
    number: int = Field(ge=1)
    met: bool | None = None
    comment: str | None = Field(default=None, max_length=4000)
