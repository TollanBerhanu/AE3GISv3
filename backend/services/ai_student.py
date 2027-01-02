"""An AI student tries an exercise, so its author learns before the class does whether
it can be done with what students are given, and which words leave them guessing.

It works in a **scratch lab**: a copy of the topology with a copy of the exercise,
deployed for this and gone afterwards. The copy is retired from the start
(``Topology.retired_at``), so nobody sees it in a list, and whatever happens to this
process, ``services.lessons`` destroys and deletes it, at the next start if need be.

It has **a student's view and a student's hands**: the exercise through
``exercises.student_view``, commands in the devices, answers, hints, "Check my work".
Its tools are its own short list, not the agent's registry, and none of them can say
how a goal is checked or what is accepted.

None of it is a job: the log would hold what a goal is about. While it runs its state is
here, in memory, polled by the author; the last report stays with the exercise
(``Exercise.ai_try``).
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from api.errors import ApiError, Conflict, Invalid
from db.models import Exercise, Job, Topology, utcnow
from domain.agent_views import _dicts, clip, node_names, topology_outline, tutorial_text
from services import deployment, exercises, lessons, topologies
from services.accounts import Identity
from services.agent.llm import Message, ProviderError, ToolCall, ToolSpec, make_provider
from services.agent.prompts import STUDENT
from services.agent.tools.base import Tool, ToolContext, ToolResult, run_tool
from services.agent.tools.teaching import choice_lines
from services.jobs import JobRunner

log = logging.getLogger(__name__)

Json = dict[str, Any]

# At work at once on the host: each has a lab up.
PARALLEL = 2
COMMAND_S = 60
POLL_S = 0.2
# For the report, once the time or the steps are used up.
REPORT_S = 120
# Of each step's output, what its author gets to read.
SHOWN_CHARS = 1500

GO_ON = (
    "Nothing happens unless you use a tool. If you are done, or can get no further, call "
    "finish with your report."
)
FAILED = "It failed unexpectedly (see the server log)"
TIME_UP = "Time is up: no more work in the lab. Call finish now, with your report so far."


class _Problem(Exception):
    """It could not go on, in words for the author."""


class CommandIn(BaseModel):
    device: str = Field(description="The device's name, or its [id].")
    command: str = Field(min_length=1, max_length=4000)
    keep_running: bool = Field(
        default=False,
        description="For what doesn't end by itself, like a server: start it and go on. You "
        "don't see what it prints.",
    )


class GoalIn(BaseModel):
    goal: int = Field(ge=1, description="The goal's number.")


class AnswerIn(GoalIn):
    answer: str = Field(max_length=8000, description="Choices: one per line, as they are written.")


class TutorialIn(BaseModel):
    number: int = Field(default=1, ge=1)


class NoInput(BaseModel):
    pass


class Remark(GoalIn):
    verdict: Literal["clear", "unclear", "stuck"] = Field(
        description="clear: no trouble. unclear: you had to guess what was meant, or what was "
        "missing. stuck: you couldn't meet it."
    )
    note: str = Field(
        default="",
        max_length=800,
        description="What was unclear or missing, quoting the words, and what would have helped. "
        "Empty for a clear goal.",
    )


class FinishIn(BaseModel):
    overall: str = Field(
        max_length=1500,
        description="Two or three sentences for the instructor: could it be done, and the one "
        "thing to change first.",
    )
    goals: list[Remark]


def _goal_lines(g: Json) -> list[str]:
    """What there is about a goal besides its title (``exercises.agent_view``)."""
    lines = choice_lines(g)
    if g["answer"]:
        lines.append("your answer: " + clip(" ".join(g["answer"].split()), 1500))
    if g["lost"]:
        lines.append("it was met, and isn't any more")
    if g["problem"]:
        lines.append("could not be checked: " + g["problem"])
    if g["hint"]:
        lines.append("hint: " + clip(g["hint"], 1000))
    elif not g["met"]:
        lines.append("has a hint (open_hint)" if g["unopened_hint"] else "has no hint")
    return lines


class _Attempt:
    """One go at one exercise, from the scratch lab's deploy to the report."""

    def __init__(
        self, runner: JobRunner, identity: Identity, ex: Exercise, scratch: Topology, copied: str
    ) -> None:
        self.runner = runner
        self.exercise_id, self.topology_id, self.copied = ex.id, scratch.id, copied
        self.who = exercises.tryer(scratch)
        self.stop = asyncio.Event()
        self.begun = False
        self.ctx = ToolContext(
            identity=identity,
            runner=runner,
            engine=runner.engine,
            settings=runner.settings,
            session_factory=runner.session_factory,
            stop=self.stop,
        )
        self.report: FinishIn | None = None
        self.state: Json = {
            "running": True,
            "stage": "deploy",
            "started_at": utcnow().isoformat(),
            "finished_at": None,
            "exercise_version": ex.version,
            "model": "",
            "ended": None,
            "problem": None,
            "overall": "",
            "met": 0,
            "total": len(ex.goals or []),
            "time_s": None,
            "goals": [],
            "steps": [],
            "usage": {},
        }

    def step(self, kind: str, text: str, *, where: str = "", output: str = "", ok: Any = None):
        self.state["steps"].append(
            {
                "at": utcnow().isoformat(),
                "kind": kind,
                "text": text,
                "where": where,
                "output": clip(output, SHOWN_CHARS),
                "ok": ok,
            }
        )

    # ── the lab ──
    async def deploy(self) -> None:
        with self.ctx.db() as db:
            try:
                job = deployment.start_deploy(db, self.runner, db.get(Topology, self.topology_id))
            except ApiError as exc:
                raise _Problem(f"The lab couldn't be deployed: {exc.detail}") from exc
            job_id = job.id
        outcome, _ = await self.ctx.until(self.runner.wait(job_id), 3600)
        if outcome == "stopped":
            return
        with self.ctx.db() as db:
            topo = db.get(Topology, self.topology_id)
            if topo is None or topo.status != "deployed":
                job = db.get(Job, job_id)
                why = (job.error if job is not None else None) or "the deploy failed"
                raise _Problem(f"The lab couldn't be deployed: {why}")

    async def begin(self) -> None:
        self.state["stage"] = "setup"
        with self.ctx.db() as db:
            self.runner.exercises.start(db, *self._rows(db))
        await self._settled()
        if why := self.runner.exercises.problem(self.copied, self.who):
            raise _Problem(why)
        self.begun = True

    async def hand_in(self) -> None:
        """Submit, unless it was cut short, and read the result like anybody's."""
        await self._settled()  # a check it was in the middle of
        if self.state["ended"] not in ("stopped", "problem"):
            self.state["stage"] = "submit"
            with self.ctx.db() as db:
                self.runner.exercises.submit(db, *self._rows(db), anyway=True)
            await self._settled()
        with self.ctx.db() as db:
            _, ex = self._rows(db)
            t = exercises.latest_try(db, ex, self.who)
            seen = exercises.try_out(ex, t) if t is not None else None
        if seen is None:
            return
        said = {r.goal: r for r in self.report.goals} if self.report else {}
        self.state.update(
            overall=self.report.overall if self.report else "",
            met=seen["met"],
            time_s=seen["time_s"],
            goals=[
                {
                    **{k: g[k] for k in ("id", "title", "kind", "met", "tries", "answer")},
                    "hint": g["hint_at"] is not None,
                    "verdict": said[n].verdict if n in said else None,
                    "note": said[n].note if n in said else "",
                }
                for n, g in enumerate(seen["goals"], 1)
            ],
        )

    def _rows(self, db: Session) -> tuple[Topology, Exercise]:
        """Its lab, and the exercise as it is for this student."""
        topo = db.get(Topology, self.topology_id)
        return topo, exercises.get_for(db, topo, self.copied)

    async def _settled(self) -> None:
        """Until what was started (a setup, a check) is done."""
        while self.runner.exercises.busy(self.copied, self.who):
            await asyncio.sleep(POLL_S)

    # ── what it sees ──
    def exercise_text(self) -> str:
        with self.ctx.db() as db:
            topo, _ = self._rows(db)
            (v,) = exercises.agent_view(exercises.student_views(db, self.runner, topo))
        lines = [f"# {v['title']} ({v['state']})", v["instructions"], "", "Goals:"]
        for n, g in enumerate(v["goals"], 1):
            met = {True: " [met]", False: " [not met]", None: ""}[g["met"]]
            if g["kind"] == "written":
                met = " [answered]" if g["answer"] else " [your instructor reads your answer]"
            lines.append(f"{n}. {g['title']} ({g['kind']}){met}")
            lines += [f"   {line}" for line in _goal_lines(g)]
        if any(g["met"] is None for g in v["goals"]):
            lines.append("Which goals are met shows once it is handed in, not before.")
        return "\n".join(lines)

    def brief(self) -> str:
        with self.ctx.db() as db:
            data = self._rows(db)[0].data or {}
        tutorials = [str(t.get("title")) for t in _dicts(data.get("tutorials"))]
        also = (
            "\n\nTutorials of the lesson (read_tutorial): "
            + "; ".join(f"{n}. {title}" for n, title in enumerate(tutorials, 1))
            if tutorials
            else ""
        )
        return f"{self.exercise_text()}\n\nYour lab, deployed:\n{topology_outline(data)}{also}"

    # ── what it can do ──
    def tools(self) -> list[Tool]:
        return [
            Tool(
                "run_command",
                "Run a shell command in one of your devices, as typed into its terminal.",
                CommandIn,
                self._command,
            ),
            Tool("read_tutorial", "Read one of the lesson's tutorials.", TutorialIn, self._read),
            Tool(
                "check_my_work",
                "See which goals are met. Press it as a student would: when you think "
                "something is done.",
                NoInput,
                self._check,
            ),
            Tool("answer", "Answer a question among the goals.", AnswerIn, self._answer),
            Tool(
                "open_hint",
                "Open a goal's hint. Only when you tried that goal and are stuck at it: your "
                "instructor counts the hints to see where the words alone weren't enough.",
                GoalIn,
                self._hint,
            ),
            Tool(
                "finish",
                "Hand in the exercise with your report for the instructor. This ends it.",
                FinishIn,
                self._finish,
            ),
        ]

    def _device(self, db: Session, wanted: str) -> tuple[str, str]:
        names = node_names(self._rows(db)[0].data or {})
        key = wanted.strip().strip("[]")
        if key in names:
            return key, names[key]
        same = [i for i, n in names.items() if n.lower() == key.lower()]
        if len(same) != 1:
            raise Invalid(
                f"{'No' if not same else 'More than one'} device '{wanted}': "
                + ", ".join(f"{n} [{i}]" for i, n in names.items()),
                code="unknown_node",
            )
        return same[0], names[same[0]]

    async def _command(self, _: ToolContext, args: CommandIn) -> ToolResult:
        with self.ctx.db() as db:
            node, name = self._device(db, args.device)
        if args.keep_running:
            why = await self.runner.exercises.start_in(self.topology_id, node, args.command)
            self.step("command", args.command, where=name, output=why or "", ok=why is None)
            return ToolResult(why or "Started.", is_error=why is not None)
        res = await self.runner.exercises.run_in(self.topology_id, node, args.command, COMMAND_S)
        said = res.output or res.detail
        self.step("command", args.command, where=name, output=said, ok=res.exit_code == 0)
        head = res.detail or f"exit code {res.exit_code}"
        return ToolResult(f"{head}\n{res.output}".rstrip())

    async def _read(self, _: ToolContext, args: TutorialIn) -> ToolResult:
        with self.ctx.db() as db:
            data = self._rows(db)[0].data or {}
        found = _dicts(data.get("tutorials"))
        if args.number > len(found):
            raise Invalid("There is no such tutorial", code="not_found")
        tutorial = found[args.number - 1]
        self.step("read", str(tutorial.get("title") or "A tutorial"))
        return ToolResult(tutorial_text(tutorial, node_names(data)))

    async def _check(self, _: ToolContext, args: NoInput) -> ToolResult:
        with self.ctx.db() as db:
            self.runner.exercises.check(db, *self._rows(db))
        await self._settled()
        text = self.exercise_text()
        with self.ctx.db() as db:
            (v,) = exercises.student_views(db, self.runner, self._rows(db)[0])
        met = [g["met"] for g in v["goals"]]
        self.step("check", f"{sum(met)} of {len(met)} goals met", ok=all(met))
        return ToolResult(text)

    def _goal(self, ex: Exercise, number: int) -> Json:
        if number > len(ex.goals or []):
            raise Invalid("There is no goal with that number", code="not_found")
        return ex.goals[number - 1]

    async def _answer(self, _: ToolContext, args: AnswerIn) -> ToolResult:
        with self.ctx.db() as db:
            topo, ex = self._rows(db)
            goal = self._goal(ex, args.goal)
            if goal["kind"] == "check":
                raise Invalid("This goal is met in the lab, not by an answer", code="no_question")
            t = exercises.running_try(db, ex, self.who)
            exercises.answer(db, ex, t, goal["id"], args.answer)
            (v,) = exercises.student_views(db, self.runner, topo)
        g = v["goals"][args.goal - 1]
        sealed = bool(v["results_at_submit"]) or goal["kind"] == "written"
        says = "Saved." if sealed else "Right." if g["met"] else "Not quite."
        self.step("answer", args.answer, where=goal["title"], ok=None if sealed else g["met"])
        return ToolResult(says)

    async def _hint(self, _: ToolContext, args: GoalIn) -> ToolResult:
        with self.ctx.db() as db:
            topo, ex = self._rows(db)
            goal = self._goal(ex, args.goal)
            if not (goal.get("hint") or "").strip():
                return ToolResult("This goal has no hint.")
            t = exercises.running_try(db, ex, self.who)
            tried = (t.progress or {}).get(goal["id"], {}).get("tries")
            if goal["kind"] == "check" and not tried and not ex.results_at_submit:
                raise Invalid(
                    "Not yet: work on this goal and check it first. A hint is for when you are "
                    "stuck",
                    code="not_tried",
                )
            exercises.open_hint(db, ex, t, goal["id"])
            (v,) = exercises.student_views(db, self.runner, topo)
        self.step("hint", goal["title"])
        return ToolResult(v["goals"][args.goal - 1]["hint"] or "")

    async def _finish(self, _: ToolContext, args: FinishIn) -> ToolResult:
        self.report = args
        return ToolResult("Handed in.")

    # ── the work ──
    async def work(self) -> str:
        """Model and tools in turns, until it hands in or something ends it. Out of
        time or steps, it gets one more turn to write its report."""
        settings = self.runner.settings
        self.state["stage"] = "work"
        provider = make_provider(settings, tutor=True)
        self.state["model"] = provider.model
        tools = {t.name: t for t in self.tools()}
        specs = [ToolSpec(t.name, t.description, t.input_schema()) for t in tools.values()]
        history = [Message("user", {"text": self.brief()})]
        ends = time.monotonic() + settings.agent_max_run_seconds
        calls, told, closing = 0, False, False
        while self.report is None:
            if not closing and (calls >= settings.agent_max_steps or time.monotonic() >= ends):
                closing = True
                ends = time.monotonic() + REPORT_S
                history.append(Message("user", {"text": TIME_UP}))
            outcome, turn = await self.ctx.until(
                provider.complete(
                    system=STUDENT, history=history, tools=specs, on_event=lambda *_: None
                ),
                max(0.0, ends - time.monotonic()),
            )
            if outcome == "stopped":
                return "stopped"
            if outcome == "timeout":
                if closing:
                    return "limit"
                continue
            for k, v in turn.usage.items():
                self.state["usage"][k] = self.state["usage"].get(k, 0) + int(v or 0)
            history.append(Message("assistant", turn.content(), raw=turn.raw))
            if turn.stop_reason == "refusal":
                why = turn.refusal or "it gave no reason"
                raise _Problem(f"The model declined to work on this exercise: {why}")
            if turn.text.strip():
                self.step("say", turn.text.strip())
            if not turn.tool_calls:
                if closing:
                    return "limit"
                if told:
                    return "silent"
                told = True
                history.append(Message("user", {"text": GO_ON}))
                continue
            results = []
            for call in turn.tool_calls:
                calls += 1
                res = await self._call(tools, call, turn.stop_reason == "max_tokens", closing, ends)
                results.append(
                    {
                        "tool_call_id": call.id,
                        "name": call.name,
                        "text": res.text,
                        "is_error": res.is_error,
                    }
                )
            history.append(Message("tool", {"results": results}))
            if self.stop.is_set():
                return "stopped"
            if closing and self.report is None:
                return "limit"
        return "limit" if closing else "finished"

    async def _call(
        self, tools: dict[str, Tool], call: ToolCall, cut: bool, closing: bool, ends: float
    ) -> ToolResult:
        if cut:
            return ToolResult("Your reply was cut off; send this again, shorter.", is_error=True)
        if call.name not in tools:
            return ToolResult(f"There is no tool named {call.name}.", is_error=True)
        if closing and call.name != "finish":
            return ToolResult(TIME_UP, is_error=True)
        outcome, res = await self.ctx.until(
            run_tool(tools[call.name], self.ctx, call.input), max(1.0, ends - time.monotonic())
        )
        if outcome != "done":
            why = "the instructor stopped this" if outcome == "stopped" else "time is up"
            return ToolResult(f"Not finished: {why}.", is_error=True)
        return res


