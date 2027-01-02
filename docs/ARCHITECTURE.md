# AE3GIS Architecture Guide

**Audience:** developers working on AE3GIS. Read this once before your first
change; it explains the shape of the system and the handful of ideas everything
else follows from.

For the short version, see the root [`README.md`](../README.md). For the rules
Claude Code follows when editing this repo, see [`CLAUDE.md`](../CLAUDE.md).

---

## 1. What AE3GIS is

AE3GIS is a **network topology editor that deploys what you draw**. You design a
multi-site ICS/IT network in a browser canvas, and the backend turns that design
into real Linux containers wired together with real IP addressing and routing,
so you can open a shell on a device and ping across subnets.

Three tiers:

| Tier | Job |
|---|---|
| **Frontend** | Draw and edit the topology. Visualise state. Never decides how anything deploys. |
| **Backend** | Store the design, validate it, compute the lab plan, run deployments as jobs, track runtime state. |
| **Engine** | Instantiate a lab plan as containers. Kathará today, swappable. |

The guiding principle: **the backend is the source of truth for everything
derived**. The frontend owns the design document and how it looks; the backend
owns what that document *means* — whether it is valid, what it would deploy,
what is running right now.

---

## 2. Quickstart

### Run it

```bash
./start.sh              # docker compose up --build
```

To look around first, `./start.sh --demo` runs the app with simulated labs and a
sample class (§7.4); nothing but Docker is needed, and it starts no lab containers.

For a server others reach, `./start.sh --prod` adds `docker-compose.prod.yml`:
the built images without source mount or reload, in the background, with only the
web app reachable. See [HOSTING.md](HOSTING.md).

- Editor: <http://localhost:3000>
- API docs: <http://localhost:8000/api/v1/docs>

By default there is no sign-in: the API is open and every caller is an
admin, which suits a local lab and **not** a shared host, since the API creates
and destroys containers. For classes, turn accounts on (§5.10):

```bash
AE3GIS_ADMIN_PASSWORD=choose-one ./start.sh
```

### A ten-minute tour

1. Open the editor. Under **Presets**, click **Use preset** on *Two-Subnet
   Demo*. You land in the canvas at the deepest useful level.
2. Walk the drill-down with the breadcrumb: **Network → Site → Subnet**. Select
   a subnet and press <kbd>E</kbd> to expand it in place instead of drilling in.
3. Click **Deploy**. Watch the status pill move through the job's steps
   (`validate → images → plan → deploy → verify`). The first deploy pulls
   images, so it takes a minute.
4. When node dots turn green, double-click a device to open a terminal, then
   `ping` a host in the other subnet. Routing was generated for you.
5. Select any device and open **Deployment plan** in the inspector: machine
   name, image, interfaces, and the exact boot commands the engine ran.
6. Click **Destroy**, then open **Labs on this host** in the library to confirm
   nothing was left behind.

### Develop without Docker

The backend ships an engine that simulates labs (§7.4), so you can run the whole
stack with no containers at all:

```bash
cd backend && AE3GIS_ENGINE=fake python -m uvicorn main:create_app --factory --port 8000
cd frontend && npm run dev     # :5173, proxies /api to :8000
```

Terminals work too, with the basic programs. `AE3GIS_DEMO=true` instead of
`AE3GIS_ENGINE=fake` adds the demo's accounts and class.

### The commands you will actually use

```bash
# Frontend (cd frontend)
npm run dev          # vite dev server, :5173
npm run build        # typecheck + production bundle
npm run test         # vitest
npm run lint         # eslint
npm run api:types    # regenerate src/api/schema.d.ts from backend/openapi.json

# Backend (cd backend)
python -m pytest                          # full suite, no Docker needed (-n auto: on every core)
ruff check . && ruff format --check .     # both are CI gates
python scripts/export_openapi.py          # regenerate openapi.json after API changes
python -m uvicorn main:create_app --factory --reload --port 8000
```

---

## 3. The big picture

```mermaid
flowchart TB
    subgraph browser["Browser"]
        canvas["Canvas + shell<br/>React, Zustand, React Flow"]
    end

    subgraph backend["Backend (FastAPI)"]
        api["api/ — /api/v1 routers"]
        services["services/ — orchestration<br/>topologies · deployment · jobs · reconcile · events"]
        domain["domain/ — pure logic<br/>validation · plan · export"]
        db[("db/ — SQLite<br/>topologies · jobs · events")]
    end

    subgraph engines["Engine layer"]
        seam["engine/base.py<br/>DeploymentEngine protocol"]
        kathara["KatharaEngine"]
        fake["FakeEngine"]
    end

    docker[("Docker daemon<br/>containers + Kathará plugin networks")]

    canvas -->|"REST /api/v1 · WebSocket exec"| api
    api --> services
    services --> domain
    services --> db
    services --> seam
    seam --> kathara
    seam --> fake
    kathara -->|"deploy via Kathará API<br/>observe via labels"| docker
```

Two things to notice:

- **Routers are thin.** `api/` validates input shapes and calls a service.
  Orchestration lives in `services/`, decisions live in `domain/`.
- **Nothing imports an engine directly.** Services receive one through
  `app.state`, which is why the whole test suite runs in about a second against
  `FakeEngine` with no Docker.

---

## 4. The three contracts

Almost every design question in this codebase is answered by one of these.

### 4.1 The topology document is opaque JSON

The backend stores `Topology.data` **exactly as the frontend sends it** and
never reshapes or strips it. `api/schemas.py` types only the envelope
(`TopologyCreate`, `TopologyRecord`, …), each with `data: dict`.

The frontend owns the document's shape in
[`frontend/src/types/topology.ts`](../frontend/src/types/topology.ts), where
every entity carries an index signature so unknown fields round-trip untouched.
Either side can add a field without the other changing.

```
sites[] → subnets[] → containers[]
        ↘ subnetConnections[]     ↘ connections[]
siteConnections[]
```

So what stops garbage reaching the engine? Not a schema — **diagnostics**
(§4.2). A draft is allowed to be incomplete; a deploy is not.

> Proven by `backend/tests/test_api_v1.py::test_unknown_fields_round_trip`.

### 4.2 Diagnostics, not schema rejection

[`domain/validation.py`](../backend/domain/validation.py) returns a list of
`Diagnostic { code, severity, message, path, node_id }`.

| Severity | Meaning | Effect |
|---|---|---|
| `error` | The engine cannot work around it | Deploy refused (422 `validation_failed`) |
| `warning` | The engine will guess, or ignore the field | Shown, deploy allowed |

Saving **never** fails validation. The frontend shows diagnostics in the
inspector's *Issues* section and disables Deploy while errors exist; the backend
enforces the same rule server-side, so an API client cannot skip it.

Examples of each: a duplicate IP inside a subnet or a subnet with inter-subnet
links but no router are errors; an unknown node type (deploys as a plain host)
or `persistencePaths` (stored, not applied by the Kathará engine) are warnings.

### 4.3 The node catalog is data

[`backend/catalog/node_types.json`](../backend/catalog/node_types.json) is the
single source of truth for node types, served at `GET /api/v1/catalog`. It is
validated at load by the pydantic models in `catalog/models.py`, and served with
that model, so the frontend's catalog types are generated from OpenAPI too.

```jsonc
"categories": [{ "id": "security", "label": "Security" }, …],     // palette order
"sources": { "ae3gis-containers": { "kind": "git", "url": "…", "ref": "main" } },
"images": {
  "ae3gis.local/nftables": {
    "displayName": "nftables", "stability": "stable",            // | experimental | hidden
    "source": { "kind": "build", "repo": "ae3gis-containers", "context": "nftables", "dockerfile": "dockerfile" },
    "platforms": ["linux/amd64", "linux/arm64"]                  // optional
  },
  "postgres:alpine": { "displayName": "PostgreSQL (Alpine)",
    "env": { "POSTGRES_PASSWORD": "pass" } },                    // optional: every node's environment
  "ae3gis.local/open-vswitch": { "displayName": "Open vSwitch", …,
    "ownBridge": "br0" },                                        // optional: the image bridges its ports
  "httpd:alpine": { "displayName": "httpd (Alpine)",
    "shell": "/bin/sh" }                                         // optional: boot shell if the image has no bash
},
"types": {
  "firewall": {
    "displayName": "Firewall", "role": "router", "category": "security",
    "defaultImage": "kathara/frr",
    "images": ["kathara/frr", "ae3gis.local/iptables", "ae3gis.local/nftables", "ae3gis.local/firehol"],
    "color": "#ff3344", "label": "FW", "icon": "firewall", "purdueLevel": 3.5
  }
}
```

`role` (`router` | `switch` | `host`) drives how the engine configures the node.
A type's `images` are its **variants**: interchangeable images for the same job
(the palette nests them under the type, the inspector's Variant picker switches
between them). `images` at the top level describes image refs; a ref it does not
list is pulled from a registry as before, and one with a `build` source is built
by AE3GIS (§5.6). Unknown types degrade to `host` rather than blocking a deploy.
An image's `env` is set on every node that runs it (some entrypoints refuse to
start without a variable). `ownBridge` marks an image that builds a bridge over
all its ethN itself (Open vSwitch): as a switch it is only addressed (IP on that
bridge), never given AE3GIS's Linux bridge, which would race it for the ports.
`shell` names the shell boot commands run through where an image has no bash
(Kathará defaults to bash and silently skips a node's boot without it, leaving
it unaddressed).

**Adding a node type should be a one-line JSON edit.** It appears in the
palette, add menus, inspector type picker, and Purdue view automatically (they
all read one grouping, `frontend/src/catalog/tree.ts`). Only a genuinely new
glyph needs code, in `frontend/src/catalog/icons/classic.tsx`.

**The catalog in effect = the file + registries.** Images loaded from Docker
Hub namespaces (§5.6, "Docker Hub registries") are merged over the built-in
catalog (`catalog/registry.py`) and installed with
`catalog.set_registry_overlay`; every reader (`load_model`, `role_for`,
`image_shell`, the served `/catalog`…) then sees them. It is process-wide, like
the file cache, and rebuilt from the DB at startup. `builtin_model()` ignores
it: benchmark censuses use it, so their results do not depend on which
registries an instance added. Registry images carry `source.registry` and the
types they define `origin` (the namespace); `node_types.json` never changes.

### 4.4 (Bonus) The API contract is generated

`backend/openapi.json` is generated from the live app by
`backend/scripts/export_openapi.py`, and CI fails if it is stale. The frontend
generates its TypeScript types from that file (`npm run api:types` →
`src/api/schema.d.ts`), so the backend is the typed source of truth for the API.

**Change an endpoint → regenerate both.**

---

## 5. Backend

### 5.1 Layers

```
main.py           create_app(settings, engine) — the only entry point
  ├── config.py   Settings (pydantic-settings, AE3GIS_* env)
  ├── api/        thin routers under /api/v1, one error envelope
  ├── services/   orchestration; owns transactions and state transitions
  ├── domain/     pure functions; no DB, no engine, no FastAPI
  ├── engine/     the seam + implementations + terminal bridge
  └── db/         SQLAlchemy models + Alembic migrations
```

| Directory | Contains | Depends on |
|---|---|---|
| `api/` | `accounts` (/auth), `classroom` (/class), `users` (/users: staff accounts), `access` (who may touch what), `topologies`, `deployment`, `jobs`, `images`, `captures`, `traffic`, `monitors`, `benchmarks`, `system`, `catalog`, `presets`, `deps`, `errors`, `schemas` | services, domain |
| `services/` | `accounts`, `topologies`, `deployment`, `link_conditions`, `jobs` (+ `joblogs`), `images`, `sources`, `reconcile`, `events`, `capture`, `traffic`, `monitor`, `netns_driver`, `terminals`, `benchmark` | domain, engine, db |
| `domain/` | `topology` (read helpers), `selectors`, `validation`, `plan`, `images` (fingerprints, statuses), `export/`, `monitor`, `telemetry`, `traffic/` (iperf3, patterns, summary), `scrollback` (what a terminal printed), `generator`, `benchmark` | catalog only |
| `engine/` | `base` (protocol), `kathara/`, `fake` (+ `fake_helpers`), `demo/` (simulated labs), `docker_sidecar`, `docker_build`, `terminal` | domain |
| `db/` | `models`, `session`, `migrations/` | — |

`main.create_app` takes its settings and engine as arguments and does nothing at
import time. Uvicorn runs it with `--factory`; tests build their own app with a
temporary SQLite file and a `FakeEngine`.

### 5.2 The API surface

All under `/api/v1`. Errors share one envelope: `{"detail": ..., "code": ...}`
plus extras (`diagnostics`, `current_version`), so clients branch on `code`
rather than matching message text.

