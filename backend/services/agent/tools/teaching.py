"""Teaching tools: tutorials, reference docs, publishing a lesson."""

from __future__ import annotations

from pydantic import BaseModel, Field

from api.errors import Forbidden, NotFound
from config import BASE_DIR
from domain.agent_views import _dicts, clip, node_names, tutorial_text
from services import exercises, lessons, presets, topologies
from services.agent.tools.base import ToolContext, ToolResult, tool
from services.agent.tools.common import TopologyArg, own_topology, view_topology

DOCS_DIR = BASE_DIR / "agent_docs"


class TutorialIn(TopologyArg):
    tutorial_id: str = Field(default="", description="Omit for every tutorial of the topology.")


@tool(
    "get_tutorial",
    "A topology's tutorials: each note and command cell in order (with ids), and what "
    "'Configure lab' runs first.",
    TutorialIn,
    tier="tutor",
)
async def get_tutorial(ctx: ToolContext, args: TutorialIn) -> ToolResult:
    with ctx.db() as db:
        topo = view_topology(db, ctx, args.topology_id)
        data = topo.data or {}
    tutorials = _dicts(data.get("tutorials"))
    if args.tutorial_id:
        tutorials = [t for t in tutorials if t.get("id") == args.tutorial_id]
        if not tutorials:
            raise NotFound("Tutorial")
    if not tutorials:
        return ToolResult("This topology has no tutorials.")
    names = node_names(data)
    return ToolResult("\n\n".join(tutorial_text(t, names) for t in tutorials))


@tool(
    "get_exercises",
    "A topology's exercises as its student sees them right now: the instructions, the clock, the "
    "goals and which are met, what they answered, the hints they opened. How goals are checked, "
    "the right answers and unopened hints are not available.",
    TopologyArg,
    tier="tutor",
)
async def get_exercises(ctx: ToolContext, args: TopologyArg) -> ToolResult:
    with ctx.db() as db:
        topo = own_topology(db, ctx, args.topology_id)
        found = exercises.agent_view(exercises.student_views(db, ctx.runner, topo))
    if not found:
        return ToolResult("This topology has no exercises.")
    parts = []
    for ex in found:
        lines = [f"# {ex['title']} [{ex['id']}] ({ex['state']})", clip(ex["instructions"], 2000)]
        if any(g["met"] is None for g in ex["goals"]):
            lines.append("Which goals are met shows once it is submitted, not before.")
        if ex["state"] != "submitted" and any(
            g["met"] and g["kind"] == "check" for g in ex["goals"]
        ):
            lines.append(
                "A ticked goal in the lab was true when it was checked; whether it still is, "
                "nothing here tells."
            )
        box = {True: "[x] ", False: "[ ] ", None: ""}
        for g in ex["goals"]:
            lines.append(f"- {box[g['met']]}{g['title']} ({g['kind']})")
            lines += [f"  {line}" for line in goal_lines(g)]
        parts.append("\n".join(line for line in lines if line))
    return ToolResult("\n\n".join(parts))


def choice_lines(g: dict) -> list[str]:
    if not g["choices"]:
        return []
    return [
        ("pick all that apply: " if g["pick_many"] else "pick one: ") + " | ".join(g["choices"])
    ]


def goal_lines(g: dict) -> list[str]:
    """What the student has in front of them for one goal."""
    lines = choice_lines(g)
    if g["answer"]:
        lines.append("they answered: " + clip(" ".join(g["answer"].split()), 1500))
    if g["waits"]:
        lines.append("saved; their instructor reads it, and nothing else decides it")
    if g["comment"]:
        lines.append("their instructor wrote: " + clip(g["comment"], 1000))
    if g["lost"]:
        lines.append("it was met, and isn't any more")
    if g["problem"]:
        lines.append("could not be checked: " + g["problem"])
    if g["unopened_hint"]:
        lines.append("has a hint they haven't opened (the light bulb beside it)")
    elif not g["hint"] and not g["met"]:
        lines.append("has no hint")  # unsaid, it sent them looking for one
    if g["hint"]:
        lines.append("hint they opened: " + clip(g["hint"], 1000))
    if g["explanation"]:
        lines.append("explanation they see now: " + clip(g["explanation"], 1000))
    return lines


def doc_topics() -> list[str]:
    topics = sorted(p.stem for p in DOCS_DIR.glob("*.md")) if DOCS_DIR.exists() else []
    return [*topics, "presets"]


class DocsIn(BaseModel):
    topic: str = Field(
        default="",
        description="A topic name; omit to list them. 'presets' lists the preset topologies.",
    )


@tool(
    "read_docs",
    "AE3GIS reference for the agent: how topologies, routing, images, tutorials and scenarios "
    "work, and the ICS scenario guide. Call with no topic to list the topics.",
    DocsIn,
    tier="tutor",
)
async def read_docs(ctx: ToolContext, args: DocsIn) -> ToolResult:
    topic = args.topic.strip().lower().removesuffix(".md")
    if not topic:
        return ToolResult("Topics: " + ", ".join(doc_topics()))
    if topic == "presets":
        rows = [
            f"- {p['id']}: {p['name']} — {clip(p['description'], 300)}"
            for p in presets.summaries(ctx.identity)
        ]
        return ToolResult("Presets (create_topology preset=<id>):\n" + "\n".join(rows))
    path = (DOCS_DIR / f"{topic}.md").resolve()
    if path.parent != DOCS_DIR.resolve() or not path.is_file():
        return ToolResult(f"No topic '{topic}'. Topics: {', '.join(doc_topics())}", is_error=True)
    return ToolResult(clip(path.read_text(), 7_900))


class PublishIn(TopologyArg):
    published: bool = Field(description="True: students see it as a lesson; false: stop.")


@tool(
    "publish_topology",
    "Publish one of your topologies to your students as a lesson (each opens their own copy), "
    "or unpublish it (their copies and labs are removed). Asks the user.",
    PublishIn,
    risk="risky",
)
async def publish_topology(ctx: ToolContext, args: PublishIn) -> ToolResult:
    if not ctx.identity.is_staff:
        raise Forbidden("Only an instructor can do this", code="staff_only")
    with ctx.db() as db:
        topo = own_topology(db, ctx, args.topology_id)
        if args.published:
            topologies.check_publishable(db, topo)
        retired = topologies.set_published(db, topo, args.published)
        name, tid = topo.name, topo.id
    lessons.schedule(ctx.runner, ctx.engine, retired)
    verb = "Published" if args.published else "Unpublished"
    return ToolResult(
        f"{verb} {name} [{tid}].", ui=[{"type": "topology_meta_changed", "topology_id": tid}]
    )
