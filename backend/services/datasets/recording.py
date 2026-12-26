"""Dataset recordings: capture groups + labelled activity, as a job.

A recording plays a recipe on a deployed lab: it starts every capture point of
every group together (one helper running a tcpdump per interface that writes
pcap chunks straight to disk, ``services.datasets.capture``), waits a moment
(warm-up), plays the activity blocks stage by stage
(``domain.datasets.schedule``, ``services.datasets.blocks``) while writing the
activity ledger, lets the lab settle (tail), and stops the captures. A build
(``services.datasets.build``) then turns the chunks into a dataset; by default
one starts by itself when the recording ends.

The lab is the recording's while it runs (``services.activity``): traffic,
scenario and background runs are refused, and a recording does not start
over them. A recording ends when its activity does, at its duration, when
stopped, past ``dataset_max_seconds``, past ``dataset_max_bytes`` (if set),
when the data volume's free space falls under ``dataset_min_free_bytes`` (it
starts with a warning under ``dataset_warn_free_bytes``), or
when every capture point has stopped; a single point that stops (its node
went away) is reported and the rest go on.

Jobs: kind ``dataset_record``, subject ``dataset:<topology>``, stoppable
(stopping ends the activity, keeps everything recorded, and still builds).
Steps: ``images`` → ``prepare`` → ``capture`` → ``warmup`` → ``timeline`` →
``tail`` → ``finish``.

Artifacts (in the job's directory): ``pcaps/<group>/<machine>-<iface>/<time>.pcap``
chunks per capture point, ``ledger.ndjson``, ``recipe.json`` (the normalized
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
from config import Settings
from db.models import Job, Topology
from domain.datasets import groups as groups_mod
from domain.datasets.addressing import AddressBook, address_map
from domain.datasets.ledger import fold
from domain.datasets.recipe import RecipeError, expand, timing_of
from domain.datasets.schedule import Timeline
from domain.topology import iter_containers
from domain.traffic.everyday import lab_names
from engine.base import EngineState
from services import activity, deployment, environment, events, jobs, marked, monitor, traffic
from services.datasets.blocks import BlockRun, LedgerWriter, RecordingContext
from services.datasets.capture import GroupCapture
from services.jobs import JobRunner
from services.live import Channel

log = logging.getLogger(__name__)

KIND = activity.RECORDING_KIND
LEDGER_NAME = "ledger.ndjson"
RECIPE_NAME = "recipe.json"
ADDRESSES_NAME = "addresses.json"
RUN_NAME = "run.json"
READY_TIMEOUT_S = 15.0  # plus a little per point
CUT_GRACE_S = 20.0  # blocks get this long to wind down once cut
STATUS_EVERY_S = 2.0
DISK_EVERY_S = 5.0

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


def _resolve_groups(
    recipe: dict[str, Any],
    links: list[dict[str, Any]],
    data: dict[str, Any],
    book: AddressBook,
    limit: int,
) -> list[dict[str, Any]]:
    """Every group's capture points on the deployed lab, with the group's
    compiled filter (``groups[i]`` gains ``bpf``, ``direction`` and its
    point count). Point ids are ``<group folder>:<machine>-<iface>``."""
    devs = groups_mod.devices(data)
    group_members = {g["id"]: g["members"] for g in recipe["groups"]}
    out: list[dict[str, Any]] = []
    for g in recipe["groups"]:
        found = groups_mod.points(
            {"listen": g["listen"], "members": {"links": g["links"]}},
            g["members"],
            links,
            devs,
            folder=g["folder"],
        )
        if not found:
            raise Conflict(
                f"{g['name']} captures nothing: none of its devices is on a deployed link"
                + (" at the group's edge" if g["listen"] == "edge" else ""),
                code="empty_group",
                group=g["id"],
            )
        try:
            bpf, direction = groups_mod.compile_filter(
                g["filter"], book=book, group_members=group_members, data=data, group_name=g["name"]
            )
        except groups_mod.GroupError as exc:
            raise Invalid(str(exc), code=exc.code, group=g["id"]) from None
        g.update(bpf=bpf, direction=direction, points=len(found))
        for p in found:
            out.append(
                {
                    "id": f"{g['folder']}:{p.id}",
                    "group": g["id"],
                    "name": p.id,
                    "endpoint": p.endpoint.to_dict(),
                    "dir": p.dir,
                    "bpf": bpf,
                    "direction": direction,
                    "snaplen": g["snaplen"],
                }
            )
    if len(out) > limit:
        raise Invalid(
            f"The groups capture {len(out)} interfaces; the limit is {limit}",
            code="too_many_points",
            limit=limit,
        )
    return out


def _plan_traffic(
    topo: Topology, state: EngineState, blocks: list[dict[str, Any]], max_flows: int
) -> None:
    """Plan every traffic block's flows together (so server ports never clash
    between blocks running at once), then hand each block its own."""
    req: dict[str, Any] = {"flows": [], "patterns": [], "everyday": []}
    owners: dict[str, str] = {}
    for i, b in enumerate(blocks):
        if b["kind"] != "traffic":
            continue
        for f in b.get("flows") or []:
            fid = f"b{i}-{f['id']}"
            owners[fid] = b["id"]
            req["flows"].append({**f, "id": fid})
        for key in ("patterns", "everyday"):
            for p in b.get(key) or []:
                pid = f"b{i}-{p['id']}"
                owners[pid] = b["id"]
                req[key].append({**p, "id": pid})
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
        free = _free_bytes(runner.artifacts.directory)
        if free < settings.dataset_min_free_bytes:
            raise Conflict(
                f"Only {_gb(free)} of disk is free on the server; a recording stops "
                f"under {_gb(settings.dataset_min_free_bytes)}, so it would end at once",
                code="low_disk",
                free=free,
            )
        warnings = disk_warnings(free, settings)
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
                data=data,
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
        book = AddressBook(address_map(state.links, data, state.nodes))
        captures = _resolve_groups(recipe, links, data, book, settings.dataset_max_points)
        _plan_traffic(topo, state, recipe["blocks"], settings.traffic_max_flows)
        node_ids = list(
            dict.fromkeys(
                [c["endpoint"]["node_id"] for c in captures]
                + [n for b in recipe["blocks"] for n in b["nodes"]]
            )
        )
        params = {
            "warnings": warnings,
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
            f"({len(recipe['groups'])} group(s), {len(captures)} capture point(s), "
            f"{len(recipe['blocks'])} block(s))",
            topology_id=topo.id,
            job_id=job.id,
        )
        db.commit()
    db.refresh(job)
    runner.submit(job.id)
    return job


def _gb(n: float) -> str:
    return f"{n / 1e9:.1f} GB"


def disk_warnings(free: int, settings: Settings) -> list[str]:
    """What a recording starting with ``free`` bytes of disk should be told."""
    out: list[str] = []
    if free < settings.dataset_warn_free_bytes:
        out.append(
            f"Only {_gb(free)} of disk is free on the server. The recording stops by "
            f"itself (keeping what it captured) if that falls under "
            f"{_gb(settings.dataset_min_free_bytes)}; packet captures can grow fast, "
            "so capture fewer points, use Headers only, or record for less time."
        )
    if settings.dataset_max_bytes and settings.dataset_max_bytes > free:
        out.append(
            f"The recording's byte budget ({_gb(settings.dataset_max_bytes)}) is more "
            f"than the free disk ({_gb(free)}); the disk floor will end it first."
        )
    return out


# ── the job ───────────────────────────────────────────────────────────


def _free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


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
            "groups": {},
            "disk_free": None,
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


class _Rates:
    """Bytes per second per group, between two status updates."""

    def __init__(self) -> None:
        self.last: dict[str, tuple[float, int]] = {}

    def update(self, groups: dict[str, dict[str, Any]], now: float) -> None:
        for gid, g in groups.items():
            t, b = self.last.get(gid, (now, g["bytes"]))
            g["rate_bps"] = round((g["bytes"] - b) * 8 / (now - t), 1) if now > t else 0.0
            self.last[gid] = (now, g["bytes"])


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
    cap: GroupCapture | None = None
    runs: dict[str, tuple[BlockRun, asyncio.Task]] = {}
    env: dict[str, Any] = {}
    stopped_by: str | None = None
    t0: float | None = None  # captures running
    t_act: float | None = None  # activity started
    t_end: float | None = None
    capture_error: str | None = None
    nodes = list(dict.fromkeys(n for b in blocks for n in b["nodes"]))
    marked_monitor = False
    rates = _Rates()

    def publish(msg: dict[str, Any]) -> None:
        channel.publish_threadsafe(msg, replay=False)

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

    def status_now(now: float) -> dict[str, Any]:
        assert cap is not None
        groups = cap.set.by_group()
        rates.update(groups, now)
        live.state["groups"] = groups
        live.state["elapsed"] = round(now - (t0 or now), 1)
        return {
            "type": "status",
            "elapsed": live.state["elapsed"],
            "groups": groups,
            "disk_free": live.state["disk_free"],
        }

    try:
        if topo.status != "deployed" or state is None:
            raise RuntimeError("The topology is not deployed")
        has_traffic = any(b["kind"] == "traffic" for b in blocks)
        tool = catalog.tool_image("driver")
        async with runner.step(job_id, "images"):
            assert runner.images is not None
            await runner.images.ensure_images(
                runner,
                job_id,
                [tool],
                stale_event="dataset.images_stale",
                rebuild_stale=True,
            )

        async with runner.step(
            job_id,
            "prepare",
            message=f"{len(recipe['groups'])} group(s), {len(captures)} capture point(s)",
        ):
            # Leftovers of an earlier recording that did not end cleanly.
            await marked.kill_marked(engine, state, nodes, "ds-", prefix=True)
            pids = await engine.node_pids(state)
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
                extra={
                    "dataset": {
                        "groups": len(recipe["groups"]),
                        "points": len(captures),
                        "blocks": len(blocks),
                    }
                },
            )
            _write_json(
                store.path(job_id, RUN_NAME),
                {"kind": KIND, "params": params, "environment": env, "started_at": started},
            )

        async with runner.step(job_id, "capture", message=f"Starting {len(captures)} capture(s)"):
            live.phase("capture")
            cap = GroupCapture(
                engine,
                settings,
                image=tool,
                job_id=job_id,
                owner=owner,
                lab_hash=state.lab_hash,
                points=captures,
                directory=rec_dir,
                chunk_s=int(recipe.get("chunk_s") or 1800),
            )
            await cap.start(pids)
            await cap.wait_ready(READY_TIMEOUT_S + 0.02 * len(captures))
            groups = cap.set.by_group()
            for g in recipe["groups"]:
                if not (groups.get(g["id"]) or {}).get("ready"):
                    why = next(
                        (
                            s["error"]
                            for c in captures
                            if c["group"] == g["id"] and (s := cap.set.state[c["id"]])["error"]
                        ),
                        cap.why() if cap.exited else "",
                    )
                    raise RuntimeError(f"The capture of {g['name']} did not start: {why}")
            failed = [c["id"] for c in captures if cap.set.state[c["id"]]["status"] == "failed"]
            if failed:
                runner.log(
                    job_id,
                    f"{len(failed)} capture point(s) did not start: " + ", ".join(failed[:20]),
                )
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
                    driver_image=tool,
                    names=lab_names(topo.data or {}),
                    titles={
                        str(c.get("id")): str(c.get("name") or c.get("id"))
                        for _, _, c in iter_containers(topo.data or {})
                    },
                )
                tl = Timeline(
                    timings,
                    t0=t_act,
                    duration_s=recipe["duration_s"],
                    max_s=float(settings.dataset_max_seconds),
                )
                stop = asyncio.ensure_future(runner.stop_event(job_id).wait())
                last_status = last_disk = 0.0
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
                        total = cap.set.total_bytes()
                        if settings.dataset_max_bytes and total >= settings.dataset_max_bytes:
                            stopped_by = "limit:size"
                            break
                        if now - last_disk >= DISK_EVERY_S:
                            last_disk = now
                            free = _free_bytes(rec_dir)
                            live.state["disk_free"] = free
                            if free < settings.dataset_min_free_bytes:
                                stopped_by = "limit:disk"
                                break
                        if cap.exited or not cap.set.live():
                            capture_error = (
                                "Every capture point stopped"
                                if not cap.exited
                                else f"The capture helper stopped: {cap.why()}"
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
                            channel.publish(status_now(now), replay=False)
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
            await cap.stop(5.0 if fast else 30.0)
            t_end = time.time()
            ledger.write({"e": "recording", "state": "end", "t": t_end})
            channel.publish(status_now(t_end), replay=False)
            if capture_error and not cap.set.total_bytes():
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
        if cap is not None:
            with contextlib.suppress(Exception):
                if not cap.exited:
                    await cap.stop(5.0)
            await cap.remove()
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
            cap,
            ledger.events,
            started,
            t0,
            t_act,
            t_end,
            stopped_by,
            capture_error,
        )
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
    cap: GroupCapture | None,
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
    states = cap.set.state if cap is not None else {}
    points = []
    for c in captures:
        st = states.get(c["id"]) or {}
        ep = c["endpoint"]
        points.append(
            {
                "id": c["id"],
                "group": c["group"],
                "name": c["name"],
                "node_id": ep["node_id"],
                "machine": ep["machine"],
                "interface": ep["interface"],
                "connection_id": ep.get("connection_id"),
                "dir": c["dir"],
                "status": st.get("status") or "failed",
                "error": st.get("error") or "",
                "packets": int(st.get("packets") or 0),
                "dropped_by_kernel": int(st.get("dropped") or 0),
                "file_bytes": int(st.get("bytes") or 0),
                "files": int(st.get("files") or 0),
            }
        )
    per_group = cap.set.by_group() if cap is not None else {}
    groups = []
    for g in recipe["groups"]:
        agg = per_group.get(g["id"]) or {}
        groups.append(
            {
                "id": g["id"],
                "name": g["name"],
                "folder": g["folder"],
                "color": g.get("color") or "",
                "members": len(g["members"]),
                "listen": g["listen"],
                "bpf": g.get("bpf") or "",
                "direction": g.get("direction"),
                "display_filter": g.get("display_filter") or "",
                "snaplen": g.get("snaplen") or 0,
                "points": agg.get("points", 0),
                "failed_points": agg.get("failed", 0),
                "packets": agg.get("packets", 0),
                "bytes": agg.get("bytes", 0),
                "dropped_by_kernel": agg.get("dropped", 0),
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
                "nodes": b["nodes"] if b["kind"] != "group" else [],
                "devices": len(b["nodes"]),
                "status": rec.status if rec else None,
                "skipped": rec.skipped if rec else None,
                "start_s": round(rec.start - origin, 3) if rec and rec.start else None,
                "end_s": round(rec.end - origin, 3) if rec and rec.end else None,
                "failed_procs": sum(
                    1 for p in (rec.procs if rec else []) if p.status in ("failed", "error")
                ),
                # What it said about itself (everyday traffic: who did not answer).
                "note": next((p.note for p in (rec.procs if rec else []) if p.note), ""),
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
        "groups": groups,
        "points": points,
        "blocks": blocks,
        "packets": sum(p["packets"] for p in points),
        "bytes": sum(p["file_bytes"] for p in points),
    }


def register(runner: JobRunner) -> None:
    runner.register(KIND, run_recording, cancellable=True, stoppable=True)