| Endpoint | Purpose |
|---|---|
| `POST /auth/login`, `/auth/signup`, `/auth/logout`, `GET /auth/me`, `POST /auth/password`, `/auth/webui-cookie` | Accounts (§5.10) |
| `GET/PUT /class[?instructor=]`, `GET /class/students`, `POST /class/students/{id}/reset-password`, `DELETE /class/students/{id}` | The caller's class: sign-up, join code, students (an admin: any class, every student) (§5.10) |
| `GET/POST /users`, `PATCH/DELETE /users/{id}`, `POST /users/{id}/reset-password` | Staff accounts (admins): create with a temporary password, role, reset, remove handing their work on (§5.10) |
| `GET/POST /topologies`, `GET/PUT/DELETE /topologies/{id}` | CRUD. `PUT` takes `version` for optimistic concurrency |
| `POST /topologies/{id}/copy`, `PUT .../lesson-text`, `POST .../reset`, `PUT .../published` | A student's copy of a published topology (or a duplicate), take its source's new text, reset it to its source, publish (§5.10) |
| `POST /topologies/import-json` | Import a design file |
| `POST /topologies/validate` | Validate a document without saving |
| `POST /topologies/{id}/validate` | Validate what is stored |
| `GET /topologies/{id}/plan` | The computed lab plan |
| `GET /topologies/{id}/export?format=` | `labspec` \| `kathara` \| `containerlab` |
| `POST /topologies/{id}/deploy`, `.../destroy[?save=true\|?reset=true]` | 202 + a job. `save` keeps the lab's state (§5.5a), `reset` then starts a copy again from its lesson (§5.10) |
| `PUT /topologies/{id}/link-conditions` | Delay, jitter, loss, bandwidth of some links: saved, and applied to a running lab (§5.7c) |
| `GET /topologies/{id}/runtime` | Status + active job + node states, in one call |
| `GET /topologies/{id}/events`, `.../jobs`, `GET /jobs/{id}` | History |
| `GET /jobs/{id}/log?offset=`, `POST /jobs/{id}/cancel` | A job's log (by byte offset), cancellation |
| `GET /images?topology_id=` | Build support, image sources, and each image's status |
| `POST /images/builds`, `POST /sources/{name}/sync` | 202 + build jobs / a sync job |
| `GET/POST /registries`, `POST /registries/{id}/sync`, `DELETE /registries/{id}` | Docker Hub namespaces whose images join the catalog (§5.6) |
| `GET /topologies/{id}/context` | Record + diagnostics + plan + runtime + events |
| `GET /topologies/{id}/interfaces` | The deployed lab's interfaces and links (what captures can target) |
| `POST /jobs/{id}/stop`, `GET /jobs/{id}/artifacts[/{name}]` | Stop an open-ended job (keeps its output); the files a job produced |
| `POST/GET /topologies/{id}/captures`, `GET /captures/{id}` | Packet captures (§5.7) |
| `GET /captures/{id}/pcap?follow=`, `/captures/{id}/packets` | The pcap (live with `follow`), packet summaries |
| `POST/GET /topologies/{id}/traffic/runs`, `GET /traffic/runs/{id}[/samples\|/export]` | Traffic runs: flows, patterns and everyday traffic (§5.7) |
| `POST/GET /topologies/{id}/monitors`, `GET /monitors/{id}[/samples\|/export]` | Monitors: CPU, memory, network of nodes and host (§5.7) |
| `POST /topologies/{id}/scenario/steps/run`, `…/scenario/phases/{phaseId}/run`, `GET /scenario/runs/{id}[/samples\|/export]` | Scenario runner: step through commands on nodes (§5.7) |
| `GET /class/live`, `PUT /class/live/pause`, `POST /class/live/stop-labs`, `POST /class/live/messages`, `DELETE /class/live/messages/{id}`, `DELETE /class/live/help/{user}` | The class at work, for its instructor (§5.7e) |
| `GET /class/now`, `PUT /class/now/help`, `PUT /class/now/tutorial` | What a student hears of it, and tells it (§5.7e) |
| `GET/POST /topologies/{id}/exercises`, `GET .../{eid}`, `POST .../{eid}/start`, `/check`, `/submit`, `/goals/{gid}/answer`, `/goals/{gid}/hint` | Exercises: a student's try (§5.7d) |
| `GET/PUT/DELETE /exercises/{eid}`, `GET .../progress`, `DELETE .../progress/{user}`, `PUT .../progress/{user}/goals/{gid}`, `POST .../progress/{user}/tries/{n}/lab` | An exercise with its answers, the class's progress, and a submitted lab opened as a topology of one's own (its author) (§5.7d) |
| `POST /topologies/{id}/exercise-check`, `POST/GET .../exercise-test` | Try one goal's check, or the whole exercise, on the author's lab (§5.7d) |
| `POST/GET /exercises/{eid}/ai-try`, `POST .../ai-try/stop` | An AI student tries it in a lab of its own and reports to its author (§5.7d) |
| `POST/GET /topologies/{id}/datasets/recordings`, `GET/DELETE /datasets/recordings/{id}` | Dataset recordings: capture groups + labelled activity (§5.7b) |
| `POST /topologies/{id}/datasets/filters/check` | Compile and check a group's capture filter, and a display filter (§5.7b) |
| `POST /datasets/recordings/{id}/builds`, `GET /datasets/builds/{id}[/download?group=&tables_only=]` | Build (again) into flows and features; the bundle, streamed (§5.7b) |
| `POST /topologies/generate` | A topology from a few numbers (the benchmarks' generator) |
| `POST/GET /benchmarks`, `GET /benchmarks/{id}[/report.md\|/export]` | Sweeps, climbs, image censuses, traffic matrices (§5.8) |
| `GET /system/health`, `/system/labs`, `/system/environment`, `POST /system/reconcile`, `/system/labs/{hash}/purge` | Operations |
| `WS /topologies/ws/{id}/exec/{container_id}?browser=` | Interactive shell: this browser's from before, or a new one (§7.3) |
| `GET /topologies/{id}/terminals?browser=` | The shells this browser still has on the lab |
| `WS /topologies/ws/{id}/captures/{job}`, `…/traffic/{job}`, `…/monitors/{job}`, `…/scenario/{job}`, `…/datasets/{job}` | Live packets / flow samples / monitor sweeps / scenario step output / a recording or build |
| `GET\|POST /topologies/{id}/webui/{node}/{path}` | Relay a node's own web UI to the browser (§5.9) |
| `GET /agent/status`, `GET/POST /agent/chats`, `GET/PATCH/DELETE /agent/chats/{id}` | The agent: what the caller gets, their chats (§5.11) |
| `POST /agent/chats/{id}/messages`, `…/approvals/{call}` | 202 + a run (or steer the running one); answer a risky tool call |
| `POST /agent/explain` | What a tutorial's command and its options do, as Markdown (§5.11, §6.6) |
| `WS /agent/ws/{chat}/{job}` | A run's live stream |
| `GET/POST /auth/tokens`, `DELETE /auth/tokens/{id}` | API tokens for external agents (staff) |
| `POST /mcp` (outside the OpenAPI document) | The agent's tools over MCP, as the bearer's user (§5.11) |

`context` exists for clients that need the whole picture at once — a support
view, or a script; the agent reads the same pieces through its tools.

### 5.3 Jobs: how long operations work

Deploy used to run inside the HTTP request with no progress and no persisted
intermediate state. Now every long operation is a row in `jobs`.

```mermaid
sequenceDiagram
    participant UI
    participant API as api/deployment
    participant Svc as services/deployment
    participant Runner as JobRunner
    participant Eng as Engine

    UI->>API: POST /topologies/:id/deploy
    API->>Svc: start_deploy()
    Svc->>Svc: validate — errors? 422, no job
    Svc->>Runner: create job, status=deploying
    API-->>UI: 202 with the job
    loop until no active job
        UI->>API: GET /runtime
        API-->>UI: status + job.steps + node states
    end
    Runner->>Eng: images_present / pull_image
    Runner->>Eng: deploy(plan)
    Eng-->>Runner: EngineState
    Runner->>Eng: status() until all running
    Runner->>Runner: job succeeded, status=deployed
```

- **Steps.** Deploy runs `validate → images → plan → deploy → verify`; destroy
  runs `stop → undeploy → verify` (`stop → save → undeploy → verify` with
  `?save=true`, §5.5a); an image build runs `source → snapshot → build →
  verify`. Each transition is written to the job row and mirrored into `events`.
- **Subjects.** A job serialises on its `subject`: `topology:<id>`,
  `image:<ref>`, `source:<name>`, `capture:<topology>:<node>:<interface>`,
  `traffic:<topology>`, `monitor:<topology>`, `scenario:<topology>`,
  `dataset:<topology>` (a recording), `dataset-build:<recording>` or
  `benchmark` (one sweep on the
  whole host). One job runs at a time per subject; a second
  deploy returns 409 `job_active`, while a second build of the same image
  (or capture of the same interface) returns the running job. Captures,
  traffic runs, monitors and scenario runs set `topology_id` but have their own subjects, so
  they never block deploy or destroy; `/runtime` lists them as `activity`. A
  benchmark has no `topology_id`: it drives its topology's deploy and destroy
  jobs like a user would (`runner.wait` on each).
- **Stop vs cancel.** Cancel aborts. Kinds registered `stoppable` (capture,
  traffic, monitor, scenario, benchmark: finish the current step) can also be *stopped* (`POST /jobs/{id}/stop`): the handler winds
  down, keeps what it recorded, and the job ends `succeeded`. A job's `result`
  (JSON) holds what it produced; bulk output goes to
  `data/artifacts/<job id>/` (downloadable, deleted after 30 days).
- **Logs.** Every job appends to `data/job-logs/<job id>.log` (`runner.log`,
  step progress included); `GET /jobs/{id}/log` pages it by byte offset. Logs are
  capped (the end is always kept) and deleted after two weeks.
- **Waiting and cancelling.** A job can `await runner.wait(other)` (a deploy
  waits on the builds it needs). Kinds registered `cancellable` can be
  cancelled; a deploy only until `runner.point_of_no_return` (the engine starting
  to create containers). At shutdown builds, syncs and benchmarks are cancelled
  and captures, traffic runs and monitors are stopped, so a restart or dev
  reload never waits on them.
- **Failure cleans up.** Before the engine deploys, the job records a
  provisional `engine_state` (the lab name, from which the hash follows), so a
  deploy that dies part-way is still torn down; the job error and log carry the
  output of any node whose container exited (`engine.node_logs`).
- **Restart recovery.** Jobs still marked running at startup are failed
  (`"Server restarted…"`); a topology left `deploying`/`destroying` moves to
  `error`, and reconcile fixes the rest. A lab that was being saved goes on: its
  nodes may still be paused for it (`end_interrupted_save`).

Status lifecycle: `idle → deploying → deployed → destroying → idle`, with any
failure landing in `error` (destroy works from there).

### 5.4 Reconcile: DB versus reality

The database's opinion and the Docker daemon can drift — someone removes a
container by hand, or an older backend leaves a lab behind.
[`services/reconcile.py`](../backend/services/reconcile.py) classifies every lab
the engine reports:

| Class | Meaning | Action |
|---|---|---|
| `tracked` | Lab hash matches a topology's `engine_state` | Destroyed like any other lab; a purge is refused (409 `lab_in_use`) |
| `stale` | Topology says deployed, no such lab exists | Reset to `idle` (automatic at startup) |
| `orphan` | Lab exists, no topology references it | Listed; purged only on request |

Exposed as **Labs on this host** in the library UI, and run once at startup. The
words on screen are plainer: an orphan is a "leftover" with **Remove…**, and resetting
the stale ones is **Mark as not running**.

### 5.5 Persistence

SQLite via Alembic (`db/migrations/`). `services/backups.py` copies the database to
`data/backups/` before a migration and once a day; `scripts/backup.py` restores a
copy through SQLite, not by replacing the file, so a write-ahead log left beside it
can't be applied to it. The main tables:

- **`topologies`** — `data` (the opaque document), `engine_state` (how to find
  the deployed lab), `status`, `version`, `saved_state` (§5.5a), and the
  account columns `owner_id`, `published`, `source_id`, `source_version`,
  `source_fingerprint` (§5.10; plain columns without foreign keys, kept consistent by the services).
  Named checkpoints and submitted labs are files beside the database, not rows
  (§5.5b, §5.7d).
- **`jobs`** — kind, `subject`, `params`, status, ordered `steps`, error,
  `result` (`topology_id` for jobs that belong to a topology; logs and
  artifacts are files, see §5.3).
- **`events`** — append-only log per topology; the UI reads it, and so can the
  agent (`get_lab_status`).
- **`exercises`**, **`exercise_tries`** — goals with their checks and answers, and
  what each student did with them (§5.7d).
- **`agent_chats`**, **`agent_messages`** — the agent's conversations (§5.11).
- **`users`**, **`sessions`**, **`classes`** — accounts (role, a student's
  `class_id`, `env_managed`, `must_change_password`), sign-ins (token hashes),
  and each staff member's class: join code and sign-up switch (§5.10). Also
  `registries` (§5.6) and `app_settings`.

`version` increments on every content change. `PUT` may send the version it last
saw; a mismatch returns 409 `version_conflict` and the UI offers to reload. This
is what keeps a human and an agent from silently overwriting each other.

> **Any schema change needs a migration.** `0001_baseline` deliberately no-ops
> on databases created before migrations existed, so live data volumes upgrade
> in place.

### 5.5a Saved lab state ("save & destroy")

So a student can stop a lab and pick up later without keeping it running,
`POST /topologies/{id}/destroy?save=true` adds a `save` step before `undeploy`:
`engine.snapshot_nodes` runs `saved_state.PREPARE_SCRIPT` in every node (dumps
`iptables-save` to `/etc/ae3gis/iptables.rules` and every other nft table to
`nft.rules` beside it, renames `*.pid` files so the image has none) and `docker commit`s it to `ae3gis.local/snapshot/<topology id[:12]>:<machine>-<time>`,
keeping the *base image's* config (CMD, entrypoint, env, labels), not
Kathara's runtime container config; `FINISH_SCRIPT` then puts the pid files
back, since a node may keep running (§5.5b, or a save that failed).
`Topology.saved_state` records
`{created_at, deployed_version, nodes: {id: {ref, base_image}}}`
([`domain/saved_state.py`](../backend/domain/saved_state.py)). A new save
replaces the previous one and a plain destroy discards it (only an explicit
save can be resumed); once the lab is gone, images that no save or checkpoint
names are removed (`Checkpoints.sweep`). A failed save leaves the lab
deployed and the old save in place.

The next deploy's `plan` step swaps each node's image for its snapshot
(`saved_state.apply`) when the node still exists, its catalog image is
unchanged (`EngineState.base_images` records what a deploy planned, before the
swap) and the snapshot is present locally; others start fresh with a
`deploy.saved_state_skipped` warning. Resumed nodes get `RESTORE_COMMAND`
(`nft -f`, which replaces whatever ruleset the image loaded at boot, then
`iptables-restore`) appended to their startup. Addressing and routes still come
from the plan.

**Volumes.** An image can declare Docker volumes, which sit outside the container's
filesystem, so a commit leaves them out: `postgres:alpine` (the default Database
Server) keeps its databases on one, so do MariaDB and MySQL, and
`kathara/base` and `kathara/frr` declare `/shared` and `/hosthome`.
[`engine/docker_volumes.py`](../backend/engine/docker_volumes.py) puts their files
into the snapshot image at the volume's own path, and Docker fills a new
container's volume from there before anything in it starts. So a resumed database
finds its data and skips its first-time set-up, and a fresh one does not. The node is
paused once for both the commit and the copy: a database written to meanwhile
is saved as a power cut would leave it, which it recovers from when it starts. Empty volumes
are skipped. A volume that cannot be copied fails the save, which leaves the lab up.

**What is kept:** the node's filesystem (edited configs, files, installed
packages), its volumes, and iptables and nft rules. **Not kept:** processes, shells, and other
kernel state typed by hand (`ip addr/route`, sysctls): Docker has no portable
checkpoint (CRIU is experimental and unavailable on Docker Desktop). A snapshot
costs only its diff layer (~100 kB for a lightly edited node) plus a whole copy of its
volumes (~40 MB for an empty PostgreSQL). A node saved, resumed and saved again
keeps the older copies underneath until its save is discarded. Saves are per
topology; in classroom mode each student deploys their own copy (§5.10), so
in practice they are per student. `DELETE /topologies/{id}/saved-state` (idle/error
only) and deleting the topology remove the images. The UI's Destroy opens a
dialog (Save & destroy / Destroy without saving / Cancel); Deploy becomes
**Resume** with a "Deploy fresh" option while a save exists.

### 5.5b Named checkpoints

A save & destroy is where you stopped; a checkpoint is a point you named, to go
back to as often as you like. Both are the same thing underneath
([`services/checkpoints.py`](../backend/services/checkpoints.py)):

- **Save** (`POST /topologies/{id}/checkpoints {name}`, a `checkpoint` job) commits
  every node of the *running* lab as §5.5a does and records it with the design's
  devices and links (`DESIGN_KEYS`: `sites`, `siteConnections`, `layout`). The lab
  stays up; Docker pauses each node while its own commit runs.
- **Go back** (`POST …/checkpoints/{cid}/restore[?save=true]`, a `restore` job:
  `stop → save → undeploy`, then a deploy's steps) destroys the lab, makes the
  checkpoint's record the topology's `saved_state`, puts its devices and links in
  `data` (a new version if they differ) and runs the ordinary deploy, which resumes
  it. If that deploy fails, Resume tries again. Tutorials, datasets, scenarios and
  the name stay as they are now: they are written *about* the lab. In a lesson copy
  the record also says which lab of the lesson it was (`source_version`, `source_lab`),
  so a lab the lesson has since changed is offered again, text already taken is not
  (§5.10). The design is
  validated before anything stops. `save` first makes a checkpoint of what is there
  (`Before "<name>"`): the running lab, else the saved state, else the design alone.
- **Records** are files, `data/checkpoints/<topology>/<checkpoint>.json`. Alembic
  refuses a database newer than its code, so a table would have kept an older
  release from starting on the same data; files are simply ignored by it.
- **Images.** Records share images (going back copies a record), so nothing deletes
  "its" images: an image goes when no record of the topology names it
  (`release`), and one the running lab uses goes after that lab is destroyed
  (`sweep`). Startup never removes any. Deleting the topology, its lesson copy or
  its student removes both files and images; resetting a copy keeps them.
- **Who and how many.** Whoever owns the topology, so students in their own copies;
  a restore counts against the lab cap as a deploy does.
  `AE3GIS_MAX_CHECKPOINTS` per topology (10; 409 `checkpoint_limit`).

In the UI it is one icon beside Destroy / Deploy, shown while a lab runs or a
checkpoint exists (`features/deployment/CheckpointsButton`). Going back asks "Save
before going back?", as Destroy does, when it would take something away: a running
lab, a saved one, unsaved edits, or devices other than the checkpoint's (`same_lab` in
the list). The restored design arrives as one undo step
over any unsaved edits (`takeRestoredDesign`).

### 5.6 Node images built from Dockerfiles

Images with a `build` source in the catalog are built by AE3GIS
(`services/images.py`, `services/sources.py`):

- **Sources.** A `git` source is cloned into `data/sources/<name>` on first use
  and refreshed by *Sync* (a job: fetch the configured ref, reset, then report
  which built images changed). `AE3GIS_SOURCE_OVERRIDES` points a source at a
  local checkout for Dockerfile work. Only git needs the `git` binary (it ships
  in the backend image); without it, already-built images still deploy.
