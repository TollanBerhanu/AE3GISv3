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
from domain.datasets.groups import from_capture
from domain.datasets.recipe import RecipeError, activity_of, expand
from domain.topology import iter_containers, iter_subnets, sites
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


def _places(data: dict[str, Any]) -> dict[str, str]:
    """Subnet and site id → name."""
    out = {str(s.get("id")): str(s.get("name") or s.get("id")) for s in sites(data)}
    out.update(
        {str(sn.get("id")): str(sn.get("name") or sn.get("id")) for _, sn in iter_subnets(data)}
    )
    return out


def _group_line(g: dict[str, Any], names: dict[str, str], places: dict[str, str]) -> str:
    m = g.get("members") or {}
    parts = []
    for key, label, look in (
        ("subnets", "subnets", places),
        ("sites", "sites", places),
        ("types", "types", {}),
        ("nodes", "devices", names),
        ("links", "links", {}),
    ):
        if m.get(key):
            parts.append(f"{label} " + ", ".join(look.get(x, x) for x in m[key]))
    if m.get("purdue_levels"):
        parts.append("Purdue " + ", ".join(f"L{x:g}" for x in m["purdue_levels"]))
    if m.get("only_types"):
        parts.append("only " + ", ".join(m["only_types"]))
    if m.get("exclude"):
        parts.append("except " + ", ".join(names.get(x, x) for x in m["exclude"]))
    f = g.get("filter") or {}
    flt = []
    if f.get("mode") in ("only", "except") and f.get("protocols"):
        flt.append(f"{f['mode']} {'/'.join(f['protocols'])}")
    if f.get("peers"):
        flt.append(f"{len(f['peers'])} peer(s)")
    if f.get("ports"):
        flt.append("ports " + ",".join(f["ports"]))
    if f.get("direction") in ("in", "out"):
        flt.append(f["direction"])
    if f.get("raw"):
        flt.append(f"bpf {f['raw']!r}")
    if g.get("display_filter"):
        flt.append(f"display {g['display_filter']!r}")
    listen = "group edge" if g.get("listen") == "edge" else "each device"
    return (
        f"  group {g.get('name')} [{g.get('id')}]: {'; '.join(parts) or '(no devices yet)'}"
        f" · {listen}"
        + (f" · {', '.join(flt)}" if flt else "")
        + (" · headers only" if g.get("headers_only") else "")
    )


def _targets(
    t: dict[str, Any] | None, names: dict[str, str], places: dict[str, str], gname: dict
) -> str:
    t = t or {}
    parts = [str(gname.get(g, g)) for g in t.get("groups") or []]
    parts += [places.get(x, x) for x in t.get("subnets") or []]
    parts += [names.get(x, x) for x in t.get("nodes") or []]
    return ", ".join(parts) or "?"


def _activity_line(
    i: int, a: dict[str, Any], names: dict[str, str], places: dict[str, str], gname: dict
) -> str:
    where = lambda t: _targets(t, names, places, gname)  # noqa: E731
    if i == 1:
        start = "at the start"
    else:
        start = "with the previous" if a.get("start") == "with" else "after the previous"
    if a.get("kind") == "wait":
        return f"  {i}. wait {a.get('seconds')} s ({start})"
    stop = {"exit": "until it exits", "after": f"for {a.get('seconds')} s", "end": "till the end"}
    when = f"{start}, {stop.get(a.get('stop') or 'exit', 'until it exits')}"
    if a.get("kind") == "traffic":
        if a.get("_flows") is not None:
            what = "traffic " + ", ".join(
                f"{names.get(f['client'], f['client'])}→{names.get(f['server'], f['server'])}"
                for f in a["_flows"]
            )
        else:
            what = (
                f"traffic {where(a.get('on'))} → {where(a.get('to'))} "
                f"({a.get('protocol') or 'tcp'} {a.get('bitrate') or '1M'})"
            )
    elif a.get("kind") == "everyday":
        what = (
            f"everyday {a.get('service') or 'web'} traffic {where(a.get('on'))} → "
            f"{where(a.get('to'))} ({a.get('pace') or 'normal'} pace)"
        )
    else:
        what = f"on {where(a.get('on'))} $ {a.get('command', '')}"
        if a.get("repeat_s"):
            what += f" (again {a['repeat_s']:g} s after each run)"
        if (a.get("to") or {}) and any((a.get("to") or {}).values()):
            what += f"; {{target}} = {where(a.get('to'))}"
    label = a.get("label") or "no label"
    return f"  {i}. [{label}] {what} · {when}"


def _summary(
    recipe: dict[str, Any], names: dict[str, str], places: dict[str, str] | None = None
) -> str:
    """A recipe in a few lines, the way the panel reads it."""
    places = places or {}
    lines = [f"{recipe.get('name')} [{recipe.get('id')}]"]
    groups = recipe.get("groups") or from_capture(recipe.get("capture") or [])
    gname = {g.get("id"): g.get("name") for g in groups}
    lines += [_group_line(g, names, places) for g in groups] or ["  groups: (none yet)"]
    try:
        items = activity_of(recipe)
    except RecipeError:
        items = []
    lines.append("  activity:" if items else "  activity: (none yet)")
    lines += [_activity_line(i, a, names, places, gname) for i, a in enumerate(items, 1)]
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
        places = _places(data)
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
    text = "Recipes:\n" + ("\n".join(_summary(r, names, places) for r in recipes) or "(none)")
    text += "\n\nRecent recordings:\n" + ("\n".join(rows) or "(none)")
    return ToolResult(text, data={"recipes": [r.get("id") for r in recipes]})


