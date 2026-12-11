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
        for name, f in described.items():
            try:
                path = store.path(job.id, name)
            except ValueError:
                continue
            if path.is_file():
                files.append(
                    {
                        **_file(
                            job.id,
                            name,
                            path.stat().st_size,
                            f.get("rows"),
                            f.get("description") or "",
                        ),
                        "group": f.get("group") or "",
                    }
                )
    return {
        "id": job.id,
        "recording_id": params.get("recording_id") or "",
        "topology_id": job.topology_id or "",
        "status": job.status,
        "live": job.is_active,
        "warnings": list(params.get("warnings") or []),
        "labeled": bool((params.get("labeling") or {}).get("enabled")),
        "options": {
            "labeling": params.get("labeling"),
            "outputs": params.get("outputs"),
            "display_filters": params.get("display_filters") or {},
        },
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
    recipe = params.get("recipe") or {}
    result = dict(job.result or {})
    if not full:
        result.pop("points", None)  # thousands, in a big recording
    groups = result.get("groups") or [
        {"id": g["id"], "name": g["name"], "folder": g["folder"], "color": g.get("color") or ""}
        for g in recipe.get("groups") or []
    ]
    return {
        "id": job.id,
        "topology_id": job.topology_id or "",
        "recipe_id": params.get("recipe_id") or "",
        "name": params.get("label") or "",
        "status": job.status,
        "live": job.is_active,
        "warnings": list(params.get("warnings") or []),
        "captures": (params.get("captures") or []) if full else [],
        "groups": groups,
        "recipe": recipe if full else {},
        "result": result or None,
        "live_state": recording.live_state(job.id) if job.is_active else None,
        "builds": [build_out(b, store) for b in (builds if full else builds[:1])],
        "job": jobs.job_to_dict(job),
        "ws_path": f"{V1}/topologies/ws/{job.topology_id}/datasets/{job.id}",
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
