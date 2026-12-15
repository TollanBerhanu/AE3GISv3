"""A dataset bundle's description: ``manifest.json`` and ``README.md`` (pure).

The manifest is the machine-readable record of how the dataset was made (the
recipe, capture points, the timeline as it ran, labeling, versions, label
counts, caveats); the README says the same for people, with a data dictionary
of every column of every table built from the feature sets' ``ColumnDoc``s.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from domain.datasets.features import ColumnDoc

SCHEMA = "ae3gis-dataset/1"

LABEL_LEGEND = {
    "attack": "caused by an activity block labelled attack (or an attack rule)",
    "benign": "caused by a block labelled benign, or matched by a benign rule",
    "unlabeled": "nothing in the recipe explains it (never assumed benign)",
    "ambiguous": "blocks labelled attack and benign both explain it",
}
STOPPED = {
    "completed": "every block ran",
    "duration": "its set time ran out",
    "user": "stopped by hand",
    "destroy": "the lab was destroyed",
    "shutdown": "the server stopped",
    "limit:time": "it hit the time limit",
    "limit:size": "it hit the size limit",
    "capture_exit": "a capture stopped",
}
TIER_LEGEND = {
    "exact": "a connection a traffic block made (its ports are known)",
    "declared": "a flow the block declared it causes",
    "node": "started by one of the block's origin nodes while the block ran",
    "rule": "one of the recipe's rules",
    "none": "no match",
}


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
        "label_legend": LABEL_LEGEND if build.get("labeled") else {},
        "label_counts": counts,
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
        "| `pcaps/` |  | The raw captures, one per capture point (when downloaded with pcaps) |",
        "| `recording/ledger.ndjson` |  | What ran where and when (epoch seconds), and the "
        "connections traffic blocks made |",
        "| `recording/recipe.json` |  | The recipe as recorded |",
        "| `recording/addresses.json` |  | Each address and the node it belongs to |",
    ]
    lines += ["", "## Capture points", "", "| Point | Node | Interface | Filter | Packets |"]
    lines.append("|---|---|---|---|---:|")
    for p in rec.get("points") or []:
        lines.append(
            f"| `{p.get('id')}` | {_md(p.get('node_name') or p.get('node_id'))} | "
            f"{_md(p.get('interface'))} | {_md(p.get('filter') or '—')} | "
            f"{p.get('packets', 0):,} |"
        )
    lines += [
        "",
        "## Timeline",
        "",
        "Times are seconds since the recording started. Labels come from these blocks.",
        "",
        "| Block | Id | Kind | Nodes | Label | Class | Start | End | Status |",
        "|---|---|---|---|---|---|---:|---:|---|",
    ]
    for b in rec.get("blocks") or []:
        start = "" if b.get("start_s") is None else f"{b['start_s']:.1f}"
        end = "" if b.get("end_s") is None else f"{b['end_s']:.1f}"
        lines.append(
            f"| {_md(b.get('name'))} | `{b.get('id', '')}` | {b.get('kind')} "
            f"| {_md(', '.join(b.get('nodes') or []))} "
            f"| {b.get('label')} | {_md(b.get('class_name'))} | {start} | {end} "
            f"| {b.get('status') or b.get('skipped') or ''} |"
        )
    if m.get("label_legend"):
        lines += ["", "## Labels", ""]
        for name, text in m["label_legend"].items():
            lines.append(f"- **{name}**: {text}")
        lines += ["", "How each flow's label was found (`label_tier`):", ""]
        for name, text in TIER_LEGEND.items():
            lines.append(f"- `{name}`: {text}")
        lab = m.get("labeling") or {}
        lines += [
            "",
            f"Activity matches allow {lab.get('guard_pre_s', 0)} s before a block starts and "
            f"{lab.get('guard_post_s', 0)} s after it ends. A window is attack if any of its "
            "packets belong to an attack flow, benign if all its IP packets are benign, else "
            "unlabeled.",
        ]
        if lab.get("rules"):
            lines += ["", "| Rule | From | To | Protocol | Port | Label | Class |"]
            lines.append("|---|---|---|---|---|---|---|")
            for r in lab["rules"]:
                lines.append(
                    f"| {r['id']} | {_md(', '.join(r['from_nodes'] or ['any']))} | "
                    f"{_md(', '.join(r['to_nodes'] or ['any']))} | {r['protocol']} | "
                    f"{r.get('port') or 'any'} | {r['label']} | {_md(r.get('class_name'))} |"
                )
        for table, counts in (m.get("label_counts") or {}).items():
            parts = ", ".join(f"{k} {v:,}" for k, v in counts.items() if v)
            lines += ["", f"{table}: {parts or 'none'}"]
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
