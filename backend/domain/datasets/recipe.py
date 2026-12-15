"""A dataset recipe, checked and expanded for the recording (pure).

The editor (and the agent) write a simple recipe (``api.schemas.DatasetRecipe``):
capture points, what runs the whole time (``background``), the ``steps`` in
order, an ordered list of ``labels`` (higher wins), a ``default_label`` for
what nothing explains, ``rules`` for traffic no step starts, and ``options``.

``expand`` checks it against the deployed lab and writes it in the form the
recording and the build use (saved as the recording's ``recipe.json``):
blocks with timing (``domain.datasets.schedule``), labeling and outputs.

- Background items run from the start until the recording ends: ``repeat``
  (a loop), ``run`` (a command kept running), ``traffic`` (iperf3).
- Steps run one after another once the background has started: a command
  until it finishes (or at most ``seconds``), a ``wait`` of ``seconds``.
- A step's traffic is what its node starts while it runs, what a host it
  reaches over ssh starts (``ssh_targets``), and what ``also_from`` starts.

Traffic items are planned by the service (``traffic.plan_flows``), which
fills their ``planned_flows`` and ``nodes``.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from typing import Any

from domain.datasets.schedule import BlockTiming, TimelineError, validate

DEFAULT_LABEL = "unlabeled"


class RecipeError(ValueError):
    def __init__(self, message: str, code: str, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.extra = extra


def _seconds(x: float) -> str:
    return f"{x:g}"


def loop_command(command: str, every_s: float) -> str:
    """Run ``command`` again and again, ``every_s`` apart (a subshell keeps a
    command's own ``exit`` or ``cd`` from ending the loop)."""
    return f"while :; do ( {command} ); sleep {_seconds(every_s)}; done"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ── ssh: a step that drives another host ────────────────────────────────

_SSH_VALUE_OPTS = set("bcDEeFIiJLlmOoPpQRSWw")


def ssh_hosts(command: str) -> list[str]:
    """Hosts a command line reaches with ``ssh`` (directly, or through
    ``sshpass``, ``timeout``…): ``ssh -p 22 root@10.0.5.20 'cmd'`` → 10.0.5.20."""
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        words = command.split()
    hosts: list[str] = []
    i = 0
    while i < len(words):
        word = words[i].rsplit("/", 1)[-1]
        if word == "ssh":
            j = i + 1
            while j < len(words) and words[j].startswith("-"):
                opt = words[j]
                # "-p 22" takes a value; "-p22" or "-oFoo=bar" carry it.
                if len(opt) == 2 and opt[1] in _SSH_VALUE_OPTS:
                    j += 1
                j += 1
            if j < len(words):
                target = words[j].split("@", 1)[-1]
                if target.startswith("ssh://"):
                    target = target[6:]
                hosts.append(target.split(":", 1)[0])
            i = j
        i += 1
    return list(dict.fromkeys(h for h in hosts if h))


def ssh_targets(command: str, resolve: Callable[[str], str | None]) -> list[str]:
    """The nodes a command reaches over ssh (hosts ``resolve`` knows)."""
    return list(dict.fromkeys(n for h in ssh_hosts(command) if (n := resolve(h))))


# ── expanding a recipe ──────────────────────────────────────────────────


def _labels(raw: dict[str, Any]) -> list[str]:
    """The label list (names, priority order), deduplicated; labels used by
    items or rules but not listed join at the end."""
    names = [str(x.get("name") or "").strip() for x in raw.get("labels") or []]
    used = [str(x.get("label") or "").strip() for x in (raw.get("background") or [])]
    used += [str(x.get("label") or "").strip() for x in (raw.get("steps") or [])]
    used += [str(x.get("label") or "").strip() for x in (raw.get("rules") or [])]
    return list(dict.fromkeys(n for n in names + used if n))


def _rules(raw: list[dict[str, Any]], need: Callable[[Any, str], str]) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(raw):
        label = str(r.get("label") or "").strip()
        if not label:
            raise RecipeError(f"Rule {i + 1} has no label", "bad_label")
        what = f"Rule {i + 1}"
        out.append(
            {
                "id": str(r.get("id") or "").strip() or f"r{i + 1}-{slug(label)}"[:40],
                "label": label,
                "from_nodes": [need(n, what) for n in r["from_nodes"]]
                if r.get("from_nodes")
                else None,
                "to_nodes": [need(n, what) for n in r["to_nodes"]] if r.get("to_nodes") else None,
                "protocol": r.get("protocol") or "any",
                "port": r.get("port"),
                "either_direction": True,
            }
        )
    return out


def labeling_of(
    raw: dict[str, Any], *, known: set[str], labels: list[str] | None = None
) -> dict[str, Any]:
    """The labeling a build uses: label order, default label, rules, margins."""

    def need(node: Any, what: str) -> str:
        node = str(node or "")
        if node not in known:
            raise RecipeError(
                f"{what} names no node {node!r} of this topology", "unknown_node", node=node
            )
        return node

    order = labels if labels is not None else _labels(raw)
    rules = _rules(list(raw.get("rules") or []), need)
    for r in rules:
        if r["label"] not in order:
            order.append(r["label"])
    return {
        "enabled": bool(raw.get("labeled", True)),
        "labels": order,
        "default_label": str(raw.get("default_label") or DEFAULT_LABEL).strip() or DEFAULT_LABEL,
        "rules": rules,
        "guard_pre_s": 0.5,
        "guard_post_s": 2.0,
    }


def outputs_of(options: dict[str, Any]) -> dict[str, Any]:
    formats = [f for f in (options.get("formats") or ["csv", "parquet"]) if f in ("csv", "parquet")]
    return {
        "flows": bool(options.get("flows", True)),
        "windows": bool(options.get("windows", True)),
        "counts": bool(options.get("counts", True)),
        "window_s": float(options.get("window_s") or 1.0),
        "formats": formats or ["csv"],
        "flow_options": {
            "statistical": True,
            "splt": int(options.get("splt") or 0),
            "idle_timeout_s": int(options.get("idle_timeout_s") or 120),
            "active_timeout_s": 1800,
        },
    }


def _short(command: str, n: int = 48) -> str:
    line = " ".join(command.split())
    return line if len(line) <= n else line[: n - 1] + "…"


def expand(
    raw: dict[str, Any],
    *,
    known: set[str],
    deployed: set[str],
    max_blocks: int,
    names: dict[str, str] | None = None,
    resolve: Callable[[str], str | None] = lambda _h: None,
) -> dict[str, Any]:
    """Check a recipe and expand it into blocks the recording plays.
    ``names``: node id → name (block names); ``resolve``: host (IP or name) →
    node id (a step's ssh targets)."""
    names = names or {}
    background = list(raw.get("background") or [])
    steps = list(raw.get("steps") or [])
    if len(background) + len(steps) > max_blocks:
        raise RecipeError(
            f"The recipe has {len(background) + len(steps)} activities; the limit is {max_blocks}",
            "too_many_blocks",
            limit=max_blocks,
        )

    def need(node: Any, what: str, *, run: bool = False) -> str:
        node = str(node or "")
        if not node:
            raise RecipeError(f"{what}: pick a device", "unknown_node", node=node)
        if node not in known:
            raise RecipeError(
                f"{what} names no device {node!r} of this topology", "unknown_node", node=node
            )
        if run and node not in deployed:
            raise RecipeError(
                f"{what} runs on {node!r}, which is not deployed", "node_not_deployed", node=node
            )
        return node

    def name_of(node: str) -> str:
        return names.get(node, node)

    blocks: list[dict[str, Any]] = []

    def block(**fields: Any) -> dict[str, Any]:
        att = fields.pop("attribution", {})
        out = {
            "attribution": {
                "origins": None,
                "scope": "initiated",
                "targets": [],
                "ports": [],
                "flows": [],
                "via": [],
                "also": [],
                **att,
            },
            "nodes": [],
            **fields,
        }
        blocks.append(out)
        return out

    for i, item in enumerate(background):
        kind = item.get("kind")
        label = str(item.get("label") or "").strip()
        bid = f"bg{i + 1}" + (f"-{slug(label)}" if label else "")
        timing = {
            "start": "with" if i else "after",
            "offset_s": 0.0,
            "run": "until_end",
            "seconds": None,
        }
        what = f"Background {i + 1}"
        if kind == "traffic":
            if not item.get("flows"):
                raise RecipeError(f"{what} has no flows", "empty_traffic", item=item.get("id"))
            ends = " · ".join(
                f"{name_of(f.get('client', ''))} → {name_of(f.get('server', ''))}"
                for f in item["flows"][:3]
            )
            block(
                id=bid[:40],
                item_id=item.get("id"),
                section="background",
                kind="traffic",
                name=f"Traffic {ends}",
                timing=timing,
                label=label,
                flows=list(item["flows"]),
                patterns=[],
            )
        elif kind in ("repeat", "run"):
            node = need(item.get("node"), what, run=True)
            command = str(item.get("command") or "").strip()
            if not command:
                raise RecipeError(f"{what} has no command", "empty_command", item=item.get("id"))
            every = float(item.get("every_s") or 2.0)
            line = loop_command(command, every) if kind == "repeat" else command
            prefix = (
                f"Every {_seconds(every)} s on {name_of(node)}"
                if kind == "repeat"
                else (f"On {name_of(node)}")
            )
            block(
                id=bid[:40],
                item_id=item.get("id"),
                section="background",
                kind="loop" if kind == "repeat" else "command",
                name=f"{prefix}: {_short(command)}",
                timing=timing,
                label=label,
                node=node,
                command=line,
                every_s=every,
                nodes=[node],
                attribution={"via": ssh_targets(command, resolve)},
            )
        else:
            raise RecipeError(f"{what} has an unknown kind {kind!r}", "bad_kind")

    for i, item in enumerate(steps):
        kind = item.get("kind")
        label = str(item.get("label") or "").strip()
        bid = f"step{i + 1}" + (f"-{slug(label)}" if label else "")
        seconds = item.get("seconds")
        what = f"Step {i + 1}"
        timing = {"start": "after", "offset_s": 0.0, "run": "done", "seconds": None}
        if kind == "wait":
            if not (seconds and float(seconds) > 0):
                raise RecipeError(f"{what}: say how long to wait", "bad_timing")
            timing.update(run="for", seconds=float(seconds))
            block(
                id=bid[:40],
                item_id=item.get("id"),
                section="steps",
                kind="wait",
                name=f"Wait {_seconds(float(seconds))} s",
                timing=timing,
                label=label,
            )
        elif kind == "command":
            node = need(item.get("node"), what, run=True)
            command = str(item.get("command") or "").strip()
            if not command:
                raise RecipeError(f"{what} has no command", "empty_command", item=item.get("id"))
            if seconds:
                timing.update(run="for", seconds=float(seconds))
            also = [need(n, what) for n in item.get("also_from") or []]
            block(
                id=bid[:40],
                item_id=item.get("id"),
                section="steps",
                kind="command",
                name=f"{name_of(node)}: {_short(command)}",
                timing=timing,
                label=label,
                node=node,
                command=command,
                nodes=[node],
                attribution={"via": ssh_targets(command, resolve), "also": also},
            )
        else:
            raise RecipeError(f"{what} has an unknown kind {kind!r}", "bad_kind")

    options = dict(raw.get("options") or {})
    duration = options.get("duration_s")
    try:
        validate(
            [
                BlockTiming(
                    id=b["id"],
                    start=b["timing"]["start"],
                    run=b["timing"]["run"],
                    seconds=b["timing"]["seconds"],
                )
                for b in blocks
            ],
            duration,
        )
    except TimelineError as exc:
        if exc.code == "no_end":
            raise RecipeError("Add a step, or set how long to record (Options)", "no_end") from None
        raise RecipeError(str(exc), exc.code) from None

    order = _labels(raw)
    return {
        "recipe_id": str(raw.get("id") or ""),
        "name": str(raw.get("name") or "").strip() or "Dataset",
        "notes": str(raw.get("notes") or ""),
        "warmup_s": float(options.get("warmup_s", 3.0)),
        "tail_s": float(options.get("tail_s", 3.0)),
        "duration_s": duration,
        "points": [
            {
                "id": str(c.get("id") or ""),
                "target": c["target"],
                "filter": str(c.get("filter") or "").strip(),
                "snaplen": 128 if c.get("headers_only") else 0,
            }
            for c in raw.get("capture") or []
        ],
        "blocks": blocks,
        "labeling": labeling_of(raw, known=known, labels=order),
        "outputs": outputs_of(options),
        "source": raw,
    }


def timing_of(block: dict[str, Any]) -> BlockTiming:
    t = block.get("timing") or {}
    return BlockTiming(
        id=str(block["id"]),
        start=t.get("start") or "after",
        offset_s=float(t.get("offset_s") or 0.0),
        run=t.get("run") or "done",
        seconds=t.get("seconds"),
    )
