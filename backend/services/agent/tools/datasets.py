"""Datasets for the agent: list recipes and recordings, draft a recipe (it
opens in the user's Datasets panel), record one, and report a recording and
its dataset. Staff only (tier ``full``); over MCP as well. Stopping a
recording is ``stop_run``; waiting on one is ``wait_for_job``."""

from __future__ import annotations

import copy
import uuid
from typing import Any

from pydantic import BaseModel, Field

from api.datasets import stored_recipe_payload
from api.errors import Invalid, NotFound
from api.schemas import DatasetRecipe
from db.models import Job
from domain.datasets.recipe import RecipeError, expand
from domain.topology import iter_containers
from services import jobs, topologies
from services.agent.tools.base import ToolContext, ToolResult, tool
from services.agent.tools.common import (
    TopologyArg,
    job_for,
    own_topology,
    ui_runtime_changed,
    ui_topology_changed,
)
from services.datasets import build, recording

V1 = "/api/v1"


def _names(data: dict[str, Any]) -> dict[str, str]:
    return {
        str(c.get("id")): str(c.get("name") or c.get("id")) for _, _, c in iter_containers(data)
    }


def _summary(recipe: dict[str, Any], names: dict[str, str]) -> str:
    """A recipe in a few lines, the way the panel reads it."""
    n = lambda node: names.get(node, node)  # noqa: E731
    lines = [f"{recipe.get('name')} [{recipe.get('id')}]"]
    caps = []
    for c in recipe.get("capture") or []:
        t = c.get("target") or {}
        caps.append(
            f"link {t.get('connection_id')}"
            if t.get("kind") == "link"
            else f"{n(t.get('node_id', ''))}" + (f" {t['interface']}" if t.get("interface") else "")
        )
    lines.append("  record at: " + (", ".join(caps) or "(nowhere yet)"))
    for b in recipe.get("background") or []:
        what = (
            "traffic "
            + ", ".join(f"{n(f['client'])}→{n(f['server'])}" for f in b.get("flows") or [])
            if b.get("kind") == "traffic"
            else f"{n(b.get('node', ''))} $ {b.get('command', '')}"
            + (
                f" (every {b.get('every_s', 2)} s)"
                if b.get("kind") == "repeat"
                else " (kept running)"
            )
        )
        lines.append(f"  background [{b.get('label') or 'no label'}]: {what}")
    for i, s in enumerate(recipe.get("steps") or [], 1):
        what = (
            f"wait {s.get('seconds')} s"
            if s.get("kind") == "wait"
            else f"{n(s.get('node', ''))} $ {s.get('command', '')}"
        )
        lines.append(f"  step {i} [{s.get('label') or 'no label'}]: {what}")
    labels = [x.get("name") for x in recipe.get("labels") or []]
    lines.append(
        f"  labels (higher wins): {', '.join(labels) or '-'}; anything else: "
        f"{recipe.get('default_label') or 'unlabeled'}; {len(recipe.get('rules') or [])} rule(s)"
    )
    return "\n".join(lines)


@tool(
    "list_datasets",
    "The dataset recipes saved in a topology (what each captures, runs and labels) and its "
    "recent recordings, with their status and label counts.",
    TopologyArg,
)
async def list_datasets(ctx: ToolContext, args: TopologyArg) -> ToolResult:
    with ctx.db() as db:
        topo = own_topology(db, ctx, args.topology_id)
        data = topo.data or {}
        names = _names(data)
        recipes = [r for r in data.get("datasets") or [] if isinstance(r, dict)]
        recs = jobs.list_jobs(db, topo.id, 10, kinds=(recording.KIND,))
        rows = []
        for j in recs:
            b = build.builds_of(db, j.id)
            counts = ((b[0].result or {}).get("counts") or {}).get("flows") if b else None
            rows.append(
                f"- [{j.id}] {(j.params or {}).get('label')} · {j.status}"
                + (f" · build {b[0].status}" if b else "")
                + (
                    f" · flows: {', '.join(f'{k} {v}' for k, v in counts.items() if v)}"
                    if counts
                    else ""
                )
            )
    text = "Recipes:\n" + ("\n".join(_summary(r, names) for r in recipes) or "(none)")
    text += "\n\nRecent recordings:\n" + ("\n".join(rows) or "(none)")
    return ToolResult(text, data={"recipes": [r.get("id") for r in recipes]})


