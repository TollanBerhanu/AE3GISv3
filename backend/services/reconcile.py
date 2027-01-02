"""Compare what the engine is running with what the DB believes.

- tracked: a lab whose hash matches a topology's engine_state
- orphan:  a lab on the engine that no topology references
- stale:   a topology marked deployed whose lab has no machines any more
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.errors import Conflict
from db.models import Exercise, ExerciseTry, Topology, User
from engine.base import DeploymentEngine, EngineState
from engine.kathara.naming import lab_hash as hash_for_name
from services import events, jobs
from services.accounts import LAB_STATUSES, owner_out, owners


def _state_hash(topo: Topology) -> str | None:
    state = EngineState.from_dict(topo.engine_state)
    if not state:
        return None
    return state.lab_hash or hash_for_name(state.lab_name)


async def report(db: Session, engine: DeploymentEngine) -> dict[str, Any]:
    labs = await engine.list_labs()
    topos = list(db.scalars(select(Topology)))
    by_hash: dict[str, Topology] = {}
    for t in topos:
        h = _state_hash(t)
        if h:
            by_hash[h] = t

    known = owners(db, {t.owner_id for t in by_hash.values() if t.owner_id})
    lab_rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for lab in labs:
        seen.add(lab.lab_hash)
        t = by_hash.get(lab.lab_hash)
        owner = owner_out(known, t.owner_id) if t else None
        lab_rows.append(
            {
                **lab.to_dict(),
                "classification": "tracked" if t else "orphan",
                "topology_id": t.id if t else None,
                "topology_name": t.name if t else None,
                "topology_status": t.status if t else None,
                "owner": owner,
                **(_in_use(db, t) if t else {}),
            }
        )

    stale = [
        {"topology_id": t.id, "topology_name": t.name, "lab_hash": h}
        for h, t in by_hash.items()
        if h not in seen and t.status in ("deployed", "error")
    ]
    return {"labs": lab_rows, "stale": stale}


def _in_use(db: Session, topo: Topology) -> dict[str, Any]:
    """What tells whether a lab can be stopped."""
    owner = db.get(User, topo.owner_id) if topo.owner_id else None
    return {
        "deployed_at": jobs.last_deploy_finished(db, topo.id),
        "owner_seen_at": owner.last_seen_at if owner else None,
        "exercise": db.scalar(
            select(Exercise.title)
            .join(ExerciseTry, ExerciseTry.exercise_id == Exercise.id)
            .where(
                Exercise.topology_id == topo.source_id,
                ExerciseTry.user_id == topo.owner_id,
                ExerciseTry.submitted_at.is_(None),
            )
            .limit(1)
        )
        if topo.source_id
        else None,
    }


async def apply(db: Session, engine: DeploymentEngine) -> dict[str, Any]:
    """Mark stale topologies idle. Orphans are only reported (purge is explicit)."""
    rep = await report(db, engine)
    for item in rep["stale"]:
        topo = db.get(Topology, item["topology_id"])
        if not topo:
            continue
        topo.status = "idle"
        topo.engine_state = None
        events.record(
            db,
            type="reconcile.stale",
            level="warning",
            message="No lab found on the engine for this deployment; status reset to idle",
            topology_id=topo.id,
            data={"lab_hash": item["lab_hash"]},
        )
    db.commit()
    return {
        "reset": len(rep["stale"]),
        "orphans": sum(1 for lab in rep["labs"] if lab["classification"] == "orphan"),
    }


async def purge(db: Session, engine: DeploymentEngine, lab_hash: str) -> dict[str, Any]:
    """Remove what is left of a lab. Somebody's running lab is no leftover: destroying
    it stops what runs in it first, can save it, and says who did it."""
    topos = [t for t in db.scalars(select(Topology)) if _state_hash(t) == lab_hash]
    for topo in topos:
        if topo.status in LAB_STATUSES:
            raise Conflict(
                f"This is the lab of '{topo.name}'; destroy it instead",
                code="lab_in_use",
                topology_id=topo.id,
            )
    await engine.purge(lab_hash)
    for topo in topos:
        topo.status = "idle"
        topo.engine_state = None
        events.record(
            db,
            type="reconcile.purged",
            level="warning",
            message="Lab purged from the engine",
            topology_id=topo.id,
            data={"lab_hash": lab_hash},
        )
    db.commit()
    return {"lab_hash": lab_hash, "topology_id": topos[-1].id if topos else None}
