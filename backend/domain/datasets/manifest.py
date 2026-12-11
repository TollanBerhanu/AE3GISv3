"""A dataset bundle's description: ``manifest.json`` and ``README.md`` (pure).

The manifest is the machine-readable record of how the dataset was made (the
recipe, its capture groups and points, the timeline as it ran, labeling,
versions, label counts, caveats); the README says the same for people, with a
data dictionary of every column of every table built from the feature sets'
``ColumnDoc``s. Each group's tables are in ``groups/<group>/``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from domain.datasets.features import ColumnDoc

SCHEMA = "ae3gis-dataset/1"

STOPPED = {
    "completed": "every block ran",
    "duration": "its set time ran out",
    "user": "stopped by hand",
    "destroy": "the lab was destroyed",
    "shutdown": "the server stopped",
    "limit:time": "it hit the time limit",
    "limit:size": "it hit the size limit",
    "limit:disk": "the disk was nearly full",
    "capture_exit": "every capture stopped",
}
POINTS_LISTED = 200  # capture points the README lists (all are in manifest.json)
TIER_LEGEND = {
    "exact": "a connection a traffic activity made (its ports are known)",
    "declared": "a traffic activity's client → server (its ports unknown)",
    "node": "started while an activity ran, by its device, a host it reached over ssh, "
    "or a device it named",
    "rule": "one of the recipe's rules",
    "none": "nothing explains it: the default label",
}


def label_legend(labeling: dict[str, Any], blocks: list[dict[str, Any]]) -> dict[str, str]:
    """What each label covers, in priority order (the default last)."""
    out: dict[str, str] = {}
    for name in labeling.get("labels") or []:
        acts = [b.get("name") or b.get("id") for b in blocks if b.get("label") == name]
        rules = [r for r in labeling.get("rules") or [] if r.get("label") == name]
        parts = []
        if acts:
            parts.append("traffic of " + "; ".join(str(a) for a in acts))
        if rules:
            parts.append(f"{len(rules)} rule{'s' if len(rules) > 1 else ''}")
        out[name] = ", and ".join(parts) or "not used in this recording"
    default = labeling.get("default_label") or "unlabeled"
    out[default] = "anything no activity or rule explains (never assumed normal)"
    return out


def _iso(t: float | None) -> str | None:
    return datetime.fromtimestamp(t, UTC).isoformat() if t is not None else None


def _md(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def manifest(
    *,
    recipe: dict[str, Any],
    recording: dict[str, Any],
    build: dict[str, Any],
    topology: dict[str, Any],
    files: list[dict[str, Any]],
    counts: dict[str, dict[str, int]],
    versions: dict[str, str],
    caveats: list[str],
    groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "name": recipe.get("name") or "Dataset",
        "notes": recipe.get("notes") or "",
        "created_at": datetime.now(UTC).isoformat(),
        "topology": topology,
        "recording": recording,
        "build": build,
        "labeling": recipe.get("labeling") if build.get("labeled") else {"enabled": False},
        "label_legend": label_legend(recipe.get("labeling") or {}, recipe.get("blocks") or [])
        if build.get("labeled")
        else {},
        "label_counts": counts,
        "groups": groups or [],
        "files": files,
        "versions": versions,
        "caveats": caveats,
        "recipe": recipe,
    }


def readme(m: dict[str, Any], tables: dict[str, list[ColumnDoc]]) -> str:
    rec = m["recording"]
    topo = m.get("topology") or {}
    lines = [f"# {m['name']}", ""]
    if m.get("notes"):
        lines += [m["notes"], ""]
    lines += [
        f"Recorded with AE3GIS on topology **{topo.get('name', '')}** "
        f"(version {topo.get('version', '?')}), {rec.get('started_at', '')} to "
        f"{rec.get('ended_at', '')} ({rec.get('duration_s', 0):.0f} s; it ended because "
        f"{STOPPED.get(rec.get('stopped_by') or '', rec.get('stopped_by') or 'it failed')}). "
        f"Built {m['created_at']}; "
        f"format `{SCHEMA}`, machine-readable details in `manifest.json`.",
        "",
        "## Files",
        "",
        "| File | Rows | What it holds |",
        "|---|---:|---|",
    ]
    for f in m["files"]:
        rows = "" if f.get("rows") is None else f"{f['rows']:,}"
        lines.append(f"| `{f['name']}` | {rows} | {_md(f.get('description'))} |")
    lines += [
        "| `pcaps/<group>/<point>/` |  | The raw captures: each capture point's pcap files, "
        "one per stretch of time (when downloaded with pcaps) |",
        "| `recording/ledger.ndjson` |  | What ran where and when (epoch seconds), and the "
        "connections traffic blocks made |",
        "| `recording/recipe.json` |  | The recipe as recorded |",
        "| `recording/addresses.json` |  | Each address and the node it belongs to |",
    ]
    rec_groups = {g.get("id"): g for g in rec.get("groups") or []}
    if m.get("groups"):
        lines += [
            "",
            "## Groups",
            "",
            "Each group is captured on its own and has its own folder, `groups/<folder>/`.",
            "",
            "| Group | Folder | Devices | Listens at | Capture filter | Display filter "
            "| Points | Packets |",
            "|---|---|---:|---|---|---|---:|---:|",
        ]
        for g in m["groups"]:
            r = rec_groups.get(g.get("id")) or {}
            listen = "the group's edge" if r.get("listen") == "edge" else "each device"
            direction = f" ({r['direction']} only)" if r.get("direction") else ""
            lines.append(
                f"| {_md(g.get('name'))} | `{g.get('folder')}` | {r.get('members', '')} "
                f"| {listen}{direction} | {_md(r.get('bpf') or '—')} "
                f"| {_md(g.get('display_filter') or '—')} | {g.get('points', 0)} "
                f"| {g.get('packets', 0):,} |"
            )
    points = rec.get("points") or []
    lines += [
        "",
        "## Capture points",
        "",
        "| Point | Group | Node | Interface | Packets | Dropped |",
        "|---|---|---|---|---:|---:|",
    ]
    for p in points[:POINTS_LISTED]:
        group = (rec_groups.get(p.get("group")) or {}).get("name") or p.get("group") or ""
        lines.append(
            f"| `{p.get('name') or p.get('id')}` | {_md(group)} "
            f"| {_md(p.get('node_name') or p.get('node_id'))} | {_md(p.get('interface'))} "
            f"| {p.get('packets', 0):,} | {p.get('dropped_by_kernel') or 0:,} |"
        )
    if len(points) > POINTS_LISTED:
        lines += ["", f"…and {len(points) - POINTS_LISTED:,} more, in `manifest.json`."]
    lines += [
        "",
        "## Timeline",
        "",
        "Times are seconds since the recording started. Labels come from these blocks.",
        "",
        "| Activity | Id | Kind | Nodes | Label | Start | End | Status |",
        "|---|---|---|---|---|---:|---:|---|",
    ]
    for b in rec.get("blocks") or []:
        start = "" if b.get("start_s") is None else f"{b['start_s']:.1f}"
        end = "" if b.get("end_s") is None else f"{b['end_s']:.1f}"
        lines.append(
            f"| {_md(b.get('name'))} | `{b.get('id', '')}` | {b.get('kind')} "
            f"| {_md(', '.join(b.get('nodes') or []))} "
            f"| {_md(b.get('label') or '—')} | {start} | {end} "
            f"| {b.get('status') or b.get('skipped') or ''} |"
        )
    if m.get("label_legend"):
        lines += ["", "## Labels", "", "In priority order: when several match, the first wins.", ""]
        for name, text in m["label_legend"].items():
            lines.append(f"- **{_md(name)}**: {_md(text)}")
        lines += ["", "How each flow's label was found (`label_tier`):", ""]
        for name, text in TIER_LEGEND.items():
            lines.append(f"- `{name}`: {text}")
        lab = m.get("labeling") or {}
        lines += [
            "",
            f"A flow is an activity's if it starts while the activity runs (from "
            f"{lab.get('guard_pre_s', 0)} s before to {lab.get('guard_post_s', 0)} s after). A "
            "window takes the highest-priority label among its packets, else the default.",
        ]
        if lab.get("rules"):
            lines += ["", "| Rule | Between | And | Protocol | Port | Label |"]
            lines.append("|---|---|---|---|---|---|")
            for r in lab["rules"]:
                lines.append(
                    f"| {r['id']} | {_md(', '.join(r['from_nodes'] or ['any']))} | "
                    f"{_md(', '.join(r['to_nodes'] or ['any']))} | {r['protocol']} | "
                    f"{r.get('port') or 'any'} | {_md(r['label'])} |"
                )
        for table, counts in (m.get("label_counts") or {}).items():
            parts = ", ".join(f"{k} {v:,}" for k, v in counts.items() if v)
            lines += ["", f"{table} (every group): {parts or 'none'}"]
    for table, cols in tables.items():
        lines += [
            "",
            f"## Columns of `{table}`",
            "",
            "| Column | Type | Meaning |",
            "|---|---|---|",
        ]
        lines += [f"| `{c.name}` | {c.type} | {_md(c.doc)} |" for c in cols]
    if m.get("caveats"):
        lines += ["", "## Caveats", ""]
        lines += [f"- {c}" for c in m["caveats"]]
    versions = ", ".join(f"{k} {v}" for k, v in (m.get("versions") or {}).items() if v)
    if versions:
        lines += ["", f"_Built with {versions}._"]
    return "\n".join(lines) + "\n"