class AiStudent:
    def __init__(self, runner: JobRunner) -> None:
        self.runner = runner
        self._live: dict[str, _Attempt] = {}
        self._tasks: set[asyncio.Task] = set()

    def state(self, ex: Exercise) -> Json | None:
        """The one at work, else the last one's report (None: there was none)."""
        live = self._live.get(ex.id)
        state = live.state if live is not None else ex.ai_try
        return state and {**state, "outdated": state["exercise_version"] != ex.version}

    def start(self, db: Session, identity: Identity, topo: Topology, ex: Exercise) -> Json:
        """Deploy a scratch lab and let it work (call on the app loop)."""
        if not self.runner.settings.agent_enabled:
            raise Conflict("The AI agent is off on this server", code="agent_off")
        if ex.id in self._live:
            return self.state(ex)
        if len(self._live) >= PARALLEL:
            raise Conflict(
                f"{PARALLEL} AI students are at work already; try again when one is done",
                code="ai_student_busy",
            )
        scratch, _ = topologies.create(
            db,
            name=f"AI student: {ex.title}",
            data=copy.deepcopy(topo.data or {}),
            owner_id=identity.owner_id,
        )
        scratch.retired_at = utcnow()
        copied = exercises.copy_one(ex, scratch.id)
        db.add(copied)
        db.commit()
        attempt = self._live[ex.id] = _Attempt(self.runner, identity, ex, scratch, copied.id)
        task = self.runner.spawn(self._run(attempt), name=f"ai-student:{ex.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return self.state(ex)

    def stop(self, ex: Exercise) -> Json | None:
        if (live := self._live.get(ex.id)) is not None:
            live.stop.set()
        return self.state(ex)

    def cancel_all(self) -> None:
        """At shutdown: the scratch labs go at the next start."""
        for task in list(self._tasks):
            task.cancel()

    async def _run(self, a: _Attempt) -> None:
        state = a.state
        try:
            await a.deploy()
            if not a.stop.is_set():
                await a.begin()
            state["ended"] = "stopped" if a.stop.is_set() else await a.work()
        except (_Problem, ProviderError, ApiError) as exc:
            state.update(ended="problem", problem=str(getattr(exc, "detail", "") or exc))
        except Exception:
            log.exception("The AI student failed unexpectedly")
            state.update(ended="problem", problem=FAILED)
        try:
            if a.begun:
                await a.hand_in()
        except Exception:
            log.exception("The AI student's work could not be handed in")
            state.update(ended="problem", problem=FAILED)
        state.update(running=False, stage="done", finished_at=utcnow().isoformat())
        try:
            with self.runner.session_factory() as db:
                db.execute(
                    sql_update(Exercise)
                    .where(Exercise.id == a.exercise_id)
                    .values(ai_try=state, updated_at=Exercise.updated_at)
                )
                db.commit()
        finally:
            self._live.pop(a.exercise_id, None)
            lessons.schedule(self.runner, self.runner.engine, [a.topology_id])