- **Builds** are jobs, at most `AE3GIS_MAX_CONCURRENT_BUILDS` at a time. A build
  copies its context to `data/build-ctx/<job>` first (so a sync mid-build cannot
  change what gets built), then runs `docker buildx build --load` (BuildKit;
  `--load` puts the image in the daemon's store whatever builder is selected).
- **Staleness.** Each build stamps a *fingerprint* label: a SHA-256 of the
  Dockerfile path, every file in the context and the build args
  (`domain/images.py`), plus the source commit. An image's status compares that
  label with the fingerprint of the current source: `ready`, `stale`, `missing`,
  `building`, `failed`, `unmanaged` (built by hand), `unavailable` (cannot be
  built on this host: no buildx, source unreachable, wrong platform). Nothing is
  scanned at startup. Upstream drift (new packages, a moved base image) is
  invisible to the fingerprint; *Rebuild from scratch* (`--pull --no-cache`)
  covers it.
- **Deploys** build what they need: the `images` step starts (or joins) builds
  for missing images, lists their job ids on the step, pulls registry images,
  and deploys stale images as they are with a `deploy.images_stale` warning.
- **UI.** Palette dots and the inspector's Variant picker show status; a banner
  over the canvas lists images the topology still needs, with *Build now*; the
  **Images** sheet (library, *More*, ⌘K) manages sources, builds and logs; the
  deploy status badge opens the job's steps and logs, build logs included.

#### Docker Hub registries

Prebuilt images can come from a Docker Hub namespace instead
(`services/registries.py`, `services/dockerhub.py`). Image authors follow
[the AE3GIS image standard](image-standard.md): the repo's short description
starts with `[ae3gis]`, the image says in `io.ae3gis.*` labels which node type
it is a variant of (a built-in one, which it joins, or a new one it defines)
and how to run it (`shell`, `own-bridge`, a new type's role, color…).

- **Registries** are rows in the `registries` table (per instance, added from
  the Images sheet by URL). Each keeps a **snapshot** of its last successful
  sync: per marked repo the tag read, its digest, platforms and labels.
- A **sync** is a job (subject `registry:<id>`; steps list → inspect → apply).
  Listing repos and tags uses the Hub API, which does not count as pulls;
  reading labels (manifest + config blob) costs one pull per image, so labels
  are reused while a tag's digest is unchanged, and the sync stops reading
  while `AE3GIS_REGISTRY_PULL_RESERVE` pulls are left (the rest are *pending*).
- **Merging** happens at startup and after every add, remove or sync, from the
  DB only (`catalog/registry.py`, labels parsed by `domain/image_labels.py`),
  and yields a report per registry: loaded, rejected (with reasons), warnings.
  An `io.ae3gis.default` image of a built-in type becomes that type's default
  (first-added namespace wins). A failed sync keeps the previous snapshot.
  Nothing syncs on its own, except that `AE3GIS_DEFAULT_REGISTRIES` (compose:
  `tollan`) adds the listed namespaces at startup when missing, which starts
  their first sync.
- **Deploys** pull registry images like any other. An image not published for
  the host's platform is pulled for amd64 (or its first platform) with a
  `deploy.images_emulated` warning: buildx pushes an index even for one
  platform, and `docker pull` on arm64 rejects an index without arm64.
- **Removing** a registry drops its images and types from the catalog; nodes
  keep their `type`/`image`, so a removed new type deploys as a plain host
  (`type.unknown` warns).

---

### 5.7 Sidecars and helpers: captures, monitors, traffic

Three features watch or drive a deployed lab, each its own job kind:
**captures** (packets), **monitors** (resource use) and **traffic runs**
(load). They never block deploy or destroy, destroy stops them first, and each
records its environment (below). A fourth, the **scenario runner** (job kind
`scenario`, §5.7a), shares the same job/live-WS machinery but needs no tool
image or sidecar: it runs each step with `engine.exec_stream` — a plain
`docker exec` in the node (resolved by label), output streamed — so writes stay
in the container. The tools live in one image,
`ae3gis.local/nettools` (`backend/tools/nettools/`, built by the image pipeline
like any node image, named by the catalog's `tools` map: `capture`,
`collector`, `driver`), and run in two kinds of container:

- a **sidecar** (`engine.start_sidecar`): `network_mode=container:<node>`, so
  `tcpdump` sees that node's interfaces. One node, one tool.
- **Every long-lived stream gets a thread of its own** (`in_own_thread` in
  `engine/docker_sidecar.py`, for sidecar, helper and `exec_stream` pumps),
  never one of asyncio's default executor: that pool has `min(32, cpus + 4)`
  threads shared by every `to_thread` in the app (12 on an 8-core Docker
  Desktop), and a background run of 50 commands once took all of them, so
  health, runtime and every Docker call queued forever.
- a **helper** (`engine.start_helper`, `HelperSpec`): no network of its own,
  host namespaces as needed, specs written in as files. One helper serves the
  whole lab, however many nodes it has:
  - the **collector** (`ae3gis-collect`): host PID and cgroup namespaces, the
    host cgroup tree read-only. Each sweep reads every container's cgroup
    (CPU, memory, pids, OOM kills), its network counters through
    `/proc/<pid>/net/dev`, and the host's `/proc` (CPU, memory, load, PSI,
    Docker's own processes). No Docker API calls: 20–40 ms per container per
    call would make watching 500 nodes cost more than the nodes.
  - the **netns driver** (`ae3gis-netns`): host PID namespace plus
    `CAP_SYS_ADMIN` (`setns`) and `CAP_SYS_PTRACE` (opening a node's
    `/proc/<pid>/ns/net`, since Kathará nodes hold capabilities the driver
    lacks). It starts processes inside nodes' network namespaces (iperf3 ends,
    pings, `tc` for link conditions with `CAP_NET_ADMIN` added) and is the only writer to its stdout, so events never interleave.
    Traffic processes start through BusyBox `nsenter` (`setns` + `exec`, same
    PID), so Python can `posix_spawn` them: ~2000 a second against ~40 for a
    fork running `setns` in Python, which probes keep (the benchmarks' "network
    ready" times were measured with it).
    Not a privileged container; on AppArmor/SELinux hosts set
    `AE3GIS_DRIVER_SECURITY_OPT`.

```
browser ──WS──► api/captures ◄── LiveHub ◄── PcapRelay ◄── attach(stdout) ◄── tcpdump -w - (sidecar in node netns)
        ◄─HTTP─ /captures/{id}/pcap?follow ◄── data/artifacts/<job>/capture.pcap (whole records only)
browser ──WS──► api/monitors ◄── MonitorSession ◄── ae3gis-collect (helper: /proc + cgroupfs, all containers)
browser ──WS──► api/traffic  ◄── RunRecorder    ◄── ae3gis-netns   (helper: iperf3, everyday requests, in each node's netns)
```

- **Capture** (`services/capture.py`, job kind `capture`): steps `images →
  attach → capture`. The target is a link (connection id, either end) or a node
  interface, resolved against `EngineState.links`, the plan's links saved at
  deploy time (so later edits cannot move it) and checked against what the
  engine attached. The relay writes whole pcap records only, so the file is
  valid at every moment: download it mid-capture, or `curl -N
  …/pcap?follow=true | wireshark -k -i -` to watch live. Packet summaries
  (`domain/packets.py`) go to the browser at most `capture_ui_max_pps`/s; the
  pcap has everything. Caps: size, time, packets.
  `domain/process_values.py` reads what Modbus/TCP and IEC-104 packets say: a
  `Watcher` sees *every* packet, puts these in words, and keeps the last value
  of each point, what it was before and who set it (a write or command counts
  once the device accepted it). Values travel with the packet messages, only
  those seen since the last one; a view that opens later, or was too slow for a
  message, gets them all. Commands get room of their own beside the
  `capture_ui_max_pps` and stay listed however much follows them. A finished
  capture is read again from its pcap, so the two always agree. It is no
  dissector: a message split over two packets is skipped.
- **Monitor** (`services/monitor.py`, kind `monitor`, one per topology):
  steps `images → prepare → run`. `MonitorSession` turns collector lines into
  rates (`domain/monitor.py` over `domain/telemetry.py`), classifies containers
  by label into groups (the lab's `node`s, AE3GIS `tool`s, `other_lab`,
  `other`), records the selected nodes one by one (`domain/selectors.py`:
  all, ids, or `{types, subnets, roles}`; the UI always asks for all and
  chooses what to show afterwards) and the rest as group totals, and keeps
  only a short ring in memory. A live sweep carries every node's row up to
  `LIVE_NODE_LIMIT` (50) nodes; above it (`partial`) the busiest (the sweep's
  top lists) plus what each viewer pinned (`?pins=` on the WebSocket, added
  per connection by `live_view`; pinned history comes from `/samples?nodes=`). Artifacts: `host.csv`, `nodes.csv`,
  `ifaces.csv`, `markers.csv` (gzipped at the end) and `monitor.json`. Other
  jobs mark events on it (`monitor.mark`: traffic started, a benchmark step…).
- **Traffic** (`services/traffic.py`, kind `traffic`, one run per topology):
  steps `images → prepare → run`. Flows come from a list and/or patterns
  (`domain/traffic/patterns.py`: clients → servers, mesh; hosts by default),
  each server port counted per node. One driver helper runs every flow's
  `iperf3 -s -1 -B <address>` and `iperf3 -c --json-stream` (clients spread
  over `ramp_s`, early connect failures retried; `clients_started` once every
  client has started, recorded as the run's `startup`, where a benchmark's
  window begins); output is parsed
  (`domain/traffic/iperf3.py`, pinned by real fixtures) into samples, summed
  per flow as they arrive (`FlowSummary`, nothing kept in memory), and into
  all-flow totals (delivered vs. asked) once per interval. Artifacts:
  `flows.ndjson`, `totals.ndjson`, `raw.ndjson`, `run.json` (every flow's
  summary; the job row keeps totals and at most 64 flows). Resource use is
  not the run's business: start a monitor. Generators with a server and a
  client end plug in via `services/traffic_generators.py`.
- **Everyday traffic** (`domain/traffic/everyday.py`; the request's
  `everyday` list) is the other kind of flow a traffic run carries: web page
  views, DNS lookups or Modbus reads from *senders* to the services that
  really run on the *receivers* (every pair a flow; nothing is installed or
  started on a node). It has only a client end, so it is not a
  `traffic_generators` one: the driver runs a single
  `ae3gis-everyday` process (`tools/nettools/ae3gis_everyday.py`, standard
  library only) for every pair of the run. That process opens each socket
  inside its sender's network namespace (`setns` around `socket()`: a socket
  stays in the namespace it was made in), so 300 pairs cost one Python process
  (26 MB, about 4% of a core at the cap) instead of 300.
  - *When.* Web views: Pareto gaps (shape 1.5, so the mean is three times the
    shortest), because people's thinking time is heavy-tailed (Barford &
    Crovella's SURGE, 1998): bursts of clicks, then a long pause. DNS:
    exponential gaps, i.e. a Poisson process, the usual model for independent
    users starting something (Paxson & Floyd, 1995). Both are cut at ten times
    their mean. Modbus is *not* random like a person: SCADA masters poll on a
    cycle (Goldenberg & Wool, 2013), so rounds come every N seconds with a 5%
    normal jitter. Averages per pair, quiet / normal / busy: a page every
    60 / 15 / 3 s, a lookup every 30 / 8 / 1 s, a round every 10 / 2 / 0.5 s
    (`PACES`: chosen to look right in a small lab, not measured).
  - *What.* Pages and names are picked by a Zipf law (a few favourites). Web:
    `GET` of `/` and the `.html` pages it links to, with their images, styles
    and scripts, over one keep-alive connection; half of what was fetched
    before is asked for with `If-None-Match`/`If-Modified-Since`, so sizes vary
    even on a one-page site. Links with a query, or without `.html`, are never
    followed (`/stop_plc` is a `GET` on OpenPLC). DNS: the lab's own node names
    and addresses (A, AAAA, PTR); any answer counts, "no such name" too.
    Modbus: function codes 1–4 only, never a write; each master keeps one
    connection and a fixed set of 2–4 blocks, and drops a block the PLC refuses.
  - *Seed.* Each pair has two generators seeded from the run's seed and the two
    node ids, one for the moments and one for the choices, so the same seed
    repeats the same moments even if a server answers differently, and a pair
    keeps its pattern whoever else takes part. No seed: one is drawn and kept
    on the run.
  - *No answer.* A receiver that refuses, times out or is something else is
    retried after 5, 10, 20… 60 s, shown with the reason on its pair
    (`everyday_pairs` on the run, live over the WebSocket), and named in a
    `traffic.no_answer` event at the end. It never fails the run.
  - *Load.* The average is held under `MAX_RATE` (150 requests a second for
    the whole run) by stretching every gap by one factor known before the
    start (event `traffic.slowed`), and at most 256 KB of a file is read.
  - Artifact: `requests.ndjson`, every request and every connection (ports and
    when it was open).
  - A web receiver is asked on its node type's `webUiPort` (an HMI: 8080), else 80.
- **Environment.** Every capture, monitor, run and benchmark records its
  environment (`domain/environment.py`): host label, Docker/kernel/cgroup,
  Kathará version and network plugin, AE3GIS commit, each node's image id, the
  tool image, and a `fingerprint` over what changes results. Two runs with the
  same fingerprint ran on the same stack. `backend/scripts/run_baseline.py`
  runs a fixed iperf3 suite and writes a report (`docs/baselines/`).
- **Lifecycle.** Destroy's first step stops every capture, monitor and run of
  the topology; sidecars and helpers go before the lab. Startup removes those a
  previous process left (label `ae3gis.owner` = this instance's id). Tool
  images are rebuilt when stale before a tool job (`rebuild_stale`): the
  scripts must match the code that reads their output.

- **Live lab view** (`services/pulse.py`, kind `pulse`, subject `pulse`: one
  for the whole host). While someone has a lab's live view open (the Tutorials,
  Datasets or Exercises panel), one collector runs with `--procs` and every sweep becomes, per
  watched topology, the links carrying traffic and what runs in each node
  (`domain/pulse.py`, pure). A link counts once its packet rate passed
  `ON_PPS` in two sweeps within five seconds (a lone ARP exchange does not; an
  HMI polling its RTU every two seconds does) and holds five seconds after it
  last did; its direction is where most of the bytes go. Interface legs are
  keyed `leg:<device>:<subnet>`, as the editor draws them. A node's processes
  are those started after the deploy finished: what a terminal or a
  `docker exec` started shows at once; a child of one of the node's own
  services (an sshd session) shows once it lived ten seconds and never
  respawned (a switch's own `sleep 5` loop never shows); idle terminal shells
  and the children of a listed process are left out. Viewers subscribe over
  `topologies/ws/{id}/pulse`; a message goes out only when the picture
  changes, and the collector stops ten seconds after the last viewer left.
  One sweep serves every viewer, so a class costs what one student does.

### 5.7a Scenario runner (classroom step-through)

An instructor's saved, ordered list of steps — each an ordinary admin/client
command on a lab node — run as a job so a class can click through a walkthrough
and reproduce it. The data lives frontend-side in `topology.data.scenarios`
(`Scenario → AttackPhase → ScriptExecution`, opaque to the backend); the only
new backend capability is `engine.exec_stream` (see §5.7 intro).

- **Service** `services/scenario.py` (kind `scenario`, subject
  `scenario:<topology>`, stoppable): `run step` takes an ad-hoc
  `{containerId, script, args?}`; `run phase` reads a stored phase's steps by id
  from the opaque data. Steps run **in order**; a stop takes effect between
  steps (a long command in flight is left to finish or abandoned — the lab is
  the containment boundary), and each step is capped at
  `scenario_step_max_seconds`. A non-zero exit is recorded, not fatal (a command
  failing is a normal teaching outcome). Output streams over the per-job live WS
  (`{step}`, `{output}`, `{end}`); `run.json` and the per-step results land in
  the job's artifacts.
- **Frontend** `features/scenario`: a dock tab authors phases/steps (node picker
  + command field, undo-tracked like the rest of the topology) and runs a step
  or phase (deploy-gated; the backend runs from what was deployed, so running
  needs a saved, deployed lab), showing each step's command and streamed output.
- **Several steps as one run** (`POST …/scenario/run`): ad-hoc steps sent
  inline, kept under the caller's `tag`, optionally ending at the first step
  that does not exit 0 (`stop_on_failure`). This is how a tutorial's lab setup
  runs (§6.6): nothing about tutorials is known to the backend.
- **Background runs** (`services/background.py`, kind `background`, subject
  `background:<topology>`, stoppable, listed in `/runtime`'s activity, stopped
  by destroy): commands kept running in their nodes until stopped, each through
  `engine.exec_stream`, with per-item state and the last of its output on the
  job (`GET /background/runs/{id}`). Stopping kills every command's process
  tree at once (one `docker exec` each, in parallel). Every command starts as
  `env AE3GIS_BG=<job> sh -lc …`, so the shell itself carries the marker in
  its `/proc/<pid>/environ` (an `export` inside the command would reach only
  its children, and a loop would outlive its `sleep`): whatever detached
  itself, or outlived a backend restart, is found by that marker and killed at
  the end of a run and before the next one (verified on Kathará: an orphaned
  loop died when the next run started). A tutorial's background traffic is one
  such run (plus an ordinary traffic run for its iperf3 and everyday rows).

### 5.7b Datasets: capture groups, recordings, the activity ledger, builds

Researchers record **labelled datasets** from a lab: pcaps, bidirectional flow
records and time-window features, each row carrying one of the recipe's own
**labels** (custom names, e.g. `scada-poll`, `recon`, `iec104-control`) or the
recipe's default label (`unlabeled`) for what nothing explains. A recipe is
stored in `topology.datasets` exactly as the API's `DatasetRecipe`
(`api/schemas.py`, snake_case, the frontend types generated from it): its
**capture groups** (`groups`), one **timeline** of `activity` (commands,
iperf3 or everyday traffic and waits, each on devices, capture groups or subnets), the
ordered `labels` (priority), the `default_label`, `rules` for traffic no
activity starts, and `options`. The browser sends it inline; the agent
records a stored one by id or name (`recording.stored_recipe`). An older
recipe's `capture` points read as groups (`groups.from_capture`), its
`background` (everything from the start to the end) and `steps` (one after
another) as a timeline (`recipe.activity_of`), its rules' node lists as rule
sides.

**Capture groups** (`domain/datasets/groups.py`, pure; the editor mirrors it
in `features/datasets/groups.ts`). A group is captured on its own and is its
own folder of the dataset:

- *members*: the union of hand-picked devices and every device of its
  subnets (a leg counts), sites, types and Purdue levels; then `only_types`
  narrows and `exclude` removes. Hand-picked `links` are captured as they are.
- *listen*: `devices` captures every link a member is on, each collision
  domain once, at a member's end (a host before a router before a switch: a
  switch port carries what its host sends); `edge` only the links with a
  member on one end and not the other (what enters and leaves the group).
- *filter*: protocol keys and ports, one list (only any of them / all
  except them; a port matches either end), peers (devices, groups,
  subnets, sites → `host`/`net`, adjacent addresses merged), direction
  (tcpdump `-Q`, relative to the member's interface) and raw BPF, compiled to
  one tcpdump filter when the recording starts (`compile_filter`), so a
  redeploy never leaves addresses stale. A Wireshark *display filter* is
  applied by the build (tshark), and a rebuild can change it.
  `POST /topologies/{id}/datasets/filters/check` compiles a group's filter the
  same way and checks it (libpcap through `ctypes`; tshark on an empty pcap).

`domain/datasets/recipe.expand` turns the timeline into the internal blocks
the recording plays. Each item names its devices as **targets**
(`DatasetTargets`: devices, every member of capture groups, every *host* of
subnets; `targets_resolver`), starts *after* the previous item or *with* it,
and stops when it exits (`done`), *after* its `seconds` (`for`) or at the
*end* (`until_end`); a repeating command (`repeat_s`: again N s after each
run) and iperf3 never exit by themselves. When nothing ends by itself the
recipe needs `options.duration_s` (`no_end`). A command on one device is a
`command` block (a `loop` when it repeats); on several devices, or with
`{target}`, a `group` block: one command per device (`group_command`).
`{target}` (or `{to}`, its older name) is an address of the item's `to` targets: run once, the command runs once per
target, in order; repeating, each device cycles through its own seeded order
of up to 32, starts spread over the first interval. A traffic item is an
iperf3 pattern from its devices to its targets; an everyday item (`service`,
`pace`, `seed`) is the same kind of block with everyday pairs (§5.7). A command that drives
another host with `ssh`/`sshpass … ssh [user@]host` (resolved through the
address book by IP or node name) also labels that host's traffic while it
runs (`attribution.via`), and `also` names more devices; `to` targets make
the item's traffic toward them the declared tier.

```
recipe ──POST──► recording job ──► pcaps/<group>/<point>/*.pcap + ledger ──► build job ──► bundle
                 (dataset_record)   (written by tcpdump itself, kept)      (dataset_build:   (README, manifest,
                                                                            units on a pool)  groups/<group>/…)
```

- **Recording** (`services/datasets/recording.py`, kind `dataset_record`,
  subject `dataset:<topology>`, stoppable). Steps `images → prepare → capture →
  warmup → timeline → tail → finish`. Every group's points are captured by
  **one helper** (`services/datasets/capture.py`): the netns driver in
  `capture` mode runs one tcpdump per point inside its node's network
  namespace (`nsenter`), writing a new pcap file every `chunk_minutes`
  (`-G`) straight onto the data volume, which the helper mounts writable at
  the backend's own path (`engine.data_mount`: the deepest of this container's mounts holding it,
  or `AE3GIS_DATA_MOUNT`). No packet passes through the backend: a
  thousand points over days hold the memory of one. The helper reports each
  point's readiness and exit, and every 5 s its packets, kernel drops, bytes
  and files (SIGUSR1 to tcpdump, directory sizes); the live view shows totals
  per group. A point that cannot start or stops later is reported and the rest
  go on; a group with no point listening fails the start. Blocks play in
  **stages** (`domain/datasets/schedule.py`). The recording ends with its
  activity or `duration_s`, by hand, past `dataset_max_seconds` (48 h), past
  `dataset_max_bytes` (0: no budget), when the data volume's free space falls
  under `dataset_min_free_bytes` (1 GB, `limit:disk`: the server's disk never
  fills; a recording starts with a warning under `dataset_warn_free_bytes`,
  10 GB, shown in the panel and the agent's reply, and is refused only under
  the floor itself), or when every point has stopped.
- **Blocks** (`services/datasets/blocks.py`): command, loop, steps, traffic
  (iperf3 or everyday requests through its own netns driver), wait, and `group`. Commands run with
  `exec_stream`, marked `AE3GIS_BG=ds-<recording>-<block>`
  (`services/marked.py`); a cut removes the stream and kills its marked
  processes, so a block's end time is taken after whatever it started is gone.
  A group block starts one command per member with `engine.exec_detached` (no
  stream, no thread; started on a pool of `dataset_exec_parallel`), writes one
  start and one end per member to the ledger, and is cut by killing the marked
  processes in every member (`kill_marked`, a few nodes at a time). One that
  stops when it exits ends once no member still runs its marked command
  (`marked.running_marked`, the same `/proc` scan counting, checked at growing
  intervals up to 5 s; each member's end is when it was seen gone).
- **The activity ledger** (`ledger.ndjson`, `domain/datasets/ledger.py`): each
  block's and each command's start and end (epoch seconds), and each iperf3
  connection with its ports (iperf3 names them in its `start` event). Everyday
  traffic reports every connection it opens, refused ones too, with when it was
  open. Pcap
  timestamps and the ledger share one clock: every container runs on the
  Docker host's kernel.
- **The lab is the recording's.** While one runs, traffic, scenario and
  background runs and the agent's `run_in_node` are refused (409
  `recording_active`, `services/activity.py`), and a recording refuses to start
  over them (409 `lab_busy` with the jobs). Captures, monitors and the live
  view are passive and stay allowed; open terminals are only warned about.
- **Build** (`services/datasets/build.py`, kind `dataset_build`, subject
  `dataset-build:<recording>`, cancellable). A recording that ends (stopped or
  not, except by a shutdown) starts one; a rebuild takes other labeling,
  outputs or display filters without recording again. The work runs in a
  child process at a low priority (`python -m services.datasets.worker`, its
  own process group, so a cancel kills NFStream's meters too) that writes into
  `.work/` and is adopted only when it finishes. It splits into **units**, one
  per capture point, on a pool of `dataset_build_workers` processes; a unit
  reads its point's chunks a batch at a time (consecutive chunks up to
  512 MB, joined; a display filter through tshark first), runs NFStream on
  the batch (flows are cut where batches meet, as the active timeout cuts long
  ones), feeds the feature sets, writes every window that ended and forgets
  it, and appends rows to its part files (Parquet row groups / CSV). Each
  group's parts are then joined into `groups/<group>/{flows,windows,counts}`.
  Memory follows one batch, not the recording.
- **Labels** (`domain/datasets/labels.py`): a flow takes the label of the
  activity that caused it, found in tiers, most specific first: *exact* (a
  connection a traffic item made), *declared* (the devices a step reaches over
  ssh, or its `also_from`), *node* (started by the activity's own devices
  while it ran, ± the guard margins; a group activity with a `to_group` only
  toward its members), then the recipe's *rules*, else the default label.
  Inside the winning tier the label higher in the recipe's list wins; every
  label that matched is kept in `labels_matched`. Activity tiers need the flow
  to *start* during the activity. A traffic item claims only its own
  connections; everyday traffic only while each was open, and only at the
  *exact* tier: it uses the services' real ports, so an HMI already polling the
  same PLC, or a port number used again later, must not take its label. A
  connection made by a traffic item *without* a label is left to the rules: a
  command running on the same device does not claim it. A window or count row takes the highest-priority label among
  its packets (else the default), lists every label present (`labels`) and
  counts packets per label (`pkts_<label>`).
- **Features** (`domain/datasets/features.py`, plugins with documented
  columns): window features per capture point and window, count features per
  window and node; each packet carries its flow's label; `flush(upto)` emits
  finished windows. NFStream's columns are documented from their names
  (`flowcols.py`). The bundle's `README.md` describes each group (members,
  where it listens, the filter as compiled, the display filter) and is a data
  dictionary of every column; `manifest.json` and `labels.json` carry counts
  per group.
