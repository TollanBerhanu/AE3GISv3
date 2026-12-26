"""Link conditions on running labs: delay, jitter, loss and bandwidth.

A connection's ``conditions`` (``domain.link_conditions``) are part of the
saved topology. While its lab runs, the lab follows the saved design: ``sync``
compares it with what each deployed link has now and sets only the difference,
at the end of a deploy and whenever a save changes them (a job of kind
``link_conditions``, which never blocks deploy or destroy).

The same NetEm queue goes on both ends of a link, through one netns driver
helper for the whole lab (``tc`` from the tools image, so node images need
nothing). What a link has is kept on its entry in ``EngineState.links``:
``conditions`` once set, or ``conditions_error`` with what was asked for and
why it could not be done. A link that cannot be conditioned (a kernel without
NetEm, a stopped node) keeps working without its conditions, and so does the
deploy.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections import defaultdict
from typing import Any

from sqlalchemy.orm import Session

import catalog
from db.models import Job, Topology
from domain import link_conditions as domain
from domain.link_conditions import Conditions
from domain.plan import OWN_BRIDGE_WAIT_S
from domain.topology import iter_connections
from engine.base import EngineState
from services import events, jobs, netns_driver
from services.jobs import JobRunner

log = logging.getLogger(__name__)

KIND = "link_conditions"
Link = dict[str, Any]

# One sync at a time per topology: a deploy's last step and a save can meet.
_LOCKS: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def _wanted(link: Link) -> Conditions | None:
    """What a deployed link was last asked to have."""
    error = link.get("conditions_error")
    return error["wanted"] if error else link.get("conditions")


def pending(topo: Topology) -> dict[str, Conditions | None]:
    """The deployed links whose saved conditions differ from what they were last
    given, by connection id. A connection added or removed since the deploy is
    not one: the lab does not have it, or the design no longer describes it."""
    state = EngineState.from_dict(topo.engine_state)
    if topo.status != "deployed" or state is None:
        return {}
    saved = domain.by_connection(topo.data or {})
    return {
        link["connection_id"]: saved[link["connection_id"]]
        for link in state.links
        if link.get("connection_id") in saved and saved[link["connection_id"]] != _wanted(link)
    }


def errors(state: EngineState | None) -> dict[str, str]:
    """Why links lack the conditions they should have, by connection id."""
    return {
        link["connection_id"]: link["conditions_error"]["message"]
        for link in (state.links if state else [])
        if link.get("conditions_error")
    }


def without_conditions(links: list[Link]) -> list[Link]:
    """A plan's links as a fresh deploy leaves them: none has conditions yet."""
    return [{k: v for k, v in link.items() if k != "conditions"} for link in links]


# ── changing them ────────────────────────────────────────────────────────


def update(
    db: Session, runner: JobRunner, topo: Topology, changes: dict[str, Conditions | None]
) -> Job | None:
    """Save conditions for some connections, leaving the rest of the design as
    it is, and give them to the running lab. Unknown connection ids (not saved
    yet) are skipped. Returns the job applying them, if one is needed."""
    with runner.admission:
        db.refresh(topo)
        data = copy.deepcopy(topo.data or {})
        for ref in iter_connections(data):
            if ref.conn.get("id") in changes:
                wanted = changes[ref.conn["id"]]
                if wanted:
                    ref.conn[domain.KEY] = wanted
                else:
                    ref.conn.pop(domain.KEY, None)
        if data != topo.data:
            topo.data = data
            topo.version += 1
            events.record(
                db,
                type="topology.link_conditions",
                message=f"Link conditions changed ({len(changes)} link(s))",
                topology_id=topo.id,
            )
            db.commit()
            db.refresh(topo)
    return start_sync(db, runner, topo)


def start_sync(db: Session, runner: JobRunner, topo: Topology) -> Job | None:
    """After a save: a job that brings the running lab's links in line with the
    design, or None if they already are (or nothing is deployed)."""
    changes = pending(topo)
    if not changes:
        return None
    job = jobs.create_job(
        db,
        KIND,
        subject=f"{KIND}:{topo.id}",
        topology_id=topo.id,
        params={"connection_ids": list(changes)},
    )
    db.commit()
    db.refresh(job)
    runner.submit(job.id)
    return job


# ── applying them ────────────────────────────────────────────────────────


async def run_sync(runner: JobRunner, job_id: str) -> None:
    with runner.session_factory() as db:
        job = db.get(Job, job_id)
        assert job is not None and job.topology_id
        topology_id = job.topology_id
    async with runner.step(job_id, "links"):
        await sync(runner, job_id, topology_id)


