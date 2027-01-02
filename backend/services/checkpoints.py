"""Named checkpoints: points in a lab's life to go back to.

A checkpoint is what "save & destroy" keeps (``domain.saved_state``: an image per
node) plus the devices and links at that moment, saved while the lab keeps
running. Going back puts both in place of the topology's own and then deploys as
usual, so a checkpoint resumes exactly the way a saved lab does. Tutorials,
datasets, scenarios and the topology's name are not part of it: going back
leaves them as they are.

Each is a file, ``<data_dir>/checkpoints/<topology id>/<checkpoint id>.json``::

    {"id", "name", "created_at": iso, "design": {the DESIGN_KEYS of the topology's data},
     "source_version": int | None, "source_lab": digest | None,
     "saved": a saved-state record | None}

(``source_*``: in a student's copy, which version of the lesson its lab was from.)

Files, not a table, so an older AE3GIS still starts on the same data (Alembic
refuses a database newer than its code) and the checkpoints are still there
after returning to this one.

The saved state and the checkpoints may name the same images: going back makes a
checkpoint's record the topology's saved state. So an image goes only when none
of them names it, and one a running lab uses goes when that lab is next stopped
(``sweep``).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from api.errors import Conflict, Invalid, NotFound
from db.models import Job, Topology
from domain import saved_state, validation
from domain.lesson_update import DESIGN_KEYS, lab_digest
from engine.base import EngineState
from services import deployment, events, jobs, topologies
from services.accounts import holds_lab
from services.jobs import JobRunner

log = logging.getLogger(__name__)

MAX_NAME = 80


def design_of(data: dict[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (data or {}).items() if k in DESIGN_KEYS}


def with_design(data: dict[str, Any] | None, design: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in (data or {}).items() if k not in DESIGN_KEYS}, **design}


def summary(record: dict[str, Any], data: dict[str, Any] | None) -> dict[str, Any]:
    """What the API shows, for a topology whose data is now ``data``."""
    saved = saved_state.summary(record.get("saved"))
    return {
        "id": record["id"],
        "name": record["name"],
        "created_at": record["created_at"],
        "nodes": saved["nodes"] if saved else 0,
        "same_lab": lab_digest(record["design"]) == lab_digest(data),
    }


class Checkpoints:
    def __init__(self, directory: Path, runner: JobRunner, *, limit: int = 0) -> None:
        self.directory = directory
        self.runner = runner
        self.limit = limit

    def register(self) -> None:
        self.runner.register("checkpoint", self.run_save)
        self.runner.register("restore", self.run_restore)

    # ── records ──
    def _dir(self, topology_id: str) -> Path:
        # Ids are server-generated hex; never let one address another directory.
        if not topology_id.isalnum():
            raise NotFound("Checkpoint")
        return self.directory / topology_id

    def list(self, topology_id: str) -> list[dict[str, Any]]:
        """A topology's checkpoints, newest first."""
        out = []
        for path in self._dir(topology_id).glob("*.json"):
            try:
                out.append(json.loads(path.read_text()))
            except (OSError, ValueError):
                log.warning("Skipped an unreadable checkpoint: %s", path)
        return sorted(out, key=lambda r: r["created_at"], reverse=True)

    def get(self, topology_id: str, checkpoint_id: str) -> dict[str, Any]:
        found = next((r for r in self.list(topology_id) if r["id"] == checkpoint_id), None)
        if found is None:
            raise NotFound("Checkpoint")
        return found

    def _write(self, topology_id: str, record: dict[str, Any]) -> None:
        path = self._dir(topology_id) / f"{record['id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record))
        os.replace(tmp, path)

    def add(
        self,
        topology_id: str,
        name: str,
        design: dict[str, Any],
        saved: dict[str, Any] | None,
        *,
        source_version: int | None = None,
        source_lab: str | None = None,
    ) -> dict[str, Any]:
        record = {
            "id": uuid.uuid4().hex,
            "name": name[:MAX_NAME],
            "created_at": datetime.now(UTC).isoformat(),
            "design": design,
            "source_version": source_version,
            "source_lab": source_lab,
            "saved": saved,
        }
        self._write(topology_id, record)
        return record

    # ── images ──
    def images(self, topo: Topology) -> list[str]:
        """Every image the topology's saved state and checkpoints name."""
        records = [topo.saved_state, *(r.get("saved") for r in self.list(topo.id))]
        return sorted({ref for saved in records for ref in saved_state.refs(saved)})

    async def release(self, topo: Topology, refs: list[str]) -> None:
        """Remove those of ``refs`` that nothing of the topology's names any more."""
        held = set(self.images(topo))
        await self.runner.engine.remove_images([r for r in refs if r not in held])

    async def sweep(self, topology_id: str) -> None:
        """Remove every snapshot image of a topology that nothing names, best effort.

        Only from a job on the topology's subject: a save running alongside has
        images that no record names yet.
        """
        with self.runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
        if topo is None:
            return
        try:
            refs = await self.runner.engine.snapshot_refs(saved_state.repository(topology_id))
        except Exception as exc:
            log.warning("Could not list the snapshots of %s: %s", topology_id, exc)
            return
        await self.release(topo, refs)

    def forget(self, topology_id: str) -> None:
        """Drop a deleted topology's checkpoints (its ``images`` are the caller's to
        remove: ask for them before the delete)."""
        shutil.rmtree(self._dir(topology_id), ignore_errors=True)

    # ── requests ──
    def _check_room(self, topology_id: str) -> None:
        if self.limit and len(self.list(topology_id)) >= self.limit:
            raise Conflict(
                f"This topology already has {self.limit} checkpoints; delete one first",
                code="checkpoint_limit",
            )

    def start_save(self, db: Session, topo: Topology, name: str) -> Job:
        """Save the running lab as a checkpoint (a job); the lab stays up."""
        name = name.strip()
        if not name:
            raise Invalid("Give the checkpoint a name", code="bad_name")
        with self.runner.admission:
            db.refresh(topo)
            if jobs.active_job(db, topo.id):
                raise Conflict("A job is already running for this topology", code="job_active")
            if topo.status != "deployed" or not topo.engine_state:
                raise Conflict(
                    "Only a deployed lab can be saved", code="bad_state", status=topo.status
                )
            self._check_room(topo.id)
            job = self._create_job(db, topo, "checkpoint", {"name": name})
        self.runner.submit(job.id)
        return job

    def start_restore(
        self,
        db: Session,
        topo: Topology,
        checkpoint_id: str,
        *,
        save: bool = False,
        admit: Callable[[], None] | None = None,
    ) -> Job:
        """Go back to a checkpoint: destroy the lab if one is up, then deploy the
        checkpoint. ``save`` first keeps what is there now as a checkpoint of its own."""
        with self.runner.admission:
            db.refresh(topo)
            if jobs.active_job(db, topo.id):
                raise Conflict("A job is already running for this topology", code="job_active")
            record = self.get(topo.id, checkpoint_id)
            up = holds_lab(topo)
            if save:
                if up and topo.status != "deployed":
                    raise Conflict(
                        "Only a deployed lab can be saved; go back without saving",
                        code="bad_state",
                        status=topo.status,
                    )
                self._check_room(topo.id)
            if admit is not None:
                admit()
            diags = validation.validate(with_design(topo.data, record["design"]))
            if validation.has_errors(diags):
                raise Invalid(
                    "This checkpoint's topology has errors, so it cannot be deployed",
                    code="validation_failed",
                    diagnostics=[d.to_dict() for d in diags],
                )
            params = {"checkpoint_id": record["id"], "name": record["name"], "save": save}
            job = self._create_job(
                db, topo, "restore", params, status="destroying" if up else "deploying"
            )
        self.runner.submit(job.id)
        return job

    async def delete(self, db: Session, topo: Topology, checkpoint_id: str) -> None:
        with self.runner.admission:
            if jobs.active_job(db, topo.id):
                raise Conflict("A job is already running for this topology", code="job_active")
            record = self.get(topo.id, checkpoint_id)
            (self._dir(topo.id) / f"{record['id']}.json").unlink(missing_ok=True)
        events.record(
            db,
            type="checkpoint.deleted",
            message=f"Deleted checkpoint '{record['name']}'",
            topology_id=topo.id,
        )
        db.commit()
        await self.release(topo, saved_state.refs(record.get("saved")))

    @staticmethod
    def _create_job(
        db: Session, topo: Topology, kind: str, params: dict[str, Any], *, status: str | None = None
    ) -> Job:
        if status is not None:
            topo.status = status
        job = jobs.create_job(
            db, kind, subject=jobs.topology_subject(topo.id), topology_id=topo.id, params=params
        )
        db.commit()
        db.refresh(job)
        return job

    def _set_status(self, topology_id: str, status: str) -> None:
        with self.runner.session_factory() as db:
            db.get(Topology, topology_id).status = status
            db.commit()

    # ── jobs ──
    async def _capture(self, runner: JobRunner, job_id: str, topology_id: str, name: str) -> dict:
        """Inside a ``save`` step: what is there now becomes a checkpoint. A running
        lab's nodes are committed; without one, the saved state (if any) is kept."""
        with runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            state = EngineState.from_dict(topo.engine_state)
            saved = topo.saved_state if saved_state.refs(topo.saved_state) else None
            design = design_of(topo.data)
            source = {
                "source_version": topo.source_version,
                "source_lab": (topo.source_fingerprint or {}).get("lab"),
            }
        if state:
            saved = await deployment.save_nodes(runner, job_id, topology_id, state)
        record = self.add(topology_id, name, design, saved, **source)
        runner.event(job_id, "checkpoint.saved", f"Saved checkpoint '{record['name']}'")
        return record

    async def run_save(self, runner: JobRunner, job_id: str) -> None:
        with runner.session_factory() as db:
            job = db.get(Job, job_id)
            topology_id, name = job.topology_id, job.params["name"]
        async with runner.step(job_id, "save"):
            record = await self._capture(runner, job_id, topology_id, name)
        runner.set_result(job_id, {"checkpoint_id": record["id"]})

    async def run_restore(self, runner: JobRunner, job_id: str) -> None:
        assert runner.terminals is not None
        with runner.session_factory() as db:
            job = db.get(Job, job_id)
            topology_id, params = job.topology_id, job.params
            state = EngineState.from_dict(db.get(Topology, topology_id).engine_state)
        record = self.get(topology_id, params["checkpoint_id"])

        if state:
            await deployment.stop_activity(runner, job_id, topology_id)
        if params["save"]:
            try:
                async with runner.step(job_id, "save"):
                    await self._capture(runner, job_id, topology_id, f'Before "{record["name"]}"')
            except Exception:
                # Nothing was removed: whatever was there still is.
                self._set_status(topology_id, "deployed" if state else "idle")
                raise
        if state:
            try:
                async with runner.step(job_id, "undeploy"):
                    await runner.engine.destroy(state)
                    runner.terminals.lab_gone(topology_id)
                    await deployment.check_gone(runner, job_id, state, step="undeploy")
            except Exception:
                self._set_status(topology_id, "error")
                raise

        with runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            topo.status = "deploying"
            topo.engine_state = None
            topo.saved_state = record.get("saved")
            if topo.source_id and record.get("source_version") is not None:
                # The lab is the lesson's of back then; the text stays today's.
                topo.source_version = record["source_version"]
                topo.source_fingerprint = {
                    **(topo.source_fingerprint or {}),
                    "lab": record.get("source_lab"),
                }
            db.commit()
            topologies.update(db, topo, data=with_design(topo.data, record["design"]))
        runner.event(job_id, "checkpoint.restored", f"Going back to checkpoint '{record['name']}'")
        await self.sweep(topology_id)
        # From here on this is a deploy that resumes a saved lab, failures included.
        await deployment.run_deploy(runner, job_id)