- **Kept until deleted.** Artifact garbage collection skips dataset jobs
  (`main.KEPT_ARTIFACT_KINDS`); deleting a recording removes its builds.
  Artifact names may be nested paths (`services/artifacts.py`, each segment
  checked). The download is a store-only zip streamed as it is written
  (nginx/vite pass it unbuffered): the whole dataset, one group's share
  (`?group=`), or the tables only (`?tables_only=true`).

### 5.7c Link conditions

A connection can carry `conditions` in the topology JSON (`delayMs`,
`jitterMs`, `lossPct`, `rateMbit`, each optional), so links behave like a WAN,
a satellite hop or a bad radio. In the editor they are set in the link's
inspector or its right-click menu. `domain/link_conditions.py` checks them (bad
values are a warning and count as none) and writes the `tc … netem` line;
`services/link_conditions.py` puts it on both ends of the link. Values apply
each way: a 40 ms delay adds about 80 ms to a ping.

- **One helper per change, not one per link.** The netns driver's `commands`
  mode runs every `tc` from the tools image, so node images need no `tc` and a
  large lab costs one container.
- **The running lab follows the saved design.** `EngineState.links` records what
  each deployed link has; `sync` sets only the difference. It runs as the
  deploy's last step (`links`, only when some link has conditions) and as a
  `link_conditions` job after any save that changes them: the editor's
  `PUT …/link-conditions`, a whole save, or the agent's edit. It never blocks
  deploy or destroy. Save & destroy stores nothing about them: the next deploy
  sets them again.
- **Failures never fail the lab.** A Docker host whose kernel has no NetEm, or a
  stopped node, leaves the link as it is; the reason is on the link
  (`conditions_error`), in `/runtime`'s `link_errors` and in the inspector.
- **Every parameter is always named, the rate included.** `tc qdisc replace`
  keeps an earlier rate that the new command omits, and without a rate jitter
  reorders packets, which TCP reads as loss. "No limit" is 10 Gbit/s.
- **Open vSwitch resets queues it does not know** whenever it is reconfigured,
  so its ports are first given the QoS type `linux-noop`.
- **Not covered:** separate values per direction, conditions that change over
  time, and a multi-homed device's extra legs (they are not connections).

Exports: the lab spec has `conditions` on its links, Kathará startup files get
the `tc` lines (for images that have `tc`), and the ContainerLab README lists
the `containerlab tools netem set` commands.

### 5.7d Exercises

A tutorial shows the steps; an exercise names the goals and lets the student find
the way. `domain/exercises.py` is the pure part, `services/exercises.py` the
records, `services/exercise_runs.py` what runs in a lab.

