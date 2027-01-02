"""The lab a student handed in: a copy per submitted try, for their instructor to open.

Submitting never waits for it, and never fails because of it: the try ends first,
then a ``submission`` job saves the lab the way a checkpoint does, while it keeps
running. As the topology's own job it keeps the student from destroying or
redeploying the lab for those seconds, and starting over waits for it too, as does
starting another exercise with a lab setup (it would change what is being copied,
or fail on a node that is paused for it). A lab that isn't running at Submit but was
kept by "save & destroy" is handed in as it was saved.

**The copy belongs to the try,** not to the student's topology: its images have a
repository of their own, so it outlives a reset or an unpublished lesson and goes
with the try (``prune``, after anything that deletes tries). Of the tries of one
student at one exercise, the first and the latest keep theirs: every try is kept, but
a lab takes far more room than what was written about it. Only students' tries
have one, since only those can be opened. Each is a file,
``<data_dir>/submissions/<try id>.json``::

    {"try_id", "status": "saving" | "saved" | "none" | "failed" | "dropped", "error": str | None,
     "design": {checkpoints.DESIGN_KEYS}, "saved": a saved-state record | None,
     "opened": {staff user id: topology id}}

Files, as checkpoints are: they are still there once the try's row is gone, when
the images it had have to be found.

**Opening one** makes an ordinary topology of the instructor's own, with its own
tags on the images, a saved state that Resume starts from, and a checkpoint to go
back to. So nothing done there reaches the student's lab or the copy, and
deleting it leaves the copy.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.errors import Conflict
from db.models import Exercise, ExerciseTry, Job, Topology, User
from domain import saved_state
from engine.base import EngineState
from services import checkpoints, deployment, events, jobs, topologies
from services.accounts import Identity, holds_lab
from services.jobs import JobRunner

log = logging.getLogger(__name__)

Json = dict[str, Any]

CHECKPOINT = "As submitted"
# Labs saved at once on the host: a class submits together when the time is up. The
# engine already saves a lab's nodes side by side, so more labs would be no faster
# and only keep each node paused for longer.
PARALLEL = 2


class Submissions:
    def __init__(self, directory: Path, runner: JobRunner) -> None:
        self.directory = directory
        self.runner = runner
        # Tries whose lab is being saved by this process -> the topology it is.
        self._active: dict[str, str] = {}
        self._gate: asyncio.Semaphore | None = None
        self._opening: asyncio.Lock | None = None

    def register(self) -> None:
        self.runner.register("submission", self.run_save)

    # ── records ──
    def _path(self, try_id: str) -> Path:
        return self.directory / f"{try_id}.json"

    def get(self, try_id: str) -> Json | None:
        try:
            record = json.loads(self._path(try_id).read_text())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.warning("Unreadable submission: %s", self._path(try_id))
            return None
        if record["status"] == "saving" and try_id not in self._active:
            record.update(status="failed", error="The server restarted during the save")
        return record

    def _write(self, try_id: str, **record: Any) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self._path(try_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"try_id": try_id, **record}))
        os.replace(tmp, path)

    def view(self, try_id: str) -> Json | None:
        """What the instructor's API shows (None: submitted before labs were kept)."""
        record = self.get(try_id)
        if record is None:
            return None
        saved = saved_state.summary(record.get("saved"))
        return {
            "status": record["status"],
            "saved_at": saved["created_at"] if saved else None,
            "error": record.get("error"),
        }

    def saving(self, try_id: str) -> bool:
        return try_id in self._active

    def copying(self, topology_id: str) -> bool:
        """Whether a try handed in from this lab still waits for its copy."""
        return topology_id in self._active.values()

    # ── saving ──
    def take(self, db: Session, topology_id: str, t: ExerciseTry) -> None:
        """A try was just submitted: save its lab, in the background (on the loop)."""
        user = db.get(User, t.user_id) if t.user_id else None
        if user is None or user.role != "student":
            return
        try:
            self._write(t.id, status="saving")
        except OSError:  # a full disk: the submission counts all the same
            log.exception("Submission %s: the lab could not be saved", t.id)
            return
        self._active[t.id] = topology_id
        self.runner.spawn(self._take(topology_id, t.id), name=f"submission:{t.id}")

    async def _take(self, topology_id: str, try_id: str) -> None:
        started = False
        try:
            while True:
                with self.runner.session_factory() as db, self.runner.admission:
                    topo = db.get(Topology, topology_id)
                    busy = jobs.active_job(db, topology_id)
                    if busy is None and topo is not None and topo.status == "deployed":
                        job = jobs.create_job(
                            db,
                            "submission",
                            subject=jobs.topology_subject(topology_id),
                            topology_id=topology_id,
                            params={"try_id": try_id},
                        )
                        db.commit()
                        self.runner.submit(job.id)
                        started = True  # ``run_save`` ends it
                        return
                    kept = topo.saved_state if topo is not None else None
                    design = checkpoints.design_of(topo.data) if topo is not None else {}
                if busy is not None:
                    await self.runner.wait(busy.id)
                    continue
                if not saved_state.refs(kept):
                    self._write(try_id, status="none")
                    return
                saved, tags = saved_state.moved(kept, saved_state.repository(try_id))
                await self.runner.engine.tag_images(tags)
                self._write(try_id, status="saved", design=design, saved=saved)
                return
        except Exception as exc:
            log.exception("Submission %s: the lab could not be saved", try_id)
            self._write(try_id, status="failed", error=str(exc) or type(exc).__name__)
        finally:
            if not started:
                await self._settle(try_id)

    async def run_save(self, runner: JobRunner, job_id: str) -> None:
        with runner.session_factory() as db:
            job = db.get(Job, job_id)
            topology_id, try_id = job.topology_id, job.params["try_id"]
            topo = db.get(Topology, topology_id)
            state, design = (
                EngineState.from_dict(topo.engine_state),
                checkpoints.design_of(topo.data),
            )
        if self._gate is None:
            self._gate = asyncio.Semaphore(PARALLEL)
        try:
            async with runner.step(job_id, "save", "Waiting for other labs"), self._gate:
                runner.progress(job_id, "save", "Copying it for your instructor")
                saved = await deployment.save_nodes(
                    runner, job_id, topology_id, state, repository=saved_state.repository(try_id)
                )
                if not saved_state.refs(saved):
                    raise RuntimeError("None of its devices was there to save")
            self._write(try_id, status="saved", design=design, saved=saved)
        except Exception as exc:
            self._write(try_id, status="failed", error=str(exc) or type(exc).__name__)
            raise
        finally:
            await self._settle(try_id)

    async def _settle(self, try_id: str) -> None:
        """The save is over: from here on the copy goes with its try, which may be
        gone already (``prune`` left it alone meanwhile), and the one between it and
        the first isn't kept any longer."""
        self._active.pop(try_id, None)
        self.schedule_prune()

    # ── going ──
    async def _remove_images(self, try_id: str) -> bool:
        engine = self.runner.engine
        try:
            # All it has, whatever the record names: a save cut short names none.
            await engine.remove_images(await engine.snapshot_refs(saved_state.repository(try_id)))
        except Exception as exc:
            log.warning("Submission %s: images left for the next clean-up: %s", try_id, exc)
            return False
        return True

    async def prune(self) -> None:
        """Remove the copies of tries that no longer exist, and the labs of those
        between a student's first and latest."""
        ids = {p.stem for p in self.directory.glob("*.json")}
        if not ids:
            return
        kept: dict[tuple[str, str], list[str]] = defaultdict(list)
        with self.runner.session_factory() as db:
            for try_id, *whose in db.execute(
                select(ExerciseTry.id, ExerciseTry.exercise_id, ExerciseTry.user_id).order_by(
                    ExerciseTry.number
                )
            ):
                kept[tuple(whose)].append(try_id)
        gone = ids - {try_id for tries in kept.values() for try_id in tries} - set(self._active)
        for try_id in gone:
            if await self._remove_images(try_id):
                self._path(try_id).unlink(missing_ok=True)
        async with self._one_at_a_time():  # not while one of them is being opened
            for tries in kept.values():
                records = {t: self.get(t) for t in tries if t in ids} if len(tries) > 2 else {}
                saved = [t for t, r in records.items() if r and r["status"] == "saved"]
                for try_id in saved[1:-1]:
                    if await self._remove_images(try_id):
                        self._write(try_id, status="dropped")

    def schedule_prune(self) -> None:
        """After anything that may have deleted tries (call on the app loop)."""
        self.runner.spawn(self._prune_logged(), name="submissions:prune")

    async def _prune_logged(self) -> None:
        try:
            await self.prune()
        except Exception:  # pragma: no cover - defensive: the next one tries again
            log.exception("Cleaning up submitted labs failed")

    def _one_at_a_time(self) -> asyncio.Lock:
        if self._opening is None:
            self._opening = asyncio.Lock()
        return self._opening

    # ── opening ──
    async def open(self, db: Session, identity: Identity, ex: Exercise, t: ExerciseTry) -> Topology:
        """The caller's own topology with the lab as it was handed in: the one they
        opened before, if it is still there. Unless that one has a lab or a save of
        its own, Resume starts from what was submitted."""
        async with self._one_at_a_time():  # two clicks: one topology
            record = self.get(t.id)
            if record is None or record["status"] != "saved":
                raise Conflict("There is no saved lab for this try", code="lab_not_saved")
            who = identity.user_id or ""
            topo = db.get(Topology, record.get("opened", {}).get(who, ""))
            if topo is not None:
                keeps = saved_state.refs(topo.saved_state) or holds_lab(topo)
                if keeps or jobs.active_job(db, topo.id):
                    return topo
            present = await self.runner.engine.images_present(saved_state.refs(record["saved"]))
            if not any(present.values()):
                raise Conflict(
                    "The saved lab's images are no longer on this machine", code="lab_images_gone"
                )
            new = topo is None
            if topo is None:
                name = _name(db, ex, t)
                topo, _ = topologies.create(
                    db,
                    name=name,
                    data={"name": name, **record["design"]},  # the editor shows the data's
                    owner_id=identity.owner_id,
                )
            topo.submission_of = t.id
            saved, tags = saved_state.moved(record["saved"], saved_state.repository(topo.id))
            try:
                await self.runner.engine.tag_images({s: d for s, d in tags.items() if present[s]})
            except Exception:
                await self.runner.engine.remove_images(list(tags.values()))
                if new:
                    topologies.delete(db, topo)
                raise
            topo.saved_state = saved
            if new:
                self.runner.checkpoints.add(topo.id, CHECKPOINT, record["design"], saved)
                events.record(
                    db,
                    type="topology.submission_opened",
                    message=f"Opened from the lab submitted for '{ex.title}'",
                    topology_id=topo.id,
                )
                record.setdefault("opened", {})[who] = topo.id
                self._write(**record)
            db.commit()
            db.refresh(topo)
            return topo


def _name(db: Session, ex: Exercise, t: ExerciseTry) -> str:
    user = db.get(User, t.user_id)
    again = f" (try {t.number})" if t.number > 1 else ""
    return f"{user.username if user else 'Student'}: {ex.title}{again}"
