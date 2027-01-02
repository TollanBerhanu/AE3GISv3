"""Deploy / destroy (as jobs), link conditions and the exec-terminal WebSocket."""

from __future__ import annotations

import contextlib
import logging

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from api.access import WS_NOT_FOUND, WS_UNAUTHORIZED, lesson_of, owned_topology, ws_access
from api.deps import get_db, get_runner, get_settings
from api.errors import Invalid
from api.schemas import DeployedInterfacesOut, JobOut, LinkConditionsOut, LinkConditionsUpdate
from auth import current_identity
from config import Settings
from db.models import Topology
from domain import link_conditions as conditions
from domain.links import interfaces_by_node
from domain.topology import find_container
from engine.base import DeploymentEngine, EngineState
from services import accounts, deployment, jobs, link_conditions
from services.accounts import Identity
from services.jobs import JobRunner

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/topologies", tags=["deployment"])


@router.post("/{topology_id}/deploy", response_model=JobOut, status_code=202)
def deploy(
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    settings: Settings = Depends(get_settings),
    identity: Identity = Depends(current_identity),
    topo: Topology = Depends(owned_topology),
):
    """Start a deploy job. Poll ``/runtime`` (or ``/jobs/{id}``) for progress.
    A student over ``AE3GIS_STUDENT_MAX_LABS`` gets 409 ``lab_limit``."""

    def admit() -> None:
        accounts.check_lab_cap(db, identity, topo, settings)

    return jobs.job_to_dict(deployment.start_deploy(db, runner, topo, admit=admit))


@router.post("/{topology_id}/destroy", response_model=JobOut, status_code=202)
def destroy(
    save: bool = Query(
        False,
        description="Save every node's filesystem first; the next deploy resumes from it.",
    ),
    reset: bool = Query(
        False,
        description="A copy of a lesson: then start again from the lesson as it is now.",
    ),
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    identity: Identity = Depends(current_identity),
    topo: Topology = Depends(owned_topology),
):
    """Stop the lab (a job). ``reset`` does in one go what this and then ``POST
    .../reset`` would: nothing of the copy is kept but its checkpoints."""
    if reset:
        lesson_of(db, identity, topo)
        save = False
    job = deployment.start_destroy(db, runner, topo, save=save, reset=reset, by=identity.user_id)
    return jobs.job_to_dict(job)


@router.put("/{topology_id}/link-conditions", response_model=LinkConditionsOut)
def set_link_conditions(
    body: LinkConditionsUpdate,
    db: Session = Depends(get_db),
    runner: JobRunner = Depends(get_runner),
    topo: Topology = Depends(owned_topology),
):
    """Save delay, jitter, loss and bandwidth for some links, leaving the rest of
    the design as it is. A running lab gets them at once (follow ``job``; what
    could not be applied is in ``/runtime``'s ``link_errors``). Ids that are not
    a saved connection are skipped."""
    changes = {}
    for cid, wanted in body.connections.items():
        try:
            changes[cid] = conditions.parse(wanted.model_dump() if wanted else None)
        except ValueError as exc:
            raise Invalid(f"Link {cid}: {exc}", code="bad_conditions", connection=cid) from exc
    job = link_conditions.update(db, runner, topo, changes)
    return {"version": topo.version, "job": jobs.job_to_dict(job) if job else None}


@router.get("/{topology_id}/interfaces", response_model=DeployedInterfacesOut)
def get_interfaces(topo: Topology = Depends(owned_topology)):
    """Every deployed interface by node, and the links between them: what a
    capture can target. Reads the saved deploy state; no engine call."""
    links, mapping = deployment.deployed_links(topo)
    nodes = {
        node_id: [
            {
                "name": ep.interface,
                "collision_domain": ep.collision_domain,
                "connection_id": ep.connection_id,
                "peer_node_id": ep.peer_node_id,
                "ip": ep.ip,
            }
            for ep in eps
        ]
        for node_id, eps in interfaces_by_node(links).items()
    }
    return {"deployed": mapping != "none", "mapping": mapping, "nodes": nodes, "links": links}


@router.websocket("/ws/{topology_id}/exec/{container_id}")
async def exec_terminal(
    websocket: WebSocket,
    topology_id: str,
    container_id: str,
    token: str | None = Query(default=None),
):
    access = await ws_access(websocket, token, topology_id)
    if access == WS_UNAUTHORIZED:
        await websocket.close(code=WS_UNAUTHORIZED, reason="Forbidden")
        return
    engine: DeploymentEngine = websocket.app.state.engine
    # Only to read the topology: a terminal stays open for hours, and would keep
    # the connection as long.
    with websocket.app.state.session_factory() as db:
        # Someone else's topology reads as missing (as on the REST routes).
        topo = db.get(Topology, topology_id) if access != WS_NOT_FOUND else None
    try:
        await websocket.accept()
        if not topo:
            await websocket.send_text("Error: topology not found\r\n")
            await websocket.close(code=4004)
            return
        if not find_container(topo.data or {}, container_id):
            await websocket.send_text("Error: container not found\r\n")
            await websocket.close(code=4004)
            return
        state = EngineState.from_dict(topo.engine_state)
        if topo.status != "deployed" or not state:
            await websocket.send_text("Error: topology is not deployed\r\n")
            await websocket.close(code=4004)
            return
        try:
            container_name = await engine.resolve_container(state, container_id)
        except Exception as exc:
            await websocket.send_text(f"Error: {exc}\r\n")
            await websocket.close(code=4004)
            return
        await websocket.send_text(f"Connecting to {container_name}...\r\n")
        await engine.open_terminal(websocket, state, container_id, container_name)
        with contextlib.suppress(Exception):
            await websocket.close()
    except WebSocketDisconnect:
        pass
