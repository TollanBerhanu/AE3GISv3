"""Dataset recordings: capture points + labelled activity, as a job.

A recording plays a recipe on a deployed lab: it starts every capture point
together (one tcpdump sidecar per interface, ``services.capture.CaptureSession``),
waits a moment (warm-up), plays the activity blocks stage by stage
(``domain.datasets.schedule``, ``services.datasets.blocks``) while writing the
activity ledger, lets the lab settle (tail), and stops the captures. A build
(``services.datasets.build``) then turns the pcaps into a dataset; by default
one starts by itself when the recording ends.

The lab is the recording's while it runs (``services.activity``): traffic,
scenario and background runs are refused, and a recording does not start
over them.

Jobs: kind ``dataset_record``, subject ``dataset:<topology>``, stoppable
(stopping ends the activity, keeps everything recorded, and still builds).
Steps: ``images`` → ``prepare`` → ``capture`` → ``warmup`` → ``timeline`` →
``tail`` → ``finish``.

Artifacts (flat, in the job's directory): ``capture-NN-<machine>-<iface>.pcap``
per capture point, ``ledger.ndjson``, ``recipe.json`` (the normalized
recipe), ``addresses.json`` (IP → node), ``run.json`` (request, environment,
result) and ``traffic-<block>.ndjson`` (each traffic block's driver output).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

import catalog
from api.errors import Conflict, Invalid
from db.models import Job, Topology
from domain.datasets.addressing import AddressBook, address_map
from domain.datasets.ledger import fold
from domain.datasets.recipe import RecipeError, expand, timing_of
from domain.datasets.schedule import Timeline
from domain.links import TargetError, interfaces_by_node, resolve_target
from domain.topology import iter_containers
from engine.base import EngineState
from services import activity, deployment, environment, events, jobs, marked, monitor, traffic
from services.capture import CaptureSession, last_error_line, tcpdump_totals
from services.datasets.blocks import BlockRun, LedgerWriter, RecordingContext
from services.jobs import JobRunner
from services.live import Channel

log = logging.getLogger(__name__)

KIND = activity.RECORDING_KIND
LEDGER_NAME = "ledger.ndjson"
RECIPE_NAME = "recipe.json"
ADDRESSES_NAME = "addresses.json"
RUN_NAME = "run.json"
READY_TIMEOUT_S = 15.0
CUT_GRACE_S = 20.0  # blocks get this long to wind down once cut
STATUS_EVERY_S = 1.0

# Running recordings' live state, by job id (a live view starts from it).
_ACTIVE: dict[str, dict[str, Any]] = {}


def subject(topology_id: str) -> str:
    return f"dataset:{topology_id}"


def live_state(job_id: str) -> dict[str, Any] | None:
    state = _ACTIVE.get(job_id)
    return json.loads(json.dumps(state, default=str)) if state is not None else None


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-") or "x"


# ── starting (request side) ──────────────────────────────────────────


def _resolve_points(
    links: list[dict[str, Any]], points: list[dict[str, Any]], limit: int
) -> list[dict[str, Any]]:
    """Each recipe point as the interfaces it captures (a whole node is every
    interface it has), deduplicated, as capture entries."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    by_node = interfaces_by_node(links)
    for p in points:
        target = dict(p["target"])
        try:
            if target.get("kind") == "node":
                eps = by_node.get(str(target.get("node_id")), [])
                if not eps:
                    raise TargetError(
                        f"{target.get('node_id')} has no deployed interfaces",
                        code="interface_not_deployed",
                    )
            else:
                eps = [resolve_target(links, target)]
        except TargetError as exc:
            raise Conflict(str(exc), code=exc.code, point=p.get("id")) from None
        for ep in eps:
            key = (ep.node_id, ep.interface)
            if key in seen:
                continue
            seen.add(key)
            idx = len(out)
            name = f"{ep.machine}-{ep.interface}"
            out.append(
                {
                    "id": name,
                    "point": str(p.get("id") or ""),
                    "endpoint": ep.to_dict(),
                    "filter": (p.get("filter") or "").strip(),
                    "snaplen": int(p.get("snaplen") or 0),
                    "file": f"capture-{idx:02d}-{slug(name)}"[:56] + ".pcap",
                }
            )
    if not out:
        raise Invalid("The recipe has no capture points", code="no_points")
    if len(out) > limit:
        raise Invalid(
            f"The capture points are {len(out)} interfaces; the limit is {limit}",
            code="too_many_points",
            limit=limit,
        )
    return out