class DraftIn(TopologyArg):
    recipe: DatasetRecipe = Field(
        description="The whole recipe. Give an existing recipe's id to replace it; ids of "
        "groups and activity items may be left empty."
    )
    expected_version: int | None = Field(
        default=None, description="The topology version you read (optimistic concurrency)."
    )


def _fill_ids(recipe: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(recipe)
    out["id"] = out.get("id") or f"dataset-{uuid.uuid4().hex[:12]}"
    for key, prefix in (
        ("groups", "grp"),
        ("capture", "pt"),
        ("activity", "act"),
        ("background", "bg"),
        ("steps", "step"),
    ):
        for item in out.get(key) or []:
            item["id"] = item.get("id") or f"{prefix}-{uuid.uuid4().hex[:12]}"
    for rule in out.get("rules") or []:
        rule["id"] = rule.get("id") or f"rule-{uuid.uuid4().hex[:12]}"
    # The label list holds every label the recipe uses, in its order.
    listed = [x["name"] for x in out.get("labels") or []]
    for item in [
        *(out.get("activity") or []),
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
    "Create or replace a dataset recipe in a topology: its capture groups (devices by subnet, "
    "site, type, Purdue level or by hand; captured on each device or at the group's edge; "
    "with a capture filter and an optional display filter), its activity timeline (commands, "
    "iperf3 load, everyday traffic and waits on devices, groups or subnets; each starting after or with the "
    "previous one and stopping when it exits, after some seconds or at the end; {target} for "
    "targets), and the label each item's traffic gets. It is saved with the topology and "
    "opens in the user's Datasets panel for review; record it with record_dataset. Read the "
    "'datasets' doc first.",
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
            expand(
                recipe,
                known=set(names),
                deployed=set(names),
                max_blocks=ctx.settings.dataset_max_blocks,
                names=names,
                data=data,
            )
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
            f"(v{topo.version}); it is open in the Datasets panel.\n"
            + _summary(recipe, names, _places(data))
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
    "Record a saved dataset recipe on the deployed lab: every group's capture starts together, "
    "the activity plays in order, then a build makes labelled flows and "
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
    text = (
        f"Recording [{job_id}] of {recipe.get('name')} started: "
        f"{len(recipe.get('groups') or [])} group(s), "
        f"{len(params.get('captures') or [])} capture point(s), "
        f"{len(recipe.get('blocks') or [])} activity item(s). "
        "Its dataset builds by itself when it ends; get_dataset reports both."
    )
    for warning in params.get("warnings") or []:
        text += f"\nWarning: {warning}"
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
    "A dataset recording: its status, how long it ran and why it ended, what each group "
    "captured, each activity's outcome, and its latest build: label counts per group, files "
    "and the download links (the whole dataset, or one group's).",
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
        names = {
            g["id"]: g["name"] for g in (job.params or {}).get("recipe", {}).get("groups") or []
        }
        if live:
            lines.append(f"  live: {live.get('phase')} · {live.get('elapsed', 0)} s")
            for gid, g in (live.get("groups") or {}).items():
                lines.append(
                    f"  - group {names.get(gid, gid)}: {g.get('ready', 0)}/{g.get('points', 0)} "
                    f"capturing, {g.get('packets', 0)} packets, {g.get('bytes', 0)} bytes"
                )
            for bid, st in (live.get("blocks") or {}).items():
                lines.append(f"  - {bid}: {st.get('status')}")
        if result:
            lines.append(
                f"  ran {result.get('duration_s', 0):.0f} s, ended: {result.get('stopped_by')}, "
                f"{result.get('packets', 0)} packets"
            )
            for g in result.get("groups") or []:
                failed = f", {g['failed_points']} failed" if g.get("failed_points") else ""
                lines.append(
                    f"  - group {g['name']} [{g['id']}]: {g.get('points', 0)} capture point(s)"
                    f"{failed}, {g.get('packets', 0)} packets, filter {g.get('bpf') or 'none'!r}"
                )
            for blk in result.get("blocks") or []:
                lines.append(
                    f"  - {blk['name']} [{blk.get('label') or 'no label'}]: "
                    f"{blk.get('status') or blk.get('skipped') or '?'}"
                )
        data: dict[str, Any] = {"status": job.status}
        if latest is not None:
            res = latest.result or {}
            lines.append(f"  build [{latest.id}]: {latest.status}")
            for g in res.get("groups") or []:
                for table, counts in (g.get("counts") or {}).items():
                    lines.append(
                        f"  - {g['name']} {table}: "
                        + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
                    )
            if not res.get("groups"):
                for table, counts in (res.get("counts") or {}).items():
                    lines.append(
                        f"  - {table}: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
                    )
            if latest.status == "succeeded":
                url = f"{V1}/datasets/builds/{latest.id}/download"
                files = ", ".join(f["name"] for f in res.get("files") or [])
                lines.append(f"  files: {files}\n  download: {url}")
                per_group = {g["id"]: f"{url}?group={g['id']}" for g in res.get("groups") or []}
                if per_group:
                    lines.append(
                        "  one group: " + ", ".join(f"{k}: {v}" for k, v in per_group.items())
                    )
                lines.append(f"  tables only: {url}?tables_only=true")
                data.update(build_id=latest.id, download_url=url, group_downloads=per_group)
            elif latest.error:
                lines.append(f"  error: {latest.error}")
    return ToolResult("\n".join(lines), data=data)