async def sync(runner: JobRunner, job_id: str, topology_id: str) -> None:
    """Inside a job's ``links`` step: give the lab's links their saved
    conditions. A link that cannot have them is recorded and reported as a
    warning, never raised."""
    async with _LOCKS[topology_id]:
        with runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            changes = pending(topo) if topo else {}
            state = EngineState.from_dict(topo.engine_state) if topo else None
        if not changes or state is None:
            runner.progress(job_id, "links", "Nothing to change")
            return
        links = {
            link["connection_id"]: link
            for link in state.links
            if link.get("connection_id") in changes
        }
        try:
            failed = await _apply(runner, job_id, state, links, changes)
        except Exception as exc:
            log.warning("Link conditions of %s not applied: %s", topology_id, exc)
            failed = dict.fromkeys(changes, (str(exc) or type(exc).__name__)[:300])
        with runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            # Destroyed meanwhile: there is no lab left to describe.
            if topo and topo.status == "deployed" and topo.engine_state:
                _record(topo, changes, failed)
                db.commit()
        done = len(changes) - len(failed)
        runner.progress(job_id, "links", f"Set conditions on {done} of {len(changes)} link(s)")
        if failed:
            runner.event(
                job_id,
                "links.not_conditioned",
                f"{len(failed)} link(s) run without their conditions: "
                + "; ".join(sorted(set(failed.values()))),
                level="warning",
                data={"connections": failed},
            )


def _record(topo: Topology, changes: dict[str, Conditions | None], failed: dict[str, str]) -> None:
    engine_state = copy.deepcopy(topo.engine_state)
    for link in engine_state.get("links") or []:
        cid = link.get("connection_id")
        if cid not in changes:
            continue
        link.pop("conditions", None)
        link.pop("conditions_error", None)
        if cid in failed:
            link["conditions_error"] = {"wanted": changes[cid], "message": failed[cid]}
        elif changes[cid]:
            link["conditions"] = changes[cid]
    topo.engine_state = engine_state


async def _apply(
    runner: JobRunner,
    job_id: str,
    state: EngineState,
    links: dict[str, Link],
    changes: dict[str, Conditions | None],
) -> dict[str, str]:
    """Set or clear the queue on both ends of each link; the links that failed
    and why, by connection id."""
    assert runner.images is not None and runner.settings is not None
    image = catalog.tool_image("driver")
    await runner.images.ensure_images(
        runner, job_id, [image], step="links", stale_event="links.images_stale", rebuild_stale=True
    )
    pids = await runner.engine.node_pids(state)
    failed: dict[str, str] = {}
    commands: list[dict[str, Any]] = []
    for cid, link in links.items():
        ends = link["endpoints"]
        down = [ep["machine_name"] for ep in ends if ep["node"] not in pids]
        if down:
            failed[cid] = f"Not running: {', '.join(down)}"
            continue
        wanted = changes[cid]
        runner.log(job_id, f"{' - '.join(_end(e) for e in ends)}: {domain.describe(wanted)}")
        for ep in ends:
            commands.append(
                {
                    "id": f"{cid}/{ep['node']}",
                    "pid": pids[ep["node"]],
                    "argv": domain.set_argv(ep["interface"], wanted)
                    if wanted
                    else domain.clear_argv(ep["interface"]),
                }
            )
    await _claim_own_bridge_ports(runner, job_id, state, [links[c] for c in links if changes[c]])
    results = await netns_driver.run_commands(
        runner.engine,
        runner.settings,
        image=image,
        job_id=job_id,
        owner=runner.settings.ensure_instance_id(),
        lab_hash=state.lab_hash,
        purpose="links",
        commands=commands,
        cap_add=("NET_ADMIN",),
    )
    for cid, link in links.items():
        if cid in failed:
            continue
        for ep in link["endpoints"]:
            code, output = results[f"{cid}/{ep['node']}"]
            if code == 0 or (not changes[cid] and domain.nothing_to_clear(output)):
                continue
            runner.log(job_id, f"{_end(ep)}: {output or f'exit {code}'}")
            failed[cid] = domain.explain_failure(output)
    return failed


def _end(ep: dict[str, Any]) -> str:
    return f"{ep['machine_name']}:{ep['interface']}"


async def _claim_own_bridge_ports(
    runner: JobRunner, job_id: str, state: EngineState, links: list[Link]
) -> None:
    """Open vSwitch manages the queues of its ports and resets a foreign one at
    every reconfiguration, unless the port's QoS type is ``linux-noop``. Give
    the ports about to be conditioned that type, waiting for the image to
    enslave them first. Best effort: at worst that end loses its conditions."""
    ports: dict[str, list[str]] = defaultdict(list)
    for link in links:
        for ep in link["endpoints"]:
            if catalog.own_bridge(state.base_images.get(ep["node"], "")):
                ports[ep["node"]].append(ep["interface"])

    async def claim(node: str, names: list[str]) -> None:
        bridge = catalog.own_bridge(state.base_images[node])
        script = (
            f"i=0; for p in {' '.join(names)}; do "
            f"until ovs-vsctl list-ports {bridge} 2>/dev/null | grep -qx $p "
            f"|| [ $i -ge {OWN_BRIDGE_WAIT_S} ]; do i=$((i+1)); sleep 1; done; "
            '[ "$(ovs-vsctl get port $p qos)" != "[]" ] || ovs-vsctl set port $p qos=@q '
            "-- --id=@q create qos type=linux-noop; done"
        )
        try:
            code, _, err = await runner.engine.exec_output(
                state, node, ["sh", "-c", script], timeout=OWN_BRIDGE_WAIT_S + 15
            )
            if code:
                runner.log(job_id, f"{node}: {err.decode('utf-8', 'replace').strip()}")
        except Exception as exc:
            runner.log(job_id, f"{node}: {exc}")

    await asyncio.gather(*(claim(n, p) for n, p in ports.items()))


def register(runner: JobRunner) -> None:
    runner.register(KIND, run_sync)