def _plan_traffic(
    topo: Topology, state: EngineState, blocks: list[dict[str, Any]], max_flows: int
) -> None:
    """Plan every traffic block's flows together (so server ports never clash
    between blocks running at once), then hand each block its own."""
    req: dict[str, Any] = {"flows": [], "patterns": []}
    owners: dict[str, str] = {}
    for i, b in enumerate(blocks):
        if b["kind"] != "traffic":
            continue
        for f in b.get("flows") or []:
            fid = f"b{i}-{f['id']}"
            owners[fid] = b["id"]
            req["flows"].append({**f, "id": fid})
        for p in b.get("patterns") or []:
            pid = f"b{i}-{p['id']}"
            owners[pid] = b["id"]
            req["patterns"].append({**p, "id": pid})
    if not owners:
        return
    planned = traffic.plan_flows(topo, state, req, max_flows)
    for b in blocks:
        if b["kind"] == "traffic":
            mine = [
                f
                for f in planned
                if owners.get(f["id"]) == b["id"]
                or owners.get(str(f.get("pattern") or "")) == b["id"]
            ]
            b["planned_flows"] = mine
            b["nodes"] = list(dict.fromkeys(n for f in mine for n in (f["client"], f["server"])))


def stored_recipe(data: dict[str, Any], recipe_id: str) -> dict[str, Any]:
    """A recipe saved in the topology (``topology.datasets``), by id or name."""
    for r in data.get("datasets") or []:
        if isinstance(r, dict) and recipe_id in (r.get("id"), r.get("name")):
            return r
    raise Invalid(
        f"No dataset recipe {recipe_id!r} in this topology (save it first)",
        code="unknown_recipe",
        recipe=recipe_id,
    )


def resolver(state: EngineState, data: dict[str, Any], names: dict[str, str]):
    """Host → node id, for a step's ssh targets: an address, a node's name or id."""
    book = AddressBook(address_map(state.links, data, state.nodes))
    by_name = {name.lower(): nid for nid, name in names.items()}
    by_machine = {m.lower(): nid for nid, m in state.nodes.items()}

    def resolve(host: str) -> str | None:
        h = host.strip().lower()
        return (
            book.node_of(host)
            or by_name.get(h)
            or by_machine.get(h)
            or (host if host in names else None)
        )

    return resolve


def start_recording(db: Session, runner: JobRunner, topo: Topology, req: dict[str, Any]) -> Job:
    settings = runner.settings
    assert settings is not None and runner.artifacts is not None
    with runner.admission:
        db.refresh(topo)
        if topo.status != "deployed" or not topo.engine_state:
            raise Conflict(
                "Deploy the topology before recording a dataset",
                code="bad_state",
                status=topo.status,
            )
        existing = jobs.active_for_subject(db, subject(topo.id))
        if existing is not None:
            raise Conflict(
                "A dataset is already being recorded on this topology",
                code="recording_active",
                job_id=existing.id,
            )
        running = sum(
            1 for _ in db.query(Job.id).filter(Job.kind == KIND, Job.status.in_(jobs.ACTIVE))
        )
        if running >= settings.dataset_max_active:
            raise Conflict(
                f"{running} recordings are running on this server (the limit is "
                f"{settings.dataset_max_active}); wait for one to finish",
                code="too_many_recordings",
            )
        busy = activity.busy_for_recording(db, topo.id)
        if busy:
            raise Conflict(
                "Something else drives this lab right now; stop it so the dataset only "
                "holds what the recipe does",
                code="lab_busy",
                jobs=busy,
            )
        free = shutil.disk_usage(runner.artifacts.directory.parent).free
        if free < settings.dataset_max_bytes:
            raise Conflict(
                f"Only {free / 1e9:.1f} GB of disk is free; a recording may need "
                f"{settings.dataset_max_bytes / 1e9:.1f} GB",
                code="low_disk",
            )
        state = EngineState.from_dict(topo.engine_state)
        assert state is not None
        data = topo.data or {}
        raw = req.get("recipe") or stored_recipe(data, str(req.get("recipe_id") or ""))
        names = {
            str(c.get("id")): str(c.get("name") or c.get("id")) for _, _, c in iter_containers(data)
        }
        try:
            recipe = expand(
                raw,
                known=set(names),
                deployed=set(state.nodes),
                max_blocks=settings.dataset_max_blocks,
                names=names,
                resolve=resolver(state, data, names),
            )
        except RecipeError as exc:
            raise Invalid(str(exc), code=exc.code, **exc.extra) from None
        if recipe["duration_s"] is not None and recipe["duration_s"] > settings.dataset_max_seconds:
            raise Invalid(
                f"A recording lasts at most {settings.dataset_max_seconds} s",
                code="too_long",
                limit=settings.dataset_max_seconds,
            )
        links, mapping = deployment.deployed_links(topo)
        captures = _resolve_points(links, recipe["points"], settings.dataset_max_points)
        _plan_traffic(topo, state, recipe["blocks"], settings.traffic_max_flows)
        node_ids = list(
            dict.fromkeys(
                [c["endpoint"]["node_id"] for c in captures]
                + [n for b in recipe["blocks"] for n in b["nodes"]]
            )
        )
        params = {
            "label": recipe["name"],
            "recipe_id": recipe["recipe_id"],
            "recipe": recipe,
            "captures": captures,
            "auto_build": bool(req.get("auto_build", True)),
            "mapping": mapping,
            "node_ids": node_ids,
            "connection_ids": list(
                dict.fromkeys(
                    c["endpoint"]["connection_id"]
                    for c in captures
                    if c["endpoint"].get("connection_id")
                )
            ),
        }
        job = jobs.create_job(
            db, KIND, subject=subject(topo.id), topology_id=topo.id, params=params
        )
        events.record(
            db,
            type="dataset.requested",
            message=f"Dataset recording requested: {recipe['name']} "
            f"({len(captures)} capture point(s), {len(recipe['blocks'])} block(s))",
            topology_id=topo.id,
            job_id=job.id,
        )
        db.commit()
    db.refresh(job)
    runner.submit(job.id)
    return job


