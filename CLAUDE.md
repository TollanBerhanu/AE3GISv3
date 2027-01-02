# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project Overview

AE3GIS v3 is an interactive network-topology editor and deployment platform.
A React drill-down editor (Network → Site → Subnet) drives a FastAPI backend
that instantiates topologies as live containers via **Kathara** (multi-arch,
unprivileged, Docker-SDK based — runs on Apple silicon). v3 is a ground-up
rebuild; ContainerLab has been fully removed.

Developer onboarding and the full architecture rationale live in
`docs/ARCHITECTURE.md`; keep it current when you change a layer boundary.

## Commands

```bash
./start.sh                                   # docker compose up (frontend :3000, backend :8000)
./start.sh --prod                            # a server: built images, background, only :3000 reachable (docs/HOSTING.md)
./start.sh --demo                            # simulated labs + a sample class, no lab containers (ARCHITECTURE §7.4)
AE3GIS_ADMIN_PASSWORD=pw ./start.sh          # accounts on: admins, instructors, students (see Auth)
AE3GIS_AGENT_PROVIDER=anthropic ANTHROPIC_API_KEY=… ./start.sh   # the agent sidebar (see The agent)
cd frontend && npm run dev                   # :5173
cd frontend && npm run build && npm run test # typecheck + vitest
cd frontend && npm run lint                  # eslint (CI gate)
./start.sh --demo && cd frontend && npm run test:e2e   # Playwright, on a fresh demo (CI gate)
python3 backend/scripts/smoke_lab.py --url …  # one real lab against a running AE3GIS (CI gate)
./bench.sh check && ./bench.sh <suite> --host <name>   # benchmark suites on this host: docs/benchmarks/RUNNING.md
cd backend && python -m pytest && ruff check . && ruff format --check .   # backend checks (CI)
cd backend && python -m uvicorn main:create_app --factory --reload --port 8000
cd backend && python scripts/export_openapi.py   # regenerate openapi.json after API changes
cd frontend && npm run api:types                 # regenerate src/api/schema.d.ts from it
```

Backend runs unprivileged with only the Docker socket mounted (no `sudo`, no
`privileged`, no host netns). Push to `main` → SSH deploy via `.github/workflows/deploy.yml`,
skipped unless the repo variable `DEPLOY_ENABLED` is `true` (off: no deploy server yet).

**Asked to run the benchmarks on a machine?** Follow `docs/benchmarks/RUNNING.md`
(the `random` idle and `traffic` suites), including its section for Claude:
`./bench.sh check` first, and ask before fixing anything destructive.

## Architecture

### Backend layout (`backend/`)
`main.create_app(settings, engine)` is the only entry point (uvicorn runs it
with `--factory`; tests build their own app with a temp SQLite file and a
`FakeEngine`). Nothing happens at import time.

- `config.py` — `Settings` (pydantic-settings, `AE3GIS_*` env). `api/deps.py`
  resolves settings, DB session, engine and job runner from `app.state`.
- `api/` — thin routers, **all under `/api/v1`**, one error envelope
  `{detail, code, …}` (`api/errors.py`). Every route resolves the caller
  (`auth.current_identity`) and checks what it may touch through
  `api/access.py` (see Auth); `tests/test_route_auth.py` enforces it. `openapi.json` at the backend root is
  generated from the app (`scripts/export_openapi.py`, checked in CI) and the
  frontend's TypeScript API types are generated from that file. Change an
  endpoint → regenerate both.
- `domain/` — pure logic over the opaque topology dict: `topology.py` (typed
  read helpers), `validation.py` (diagnostics; errors block deploy, warnings
  inform, **saves are never rejected**), `plan.py` (topology → `LabPlan`:
  gateway detection, `/30` router links from `10.255.0.0/24`, BFS static
  routes, per-role startup commands as plain iproute2/sysctl), `export/`
  (`LabPlan` → lab-spec JSON, Kathara `lab.conf` + startup files, ContainerLab
  `topo.clab.yml`; ContainerLab uses `iface_base=1`). Plan links carry their
  `connection_id`; `links.py` resolves capture targets against them. Also
  `pcap.py`/`packets.py` (pcap framing, packet summaries), `process_values.py` (what
  Modbus/TCP and IEC-104 packets say, the last value of every point and who set it), `traffic/` (iperf3
  argv incl. paced bursts `-b rate/N -l len` + json-stream parser, `patterns` → flows, incremental flow summaries; `everyday`:
  web/DNS/Modbus requests to the services nodes really run, client end only
  (one `ae3gis-everyday` process in the driver plays every pair),
  paces, seeds, who did not answer; ARCHITECTURE §5.7),
  `telemetry.py` (counters → rates), `monitor.py` (collector sweeps → host
  rates, container groups, aggregates), `selectors.py` (node sets by id /
  type / subnet / role), `link_conditions.py` (a connection's `conditions` → `tc` lines), `generator.py` (parametric benchmark topologies,
  optionally a seeded mix of types/images by weight, or random pools: each
  node draws a type with equal odds, then an image),
  `benchmark.py` (step metrics, stop criteria, adaptive next scale and
  retries, census table, matrix cells, report per kind),
  `environment.py` (run environment + fingerprint), `lesson_update.py` (what a lesson
  changed since a student's copy: text or the lab; putting new text into a copy), `topology_edit.py` (the
  agent's typed edit operations, mirroring the editor's store actions; all or
  nothing; `$N` names what op N made), `agent_views.py` (bounded text views a
  tool hands a model: an outline with ids in `[brackets]`, job/runtime digests),
  `datasets/` (`recipe.expand`: the simple recipe (capture groups, one activity
  timeline of commands / iperf3 / everyday traffic / waits on devices, groups or subnets, each
  after or with the previous one, stopping when it exits, after N s or at the
  end; `{target}` targets (`{to}` still read); custom labels, ssh-reached hosts; older background +
  steps read as a timeline) → staged blocks; `groups`: a group's members (subnets, sites, types, Purdue levels,
  devices; only / except), its capture points (each device, or the group's
  edge; each link once) and its tcpdump filter; a recording's stage timeline, IP →
  node addressing, the activity ledger, labels by tier exact → declared → node →
  rule → the default label, the label higher in the recipe's list winning within
  a tier, a lean packet parse, window/count feature plugins with
  documented columns that flush window by window, NFStream column docs,
  manifest + README).
- `presets/` — shipped topologies as JSON (`name`, `description`, `topology`, optional
  `exercises`, `guide`, `order`), read by `services/presets.py`. Exercises (answers) and
  the guide link only reach staff. Changed an exercise? Prove it on a real lab with
  "Test this exercise"; `tests/test_presets.py` checks what can be checked without one.
