"""Dataset builds: a recording's pcaps → labelled flows and features, as a job.

The work happens in a child process (``python -m services.datasets.worker``,
its own process group): NFStream and a pass over every packet would hold the
event loop for minutes otherwise, and a cancel can kill it outright (NFStream
starts meter processes of its own; the whole group goes). The job writes the
worker's spec, follows its progress lines, and adopts what it made: the
worker writes into ``.work/`` and only a build that finished moves its files
into the job's directory, so a killed build leaves nothing half-written.

A build reads its recording's recipe; a rebuild may bring other labeling
(the label list and its order, the default label, rules, labels on/off) and
outputs (window size, formats,
which tables) without recording again.

Jobs: kind ``dataset_build``, subject ``dataset-build:<recording>`` (one at a
time per recording), cancellable. Steps: ``prepare`` (waits for the
recording) → ``build`` → ``package``. At most
``dataset_max_concurrent_builds`` run their worker at once on a host.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
import sys
from collections import deque
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.errors import Conflict, Invalid, NotFound
from db.models import Job, Topology
from domain.datasets.recipe import RecipeError, labeling_of, outputs_of
from domain.topology import iter_containers
from services import events, jobs
from services.datasets import recording
from services.jobs import JobRunner

log = logging.getLogger(__name__)

KIND = "dataset_build"
SPEC_NAME = "spec.json"
WORK = ".work"
BACKEND_DIR = Path(__file__).resolve().parents[2]
STDERR_KEEP = 40

_slots: dict[int, asyncio.Semaphore] = {}


def subject(recording_id: str) -> str:
    return f"dataset-build:{recording_id}"


def builds_of(db: Session, recording_id: str) -> list[Job]:
    stmt = (
        select(Job)
        .where(Job.kind == KIND, Job.subject == subject(recording_id))
        .order_by(Job.created_at.desc())
    )
    return list(db.scalars(stmt))


def _slot(n: int) -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    if loop_id not in _slots:
        _slots.clear()
        _slots[loop_id] = asyncio.Semaphore(max(n, 1))
    return _slots[loop_id]


def has_capture(rec: Job) -> bool:
    return any((p.get("file") and p.get("packets")) for p in (rec.result or {}).get("points") or [])


def start_build(
    db: Session,
    runner: JobRunner,
    recording_id: str,
    overrides: dict[str, Any],
    *,
    internal: bool = False,
) -> Job:
    """Queue a build of a recording. ``internal``: the recording's own
    auto-build, started while it finishes (its result is not saved yet)."""
    rec = db.get(Job, recording_id)
    if rec is None or rec.kind != recording.KIND:
        raise NotFound("Recording")
    if not internal:
        if rec.is_active:
            raise Conflict("The recording is still running", code="recording_active", job_id=rec.id)
        if not has_capture(rec):
            raise Conflict("The recording captured nothing to build from", code="no_capture")
    recipe = (rec.params or {}).get("recipe") or {}
    with runner.admission:
        existing = jobs.active_for_subject(db, subject(rec.id))
        if existing is not None:
            raise Conflict(
                "This recording is already being built", code="build_active", job_id=existing.id
            )
        topo = db.get(Topology, rec.topology_id)
        known = {str(c.get("id")) for _, _, c in iter_containers((topo.data if topo else {}) or {})}
        # Labels on the activities are part of what ran; a rebuild may change
        # the label list (order), the default label, the rules, or turn labels off.
        keys = ("labeled", "labels", "default_label", "rules")
        try:
            if any(overrides.get(k) is not None for k in keys):
                raw = dict(recipe.get("source") or {})
                raw.update({k: overrides[k] for k in keys if overrides.get(k) is not None})
                labeling = labeling_of(raw, known=known)
            else:
                labeling = recipe.get("labeling") or {"enabled": False}
        except RecipeError as exc:
            raise Invalid(str(exc), code=exc.code, **exc.extra) from None
        outputs = (
            outputs_of(overrides["options"])
            if overrides.get("options") is not None
            else recipe.get("outputs") or outputs_of({})
        )
        params = {
            "label": (rec.params or {}).get("label") or "",
            "recording_id": rec.id,
            "labeling": labeling,
            "outputs": outputs,
            "rebuild": not internal,
            "node_ids": [],
            "connection_ids": [],
        }
        job = jobs.create_job(
            db, KIND, subject=subject(rec.id), topology_id=rec.topology_id, params=params
        )
        events.record(
            db,
            type="dataset.build_requested",
            message=f"Dataset build requested: {params['label']}",
            topology_id=rec.topology_id,
            job_id=job.id,
        )
        db.commit()
    db.refresh(job)
    runner.submit(job.id)
    return job


# ── the job ───────────────────────────────────────────────────────────


def _versions(settings: Any) -> dict[str, str]:
    out = {"ae3gis": settings.git_commit or "", "python": sys.version.split()[0]}
    for pkg in ("nfstream", "pyarrow"):
        with contextlib.suppress(metadata.PackageNotFoundError):
            out[pkg] = metadata.version(pkg)
    return out


def _spec(runner: JobRunner, job: Job, rec: Job, topo: Topology | None, out_dir: Path) -> dict:
    store = runner.artifacts
    assert store is not None
    params = job.params or {}
    rp = rec.params or {}
    result = rec.result or {}
    rec_dir = store.dir(rec.id)
    addresses = json.loads((rec_dir / recording.ADDRESSES_NAME).read_text())
    files = {p["id"]: p for p in result.get("points") or []}
    captures = [
        c
        for c in rp.get("captures") or []
        if (rec_dir / c["file"]).is_file() and (rec_dir / c["file"]).stat().st_size > 24
    ]
    caveats = []
    if rec.status != "succeeded":
        caveats.append(
            f"The recording ended {rec.status} ({rec.error or 'no detail'}); "
            "this dataset holds what it captured until then."
        )
    stopped = result.get("stopped_by")
    if stopped not in (None, "completed", "duration"):
        caveats.append(f"The recording was stopped early ({stopped}).")
    dropped = [p["id"] for p in files.values() if p.get("dropped_by_kernel")]
    if dropped:
        caveats.append("The kernel dropped packets at: " + ", ".join(dropped))
    t0 = result.get("t0") or (rec.started_at.timestamp() if rec.started_at else 0.0)
    return {
        "recording_dir": str(rec_dir),
        "out_dir": str(out_dir),
        "recipe": rp.get("recipe") or {},
        "labeling": params["labeling"],
        "outputs": params["outputs"],
        "captures": captures,
        "addresses": addresses,
        "t0": t0,
        "t_end": result.get("t_end") or t0,
        "meters": runner.settings.dataset_build_meters if runner.settings else 1,
        "topology": {
            "id": rec.topology_id,
            "name": (topo.name if topo else "") or "",
            "version": (topo.version if topo else None),
        },
        "recording": {
            "job_id": rec.id,
            "status": rec.status,
            "started_at": result.get("capture_started_at") or result.get("started_at"),
            "ended_at": result.get("ended_at"),
            "duration_s": result.get("duration_s") or 0.0,
            "stopped_by": stopped,
            "t0": t0,
            "activity_start": result.get("activity_start"),
            "points": [
                {**files.get(c["id"], {}), "node_name": _node_name(topo, c["endpoint"]["node_id"])}
                for c in captures
            ],
            "blocks": result.get("blocks") or [],
        },
        "build": {"job_id": job.id, "rebuild": bool(params.get("rebuild"))},
        "versions": _versions(runner.settings),
        "caveats": caveats,
    }


def _node_name(topo: Topology | None, node_id: str) -> str:
    for _, _, c in iter_containers((topo.data if topo else {}) or {}):
        if c.get("id") == node_id:
            return str(c.get("name") or node_id)
    return node_id


async def _run_worker(
    runner: JobRunner, job_id: str, spec_path: Path, publish: Any, timeout: float
) -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "services.datasets.worker",
        "--spec",
        str(spec_path),
        cwd=str(BACKEND_DIR),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    stderr: deque[str] = deque(maxlen=STDERR_KEEP)
    error: str | None = None

    async def read_err() -> None:
        assert proc.stderr is not None
        async for raw in proc.stderr:
            stderr.append(raw.decode("utf-8", "replace").rstrip())

    async def read_out() -> None:
        nonlocal error
        assert proc.stdout is not None
        async for raw in proc.stdout:
            try:
                evt = json.loads(raw)
            except ValueError:
                continue  # a library's own print
            if not isinstance(evt, dict):
                continue
            k = evt.get("k")
            if k == "stage":
                text = f"{evt.get('stage')}: {evt.get('point')} ({evt.get('i')}/{evt.get('n')})"
                runner.progress(job_id, "build", text)
                publish({"type": "progress", **evt, "message": text})
            elif k == "progress":
                text = f"{evt.get('stage')}: {evt.get('packets', 0):,} packets"
                runner.progress(job_id, "build", text, min_interval=2.0)
                publish({"type": "progress", **evt, "message": text})
            elif k == "warn":
                runner.log(job_id, f"warning: {evt.get('message')}")
            elif k == "error":
                error = str(evt.get("message") or "the build failed")

    readers = asyncio.gather(read_out(), read_err())
    try:
        await asyncio.wait_for(asyncio.shield(readers), timeout=timeout)
        code = await proc.wait()
    except (TimeoutError, asyncio.CancelledError) as exc:
        await _terminate(proc)
        readers.cancel()
        with contextlib.suppress(BaseException):
            await readers
        if isinstance(exc, TimeoutError):
            raise RuntimeError(f"The build took longer than {timeout:.0f}s") from None
        raise
    for line in stderr:
        runner.log(job_id, f"worker: {line}")
    if code != 0 or error:
        raise RuntimeError(error or (stderr[-1] if stderr else f"the worker exited {code}"))


async def _terminate(proc: asyncio.subprocess.Process, grace: float = 3.0) -> None:
    """End the worker's whole process group (NFStream's meters too): SIGTERM,
    then SIGKILL if it is still there after ``grace``."""

    def kill(sig: int) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)

    kill(signal.SIGTERM)
    try:
        await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=grace)
    except (TimeoutError, asyncio.CancelledError):
        pass
    kill(signal.SIGKILL)
    with contextlib.suppress(BaseException):
        await asyncio.wait_for(proc.wait(), timeout=grace)


async def run_build(runner: JobRunner, job_id: str) -> None:
    settings, store, hub = runner.settings, runner.artifacts, runner.live
    assert settings is not None and store is not None and hub is not None
    channel = hub.open(job_id, replay=20)
    out_dir = store.dir(job_id, create=True)
    work = out_dir / WORK
    result: dict[str, Any] | None = None

    def publish(msg: dict[str, Any]) -> None:
        channel.publish(msg, replay=False)

    try:
        async with runner.step(job_id, "prepare", message="Waiting for the recording"):
            with runner.session_factory() as db:
                rec_id = (db.get(Job, job_id).params or {})["recording_id"]
            await runner.wait(rec_id)
            with runner.session_factory() as db:
                job = db.get(Job, job_id)
                rec = db.get(Job, rec_id)
                topo = db.get(Topology, rec.topology_id) if rec and rec.topology_id else None
                if rec is None or not has_capture(rec):
                    raise RuntimeError("The recording captured nothing to build from")
                shutil.rmtree(work, ignore_errors=True)
                work.mkdir(parents=True)
                spec = _spec(runner, job, rec, topo, work)
            spec_path = work / SPEC_NAME
            spec_path.write_text(json.dumps(spec, default=str))
            runner.progress(job_id, "prepare", f"{len(spec['captures'])} capture point(s)")

        async with runner.step(job_id, "build", message="Waiting for a build slot"):
            async with _slot(settings.dataset_max_concurrent_builds):
                runner.progress(job_id, "build", "Reading the captures")
                publish({"type": "progress", "stage": "start", "message": "Reading the captures"})
                await _run_worker(
                    runner, job_id, spec_path, publish, float(settings.dataset_build_max_seconds)
                )

        async with runner.step(job_id, "package"):
            for path in out_dir.iterdir():
                if path.is_file():
                    path.unlink()
            for path in work.iterdir():
                if path.is_file() and path.name != SPEC_NAME:
                    path.replace(out_dir / path.name)
            result = json.loads((out_dir / "result.json").read_text())
            result["finished_at"] = datetime.now(UTC).isoformat()
            runner.set_result(job_id, result)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        channel.close({"type": "end", "result": result})
        hub.prune()


def register(runner: JobRunner) -> None:
    runner.register(KIND, run_build, cancellable=True)
