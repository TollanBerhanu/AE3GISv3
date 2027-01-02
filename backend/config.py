"""Environment-driven configuration (pydantic-settings).

Every setting is read from an ``AE3GIS_`` environment variable. The app is
built from a ``Settings`` instance (see ``main.create_app``) so tests can pass
their own without touching the process environment.
"""

from __future__ import annotations

import tempfile
import uuid
from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent

API_VERSION = "3.6.0"
# What everyone in the demo signs in with; the sign-in page shows it.
DEMO_PASSWORD = "ae3gis-demo"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AE3GIS_", extra="ignore")

    # Storage: the SQLite DB and any runtime data live under data_dir unless
    # db_path points elsewhere.
    data_dir: Path = BASE_DIR / "data"
    db_path: Path | None = None

    # Accounts are OPT-IN. With neither a password nor a token (the default)
    # the API is open and every request acts as an admin: fine for a local
    # single-user lab, NOT for a shared or network-reachable host, since the
    # API creates and destroys containers.
    #
    # Accounts on: set the first admin's password. That admin signs in as
    # ``admin_username`` and creates the other admins and instructors in the
    # UI; students sign themselves up with their instructor's join code
    # (services.accounts). The password is re-read at every start.
    admin_username: str = ""
    admin_password: str = ""
    # A static admin bearer for headless clients (bench.sh --token). Set on its
    # own it also turns accounts on and is the admin's password.
    admin_token: str = ""
    # The names before there were several staff accounts; still honoured when
    # the admin_* ones are unset.
    instructor_username: str = ""
    instructor_password: str = ""
    instructor_token: str = ""
    # How long a sign-in lasts.
    session_ttl_hours: float = 168
    # Proxies in front of the backend that add the address they were called from
    # to X-Forwarded-For, for counting failed sign-ins per client. 0 = nobody is
    # believed (the backend's port can be reached directly).
    proxy_hops: int = Field(default=0, ge=0)
    # Labs one student may have deployed at once (0 = no limit). Every lab runs
    # on this host's Docker, whichever device the student browses from.
    student_max_labs: int = 1
    # An instructor can pause their class: its labs and exercise clocks stand still.
    # A pause nobody ends would lock the students out, so it ends by itself.
    class_pause_max_minutes: float = Field(default=60, gt=0)

    # Comma-separated origins, or "*" for any (dev default).
    cors_origins: str = "*"

    # Deployment engine: "kathara" (default) or "fake" (simulated labs, for
    # running the UI without Docker; see engine.demo).
    engine: str = "kathara"
    # The demo (./start.sh --demo): simulated labs and a sample class anyone can sign
    # in to. It keeps its data in a folder of its own, new at every start.
    demo: bool = False
    # Seconds AE3GIS's Docker API calls may take (docker-py defaults to 60,
    # too short for listing ~1000 containers on a loaded host).
    docker_timeout_s: float = 300

    log_level: str = "INFO"

    # Copies of the database in data_dir/backups: before an upgrade changes it
    # and once a day, the newest this many of each kept (0: make none).
    backup_keep: int = 14

    # Named checkpoints one topology may keep (0: no limit). Each is a set of
    # images that differ from the running lab's by what changed in the nodes.
    max_checkpoints: int = 10

    # Job logs (build output etc.) are files under data_dir/job-logs.
    job_log_max_bytes: int = 8_000_000
    job_log_retention_days: float = 14

    # Image builds. Git sources are cloned under data_dir/sources. An override
    # (JSON: {"<source name>": "/path"}) points a source at a local checkout,
    # e.g. to iterate on Dockerfiles; in Docker the path must be mounted.
    max_concurrent_builds: int = 2
    source_overrides: dict[str, Path] = {}

    # Docker Hub registries (images following docs/image-standard.md). Reading
    # an image's labels counts as a Docker Hub pull (anonymous: 100/hour per
    # IP); a sync stops reading while this many pulls are left, so deploys
    # can still pull, and leaves the rest for the next sync.
    registry_pull_reserve: int = 10
    # Seconds one Docker Hub request may take.
    registry_timeout_s: float = 20
    # Docker Hub namespaces added at startup when missing (comma-separated
    # names or hub.docker.com URLs, e.g. "tollan"); each new one syncs once.
    # A listed registry removed in the UI comes back on the next restart.
    default_registries: str = ""

    # Captures and traffic runs keep their output (pcaps, time series, run.json)
    # under data_dir/artifacts/<job id>/, deleted after the retention period.
    artifact_retention_days: float = 30
    capture_max_bytes: int = 256_000_000
    capture_max_seconds: int = 3600
    max_active_captures: int = 8
    # Packet summaries streamed to the browser per capture; the rest are counted.
    capture_ui_max_pps: int = 500
    traffic_max_seconds: int = 4 * 3600
    # Flows one traffic run may expand to (patterns make many from one line).
    traffic_max_flows: int = 2000
    # A scenario step runs at most this long before it is stopped and the step
    # marked timed out (so one hung command can't wedge a phase).
    scenario_step_max_seconds: int = 600
    # Steps one scenario phase may run.
    scenario_max_steps: int = 200
    # A background run (a tutorial's background traffic) is stopped after this long.
    background_max_seconds: int = 4 * 3600
    # Exercises: how long one goal's check may take, how long one command of an
    # exercise's lab setup or solution may, how many checks run at once on this
    # host (a class presses Check together), and exercises per topology.
    exercise_check_max_seconds: float = 20
    exercise_step_max_seconds: float = 120
    # Checks wait until a lab has been up this long: its services are still starting,
    # and "can't reach" would be met by a web server that isn't there yet.
    exercise_settle_seconds: float = 10
    exercise_parallel: int = 8
    exercise_max_per_topology: int = 50
    # Dataset recordings (services/datasets): capture groups, labelled activity
    # blocks, then a build into flows/features. Recordings and their builds are
    # kept until deleted (never garbage-collected with other artifacts).
    dataset_max_seconds: int = 48 * 3600
    # Pcap bytes one recording may write, over all its groups (0: no budget;
    # the free-disk floor below still applies).
    dataset_max_bytes: int = 0
    # A recording stops (keeping what it captured) when the data volume's free
    # space falls below this floor, so the server's disk never fills; it starts
    # with a warning when less than `dataset_warn_free_bytes` is free.
    dataset_min_free_bytes: int = 1_000_000_000
    dataset_warn_free_bytes: int = 10_000_000_000
    dataset_max_points: int = 4096  # interfaces captured, over all groups
    dataset_max_blocks: int = 200
    dataset_max_active: int = 2  # recordings running at once on this host
    # tcpdump's kernel buffer per capture point (KiB): small, there may be thousands.
    dataset_capture_buffer_kib: int = 512
    # Detached commands a group activity starts at once.
    dataset_exec_parallel: int = 16
    # Where a helper finds the backend's data directory (a Docker volume name or
    # host path; empty: found from this container's mounts).
    data_mount: str = ""
    dataset_build_max_seconds: int = 0  # 0: no limit
    dataset_max_concurrent_builds: int = 1
    # Worker processes one build uses (each takes one capture point at a time).
    dataset_build_workers: int = 2
    # NFStream meter processes per build (1 keeps flow ids deterministic).
    dataset_build_meters: int = 1
    # Monitors (resource sampling) stop themselves after this long.
    monitor_max_seconds: int = 24 * 3600
    # The Docker host's cgroup v2 tree, bound read-only into the monitor's
    # collector (a path on the Docker host / Docker Desktop VM, not here).
    collector_cgroup_root: str = "/sys/fs/cgroup"
    # The traffic driver enters node network namespaces with setns: setns
    # needs CAP_SYS_ADMIN, and opening /proc/<pid>/ns/net of a node (Kathara
    # gives nodes NET_ADMIN, SYS_ADMIN… the driver lacks) needs
    # CAP_SYS_PTRACE. Still not a privileged container. On AppArmor/SELinux
    # hosts that confine it, add e.g. ["apparmor=unconfined"] or
    # ["label=disable"] (JSON in the environment).
    driver_cap_add: list[str] = ["SYS_ADMIN", "SYS_PTRACE"]
    driver_security_opt: list[str] = []

    # Recorded with every capture and traffic run so results from different
    # machines and code versions can be told apart. ``host_label`` names the
    # real machine (Docker Desktop only reports its VM); ``git_commit`` is set
    # at image build time. ``instance_id`` tags the sidecars this backend
    # starts; empty = generated once and kept in data_dir/instance-id.
    host_label: str = ""
    git_commit: str = ""
    git_dirty: bool = False
    instance_id: str = ""
    # "dev" (compose: source mounted, uvicorn --reload) or "prod"; recorded too.
    mode: str = ""

    # ── the agent (services.agent) ──
    # Who answers: "off" (default: no agent sidebar), "anthropic" (Claude, the
    # official SDK), "openai" (any OpenAI-compatible endpoint: Ollama, vLLM, LM
    # Studio, OpenAI) or "fake" (scripted, for tests and UI work without a model).
    agent_provider: str = "off"
    # The model id; empty = claude-opus-5-5 for anthropic (required for openai).
    agent_model: str = ""
    # The student tutor's model; empty = agent_model.
    agent_tutor_model: str = ""
    # OpenAI-compatible base URL, e.g. http://host.docker.internal:11434/v1 for
    # Ollama on the Docker host. Ignored by anthropic unless set (a proxy).
    agent_base_url: str = ""
    # The provider key; empty = ANTHROPIC_API_KEY / OPENAI_API_KEY from the
    # environment (Ollama needs none).
    agent_api_key: str = ""
    # Claude's effort for staff runs (low | medium | high | xhigh | max); the
    # tutor runs at agent_tutor_effort.
    agent_effort: str = "high"
    agent_tutor_effort: str = "medium"
    # Claude: when a model declines a request, let the API retry it on a
    # fallback model (server-side refusal fallbacks). Security-lab work can trip
    # the cyber classifier; turn off for a model that rejects the parameter.
    agent_refusal_fallbacks: bool = True
    # Tool calls one run may make, and how long it may take, before it stops.
    agent_max_steps: int = 60
    agent_tutor_max_steps: int = 12
    agent_max_run_seconds: int = 1800
    # Context budget (tokens, estimated) for OpenAI-compatible models: older tool
    # output is trimmed to fit. Claude models keep the whole conversation.
    agent_context_tokens: int = 32000
    # A risky tool call waits this long for the user's approval, then is declined.
    agent_approval_timeout_s: int = 900

    @model_validator(mode="after")
    def _as_demo(self) -> Settings:
        if self.demo:
            self.engine = "fake"
            self.data_dir, self.db_path = Path(tempfile.mkdtemp(prefix="ae3gis-demo-")), None
            self.admin_password = self.bootstrap_password or DEMO_PASSWORD
            self.default_registries, self.backup_keep = "", 0
            self.exercise_settle_seconds = 0  # a simulated lab is ready at once
        return self

    @property
    def agent_enabled(self) -> bool:
        return self.agent_provider.strip().lower() not in ("", "off", "none", "false")

    @property
    def database_path(self) -> Path:
        return self.db_path or (self.data_dir / "ae3gis.db")

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path}"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def default_registry_list(self) -> list[str]:
        return [r.strip() for r in self.default_registries.split(",") if r.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if raw == "*" or not raw:
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    @property
    def auth_required(self) -> bool:
        return bool(self.bootstrap_password)

    @property
    def bootstrap_token(self) -> str:
        """The static admin bearer ('' = none)."""
        return self.admin_token.strip() or self.instructor_token.strip()

    @property
    def bootstrap_password(self) -> str:
        """The password the environment's admin signs in with ('' = accounts off)."""
        return (
            self.admin_password.strip() or self.instructor_password.strip() or self.bootstrap_token
        )

    @property
    def bootstrap_username(self) -> str:
        """The environment admin's username as configured ('' = keep the
        existing row's, else ``admin``)."""
        return self.admin_username.strip() or self.instructor_username.strip()

    @property
    def job_logs_dir(self) -> Path:
        return self.data_dir / "job-logs"

    @property
    def sources_dir(self) -> Path:
        return self.data_dir / "sources"

    @property
    def build_ctx_dir(self) -> Path:
        return self.data_dir / "build-ctx"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def checkpoints_dir(self) -> Path:
        return self.data_dir / "checkpoints"

    @property
    def submissions_dir(self) -> Path:
        return self.data_dir / "submissions"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        for d in (self.job_logs_dir, self.sources_dir, self.build_ctx_dir, self.artifacts_dir):
            d.mkdir(parents=True, exist_ok=True)
        if self.db_path:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def ensure_instance_id(self) -> str:
        """This backend's id (tags its sidecars), persisted across restarts."""
        if not self.instance_id:
            path = self.data_dir / "instance-id"
            try:
                self.instance_id = path.read_text().strip()
            except OSError:
                self.instance_id = ""
            if not self.instance_id:
                self.instance_id = uuid.uuid4().hex[:12]
                path.write_text(self.instance_id + "\n")
        return self.instance_id


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings (from the environment). Tests build their own."""
    return Settings()
