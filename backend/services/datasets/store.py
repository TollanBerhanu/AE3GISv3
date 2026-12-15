"""Recordings and builds as the API shows them, and deleting a recording.

Datasets are kept until deleted (artifact garbage collection skips them);
deleting a recording removes its builds, files, logs and job rows.
"""

from __future__ import annotations

import shutil
from typing import Any

from sqlalchemy.orm import Session

from api.errors import Conflict, NotFound
from db.models import Job
from services import jobs
from services.artifacts import ArtifactStore
from services.datasets import build, recording
from services.jobs import JobRunner

V1 = "/api/v1"


def get_recording(db: Session, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.kind != recording.KIND:
        raise NotFound("Recording")
    return job


def get_build(db: Session, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.kind != build.KIND:
        raise NotFound("Dataset build")
    return job


def _file(job_id: str, name: str, size: int, rows: int | None, description: str) -> dict:
    return {
        "name": name,
        "size": size,
        "rows": rows,
        "description": description,
        "url": f"{V1}/jobs/{job_id}/artifacts/{name}",
    }


def build_out(job: Job, store: ArtifactStore) -> dict[str, Any]:
    params = job.params or {}
    result = job.result or None
    described = {f["name"]: f for f in (result or {}).get("files") or []}
    files = []
    if job.status == "succeeded":
        sizes = {a.name: a.size for a in store.list(job.id)}
        for name, f in described.items():
            if name in sizes:
                files.append(
                    _file(job.id, name, sizes[name], f.get("rows"), f.get("description") or "")
                )
    return {
        "id": job.id,
        "recording_id": params.get("recording_id") or "",
        "topology_id": job.topology_id or "",
        "status": job.status,
        "live": job.is_active,
        "labeled": bool((params.get("labeling") or {}).get("enabled")),
        "options": {"labeling": params.get("labeling"), "outputs": params.get("outputs")},
        "result": result,
        "files": files,
        "job": jobs.job_to_dict(job),
        "ws_path": f"{V1}/topologies/ws/{job.topology_id}/datasets/{job.id}",
        "download_url": f"{V1}/datasets/builds/{job.id}/download",
    }


def recording_out(
    db: Session, job: Job, store: ArtifactStore, *, full: bool = True
) -> dict[str, Any]:
    params = job.params or {}
    builds = build.builds_of(db, job.id)
    pcaps = []
    if not job.is_active:
        sizes = {a.name: a.size for a in store.list(job.id)}
        for p in (job.result or {}).get("points") or []:
            if p.get("file") and p["file"] in sizes:
                pcaps.append(
                    _file(
                        job.id,
                        p["file"],
                        sizes[p["file"]],
                        p.get("packets"),
                        f"Packets captured at {p['id']}",
                    )
                )
    return {
        "id": job.id,
        "topology_id": job.topology_id or "",
        "recipe_id": params.get("recipe_id") or "",
        "name": params.get("label") or "",
        "status": job.status,
        "live": job.is_active,
        "captures": params.get("captures") or [],
        "recipe": (params.get("recipe") or {}) if full else {},
        "result": job.result,
        "live_state": recording.live_state(job.id) if job.is_active else None,
        "builds": [build_out(b, store) for b in (builds if full else builds[:1])],
        "job": jobs.job_to_dict(job),
        "ws_path": f"{V1}/topologies/ws/{job.topology_id}/datasets/{job.id}",
        "pcap_files": pcaps,
    }


def delete_recording(db: Session, runner: JobRunner, store: ArtifactStore, job_id: str) -> None:
    rec = get_recording(db, job_id)
    builds = build.builds_of(db, rec.id)
    busy = [j for j in [rec, *builds] if j.is_active]
    if busy:
        raise Conflict(
            "Stop the recording or its build before deleting it",
            code="dataset_busy",
            job_id=busy[0].id,
        )
    for job in [rec, *builds]:
        shutil.rmtree(store.dir(job.id), ignore_errors=True)
        runner.logs.path(job.id).unlink(missing_ok=True)
        db.delete(job)
    db.commit()
