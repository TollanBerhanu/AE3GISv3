"""Named checkpoints of a topology's lab (``services.checkpoints``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from api.access import owned_topology
from api.deps import get_db, get_runner, get_settings
from api.schemas import CheckpointIn, CheckpointOut, JobOut
from auth import current_identity
from config import Settings
from db.models import Topology
from services import accounts, checkpoints, jobs
from services.accounts import Identity
from services.jobs import JobRunner

router = APIRouter(prefix="/api/v1/topologies", tags=["checkpoints"])


@router.get("/{topology_id}/checkpoints", response_model=list[CheckpointOut])
def list_checkpoints(
    runner: JobRunner = Depends(get_runner), topo: Topology = Depends(owned_topology)
):
    """The topology's checkpoints, newest first."""
    return [checkpoints.summary(r, topo.data) for r in runner.checkpoints.list(topo.id)]


@router.post("/{topology_id}/checkpoints", response_model=JobOut, status_code=202)
def save_checkpoint(
    body: CheckpointIn,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
):
    """Save the running lab under a name (a job); it keeps running, each node
    pausing for a moment. 409 ``checkpoint_limit`` at ``AE3GIS_MAX_CHECKPOINTS``."""
    return jobs.job_to_dict(runner.checkpoints.start_save(db, topo, body.name))


@router.post(
    "/{topology_id}/checkpoints/{checkpoint_id}/restore", response_model=JobOut, status_code=202
)
def restore_checkpoint(
    checkpoint_id: str,
    save: bool = Query(
        False, description="First keep the current state as a checkpoint of its own."
    ),
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    settings: Settings = Depends(get_settings),
    identity: Identity = Depends(current_identity),
    topo: Topology = Depends(owned_topology),
):
    """Go back to a checkpoint (a job): destroys the running lab, puts the
    checkpoint's devices and links in the topology (a new version) and deploys
    it. Tutorials, datasets and scenarios stay as they are."""

    def admit() -> None:
        accounts.check_lab_cap(db, identity, topo, settings)

    return jobs.job_to_dict(
        runner.checkpoints.start_restore(db, topo, checkpoint_id, save=save, admit=admit)
    )


@router.delete("/{topology_id}/checkpoints/{checkpoint_id}", status_code=204)
async def delete_checkpoint(
    checkpoint_id: str,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
):
    await runner.checkpoints.delete(db, topo, checkpoint_id)
    return Response(status_code=204)
