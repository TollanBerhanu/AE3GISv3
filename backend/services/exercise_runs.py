"""What exercises run in a lab: setup, checks, "Try it now", "Test this exercise".

None of it is a job. A job's row, events and log are readable by whoever owns
the lab, a student included, and would name what is checked and where. So runs
live here, in memory: who is busy with what, polled through the exercise
itself. A restart forgets them, and nothing half done is left behind: a check
writes its results in one go at the end, a try starts only once its setup
succeeded.

**A check that could not run is never a failed goal, nor a met one.** Each
check says ``met``, ``unmet`` or ``error`` with a reason. The lab is looked at
before and after: if a node a check needed is not running, or is not the same
container any more, or the lab went down meanwhile, the result is an ``error``
("can't reach" would otherwise be met by a lab being destroyed).

- *Command* checks run in the node (``docker exec``) with a time limit, their
  output capped. What the output must contain is compared here and never enters
  the node; the command itself can be seen there by a student who looks while it
  runs.
- *Reach* checks run from outside every node, through the netns driver, in the
  source node's network namespace: they need nothing of the node's image and
  leave nothing to see in it. One helper serves all of a student's.

At most ``exercise_parallel`` checks run at once on the host; a class pressing
the button together waits its turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

import catalog
from api.errors import ApiError, Conflict, Invalid
from db.models import Exercise, ExerciseTry, Job, Topology, utcnow
from domain import exercise_values
from domain import exercises as domain
from domain.agent_views import node_names
from domain.topology import find_container
from engine.base import EngineState
from services import activity, exercises, jobs, marked, netns_driver, traffic
from services.jobs import JobRunner

log = logging.getLogger(__name__)

Json = dict[str, Any]
Key = tuple[str, str]  # exercise id, whose try

# Marks what a setup keeps running (see ``services.marked``).
MARKER = "AE3GIS_EX"
MATCH_CAP = 1_000_000  # bytes of a command's output searched
SHOW_CAP = 4_000  # characters of it an instructor gets to read
TRAFFIC_LABEL = "Everyday traffic"
# A process counts as the setup's this long after it ended (its start is known to
# about a second).
SETUP_GRACE_S = 1.0
OTHER_TRAFFIC = (
    "Other traffic is running in this lab, so the exercise can't start its own. Stop it "
    "under More → Monitors, captures & traffic, then try again"
)
SETUP_FAILED = "The lab couldn't be set up. Try again, or tell your instructor"
# A command that only works once (``mkdir``, ``useradd``) fails in a lab that was
# set up before: trying again there never helps.
SETUP_COMMAND_FAILED = (
    "The lab couldn't be set up. Destroy it without saving, which clears your work in it, "
    "and deploy it again. If that doesn't help, tell your instructor"
)


@dataclass
class Result:
    """One check or command. ``output`` and ``exit_code`` are for the instructor."""

    status: str  # met | unmet | error
    reason: str = ""
    detail: str = ""  # which device, what went wrong: the instructor's
    exit_code: int | None = None
    output: str = ""

    def to_dict(self) -> Json:
        return dict(self.__dict__)


@dataclass
class Lab:
    """A deployed lab at one moment."""

    topology_id: str
    state: EngineState
    data: Json
    deployed_at: datetime | None
    names: dict[str, str] = field(default_factory=dict)
    pids: dict[str, int] = field(default_factory=dict)

    def name(self, node: str) -> str:
        return self.names.get(node) or node

    def address(self, node: str) -> str | None:
        """The node's address in the lab that runs (its design may have moved on):
        its own IP if one of its interfaces has it, else its first."""
        found = [
            str(ep["ip"])
            for link in self.state.links
            for ep in link.get("endpoints") or []
            if ep.get("node") == node and ep.get("ip")
        ]
        own = str((find_container(self.data, node) or {}).get("ip") or "").strip()
        ip = own if own and (own in found or not found) else (found[0] if found else "")
        return ip.split("/")[0] or None


def _still_copying() -> Conflict:
    return Conflict(
        "Your lab is still being copied for your instructor; try again in a moment",
        code="job_active",
    )


def _preparing(what: str) -> Conflict:
    return Conflict(
        f"Another exercise is being {what} in this lab; try again in a moment", code="job_active"
    )


class ExerciseRuns:
    def __init__(self, runner: JobRunner) -> None:
        self.runner = runner
        # What is being done for whom, and why the last setup did not work.
        self._busy: dict[Key, Json] = {}
        self._problems: dict[Key, str] = {}
        # An instructor's test of an exercise, by topology (the last one stays).
        self._tests: dict[str, Json] = {}
        # Topology -> when the lab was deployed that a test ran solutions in: what they
        # did is still there until the next deploy.
        self._tested: dict[str, datetime | None] = {}
        # Topology -> node -> until when what started there is a lab setup's (unix
        # seconds): the live lab view leaves it out. In memory: after a restart it
        # goes by ``hidden_commands`` alone.
        self.set_up_until: dict[str, dict[str, float]] = {}
        # Topology -> the traffic run a lab setup started last, which the next setup
        # replaces. In memory: a restart ends every run.
        self._traffic: dict[str, str] = {}
        # Topology -> the exercise a lab setup last ran for, which ended what the one
        # before had running; and the topologies where one runs now.
        self._prepared_for: dict[str, str] = {}
        self._preparing: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._gate: asyncio.Semaphore | None = None

    # ── who is busy ──
    def busy(self, exercise_id: str, user_id: str) -> Json | None:
        return self._busy.get((exercise_id, user_id))

    def problem(self, exercise_id: str, user_id: str) -> str | None:
        return self._problems.get((exercise_id, user_id))

    def test_state(self, topology_id: str) -> Json | None:
        return self._tests.get(topology_id)

    def _spawn(self, coro: Any, name: str) -> None:
        task = self.runner.spawn(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def cancel_all(self) -> None:
        """At shutdown: the results of a check in progress are dropped."""
        for task in list(self._tasks):
            task.cancel()

    @property
    def gate(self) -> asyncio.Semaphore:
        if self._gate is None:
            self._gate = asyncio.Semaphore(max(1, self.runner.settings.exercise_parallel))
        return self._gate

    # ── the lab ──
    @staticmethod
    def require_lab(db: Session, topo: Topology) -> None:
        if topo.status != "deployed" or not topo.engine_state:
            raise Conflict("Deploy the lab first", code="bad_state", status=topo.status)
        activity.refuse_if_recording(db, topo.id)

    def _read_lab(self, topology_id: str) -> Lab | None:
        with self.runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            state = EngineState.from_dict(topo.engine_state) if topo else None
            if topo is None or topo.status != "deployed" or state is None:
                return None
            data = topo.data or {}
            return Lab(
                topology_id,
                state,
                data,
                jobs.last_deploy_finished(db, topology_id),
                node_names(data),
            )

    async def _lab(self, topology_id: str) -> Lab | None:
        lab = await asyncio.to_thread(self._read_lab, topology_id)
        if lab is not None:
            lab.pids = await self.runner.engine.node_pids(lab.state)
        return lab

    # ── checks ──
    async def evaluate(self, topology_id: str, goals: list[Json]) -> dict[str, Result]:
        """Run the goals' checks in the lab, side by side, once it has been up long
        enough for its services. One entry per goal, whatever happens."""
        try:
            before = await self._lab(topology_id)
            if goals and before is not None and before.deployed_at is not None:
                up = (utcnow() - before.deployed_at).total_seconds()
                wait = self.runner.settings.exercise_settle_seconds - up
                if wait > 0:
                    await asyncio.sleep(wait)
                    before = await self._lab(topology_id)
        except Exception as exc:
            log.warning("Exercise check: cannot see the lab of %s: %s", topology_id, exc)
            return {g["id"]: Result("error", "failed", str(exc)) for g in goals}
        if before is None:
            return {g["id"]: Result("error", "changed", "The lab isn't up") for g in goals}
        out: dict[str, Result] = {}
        commands, reaches = [], []
        for goal in goals:
            check = goal["check"]
            bad = self._unusable(before, check)
            if bad is not None:
                out[goal["id"]] = bad
            elif check["type"] == "reach":
                reaches.append(goal)
            else:
                commands.append(goal)

        async def one(goal: Json) -> None:
            out[goal["id"]] = await self._command_check(before, goal["check"])

        await asyncio.gather(*(one(g) for g in commands), self._reach_checks(before, reaches, out))

        try:
            after = await self._lab(topology_id)
        except Exception as exc:
            log.warning("Exercise check: lost sight of the lab of %s: %s", topology_id, exc)
            after = None
        for goal in commands + reaches:
            nodes = domain.nodes_of(goal["check"])
            same = (
                after is not None
                and after.deployed_at == before.deployed_at
                and all(after.pids.get(n) == before.pids.get(n) for n in nodes)
            )
            if not same:
                out[goal["id"]] = Result(
                    "error", "changed", "The lab stopped or changed during the check"
                )
        return out

    @staticmethod
    def _unusable(lab: Lab, check: Json) -> Result | None:
        for node in domain.nodes_of(check):
            if node not in lab.state.nodes:
                return Result("error", "missing", f"{lab.name(node)} is not in the deployed lab")
            if node not in lab.pids:
                return Result("error", "down", f"{lab.name(node)} is not running")
        return None

    async def run_in(self, topology_id: str, node: str, command: str, limit: float) -> Result:
        """A command in a device, for someone who works in the lab from here (the AI
        student): how it ended and what it printed."""
        lab = await self._lab(topology_id)
        if lab is None:
            return Result("error", "changed", "The lab isn't up")
        bad = self._unusable(lab, {"type": "command", "node": node})
        return bad or (await self._run(lab, node, command, limit))[0]

    async def start_in(self, topology_id: str, node: str, command: str) -> str | None:
        """Start something there that keeps running; why it couldn't be, else None."""
        lab = await self._lab(topology_id)
        if lab is None:
            return "The lab isn't up"
        bad = self._unusable(lab, {"type": "command", "node": node})
        if bad is not None:
            return bad.detail
        argv = marked.argv_for(command)
        return (await self.runner.engine.exec_detached(lab.state, [(node, argv)]))[0]

    async def _command_check(self, lab: Lab, check: Json) -> Result:
        limit = self.runner.settings.exercise_check_max_seconds
        async with self.gate:
            res, raw = await self._run(lab, check["node"], check["command"], limit)
        if res.status == "error":
            return res
        wanted = (check.get("contains") or "").strip()
        if not wanted:
            return res
        res.status = "met" if domain.normalize(wanted) in domain.normalize(raw) else "unmet"
        if res.status == "unmet" and domain.normalize(wanted) in domain.normalize(res.output):
            # "cat: /etc/hmi.nft: No such file": naming what it didn't find is no answer.
            res.detail = "the text is only in an error message, which doesn't count. If it should, end the command with 2>&1"
        return res

    async def _run(self, lab: Lab, node: str, command: str, limit: float) -> tuple[Result, str]:
        """A command in a node: (``met`` when it exited 0, else ``unmet``; or why it
        did not run to its end), and what it printed, error messages left out, for
        matching."""
        both, printed = bytearray(), bytearray()

        def keep(buf: bytearray, data: bytes) -> None:
            if len(buf) < MATCH_CAP:
                buf.extend(data[: MATCH_CAP - len(buf)])

        def out(data: bytes) -> None:
            keep(both, data)
            keep(printed, data)

        try:
            stream = await self.runner.engine.exec_stream(lab.state, node, marked.argv_for(command))
        except LookupError as exc:
            return Result("error", "down", str(exc)), ""
        except Exception as exc:
            log.warning("Exercise command could not start in %s: %s", node, exc)
            return Result("error", "failed", str(exc)), ""
        pump = asyncio.ensure_future(stream.pump(out, lambda data: keep(both, data)))
        try:
            done, _ = await asyncio.wait({pump}, timeout=limit)
        finally:
            if not pump.done():
                with contextlib.suppress(Exception):
                    await stream.remove()
                pump.cancel()
        text = bytes(printed).decode("utf-8", "replace")
        shown = bytes(both).decode("utf-8", "replace")
        if len(shown) > SHOW_CAP:
            shown = shown[:SHOW_CAP] + "\n…"
        if not done:
            return Result(
                "error",
                "timeout",
                f"Still running after {limit:g} s, so it was stopped",
                None,
                shown,
            ), text
        if pump.exception() is not None:
            return Result("error", "failed", str(pump.exception()), None, shown), text
        code = pump.result()
        if code in domain.NOT_RUN:
            why = f"Exit code {code}: a command isn't there, or can't be run"
            return Result("error", "no_command", why, code, shown), text
        if code in domain.KILLED:
            return Result("error", "changed", "It was killed", code, shown), text
        return Result("met" if code == 0 else "unmet", "", "", code, shown), text

    async def _reach_checks(self, lab: Lab, goals: list[Json], out: dict[str, Result]) -> None:
        if not goals:
            return
        settings = self.runner.settings
        commands = []
        for goal in goals:
            check = goal["check"]
            ip = lab.address(check["to"])
            if ip is None:
                out[goal["id"]] = Result(
                    "error", "missing", f"{lab.name(check['to'])} has no IP address in this lab"
                )
                continue
            commands.append(
                {
                    "id": goal["id"],
                    "pid": lab.pids[check["node"]],
                    "argv": domain.reach_argv(ip, check.get("port")),
                }
            )
        if not commands:
            return
        run_id = uuid.uuid4().hex
        try:
            image = await self._tools_image()
            async with self.gate:
                results = await netns_driver.run_commands(
                    self.runner.engine,
                    settings,
                    image=image,
                    job_id=run_id,
                    owner=settings.ensure_instance_id(),
                    lab_hash=lab.state.lab_hash,
                    purpose="check",
                    commands=commands,
                    timeout_s=60,
                )
        except Exception as exc:
            log.warning("Exercise reach checks failed on %s: %s", lab.topology_id, exc)
            for c in commands:
                out[c["id"]] = Result("error", "tools", str(exc) or type(exc).__name__)
            return
        by_id = {g["id"]: g["check"] for g in goals}
        for c in commands:
            check = by_id[c["id"]]
            _code, output = results[c["id"]]
            up = domain.reached(output)
            if up is None:
                out[c["id"]] = Result("error", "tools", output.strip()[:300] or "No answer")
                continue
            ip, port = c["argv"][-2], check.get("port")
            what = (
                f"{ip} {'answers' if up else 'does not answer'}"
                f"{f' on port {port}' if port else ' to ping'} from {lab.name(check['node'])}"
            )
            out[c["id"]] = Result("met" if up != bool(check.get("blocked")) else "unmet", "", what)

    async def _tools_image(self) -> str:
        """The network tools' image, built first when missing or out of date (the
        first time on a host: about a minute)."""
        image = catalog.tool_image("driver")
        images = self.runner.images
        rows = await images.statuses([image])
        if rows[0]["kind"] != "build" or rows[0]["status"] == "ready":
            return image
        if rows[0]["status"] == "unavailable":
            raise RuntimeError(f"Can't build the network tools: {rows[0]['reason']}")
        with self.runner.session_factory() as db:
            builds = [j.id for j in images.start_builds(db, [image])]
        for job_id in builds:
            await self.runner.wait(job_id)
            with self.runner.session_factory() as db:
                job = db.get(Job, job_id)
                if job is None or job.status != "succeeded":
                    raise RuntimeError("Building the network tools failed")
        return image

    # ── a student's try ──
    def start(self, db: Session, topo: Topology, ex: Exercise) -> None:
        """Start (or start over), or, on a lab deployed since, set the lab up again.
        With a lab setup the clock starts once that is done. In a lab it did set up,
        only what it had running there and is not any more is started again: the
        rest would undo the student's work."""
        who = exercises.tryer(topo)
        key = (ex.id, who)
        if key in self._busy:
            return
        last = exercises.latest_try(db, ex, who)
        if last is not None and self.runner.submissions.saving(last.id):
            raise _still_copying()
        if domain.needs_lab(ex.goals or [], ex.setup):
            self.require_lab(db, topo)
        if not domain.has_setup(ex.setup):
            self._begin(db, ex, who, None)
            return
        up = jobs.last_deploy_finished(db, topo.id)
        again = (  # in progress, on a lab that is set up
            last is not None
            and last.submitted_at is None
            and last.setup_at is not None
            and (up is None or last.setup_at >= up)
        )
        if again and not self.ended(db, topo.id, ex):
            return
        if self.runner.submissions.copying(topo.id):  # for another exercise's try
            raise _still_copying()
        if topo.id in self._preparing:
            raise _preparing("prepared")
        if (self._tests.get(topo.id) or {}).get("running"):
            raise _preparing("tested")
        self._refuse_other_traffic(db, topo.id, ex.setup)
        self._busy[key] = {"what": "setup"}
        self._preparing.add(topo.id)
        self._problems.pop(key, None)
        self._spawn(self._start(topo.id, ex.id, key, again), f"exercise-setup:{ex.id}")

    def ended(self, db: Session, topology_id: str, ex: Exercise) -> bool:
        """Whether something this exercise's setup had running in the lab isn't any
        more: another exercise prepared the lab since, or its traffic run is over
        (stopped by hand, by its time limit, or with the server)."""
        if (ex.setup or {}).get("traffic"):
            run = jobs.active_for_subject(db, traffic.subject(topology_id))
            if run is None or run.id != self._traffic.get(topology_id):
                return True
        elif not domain.kept_steps(ex.setup):
            return False
        return self._prepared_for.get(topology_id, ex.id) != ex.id

    def _begin(
        self,
        db: Session,
        ex: Exercise,
        who: str,
        setup_at: datetime | None,
        values: dict[str, str] | None = None,
    ) -> None:
        exercises.begin(db, ex, who, setup_at=setup_at, values=values)
        self.runner.submissions.schedule_prune()  # a practice try it replaced

    async def _start(self, topology_id: str, exercise_id: str, key: Key, again: bool) -> None:
        problem: str | None = SETUP_FAILED
        try:
            with self.runner.session_factory() as db:
                ex = db.get(Exercise, exercise_id)
                if ex is None:
                    return
                last = exercises.latest_try(db, ex, key[1])
                mine = exercises.theirs(
                    ex, key[1], last, anew=last is None or bool(last.submitted_at)
                )
                setup, values = dict(mine.setup or {}), exercises.values_in(mine)
            if again:
                setup["steps"] = domain.kept_steps(setup)
            at = utcnow()
            failed = await self._set_up(topology_id, exercise_id, setup)
            if failed is not None:
                log.info("Exercise %s: setup failed on %s", exercise_id, topology_id)
                if failed.reason == "traffic":
                    problem = OTHER_TRAFFIC
                elif failed.status == "unmet":
                    problem = SETUP_COMMAND_FAILED
                return
            with self.runner.session_factory() as db:
                ex = db.get(Exercise, exercise_id)
                if ex is not None:
                    self._begin(db, ex, key[1], at, values)
            problem = None
        except Exception:
            log.exception("Exercise setup failed unexpectedly")
        finally:
            if problem:
                self._problems[key] = problem
            self._preparing.discard(topology_id)
            self._busy.pop(key, None)

    async def _set_up(self, topology_id: str, exercise_id: str, setup: Json) -> Result | None:
        """Run a lab setup; the first command that did not work, else None."""
        until = self.set_up_until.setdefault(topology_id, {})
        nodes = {s["node"] for s in setup.get("steps") or []}
        until.update(dict.fromkeys(nodes, math.inf))
        try:
            return await self._run_setup(topology_id, exercise_id, setup)
        finally:
            until.update(dict.fromkeys(nodes, time.time() + SETUP_GRACE_S))

    async def _run_setup(self, topology_id: str, exercise_id: str, setup: Json) -> Result | None:
        lab = await self._lab(topology_id)
        if lab is None:
            return Result("error", "changed", "The lab isn't up")
        self._prepared_for[topology_id] = exercise_id
        await self._stop_kept(lab)
        await self._stop_traffic(topology_id)
        limit = self.runner.settings.exercise_step_max_seconds
        kept: list[tuple[str, list[str]]] = []
        for step in setup.get("steps") or []:
            node, command = step["node"], step["command"]
            bad = self._unusable(lab, {"type": "command", "node": node})
            if bad is not None:
                return bad
            if step.get("keep"):
                value = f"ex-{exercise_id[:12]}"
                kept.append((node, marked.marked_argv(value, command, marker=MARKER)))
                continue
            res, _ = await self._run(lab, node, command, limit)
            if res.status != "met":
                res.detail = res.detail or f"Exit code {res.exit_code}"
                res.detail = f"{lab.name(node)}: {res.detail}"
                return res
        # Last, so that they meet a lab that is set up.
        if kept:
            errors = await self.runner.engine.exec_detached(lab.state, kept)
            if any(errors):
                return Result("error", "failed", next(e for e in errors if e))
        return self._start_traffic(topology_id, setup.get("traffic") or [])

    def _refuse_other_traffic(self, db: Session, topology_id: str, setup: Json | None) -> None:
        """A lab has one traffic run at a time. One that a setup started is replaced by
        the next setup; any other is someone's own, and theirs to stop."""
        if not (setup or {}).get("traffic"):
            return
        run = jobs.active_for_subject(db, traffic.subject(topology_id))
        if run is not None and run.id != self._traffic.get(topology_id):
            raise Conflict(OTHER_TRAFFIC, code="traffic_active", job_id=run.id)

    async def _stop_traffic(self, topology_id: str) -> None:
        """End the traffic the last setup started, this exercise's or another's."""
        if job_id := self._traffic.pop(topology_id, None):
            await activity.stop(
                self.runner, [job_id], "an exercise prepares the lab again", code="user"
            )

    def _start_traffic(self, topology_id: str, rows: list[Json]) -> Result | None:
        """Everyday traffic is an ordinary traffic run: seen in the Traffic panel,
        stopped there or with the lab. Not started when someone began a run of their
        own meanwhile, which the setup then failed for."""
        if not rows:
            return None
        with self.runner.session_factory() as db:
            topo = db.get(Topology, topology_id)
            req = {
                "label": TRAFFIC_LABEL,
                "duration_s": None,
                "everyday": [
                    {
                        "id": f"e{i}",
                        "senders": r["senders"],
                        "receivers": r["receivers"],
                        "service": r["service"],
                        "pace": r["pace"],
                        "seed": 1,  # every student's lab sees the same pattern
                    }
                    for i, r in enumerate(rows)
                ],
            }
            try:
                self._traffic[topology_id] = traffic.start_run(db, self.runner, topo, req).id
            except ApiError as exc:
                if exc.code != "traffic_active":
                    raise
                return Result("error", "traffic", OTHER_TRAFFIC)
        return None

    async def _stop_kept(self, lab: Lab) -> None:
        """End what a setup left running in this lab, this exercise's or another's."""
        nodes = [n for n in lab.state.nodes if n in lab.pids and n in self._kept_nodes(lab)]
        if nodes:
            await marked.kill_marked(self.runner.engine, lab.state, nodes, marker=MARKER)

    def _kept_nodes(self, lab: Lab) -> set[str]:
        with self.runner.session_factory() as db:
            topo = db.get(Topology, lab.topology_id)
            found = exercises.for_topology(db, topo) if topo else []
            return {s["node"] for e in found for s in domain.kept_steps(e.setup)}

    def hidden_commands(self, db: Session, topo: Topology) -> dict[str, frozenset[str]]:
        """What exercises run in this lab, node id -> command lines (``domain.traces``):
        left out of the live lab view, which would name the attacker a student is to
        find, or what a goal's check looks at."""
        out: defaultdict[str, set[str]] = defaultdict(set)
        for ex in exercises.for_topology(db, topo):
            for s in (ex.setup or {}).get("steps") or []:
                out[s["node"]] |= domain.traces(s["command"])
            for g in ex.goals or []:
                check = g.get("check") or {}
                if check.get("type") == "command":
                    out[check["node"]] |= domain.traces(check["command"])
        return {node: frozenset(found) for node, found in out.items()}

    def check(self, db: Session, topo: Topology, ex: Exercise) -> None:
        """Check every goal the server can check and that isn't met yet, and look again
        at the met ones that have to hold. While one runs, another click joins it."""
        who = exercises.tryer(topo)
        ex = exercises.theirs(ex, who)
        key = (ex.id, who)
        t = exercises.running_try(db, ex, who)
        if ex.results_at_submit:
            raise Conflict("This exercise is checked when you submit it", code="results_at_submit")
        if key in self._busy:
            return
        goals = [
            g
            for g in ex.goals or []
            if g["kind"] == "check"
            and (g.get("hold") or not domain.met(g, (t.progress or {}).get(g["id"])))
        ]
        if not goals:
            return
        self.require_lab(db, topo)
        self._busy[key] = {"what": "check"}
        self._spawn(self._check(topo.id, ex.id, t.id, key, goals), f"exercise-check:{ex.id}")

    async def _check(
        self, topology_id: str, exercise_id: str, try_id: str, key: Key, goals: list[Json]
    ) -> None:
        self._problems.pop(key, None)
        try:
            found = await self.evaluate(topology_id, goals)
            results = {gid: {"status": r.status, "reason": r.reason} for gid, r in found.items()}
            with self.runner.session_factory() as db:
                if db.get(ExerciseTry, try_id) is not None:
                    exercises.record_checks(db, try_id, goals, results)
        except Exception:
            log.exception("Exercise check failed unexpectedly")
            self._problems[key] = "The check stopped before it finished. Try again"
        finally:
            self._busy.pop(key, None)

    def submit(self, db: Session, topo: Topology, ex: Exercise, *, anyway: bool) -> None:
        """End the try, after one last look at the lab: goals that aren't met yet, and
        met ones that have to hold. If that leaves something to tell the student the
        try goes on, unless they said ``anyway``. The look is always taken, so no
        call gets around it; the clock stops at the press, not when it is over."""
        who = exercises.tryer(topo)
        ex = exercises.theirs(ex, who)
        key = (ex.id, who)
        t = exercises.latest_try(db, ex, who)
        if t is None:
            exercises.running_try(db, ex, who)  # raises not_started
        if key in self._busy:
            # Its results would be lost.
            raise Conflict(
                "Your work is still being checked; submit in a moment", code="exercise_busy"
            )
        if t.submitted_at is not None:
            return
        pressed = utcnow()
        progress = t.progress or {}
        hidden = bool(ex.results_at_submit)
        goals = domain.at_submit(ex.goals or [], progress, hidden=hidden)
        if topo.status != "deployed":
            # Nothing to look at: what isn't met stays so, what has to hold is unknown,
            # and so is everything nobody has looked at yet.
            if not hidden:
                goals = [g for g in goals if domain.met(g, progress.get(g["id"]))]
            unseen = {g["id"]: {"status": "error", "reason": "no_lab"} for g in goals}
            exercises.record_checks(db, t.id, goals, unseen, at=pressed, fresh=hidden)
            if anyway or not goals:
                self._end(db, topo.id, ex, t, pressed)
            return
        if not goals:
            self._end(db, topo.id, ex, t, pressed)
            return
        self.require_lab(db, topo)
        self._busy[key] = {"what": "submit"}
        self._spawn(
            self._submit(topo.id, ex.id, t.id, key, goals, pressed, anyway),
            f"exercise-submit:{ex.id}",
        )

    def _end(
        self, db: Session, topology_id: str, ex: Exercise, t: ExerciseTry, at: datetime
    ) -> None:
        """The try is over; its lab is kept for the instructor, which it doesn't wait for."""
        if exercises.submit(db, ex, t, at=at):
            self.runner.submissions.take(db, topology_id, t)

    async def _submit(
        self,
        topology_id: str,
        exercise_id: str,
        try_id: str,
        key: Key,
        goals: list[Json],
        pressed: datetime,
        anyway: bool,
    ) -> None:
        self._problems.pop(key, None)
        try:
            found = await self.evaluate(topology_id, goals)
            results = {gid: {"status": r.status, "reason": r.reason} for gid, r in found.items()}
            with self.runner.session_factory() as db:
                ex, t = db.get(Exercise, exercise_id), db.get(ExerciseTry, try_id)
                if ex is None or t is None:
                    return
                # The press that asks "submit anyway?" already counted as a try.
                hidden = bool(ex.results_at_submit)
                exercises.record_checks(
                    db, try_id, goals, results, at=pressed, count=not anyway, fresh=hidden
                )
                db.refresh(t)
                if anyway or all(
                    domain.settled(g, t.progress.get(g["id"]), hidden=hidden) for g in goals
                ):
                    self._end(db, topology_id, ex, t, pressed)
        except Exception:
            log.exception("Submitting an exercise failed unexpectedly")
            self._problems[key] = "It wasn't submitted: the check stopped. Try again"
        finally:
            self._busy.pop(key, None)

    # ── the instructor's ──
    async def try_goal(self, db: Session, topo: Topology, goal: Json, specs: list[Json]) -> Json:
        """One check now, with the author's own values, which are also those they have when
        they work on the exercise themselves."""
        self.require_lab(db, topo)
        mine = exercises.values_of(db, topo.id, specs, exercises.tryer(topo))
        goal = exercise_values.fill_goal(goal, mine)
        if isinstance(goal["check"].get("port"), str):
            raise Invalid(f"{goal['check']['port']} isn't one of the exercise's values")
        return (await self.evaluate(topo.id, [goal]))[goal["id"]].to_dict()

    def test(self, db: Session, topo: Topology, body: Json) -> Json:
        """Prove that every goal can be met, on the instructor's own running lab:
        set it up, look which goals are met already, then goal by goal run the
        solution and check it."""
        running = self._tests.get(topo.id)
        if running is not None and running["running"]:
            return running
        self.require_lab(db, topo)
        mine = exercises.values_of(
            db, topo.id, body.get("per_student") or [], exercises.tryer(topo)
        )
        body = {
            **body,
            "goals": [exercise_values.fill_goal(g, mine) for g in body["goals"]],
            "setup": exercise_values.fill(body.get("setup"), mine),
        }
        if topo.id in self._preparing:
            raise _preparing("prepared")
        self._refuse_other_traffic(db, topo.id, body.get("setup"))
        deployed_at = jobs.last_deploy_finished(db, topo.id)
        again = topo.id in self._tested and self._tested[topo.id] == deployed_at
        if any(g.get("solution") for g in body["goals"]):
            self._tested[topo.id] = deployed_at
        state: Json = {
            "running": True,
            "again": again,
            "started_at": utcnow(),
            "finished_at": None,
            "problem": None,
            "goals": [
                {"id": g["id"], "status": "waiting", "message": "", "output": ""}
                for g in body["goals"]
            ],
        }
        self._tests[topo.id] = state
        self._spawn(self._test(topo.id, body, state), f"exercise-test:{topo.id}")
        return state

    async def _test(self, topology_id: str, body: Json, state: Json) -> None:
        rows = {r["id"]: r for r in state["goals"]}
        setup = body.get("setup") or {}
        kept = domain.kept_steps(setup)
        try:
            if domain.has_setup(setup):
                failed = await self._set_up(topology_id, "test", setup)
                if failed is not None:
                    state["problem"] = f"The lab setup didn't work. {failed.detail}"
                    return
            checks = [g for g in body["goals"] if g["kind"] == "check"]
            before = await self.evaluate(topology_id, checks)
            for goal in body["goals"]:
                rows[goal["id"]]["status"] = "running"
                rows[goal["id"]].update(
                    await self._test_goal(
                        topology_id, goal, before.get(goal["id"]), again=state["again"]
                    )
                )
            await self._test_holds(topology_id, body["goals"], rows)
        except asyncio.CancelledError:
            state["problem"] = "The server stopped during the test"
            raise
        except Exception as exc:
            log.exception("Testing an exercise failed unexpectedly")
            state["problem"] = f"The test stopped: {exc}"
        finally:
            for r in rows.values():
                if r["status"] in ("waiting", "running"):
                    r["status"] = "skipped"
            state.update(running=False, finished_at=utcnow())
            if kept:
                with contextlib.suppress(Exception):
                    lab = await self._lab(topology_id)
                    nodes = [s["node"] for s in kept]
                    if lab is not None:
                        await marked.kill_marked(
                            self.runner.engine, lab.state, nodes, marker=MARKER
                        )

    async def _test_holds(self, topology_id: str, goals: list[Json], rows: dict[str, Json]) -> None:
        """What Submit will ask: with every solution in place, do the goals that have
        to hold still do?"""
        held = [g for g in goals if g.get("hold") and rows[g["id"]]["status"] == "ok"]
        if not held:
            return
        found = await self.evaluate(topology_id, held)
        for goal in held:
            res, row = found[goal["id"]], rows[goal["id"]]
            if res.status == "unmet":
                why = f": {res.detail}" if res.detail else ""
                row.update(
                    status="failed",
                    message="Met, but not any more once every solution ran. "
                    f"A student would lose it at Submit{why}",
                    output=res.output or row["output"],
                )
            elif res.status == "error":
                row.update(
                    status="error",
                    message=f"Met, but it couldn't be checked again at the end: {res.detail}",
                )

    async def _test_goal(
        self, topology_id: str, goal: Json, before: Result | None, *, again: bool
    ) -> Json:
        limit = self.runner.settings.exercise_step_max_seconds
        outputs: list[str] = []
        for step in goal.get("solution") or []:
            lab = await self._lab(topology_id)
            if lab is None:
                return {"status": "error", "message": "The lab went down"}
            res = self._unusable(lab, {"type": "command", "node": step["node"]})
            if res is None:
                res, _ = await self._run(lab, step["node"], step["command"], limit)
            outputs.append(f"{lab.name(step['node'])}$ {step['command']}\n{res.output}".rstrip())
            if res.status != "met":
                why = res.detail or f"it ended with exit code {res.exit_code}"
                return {
                    "status": "failed",
                    "message": f"The solution didn't work: {why}",
                    "output": "\n\n".join(outputs)[-SHOW_CAP:],
                }
        output = "\n\n".join(outputs)[-SHOW_CAP:]
        if goal["kind"] == "written":
            return {"status": "ok", "message": "You read this one", "output": output}
        if goal["kind"] in domain.COMPARED:
            return {"status": "ok", "message": "Compared with your answers", "output": output}
        after = (await self.evaluate(topology_id, [goal]))[goal["id"]]
        output = "\n\n".join(x for x in (output, after.output) if x)[-SHOW_CAP:]
        if after.status == "error":
            return {
                "status": "error",
                "message": f"The check couldn't run: {after.detail}",
                "output": output,
            }
        if after.status == "unmet":
            why = "after the solution" if goal.get("solution") else "and it has no solution to run"
            return {
                "status": "failed",
                "message": f"Not met {why}" + (f": {after.detail}" if after.detail else ""),
                "output": output,
            }
        already = before is not None and before.status == "met"
        if already and again and goal.get("solution"):
            return {
                "status": "already",
                "message": "Met before the solution ran, maybe by your last test. "
                "Destroy and deploy the lab, then test again to see if the solution works",
                "output": output,
            }
        if already and not goal.get("hold"):
            return {
                "status": "already",
                "message": "Met before the solution ran: students get it without doing anything. "
                "If it's something they mustn't break, turn on “Check again at Submit”",
                "output": output,
            }
        said = "Met from the start, and has to stay so" if already else "Met by the solution"
        return {"status": "ok", "message": said, "output": output}