- **A goal** is met by a *check* (can one device reach another, or not, by ping or
  a TCP port; or a command's exit code or what it prints, error messages left
  out: those often repeat what wasn't found), by a *short answer* that
  matches one of the accepted ones, by a *choice* (every right one picked and no
  other; several right ones make it "pick all that apply"), or by a *person*
  reading a written answer. Once met it stays met (unless it has to
  hold until Submit, see `hold` below); changing how a goal is checked
  asks for a new check, and changing what is accepted compares the answers given
  again. Goals have no order: a student
  works on any of them at any time.
- **Behaviour or configuration.** A reach check sees what the lab does, whichever
  way the student got there. A command check can look at how, e.g. `iptables -S
  FORWARD` on the firewall and a text in what it prints, but it knows one device
  and one tool: the same rule written differently, with `nft`, or on another
  device isn't found. Use it with a reach check, for a goal that names the device.
- **Different for each student** (`per_student`,
  [`domain/exercise_values.py`](../backend/domain/exercise_values.py)). The author names a
  value (a number in a range, a random code, or one of a list) and writes `{{name}}` in
  the instructions, goals, checks, accepted answers, solutions and setup commands; the
  title is everyone's. A student's value is an HMAC of this server's secret
  (`app_settings`), the topology, the person and the name, so nothing is stored per
  student, it is the same each time they start over and in every exercise of the topology
  that has the name, and nobody can work it out. `services.exercises.theirs` is the one
  place that fills them in, and everything a student, the tutor or a check sees goes through
  it. "Try it now" and "Test this exercise" use the author's own, the AI student has its
  own. A try keeps the values it began with (`exercise_tries.own_values`), since the setup
  has planted them in the lab: changing a value's range is for who starts after that. The
  instructor sees them beside the answers and in the CSV.
- **Results only after Submit** (`results_at_submit`, off by default). Until then
  no goal says whether it is met, not even to the tutor: an answer can be changed
  or taken back, `check` is refused (409 `results_at_submit`), and Submit looks at
  every lab goal as the lab is then. It holds the try back only for a goal that
  couldn't be looked at.
- **`hold` goals are checked again at Submit** (a check goal's switch, for
  something the student mustn't break on the way). `submit` always looks at the lab
  first: goals not met yet, and met ones with `hold`. If one isn't met, is no
  longer true (`held: "no"`, shown as `lost`, not counted) or couldn't be looked
  at (`"error"`, still counted, and the instructor sees it), the try goes on
  until the student fixes it or submits `anyway`, which looks again too, so no
  call gets around it. The clock stops at the press, not when the look is over. "Test
  this exercise" checks these goals again after every solution ran.
- **The answers never leave the server.** Exercises have their own tables: a
  lesson copy, an export and the topology's JSON don't hold them. What a student
  gets is built field by field (`student_view`): titles, what is met, a hint
  they opened, an explanation once the goal is met or the exercise submitted.
  Checks and setups are not jobs, since jobs, logs and events are readable by the
  lab's owner. The live lab view leaves out their commands: by command line
  (`domain.exercises.traces`, per node, also as the kernel or the shell rewrites
  it), and in a node the setup touches everything started before the setup ended,
  since what a script leaves behind has a command line nobody knows. The traffic
  they cause does show on its links. One limit: a
  command check runs *in* the device, so its command shows in the device's
  process list for that moment. The text it is compared with stays on the server,
  and reach checks run from the tools image, outside every device.
- **A check that can't run is not a failed goal.** The lab is looked at before and
  after (deploy time and each container's PID); if it changed, or a device is
  down, a command is missing or took over 20 s, the goal says why it couldn't be
  checked and stays as it was. A backend restart ends a check and leaves the try
  untouched. A lab that has just come up is given `exercise_settle_seconds` first:
  while a web server is still starting, "can't reach" would be met by itself.
- **A try** runs from Start to Submit on the server's clock. Going over the time
  limit is recorded and locks nothing. Starting over makes another try and keeps the
  ones before (the first and the newest 19), which the student reads under "Earlier
  tries" and the instructor picks from; they belong to the student and the exercise, not to the lesson copy, so resetting or
  unpublishing a lesson keeps them for the instructor. Deleting the
  exercise, the topology or the account deletes them.
- **The lab is kept at Submit**, for the instructor to open
  ([`services/submissions.py`](../backend/services/submissions.py)). The try ends
  first and never waits for it, nor fails because of it; then a `submission` job on the
  topology's subject saves the running lab as a checkpoint does (§5.5b), so the
  student can't destroy it or start over for those seconds, nor start another exercise
  that prepares the lab: that would end up in the copy, or fail on a paused node. A lab that was saved and
  destroyed is handed in as saved; with neither there is no copy, and the class
  says so. At most two labs are saved at once on the host. Only students' tries have a
  copy: nobody could open another.
  - *It belongs to the try.* Its images are in a repository named after the try, its
    record is `data/submissions/<try>.json`, and they outlive a reset, a destroy and an
    unpublished lesson. At most two per student and exercise stay: `schedule_prune`,
    called once a lab is saved and by whatever deletes tries, removes the copies whose
    try is gone and those between the first and the latest one saved (`dropped`).
  - *Opening one* (`POST /exercises/{eid}/progress/{user}/tries/{n}/lab`) makes a topology
    of the caller's own, with the design, a saved state that Resume starts from, and
    a checkpoint "As submitted". It has its own tags on the images
    (`engine.tag_images`), and an image goes with its last tag, so neither
    deleting that topology nor clearing the try takes anything from the other. The
    next click opens the same one, starting from what was submitted unless it is up or
    has a save of its own. `Topology.submission_of` names the try, and records and
    summaries say whose lab it is (`submission`): a column rather than something in
    `data`, which a published topology's students read and a duplicate carries along.
    Once it is published nobody is told.
- **The student hears that somebody looked.** A review stamps the goal (`reviewed_at`),
  reading it stamps what was read (`seen_at`, `PUT /class/now/feedback`), and what lies
  between is new: `GET /class/now` lists those tries once the instructor has been quiet
  for 20 seconds (they go goal by goal), the view marks the goals, and the lesson's card
  says so (`TopologySummary.work`, which also tells how far the student is: with their
  first try, the one the instructor goes by, and "in progress" only before it is handed in).
- **What is left to grade** shows on the lesson: the topology list gives staff, for
  each topology whose exercises somebody started, how many students handed in and how
  many written answers nobody has read (`results`, `exercises.results_by_topology`).
- **Editing** an exercise students are working on applies at once. `goal_key`
  fingerprints what decides a goal (its check, accepted answers or right choices): change that
  and it is checked anew, reword it and it stays met. A submitted try keeps the
  goals it was submitted with.
- **The lab setup** runs when the student starts, before the clock, in their lab:
  commands in order, commands kept running (marked `AE3GIS_EX`), and everyday
  traffic, which is an ordinary, visible traffic run. A lab deployed again
  is prepared again in the same try. Each setup first ends what the last one in that
  lab left running, its traffic too, whichever exercise it was. A lab has one traffic
  run at a time, so a run someone started themselves is theirs to stop: the exercise
  (or its test) is refused until then (409 `traffic_active`), never started without
  its traffic. One exercise at a time prepares a lab (409 `job_active`). An exercise
  still in progress whose traffic or kept commands ended that way, or whose traffic run
  is over for another reason (stopped by hand, its time limit, a restart), says that
  the lab has to be prepared again (`needs_setup_again`); that starts only what ended,
  since the other commands would undo the student's work or fail the second time.
- **The tutor** is refused on that copy (403 `tutor_paused`) while an exercise that
  leaves it out is in progress. `get_exercises` gives it what the student has on
  their screen (`exercises.agent_view`): the clock, what is met once they are told,
  what they answered, the hints they opened and the explanations they earned. Of an
  unopened hint it learns that there is one, so that it points there; how goals are
  checked and the right answers never reach it. Each message a student sends also
  names the exercises here and how far along they are (`note_lines`): without it, the
  tutor didn't know that one was open beside the chat.
- **An AI student** ([`services/ai_student.py`](../backend/services/ai_student.py)) tries
  an exercise for its author. "Test this exercise" proves that the goals can be met by
  the written solutions; this tells whether somebody gets there with what students are
  given. It works in a scratch lab: a copy of the topology and the exercise, retired from
  the start (`retired_at`), so nobody sees it in a list and `services.lessons` removes it
  however the run ends, after a restart too. It reads `exercises.agent_view` and has a
  short tool list of its own, outside the agent's registry (a command in a device, a
  tutorial, "Check my work", an answer, a hint, `finish`), which is why no check, accepted
  answer or unopened hint can reach it. Out of time or steps (`agent_max_*`) it gets one
  more turn for its report. It uses the tutor's model. Like a check it is no job; its state
  is in memory, and the last report stays on the exercise (`Exercise.ai_try`), never in an
  export, a copy or a student's view. Two at a time per host, since each has a lab up.
- **Accounts off**: the one user writes them and works on them. Those tries go to
  the admin when accounts are turned on.

### 5.7e The live class

What a class is at right now, a word to it, and a pause. `domain/class_live.py` is the
pure part, [`services/class_live.py`](../backend/services/class_live.py) the rest. Both
sides poll (every 5 s): an instructor `GET /class/live`, a student's browser
`GET /class/now`, which is also what says that they are there. An admin looks at one
class at a time (`?instructor=`), since a message and a pause are for one.

- **Who needs somebody** (`attention`) is one reason per student, the most urgent: they
  asked for help, their lab failed, a check can't run, three or more tries at one goal,
  over time, nothing new for ten minutes, or gone with an exercise open. It is meant
  for somebody in the room, so nothing is called stuck for being slow. Beside it, `to_read`
  is the last thing they handed in that has answers nobody read, wherever they went since.
- **Raised hands** reach the instructor outside Live too: staff get them from `/class/now`
  (`hands`).
- **Somebody in their lab.** A student's `/class/now` lists the devices of their lab that
  somebody else has a terminal on (`visits`, from `services/terminals`), and the editor says so.
- **How far in a tutorial** is known in the student's browser only (`PUT
  /class/now/tutorial` after each step; `users.tutorial`, the last one they ran).
- **A message** goes to the class or to one student, whose raised hand it answers. Who
  comes in later still reads it, for 12 hours; who only signs up now, what was said in the
  last 2.
- **A pause** freezes the class's labs (`engine.pause_nodes`: Docker's cgroup freezer,
  so memory and processes stay), stops the clocks of open tries, and refuses a
  student's changes to a lab or an exercise (409 `class_paused`, in
  `api.access.owned_topology`; saving a drawing still works). The refusal comes first
  and the freezing second, and the other way round at the end. A lab that was still
  starting is frozen once it is up (`hold`), a frozen one is thawed for its destroy, and
  a save works either way. The time of a pause is written into each open try when it
  ends (`exercise_tries.pauses`) and counts nowhere: not in the time taken, over time,
  nor "nothing new for".
- It lives in the database and in Docker, so a restart changes nothing about it. A
  forgotten one ends by itself (`AE3GIS_CLASS_PAUSE_MAX_MINUTES`, 60): it would lock
  students out at home. The other ends of connections inside a lab are frozen too, but
  anything that talks to the outside may give up in a long pause.
- **Stop labs** saves (if asked) and destroys every lab of the class, three at a time,
  as ordinary destroy jobs.
- **A lab somebody else stopped.** A destroy job says who asked for it (`params.by`), so
  `/class/now` can list a student's labs that are down now and that somebody else took
  down in the last 12 hours, and whether each was saved. What they did themselves is
  never news, in whichever of their tabs.

### 5.8 Benchmarks

`services/benchmark.py` (kind `benchmark`, subject `benchmark`: one at a time,
the benchmark owns the host) runs one of four **kinds** (`domain/benchmark.kind_of`):

- **sweep**: a topology through growing `scale` steps (× `repetitions`), up to
  the first step that fails;
- **adaptive**: a climb whose next scale follows from the last step's memory
  per node until memory peaks near full. A step that fails because the host ran
  out is retried lower (`retry_scale`: a share of a start that was too big,
  else halfway to the best pass), and the climb stays below it;
- **census**: one step per catalog type · image, its nodes as the client hosts
  of a small campus. Images that can't run here are recorded and skipped, and
  no outcome stops it;
- **matrix**: one deployment, then every combination of traffic `axes` (a cell
  each, in a seeded shuffled order, after an idle gap), then one destroy.

The topology is generated (`domain/generator.py`: a servers subnet behind a
core router, client /24s of up to 230 hosts behind their own routers, access
switches under a distribution switch; at most 64 client subnets; hosts plain,
mixed by weight, or drawn from random type/image pools) or an existing one
repeated. One monitor session records the host and every container for the
whole benchmark (after `rest_s` at rest). A step is a composition of shared
helpers (`_place`, `_reference`, `_deploy`, `_ready`, `_settle`, `_hold`,
`_finish`, `_teardown`); on the monitor's timeline:

```
quiet (the last teardown drains) → pre (nothing deployed) → deploy job → network
ready (every host pings its gateway and a far host, through the driver) → settle
(idle) → hold (traffic run, or idle) → destroy job
```

Stop criteria (`domain/benchmark.py`): host memory or memory stalls (PSI)
over their limits for 3 sweeps, a node OOM-killed or gone, the collector
falling behind its interval; a failed, partial or slow deploy; unreachable
hosts; traffic that did not get through. A step whose deploy would cross the
memory limit (by the previous step's cost per node) is not started: deploys
cannot be interrupted. Metrics per step come from the windows: **marginal
memory per node** (host memory used in `settle` minus `pre`, per node: shims,
VDE switches and kernel included) beside the containers' own cgroup memory,
Docker's own processes per node, deploy phases, time to network ready,
destroy time, host CPU/memory/PSI under load, and the traffic run's totals
(delivered/asked, RTT and jitter percentiles, loss, the slowest flow). Results:
`benchmark.json`, `results.csv`, `report.md` (per kind: step table, census
table, matrix grids), the monitor's CSVs (with a `step` column), and each
traffic run's summary under `traffic/`.

Headless: `bench.sh` (`backend/scripts/bench_suite.py`, stdlib only) runs a
suite (`backend/benchmarks/suites/`: specs from `backend/benchmarks/specs/<category>/`)
on a host. It brings the backend up in bench mode at the commit, builds the
images, keeps the host awake, restarts Docker before each benchmark (leaked
taps and memory otherwise skew the next), passes a census's usable images to
random climbs and a climb's ceiling to the next run, and writes a manifest,
the reports and a summary per host. `backend/scripts/bench.py` runs one spec.
`docs/benchmarks/` explains the method.

### 5.9 Node web-UI relay

A lab node's HTTP view (the ICS `process-sim` status page on :8000, an HMI
console on :8080) lives on an IP inside the Kathará lab, which the backend can't
reach directly — it has only the Docker socket. `api/webui.py` relays it:
`GET|POST /topologies/{id}/webui/{node}/{path}` resolves the port (the
container's own `webUiPort`, else the catalog type's `catalog.web_ui_port`),
`docker exec`s a buffered `curl` against `127.0.0.1:<port>` *inside the node*
(`engine.exec_output`, the buffered sibling of `exec_stream`), and relays the
response — injecting a `<base>` and rewriting root-absolute `src`/`href`/`action`
so assets load back through the relay. It rides the existing `/api` proxy, needs
no host ports and adds no container, so the lab stays isolated; the frontend
shows it in an iframe dock tab (`features/webui`). It suits server-rendered pages
(what the ICS images serve); a port-publishing proxy for complex apps/websockets
is the deferred upgrade. Deploy-gated, and owner-level like every runtime
route (§5.10). In classroom mode the iframe's pages can't send a bearer header,
so `WebUiPanel` first calls `POST /auth/webui-cookie`: an HttpOnly,
SameSite=Strict cookie scoped to `/api/v1/topologies/` that only the relay
routes accept.

### 5.10 Accounts and access

The instance runs on one machine; staff and students use it from their own
browsers. **Accounts are off by default**: every caller is an admin
(`services.accounts.OPEN_ADMIN`), no login page, the tests' default.
`AE3GIS_ADMIN_PASSWORD` (or, on its own, `AE3GIS_ADMIN_TOKEN`; the older
`AE3GIS_INSTRUCTOR_*` names still work) turns them on.

- **Who.** Three roles, each with everything the next one has:
  - **admins**: the host (registries, the labs on it, reconcile, purge,
    benchmarks), the staff accounts, and every topology and lab;
  - **instructors**: their own topologies, their class, their students' work,
    publishing lessons to their students, and image builds;
  - **students**: their own topologies and copies of their instructor's lessons.

  One admin comes from the environment (`env_managed`), kept in step with it at
  every start (`bootstrap_admin`; a changed password signs them out everywhere;
  the username is `AE3GIS_ADMIN_USERNAME`, else the existing row's, else
  `admin`). Admins create the other admins and instructors (`/users`); a new
  account, like any password reset, gets a temporary password shown once, which
  must be replaced at the next sign-in (`must_change_password`: until then the
  API answers 403 `password_change_required` outside `/auth/*` and WebSockets
  close with 4003; the UI shows a "Choose a new password" screen). Passwords are
  scrypt (`domain/passwords.py`, stdlib); a sign-in is an opaque token whose
  sha256 is a `sessions` row (7-day TTL). Repeated failed sign-ins, and wrong
  join codes, get 429 for a while (`LoginLimiter`, in memory), counted per
  address. Behind nginx that is the one nginx saw: `proxy_hops` says how many
  proxies to believe in `X-Forwarded-For`, and only the production compose sets
  it, since elsewhere the backend's own port is open. Tokens in addresses stay
  out of the logs (`api/request_log.py`, `nginx.conf`).
  `AE3GIS_ADMIN_TOKEN` is a static admin bearer for scripts.
- **Classes.** Every staff member has one class (`classes`: a join code unique
  on the instance, a sign-up switch; one per staff member for now, the table
  is shaped for several). Students sign themselves up with the code while that
  class has sign-up open (library → Students → `PUT /class`), which sets their
  `users.class_id`. An instructor sees and manages their own students; an admin
  every student, and any class's sign-up (`/class?instructor=`).
- **How a request authenticates** (`auth.py`): `Authorization: Bearer`, or
  `?token=` on GET only (download links, the pcap stream) and on WebSockets,
  or the web-UI cookie on the relay only. `current_identity` is the dependency;
  `require_staff` and `require_admin` add the role. `tests/test_route_auth.py`
  fails any `/api/v1` route that does not resolve the caller.
- **What they may do** (`api/access.py`). Every topology has an owner
  (`topologies.owner_id`; NULL only with accounts off, and the environment's
  admin adopts those rows when accounts are turned on). *Own* level (edit,
  delete, deploy, runtime, events, jobs, captures, traffic, monitors,
  scenarios, web UIs, terminals): the owner, the staff member whose class the
  owner is in, or any admin. *View* level (record, export, copy): own, or a
  student whose instructor published it. Staff topologies are private to their
  owner and the admins (sharing lessons between staff is deferred). A caller
  gets 404 for what they can't see and 403 `not_owner` for an own-level call on
  a lesson. Jobs follow their topology; build and sync jobs are readable by
  all, cancelling a build or source sync is staff's, a registry sync,
  benchmark or purge an admin's.
- **Published → lesson copy.** A lab is one per topology record
  (`lab_name(id)`, subject `topology:<id>`), so students never deploy their
  instructor's record: `POST /topologies/{id}/copy` gives a student their
  lesson copy (one per lesson, reopened after), remembering `source_id`,
  `source_version` and `source_fingerprint`; they reach it only from the lesson's
  card. Tutorials and scenarios live in `data`, so they travel with the topology.
  Only a staff member's topology can be published (409 `not_publishable` for a
  student's).
- **A lesson that changed.** Nothing reaches a copy by itself. Its fingerprint
  ([`domain/lesson_update.py`](../backend/domain/lesson_update.py)) has one digest of
  the lab and one per piece of text, taken when the copy is made or reset;
  compared with the lesson's now, it says what there is to take (`update` in
  summaries and `/runtime`: `kind`, `parts`, an `id` that holds until the next
  change). Where devices stand, link ids and the like are not a change; a copy from
  before fingerprints counts as a changed lab.
  - `text` (tutorials, scenarios, name, description, notes):
    `PUT …/lesson-text` puts the new words into the copy at any time. The design, a
    running lab, its saved state, the student's traffic flows and a name or
    description they changed themselves stay. It is a `PUT` because a paused class
    may still use it. 409 `lab_changed` when the lab changed as well.
  - `lab`: `POST …/reset` (lab down; also "Start over" in the UI) replaces the copy's
    data and discards its saved state. With the lab up, `POST …/destroy?reset=true`
    does both in one job (`reset` step), so a closed tab can't leave it half done.
    Exercise tries and checkpoints stay.

  The instructor's save of a published topology answers `copies_behind`, the number of
  copies that now have something to take; Students → "Follow a lesson" shows whose.
- **Lesson copies live and die with publishing.** Unpublishing or deleting a
  lesson retires its copies (`topologies.retire_copies`: `retired_at` set, hidden
  from everyone at once, not counted in the lab cap); `services/lessons.py`
  then, in a runner background task per copy, waits for a running job,
  destroys a lab still up (without saving) and deletes the row and its
  saved-state images (`resume` at startup finishes what a restart cut off). A
  republished lesson starts students afresh. `?duplicate=true` (or copying
  one's own lesson copy) makes an unlinked duplicate in *My topologies*, which
  outlives all this.
- **Staff leave without loss.** Removing a staff member
  (`DELETE /users/{id}?transfer_to=`, default the caller) moves their
  topologies (running labs keep running) and their class's students to another
  staff member's class, so their lessons and the students' copies stay linked.
  Their join code goes along with its sign-up state if that class has none yet;
  otherwise it stops working, and the dialog says so before. Nobody removes themselves or the environment's admin, and there is always an
  admin.
- **Capacity.** Every lab runs on this host's Docker.
  `AE3GIS_STUDENT_MAX_LABS` (default 1) caps a student's labs that hold
  containers; the deploy checks it under the runner's admission lock, so it
  cannot race. Staff have no cap. The library's Students section (and Running)
  lists the caller's students' labs (an admin: every lab) and destroys them.
- **The UI** (`lib/permissions.ts`): components ask for a capability
  (`authorTutorials`, `manageImages`, `publish`, `manageClass`,
  `manageRegistries`, `manageHost`, `manageUsers`), never a role. Instructors
  get the first ones, admins all, students none, so they run tutorials and
  scenarios without authoring them — a UI limit (it only affects their own
  copy), not a security boundary.

### 5.11 The agent: one tool layer, MCP, and in-app runs

An agent can do what its user can do, through **one curated tool layer**
(`services/agent/tools/`) that two transports share:

```
external agent ──MCP (streamable HTTP, Bearer)──▶ services/agent/mcp.py ─┐
browser sidebar ──REST + WS /api/v1/agent──▶ services/agent/runner.py ───┴─▶ tools ─▶ services + api/access.py
                                                  │ provider.complete()
                                                  └─▶ services/agent/llm/{anthropic, openai_compat, fake}
```

- **Tools** (`tools/base.py`): an async handler over a pydantic input (its JSON
  schema is what the model sees, `$ref`s inlined), calling the existing services
  and the plain access functions in `api/access.py` (`check_view`, `check_own`,
  `check_job`) — a tool never re-implements permissions, so it can do exactly
  what the same user could do through the API. Each has a **tier** (`tutor`:
  read-only, also offered to students; `full`: staff; `admin`), a **risk**
  (`read` / `write` / `risky`) and a **surface** (`app` tools drive the browser
  and are not served over MCP). `tools_for(identity, mode)` is the caller's list,
  sorted (a stable list keeps prompt caches warm). About 30 tools, task-sized
  rather than one per endpoint: models choose poorly among ~100 near-duplicates,
  and raw endpoint payloads (pcaps, samples) are too big to read. Results go
  through `domain/agent_views.py` (an outline with every id in `[brackets]`,
  digests of jobs, runtime, packets; ~8 KB per result).
- **Datasets** (`tools/datasets.py`, tier `full`): `list_datasets` (recipes and
  recent recordings), `draft_dataset` (create or replace a recipe in the
  `DatasetRecipe` shape, capture groups included: ids filled in, devices,
  subnets and sites checked through `expand`, saved with the topology's
  version, then shown in the Datasets panel), `record_dataset` (a stored
  recipe by id or name, through `recording.start_recording`; its view opens in
  the dock) and `get_dataset` (status, what each group captured, activities,
  the latest build's label counts per group, files and download URLs: whole,
  per group, tables only). All `write` or `read`, so no approval; stopping is `stop_run`.
  `agent_docs/datasets.md` teaches the shape through `read_docs`.
- **Exercises** (`tools/exercises.py`, tier `full`, for whoever may write them):
  `read_exercise` (one whole, answers included, with the last AI student's report),
  `draft_exercise` (an exercise or a new version of one, its devices checked, sent to the
  form in the user's browser and **never saved**: students of a published lesson would
  see it at once, so that step stays with the person who read it; `app` surface only) and
  `test_exercise` (the author's own "Test this exercise", waited for).
  `agent_docs/exercises.md` teaches what makes a good one.
- **Editing** is `domain/topology_edit.py`: typed operations (`add_subnet`,
  `add_device`, `connect`, `update`, `remove`, tutorial and scenario ops) applied
  to the opaque dict, all or nothing, mirroring the editor's store actions
  (`add_subnet` brings its router and switch, `add_device` takes the next free
  address, `connect` across subnets goes router to router, `remove` cascades like
  `deleteItems`). A later op names what an earlier one made as `$N` / `$N.router`.
  New entities get no position: the editor's `normalizeTopology` places them.
- **MCP** (`mcp.py`, the official `mcp` SDK, stateless JSON mode) at
  `/api/v1/mcp`: each request is resolved from its `Authorization: Bearer` like
  any API call (open admin with accounts off), `tools/list` is that caller's
  tools, annotations mark read-only and destructive ones (approvals are the
  external client's). Staff mint **API tokens** for it (`/auth/tokens`,
  `services/api_tokens.py`: a `sessions` row with `purpose` `api`, 90 days, ended
  by a password change).
- **A run** (`runner.py`) is a stoppable job (kind `agent`, subject
  `agent:<chat>`): model → tools → model until the model is done, the user stops
  it, or `agent_max_steps` / `agent_max_run_seconds` is hit. It re-resolves its
  user at start and never holds a token. A **risky** call publishes an
  `approval` and waits for the owner (`POST …/approvals/{call}`), a stop or
  `agent_approval_timeout_s`; a chat can auto-approve (deletes always ask). A
  message sent during a run is appended to the chat and read at the next turn
  (steering). Every call in an assistant turn gets a result row (run, declined
  or skipped), so a stopped chat continues. The live channel carries text and
  thinking deltas, tool start/output/end, approvals, persisted rows (`message`)
  and `ui` actions (open a topology, select, open a dock view, arrange, reload a
  topology the agent changed); `/api/v1/agent/ws/{chat}/{job}` serves it.
- **Chats** (`agent_chats`, `agent_messages`, append-only) store a
  provider-neutral transcript (`content`) plus the provider's own record of an
  assistant turn (`provider_raw`), replayed unchanged to that provider: Claude's
  thinking blocks must come back exactly as they were. A user message carries
  the context line (open topology, scope, selection, and what the server knows about
  it: whether the lab is up, a student's tutorials and exercises; from an author the exercise
  they have open, with the form as it is while it isn't saved) in the message, never the
  system prompt, which stays byte-stable for caching. Access follows the topology
  rule: the owner, the owner's instructor and admins read a chat; only the owner
  drives it.
- **Providers** (`llm/`): Claude through the Anthropic SDK (streaming, adaptive
  thinking, effort per mode, a cache breakpoint on the system block plus
  automatic caching, `eager_input_streaming` tool input validated before any
  tool runs, server-side refusal fallbacks — security-lab work can trip the
  cyber classifier); any OpenAI-compatible endpoint (Ollama, vLLM, LM Studio:
  streamed tool calls assembled, the oldest tool output trimmed to fit
  `agent_context_tokens`, tool-call ids made unique); a scripted fake for tests
  and UI work. `AE3GIS_AGENT_PROVIDER` picks one (`off` by default).
- **Modes**: `full` for staff (and accounts off); `tutor` for a student whose
  class has `tutor_enabled` (off by default): read-only tools, a hints-first
  prompt, smaller step cap, and the panel says their instructor can read it.
- **Explaining a command** (`explain.py`, `POST /agent/explain`) is one model call
  with its own prompt, no tools and no chat, for whoever has the agent or the
  tutor. The command comes inline (it may not be saved yet), with the ones typed
  into the same terminal before it: after an `ssh` or a `python3` the same line
  means something else. The prompt explains what is written and gives away no
  result, so it does not undercut the tutor's hints-first rule: the student
  already has the command. Nothing is stored; the caller keeps the text (§6.6).
- **A question about a command** is not that: it is a tutor chat like any other
  (saved, listed, read by the instructor), only shown under the step (§6.6). The
  message's context carries the `step`: its command, the ones before it and the
  explanation on screen. The tutor answers what the command means directly, and
  keeps to hints on what it finds and what comes next.
- **Tool output is data.** Lab nodes are often hostile by design; the prompts say
  so, and the approval gate plus per-user permissions are what actually bound an
  injected instruction.

## 6. Frontend

### 6.1 One canvas, projected

The old editor had three near-identical React Flow views. Now there is one
canvas and a **pure projection** of the topology into it:

```
URL (/t/:id/site/:siteId/subnet/:subnetId)  →  Scope
                                                  │
store.topology + store.expanded + containerStatus + selection
                                                  │  canvas/projection.ts  project()   ← pure, tested
                                                  ▼
                         React Flow nodes/edges (site | subnet | device | group)
```

- **Scope** is the drill-down focus and comes *only* from the URL, so any view
  is linkable and survives reload. `resolveScope` falls back up the chain when a
  deep link is stale; `defaultScopeFor` opens single-child topologies deeper.
- **Expanded** ids render as group nodes with their children inside. This is why
  the same data can show one, two, or three levels at once: **nothing is nested
  in the data model — nesting is a rendering decision.**
- **Edges re-target.** An inter-subnet link attaches to the gateway routers when
  both subnets are expanded, and to the subnet nodes when they are collapsed, so
  a link always lands on something visible.
- **Positions** live on the entities. Container positions are relative to their
  subnet, so LAN scope and an expanded group share the same numbers;
  `toStoredPosition` converts back when a node is dragged inside a group.
- **Opening a card in place makes room.** What is below the group moves down and
  what is beside it right, as far as needed (`layout/makeRoom.ts`). Nobody asked
  for that change, so `arrangeQuietly` leaves no unsaved mark and no undo step; the
  new positions go with the next save. All of it is `expandInPlace` (`layout/expand.ts`).
  A student's lab of up to `SMALL_LAB` devices opens that way by itself: their tasks
  name devices, which a new student can't know are inside the subnets.

- **The keyboard's place** on a device or link is a neutral ring (`styles/reactflow.css`),
  apart from the accent of what is selected and the colour of what is busy.

Because `project()` is pure, canvas behaviour is unit-tested without rendering
anything (`canvas/__tests__/projection.test.ts`).

### 6.2 State

One Zustand store (`store/index.ts`) built from slices:

| Slice | Owns |
|---|---|
| `topology` | The document, `dirty`, and every id-based mutation |
| `document` | Backend id, `version`, deploy status, live `containerStatus`, `activeJob`, `diagnostics` |
| `view` | Selection, `expanded`, theme, icon style, tool, panel layout, zoom, open dialogs/sheets |
| `dock` | Dock tabs: terminals, captures, traffic runs, monitors (`openTerminal` wraps it) |
| `tutorial` | Tutorials UI: section open, open tabs, Edit toggles, steps run, explanations asked for and chats opened under a step this session (not saved, not undoable) |
| `activity` | Captures, traffic runs and monitors in progress (from `/runtime`) |
| `catalog` | The fetched node catalog |
| `images` | The `GET /images` report |
| `auth` | Accounts on or off, sign-up open, the signed-in user, sign-in status (flows in `features/auth/actions.ts`; the token itself lives in `api/session.ts`) |

- Undo/redo via `zundo`, tracking **only** `topology`; loading a topology resets
  history.
- `store/normalize.ts` runs on every load and import: fills missing connection
  ids and node positions so older saved files keep working.
- **Runtime status never enters the saved document.** It lives in `document`
  and is merged in at projection time.

### 6.3 Shell

`shell/` is the frame: top bar, sidebar (palette + explorer tree), inspector,
dock, status bar, command palette (<kbd>⌘K</kbd>). The right column holds the
inspector and, while open, the Tutorials section stacked above it (each
closable on its own; one structure for every combination, so toggling one never
remounts the other). The dock (`features/dock/Dock.tsx`) holds typed tabs
(terminal, capture, traffic, monitor) that stay mounted, so live streams keep
buffering while another tab is shown. Its tabs are a tab list: <kbd>Tab</kbd> reaches
the one shown, arrows move, <kbd>Delete</kbd> closes, <kbd>Enter</kbd> goes into a
terminal. A terminal takes every key but two kinds (`lib/keyboard.ts`): on a Mac the
app's <kbd>⌘K</kbd>, <kbd>⌘S</kbd>, <kbd>⌘B</kbd> and <kbd>⌘I</kbd>, which no shell sees,
and everywhere <kbd>Ctrl+Shift+E</kbd>, which goes back to the dock's tabs; the dock and
the terminal's accessible description say so. A terminal one opens takes the keyboard
(`terminalToFocus`), one a tutorial or the agent opens doesn't. The minimap is hidden
while the canvas is low, as with the dock open on a laptop. A click on a note or a card in the
right column or the dock leaves the focus on the page, where plain keys are the canvas's (`V`,
`L`, Delete): those panels carry `data-own-keys`, and after a click in one the canvas leaves
the keys alone until it is clicked itself. What a dialog was opened from gets the keyboard back
(`ui/returnFocus.ts`), or the nearest `FOCUS_HOME` when that button is gone.

The top bar is a CSS *container*: what it folds away (names of buttons, undo,
search) depends on the room left beside the agent panel, not on the window. It
shows a stopped device on the status badge, and buttons for the tutorials and
exercises a topology has while their panel is closed. Opening a topology also
opens what there is to do in it (`features/exercises/useLessonStart.ts`): the
exercise whose clock is running; for a student, else, its tutorials or exercises.

Who opens a section from a menu or ⌘K wants to work in it, so the keyboard goes there
too (`shell/goToSection.ts`; the agent panel: its question box). The side columns keep
the width they were given: where there is no room for it, beside the agent panel or in
a small window, they are narrower only while that lasts (`useColumnWidths`).

`features/` holds the vertical slices: `deployment` (actions, runtime polling,
validation and plan hooks, deployed interfaces, link conditions sent as they
change: `linkSync.ts`, and `NotInLabBanner`: what was drawn or deleted since the deploy, which the
running lab doesn't know), `topology` (dialogs,
add-entity flow), `terminal`, `capture` (start dialog, live packet table,
Wireshark commands), `traffic` (flows, a pattern or everyday traffic, live totals and per-flow
charts via `ui/charts/TimeSeriesChart` on uPlot, run summary), `monitor`
(node selection, host / group / per-node charts, loaded history then live
sweeps), `runs`
(history sheet), `dock`, `images`, `purdue`, `system` (labs dialog),
`tutorials` (§6.6).
`ui/MultiSelect` picks node sets. The canvas badges captured links and busy
nodes from `activity` through `project()`.

### 6.4 Talking to the backend

Everything goes through `src/api/client.ts`, typed from the generated
`schema.d.ts`. In classroom mode it adds the tab's session token
(`api/session.ts`: sessionStorage per tab, so a staff tab and a student
tab can sit side by side; localStorage with "keep me signed in") as a bearer
header and as `?token=` on WebSocket and plain-link URLs; a 401 signs the tab
out. Routes other than `/login` sit behind `app/RequireAuth.tsx`. Polling is a single `GET /runtime` call, paced by what is
happening: fast while a job runs, slow while deployed, stopped when idle.

### 6.5 Themes and icon styles

Two independent choices, both persisted with the UI prefs (`ae3gis.ui`) and
picked in the top bar's Appearance menu or <kbd>⌘K</kbd>:

- **Theme** — how everything looks. Each theme is one CSS file in
  `styles/themes/` defining every color token under `[data-theme='<id>']`,
  plus any override of the shared tokens in `base.css` (fonts incl.
  `--font-display`, radii, `--glow`, `--glyph-filter`, `--edge-stroke`).
  `app/themes.ts` only names them (id, label, light/dark `scheme`, which drives
  `color-scheme`, React Flow and toasts) and lists opt-in `effects` a theme
  needs JS for; components ask `effectsFor(pref)`, never a theme id. The
  selectors have no `:root` qualifier, so any element can wear a theme's
  tokens: the menu swatches and the gallery are painted by the theme itself.
  Things that cannot use the cascade read tokens as values: xterm
  (`--terminal-*` colors, `--terminal-font`, `--terminal-font-size`; it
  re-fits once a new font loads) and uPlot (`--chart-N`).
  Components carry no-op **hooks** a theme may style (listed in `base.css`):
  `ae-glyph`, `ae-panel-header`, `ae-panel-title`, `ae-label`, `ae-brand`,
  `ae-breadcrumb`, `ae-node` / `ae-node-tag` with `data-node-type` and
  `data-capturing`, `ae-deploy-status` with `data-deploy-status`, and
  `data-variant` on every Button. Those flourishes follow `<html>`'s theme
  only (a nested preview takes the tokens, not the flourishes).
  **Stone** (warm-gray light) and **Dusk** (mid-tone slate) are
  token-only, low-glare themes between Light and Dark.
  **Neon**: cyan-on-black glow, monospace, square, title-bar strips, faint
  scanlines. **Hacknet**: Neon's panels with phosphor-green highlights, VT323
  text (scaled with `font-size-adjust`, which `.xterm` resets: xterm sizes its
  cells from the font it asks for), Press Start 2P titles, Share Tech Mono in
  the terminal, a CRT
  overlay (scanlines, vignette, rolling band), the breadcrumb as a shell
  prompt, `[ BRACKETED ]` primary buttons, log-line toasts, a red "trace"
  while deploying, glitches on landing and hover, bracketed node cards, a
  target lock plus name/IP decrypt (`useDecrypt`) on the selected node,
  attackers tagged `YOU`, red brackets on captured nodes, and packet dots on
  live links. Motion only runs without `prefers-reduced-motion`.
- **Icon style** — how device glyphs are drawn: `catalog/icons/` holds
  Classic (the original set and everyone's fallback), Netmap and Line (Lucide),
  listed in `registry.ts`. `NodeGlyph` draws in the current style, so call
  sites never change. A style also sets the stroke width of every Lucide icon
  through `LucideProvider`.

`index.html` applies the stored theme before first paint. A stored id that no
longer exists falls back (theme → the OS's light/dark, style → Classic).
`app/__tests__/themes.test.ts` checks every registered theme defines every
color token of `light.css`.

---

### 6.6 Tutorials

A tutorial is a Jupyter-like notebook an instructor writes and a class steps
through: Markdown notes and command cells, each command on one node. It lives in
the topology (`topology.tutorials: Tutorial[]`, cells `{kind: 'markdown', source}`
or `{kind: 'command', containerId, command}`), so it saves, exports and imports
with the design and the backend never reads it. Authoring is ordinary undoable
topology editing (`topologySlice`); a command on a deleted node is kept and
flagged, not scrubbed, so its text isn't lost.

Running a command **types it into that node's normal terminal** (its dock tab,
`term:<containerId>`) through the session's `runCommand` — the same path as
keystrokes — so a later step runs inside whatever an earlier one started: `ssh`
in one cell, `ls` on the remote host in the next. This is the difference from
the scenario runner (§5.7a), which runs each step as its own background exec.
It is step-by-step only (a cell's ▶ or **Next step**, the command after the one
run last). Running needs a deployed lab but not a save: the text comes from the
editor.

**Cell status.** The shells AE3GIS opens print prompt markers (§7.3), so a
session knows when a typed command starts and when the prompt is back. A cell
shows *running* (with a Stop that sends Ctrl-C), then ✓ or `exit N`. A command
typed into something that already holds the shell (the `ls` after an `ssh`), or
on an image that prints no markers, is only *sent*: nothing is claimed about how
it went. A cell of several lines is typed one line at a time, each when the shell
asks for it: typed together, a program that reads its input (`nmap`, `ssh`) would
swallow the lines after its own. Stop drops the lines not typed yet.

**Explain.** A command cell can carry an `explanation` (Markdown: a sentence, then a
line per option), opened under the command by one icon beside Run; nothing takes
room until it is clicked. The icon is a hint (a light bulb) where there is an
explanation, the AI's mark where there is none but the caller can get one, and
absent otherwise. The author generates it in edit mode and edits it there; it saves
with the topology like any other text. It belongs to its command: changing the
command removes it in the same undo step (`updateTutorialCell`, and `update` in
`domain/topology_edit.py` for the agent), so a student never reads about an older
command. A student with the tutor can have one written where there is none; that
text is theirs for the session (`tutorExplanations`) and never enters the topology.

**Questions under a step** (`AskTutor`), for a student with the tutor, go to the
tutor's ordinary chats (§5.11) rather than to a second, unseen tutor: the first one
opens a chat named after the command, the answers show in place, and the same chat
is in the tutor's panel, where the instructor reads it too (the box says so). Which
chat belongs to which step lasts for the session (`stepChats`). The tutor only
reads, so a question asked here doesn't pause editing as one from the panel does.

**The lab, live.** While the Tutorials panel (or Datasets or Exercises) is open on a deployed lab the
canvas follows the lab (§5.7 "Live lab view", `features/pulse`): a link is a
solid line, and dashed and moving, in the direction of the traffic, only while
it carries any (two thin lines moving opposite ways when it flows both ways); a device with something running wears a steady ring and a small
chip naming it (`zeek +1`), and a collapsed subnet or site card shows one dot
per busy device inside. Each node a tutorial names has one colour
(`features/tutorials/colors.ts`, the theme's `--chart-N`, in order of first
use): the bar on its cells and its ring on the canvas match. Busy nodes the
tutorial does not name use the accent. Dashes mean traffic and nothing else, so
edge variants differ by width only.

**Where links run** (`canvas/edges/routing.ts`, pure). A link is always a straight
line between its two cards, passing under any card on the way. One between subnets
or sites that would lie on top of another link is moved 8 px to the side, since
otherwise traffic on one would look like traffic on both; several links between the
same two cards run side by side the same way. A label sits where it covers no card,
as near the middle as can be, and is drawn larger on a map zoomed out (`labelScale`).

**Lab setup** (`tutorial.setup`, `features/tutorials/setup`): what the lab needs
before the first step. *Steps* (`{containerId, command}`) run headless, in
order, when the student clicks **Configure lab**: one scenario run tagged
`tutorial-setup:<id>`, ending at the first failure. *Background traffic* rows
(`{kind, from[], to[], …}`: every sender to every destination) start after it
and by one switch: a `command` row runs its command on each sender (once per
destination when it names `{to}`, replaced by the destination's IP) as a
background run tagged `tutorial-traffic:<id>`; `iperf3` rows
(`clients_to_servers` patterns) and `everyday` rows (`{service, pace}`, seed 1,
so every student's lab sees the same) share one ordinary traffic run, and an
everyday row says which destination does not answer. Nothing is kept in the
browser: "configured" is a tagged run newer than `/runtime`'s `deployed_at`,
and the traffic state is `/runtime`'s activity, so a reload keeps both and a
redeploy starts them over. The block is one row until opened (it opens itself
when a step fails); the author edits it in the notebook's Edit mode.

- **UI** `features/tutorials` (lazy-loaded with `react-markdown` + `remark-gfm`;
  raw HTML is never rendered, so an imported tutorial can't inject markup):
  opened from More → Tutorials… or ⌘K; a tab per open tutorial plus the
  topology's list; an Edit toggle (off: a clean read/run view); a ● on a tab
  whose tutorial differs from the last save (identity check against
  `savedTopology` — immer copies only what an edit touches).
- **Progress** (which steps ran, when, and each cell's status) is in the `tutorial`
  slice. Which steps ran and how they ended is also kept in the browser as long as the same
  lab is up (§6.10), and which tutorials are open for as long as the tab is. It resets when
  another topology is opened. A step clicked gives its terminal the keyboard, one run with a
  key doesn't.
- **New text.** Taking what the instructor rewrote (`showNewText`) opens the tutorial at its
  first change, with each note and step that is new or changed marked until it is closed
  (`model.rewritten`).

### 6.7 The agent sidebar

`features/agent/`. `AgentFrame` (in `app/RequireAuth.tsx`) puts the panel to the
right of every signed-in page, in one structure whether it's open or not so
opening it never remounts the page; ⌘J, the top bars and ⌘K toggle it.

- **State**: the frame (open, which chat, the editor lock) is the app store's
  `agent` slice; chats, messages and the live run (streamed text, tool calls,
  approvals) live in `agentStore.ts`, a small store of their own — they change
  with every token and nothing there is persisted or undoable.
- **Streams** (`stream.ts`): one WebSocket per chat with a run, outside React like
  terminal sessions, so a run survives closing the panel or a reload (the chat
  list re-follows running chats). `ui` events go to `uiActions.ts`, only in the
  chat owner's browser.
- **The editor lock**: while a run works in the open topology (`agentLock`), the
  editor is read-only. `store/index.ts` wraps every topology mutation and
  undo/redo in one guard (the agent's own browser actions pass through
  `asAgent`), the canvas and top bar get `readOnly`, and `AgentWorkingBanner`
  offers the chat and Stop. Sending a message saves the editor first.
- **Live sync**: the agent's edits arrive as `topology_changed`;
  `refreshFromServer` takes the server copy as **one undoable step**
  (`applyRemoteTopology`), never over unsaved edits. Status polling does the same
  when `/runtime` reports a newer version (before, it adopted the number without
  the data, so the next save silently overwrote the other change).
- **Rendering**: Markdown replies (`features/tutorials/Markdown`, no raw HTML), a
  `ToolCard` per call (label and one-line summary from `toolText.ts`, live
  output, result, inline Allow/Decline), results paired with their own assistant
  turn (some model servers repeat call ids). `chatRows.ts` folds consecutive
  steps that finished fine into one "✓ N steps" row; a running, failed or
  waiting step, text or a note breaks the run, and a drafted exercise keeps its card,
  which opens it in the form again.
- **A quiet panel**: a new chat shows a line and a few chips that fill the
  message box (never send); the chat's settings (Full auto, rename), the external
  agent and the model sit in the header's ⋯ menu, the topology in a subtitle.
- Staff read a student's chats **in the student's topology**: on a topology owned
  by someone else, `useOwnerChats` loads its owner's chats there (`GET
  /agent/chats?owner=&topology_id=`, the same read rule) and the panel's History
  gets an "alice's" tab (a dot on the button, a line on the welcome); they open
  read-only. A student's topology card on their page shows the count and opens
  the topology on that tab (`openOwnerChats`). `ConnectAgentDialog` (user menu,
  the panel's ⋯) gives the MCP endpoint, API tokens and Claude Code / OpenCode
  setup.

### 6.8 The Datasets panel

`features/datasets` (staff: `useCan('generateDatasets')`; More → Datasets… or
⌘K). It shares the right column with Tutorials (one at a time; the panel id
stays `tutorials` so saved sizes survive) and opens the live lab view like
them. A recipe (a "dataset" in the UI; each run of it is a "recording") is a
name and notes, then numbered cards (`cards/`), the workflow in order: 1
Capture groups, 2 Activity, 3 Labeling, and 4 Recordings once there are any
(`RecipeRecordings`). Each card says in one line what it is for (`Card`
`step` + `subtitle`), and an empty one says what to do with buttons that do
it (`EmptyHint`): "Every device" (a group of every subnet) or a group from the
canvas selection; Command, Traffic, Wait or a scenario phase.

Field names are short; what a field does is in a tooltip on its name
(`parts.tsx`: `FieldLabel`, `Field`), and settings few recipes need fold away
under "More options" (`Disclosure`, which says how many inside are set).
Devices, groups and subnets are picked the same way everywhere
(`TargetPicker.tsx`: chips in a row with **+ Add**, which opens one search).

- **Capture groups** (`cards/GroupsCard.tsx`): one line per group (colour,
  name, devices · boundary · filter, "N points") that expands in place,
  one at a time. Open: its members as chips with + Add (one search over
  subnets, sites, types, Purdue levels, devices, links) and **Selection**
  (the canvas selection) on the same row, its devices by subnet (× excludes
  one), **Capture at** (Every device / Group boundary, with the point count)
  and **Traffic** (All / Only / All except, then protocols and ports as chips
  from one search: a typed number or range becomes a port). Under More
  options: device types, peers, direction, packet data (Full / Headers
  only), a capture filter (tcpdump), a display filter (Wireshark, applied at
  build) and the filter as tcpdump will get it, compiled and checked by the
  backend (`filters/check`). The open group is `activeGroupId` in the dataset
  slice (else `previewGroupId`, the group the pointer rests on in the list):
  the canvas rings its members in its colour, counts them on collapsed subnet
  and site cards, draws the links it captures on in its colour and fades the
  rest (`project({marks, markLinks})`); "Show on canvas" (`focusGroup`) fits
  the view to them. The canvas menu offers "Add to capture group ▸" (a group,
  or a new one) for a device, a card or a selection. Counts mirror the backend
  (`groups.ts`: members, points over the deployed links, else the
  topology's).
- **Activity** (`cards/ActivityCard.tsx`): one numbered timeline of commands,
  iperf3 or everyday traffic and waits (+ Add, or a scenario phase's commands), drawn
  above it in label colours (`model.activityBlocks` → `planBlocks`, mirroring
  the backend's stages; an unfinished command is a 5 s guess; a bar is named
  by `model.itemTitle`, "4. attacker · nmap", and clicking it opens that
  item). A row reads in two lines: where, `$ command` and the label, then when
  in words (`model.activityTimings`: "after #3 · every 2s · until the
  recording ends", following the stages, so an item after ones that run until
  the end reads "from the start") and the `{target}` targets. Opened, its fields
  come in three groups (`FieldGroup`): What (Run on, Command, Targets, always
  shown, with "Insert {target}" while the command lacks it), When (Repeat every
  N s, Start: After / With previous, Stop: When it exits / After N s / At the
  end; "When it exits" is off while it repeats) and Labeling (Label, and
  under More options "Also label"). Traffic has From, To, protocol and rate;
  everyday traffic From, To, type and pace, and under More options its seed.
  The card ends with "Recording ends: With the activity / After N min".
- **Labeling** (`cards/LabelsCard.tsx`): the labels in priority order as
  coloured chips, with **Edit labels** (the ordered list: rename, move,
  remove, add; colour by place from `--chart-N`, the default label muted);
  then the rules, "for traffic no activity started" (Between [targets] and
  [targets], protocol, port → label; + Rule offers a custom rule or the
  Infrastructure preset), then "Everything else → <default label>". The
  header's "Label traffic" switch turns labelling off.

Every activity and rule picks its label in `LabelPicker` (a combobox that
creates a label as you type). The footer lists what blocks recording (unsaved,
undeployed, problems in the recipe, something else driving the lab) with the
button that fixes the first (Save, Deploy, Stop), says with a toast when a
running recording has ended (Open), holds the Options popover (warm-up and tail, how often a capture point starts a
new file, tables, window size, formats, flow settings) and Record. Recipe
edits are undoable topology edits (`editDatasetRecipe`, behind the agent's
editor lock); the session slice holds the open tabs. An older recipe opens
converted (`model.complete`: capture points → a group, background and steps
→ the timeline, rules' node lists → rule sides).

The recording runs in a dock tab (`RecordingView`, kind `dataset`): a live
timeline with a playhead (`model.planBlocks` mirrors the backend's stages),
a row per group (capture points, failed ones, packets, rate, kernel drops)
and the server's free disk, each activity's state and output. Once it has
ended the dataset comes first, what happened beside it: the build's progress,
then "Dataset ready · N flows" with the flows' labels, and per group its label
breakdowns in the recipe's colours, its files and its download; "Download all" and "Tables only" for the whole
dataset (plain links with `?token=`, streamed by the server, never a blob). A
rebuild can turn labels off, take the labels and rules as recorded or as the
recipe is now, change each group's display filter, and change the tables.

The agent drafts and records recipes too (§5.11): `draft_dataset` saves one
and opens it here, `record_dataset` opens its recording in the dock.

### 6.9 Exercises

`features/exercises`, a lazy section of the right column (More → Exercises…
or ⌘K; it opens on the exercise in progress, with its clock). The server holds a try;
the `exercise` slice is its last word, so a reload or another tab loses nothing.
`actions.ts` polls while a view says `busy`. While the section is open the canvas
shows the lab live, exactly as with a tutorial. `ExerciseWork` is what a student
sees and `ExerciseEditor` the form (its draft stays in the store until saved,
and leaving the editor asks first). A goal shows its number until there is
something to say about it, and a line on where it is met: radio buttons and boxes
are only ever a question's choices. Written answers, and every answer while results
wait for Submit (`model.isSealed`), save by themselves: on a pause, on leaving the box
and on the way out of the page. `answers.ts` keeps them outside React until the server
has them, tries again while it is away, and lets a box show the server's answer unless
it holds something newer, so two tabs agree.
`ProgressSheet` is the class, where a student's
row opens to their answers and **Open lab**, the lab as they submitted it. The whole
table shows the first try (what they could do by themselves) or the latest, and says
which; an opened student has every try to pick from, and **Download** writes them all to
a CSV (`results.ts`). What is new from the instructor stays marked for as long as the
exercise is open (`useNews`), since opening it is what makes it read. Comments not saved yet are kept
outside React until they are. It opens from the exercise, from the lesson's card in the
library ("2 to read", or "4 submitted") and from an opened lab, whose `SubmissionBanner`
says whose it is and that their programs aren't running. Exercises
are exported to a file of their own from the section's ⋯ menu. The form shows what
every exercise needs; a goal's hint, explanation and solution are in its ⋯ menu until
they exist, and the time limit, tutor, when results show, lab preparation and what
differs per student (`PerStudent`) under More options; a `{{name}}` written anywhere that
isn't a value yet says so, with a button that makes it one. **Try with an AI student…** (the exercise's ⋯ menu, for whoever has the
agent) opens `AiTrySheet`: what it does, then its steps live, then goal by goal what it met
and which words left it guessing. `aiTry.ts` follows the run outside React, so closing the
sheet only means that a notice says when it is done. An exercise **the agent drafted** opens
in the form marked as such (`exerciseDraft.byAgent`, `takeAgentDraft`), unsaved. It takes the
place of what was in the form only if the agent knew of that (`toldAgent`: the form as it was
when the user last wrote to it), and then it can be put back; anything typed since stays, and
a notice offers the draft. The section's ⋯ menu, a tutorial's, and the AI student's report
each open a new chat with the request written out (`askAgent`), to change or send.

### 6.10 The live class

`features/class/live` is the **Live** tab of the library's Students section
(`?s=students&live=1`): who may need the instructor first, what each student did last
(`model.doing`), a message box for the class or one student, Pause and Stop labs. A
click on an exercise opens its results at that student. `features/class/now` is the
student's side on every page, mounted in `RequireAuth`: `listen.ts` is the one poller,
new messages, and labs somebody else stopped, stay over the page until they are read
(remembered per user in this browser), and so does a word on their work, which leads to
the exercise; a paused class covers everything, and `InstructorButton` raises a hand. When
a pause begins or ends the open topology's exercises are loaded again, so their clocks
stop and go on with it (`model.tryClock`).

`features/tutorials/useTutorialProgress.ts` keeps which steps ran in this browser for as
long as the same lab is up, so a closed tab loses nothing, and tells the instructor.

## 7. From topology to running containers

The one flow worth understanding in detail.

```
TopologyData (opaque JSON in DB)
        │  domain/validation.validate()      ← errors block deploy
        │  domain/plan.build_lab_plan()      ← pure, unit-tested
        ▼
LabPlan { nodes[], collision domains }
   node = { id, role, image, interfaces[], startup[] }
        │  engine/kathara/lab_builder.build_lab()
        ▼
Kathará Lab (machines + links + a startup script per machine)
        │  KatharaEngine.deploy()
        ▼
Docker containers on Kathará plugin networks (one per collision domain)
```

### 7.1 `domain/plan.py` — the interesting part

Pure functions, no engine import, fully tested in `tests/test_plan.py`:

1. **Metadata + gateway detection.** Each container membership records its
   subnet, IP, prefix and gateway. A subnet with no valid gateway falls back to
   the first router in it.
2. **Endpoint resolution.** Connections referencing a *subnet* or *site* id
   resolve to that side's gateway router, so drawing a subnet-to-subnet link in
   the UI wires the right routers automatically.
3. **Interface assignment.** Explicit `ethN` names are honoured, the rest are
   auto-assigned. Every point-to-point link gets its own collision domain
   (`cd0`, `cd1`, …).
4. **IPs and routes.** Intra-subnet links use the device's real IP;
   router-to-router links with no subnet context get a `/30` pair out of
   `10.255.0.0/24`. Static routes to every remote subnet propagate across router
   links by breadth-first search, so multi-hop chains route end to end.
5. **Boot commands per role.** Router: `ip_forward` + per-interface addresses +
   static routes. Switch: a Linux bridge `br0` enslaving its interfaces. Host:
   an address plus a default route via the gateway. All plain iproute2/sysctl,
   so they are engine- and architecture-agnostic.

The same `LabPlan` feeds `domain/export/`, so **what you export is exactly what
deploy runs**: a lab-spec JSON, a Kathará folder (`lab.conf` +
`<machine>.startup`), or a ContainerLab topology (built with `iface_base=1`,
since ContainerLab reserves `eth0` for management).

### 7.2 Kathará specifics, and the bug worth knowing about

Kathará names containers `kathara_<user>_<machine>_<labhash>`, where `<user>`
derives from the **hostname**. The backend's hostname used to be its container
id, so every rebuild produced a new prefix and the backend lost sight of labs it
had deployed: status said everything was stopped, terminals said "device not
found", destroy left orphans behind.

The fix has three parts, and all three matter:

1. **Lab names depend only on the topology id** (`ae3gis_<id[:12]>`), so
   renaming a deployed topology cannot break lookups. `naming.py` can also
   compute Kathará's lab hash itself.
2. **Deploy persists an `EngineState`** (lab name, lab hash, user prefix, node →
   machine map) that later operations read, instead of rebuilding a `Lab` object
   and hoping the hash matches.
3. **Observation goes through Docker labels** (`app=kathara`, `lab_hash`,
   `name`), not Kathará's user-scoped lookups. This is also what lets `purge`
   remove a lab left by an earlier backend instance — something Kathará's own
   undeploy cannot do.

`docker-compose.yml` pins `hostname: ae3gis-backend` so the prefix is stable
anyway. **Do not remove that line.**

### 7.3 Terminals

A shell is the engine's (`DeploymentEngine.open_shell` → `Shell`: read, write, resize,
hang up). For Kathará, `engine/terminal.py` is `docker exec -it` behind a PTY, read and
written by the event loop, without a thread; the demo's engine has a shell of its own
(§7.4). Terminals require a deployed topology — there is otherwise nothing to attach to.

**A shell outlives its WebSocket** (`services/terminals.py`). It belongs to a person in
their browser on one node: the key is the user plus a random id the browser keeps in its
`localStorage` (`browserId()`), always both, so that people who share an account, or have
none, don't end up in each other's. When the WebSocket goes, the shell stays and is read
on; the last 256 KB it printed are kept (`domain/scrollback.py`), and whoever comes back
with the same key gets them again, in an editor followed by a resize, on which it draws
its screen. `GET /topologies/{id}/terminals` lists them, and the editor opens those no
other tab shows when a topology is opened (`features/terminal/restore.ts`). One browser
tab shows a shell at a time: the next takes it over, and the first says so (close code
4009) until someone presses Enter in it.

How a shell ends:

- Its terminal is closed in the dock (the message `end`): the shell and what runs in the
  foreground end. **What runs in the background keeps its terminal**, read on by the
  backend. Otherwise a web server started with `&` still shows in `ps` but answers
  nobody, since it fails to write its log. So the process Docker made the terminal for
  isn't the shell but a *keeper* that starts it and then waits until no program uses the
  terminal: Docker closes a terminal when that process ends, and no sooner.
- Nobody came back to it for `LEFT_ALONE_S` (30 minutes), unless something runs in its
  background.
- Its lab goes, or the backend stops. Programs in the background survive the latter
  (Docker reads on what they print), but a new backend doesn't know the old shells.
  After a crash they stay in their node until the lab is destroyed.
- One person has at most `MAX_PER_PERSON`; the one left alone longest makes room first.

Nobody looking, a shell is read at 256 KB a second once it printed a megabyte, so a `yes`
left behind waits instead of keeping a CPU core busy. Once it is over it is read
quickly to its end: dockerd holds up every other `docker exec` in a container while one
that ended still has output to hand over.

In the browser a terminal **session** (xterm instance + WebSocket) lives in
`features/terminal/sessions.ts`, not in the component that shows it: the dock
view only attaches and detaches it. Closing its dock tab ends the shell;
`disposeAllSessions` (signing out, another topology) only lets go. A lost connection is
tried again by itself. Sessions are also what tutorials type
into (§6.6). PTY output is written to xterm as bytes, so UTF-8 split across
chunks decodes correctly.

**Names.** A device's hostname is its id, which says nothing to anybody, so the shell gets the
device's name in `AE3GIS_DEVICE` and bash's prompt shows it (`root@host-a`,
`terminal.prompt_name`). BusyBox ash keeps the hostname.

**Prompt markers.** The shell is started with the OSC 133 sequences terminals
share for shell integration: bash gets `PROMPT_COMMAND` (prints `D;<exit>` when
the prompt is back), `PS0` (prints `C` when a command starts) and `PS2` (prints
`P;k=s` when it waits for the rest of a loop or heredoc) from its
environment; BusyBox ash gets `PS1` and `PS2` (`D` without an exit code, `P`; no
start) through `ENV`. The session consumes them (`registerOscHandler`, never drawn)
and tracks whether a command holds the shell; a prompt counts as "over" only
when no next command starts within 150 ms, which keeps a multi-line paste one
run. The backend reads them too: coming back, the browser ignores every marker in what was
printed before (and doesn't answer what programs asked the terminal then), and takes from
the first message whether a command holds the shell now. An image whose rc files replace
these prints nothing and nothing is
claimed. A shell reached from inside (`ssh`) prints none either, so the outer
command stays "running" for as long as the session is open, which is true.

### 7.4 Simulated labs and the demo

`engine/demo/` is `DemoEngine`, which `AE3GIS_ENGINE=fake` runs: the in-memory
engine of the tests (`engine/fake.py`) with devices one can type in. Nothing it
prints is canned where a lesson could tell; it follows from the lab:

- `net.py` is built from the same `LabPlan` Kathará gets: interfaces, switches,
  routes. `way()` follows a packet hop by hop, so `ping`, `traceroute`, `curl` and an
  exercise's reach checks all agree, also after someone changed a route or took an
  interface down. Link conditions count (`tc` words → delay and loss), and a link
  that carried something moves in the live view.
- `node.py` is a device: its files and what runs in it. Files survive a save, a
  checkpoint and a submitted lab; processes don't, as in a real one.
- `shell.py` reads a command line (quotes, pipes, redirections, `&&`, `&`, `$(…)`);
  `commands.py` has the programs. What isn't there says so: an unknown program, an
  option or a loop is refused, never half done.
- `terminal.py` is the line editor behind the WebSocket, a `Shell` like a real one. It
  prints the prompt markers of §7.3, so tutorials work unchanged.
- `frames.py` makes the packets that cross a link, for captures and recordings.

CPU, memory and throughput are made up. The fake helpers ask the engine how the
network behaves (`reaches`, `carry`, `tc`, `moving`, `node_processes`, `tap`);
`FakeEngine` answers from its test hooks, `DemoEngine` from the lab.

`./start.sh --demo` (`AE3GIS_DEMO`, `docker-compose.demo.yml`) is the app on that
engine with a class under way: `services/demo.py` makes the accounts, publishes the
two-subnet lesson and plays what the students did, through the ordinary services; three
of them count as being there all the time (`attend`), one with a raised hand. The
sign-in page offers the instructor, a student and the admin (`/system/health` lists
them; the admin only while it has no password of its own, `AE3GIS_DEMO_ADMIN_PASSWORD`).
It has neither the Docker socket nor a volume, and keeps its data in a temporary folder:
every start is afresh.

---

## 8. Invariants and gotchas

Things that will bite if you do not know them:

- **Never hold a default-executor thread for long.** `asyncio.to_thread` shares
  one small pool (12 threads on 8 cores) across the whole app. A blocking read
  that lasts as long as a command runs (a stream pump) goes on its own thread
  (`in_own_thread`); otherwise enough of them starve every other request, and
  even a reload hangs, since stopping a job needs a thread too.

- **Never keep a database session while something long goes on.** A terminal's
  handler once kept its own for as long as the terminal was open; at 15 of them
  the pool was empty, a job waited for a connection on the event loop, and the
  app stopped for everyone. Read what you need in a `with session_factory()`
  block and leave it. The pool has no upper limit for the same reason.

- **Runtime status never goes into `Topology.data`.** It belongs to
  `document.containerStatus` on the frontend and the engine on the backend.
- **Colours come from tokens, never literals.** `frontend/src/styles/themes/`
  defines one file per theme; catalog colours are used only as device accents.
- **No CSS filters on canvas nodes or edges.** Zooming re-rasterizes every
  filtered element: a `drop-shadow` on each glyph took a 207-node subnet from
  60 to ~15 fps. On the canvas only the selected node's glyph takes the theme's
  `--glyph-filter`; shadows (`box-shadow`), static background gradients and an
  animation on a few nodes (Hacknet: the selected one, attackers) are fine.
- **`persistencePaths` and `config` are stored but not applied** by the Kathará
  engine. Validation says so; do not assume they take effect.
- **SQLAlchemy JSON columns need a deep copy before mutation**, or the `UPDATE`
  is skipped because old and new compare equal. See `services/jobs.py`.
- **Both `ruff check` and `ruff format --check` gate CI.** Running only the
  first has already let a violation through once.
- **Regenerate `openapi.json` and `schema.d.ts` together** after any API change.
- **ContainerLab exports start at `eth1`.** Build the plan with `iface_base=1`
  or the boot commands will reference the wrong interfaces.
- **Kathará runs an image's own `CMD`.** Services start themselves; AE3GIS's
  addressing runs afterwards from `/ae3gis-init.sh` (output in
  `/var/log/ae3gis-init.log`). Nodes are unprivileged, so `/proc/sys` is read-only
  (Kathará sets `ip_forward` itself). A `CMD` that exits kills the node, and the
  deploy reports its output.
- **Built images live under `ae3gis.local/`.** That registry host does not
  resolve, so a missing image fails closed instead of being pulled from Docker
  Hub. Kathará also requires the image's architecture to match the host.
- **Links are Kathará's VDE switches** (`kathara/katharanp_vde`, the default
  plugin): userspace, one per collision domain, tap interfaces in the nodes.
  There is no host bridge to sniff; captures run inside a node's namespace.
  The switches' CPU is charged to the plugin, not to any node.
- **Sidecars never carry `app=kathara`** (they would count as lab machines),
  use the `none` log driver (stdout may be a binary pcap) and are attached
  *before* they start (or the pcap header is lost). Remove them before the lab.
- **A node's CPU is only its own processes.** Tool CPU lands in the sidecar's
  or helper's cgroup (the monitor reports it as `tool`), and kernel packet
  forwarding on routers and firewalls is not charged to their containers:
  judge those by throughput, drops and interface rates.
- **`docker stats` memory is not what a node costs.** An idle node's cgroup
  holds ~1 MB; its containerd shim (~14 MB), its links' VDE switches and its
  kernel state sit outside. Benchmarks report marginal host memory per node.
- **iperf3 servers bind to their node's address** (`-B`). A multi-homed node
  (a router) would otherwise answer UDP from whichever interface its route
  picks, and the client's connected socket drops the reply: the flow stalls at
  0 b/s. Dual-stack listeners only show in `/proc/net/tcp6`.
- **The dev backend's `--reload` does not see host edits on Docker Desktop**
  (bind mount, no inotify): restart it. For long monitors and benchmarks use
  `docker-compose.bench.yml` (no reload), since a reload stops them.
- **Connection ids address links once deployed.** A load that has to invent
  ids starts dirty so they get saved.
- **A dataset recording owns its lab.** Anything that drives the lab is refused
  while one records (`activity.refuse_if_recording`); add the check to any new
  service or tool that starts processes in nodes.
- **Process markers are scoped.** `AE3GIS_BG=<value>`: a background run's job
  id, a recording's `ds-<job>-<block>`. Kill by exact value or prefix
  (`services/marked.py`), never every marker, except to clean up leftovers.
- **Builds never run in the event loop.** NFStream and a pass over every packet
  take minutes: the worker is a child process, and its stdout lines are JSON
  (anything else a library prints there is ignored).

---

## 9. Common tasks

### Add a node type
Edit `backend/catalog/node_types.json`. Reuse an existing `icon` name, or add a
glyph in `frontend/src/catalog/icons/classic.tsx` (other icon styles fall back
to it until they draw their own). Nothing else changes.

### Add a theme
Copy `frontend/src/styles/themes/dark.css` to `<id>.css`, set every token under
`[data-theme='<id>']` (override `base.css` tokens or style the hook classes if
the theme needs it; `hacknet.css` shows the lot), import it in
`themes/index.css`, and add an entry to `THEMES` in `src/app/themes.ts` (with
`effects` for anything CSS can't do). The menu, ⌘K and the gallery pick it up;
the token test fails if a color token is missing. Keep motion behind
`prefers-reduced-motion: no-preference` and off per-node on the canvas.

### Add an icon style
Write `frontend/src/catalog/icons/<id>.tsx` exporting an `IconStyle` (glyphs by
catalog icon name, a UI stroke width) and add it to `ICON_STYLES` in
`icons/registry.ts`. Glyphs it doesn't draw fall back to Classic.

### Add a node image built from a Dockerfile
Add the Dockerfile to a source repository (e.g. a folder in
`ae3gis-containers`), then describe it under `images` in
`node_types.json` (`ae3gis.local/<name>`, a `build` source naming the folder,
`platforms` if it is not multi-arch) and list it in a type's `images`. Start it
as `experimental` until it has been built and deployed once.

### Publish node images on Docker Hub
Follow [the image standard](image-standard.md): mark the repo's description
with `[ae3gis]`, label the image (`io.ae3gis.schema`, `io.ae3gis.type`, and a new
type's name and role), push, then add the namespace in **Images → Add registry**
(or press *Sync* on it). Rejected images list their reasons there.

### Add an API endpoint
Route in `api/`, logic in `services/`, pure helpers in `domain/`. Then:

```bash
cd backend && python scripts/export_openapi.py
cd frontend && npm run api:types
```

Add a test in `backend/tests/test_api_v1.py`.

### Add a validation rule
Extend `domain/validation.py` with a new `code`, choosing `error` only if the
engine genuinely cannot proceed. Add a case to `tests/test_validation.py`. It
surfaces in the inspector automatically.

### Add a canvas feature
State goes in a store slice, rendering in `canvas/`, UI in `shell/` or
`features/`. If it changes what appears on the canvas, extend
`canvas/projection.ts` and its test rather than adding logic inside components.

### Add a deployment engine
Implement the `DeploymentEngine` protocol in `engine/base.py` and return it from
`engine/fake.make_engine` for a new `AE3GIS_ENGINE` value. Services and routers
do not change.

### Add a long-running operation
Register a handler on the `JobRunner` (`services/jobs.py`) and give it named
steps. It gets progress reporting, event logging, failure handling and restart
recovery for free.

---

## 10. Testing and CI

| Suite | Command | Covers |
|---|---|---|
| Backend | `cd backend && python -m pytest` | Validation matrix, lab plan and link resolution, exporters, job state machine (cancel, stop, logs, recovery), migrations, catalog models, image fingerprints/statuses, builds and deploy-time builds (FakeEngine + a `path` source), git sync against a local repo, reconcile, naming, auth and WebSockets, accounts and the access matrix (`test_accounts`, `test_access`, `test_route_auth`), pcap framing and packet summaries, iperf3 parsing (real fixtures), telemetry, captures and traffic runs end to end on FakeEngine sidecars, API contract |
| Frontend | `cd frontend && npm run test` | Store slices (topology, dock, view) and undo, themes (every theme defines every token), icon styles, canvas projection (incl. activity badges, guest placement), layout (incl. Purdue), IP/CIDR helpers, catalog tree, palette, required images, job log paging, packet buffer, Wireshark commands, chart series, flow helpers |
| Browser | `./start.sh --demo`, then `cd frontend && npm run test:e2e` | `e2e/demo.spec.ts` (Playwright): a student follows the tutorial and hands in the exercise; an instructor reads an answer, opens a submitted lab, builds and publishes one that a new student gets; the admin adds an instructor |
| A real lab | `AE3GIS_ADMIN_PASSWORD=… python3 backend/scripts/smoke_lab.py --url …` | Against a running AE3GIS: `two-subnet-demo` deployed on Docker, a ping across its subnets, its exercise solved and checked, destroyed, no container or network left |

Backend tests use `FakeEngine` and a temporary SQLite file and need no Docker
(`-n auto` runs them on every core, as CI does).

The browser tests need the demo as it starts (they publish, join and hand in), so
run them on a fresh one: `docker compose -f docker-compose.demo.yml restart backend`.
On another port: `E2E_URL=http://127.0.0.1:3200 npm run test:e2e`. They find things by
what people see (labels, button names, headings); a control they can't find by its
label is usually missing that label for screen readers too. The first time, Playwright
needs its browser: `npx playwright install chromium`.

`.github/workflows/deploy.yml` runs on pushes and pull requests to `main` and
`next`: a gitleaks secret scan, backend (`ruff check`, `ruff format --check`,
`pytest`, OpenAPI freshness), frontend (`eslint`, build, `vitest`), the browser
tests, and a real lab in the production setup. All of them gate the deploy
job, which ships over SSH on merge to `main` once it is switched on: it runs
only while the repository variable `DEPLOY_ENABLED` is `true`, and needs the
secrets `DEPLOY_HOST`, `DEPLOY_PORT`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` and
`DEPLOY_PATH` (the server's clone of this repo). Until then it is skipped.

---

## 11. Where this is going

What may come next is in the [roadmap](ROADMAP.md). Where some of it would go:

- **More traffic generators** belong behind `services/traffic_generators.py`. Everyday
  traffic (§5.7) leaves out SSH on purpose (failed logins would look like an attack), and
  has no day/night cycles.
- **Comparing benchmarks**: an export carries its environment's fingerprint, which says what
  differs between two. A shared-LAN deploy mode (one collision domain per subnet instead of
  a link per host) would be one more variable.
- **A live runtime stream** instead of polling `/runtime` can build on `events`.
- **The agent** (§5.11, §6.7): shortening very long chats, and a budget per user.
- **More classes per instructor**: the `classes` table allows it; moving a student changes
  `users.class_id`.
- **Pushing a step** to every student's terminal: the live class (§5.7e) has the two sides, and
  the shells belong to the backend (§7.3).
- **Full web UIs**: the relay (§5.9) carries simple pages. WebSockets and bigger apps need a
  proxy that publishes ports.
- **Prebuilt node images** from CI, pulled before falling back to a local build (§5.6).

> A note on `backend/scripts/`: the read-only mounting its README describes was
> a ContainerLab feature and is **not** wired to the Kathará engine. The scenario
> runner (§5.7a) deliberately does not revive it — its steps are plain commands
> run through `engine.exec_stream`, not scripts mounted into the node.