- `services/` — orchestration: `accounts` (the admin from the environment,
  staff accounts, classes and student sign-up with a class's join code,
  sessions, temporary passwords, the per-student lab cap), `topologies` (CRUD, `version` bump, optimistic
  concurrency → 409 `version_conflict`; visibility, a student's copy of a
  published topology, its new text and its reset, publishing; ARCHITECTURE §5.10), `deployment` (deploy/destroy as
  **jobs** with steps validate → images → plan → deploy → verify; a provisional
  `engine_state` is saved before the engine runs so failures clean up and leave
  `status=error`; `destroy?save=true` first commits every node to
  `ae3gis.local/snapshot/…` (`domain/saved_state.py`, `Topology.saved_state`) and
  the next deploy resumes nodes from those images, see ARCHITECTURE §5.5a; `destroy?reset=true`
  then starts a student's copy again from its lesson),
  `checkpoints` (named saves of a running lab as files in `data/checkpoints/`; going
  back = the checkpoint becomes the `saved_state` and its devices and links the
  design's, then an ordinary deploy; an image goes when no record names it,
  ARCHITECTURE §5.5b), `jobs` (`JobRunner`: in-process asyncio tasks, one per job
  **subject** — `topology:<id>`, `image:<ref>`, `source:<name>`,
  `registry:<id>`, `capture:<topo>:<node>:<iface>`, `traffic:<topo>`, `monitor:<topo>`,
  `scenario:<topo>`, `background:<topo>`, `dataset:<topo>`, `dataset-build:<rec>`,
  `pulse`, `benchmark` — at a time; steps on the
  job row mirrored to events; per-job log files via `joblogs`; `wait`/`cancel`,
  and `request_stop` for `stoppable` kinds (winds down, keeps output, ends
  `succeeded`); `set_result` → `Job.result`; bulk output in `artifacts`
  (`data/artifacts/<job>/`)), `images` + `sources` (node images built from
  Dockerfiles, see below), `registries` + `dockerhub` (Docker Hub namespaces
  whose standard images join the catalog, see below), `capture` (sidecar job), `monitor` (collector
  helper → `MonitorSession`: CSVs + live sweeps; benchmarks embed one),
  `traffic` (+ `traffic_generators`; flows/patterns through the netns driver),
  `link_conditions` (a running lab's links follow the saved `conditions`: the deploy's
  `links` step and a job after any save that changes them; see ARCHITECTURE §5.7c),
  `netns_driver` (the driver helper: iperf3 runs, readiness pings),
  `terminals` (the shells people have open: kept and read when the WebSocket goes, found
  again by the same user in the same browser, one tab at a time; background programs keep
  their terminal when it is closed; limits as constants; ARCHITECTURE §7.3; what they
  printed: `domain/scrollback.py`),
  `scenario` (classroom step-through: run a step or a stored phase in order via
  `engine.exec_stream`, streaming each command's output; stoppable, one per topology;
  `scenario/run` takes several inline steps under a caller's `tag`, optionally
  `stop_on_failure`: a tutorial's lab setup),
  `background` (commands kept running in nodes until stopped, per-item state and
  output tail on the job; each starts as `env AE3GIS_BG=<job> sh -lc …` so the shell
  itself is marked and leftovers are found and killed (`marked`: by value or
  prefix); stopped in parallel; a tutorial's background traffic),
  `exercises` + `exercise_runs` (goals students meet in their own lab, ARCHITECTURE
  §5.7d: `exercises` = writing them, tries, what a student may see, the class's
  progress; `exercise_runs` = checks, the lab setup, "Try it now" and "Test this
  exercise", in memory and **never jobs**, because students read jobs, logs and
  events), `ai_student` (an AI with a student's view and its own short tool list tries an
  exercise in a scratch copy of the lab, retired from the start so nobody sees it and
  `services.lessons` removes it; its report is `Exercise.ai_try`; in memory, never a job),
  `submissions` (the lab kept at Submit, per try, as files in `data/submissions/`
  with images of its own; `prune` after anything that deletes tries; opening one makes the
  instructor their own topology of it, ARCHITECTURE §5.7d),
  `class_live` (ARCHITECTURE §5.7e: the class at work for its instructor, one reason per
  student why they may need help (`domain/class_live.attention`), messages, a pause that
  freezes the labs (`engine.pause_nodes`), stops exercise clocks (`exercise_tries.pauses`)
  and refuses students' changes (409 `class_paused`), stopping every lab; `/class/now` is
  the student's side, and tells staff who raised a hand),
  `datasets/` (ARCHITECTURE §5.7b: `recording` plays a recipe sent inline, or a
  stored one by id (`stored_recipe`, the agent's way):
  every group's capture points through one helper (`capture`: the netns
  driver's capture mode, a tcpdump per point writing rotating pcap chunks onto
  the data volume itself), blocks in stages (`blocks`: marked commands, loops,
  iperf3 through its own driver, waits, commands on many devices as detached
  execs, ending once no device still runs them (`marked.running_marked`)),
  the activity ledger; it ends at 48 h, a byte budget, or before the
  disk fills; the lab is the recording's
  (`activity.refuse_if_recording` → 409 `recording_active`, its own start 409
  `lab_busy`); `build` runs `worker` (one unit per capture point on a process
  pool, chunks in batches: NFStream + one packet pass → labelled flows, window
  and count features per group, CSV/Parquet, manifest, README; tshark for
  display filters) in a child process; `filters` checks filters (libpcap,
  tshark); `export` streams the bundle zip, whole, one group's or tables only;
  datasets are kept until deleted),
  `pulse` (the live lab view: ONE host-wide collector `--procs` shared by every
  viewer, started with the first WebSocket subscriber and stopped 10 s after the
  last; `domain/pulse.py` turns sweeps into links carrying traffic (+ direction)
  and what was started in each node since the deploy),
  `benchmark` (kinds sweep | adaptive | census | matrix; a step is place →
  reference → deploy → ready → settle → hold → destroy, helpers shared by all
  kinds; a matrix deploys once and runs its cells; see `docs/benchmarks/`); `live` (per-job WebSocket
  fan-out), `activity` (running captures/runs/monitors/scenario and background runs; destroy stops them
  first), `environment` (run
  metadata), `reconcile` (labs on the engine vs DB: tracked / orphan / stale;
  purge by lab hash), `events` (append-only log per topology),
  `backups` (gzipped copies of the database in `data/backups/`: before a migration
  (`main.create_app`) and daily, newest `AE3GIS_BACKUP_KEEP` of each kind;
  `scripts/backup.py` lists, makes and restores them; Docker images are not in them),
  `agent/` (see The agent below), `api_tokens` (staff tokens for external agents:
  a `sessions` row with `purpose` `api`).
- `db/` — SQLAlchemy models (`Topology`, `Job`, `Event`, `Registry`, `User`,
  `UserSession`, `AppSetting`, `AgentChat`, `AgentMessage`, `Exercise`, `ExerciseTry`) and **Alembic**
  migrations run at startup (`db/migrations`). Add a migration for any schema
  change; `0001` is a baseline that tolerates pre-migration databases.
- `engine/` — the seam. `DeploymentEngine` takes a `LabPlan` and returns an
  `EngineState` (`lab_name`, `lab_hash`, `user_prefix`, node→machine map)
  stored in `Topology.engine_state`. `engine/kathara` deploys through the
  Kathara API but **observes through Docker labels** (`app=kathara`,
  `lab_hash`, `name`) so lookups don't depend on Kathara's per-user prefix.
  `engine/fake.py` is the in-memory engine for tests; `engine/demo/` (ARCHITECTURE
  §7.4) builds on it for `AE3GIS_ENGINE=fake` and the demo: devices one can type in,
  where ping, routes, files, web servers, captures and exercise checks follow from the
  lab's plan (`net`, `node`, `shell`, `commands`, `terminal`, `frames`). A program it
  lacks says so. `services/demo.py` fills the demo's class (`AE3GIS_DEMO`).

**Runtime invariants worth knowing.** Kathara derives its per-user prefix from
the backend's *hostname*; compose pins `hostname: ae3gis-backend` so labs stay
visible across container recreation. Lab names depend only on the topology id
(`ae3gis_<id[:12]>`), never the display name. Status polling is one
`GET /runtime` call (status + active job + nodes). `persistencePaths` and
`config` are stored but not applied by the Kathara engine (validation warns).
Node boot commands go in `/ae3gis-init.sh`, run by the machine's Kathara
`.startup` file (not an `exec` meta: Kathara logs those with `&>>`, which
BusyBox ash rejects) through bash, or the image's catalog `shell`. The engine
makes Kathara check images locally only (`_local_image_checks`): its
per-deploy registry lookup costs ~15 s per `ae3gis.local/…` image on Docker's
containerd image store, and the deploy's `images` step has already ensured them.

### The agent (`services/agent/`, ARCHITECTURE §5.11)
One curated tool layer, two transports. `tools/` (~35 tools, datasets'
draft/record/report and exercises' read/draft/test (a draft only ever lands in the
author's form) among them: an async handler
over a pydantic input, a `tier` tutor|full|admin, a `risk` read|write|risky, a
`surface` all|app) calls the services and the plain checks in `api/access.py`,
never its own permission logic; `tools_for(identity, mode)` is the caller's
sorted list. `mcp.py` serves them at `/api/v1/mcp` (official `mcp` SDK,
stateless JSON; Bearer = the caller; mounted in `main.create_app`, its session
manager in the lifespan). `runner.py` is the in-app run: a stoppable job (kind
`agent`, subject `agent:<chat>`) looping model → tools; risky calls wait for the
owner's approval (`decide`), deletes always ask; a message during a run steers it;
every call gets a result row. `llm/` providers behind a neutral transcript:
`anthropic` (official SDK; default `claude-opus-5-5`, adaptive thinking, caching,
eager tool input, refusal fallbacks; turns replayed from `provider_raw`
unchanged), `openai_compat` (Ollama/vLLM/LM Studio; trims old tool output),
`fake` (scripted for tests; plays add/deploy/destroy demos for UI work).
`explain.py` (`POST /agent/explain`) explains one tutorial command in a single
call, no tools, no chat, nothing stored. `prompts.py` keeps the system prompt
byte-stable; context goes in the user's message. `access.py`: mode `full` for staff, `tutor` for a student whose class has
`tutor_enabled`; a chat is read by its owner, their instructor and admins, driven
by its owner. Settings `AE3GIS_AGENT_*` (`provider` off by default, `model`,
`tutor_model`, `base_url`, `api_key`, `effort`, step/time caps). Tests drive it with
`FakeProvider.script` (`tests/test_agent_*.py`, `tests/agent_helpers.py`).

### Deployment engine (the key seam)
`backend/engine/base.py` defines `DeploymentEngine` (deploy/destroy/status/
resolve_container/node_logs/list_labs/purge/images_present/pull_image/
inspect_images/build_support/build_image, plus node_interfaces/start_sidecar/
list_sidecars/remove_sidecars/node_runtime_info/environment for captures, and
start_helper/node_pids/list_containers for monitors, traffic and benchmarks,
exec_detached/data_mount for dataset recordings (a command in many nodes with
nothing attached; the backend's data volume, mounted writable into a helper),
snapshot_nodes/snapshot_refs/tag_images/remove_images for saved lab state, checkpoints and
submitted labs;
`engine/docker_volumes.py` puts a node's volumes, e.g. its databases, in the image).
Routers never
import an engine; services get it from `app.state`. Re-homing a deferred
feature (exec/script runner, packet capture, telemetry) = extend this
interface. Kathara's own `exec`/stats filter by its hostname-derived user
prefix, so new engine methods resolve containers by Docker labels (like
`resolve_container`) and call the Docker SDK directly. Lookups use Docker's
container *summaries* (one call for any number of containers); full inspects
only where needed, in parallel — at a few hundred nodes per-container calls
would slow every poll and load the daemon being measured.

- `engine/terminal.py` — the engine's `open_shell`: `docker exec -it` behind a PTY (no
  sudo, no thread). What runs in the node is a *keeper* that starts the shell and stays
  while any program still uses the terminal, since Docker closes it with that process.
- `engine/docker_sidecar.py` — every long-lived stream pump runs on its own
  thread (`in_own_thread`), never `asyncio.to_thread`: the default executor is
  ~12 threads shared app-wide, and 50 long reads starved the backend (verified).
  Sidecars (containers in a node's netns,
  `network_mode=container:`) and **helpers** (`HelperSpec`: no network, host
  namespaces as asked, spec files written in before start): log driver `none`,
  attached **before** start, labelled `ae3gis.sidecar/owner/lab_hash/node/job/purpose`
  (never `app=kathara`). Helpers: the monitor's collector (`ae3gis-collect`:
  host PID + cgroup namespaces, cgroupfs read-only; reads /proc and cgroups,
  never the Docker API) and the traffic driver (`ae3gis-netns`: host PID +
  `CAP_SYS_ADMIN` + `CAP_SYS_PTRACE`, and `CAP_NET_ADMIN` for link conditions' `tc`; runs start processes through `nsenter`
  (posix_spawn, ~2000/s), probes with `setns` in a fork; not privileged;
  `AE3GIS_DRIVER_SECURITY_OPT` for AppArmor/SELinux hosts; in `capture` mode a
  tcpdump per dataset capture point writes rotating pcap chunks onto the data
  volume, `HelperSpec.volumes`). The tools image is
  `ae3gis.local/nettools` (`backend/tools/nettools/`, catalog `tools` map;
  rebuilt when stale before a tool job). `engine/fake_helpers.py` simulates
  them (its capture helper writes real chunks).
- `engine/docker_build.py` — `docker buildx build --load` (BuildKit) as a
  cancellable subprocess; the backend image ships `docker-buildx-plugin` + `git`.

### Node catalog (single source of truth)
`backend/catalog/node_types.json` (schema v2, validated by `catalog/models.py`
and served typed at `GET /api/v1/catalog`) defines ordered `categories`, image
`sources`, `images` (display name, `stability` stable|experimental|hidden,
`source` registry|build, optional `platforms`, `env` set on every node of the
image, `ownBridge` for images that bridge their own ports, e.g. Open vSwitch,
whose switches AE3GIS then only addresses, `shell` for images without bash,
e.g. `httpd:alpine` → `/bin/sh`) and every node type: `role`
(router|switch|host), `defaultImage`, `images` (its **variants**), `color`,
`label`, `icon`, `category`, optional `webUiPort`/`purdueLevel`. **Images live
here as data, never hardcoded in source.** The frontend consumes it via
`src/catalog/` (colors, labels, icons via `catalog/icons/`, layout rank via
`rankFor`, roles via `roleFor`, Purdue level via `purdueLevelFor`, and the one
category → type → variant grouping in `catalog/tree.ts`). `role` drives how the
engine configures a node; unknown types default to `host`. Adding a node type is
a single `node_types.json` edit (the palette, add menus, inspector type picker
and Purdue view all read the catalog). A container with no `image` follows its
type's default.

The catalog *in effect* is that file merged with the images loaded from Docker
Hub registries (`catalog/registry.py`, installed process-wide with
`catalog.set_registry_overlay`, rebuilt from the DB at startup and after every
registry add/remove/sync). All the catalog readers see the merge;
`builtin_model()` does not (benchmark censuses use it). Registry images carry
`source.registry`, types they define `origin`.

### Node images from Docker Hub registries
A registry is a Docker Hub namespace the user adds (by URL, `registries` table,
per instance, never in git). Images follow **`docs/image-standard.md`**: the
repo's short description starts with `[ae3gis]` (other repos are never
inspected) and the image carries `io.ae3gis.schema` + `io.ae3gis.type` labels
(parsed by `domain/image_labels.py`; a built-in type id joins that type as a
variant, a new id defines a type from its `io.ae3gis.default` image's
`io.ae3gis.type.*` labels; an `io.ae3gis.default` image of a built-in type
becomes that type's default while its registry is added, first namespace
wins; `shell`/`own-bridge` as in the catalog). A sync job
(`list → inspect → apply`) lists repos/tags through the Hub API (free), reads
labels through the registry (one Docker Hub pull per image: anonymous limit
100/h per IP), reuses labels while a tag's digest is unchanged, and stops while
`AE3GIS_REGISTRY_PULL_RESERVE` pulls are left (the rest are `pending`).
`AE3GIS_DEFAULT_REGISTRIES` (comma-separated; compose default `tollan`) adds
those namespaces at startup when missing; syncing stays explicit otherwise. The
registry's snapshot is stored and merged without network; rejected images keep
their reasons for the UI. Deploys pull an image not published for the host's
platform as amd64 (`pull_image(platform=)`) with a `deploy.images_emulated`
warning. Tests use `tests/hubfake.py` (an in-memory Hub behind an httpx
`MockTransport`).

### Node images built from Dockerfiles
Images with a `build` source (refs under `ae3gis.local/`, which fails closed
rather than pulling from Docker Hub) are built by AE3GIS from a Dockerfile in a
catalog `source`: a git repo cloned into `data/sources/<name>` on first use and
refreshed by an explicit sync job (`AE3GIS_SOURCE_OVERRIDES` maps a source to a
local checkout). Builds are jobs (`source → snapshot → build → verify`), deduped
per image, limited by `AE3GIS_MAX_CONCURRENT_BUILDS`. Each image carries a
fingerprint label (sha256 of its build context + Dockerfile path + args,
`domain/images.py`); status = that label vs the current source (ready / stale /
missing / building / failed / unmanaged / unavailable), computed on demand,
never at startup. A deploy's `images` step builds missing images (joining
running builds) and deploys stale ones with a `deploy.images_stale` warning.
Kathara runs each image's own `CMD`; AE3GIS addressing follows from
`/ae3gis-init.sh` (log: `/var/log/ae3gis-init.log`).

### Data model — the frontend is decoupled from the backend schema
There is **no shared topology schema**. The backend persists and serves topology
`data` as **opaque JSON** (`schemas.py` types only the API envelope:
`TopologyCreate/Update/Record/Summary`, all with `data: dict`); it does NOT model
the internal shape and never strips unknown fields. The frontend owns its own view
of that data in `frontend/src/types/topology.ts` (with an index signature so
unknown backend fields round-trip). Either side can add/rename/drop fields with no
change to the other. The deployment engine reads the fields it needs defensively.
The only cross-tier contracts are the API envelope and the catalog. Do not
reintroduce a Pydantic mirror of the topology.

**DB:** SQLite via Alembic. `Topology.data` (JSON) holds the topology,
`Topology.engine_state` the engine's bookkeeping, `Topology.version` the
revision, `Topology.saved_state` the per-node snapshot images of a "save &
destroy" (filesystem, Docker volumes + iptables and nft rules; never processes or hand-typed `ip` state), and the
account columns `owner_id` (the owning user; NULL only with accounts off),
`published`, `source_id`/`source_version`/`source_fingerprint` (a student's copy, and what its lesson was then), `submission_of` (a
submitted lab its instructor opened: the try); `User.role`,
`class_id`, `env_managed`, `must_change_password`, `help_at`, `tutorial`, and `Class` (a staff
member's join code, sign-up switch and `paused_at`) with its `ClassMessage`s. Status lifecycle: `idle → deploying → deployed → destroying → idle`,
any failure → `error` (destroy from `error` cleans up). `jobs` and `events`
tables record every long operation. Exercises are the one thing about a topology
that is **not** in its JSON: students can read that, and an exercise holds the
answers (`exercises`, `exercise_tries`; `exercises.per_student`: values each student has
their own of, filled in by `services.exercises.theirs`, a try keeping those it began with; a student's view (`ExerciseView`) never carries a check, an
accepted answer or an unopened hint).

### Frontend (`frontend/src`, feature-based)
- **Design system.** Tailwind v4 + Radix primitives in `ui/` (Button, Dialog,
  Sheet, menus, Select/Combobox, Tabs, Resizable…). Colors are semantic tokens,
  one file per theme in `styles/themes/` (`[data-theme='<id>']`, no `:root`
  qualifier so any element can wear a theme; shared non-color tokens — fonts,
  radii, glow — in `base.css`), mapped to utilities via `@theme inline` in
  `styles/index.css`. Themes: Light, Stone (warm-gray light, low glare), Dusk (mid-tone slate), Dark, Neon (cyan glow, monospace, square,
  scanlines), Hacknet (VT323 + Press Start 2P, Share Tech Mono terminal, phosphor green, CRT, shell-prompt
  chrome, deploy trace, target-locked nodes), named in `app/themes.ts` (id,
  label, light/dark `scheme`, optional `effects` for what CSS can't do, e.g.
  Hacknet's node decrypt; components read `effectsFor()`, never a theme id);
  `<html data-theme data-scheme>` (the `dark:` variant follows the scheme). Device **icon styles** (Classic, Netmap, Line) are a separate
  registry in `catalog/icons/registry.ts`, chosen independently; a style also
  sets the Lucide stroke width (`LucideProvider`). Both are picked in
  `shell/AppearanceMenu` and ⌘K. Themes restyle components through no-op hook
  classes and attributes (`ae-*`, `data-variant`, `data-deploy-status`,
  `data-node-type`…, listed in `themes/base.css`); those flourishes follow
  `<html>`'s theme only. Never hardcode colors; catalog colors are only used
  as device accents. No CSS filters or per-node continuous animation on canvas
  nodes/edges (zoom re-rasterizes them; a few selected/attacker nodes are fine).
  **An edge is solid; dashes (moving) mean it carries traffic right now** and
  nothing else (two thin lines when it flows both ways), so edge variants differ by colour and width only; a busy node
  gets a steady ring, never a pulse. `styles/reactflow.css`
  themes React Flow through its `--xy-*` variables. A DEV-only `/_gallery` route
  shows every primitive, and each theme side by side.
- **State.** One Zustand store (`store/index.ts`) composed of slices
  (`store/slices/`): `topology` (data + `dirty`, all mutations; id-based actions
  like `updateContainer`, `addConnection`, `deleteItems`, `moveNodes`,
  `applyLayout`), `document` (backend id, deploy status, **runtime container
  status lives here, never in the saved data**, `busy`), `view` (selection,
  `expanded`, theme, icon style, tool, panels, zoom, collapsed palette categories,
  the library's grid/list layout and sort),
  `dock` (typed dock tabs: terminal | capture | traffic | monitor | scenario | webui | dataset;
  `openTerminal` wraps it), `auth` (accounts on/off, sign-up open, the signed-in
  user, status; flows in `features/auth/actions.ts`, the token per tab in
  `api/session.ts`; `document` also holds the record's owner / published /
  source / `lessonUpdate`), `tutorial` (Tutorials section open, open tabs, Edit
  toggles, steps run this session and each cell's status, which terminals are
  busy, which notes and steps the instructor just rewrote; not saved, not undoable, but
  `useTutorialProgress` keeps tabs and results over a reload), `pulse` (the live lab view: `linkTraffic`,
  `nodeProcesses`, fed by `features/pulse/pulse.ts` while the Tutorials,
  Datasets or Exercises panel is open on a deployed lab), `dataset` (the Datasets section open,
  its recipe tabs), `exercise` (the Exercises section open, the open topology's
  exercises as the server last said, the one being written; Tutorials, Datasets and
  Exercises share the right column, one at a time),
  `agent` (the agent panel open, its chat, the editor
  lock `agentLock`; chats and live runs are `features/agent/agentStore.ts`'s own
  store), `activity` (running
  captures/traffic runs/monitors from `/runtime`), `catalog`,
  `images` (GET /images report, kept fresh by the
  `features/images/imagePolling` singleton).
  Undo/redo via zundo (`undo()`/`redo()` in `store/index.ts`; only `topology` is
  tracked; load/new reset history). UI prefs persist to `localStorage`
  (`ae3gis.ui`). `normalizeTopology()` (`store/normalize.ts`) runs on every
  load/import: fills connection ids and node positions so old JSON keeps working;
  a load that had to fill connection ids starts dirty (deployed links are
  addressed by id).
- **Routing.** react-router: `/login` (sign in / join class), then behind the
  `app/RequireAuth` layout route `/` (library), `/t/draft`,
  `/t/:id`, `/t/:id/site/:siteId`, `/t/:id/site/:siteId/subnet/:subnetId`. The
  URL is the single source of truth for the drill-down **scope**
  (`lib/topology.ts: Scope`), and for the library's view
  (`?s=running|mine|lessons|students|staff|presets&u=<student or staff>&lesson=&i=<instructor>&q=&running=1`,
  `features/library/useLibraryParams`). `RequireAuth` asks `/health` + `/auth/me` who the
  tab is, shows `features/auth/ChoosePasswordScreen` while the user still has a
  temporary password, and only then starts the image refresher. A student opening a
  published topology's URL is moved to their copy.
- **Permissions.** Components check a capability from `lib/permissions.ts`
  (`useCan('authorTutorials' | 'manageImages' | 'publish' | 'generateDatasets' | …)`), never a role.
  An admin (and accounts-off) has all; an instructor authoring, publishing,
  their class and image builds (not `manageRegistries`, `manageHost`,
  `manageUsers`); students none: no tutorial or scenario authoring
  (`ScenarioForm readOnly`), image management, labs dialog, class or
  publishing. The backend enforces the rest.
- **Canvas** (`canvas/`). One `TopologyCanvas` for every level. `projection.ts`
  is a pure function `project({topology, scope, expanded, containerStatus,
  selection}) → {nodes, edges}`: it renders the children of the scope, draws
  ids in `expanded` as group nodes with their children inside (so 1/2/3 visible
  levels come from the same data), re-targets inter-subnet/site edges to the
  gateway routers when both ends are expanded, and keeps stable edge ids from
  `Connection.id`. Positions are stored per entity (`position` on site/subnet/
  container; container positions are subnet-relative). Edges are *floating*
  (`edges/geometry.ts`), node cards are catalog-driven (`nodes/DeviceNode.tsx`).
  Interactions: `interactions/useCanvasHotkeys.ts`, DnD payload in
  `interactions/dnd.ts`, context menu in `CanvasContextMenu.tsx`. Auto-layout
  (`layout/`, toolbar Layout menu / `L`): Tree, Circle, Grid, Purdue
  (`layout/purdue.ts`: at site scope subnets one row per Purdue level, from
  `Subnet.purdueLevel` else inferred in `lib/purdue.ts`; inside a subnet,
  devices in level rows, bridging devices on the edge facing their neighbour,
  the switch on the edge bordering the next zone (IT bottom, OT top); root
  falls back to Tree). A device's level is its image's
  (`io.ae3gis.purdue-level`, `ImageSpec.purdueLevel`), else its type's, else
  its subnet's. LAN-view guests (leg-attached devices) sit on their home
  subnet's side.
- **Shell** (`shell/`): TopBar, Sidebar (Palette with drag-and-drop, Explorer
  tree), Inspector (context-sensitive forms that commit on blur), Dock
  (`features/dock`: terminal / capture / traffic / monitor / scenario tabs, bodies
  lazy-loaded and kept mounted), StatusBar, CommandPalette (⌘K),
  Breadcrumb. The right column stacks the Tutorials section (when open) over the
  Inspector. Terminal sessions (xterm + exec WebSocket) live in
  `features/terminal/sessions.ts`, outside React: the dock view only attaches
  them. The shell is the backend's (`services/terminals`): after a page load
  `features/terminal/restore.ts` opens those this browser still has; closing the dock
  tab ends one (`disposeAllSessions` before `closeAllDockTabs` only lets go). Keys in a
  terminal: `lib/keyboard.ts` (⌘K/S/B/I on a Mac, Ctrl+Shift+E leaves it for the dock's
  tab list). A panel whose clicks mustn't hand plain keys to the canvas carries
  `data-own-keys`; bash prompts show the device's name (`AE3GIS_DEVICE`). `features/topology/AddEntityProvider` owns every "add…" dialog so
  toolbar, palette, menus and drops share one flow. Deployment actions are plain
  functions in `features/deployment/actions.ts`; status polling is a singleton.
  Link conditions (`lib/linkConditions.ts`: presets, labels; the inspector's
  Conditions section, and the link's context menu, whose "Custom…" opens it): stored on `Connection.conditions`; on a deployed lab
  `features/deployment/linkSync.ts` sends each change (undo too) at once, leaving
  other edits unsaved. The canvas shows them in the link's label only.
  Images: `features/images` (ImagesSheet: sources on the left from
  `sources.ts` (all, each Docker Hub registry, each build source, public), the
  selected one's header (`RegistryHeader`, build source + host) and images on
  the right; variant `ImagePicker`, status line, `RequiredImagesBanner` over
  the canvas, build/sync/cancel actions);
  `features/jobs/JobLog` follows any job's log; the TopBar status badge opens
  `JobDetailsPopover` (steps + deploy/build logs; after a reload, the last one from
  `GET …/jobs?kind=`). Checkpoints: `CheckpointsButton`
  beside Destroy + `deployment/checkpoints.ts`.
  Capture: `features/capture` (StartCaptureDialog from edge/device menus and the
  inspector, CaptureView = live windowed packet table over the capture
  WebSocket, a Values tab where the link speaks Modbus or IEC-104, commands in red, pcap download, "Open in Wireshark" curl commands). Traffic:
  `features/traffic` (explicit flows saved in `topology.traffic.flows`, or a
  pattern: clients → servers / mesh, or everyday traffic, which has a table of
  pairs instead of charts; live totals and per-flow charts via
  `ui/charts/TimeSeriesChart` on uPlot with `--chart-N` tokens, run summary +
  environment). Monitor: `features/monitor` (one click records every device,
  nothing to pick up front; the view pins devices (picker, canvas selection,
  table, or a device's "Monitor…", which joins the running monitor) or groups
  them by subnet / type, the machine & overhead charts folded below; history
  from `/samples`, then live sweeps; over 50 devices a sweep carries the
  busiest + the viewer's pins). Scenario runner:
  `features/scenario` (author phases/steps with a node picker + command field,
  undo-tracked; Run step / Run phase buttons, deploy-gated; live per-step output
  over the scenario WS, mirroring the traffic panel). Tutorials:
  `features/tutorials` (Jupyter-like notebooks in `topology.tutorials`: Markdown
  notes via `react-markdown` (no raw HTML) + command cells; Run / Next step types
  the command into the node's normal terminal session, so later steps run inside
  what earlier ones started, e.g. an ssh; step-by-step only; deploy-gated, no
  save needed; More → Tutorials… / ⌘K. The shells print OSC 133 prompt markers
  (`engine/terminal.py`), so a cell shows running (Stop = Ctrl-C) / ✓ / `exit N`,
  or just "sent" when the shell can't tell (typed into an ssh, no markers).
  A cell's `explanation` (Markdown) opens under it from one icon beside Run: a hint
  where there is one, the AI's mark where the caller can get one (an author in edit
  mode, who also edits it there; a student with the tutor, whose text stays in the
  `tutorial` slice), else none. It is removed with the command it explains. A student
  with the tutor can also ask questions there (`AskTutor`): an ordinary tutor chat
  shown in place (`stepChats`), the step sent as `context.step`.
  While the panel is open the canvas shows the lab live (`features/pulse`):
  links dashed and moving only with traffic, busy devices ringed in their
  tutorial colour (`tutorials/colors.ts`: one `--chart-N` per node, shared with
  its cells) with a chip naming what runs, dots on collapsed subnet/site cards.
  `tutorial.setup` (`tutorials/setup/`): steps run headless by "Configure lab"
  (one tagged scenario run) and background traffic rows (from nodes → to nodes;
  a command with `{to}` = each destination's IP, everyday traffic, or iperf3) behind one switch;
  state is read back from tagged runs + `/runtime` (`deployed_at`, activity),
  never kept in the browser). Exercises: `features/exercises` (ARCHITECTURE
  §6.9; `useExercises` keeps them current, `model.ts` is the pure part):
  Start, goals, Check my work, Submit, a clock; `useLessonStart` opens what a
  lesson has when it opens; the author's form, the class's progress and the AI student's report (`aiTry.ts`); `takeAgentDraft` puts an
  exercise the agent drafted into the form, unsaved, never over what it didn't know of. Benchmarks
  have no UI on main: run and read them headless (`./bench.sh`).
  Datasets: `features/datasets` (ARCHITECTURE §6.8; staff): recipes in
  `topology.datasets`, stored as the API's `DatasetRecipe` (undoable,
  `editDatasetRecipe`; "datasets" in the UI), as numbered cards with a line
  each on what they are for and empty states that act (`cards/`: Capture groups (inline
  expanding; members by search, canvas selection or the canvas menu's "Add to
  capture group", every device / group boundary, protocol and port chips,
  the rest under "More options"; the open (or hovered) group spotlighted on
  the canvas: `activeGroupId` / `previewGroupId` + `project({marks,
  markLinks})`, "Show on canvas") · Activity (one timeline, each item in words
  (`model.activityTimings`), a bar opens its item; what: run on, command,
  `{target}` targets; when: repeat, start, stop; label) · Labeling (the labels
  inline, rules, everything else) · Recordings); field help in tooltips (`FieldLabel`), one
  `TargetPicker` for devices / groups / subnets, `groups.ts` mirroring the
  backend's member, capture-point and target rules, `LabelPicker` creating
  labels inline, a footer with the preflight, Options and Record;
  `RecordingView` (dock) follows a recording per group, then its build (label
  breakdowns and downloads per group, Download all / Tables only, Rebuild with
  display filters).
  Agent: `features/agent` (ARCHITECTURE §6.7): `AgentFrame` (in `RequireAuth`)
  puts the panel right of every page (⌘J, top bars, ⌘K); `stream.ts` follows a
  run's WebSocket outside React; `uiActions.ts` carries out its browser actions.
  While a run works in the open topology the editor is read-only: `store/index.ts`
  wraps every topology mutation and undo/redo in one guard (`editorLocked`,
  `asAgent` for the agent's own actions). The agent's edits arrive as one undo
  step each (`applyRemoteTopology` via `refreshFromServer`, never over unsaved
  edits; status polling does the same on a newer version). On someone else's
  topology (staff on a student's) the panel also lists its owner's chats there,
  read-only (`useOwnerChats`, the History "alice's" tab; a student's topology card
  shows the count). Finished tool steps fold into one row (`chatRows.ts`).
  `ui/MultiSelect` picks node sets. `features/runs/RunsSheet` lists monitors,
  captures and runs.
  Library (`app/routes/LibraryRoute`, `features/library`): a rail of sections
  (Running · My topologies · Lessons · Students · Staff · Presets for an admin,
  the same without Staff for an instructor; Lessons · My topologies · Presets
  for a student; `model.ts` builds them, pure
  and tested), each with search, sort, running-only and grid/list; "New
  topology" also starts from a preset or an import.
  Accounts: `app/routes/LoginRoute` (sign in / join class), `shell/UserMenu`
  (who, role, change password, sign out), `features/class` (the library's
  Students section, staff: `ClassBar` in its header (the join code, and a
  popover for sign-up, a new code and the tutor), a table of
  students (an admin: every class, an Instructor column, a class filter), each
  student's page with their topologies and labs; `useClass` polls while it is
  open), `features/staff` (admin: the Staff section, add with a temporary
  password, role, reset, remove handing the work on; a page per staff member),
  `features/class/live` (the Students section's Live tab: the class at work, messages,
  pause, stop labs), `features/class/now` (a student's side on every page: messages, feedback on their work, the
  pause, "Ask for help", who is in their lab; staff: raised hands; ARCHITECTURE §6.10), `features/topology/SourceBanner`
  (a copy whose lesson changed: "Show the new text" under a running lab (`takeText` in the
  store), or the new version in one dialog; closed ones in `closedUpdates.ts`; whose topology
  staff are viewing).
  The canvas badges captured links / busy nodes from the `activity` slice via
  `project({… activity})`.
- **Data model** (`types/topology.ts`) is frontend-owned; keep the index
  signatures so unknown backend fields round-trip. All REST/WS calls go through
  `api/client.ts`.
- **Tests:** vitest + Testing Library (`src/test/setup.ts` mocks ResizeObserver
  etc. for React Flow). Pure logic (store, projection, layout, validation) has
  unit tests; add one when touching `projection.ts` or a slice.

### API surface (`/api/v1`, see `backend/openapi.json`)
- `auth` — `login`, `signup` (join code), `logout`, `me`, `password`,
  `webui-cookie`; `class` (staff: the caller's class) — sign-up + join code,
  `students` (an admin: every student), `students/{id}/reset-password`,
  `DELETE students/{id}`; `class/live[?instructor=]` (GET, `/pause`, `/stop-labs`, `/messages`,
  `/help/{user}`), `class/now` (a student: GET, `/help`, `/tutorial`, `/feedback`); `users` (admin) — staff list, create (temporary
  password), `PATCH {id}` role, `{id}/reset-password`, `DELETE {id}?transfer_to=`.
- `topologies` — CRUD (+`version`), `import-json`, `validate` (body or stored),
  `plan`, `export?format=labspec|kathara|containerlab`, `runtime`, `events`,
  `context` (everything in one call: record, diagnostics, plan, runtime, events);
  `{id}/copy` (a student's copy of a published topology, else a duplicate),
  `PUT {id}/lesson-text` (copy ← its source's new text, lab and design kept), `{id}/reset`
  (copy ← its source's latest), `PUT {id}/published`. Summaries carry
  `owner`, `published`, `source_id`, `update` (+ `update_available`), `submission`, and for staff a lesson's
  `results` (handed in, answers to read).
- `topologies/{id}/deploy|destroy[?save=true|?reset=true]` → 202 with a job;
  `DELETE topologies/{id}/saved-state`;
  `topologies/{id}/checkpoints` (GET, POST `{name}` → 202 + a job), `…/{cid}/restore[?save=true]`
  (202 + a job), `DELETE …/{cid}`; `jobs/{id}`,
  `jobs/{id}/log?offset=`, `jobs/{id}/cancel`, `jobs/{id}/stop`,
  `jobs/{id}/artifacts[/{name}]`; `topologies/{id}/jobs`, `topologies/{id}/interfaces`;
  `PUT topologies/{id}/link-conditions` (saves just those, applied live; failures in
  `/runtime`'s `link_errors`); WebSocket `topologies/ws/{id}/exec/{container}?browser=`
  (a shell found again, or a new one), `topologies/{id}/terminals?browser=` (the shells this
  browser still has there).
- `topologies/{id}/captures`, `captures/{id}`, `captures/{id}/pcap?follow=`
  (whole-record pcap, live for `curl … | wireshark -k -i -`), `captures/{id}/packets`;
  `topologies/{id}/traffic/runs` (flows, patterns and/or everyday), `traffic/runs/{id}[/samples|/export]`;
  `topologies/{id}/monitors`, `monitors/{id}[/samples|/export]`;
  `topologies/{id}/scenario/steps/run`, `…/scenario/run` (several inline steps, `tag`,
  `stop_on_failure`) and `…/scenario/phases/{phaseId}/run` (202 + a
  run job), `scenario/runs/{id}[/samples|/export]`;
  `topologies/{id}/background/runs` (202 + a run of commands kept running; stop via
  `jobs/{id}/stop`), `background/runs/{id}`;
  `topologies/{id}/exercises` (list; POST: staff, own topology), `…/{eid}` (a try as
  its student sees it; `busy` while something runs: poll), `…/{eid}/start|check|submit` (submit looks at the lab once more; `anyway`),
  `…/{eid}/goals/{gid}/answer|hint`; `exercises/{eid}` (GET/PUT/DELETE, the author's),
  `…/progress` (the class), `…/progress/{user}[/goals/{gid}]` (clear; met + comment),
  `…/progress/{user}/tries/{n}/lab` (the submitted lab as a topology of the caller's own),
  `…/ai-try` (POST: an AI student tries it; GET: its state or last report; `/stop`);
  `topologies/{id}/exercise-check` (one goal now), `…/exercise-test` (solutions, then checks);
  `topologies/{id}/webui/{node}/{path}` (GET/POST: relay a node's own web UI, §ARCHITECTURE 5.9);
  WebSockets `topologies/ws/{id}/captures/{job}`, `…/traffic/{job}`,
  `…/monitors/{job}`, `…/scenario/{job}` and `topologies/ws/{id}/pulse` (the live lab
  view, no job id) (under the WS prefix so nginx/vite upgrade them; handlers
  race every wait against client disconnect, see `api/live_ws.py`).
- `topologies/{id}/datasets/recordings` (202 + a recording; staff), `…/datasets/filters/check`
  (a group's filter compiled and checked), `datasets/recordings/{id}`
  (GET/DELETE), `…/builds` (202 + a rebuild), `datasets/builds/{id}[/download?pcaps=&group=&tables_only=]`
  (the bundle, streamed), WebSocket `topologies/ws/{id}/datasets/{job}` (a recording or a build).
- `topologies/generate` (a parametric topology), `benchmarks` (202 + a
  sweep, climb, census or matrix job), `benchmarks/{id}[/report.md|/export]`;
  headless via `./bench.sh` (`backend/scripts/bench_suite.py`: a suite from
  `backend/benchmarks/suites/` per host, Docker restarted between benchmarks,
  results in `backend/benchmark-results/<host>/`) or `backend/scripts/bench.py`
  (one spec from `backend/benchmarks/specs/<category>/`), with
  `docker-compose.bench.yml` (no `--reload`: a reload kills a benchmark).
- `images?topology_id=` (build support, sources, registries, per-image status),
  `images/builds` (202 + build jobs), `sources/{name}/sync` (202 + a job).
- `registries` — list, add `{url}` (201, starts a sync), `{id}/sync` (202 + a
  job), `DELETE {id}` (409 `registry_busy` while syncing).
- `system` — `health`, `labs` (reconcile report), `environment`, `reconcile`,
  `labs/{hash}/purge`.
- `catalog`; `presets` (list, one, `{id}/load`; for staff with its exercises).
- `agent` — `status`, `chats` (`?topology_id=`, staff `?owner=<student>`),
  `chats/{id}` (GET/PATCH title, auto_approve/DELETE), `chats/{id}/messages`
  (202 + a run, or `queued` into the running one), `chats/{id}/approvals/{call}`;
  `explain` (a tutorial command → Markdown);
  WebSocket `agent/ws/{chat}/{job}` (own nginx/vite proxy rules); stop via
  `jobs/{id}/stop`. `auth/tokens` (staff API tokens). `/api/v1/mcp` (MCP, outside
  the OpenAPI document).

## Auth
**Accounts are opt-in, and off by default.** With no `AE3GIS_ADMIN_PASSWORD` /
`AE3GIS_ADMIN_TOKEN` (or the older `AE3GIS_INSTRUCTOR_*` names, still honoured)
set (the compose default) the API is open, there is no login page, and every
caller is an admin (`services.accounts.OPEN_ADMIN`) — fine for a local lab,
unsafe on a reachable host. `start.sh` warns.

**Accounts on** (`AE3GIS_ADMIN_PASSWORD`): roles `admin` ⊃ `instructor` ⊃
`student` (`users.role`). One admin comes from the environment (`env_managed`;
`AE3GIS_ADMIN_USERNAME`, default `admin`, else the existing row's name; synced at
every start by `bootstrap_admin`, which also gives it the topologies without an
owner and any student without a class). Admins create the other staff
(`/api/v1/users`: create with a temporary password, role, reset, delete with
`transfer_to`: topologies and students move, nothing is destroyed; not yourself,
not the environment's admin, never the last admin). Every staff member has one
class (`classes`: unique join code, sign-up switch; `users.class_id` for a
student); students sign up into the class whose code they type (bad codes go
through the `LoginLimiter`). A temporary password (`must_change_password`: new
account, any reset) must be replaced before anything else: `current_identity`
returns 403 `password_change_required` outside `/auth/*`, WebSockets close 4003.
Failed sign-ins are counted per username and address, behind nginx the one it saw
(`AE3GIS_PROXY_HOPS`, set by the production compose only: elsewhere the backend's port
is open and nobody's header is believed).
scrypt passwords (`domain/passwords.py`, stdlib), opaque session tokens stored
as sha256 (`sessions`). A request authenticates with `Authorization: Bearer`,
`?token=` on GET and WebSockets only, or the web-UI cookie on the relay only
(`auth.py`). `AE3GIS_ADMIN_TOKEN` is a static admin bearer for scripts (alone,
it is also the password).

Access (`api/access.py`): every topology has an owner (`owner_id`; NULL only
with accounts off). *Own* (everything but view, WebSockets included) = the
owner, the staff member whose class the owner (a student) is in, or any admin;
*view* (record, export, copy) = own, or a student whose instructor published it.
Staff topologies are private to their owner and the admins. Others' topologies
are 404, own-level calls on a lesson 403 `not_owner`. Jobs follow their
topology. `require_staff`: image builds and source syncs, generate, the class
routes, publishing (only a staff topology: 409 `not_publishable`).
`require_admin`: registry writes, labs, reconcile, purge, benchmarks, `/users`.
Students open their instructor's published topology (a lesson) as their lesson
copy (one lab per record; removed, lab destroyed, when the lesson is unpublished
or deleted: `services/lessons.py`; `?duplicate=true` makes an unlinked one), and
run at most `AE3GIS_STUDENT_MAX_LABS` labs (default 1, checked under the
admission lock; staff have no cap). The UI asks `lib/permissions.ts` for a
capability (staff: author, publish, class, images; admins add
`manageRegistries`, `manageHost`, `manageUsers`). Tests: `classroom` fixture in
`tests/conftest.py` (`.admin`, `.teacher(name)`, `.student(name, teacher=)`).
New routes must resolve the caller (`tests/test_route_auth.py`). The agent acts
as its user: a run re-resolves them at start, MCP resolves every request's
bearer; a class's `tutor_enabled` (off by default) gives its students the
read-only tutor. Exercises: written and read whole by whoever owns the topology
(staff); a student works on the exercises of their lesson copy's lesson, and the
tutor answers 403 `tutor_paused` there while one that leaves it out is in progress.

## Deferred (rebuild on the engine abstraction later)
Firewall editor, pushing steps to every student's terminal,
several classes per instructor / moving students between classes / lessons shared between staff, a full web-UI proxy (node web UIs are
viewable via an exec relay, see ARCHITECTURE §5.9; a port-publishing proxy for
complex apps is still deferred),
more traffic generators (Locust, pcap replay), comparison views over
benchmark exports, a shared-LAN deploy mode and per-node resource limits. Keep the `DeploymentEngine` seam and the catalog when adding them back.
