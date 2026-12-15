"""A recording request, checked and normalized (pure).

The API checks the request's shape (``api/schemas.py``); this checks what it
means against the deployed lab and writes it in the form the recording and
the build use (saved as the recording's ``recipe.json``):

- every node a block, step, attribution or rule names exists, and the ones
  commands run on are deployed;
- each block's run mode suits its kind, and the timeline ends
  (``domain.datasets.schedule``);
- commands are final shell lines (a loop's repetition, a step's arguments).

Traffic blocks are planned by the service (``traffic.plan_flows``), which
fills their ``planned_flows`` and ``nodes``.
"""

from __future__ import annotations

import shlex
from typing import Any

from domain.datasets.schedule import BlockTiming, TimelineError, validate

KINDS = ("command", "loop", "steps", "traffic", "wait")
RUNS_FOR_KIND: dict[str, tuple[str, ...]] = {
    "command": ("done", "for", "until_end"),
    "loop": ("for", "until_end"),
    "steps": ("done", "for"),
    "traffic": ("for", "until_end"),
    "wait": ("for",),
}
LABELS = ("attack", "benign", "none")


class RecipeError(ValueError):
    def __init__(self, message: str, code: str, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.extra = extra


def command_line(script: str, args: list[Any] | None = None) -> str:
    """A step's command line: its script, then its arguments shell-quoted
    (as the scenario runner builds them)."""
    line = (script or "").strip()
    if args:
        line = (line + " " + " ".join(shlex.quote(str(a)) for a in args)).strip()
    return line


def _seconds(x: float) -> str:
    return f"{x:g}"


def loop_command(command: str, every_s: float) -> str:
    """Run ``command`` again and again, ``every_s`` apart (a subshell keeps a
    command's own ``exit`` or ``cd`` from ending the loop)."""
    return f"while :; do ( {command} ); sleep {_seconds(every_s)}; done"


def timing_of(block: dict[str, Any]) -> BlockTiming:
    t = block.get("timing") or {}
    return BlockTiming(
        id=str(block["id"]),
        start=t.get("start") or "after",
        offset_s=float(t.get("offset_s") or 0.0),
        run=t.get("run") or "done",
        seconds=t.get("seconds"),
    )


def normalize(
    req: dict[str, Any],
    *,
    known: set[str],
    deployed: set[str],
    max_blocks: int,
) -> dict[str, Any]:
    blocks_in = list(req.get("blocks") or [])
    if len(blocks_in) > max_blocks:
        raise RecipeError(
            f"The recipe has {len(blocks_in)} blocks; the limit is {max_blocks}",
            "too_many_blocks",
            limit=max_blocks,
        )

    def need(node: Any, what: str, *, run: bool = False) -> str:
        node = str(node or "")
        if not node or node not in known:
            raise RecipeError(
                f"{what} names no node {node!r} of this topology", "unknown_node", node=node
            )
        if run and node not in deployed:
            raise RecipeError(
                f"{what} runs on {node!r}, which is not deployed", "node_not_deployed", node=node
            )
        return node

    ids: set[str] = set()
    blocks: list[dict[str, Any]] = []
    for raw in blocks_in:
        bid = str(raw.get("id") or "")
        if not bid or bid in ids:
            raise RecipeError(f"Block id {bid!r} is missing or used twice", "duplicate_block")
        ids.add(bid)
        kind = raw.get("kind")
        if kind not in KINDS:
            raise RecipeError(f"Block {bid!r} has an unknown kind {kind!r}", "bad_kind")
        name = str(raw.get("name") or "").strip() or bid
        timing = timing_of(raw)
        if timing.run not in RUNS_FOR_KIND[kind]:
            allowed = ", ".join(RUNS_FOR_KIND[kind])
            raise RecipeError(
                f"{name}: a {kind} block runs {allowed}, not {timing.run!r}", "bad_run", block=bid
            )
        label = raw.get("label") or "none"
        if label not in LABELS:
            raise RecipeError(f"{name}: unknown label {label!r}", "bad_label", block=bid)
        att = dict(raw.get("attribution") or {})
        what = f"Block {name!r}"
        out: dict[str, Any] = {
            "id": bid,
            "name": name,
            "kind": kind,
            "timing": {
                "start": timing.start,
                "offset_s": timing.offset_s,
                "run": timing.run,
                "seconds": timing.seconds,
            },
            "label": label,
            "class_name": str(raw.get("class_name") or "").strip()[:64] if label != "none" else "",
            "attribution": {
                "origins": [need(n, what) for n in att["origins"]]
                if att.get("origins") is not None
                else None,
                "scope": att.get("scope") or "initiated",
                "targets": [need(n, what) for n in att.get("targets") or []],
                "ports": [
                    {"protocol": p.get("protocol") or "any", "port": int(p["port"])}
                    for p in att.get("ports") or []
                ],
                "flows": [
                    {
                        "from_node": need(f.get("from_node"), what),
                        "to_node": need(f.get("to_node"), what),
                        "protocol": f.get("protocol") or "any",
                        "port": f.get("port"),
                    }
                    for f in att.get("flows") or []
                ],
            },
            "nodes": [],
        }
        if kind in ("command", "loop"):
            node = need(raw.get("node"), what, run=True)
            command = str(raw.get("command") or "").strip()
            if not command:
                raise RecipeError(f"{name} has no command", "empty_command", block=bid)
            if kind == "loop":
                every = float(raw.get("every_s") or 1.0)
                if every < 0.1:
                    raise RecipeError(f"{name}: a loop pauses at least 0.1 s", "bad_timing")
                out["every_s"] = every
                command = loop_command(command, every)
            out.update(node=node, command=command, nodes=[node])
        elif kind == "steps":
            steps = []
            for i, s in enumerate(raw.get("steps") or []):
                node = need(s.get("node"), what, run=True)
                line = command_line(str(s.get("script") or ""), s.get("args"))
                if not line:
                    raise RecipeError(
                        f"{name}: step {i + 1} has no command", "empty_command", block=bid
                    )
                steps.append({"index": i, "node": node, "command": line})
            if not steps:
                raise RecipeError(f"{name} has no steps", "empty_steps", block=bid)
            out["steps"] = steps
            out["phase_name"] = str(raw.get("phase_name") or "")
            out["nodes"] = list(dict.fromkeys(s["node"] for s in steps))
        elif kind == "traffic":
            if not (raw.get("flows") or raw.get("patterns")):
                raise RecipeError(f"{name} has no flows", "empty_traffic", block=bid)
            out["flows"] = list(raw.get("flows") or [])
            out["patterns"] = list(raw.get("patterns") or [])
        blocks.append(out)

    duration = req.get("duration_s")
    try:
        validate([timing_of(b) for b in blocks], duration)
    except TimelineError as exc:
        raise RecipeError(str(exc), exc.code) from None

    labeling = normalize_labeling(req.get("labeling") or {}, known=known)
    outputs = dict(req.get("outputs") or {})
    return {
        "recipe_id": str(req.get("recipe_id") or ""),
        "name": str(req.get("name") or "").strip() or "Dataset",
        "notes": str(req.get("notes") or ""),
        "warmup_s": float(req.get("warmup_s") if req.get("warmup_s") is not None else 3.0),
        "tail_s": float(req.get("tail_s") if req.get("tail_s") is not None else 3.0),
        "duration_s": duration,
        "points": list(req.get("points") or []),
        "blocks": blocks,
        "labeling": labeling,
        "outputs": normalize_outputs(outputs),
    }


def normalize_labeling(raw: dict[str, Any], *, known: set[str]) -> dict[str, Any]:
    """Labeling settings with their rules checked (nodes must exist)."""
    rules = []
    for i, r in enumerate(raw.get("rules") or []):
        if r.get("label") not in ("attack", "benign"):
            raise RecipeError(f"Rule {i + 1} has no label", "bad_label")
        for key in ("from_nodes", "to_nodes"):
            for n in r.get(key) or []:
                if n not in known:
                    raise RecipeError(
                        f"Rule {i + 1} names no node {n!r} of this topology",
                        "unknown_node",
                        node=n,
                    )
        rules.append(
            {
                "id": str(r.get("id") or f"r{i + 1}"),
                "label": r["label"],
                "class_name": str(r.get("class_name") or "").strip()[:64],
                "from_nodes": [str(n) for n in r["from_nodes"]]
                if r.get("from_nodes") is not None
                else None,
                "to_nodes": [str(n) for n in r["to_nodes"]]
                if r.get("to_nodes") is not None
                else None,
                "protocol": r.get("protocol") or "any",
                "port": r.get("port"),
                "either_direction": bool(r.get("either_direction", True)),
            }
        )
    return {
        "enabled": bool(raw.get("enabled", True)),
        "rules": rules,
        "guard_pre_s": float(raw.get("guard_pre_s", 0.5)),
        "guard_post_s": float(raw.get("guard_post_s", 2.0)),
    }


def normalize_outputs(raw: dict[str, Any]) -> dict[str, Any]:
    flow = dict(raw.get("flow_options") or {})
    formats = [f for f in (raw.get("formats") or ["csv", "parquet"]) if f in ("csv", "parquet")]
    return {
        "flows": bool(raw.get("flows", True)),
        "windows": bool(raw.get("windows", True)),
        "counts": bool(raw.get("counts", True)),
        "window_s": float(raw.get("window_s") or 1.0),
        "formats": formats or ["csv"],
        "flow_options": {
            "statistical": bool(flow.get("statistical", True)),
            "splt": int(flow.get("splt") or 0),
            "idle_timeout_s": int(flow.get("idle_timeout_s") or 120),
            "active_timeout_s": int(flow.get("active_timeout_s") or 1800),
        },
    }
