"""Datasets: record a recipe on a deployed lab, build and rebuild it into flows
and features, download the bundle, and follow either live.

Staff only. Stop a recording (keeping what it captured, and still building)
with ``POST /jobs/{id}/stop``; cancel a build with ``POST /jobs/{id}/cancel``;
single files (a pcap, a table) download through ``/jobs/{id}/artifacts``.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import APIRouter, Depends, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from api.access import owned_topology, readable_job, writable_job, ws_guard
from api.deps import get_artifacts, get_db, get_runner
from api.errors import Conflict, Invalid, NotFound
from api.live_ws import ClientGone, forward, unless_disconnected
from api.schemas import (
    DatasetBuildOut,
    DatasetBuildRequest,
    DatasetFilterCheck,
    DatasetFilterCheckOut,
    DatasetRecipe,
    DatasetRecordingOut,
    DatasetRecordingRequest,
)
from auth import require_staff, ws_identity
from db.models import Job, Topology
from services import jobs, live, topologies
from services.accounts import Identity
from services.artifacts import ArtifactStore
from services.datasets import build, export, filters, recording, store
from services.jobs import JobRunner
from services.live import LiveHub

router = APIRouter(prefix="/api/v1", tags=["datasets"])


def stored_recipe_payload(data: dict[str, Any], recipe_id: str) -> dict[str, Any]:
    """A recipe saved in the topology (by id or name), checked like an inline one."""
    raw = recording.stored_recipe(data, recipe_id)
    try:
        return DatasetRecipe.model_validate(raw).model_dump()
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        raise Invalid(
            f"The saved recipe {raw.get('name') or recipe_id!r} is not valid: {where}: "
            f"{first.get('msg')}",
            code="bad_recipe",
        ) from None


@router.post(
    "/topologies/{topology_id}/datasets/recordings",
    response_model=DatasetRecordingOut,
    status_code=202,
)
def start_recording(
    topology_id: str,
    body: DatasetRecordingRequest,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Topology = Depends(owned_topology),
    __: Identity = Depends(require_staff),
):
    """Record a dataset: capture points start together, the blocks play, the
    activity ledger is written; a build follows (``auto_build``). The lab is
    the recording's meanwhile: 409 ``lab_busy`` (with the ``jobs`` driving it)
    when traffic, scenario or background runs are active, and those are
    refused (``recording_active``) until it ends."""
    topo = topologies.get_or_404(db, topology_id)
    req = body.model_dump()
    if body.recipe is None:
        req["recipe"] = stored_recipe_payload(topo.data or {}, body.recipe_id)
    job = recording.start_recording(db, runner, topo, req)
    return store.recording_out(db, job, artifacts)


@router.post(
    "/topologies/{topology_id}/datasets/filters/check", response_model=DatasetFilterCheckOut
)
async def check_filters(
    topology_id: str,
    body: DatasetFilterCheck,
    db: Session = Depends(get_db),
    _: Topology = Depends(owned_topology),
    __: Identity = Depends(require_staff),
):
    """Check filters before recording: a recipe ``group``'s filter is compiled
    as the recording would (``compiled``, ``direction``) and checked, like a
    ``bpf`` given as text (libpcap) and a Wireshark ``display`` filter
    (tshark). ``checked`` is false where the tool is missing here."""
    topo = topologies.get_or_404(db, topology_id)
    data = topo.data or {}
    out: dict[str, Any] = {}
    bpf = body.bpf
    if body.recipe is not None and body.group:
        links = (topo.engine_state or {}).get("links") or []
        made = filters.compile_group(body.recipe.model_dump(), body.group, data, links)
        if made.get("error"):
            out["error"] = made["error"]
        else:
            out["compiled"], out["direction"] = made["bpf"], made["direction"]
            bpf = made["bpf"]
    if bpf is not None:
        out["bpf"] = await asyncio.to_thread(filters.check_bpf, bpf)
    if body.display is not None:
        out["display"] = await asyncio.to_thread(filters.check_display, body.display)
    return out


@router.get(
    "/topologies/{topology_id}/datasets/recordings", response_model=list[DatasetRecordingOut]
)
def list_recordings(
    topology_id: str,
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Topology = Depends(owned_topology),
    __: Identity = Depends(require_staff),
):
    """Recordings, newest first, each with its latest build."""
    topologies.get_or_404(db, topology_id)
    return [
        store.recording_out(db, j, artifacts, full=False)
        for j in jobs.list_jobs(db, topology_id, limit, kinds=(recording.KIND,))
    ]


@router.get("/datasets/recordings/{job_id}", response_model=DatasetRecordingOut)
def get_recording(
    job_id: str,
    db: Session = Depends(get_db),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Job = Depends(readable_job),
    __: Identity = Depends(require_staff),
):
    return store.recording_out(db, store.get_recording(db, job_id), artifacts)


@router.delete("/datasets/recordings/{job_id}", status_code=204)
def delete_recording(
    job_id: str,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Job = Depends(writable_job),
    __: Identity = Depends(require_staff),
):
    """Delete a recording, its builds and their files (409 ``dataset_busy``
    while either runs)."""
    store.delete_recording(db, runner, artifacts, job_id)
    return Response(status_code=204)


@router.post(
    "/datasets/recordings/{job_id}/builds", response_model=DatasetBuildOut, status_code=202
)
def start_build(
    job_id: str,
    body: DatasetBuildRequest,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Job = Depends(writable_job),
    __: Identity = Depends(require_staff),
):
    """Build (again) from the recording's pcaps, with other labeling or
    outputs if given (otherwise the recipe's). 409 ``build_active`` while one runs."""
    store.get_recording(db, job_id)
    job = build.start_build(db, runner, job_id, body.model_dump(exclude_none=True))
    return store.build_out(job, artifacts)


@router.get("/datasets/builds/{job_id}", response_model=DatasetBuildOut)
def get_build(
    job_id: str,
    db: Session = Depends(get_db),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Job = Depends(readable_job),
    __: Identity = Depends(require_staff),
):
    return store.build_out(store.get_build(db, job_id), artifacts)


@router.get(
    "/datasets/builds/{job_id}/download",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_build(
    job_id: str,
    pcaps: bool = Query(default=True, description="Include the recording's pcap files"),
    group: str | None = Query(default=None, description="Only this group (its id)"),
    tables_only: bool = Query(
        default=False, description="Only the tables, README, manifest and labels"
    ),
    db: Session = Depends(get_db),
    artifacts: ArtifactStore = Depends(get_artifacts),
    _: Job = Depends(readable_job),
    __: Identity = Depends(require_staff),
):
    """The dataset as a zip, streamed: README, manifest, labels, each group's
    tables and (``pcaps``) the recording's pcap files, ledger and recipe; or
    one ``group``'s share; or (``tables_only``) no pcaps and no recording."""
    job = store.get_build(db, job_id)
    if job.status != "succeeded":
        raise Conflict("The build has not finished", code="build_not_ready", status=job.status)
    rec = store.get_recording(db, (job.params or {}).get("recording_id") or "")
    groups = {g["id"]: g for g in ((rec.params or {}).get("recipe") or {}).get("groups") or []}
    if group is not None and group not in groups:
        raise NotFound("Group")
    dirs = [
        c["dir"]
        for c in (rec.params or {}).get("captures") or []
        if group is None or c.get("group") == group
    ]
    stamp = (rec.started_at or rec.created_at).strftime("%Y%m%d-%H%M%S")
    top = f"{recording.slug((rec.params or {}).get('label') or 'dataset')}-{stamp}"
    if group is not None:
        top += f"-{groups[group]['folder']}"
    entries = export.entries(
        artifacts.dir(job.id),
        artifacts.dir(rec.id),
        dirs if pcaps and not tables_only else [],
        top=top,
        group=groups[group]["folder"] if group is not None else None,
        recording=not tables_only,
    )
    return StreamingResponse(
        export.stream_zip(entries),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{top}.zip"',
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-store",
        },
    )


@router.websocket("/topologies/ws/{topology_id}/datasets/{job_id}")
async def dataset_live(
    websocket: WebSocket,
    topology_id: str,
    job_id: str,
    token: str | None = Query(default=None),
):
    """A recording or a build, live. Recording: ``hello`` {recording},
    ``phase`` {phase}, ``status`` {elapsed, points}, ``block`` {block, status,
    started_at, ended_at}, ``output`` {block, proc, text}, ``end`` {result}
    (``result.build_job_id`` names the build that follows). Build: ``hello``
    {build}, ``progress`` {stage, message, …}, ``end`` {result}."""
    if not await ws_guard(websocket, token, topology_id):
        return
    app = websocket.app
    hub: LiveHub = app.state.live
    artifacts: ArtifactStore = app.state.artifacts
    session_factory = app.state.session_factory

    def info() -> tuple[str, dict[str, Any]] | None:
        with session_factory() as db:
            identity = ws_identity(websocket, token, db)
            job = db.get(Job, job_id)
            if (
                identity is None
                or not identity.is_staff
                or not job
                or job.topology_id != topology_id
                or job.kind not in (recording.KIND, build.KIND)
            ):
                return None
            if job.kind == recording.KIND:
                out = DatasetRecordingOut.model_validate(store.recording_out(db, job, artifacts))
                return "recording", out.model_dump(mode="json")
            out = DatasetBuildOut.model_validate(store.build_out(job, artifacts))
            return "build", out.model_dump(mode="json")

    def is_active() -> bool:
        with session_factory() as db:
            job = db.get(Job, job_id)
            return bool(job and job.is_active)

    first = await asyncio.to_thread(info)
    if first is None:
        await websocket.close(code=4004, reason="Not found")
        return
    await websocket.accept()
    try:
        try:
            channel = await unless_disconnected(
                websocket, live.wait_for_channel(hub, job_id, is_active)
            )
        except ClientGone:
            return
        sub = channel.subscribe(maxsize=512)[0] if channel is not None else None
        hello = await asyncio.to_thread(info)
        kind, body = hello or first
        await websocket.send_json({"type": "hello", kind: body})
        if sub is None:
            await websocket.send_json({"type": "end", "result": body.get("result")})
            await websocket.close()
            return
        try:
            await forward(websocket, sub)
        finally:
            channel.unsubscribe(sub)
        with contextlib.suppress(Exception):
            await websocket.close()
    except WebSocketDisconnect:
        pass