class DraftIn(TopologyArg):
    recipe: DatasetRecipe = Field(
        description="The whole recipe. Give an existing recipe's id to replace it; ids of "
        "capture points, background items and steps may be left empty."
    )
    expected_version: int | None = Field(
        default=None, description="The topology version you read (optimistic concurrency)."
    )


def _fill_ids(recipe: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(recipe)
    out["id"] = out.get("id") or f"dataset-{uuid.uuid4().hex[:12]}"
    for key, prefix in (("capture", "pt"), ("background", "bg"), ("steps", "step")):
        for item in out.get(key) or []:
            item["id"] = item.get("id") or f"{prefix}-{uuid.uuid4().hex[:12]}"
    for rule in out.get("rules") or []:
        rule["id"] = rule.get("id") or f"rule-{uuid.uuid4().hex[:12]}"
    # The label list holds every label the recipe uses, in its order.
    listed = [x["name"] for x in out.get("labels") or []]
    for item in [
        *(out.get("background") or []),
        *(out.get("steps") or []),
        *(out.get("rules") or []),
    ]:
        if item.get("label") and item["label"] not in listed:
            listed.append(item["label"])
            out.setdefault("labels", []).append({"name": item["label"], "color": ""})
    return out


@tool(
    "draft_dataset",
    "Create or replace a dataset recipe in a topology: where to capture, what runs the whole "
    "time (background), the steps in order, and the label each one's traffic gets. It is saved "
    "with the topology and opens in the user's Datasets panel for review; record it with "
    "record_dataset. Read the 'datasets' doc first.",
    DraftIn,
    risk="write",
)
async def draft_dataset(ctx: ToolContext, args: DraftIn) -> ToolResult:
    with ctx.db() as db:
        topo = own_topology(db, ctx, args.topology_id)
        data = copy.deepcopy(topo.data or {})
        names = _names(data)
        recipe = _fill_ids(args.recipe.model_dump())
        try:
            # Checked like a recording would be (nodes, labels, an end); the lab
            # need not be deployed yet.
            expand(recipe, known=set(names), deployed=set(names), max_blocks=64, names=names)
        except RecipeError as exc:
            raise Invalid(str(exc), code=exc.code, **exc.extra) from None
        saved = [r for r in data.get("datasets") or [] if isinstance(r, dict)]
        at = next((i for i, r in enumerate(saved) if r.get("id") == recipe["id"]), None)
        if at is None:
            saved.append(recipe)
        else:
            saved[at] = recipe
        data["datasets"] = saved
        topo, _ = topologies.update(
            db,
            topo,
            data=data,
            expected_version=args.expected_version
            if args.expected_version is not None
            else topo.version,
        )
        text = (
            f"{'Updated' if at is not None else 'Saved'} the recipe in {topo.name} [{topo.id}] "
            f"(v{topo.version}); it is open in the Datasets panel.\n" + _summary(recipe, names)
        )
        if topo.status != "deployed":
            text += "\nThe lab is not deployed: deploy it before record_dataset."
        return ToolResult(
            text,
            data={"topology_id": topo.id, "recipe_id": recipe["id"], "version": topo.version},
            ui=[
                ui_topology_changed(topo),
                {
                    "type": "open_view",
                    "topology_id": topo.id,
                    "view": "datasets",
                    "recipe_id": recipe["id"],
                },
            ],
        )


class RecordIn(TopologyArg):
    recipe: str = Field(min_length=1, max_length=120, description="The saved recipe's id or name.")


@tool(
    "record_dataset",
    "Record a saved dataset recipe on the deployed lab: its capture points start together, the "
    "background runs while the steps run in order, then a build makes labelled flows and "
    "features. Returns at once with the recording's job id (wait_for_job waits; stop_run ends "
    "it early and keeps what was captured). Nothing else may drive the lab meanwhile.",
    RecordIn,
    risk="write",
)
async def record_dataset(ctx: ToolContext, args: RecordIn) -> ToolResult:
    with ctx.db() as db:
        topo = own_topology(db, ctx, args.topology_id)
        payload = stored_recipe_payload(topo.data or {}, args.recipe)
        job = recording.start_recording(
            db, ctx.runner, topo, {"recipe": payload, "auto_build": True}
        )
        params = job.params or {}
        tid, job_id = topo.id, job.id
    recipe = params.get("recipe") or {}
    steps = [b for b in recipe.get("blocks") or [] if b.get("section") == "steps"]
    text = (
        f"Recording [{job_id}] of {recipe.get('name')} started: "
        f"{len(params.get('captures') or [])} capture point(s), "
        f"{len(recipe.get('blocks') or []) - len(steps)} background, {len(steps)} step(s). "
        "Its dataset builds by itself when it ends; get_dataset reports both."
    )
    return ToolResult(
        text,
        data={"job_id": job_id},
        ui=[
            ui_runtime_changed(tid),
            {
                "type": "open_view",
                "topology_id": tid,
                "view": "dataset_recording",
                "job_id": job_id,
            },
        ],
    )


class GetIn(BaseModel):
    recording_id: str = Field(min_length=1, max_length=64)


@tool(
    "get_dataset",
    "A dataset recording: its status, how long it ran and why it ended, packets per capture "
    "point, each activity's outcome, and its latest build: label counts, files and the "
    "download link.",
    GetIn,
)
async def get_dataset(ctx: ToolContext, args: GetIn) -> ToolResult:
    with ctx.db() as db:
        job = job_for(db, ctx, args.recording_id)
        if job.kind != recording.KIND:
            raise NotFound("Recording")
        live = recording.live_state(job.id) if job.is_active else None
        result = job.result or {}
        b = build.builds_of(db, job.id)
        latest: Job | None = b[0] if b else None
        lines = [f"{(job.params or {}).get('label')} [{job.id}] · {job.status}"]
        if live:
            lines.append(f"  live: {live.get('phase')} · {live.get('elapsed', 0)} s")
            for bid, st in (live.get("blocks") or {}).items():
                lines.append(f"  - {bid}: {st.get('status')}")
        if result:
            lines.append(
                f"  ran {result.get('duration_s', 0):.0f} s, ended: {result.get('stopped_by')}, "
                f"{result.get('packets', 0)} packets"
            )
            for p in result.get("points") or []:
                lines.append(f"  - capture {p['id']}: {p.get('packets', 0)} packets")
            for blk in result.get("blocks") or []:
                lines.append(
                    f"  - {blk['name']} [{blk.get('label') or 'no label'}]: "
                    f"{blk.get('status') or blk.get('skipped') or '?'}"
                )
        data: dict[str, Any] = {"status": job.status}
        if latest is not None:
            res = latest.result or {}
            lines.append(f"  build [{latest.id}]: {latest.status}")
            for table, counts in (res.get("counts") or {}).items():
                lines.append(
                    f"  - {table}: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
                )
            if latest.status == "succeeded":
                url = f"{V1}/datasets/builds/{latest.id}/download"
                files = ", ".join(f["name"] for f in res.get("files") or [])
                lines.append(f"  files: {files}\n  download: {url}")
                data.update(build_id=latest.id, download_url=url)
            elif latest.error:
                lines.append(f"  error: {latest.error}")
    return ToolResult("\n".join(lines), data=data)
