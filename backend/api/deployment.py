"""Deploy / destroy (as jobs), link conditions and the exec-terminal WebSocket."""

from __future__ import annotations

import logging
from functools import partial

from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from api.access import WS_NOT_FOUND, WS_UNAUTHORIZED, lesson_of, owned_topology, ws_access
from api.deps import get_db, get_runner, get_settings
from api.errors import Invalid
from api.schemas import (
    DeployedInterfacesOut,
    JobOut,
    LinkConditionsOut,
    LinkConditionsUpdate,
    OpenTerminalOut,
)
from auth import current_identity
from config import Settings
from db.models import Topology
from domain import link_conditions as conditions
from domain.links import interfaces_by_node
from domain.topology import find_container
from engine.base import DeploymentEngine, EngineState
from services import accounts, deployment, jobs, link_conditions, terminals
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


@router.get("/{topology_id}/terminals", response_model=list[OpenTerminalOut])
def open_terminals(
    request: Request,
    browser: str = Query(description="The random id this browser opened them with."),
    identity: Identity = Depends(current_identity),
    topo: Topology = Depends(owned_topology),
):
    """The caller's own terminals in this lab that are still there, the oldest first:
    what to open again after a page reload."""
    mine = request.app.state.terminals.open_on(
        identity.user_id, terminals.browser_id(browser), topo.id
    )
    return [{"node_id": node, "shown": shown} for node, shown in mine.items()]


@router.websocket("/ws/{topology_id}/exec/{container_id}")
async def exec_terminal(
    websocket: WebSocket,
    topology_id: str,
    container_id: str,
    token: str | None = Query(default=None),
    browser: str | None = Query(default=None),
):
    """A terminal on a device. With the same ``browser`` (a random id it keeps) the next
    connection goes on in the same shell; without one the shell ends with this one."""
    access, identity = await ws_access(websocket, token, topology_id)
    if access == WS_UNAUTHORIZED:
        await websocket.close(code=WS_UNAUTHORIZED, reason="Forbidden")
        return
    engine: DeploymentEngine = websocket.app.state.engine
    # Only to read the topology: a terminal stays open for hours, and would keep
    # the connection as long.
    with websocket.app.state.session_factory() as db:
        # Someone else's topology reads as missing (as on the REST routes).
        topo = db.get(Topology, topology_id) if identity else None

    async def refuse(why: object, code: int = WS_NOT_FOUND) -> None:
        await websocket.send_text(f"Error: {why}\r\n")
        await websocket.close(code=code)

    try:
        await websocket.accept()
        if not topo or not identity:
            return await refuse("topology not found")
        device = find_container(topo.data or {}, container_id)
        if not device:
            return await refuse("This device isn't in the saved topology. Save it first")
        state = EngineState.from_dict(topo.engine_state)
        if topo.status != "deployed" or not state:
            return await refuse("topology is not deployed")
        name = str(device.get("name") or container_id)
        if container_id not in state.nodes:
            return await refuse(
                f"{name} was added after this lab was deployed. "
                "Destroy and deploy the lab to start it"
            )
        key = terminals.Key(
            identity.user_id, terminals.browser_id(browser), topology_id, container_id
        )
        try:
            container_name = await engine.resolve_container(state, container_id)
            await websocket.send_text(f"Connecting to {name}...\r\n")
            start = partial(engine.open_shell, state, container_id, container_name, name)
            await websocket.app.state.terminals.serve(websocket, key, start)
        except terminals.TooManyShells as exc:
            await refuse(exc, terminals.TOO_MANY)
        except WebSocketDisconnect:
            raise
        except Exception as exc:
            await refuse(str(exc).replace(state.nodes[container_id], name))
    except (WebSocketDisconnect, RuntimeError):  # the browser left meanwhile
        pass
