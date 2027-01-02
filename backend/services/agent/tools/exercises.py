"""Exercises for the agent of whoever writes them: read one whole (with what an AI
student said about it), draft one into the form in their browser, and prove on their
running lab that its goals can be met. Staff only (tier ``full``): they hold the answers.

A draft is never saved here. Students of a published lesson see an exercise the moment
it is, so that step stays with the person who read it."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from pydantic import Field
from sqlalchemy import select

from api.errors import Conflict, Invalid, NotFound
from api.schemas import ExerciseIn
from db.models import Exercise, Topology
from domain import exercises as domain
from domain.agent_views import clip, node_names
from services import exercises
from services.agent.tools.base import ToolContext, ToolResult, tool
from services.agent.tools.common import TopologyArg, own_topology, ui_runtime_changed

Json = dict[str, Any]

# Of what a command printed, per goal.
OUTPUT_CHARS = 800


def _written_in(db, ctx: ToolContext, exercise_id: str) -> tuple[Exercise, Topology]:
    """An exercise the caller wrote (or an admin may)."""
    ex = db.get(Exercise, exercise_id)
    if ex is None:
        raise NotFound("Exercise")
    topo = own_topology(db, ctx, ex.topology_id)
    return ex, exercises.check_authored(db, topo)


def _devices_of(body: Json) -> set[str]:
    used: set[str] = set()
    for g in body["goals"]:
        if g.get("check"):
            used.update(domain.nodes_of(g["check"]))
        used.update(s["node"] for s in g.get("solution") or [])
    setup = body.get("setup") or {}
    used.update(s["node"] for s in setup.get("steps") or [])
    for row in setup.get("traffic") or []:
        used.update([*row["senders"], *row["receivers"]])
    return used


def _check_devices(body: Json, data: Json) -> None:
    names = node_names(data)
    if unknown := sorted(_devices_of(body) - names.keys()):
        raise Invalid(
            f"No device has the id {', '.join(unknown)}. Use the ids: "
            + ", ".join(f"{name} [{i}]" for i, name in names.items()),
            code="unknown_node",
        )


def _report(said: Json) -> str:
    """What the last AI student said, for whoever rewrites the exercise."""
    lines = [
        f"The last AI student ({said['ended']}) met {said['met']} of {said['total']} goals, on "
        f"version {said['exercise_version']} of the exercise. {said['problem'] or said['overall']}"
    ]
    for g in said["goals"]:
        facts = ["met" if g["met"] else "not met", g["verdict"] or "no remark"]
        if g["hint"]:
            facts.append("opened the hint")
        lines.append(f"- {g['title']} ({', '.join(facts)}) {g['note']}".rstrip())
    return "\n".join(lines)


class ReadIn(TopologyArg):
    exercise_id: str = Field(description="From get_exercises.")


@tool(
    "read_exercise",
    "An exercise as its author has it: instructions, goals with their checks, accepted answers, "
    "hints, explanations and solutions, the lab setup, and what the last AI student that tried "
    "it found unclear. Only for whoever writes exercises: never repeat it to a student.",
    ReadIn,
)
async def read_exercise(ctx: ToolContext, args: ReadIn) -> ToolResult:
    with ctx.db() as db:
        ex, _ = _written_in(db, ctx, args.exercise_id)
        body = {k: v for k, v in exercises.author_view(ex).items() if k in exercises.FIELDS}
        text = f"Exercise [{ex.id}], version {ex.version}:\n" + json.dumps(
            body, ensure_ascii=False, indent=1
        )
        if ex.ai_try:
            text += "\n\n" + _report(ex.ai_try)
    return ToolResult(text)


def _check_new(db, topo: Topology, title: str) -> None:
    """A draft of what is there already helps nobody."""
    there = list(db.scalars(select(Exercise).where(Exercise.topology_id == topo.id)))
    same = next((ex for ex in there if ex.title.strip().lower() == title.strip().lower()), None)
    if same is not None:
        raise Invalid(
            f"This topology already has the exercise “{same.title}” [{same.id}]. Draft another "
            "one, on something its exercises don't cover yet ("
            + "; ".join(f"“{ex.title}”" for ex in there)
            + "), or change that one by giving its exercise_id.",
            code="exercise_exists",
        )


class DraftIn(TopologyArg):
    exercise: ExerciseIn = Field(
        description="The whole exercise. Devices by id. Give each goal a short id of its own "
        "(g1, g2…); keep the ids of goals you keep when you change one."
    )
    exercise_id: str = Field(
        default="", description="Change this exercise (its id); leave out to write a new one."
    )


@tool(
    "draft_exercise",
    "Write an exercise, or a new version of one, into the form in the user's Exercises panel, "
    "where they read it, change it and save it themselves: it is not saved, and no student sees "
    "it, until they do. Read the 'exercises' doc first, and prove the draft with test_exercise "
    "when the lab is deployed.",
    DraftIn,
    surface="app",
)
async def draft_exercise(ctx: ToolContext, args: DraftIn) -> ToolResult:
    body = args.exercise.model_dump()
    with ctx.db() as db:
        if args.exercise_id:
            ex, topo = _written_in(db, ctx, args.exercise_id)
            version = ex.version
        else:
            topo = exercises.check_authored(db, own_topology(db, ctx, args.topology_id))
            version = 0
            _check_new(db, topo, body["title"])
        _check_devices(body, topo.data or {})
        tid, deployed = topo.id, topo.status == "deployed"
        published = topo.published
    unproven = [g["title"] for g in body["goals"] if g["kind"] == "check" and not g["solution"]]
    notes = ["The draft is in the user's form. It is not saved: they read it and press Save."]
    notes.append(
        "The topology is published: students see the exercise as soon as it is saved."
        if published
        else "Saving doesn't publish it: students see it once the user publishes the topology, "
        "with the switch in the library."
    )
    if unproven:
        notes.append("Without a solution, so nothing proves it: " + "; ".join(unproven))
    if not deployed:
        notes.append("The lab isn't deployed, so test_exercise can't prove it yet.")
    return ToolResult(
        "\n".join(notes),
        data={"topology_id": tid},
        ui=[
            {
                "type": "draft_exercise",
                "topology_id": tid,
                "exercise_id": args.exercise_id or None,
                "version": version,
                "exercise": body,
            }
        ],
    )


class TestIn(TopologyArg):
    exercise: ExerciseIn = Field(description="The whole exercise, as in draft_exercise.")


@tool(
    "test_exercise",
    "Prove an exercise on the user's own deployed lab, saved or not: run its lab setup, then "
    "goal by goal the solution and the check. Says which goals hold, which were met before "
    "anything was done, and what each command printed. It changes the lab as the solutions do: "
    "a goal already met from an earlier test needs a fresh deploy to mean anything.",
    TestIn,
    risk="write",
)
async def test_exercise(ctx: ToolContext, args: TestIn) -> ToolResult:
    body = args.exercise.model_dump()
    runs = ctx.runner.exercises
    with ctx.db() as db:
        topo = exercises.check_authored(db, own_topology(db, ctx, args.topology_id))
        _check_devices(body, topo.data or {})
        tid = topo.id
        if (runs.test_state(tid) or {}).get("running"):
            raise Conflict("A test is running in this lab already; try again in a moment")
        state = runs.test(db, topo, body)
    outcome, _ = await ctx.until(_over(state), ctx.settings.agent_max_run_seconds)
    if outcome != "done":
        return ToolResult("The test is still running.", is_error=True)
    titles = {g["id"]: g["title"] for g in body["goals"]}
    lines = [state["problem"]] if state["problem"] else []
    if state["again"]:
        lines.append(
            "This lab still has what an earlier test did in it: deploy it afresh to be sure."
        )
    for g in state["goals"]:
        lines.append(f"- {titles[g['id']]}: {g['status']}. {g['message']}".rstrip())
        if g["status"] != "ok" and g["output"]:
            lines.append(clip(g["output"], OUTPUT_CHARS))
    good = not state["problem"] and all(g["status"] == "ok" for g in state["goals"])
    return ToolResult(
        "\n".join(lines),
        data={"ok": good},
        ui=[ui_runtime_changed(tid)],
        is_error=bool(state["problem"]),
    )


async def _over(state: Json) -> None:
    while state["running"]:
        await asyncio.sleep(0.2)
