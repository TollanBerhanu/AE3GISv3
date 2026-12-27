"""Open-ended jobs running against a deployed topology (captures, traffic,
monitors, scenario and background runs, dataset recordings).

They serialise on their own subjects, so they never block deploy or destroy
and never show up as the topology's ``active_job``. The runtime view lists
them as ``activity`` (the canvas badges links and nodes from it), and destroy
stops them first so each keeps what it recorded before the lab goes away.

Handlers record ``node_ids`` and ``connection_ids`` in their job's params.

A dataset recording owns its lab while it runs: everything in its pcaps should
come from its own activity blocks (or the nodes' own services, which its rules
label). So the jobs that drive a lab (traffic, scenario and background runs,
the agent's commands) are refused while one records, and a recording refuses
to start over them. Passive jobs (captures, monitors, the live view) are fine.
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.orm import Session

from api.errors import Conflict
from db.models import Job
from services import jobs
from services.jobs import JobRunner

RECORDING_KIND = "dataset_record"
LIVE_KINDS: tuple[str, ...] = (
    "capture",
    "traffic",
    "monitor",
    "scenario",
    "background",
    RECORDING_KIND,
)
# Jobs that make traffic of their own in a lab (see the module docstring).
DRIVING_KINDS: tuple[str, ...] = ("traffic", "scenario", "background")


def activity_dict(job: Job) -> dict[str, Any]:
    params = job.params or {}
    running = next((s for s in reversed(job.steps or []) if s.get("status") == "running"), None)
    return {
        "job_id": job.id,
        "kind": job.kind,
        "status": job.status,
        "label": params.get("label") or "",
        "node_ids": list(params.get("node_ids") or []),
        "connection_ids": list(params.get("connection_ids") or []),
        "started_at": job.started_at or job.created_at,
        "message": running.get("message") if running else None,
    }


def active_for_topology(db: Session, topology_id: str) -> list[dict[str, Any]]:
    return [activity_dict(j) for j in jobs.active_jobs(db, topology_id, kinds=LIVE_KINDS)]


async def stop_all(runner: JobRunner, topology_id: str, *, timeout: float = 15.0) -> int:
    """Stop every capture/traffic job of a topology and wait for them; returns how many."""
    with runner.session_factory() as db:
        ids = [j.id for j in jobs.active_jobs(db, topology_id, kinds=LIVE_KINDS)]
    await stop(runner, ids, "the topology is being destroyed", code="destroy", timeout=timeout)
    return len(ids)


async def stop(
    runner: JobRunner, ids: list[str], why: str, *, code: str, timeout: float = 15.0
) -> None:
    """Stop these jobs and wait for them; those still running after ``timeout`` are
    cancelled."""
    if not ids:
        return
    for job_id in ids:
        if not runner.request_stop(job_id, f"Stopping: {why}", code=code):
            runner.cancel(job_id, f"Cancelled: {why}")
    waits = [asyncio.ensure_future(runner.wait(j)) for j in ids]
    _, pending = await asyncio.wait(waits, timeout=timeout)
    if pending:
        for w in pending:
            w.cancel()
        for job_id in ids:
            runner.cancel(job_id, f"Cancelled: {why}")
        await asyncio.wait([asyncio.ensure_future(runner.wait(j)) for j in ids], timeout=timeout)


# ── dataset recordings own their lab ────────────────────────────────────


def recording_for(db: Session, topology_id: str) -> Job | None:
    """The topology's dataset recording, while one is queued or running."""
    found = jobs.active_jobs(db, topology_id, kinds=(RECORDING_KIND,))
    return found[0] if found else None


def refuse_if_recording(db: Session, topology_id: str) -> None:
    """409 ``recording_active`` while a dataset is recorded on the topology
    (call under ``runner.admission`` where a job is about to be created)."""
    rec = recording_for(db, topology_id)
    if rec is not None:
        label = (rec.params or {}).get("label") or "A dataset"
        raise Conflict(
            f"{label} is being recorded on this topology, and anything started now would "
            "end up in it unlabelled; stop the recording first",
            code="recording_active",
            job_id=rec.id,
        )


def busy_for_recording(db: Session, topology_id: str) -> list[dict[str, Any]]:
    """The topology's jobs that drive the lab (what a recording refuses to start over)."""
    return [
        {"job_id": j.id, "kind": j.kind, "label": (j.params or {}).get("label") or ""}
        for j in jobs.active_jobs(db, topology_id, kinds=DRIVING_KINDS)
    ]