# ── the job ───────────────────────────────────────────────────────────


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    tmp.replace(path)


def _iso(t: float | None) -> str | None:
    return datetime.fromtimestamp(t, UTC).isoformat() if t is not None else None


class _Live:
    """What a live view of the recording shows, kept current."""

    def __init__(self, job_id: str, channel: Channel, recipe: dict[str, Any]) -> None:
        self.job_id = job_id
        self.channel = channel
        self.state: dict[str, Any] = {
            "phase": "starting",
            "t0": None,
            "activity_start": None,
            "elapsed": 0.0,
            "points": [],
            "blocks": {
                b["id"]: {"status": "pending", "started_at": None, "ended_at": None}
                for b in recipe["blocks"]
            },
        }
        _ACTIVE[job_id] = self.state

    def phase(self, name: str) -> None:
        self.state["phase"] = name
        self.channel.publish({"type": "phase", "phase": name}, replay=False)

    def block(self, bid: str, **patch: Any) -> None:
        self.state["blocks"][bid].update(patch)
        self.channel.publish(
            {"type": "block", "block": bid, **self.state["blocks"][bid]}, replay=False
        )

    def close(self) -> None:
        _ACTIVE.pop(self.job_id, None)


async def run_recording(runner: JobRunner, job_id: str) -> None:
    settings, store, hub = runner.settings, runner.artifacts, runner.live
    assert settings is not None and store is not None and hub is not None
    engine = runner.engine
    channel = hub.open(job_id, replay=50)
    with runner.session_factory() as db:
        job = db.get(Job, job_id)
        params = dict(job.params or {})
        topo = db.get(Topology, job.topology_id)
        db.expunge(topo)
    state = EngineState.from_dict(topo.engine_state)
    recipe: dict[str, Any] = params["recipe"]
    captures: list[dict[str, Any]] = params["captures"]
    blocks: list[dict[str, Any]] = recipe["blocks"]
    by_id = {b["id"]: b for b in blocks}
    rec_dir = store.dir(job_id, create=True)
    ledger = LedgerWriter(store.path(job_id, LEDGER_NAME))
    live = _Live(job_id, channel, recipe)
    owner = settings.ensure_instance_id()
    started = datetime.now(UTC)
    sessions: list[CaptureSession] = []
    runs: dict[str, tuple[BlockRun, asyncio.Task]] = {}
    env: dict[str, Any] = {}
    stopped_by: str | None = None
    t0: float | None = None  # captures running
    t_act: float | None = None  # activity started
    t_end: float | None = None
    capture_error: str | None = None
    nodes = list(dict.fromkeys(n for b in blocks for n in b["nodes"]))
    marked_monitor = False

    def publish(msg: dict[str, Any]) -> None:
        channel.publish_threadsafe(msg, replay=False)

    def points_view() -> list[dict[str, Any]]:
        out = []
        for cap, s in zip(captures, sessions, strict=False):
            out.append({"id": cap["id"], **s.stats()})
        return out

    closed: set[str] = set()

    def close_block(bid: str, at: float) -> str:
        """Record a finished block (once): ledger, live view, monitor."""
        run = runs[bid][0]
        status = run.status or ("cut" if run.was_cut else "error")
        if bid not in closed:
            closed.add(bid)
            ledger.write({"e": "block", "block": bid, "state": "end", "t": at, "status": status})
            live.block(bid, status=status, ended_at=at)
            monitor.mark(topo.id, "dataset", f"{by_id[bid]['name']} ended ({status})")
        return status

    async def cut_all(reason: str, grace: float) -> None:
        running = [(r, t) for r, t in runs.values() if not t.done()]
        for r, _ in running:
            r.cut(reason)
        if running:
            _, pending = await asyncio.wait([t for _, t in running], timeout=grace)
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        now = time.time()
        for bid in list(runs):
            close_block(bid, now)

    def stopping_fast() -> bool:
        return (runner.stop_code(job_id) or "") in ("destroy", "shutdown")

    async def pause(seconds: float) -> None:
        """Sleep, unless a stop comes first."""
        if seconds > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(runner.stop_event(job_id).wait(), timeout=seconds)

    try:
        if topo.status != "deployed" or state is None:
            raise RuntimeError("The topology is not deployed")
        has_traffic = any(b["kind"] == "traffic" for b in blocks)
        tool = catalog.tool_image("capture")
        driver_image = catalog.tool_image("driver")
        async with runner.step(job_id, "images"):
            assert runner.images is not None
            await runner.images.ensure_images(
                runner,
                job_id,
                list(dict.fromkeys([tool] + ([driver_image] if has_traffic else []))),
                stale_event="dataset.images_stale",
                rebuild_stale=True,
            )

        async with runner.step(job_id, "prepare", message=f"{len(captures)} capture point(s)"):
            # Leftovers of an earlier recording that did not end cleanly.
            await marked.kill_marked(engine, state, nodes, "ds-", prefix=True)
            pids = await engine.node_pids(state) if has_traffic else {}
            if has_traffic:
                missing = sorted(
                    {
                        n
                        for b in blocks
                        if b["kind"] == "traffic"
                        for n in b["nodes"]
                        if n not in pids
                    }
                )
                if missing:
                    raise RuntimeError("Not running: " + ", ".join(missing[:10]))
            addresses = address_map(state.links, topo.data or {}, state.nodes)
            _write_json(store.path(job_id, ADDRESSES_NAME), [a.to_dict() for a in addresses])
            _write_json(store.path(job_id, RECIPE_NAME), recipe)
            env = await environment.snapshot(
                engine,
                settings,
                topo,
                state,
                tool_ref=tool,
                extra={"dataset": {"points": len(captures), "blocks": len(blocks)}},
            )
            _write_json(
                store.path(job_id, RUN_NAME),
                {"kind": KIND, "params": params, "environment": env, "started_at": started},
            )

        async with runner.step(job_id, "capture", message=f"Starting {len(captures)} capture(s)"):
            live.phase("capture")
            per_point = max(settings.dataset_max_bytes // max(len(captures), 1), 10_000_000)
            for cap in captures:
                session = CaptureSession(
                    engine,
                    state,
                    cap["endpoint"],
                    store.path(job_id, cap["file"]),
                    image=tool,
                    job_id=job_id,
                    owner=owner,
                    purpose="dataset",
                    snaplen=cap["snaplen"],
                    bpf=cap["filter"],
                    max_bytes=per_point,
                )
                sessions.append(session)
                await session.check_attached()
            await asyncio.gather(*(s.start() for s in sessions))
            ready = await asyncio.gather(*(s.wait_ready(READY_TIMEOUT_S) for s in sessions))
            for cap, s, ok in zip(captures, sessions, ready, strict=True):
                if not ok:
                    why = last_error_line(s.relay.stderr) if s.relay else "no output"
                    raise RuntimeError(f"The capture on {cap['id']} did not start: {why}")
            t0 = time.time()
            live.state["t0"] = t0
            ledger.write({"e": "recording", "state": "capturing", "t": t0})

        async with runner.step(job_id, "warmup"):
            live.phase("warmup")
            await pause(float(recipe["warmup_s"]))

        timings = [timing_of(b) for b in blocks]
        if runner.stop_requested(job_id):
            stopped_by = runner.stop_code(job_id) or "user"
        else:
            async with runner.step(job_id, "timeline", message=f"{len(blocks)} block(s)"):
                live.phase("recording")
                t_act = time.time()
                live.state["activity_start"] = t_act
                ledger.write({"e": "recording", "state": "activity", "t": t_act})
                monitor.mark(topo.id, "dataset", f"Dataset recording: {recipe['name']}")
                marked_monitor = True
                ctx = RecordingContext(
                    engine=engine,
                    state=state,
                    settings=settings,
                    job_id=job_id,
                    owner=owner,
                    ledger=ledger,
                    directory=rec_dir,
                    publish=publish,
                    pids=pids,
                    driver_image=driver_image,
                )
                tl = Timeline(
                    timings,
                    t0=t_act,
                    duration_s=recipe["duration_s"],
                    max_s=float(settings.dataset_max_seconds),
                )
                stop = asyncio.ensure_future(runner.stop_event(job_id).wait())
                last_status = 0.0
                try:
                    while True:
                        now = time.time()
                        # Ended blocks.
                        for bid, (_run, task) in runs.items():
                            if task.done() and not tl.is_ended(bid):
                                tl.ended(bid, now, close_block(bid, now))
                        # Cuts at the end of a "for" block's time.
                        for bid in tl.running():
                            deadline = tl.deadline(bid)
                            if deadline is not None and now >= deadline:
                                runs[bid][0].cut("deadline")
                        if stop.done():
                            stopped_by = runner.stop_code(job_id) or "user"
                            break
                        if (why := tl.why_over(now)) is not None:
                            stopped_by = why
                            break
                        total = sum(s.relay.committed for s in sessions if s.relay)
                        if total >= settings.dataset_max_bytes or any(
                            s.relay and s.relay.limit_hit for s in sessions
                        ):
                            stopped_by = "limit:size"
                            break
                        dead = next(
                            (
                                c
                                for c, s in zip(captures, sessions, strict=True)
                                if s.pump and s.pump.done()
                            ),
                            None,
                        )
                        if dead is not None:
                            s = sessions[captures.index(dead)]
                            capture_error = (
                                f"The capture on {dead['id']} stopped: "
                                f"{last_error_line(s.relay.stderr) if s.relay else ''}"
                            )
                            stopped_by = "capture_exit"
                            break
                        # Blocks due now.
                        for bid in tl.due(now):
                            run = BlockRun(ctx, by_id[bid])
                            tl.started(bid, now)
                            ledger.write({"e": "block", "block": bid, "state": "start", "t": now})
                            live.block(bid, status="running", started_at=now)
                            monitor.mark(topo.id, "dataset", f"{by_id[bid]['name']} started")
                            runs[bid] = (run, asyncio.ensure_future(run.run()))
                        if now - last_status >= STATUS_EVERY_S:
                            last_status = now
                            live.state["elapsed"] = round(now - (t0 or now), 1)
                            live.state["points"] = points_view()
                            channel.publish(
                                {
                                    "type": "status",
                                    "elapsed": live.state["elapsed"],
                                    "points": live.state["points"],
                                },
                                replay=False,
                            )
                            running = len(tl.running())
                            runner.progress(
                                job_id,
                                "timeline",
                                f"{running} running · {total / 1e6:.1f} MB captured",
                                min_interval=5.0,
                            )
                        wake = tl.next_wakeup(now)
                        timeout = (
                            STATUS_EVERY_S
                            if wake is None
                            else min(STATUS_EVERY_S, max(wake - now, 0.02))
                        )
                        pending = [t for _, t in runs.values() if not t.done()]
                        await asyncio.wait(
                            [stop, *pending], timeout=timeout, return_when=asyncio.FIRST_COMPLETED
                        )
                finally:
                    stop.cancel()

        fast = stopping_fast()
        async with runner.step(job_id, "tail", message="Ending the activity"):
            live.phase("tail")
            await cut_all(
                "stop" if stopped_by in ("user", "destroy", "shutdown") else "end",
                3.0 if fast else CUT_GRACE_S,
            )
            if not fast and capture_error is None:
                await pause(float(recipe["tail_s"]))

        async with runner.step(job_id, "finish"):
            live.phase("finish")
            await asyncio.gather(*(s.stop(2.0 if fast else 5.0) for s in sessions))
            t_end = time.time()
            ledger.write({"e": "recording", "state": "end", "t": t_end})
            if capture_error and not any(s.stats()["packets"] for s in sessions):
                raise RuntimeError(capture_error)
    finally:
        # Whatever is still running (a failure or a cancel got here first).
        for run, task in runs.values():
            run.cut("stop")
            if not task.done():
                task.cancel()
        if runs:
            await asyncio.gather(*(t for _, t in runs.values()), return_exceptions=True)
            t_cut = time.time()
            for bid in list(runs):
                with contextlib.suppress(Exception):
                    close_block(bid, t_cut)
        if state is not None and nodes:
            with contextlib.suppress(Exception):
                await marked.kill_marked(engine, state, nodes, f"ds-{job_id}-", prefix=True)
        for s in sessions:
            with contextlib.suppress(Exception):
                await s.abort()
            await s.remove()
        with contextlib.suppress(Exception):
            await engine.remove_sidecars(job_id=job_id)
        t_end = t_end or time.time()
        for b in blocks:
            if b["id"] not in runs:
                ledger.write({"e": "skipped", "block": b["id"], "reason": stopped_by or "failed"})
        ledger.close()
        if marked_monitor:
            monitor.mark(topo.id, "dataset", f"Dataset recording ended ({stopped_by or 'failed'})")
        result = _result(
            recipe,
            captures,
            sessions,
            ledger.events,
            started,
            t0,
            t_act,
            t_end,
            stopped_by,
            capture_error,
        )
        for s in sessions:
            s.close()
        live.close()
        build_id = None
        if params.get("auto_build") and stopped_by != "shutdown" and result["packets"]:
            with contextlib.suppress(Exception):
                build_id = _auto_build(runner, job_id)
        result["build_job_id"] = build_id
        with contextlib.suppress(Exception):
            runner.set_result(job_id, result)
        with contextlib.suppress(Exception):
            _write_json(
                store.path(job_id, RUN_NAME),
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


def _auto_build(runner: JobRunner, job_id: str) -> str | None:
    from services.datasets import build  # the build imports this module

    with runner.session_factory() as db:
        job = build.start_build(db, runner, job_id, {}, internal=True)
        return job.id


def _result(
    recipe: dict[str, Any],
    captures: list[dict[str, Any]],
    sessions: list[CaptureSession],
    events_: list[dict[str, Any]],
    started: datetime,
    t0: float | None,
    t_act: float | None,
    t_end: float,
    stopped_by: str | None,
    capture_error: str | None,
) -> dict[str, Any]:
    led = fold(events_, ended_at=t_end)
    origin = t0 or t_end
    points = []
    for i, cap in enumerate(captures):
        s = sessions[i] if i < len(sessions) else None
        stats = s.stats() if s else {"packets": 0, "bytes": 0, "file_bytes": 0}
        totals = tcpdump_totals(s.relay.stderr) if s and s.relay else {}
        ep = cap["endpoint"]
        points.append(
            {
                "id": cap["id"],
                "point": cap["point"],
                "node_id": ep["node_id"],
                "machine": ep["machine"],
                "interface": ep["interface"],
                "connection_id": ep.get("connection_id"),
                "filter": cap["filter"],
                "snaplen": cap["snaplen"],
                "file": cap["file"] if stats["file_bytes"] else None,
                "dropped_by_kernel": totals.get("dropped_by_kernel"),
                **stats,
            }
        )
    blocks = []
    for b in recipe["blocks"]:
        rec = led.blocks.get(b["id"])
        blocks.append(
            {
                "id": b["id"],
                "name": b["name"],
                "kind": b["kind"],
                "label": b["label"],
                "nodes": b["nodes"],
                "status": rec.status if rec else None,
                "skipped": rec.skipped if rec else None,
                "start_s": round(rec.start - origin, 3) if rec and rec.start else None,
                "end_s": round(rec.end - origin, 3) if rec and rec.end else None,
                "failed_procs": sum(
                    1 for p in (rec.procs if rec else []) if p.status in ("failed", "error")
                ),
            }
        )
    ended = datetime.now(UTC)
    return {
        "name": recipe["name"],
        "recipe_id": recipe["recipe_id"],
        "started_at": started.isoformat(),
        "ended_at": ended.isoformat(),
        "t0": t0,
        "activity_start": t_act,
        "t_end": t_end,
        "capture_started_at": _iso(t0),
        "duration_s": round(t_end - t0, 3) if t0 else 0.0,
        "stopped_by": stopped_by,
        "error": capture_error,
        "points": points,
        "blocks": blocks,
        "packets": sum(p["packets"] for p in points),
        "bytes": sum(p["file_bytes"] for p in points),
    }


def register(runner: JobRunner) -> None:
    runner.register(KIND, run_recording, cancellable=True, stoppable=True)
